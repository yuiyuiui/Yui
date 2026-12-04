"""Operator decisions on a live proof author's located gap."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import time
import uuid

from artifact_protocol import TEXT, array, obj
from controller_common import bind, verify_bindings
import execution_state as execution
import fault_control
from graph_outline import SOURCE_SPAN, source_sizes


STAGE = 'gap-decision'
ACTIONS = ('continue', 'stop')
SOURCE_CHAIN = obj({'source': SOURCE_SPAN, 'operation_order': array(TEXT, minItems=1),
                    'consumer': TEXT, 'failed_step': TEXT})
INLINE_NOTE_BYTES = 4096


def saved_drafts(stage):
    validator = stage.validator
    if stage.mode == 'basis-authoring':
        numbers = {validator.attempt, validator.last_checked}
        paths = [validator.out/'candidates'/f'{number:04d}'/'basis.json' for number in numbers if number]
    elif stage.mode == 'nl0-local-repair':
        paths = [validator.source/'nl0.json']
        if validator.attempt:
            paths.append(validator.out/'candidates'/f'{validator.attempt:04d}'/'nl0.json')
        if isinstance(validator.selected, Path):
            paths.append(validator.selected/'nl0.json')
    else:
        numbers = {validator.attempt, validator.last_valid_candidate}
        paths = [validator.directory/f'candidate-{number:04d}.json' for number in numbers if number]
        paths.append(validator.directory/'assigned-local-proofs.json')
    return [bind(path) for path in sorted(set(paths)) if path.is_file()]


def note(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError('Select a regular Markdown clarification file')
    raw = path.read_bytes()
    if not raw.decode('utf-8').strip():
        raise ValueError('Clarification must contain nonempty UTF-8 text')
    return raw


def live(record, table):
    current = table.get(record.get('pid'))
    return current and not current['stat'].startswith('Z') and execution.matches_identity(record, current)


def verify_incident(row):
    root, logs = Path(row['root']), Path(row['logs'])
    checkpoint = row['checkpoint']
    if (row['stage'] != STAGE or row['state'] != 'PAUSED_ERROR'
            or logs.resolve() != logs or not logs.is_relative_to(root)
            or logs.name != STAGE or set(row['decisions']) != set(ACTIONS)):
        raise ValueError('Select the current GAP decision on the explicitly owned run')
    current = json.loads((logs/'error-state.json').read_text())
    if any(current.get(key) != row[key] for key in ('incident','stage','state','root','logs',
                                                  'checkpoint','job_binding','owner_process','decisions')):
        raise ValueError('The GAP incident is no longer current or its binding changed')
    owner = row.get('owner_process') or {}
    lock = root/'.execution-owner.lock'
    if (lock.is_symlink() or not lock.is_file() or bind(lock) != checkpoint['owner_lock']
            or not execution.matches_identity(owner, json.loads(lock.read_text()))
            or not live(owner, execution.process_table())):
        raise ValueError('The waiting owner has exited or changed. Same-session continuation is unavailable')
    expires = checkpoint.get('expires_at_utc')
    if expires and datetime.now(timezone.utc) >= datetime.fromisoformat(expires):
        raise ValueError('The GAP wait budget is exhausted')
    fault_control.validate_context(root, row['job_binding'], True)
    verify_bindings([checkpoint['source']])


def decision_binding(row):
    return {key: row[key] for key in ('incident','job_binding','owner_process')} | {
        'native_call': row['checkpoint']['native_call'],
        'checkpoint_sha256': hashlib.sha256(json.dumps(row['checkpoint'], sort_keys=True).encode()).hexdigest()}


def read_decision(row, request):
    if (not isinstance(request, dict) or request.get('action') not in row['decisions']
            or not re.fullmatch(r'[a-f0-9]{32}', str(request.get('id','')))
            or any(request.get(key) != value for key, value in decision_binding(row).items())):
        raise ValueError('Decision does not match the waiting GAP call')
    attachment = request.get('clarification')
    if request['action'] == 'stop':
        if attachment is not None: raise ValueError('A stop decision has no clarification attachment')
        return None
    if not live(row['checkpoint']['carrier'], execution.process_table()):
        raise ValueError('The native carrier has exited or changed. Same-session continuation is unavailable')
    directory = Path(row['logs'])/'attachments'/row['incident']
    path = directory/(request['id']+'.md')
    if path.resolve() != path or not isinstance(attachment, dict) or attachment.get('path') != str(path):
        raise ValueError('Clarification belongs to another decision or escaped its incident')
    raw = note(path)
    if hashlib.sha256(raw).hexdigest() != attachment.get('sha256'):
        raise ValueError('Clarification bytes changed after publication')
    return raw.decode('utf-8')


def decide(root, incident, action, clarification=None):
    if not re.fullmatch(r'[a-f0-9]{32}', incident):
        raise ValueError('Select a GAP incident ID shown by errors RUN')
    if action not in ACTIONS or (action == 'continue') != (clarification is not None):
        raise ValueError('Supply --clarification NOTE.md for continue. Stop takes no attachment')
    root = Path(root).resolve()
    rows = [row for row in fault_control.incident_records(root, archived=incident)
            if row.get('incident') == incident and row.get('stage') == STAGE
            and row.get('root') == str(root) and Path(row['logs']) == Path(row['path']).parents[1]]
    if len(rows) != 1: raise ValueError('Select exactly one GAP incident on this run')
    row = rows[0]
    control = Path(row['logs'])/'error-control'/(incident+'.json')
    try:
        if row.get('state') != 'PAUSED_ERROR' or control.exists():
            raise ValueError(row.get('decision_rejected') or 'This incident already has a decision or is no longer waiting')
        verify_incident(row)
        if control.resolve() != control:raise ValueError('Decision control escaped its incident')
        request = {**decision_binding(row), 'action': action, 'id': uuid.uuid4().hex,
                   'requested_at_utc': execution.now()}
        if clarification is None:
            read_decision(row, request)
            fault_control.publish_decision(control, request)
        else:
            if Path(clarification).suffix.lower() != '.md': raise ValueError('Clarification must be a .md file')
            raw = note(Path(clarification).expanduser())
            path = Path(row['logs'])/'attachments'/incident/(request['id']+'.md')
            if path.resolve() != path: raise ValueError('Clarification directory escaped its incident')
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open('xb') as stream: stream.write(raw)
            try:
                request['clarification'] = {'path': str(path), 'sha256': hashlib.sha256(raw).hexdigest()}
                read_decision(row, request)
                fault_control.publish_decision(control, request)
            except BaseException:
                path.unlink(missing_ok=True)
                raise
    except (ValueError, OSError, KeyError) as error:
        raise ValueError(f'{error}. Incident: {row["path"]}. State: {row["state"]}. '
                         f'Decision published: {control.is_file()}. Consumed: {row["state"] == "USER_DECIDED"}. '
                         'Saved drafts: '+', '.join(draft['path'] for draft in row['checkpoint']['drafts'])) from error
    return {'status': 'GAP_DECISION_REQUESTED', 'incident': incident, 'action': action,
            'decision': bind(control), 'consumed': False}


def request(stage, report):
    chain = report.get('source_chain')
    if not chain or not all(value.strip() for value in (chain['consumer'],chain['failed_step'],*chain['operation_order'])):
        raise ValueError('Give source_chain with frozen source lines, original operations in order, the actual consumer and the first failed step')
    call = getattr(stage, 'active_tool_call', None)
    if not call or stage.execution is None:
        raise RuntimeError('A GAP decision requires its live owned native tool call')
    gate = fault_control.Gate(stage.logs/STAGE, recorder=stage.execution, task=stage.execution_task, stage=STAGE)
    fault_control.validate_context(gate.root, gate.job_binding, True)
    job = json.loads((gate.root/'job.json').read_text())
    source_id = chain['source']['from_task']
    document = next((row for row in job['documents'] if row['id'] == source_id
                     and row['extraction'] not in {'target-selection','explicit_lean_library_summary'}), None)
    if document is None: raise ValueError('The GAP source must name a frozen original proof or material')
    source = gate.root/'inputs'/document['path']
    if stage.task_inputs.get(source_id) != source.read_bytes().decode('utf-8'):
        raise ValueError('The original proof location must be present in the author’s current task inputs')
    source_sizes([chain['source']], stage.task_inputs, {}, chain['consumer'])
    deadline = stage.started + stage.timeout if stage.timeout is not None else None
    limits = [value for value in (deadline, stage.execution.deadline) if value is not None]
    expires = datetime.now(timezone.utc)+timedelta(seconds=min(limits)-time.monotonic()) if limits else None
    state = gate.pause({'code': 'workflow_blocked', 'message': report['status']+': '+report['explanation'], 'report': report},
        resumable=False, decisions=ACTIONS, stage_deadline=deadline, checkpoint={
            'status': report['status'], 'author_stage': stage.mode, 'native_call': call,
            'carrier': {key:stage.process_owner[key] for key in ('pid','pgid','started')},
            'owner_lock': bind(stage.execution.owner_lock), 'source': bind(source),
            'drafts': saved_drafts(stage), 'partial_progress': report['partial_progress'],
            'expires_at_utc': expires.isoformat() if expires else None})
    receipt = bind(gate.logs/'error-incidents'/(state['incident']+'.json'))
    if state['control']['action'] == 'stop':
        with stage.execution.lock:
            if 'gap_stop' not in stage.execution.state:
                stage.execution.update(gap_stop=receipt)
        if stage.mode == 'nl0-local-repair':
            execution.request_cancel(gate.root)
        raise execution.Cancelled('Operator confirmed stop on '+report['status']+' ('+state['incident']+')')
    incident, clarification = state['incident'], gate.clarification
    result = {'status': 'GAP_CLARIFIED', 'incident': incident, 'report_status': report['status'],
              'stage_complete': False, 'mathematical_acceptance': False, 'decision_receipt': receipt,
              'instruction': 'Continue this original author assignment. Check the clarification against the frozen proof; it grants no proof or review acceptance.'}
    if len(clarification.encode('utf-8')) <= INLINE_NOTE_BYTES:
        result['clarification'] = clarification
    else:
        stage.supplied_materials[incident] = clarification
        result.update(preview=clarification[:1600], clarification_sha256=state['control']['clarification']['sha256'])
        result['instruction'] += ' Read the full clarification with read_supplied_material for this incident. Follow the returned continuation coordinates.'
    return result
