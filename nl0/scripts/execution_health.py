"""Attribute observed transport/controller health separately from mathematical outcomes."""
import json
from pathlib import Path

from usage import json_rows
import remote_retry


class StageFailure(ValueError):
    """Located workflow outcome; never infer a false theorem from a runtime stop."""
    def __init__(self, status, message, *, phase=None, evidence=None, details=None):
        super().__init__(message)
        self.result = {'status':status, 'phase':phase, 'error':message,
                       'evidence':str(evidence) if evidence else None, **(details or {})}


def review_outcome(verdicts):
    verdicts=list(verdicts)
    return ('MATHEMATICAL_REVIEW_FAILED' if 'FAIL' in verdicts else
            'REVIEW_UNVERIFIED' if 'UNVERIFIED' in verdicts else
            'REVIEW_PASSED' if verdicts and all(v=='PASS' for v in verdicts) else 'REVIEW_INCOMPLETE')


def budget_outcome(stages):
    """A deadline and evidence qualification are independent observations."""
    stages=list(stages)
    if any(row.get('execution_health')=='FAULT' or row.get('execution_fault') for row in stages):
        return 'UNFINISHED_WITH_EXECUTION_FAULT'
    if stages and all(row.get('execution_health')=='NO_RECORDED_FAULT'
                      and row.get('identity_and_input_boundary_verified') is True for row in stages):
        return 'MODEL_BUDGET_EXHAUSTED'
    return 'UNFINISHED_ATTRIBUTION_UNVERIFIED'


def qualification(result):
    """Identity/input/health qualification is separate from usage completeness."""
    exposure=result.get('exposure', {})
    expected_model=result.get('model') or __import__('runtime_config').model_profile(result.get('mode'))['id']
    native=(__import__('native_client').context_passed(exposure,result.get('transport'))
            and exposure.get('configured_model')==expected_model and not exposure.get('errors'))
    identity=native
    health=result.get('execution_health','UNVERIFIED')
    return {'execution_qualified':bool(identity and health=='NO_RECORDED_FAULT'),
            'identity_and_input_boundary_verified':bool(identity), 'execution_health':health,
            'measurement_complete':bool(result.get('usage',{}).get('complete')),
            'measurement_valid':bool(identity and health=='NO_RECORDED_FAULT'
                                     and result.get('usage',{}).get('complete'))}


def _repair_has_other_fault(row):
    return (row.get('carrier_exit_verified') is False or row.get('error_pauses')
            or any(row.get(k) for k in ('local_protocol_fault','carrier_reader_fault',
                'tool_execution_fault','native_infrastructure_fault','operational_fault')))


def _confirmed_repair(result):
    """Reconcile the author's saved response with the confirmed native turn and live diagnosis."""
    import ir
    from native_carrier import native_recovery as recovery
    logs=Path(result['stage_log_path'])
    request=result['repair_request'];submission=result['submission_completion']
    call=submission['call_id'];tool=submission['tool']
    if (result['mode']!='proof' or result['instruction_arm']!='yui' or not result['native_thread_id']
            or result['stop_reason']!='PROOF_REPAIR_ESCALATION' or result['task_outcome']!='PROOF_DIAGNOSIS_REQUIRED'
            or result['identity_and_input_boundary_verified'] is not True or result['isolation_violation'] is not False
            or not qualification(result)['identity_and_input_boundary_verified']
            or _repair_has_other_fault(result)
            or inspect(logs)!=result['transport_health'] or ir.load(logs/'result.json')!=result
            or tool!='report_proof_obstruction' or not call or (logs/'accepted.json').exists()
            or request['acceptance'] is not False or request['step']!=result['step']
            or ir.load(logs/'proof-repair-request.json')!=request):return False
    handoff=ir.load(logs/'handoff-results'/(recovery.digest(call)+'.json'))
    reply=handoff['tool_result']
    if (handoff['call_id']!=call or handoff['confirmed'] is not True or not handoff['turn_id']
            or reply['repair_requested'] is not True or reply['accepted'] is not False
            or reply['stage_complete'] is not False or reply['diagnosis']!=request['diagnosis']):return False
    args={k:v for k,v in request.items() if k in ('layer','locations','candidates','explanation','source_issue')}
    records=[r for r in json_rows(logs/'request-lifecycle.jsonl') if r.get('call_id')==call and r.get('tool')==tool]
    if ([r['event'] for r in records]!=['TOOL_RESULT_SAVED','TOOL_RESULT_DELIVERED']
            or records[0]['arguments_sha256']!=recovery.digest(recovery.text(args))
            or records[0]['result_sha256']!=recovery.digest(recovery.text(reply))):return False
    closed=any(r['event']=='interrupt_completed' and r['reason']=='QUALIFIED_PROOF_DEFECT'
        and r['thread_id']==result['native_thread_id'] and r['turn_id']==handoff['turn_id']
        and r['status'] in {'completed','interrupted','failed'} for r in json_rows(logs/'cancellation.jsonl'))
    return closed and _bound_diagnosis(logs,request,result['native_thread_id'])


def _bound_diagnosis(logs,request,author):
    """Check the separate review and its frozen inputs against this exact obstruction."""
    import ir,proof_diagnosis,proof_repair
    from controller_common import bind,verify_bindings
    diagnosis=request['diagnosis'];key=request['evidence_key']
    report=Path(diagnosis['diagnosis_report']);out=report.parent
    if (out.name not in {'review','private-review'} or report.name!='report.json'
            or out.parent.name!=key or out.resolve().parent!=logs/'diagnosis-requests'/key
            or ir.load(out/'report.json')!=diagnosis or diagnosis['actual_diagnosis']!=bind(out/'stage/accepted.json')
            or diagnosis['route'] not in {'SOURCE_REVIEW_REQUIRED','INTERNAL_INTERFACE_REPAIR','INTERFACE_REPAIR_REQUIRED'}):
        return False
    review=ir.load(out/'stage/result.json')
    if (review['mode']!='interface-proof-diagnosis' or review['status']!='ACCEPTED' or _repair_has_other_fault(review)
            or not review['native_thread_id'] or review['native_thread_id']==author
            or Path(review['stage_log_path'])!=out/'stage' or not diagnosis['execution']['submitted_record_qualified']
            or record_qualification(review)!=diagnosis['execution']):return False
    bindings=ir.load(out/'bindings.json');inputs=out/'inputs';private=out.name=='private-review'
    origins=bindings['origins']
    verify_bindings(origins)
    # Both live packagers bind the copied source files, then the author's cited drafts.
    sources=['contract.json','source.json'] if private else ['contract.json','spec.json','nl0.json']
    if private:sources.extend(p.name for p in sorted(inputs.glob('private-source-*.txt')))
    drafts=[logs/'lean-drafts'/f"{r['kind']}-{r['candidate']:04d}.json" for r in request['candidate_evidence']]
    if ([r['sha256'] for r in origins[:len(sources)]]!=[ir.digest(inputs/name) for name in sources]
            or [r['path'] for r in origins[len(sources):]]!=[str(p) for p in drafts]):return False
    if (bindings['step']!=request['step'] or diagnosis['step']!=request['step']
            or bindings['evidence_key']!=key or diagnosis['evidence_key']!=key
            or bindings.get('private_obligation',False)!=private
            or sorted(bindings['inputs'],key=lambda row:row['path'])!=[bind(p) for p in sorted(inputs.iterdir()) if p.is_file()]
            or ir.load(inputs/'obstruction.json')!={k:v for k,v in request.items() if k!='diagnosis'}
            or request['contract_sha256']!=ir.digest(inputs/'contract.json')
            or request['plan_sha256']!=proof_repair.digest(ir.load(inputs/'plan.json'))
            or request['packet_sha256']!=proof_repair.digest(ir.load(inputs/'local-packet.json'))):return False
    value=ir.load(out/'stage/accepted.json')
    proof_diagnosis.validate(value,out)
    return all(diagnosis[k]==v for k,v in value.items())


def known_transport_recovery(result, *, archived=None):
    """A real submitted record survived a disclosed transport-only interruption."""
    repair=result.get('status')=='REPAIR_REQUESTED'
    if repair:
        if archived is not None or result.get('temporary_workspace_removed') is not False:return False
    elif result.get('status') not in {'ACCEPTED','BLOCKED'} or result.get('repair_request'):return False
    if (result.get('execution_health')!='FAULT'
            or result.get('isolation_violation') or result.get('execution_fault')
            or type(result.get('temporary_workspace_removed')) is not bool
            or not __import__('run_resources').safe_stage_workspace(result,archived=archived)):return False
    transport=result.get('transport_health',{});faults=transport.get('faults',[])
    if transport.get('status')!='FAULT' or not faults:return False
    def explicitly_resumed(category, details):
        import hashlib
        for row in result.get('error_pauses',[]):
            try:
                path=Path(row['path']) if archived is None else archived[0]/(row['sha256']+'.json')
                raw=path.read_bytes();value=json.loads(raw)
                if not (hashlib.sha256(raw).hexdigest()==row['sha256'] and value.get('state')=='RESUMED'
                        and value.get('control',{}).get('incident')==value.get('incident')
                        and value.get('control',{}).get('action')=='resume'
                        and value.get('fault',{}).get('category')==category):
                    continue
                if category in {'model_auth','model_balance','model_quota','model_request_rejected'}:
                    return True
                if (category!='model_unknown' or result.get('local_protocol_fault')
                        or details.get('code')!='native_unknown_error' or details.get('codexErrorInfo')!='other'
                        or not str(details.get('message','')).startswith('stream disconnected before completion:')
                        or value.get('error')!=details or not value.get('stage') or value['stage']!=result.get('mode')
                        or value.get('resumable') is not True or not value.get('resumed_at_utc')):
                    continue
                checkpoint=value.get('checkpoint',{})
                if (not checkpoint.get('turn_id') or not checkpoint.get('thread_id')
                        or checkpoint['thread_id']!=result.get('native_thread_id')):
                    continue
                original=Path(value['logs']);current=Path(result['stage_log_path'])
                if original==current:
                    return True
                # A continued run can move the stage and receipt together, retaining the original receipt bytes.
                relative=original.relative_to(value['root'])
                if (relative.parts and current.parts[-len(relative.parts):]==relative.parts
                        and Path(row['path'])==current/'error-incidents'/(value['incident']+'.json')):
                    return True
            except (OSError,ValueError,KeyError,TypeError):continue
        return False
    if result.get('transport') not in {'native-codex-stdio-v1',*__import__('acp_client').TRANSPORTS.values()}:return False
    for row in faults:
        if row.get('kind')!='NATIVE_PROVIDER_ERROR':return False
        details=row.get('details')
        diagnosis=remote_retry.diagnose(details)
        if not diagnosis['retryable'] and (repair or not explicitly_resumed(diagnosis['category'],details)):return False
    if transport.get('uncertainty'):return False
    if not repair:return True
    try:return _confirmed_repair(result)
    except (OSError,ValueError,KeyError,TypeError,AttributeError):return False


def record_qualification(result,*,allow_blocked=False,archived=None):
    """Submitted evidence eligibility, never a mathematical or healthy-time PASS."""
    checked=qualification(result);recovered=known_transport_recovery(result,archived=archived)
    context=bool(checked['identity_and_input_boundary_verified']
        and not result.get('isolation_violation') and not result.get('execution_fault')
        and __import__('run_resources').safe_stage_workspace(result,archived=archived)
        and (checked['execution_health']=='NO_RECORDED_FAULT' or recovered))
    submitted=result.get('status') in ({'ACCEPTED','BLOCKED'} if allow_blocked else {'ACCEPTED'})
    return {**checked,'record_context_qualified':context,
        'submitted_record_qualified':bool(context and submitted),'recovered_transport':recovered,
        'record_scope':'Execution evidence only. Callers still validate exact artifact/coverage and actual judgments; a blocker cannot grant full acceptance.'}


def require_review_execution(result, path, *, phase=None):
    """Missing accounting preserves a qualified judgment, not a benchmark pass."""
    if result.get('status')=='CANCELLED':
        from execution_state import Cancelled
        raise Cancelled('Review cancelled: '+str(path))
    checked=record_qualification(result,allow_blocked=True)
    if not checked['record_context_qualified']:
        raise StageFailure('EXECUTION_UNQUALIFIED','Reviewer identity, input boundary or health is unqualified',
                           phase=phase,evidence=path,details=checked)
    if result.get('status')!='ACCEPTED':
        status=result.get('task_outcome') or ('REVIEW_INCOMPLETE' if result.get('status')!='BLOCKED' else 'MATHEMATICAL_REVIEW_FAILED')
        raise StageFailure(status,'Review did not deliver a complete accepted record',
                           phase=phase,evidence=path,details=checked)
    return checked


def read_rows(path):
    if path.exists():yield from json_rows(path)


def inspect(directory):
    root=Path(directory)
    if (root/'native-client.json').is_file():
        faults=[{'kind':'NATIVE_PROVIDER_ERROR','details':row.get('error'),'native_will_retry':row.get('native_will_retry',False)} for row in read_rows(root/'native-errors.jsonl')]
        faults.extend({'kind':'CARRIER_READER_ERROR','details':row.get('message')} for row in read_rows(root/'carrier-reader-errors.jsonl'))
        return {'status':'FAULT' if faults else 'NO_RECORDED_FAULT','faults':faults,'uncertainty':[],
            'scope':'Native carrier error and stdio-reader events; HTTP transport and actual service tier are not intercepted.'}
    return {'status':'UNVERIFIED','faults':[],
            'uncertainty':[{'kind':'NATIVE_RECORD_MISSING'}],
            'scope':'A current native-client record is required for execution health.'}
