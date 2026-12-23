"""Local fault treatment and operator controls, independent of model availability."""
from __future__ import annotations

from datetime import datetime
import fcntl
import json
import hashlib
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
import traceback
import uuid

import execution_state as execution
import graph_repair
import remote_retry


VERSION = 'yui-fault-lifecycle-1'
MODEL_ALERT_SECONDS = 300
BLOCKERS = {'SUBSTANTIVE_GAP','SUSPECTED_GAP','SOURCE_UNAVAILABLE','MISSING_SOURCE_STATEMENT',
    'INPUT_CONFLICT','SOURCE_CHANGE_REQUIRES_USER','AUDIT_A_NONPASS','MATHEMATICAL_REVIEW_FAILED',
    'REVIEW_UNVERIFIED','REVIEW_INCOMPLETE','PROOF_REPAIR_STALLED','REPAIR_UNCHANGED','REPAIR_CYCLE',
    'FINAL_FIDELITY_NOT_ACCEPTED','FROZEN_INTERFACE_REQUIRES_USER','INTERNAL_INTERFACE_REPAIR_REQUIRED','PROOF_REVIEW_REQUIRED',
    'INTERFACE_REVIEW_FAILED','BASIS_SEMANTIC_NONPASS','BASIS_REVISION_REQUIRED',
    graph_repair.STATUS}
SECRET = re.compile(r'(Bearer\s+)[^\s\"\']+|\bsk-[A-Za-z0-9_-]+|\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+', re.I)


class GapWaitDeadline(TimeoutError):
    """The author stage expires without consuming an operator decision."""


def redact(value):
    if isinstance(value, dict):
        return {k: '[REDACTED]' if any(w in re.sub('[^a-z0-9]','',k.lower()) for w in
                ('authorization', 'accesstoken', 'refreshtoken', 'idtoken', 'apikey', 'cookie'))
                else redact(v) for k, v in value.items()}
    if isinstance(value, list):return [redact(v) for v in value]
    if isinstance(value, str):return SECRET.sub('[REDACTED]', value)
    return value


def run_root(logs):
    logs = Path(logs).resolve()
    return next((p for p in (logs, *logs.parents) if (p/'.yui-run.json').is_file()), logs)


def outcome_error(result):
    deadline=result.get('status')=='UNFINISHED' and result.get('stop_reason')=='CASE_DEADLINE'
    code='workflow_blocked' if deadline or result.get('status') in BLOCKERS or result.get('status')=='BLOCKED' else 'harness_bug'
    if result.get('execution_fault'):code='harness_bug'
    return {'code':code,'message':result.get('error') or result.get('task_outcome') or result.get('status'),
            'outcome':result}


def case_deadline_error(error):
    return (isinstance(error,dict) and isinstance(error.get('outcome'),dict)
            and error['outcome'].get('stop_reason')=='CASE_DEADLINE')


def capture_owner(root, *, carrier='codex'):
    """Owner-only routing; never add the foreground task to mathematical input."""
    thread = os.environ.get('YUI_OWNER_THREAD_ID') or os.environ.get('CODEX_THREAD_ID')
    execution.atomic(Path(root)/'owner-context.json', {'version': VERSION,
        'thread_id': thread if carrier=='codex' else None, 'carrier':carrier})


def validate_context(root, binding, required=False):
    root=Path(root).resolve();job=root/'job.json';marker=root/'.yui-run.json'
    if required or job.is_file() or marker.is_file():
        if job.is_symlink() or marker.is_symlink() or not job.is_file() or not marker.is_file():
            raise ValueError('The paused run lost its unchanged ownership/job metadata')
        if (not binding or binding.get('path')!=str(job)
                or hashlib.sha256(job.read_bytes()).hexdigest()!=binding.get('sha256')):
            raise ValueError('The paused job binding changed; no profile/input replacement is allowed')
        import jobs
        jobs.validate(json.loads(job.read_text()))


def verify_basis_choice(checkpoint):
    from controller_common import verify_bindings
    bindings=[checkpoint['basis']]
    if 'semantic_review' in checkpoint:bindings.append(checkpoint['semantic_review'])
    verify_bindings(bindings)


def queue_notification(thread, message, *, resume=False):
    request={'resume_requested':True,'takeover':'UNCONFIRMED'} if resume else {}
    if __import__('local_config').carrier()!='codex':return {'status':'LOCAL_LOG_ONLY'}
    if not thread:return {'status': 'PENDING', 'reason': 'No owner task ID; use YUI_OWNER_THREAD_ID at dispatch',**request}
    binary = os.environ.get('YUI_CODEX_BINARY') or os.environ.get('CODEX_CLI_PATH') or shutil.which('codex')
    if not binary:
        try:
            from runtime_config import host_tools
            binary = host_tools()['codex']['binary_path']
        except (OSError, ValueError, KeyError):pass
    if not binary:return {'status': 'PENDING', 'reason': 'No local Codex queue executable',**request}
    try:
        command=[str(binary), 'queue', '--thread', thread, '--message', message]
        if resume:command.append('--resume')
        value = subprocess.run(command,
                               capture_output=True, text=True, timeout=15)
        return redact({'status': 'QUEUED' if value.returncode == 0 else 'PENDING',
                       'exit_code': value.returncode, 'stdout': value.stdout, 'stderr': value.stderr,
                       **request})
    except (OSError, subprocess.SubprocessError) as error:
        return {'status': 'PENDING', 'reason': redact(type(error).__name__+': '+str(error)),**request}


def model_alert_key(state, owner):
    """Group only the two native access errors observed across independent workers."""
    fault=state['fault'];error=state.get('error');checkpoint=state.get('checkpoint',{})
    if (not isinstance(owner,str) or not owner.strip() or not state.get('requires_job_binding')
            or not state.get('job_binding') or not state.get('resumable') or fault['category']!='model_auth'
            or not checkpoint.get('thread_id') or not checkpoint.get('turn_id')):
        return None
    profile=checkpoint.get('profile')
    fields=('id','reasoning_effort','speed','profile_key','config_sha256','selection_origin')
    if (not isinstance(profile,dict) or not all(profile.get(k) for k in fields)
            or profile.get('automatic_fallback') is not False):
        return None
    if (not isinstance(error,dict) or not isinstance(error.get('message'),str) or not error['message']
            or error.keys()-{'codexErrorInfo','message','additionalDetails','misalignment'}
            or error.get('additionalDetails') is not None or error.get('misalignment') is not None):
        return None
    signature=(fault['codes'],fault['http_statuses'],error.get('codexErrorInfo'))
    if signature not in ((['httpconnectionfailed'],[403],{'httpConnectionFailed':{'httpStatusCode':403}}),
                         (['modelnotfound'],[],'modelNotFound')):
        return None
    # Retain the response body, endpoint and location. Only the request ID varies per call.
    message=re.sub(r'(?<=, cf-ray: )[0-9a-fA-F]{16}(?=-[A-Z]{3}\Z)','',error['message'])
    key=[state['job_binding'],owner,profile,fault,{**error,'message':message}]
    return hashlib.sha256(json.dumps(key,sort_keys=True).encode()).hexdigest()


def active_alert(root, path):
    """A window is advisory. Check its receipts without changing any incident."""
    try:
        window=json.loads(path.read_text())
        first=window['first_incident'];members=window['incidents']
        age=datetime.fromisoformat(execution.now())-datetime.fromisoformat(window['queued_at_utc'])
        if (not 0<=age.total_seconds()<MODEL_ALERT_SECONDS or not isinstance(members,dict)
                or first not in members or window['suppressed_count']!=len(members)-1):
            return None
        for incident,logs in members.items():
            archive=root/logs/'error-incidents'/(incident+'.json')
            if not archive.resolve().is_relative_to(root) or archive.is_symlink():return None
            row=json.loads(archive.read_text())
            notice=row['notification']
            if row['incident']!=incident or row['state']!='PAUSED_ERROR':return None
            if incident==first:
                if (notice['status']!='QUEUED' or notice['at_utc']!=window['queued_at_utc']
                        or notice['fingerprint']!=path.stem):return None
            elif notice['status']!='SUPPRESSED' or notice['first_incident']!=first:return None
        return window
    except (OSError,ValueError,KeyError,TypeError):
        return None


class Gate:
    def __init__(self, logs, *, recorder=None, task=None, stage=None, notify=None, wait=None):
        self.logs = Path(logs).resolve();self.logs.mkdir(parents=True, exist_ok=True)
        self.root = run_root(self.logs);self.recorder = recorder;self.task = task
        self.stage = stage or task or self.logs.name
        self.notify = notify or queue_notification
        self.wait = wait or threading.Event().wait
        self.state = None;self.notification_attempts = 0
        self.resumed = []
        self.path = self.logs/'error-state.json'
        self.requires_job=(self.root/'.yui-run.json').is_file()
        self.job_binding=None
        try:
            path=self.root/'job.json'
            if path.is_file():self.job_binding={'path':str(path),'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}
        except OSError:pass

    def cancelled(self):
        return ((self.root/'cancel-request.json').is_file() or
                (self.recorder is not None and self.recorder.cancelled(self.task)))

    def check_cancel(self):
        if self.cancelled():
            if self.state:
                self.state.update(state='CANCELLED',cancelled_at_utc=execution.now())
                self.persist()
            raise execution.Cancelled('Explicit user cancellation while retaining an error checkpoint')

    def persist(self, *, required=False):
        try:
            execution.atomic(self.path, self.state)
            execution.atomic(self.logs/'error-incidents'/(self.state['incident']+'.json'), self.state)
        except OSError as error:
            self.state['persistence_error'] = type(error).__name__+': '+str(error)
            # A full disk is itself a reason to retain the process, never to exit.
            if required:raise

    def owner(self):
        path = self.root/'owner-context.json'
        try:
            context=json.loads(path.read_text())
            return context.get('thread_id') if isinstance(context,dict) else None
        except (OSError, ValueError):return os.environ.get('YUI_OWNER_THREAD_ID') or os.environ.get('CODEX_THREAD_ID')

    def report(self):
        """A persisted bounded outbox; no LLM, no repeated successful messages."""
        if self.state.get('notification', {}).get('status') in {'QUEUED','SUPPRESSED','LOCAL_LOG_ONLY'}:return
        for receipt in self.state.get('checkpoint',{}).get('source_issue_notices',[]):
            try:
                path=Path(receipt['path'])
                if (path.is_relative_to(self.root/'source-issues') and
                    hashlib.sha256(path.read_bytes()).hexdigest()==receipt['sha256'] and
                    json.loads(path.read_text())['notification']['status']=='QUEUED'):
                    self.state['notification']={'status':'QUEUED','earlier_source_notice':receipt}
                    self.persist();return
            except (OSError,ValueError,KeyError):pass
        if self.notification_attempts >= 3:return
        owner=self.owner()
        key=model_alert_key(self.state,owner) if getattr(self,'operation',None) is None else None
        if not key:return self._send(owner)
        path=self.root/'logs/model-alerts'/(key+'.json')
        attempts=self.notification_attempts
        try:
            path.parent.mkdir(parents=True,exist_ok=True)
            # Serialize short ledger updates even when many outboxes tick together.
            with path.with_suffix('.lock').open('a') as lock:
                fcntl.flock(lock,fcntl.LOCK_EX)
                self._report_model(owner,path,lock)
        except OSError:
            # A damaged ledger cannot silence a pause or repeat an actual queue attempt.
            if self.notification_attempts==attempts and self.state['notification']['status']=='PENDING':
                self._send(owner,key)

    def _report_model(self,owner,path,lock):
        window=active_alert(self.root,path)
        incident=self.state['incident'];logs=str(self.logs.relative_to(self.root))
        if window:
            window['incidents'][incident]=logs
            window['suppressed_count']=len(window['incidents'])-1
            execution.atomic(path,window)
            self.state['notification']={'status':'SUPPRESSED','first_incident':window['first_incident'],
                'attempts':self.notification_attempts,'at_utc':execution.now()}
            self.persist()
            return
        # A busy sender defers peers to their next outbox tick without spending an attempt.
        with path.with_suffix('.send.lock').open('a') as sender:
            try:fcntl.flock(sender,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:return
            fcntl.flock(lock,fcntl.LOCK_UN)
            self._send(owner,path.stem)
            notice=self.state['notification']
            if notice['status']=='QUEUED' and 'persistence_error' not in self.state:
                fcntl.flock(lock,fcntl.LOCK_EX)
                execution.atomic(path,{'first_incident':incident,'queued_at_utc':notice['at_utc'],
                    'incidents':{incident:logs},'suppressed_count':0})

    def _send(self,owner,fingerprint=None):
        self.notification_attempts += 1
        operation=getattr(self,'operation',None)
        if operation is not None and self.notification_attempts==1:operation.dispatch_started(self)
        resources = ('The case controller will release its temporary resources and exit. Drafts, checkpoints and diagnostics are saved.\n'
                     if self.state.get('wait_for_control') is False else
                     'Existing drafts, checkpoints and owned temporary resources are preserved; no automatic cleanup.\n')
        text = ('[Yui ERROR PAUSED] '+self.state['fault']['category']+'; stage='+self.stage+
                '; HTTP='+str(self.state['fault']['http_statuses'])+
                '; automatic retries='+str(self.state['retries'])+'.\n'
                'Task is paused, not finished. '+resources+
                'Run: '+str(self.root)+'\nFull diagnostic: '+str(self.path)+'\n'
                'Controller logs: '+str(self.logs)+
                ('\nResume: '+shlex.join(self.state['resume_command']) if self.state['resumable'] else
                 '\nAutomatic resume is unavailable; inspect the diagnostic and choose an authorized repair or user action.')+
                '\nCancel: '+shlex.join(self.state['cancel_command'])+
                '\nThis is a fixed local Python alert; no model response is required.')
        if operation is not None:text=operation.notice(self)
        details=self.state.get('error',{})
        if isinstance(details,dict) and details.get('reason')=='REVIEW_NO_PROGRESS' and 'last_validation' in details:
            text += ('\nReview waiting for correction: '+details['message']+
                     '\nLatest feedback: '+' '.join(details['last_validation']['message'].split())[:400]+
                     '\nSaved judgments: '+details['progress'])
        if self.stage=='basis-decision' and self.state['checkpoint'].get('semantic_review'):
            checkpoint=self.state['checkpoint']
            text+='\nReviewed residual premises '+', '.join(checkpoint['residual_class4'])+' in '+checkpoint['basis']['path']
            text+='\nStatement/type/source review: '+checkpoint['semantic_review']['path']
        if self.state.get('decisions'):
            text+='\nExplicit user choices:\n'+'\n'.join(shlex.join(cmd) for cmd in self.state['decisions'].values())
        if case_deadline_error(self.state.get('error')):
            text+='\nThe explicit whole-case budget is exhausted. Ordinary resume cannot extend it; preserve this checkpoint or explicitly cancel. Any continuation needs a separately authorized budget and supported checkpoint.'
        notify=operation.notify if operation is not None and self.notify is queue_notification else self.notify
        if fingerprint:
            text+='\nMatching alerts may be grouped for five minutes. Inspect each pause with '+shlex.join(
                [*self.state['resume_command'][:3],'errors',str(self.root)])
        try:result = notify(owner, text)
        except Exception as error:result = {'status':'PENDING', 'reason':redact(str(error))}
        self.state['notification'] = {**result, 'attempts':self.notification_attempts, 'at_utc':execution.now()}
        if fingerprint and result['status']=='QUEUED':self.state['notification']['fingerprint']=fingerprint
        self.persist()

    def pause(self, error, *, retries=0, resumable=True, checkpoint=None, decisions=(), operation=None,
              wait_for_control=True, stage_deadline=None):
        """Save an incident and wait only when the caller needs a live control path."""
        if not wait_for_control and (resumable or decisions or operation is not None):
            raise ValueError('A live control path requires a waiting owner')
        incident = uuid.uuid4().hex
        self.operation=operation
        details = ({'exception_type':type(error).__name__, 'message':str(error),
                    'traceback':''.join(traceback.format_exception(error))}
                   if isinstance(error, BaseException) else error)
        entry = Path(__file__).with_name('yui.py')
        self.state = {'version':VERSION, 'incident':incident, 'state':'PAUSED_ERROR',
            'stage':self.stage, 'root':str(self.root), 'logs':str(self.logs),
            'owner_process':(dict(self.recorder.state.get('controller',{})) if operation and self.recorder else execution.identity(os.getpid())), 'at_utc':execution.now(),
            'fault':remote_retry.diagnose(error), 'error':redact(details), 'retries':retries,
            'resumable':resumable, 'checkpoint':redact(checkpoint or {}),
            'requires_job_binding':self.requires_job, 'job_binding':self.job_binding,
            'cleanup_authorized':False, 'notification':{'status':'PENDING'},
            'resume_command':[sys.executable, '-B', str(entry), 'resume-error', str(self.root), '--incident', incident],
            'cancel_command':[sys.executable, '-B', str(entry), 'cancel', str(self.root)]}
        if not wait_for_control:self.state['wait_for_control']=False
        if self.stage=='source-material':
            self.state['resume_command']=[sys.executable,'-B',str(entry),'supply-material',str(self.root),'--incident',incident,'--file','<attached-file>']
        gap = self.stage=='gap-decision' and tuple(decisions)==('continue','stop')
        if decisions:
            basis_choices=set(decisions)=={'stop','continue','accept-conditional'} and self.stage=='basis-decision'
            if resumable or not (gap or basis_choices or set(decisions)=={'deliver-actual','recheck','reset-translation'}):
                raise ValueError('Only explicit B-final, class-4 basis or GAP user decisions are supported')
            command=self.stage if gap or basis_choices else 'final-decision'
            self.state['decisions']={action:[sys.executable,'-B',str(entry),command,str(self.root),
                '--incident',incident,'--action',action] for action in decisions}
            if gap:self.state['decisions']['continue']+=['--clarification','<NOTE.md>']
            self.state['resume_command']=[sys.executable,'-B',str(entry),'errors',str(self.root)]
        self.notification_attempts = 0
        if operation is not None:operation.bind(self)
        self.persist();self.check_cancel();self.report()
        if self.recorder is not None:
            if self.task:self.recorder.task(self.task, state='PAUSED_ERROR', activity='PAUSED_ERROR', error_state=str(self.path))
            self.recorder.flush(force=True)
        if not wait_for_control:
            self.check_cancel()
            return self.state
        outbox_due = time.monotonic()+60
        seen_controls=set()
        def check_wait():
            self.check_cancel()
            try:
                if (gap or self.stage in {'basis-decision','source-material','lean-dependency'}) and self.recorder is not None:
                    self.recorder.check()
                if stage_deadline is not None and time.monotonic() >= stage_deadline:
                    raise GapWaitDeadline('The author stage budget is exhausted while waiting for a GAP decision')
            except TimeoutError:
                self.state.update(state='EXPIRED',expired_at_utc=execution.now())
                self.persist()
                raise

        while True:
            check_wait()
            if operation is not None and operation.tick(self):return self.state
            control = self.logs/'error-control'/(incident+'.json')
            try:request = json.loads(control.read_text()) if control.is_file() else {}
            except (OSError, ValueError):request = {}
            if gap and (control.exists() or control.is_symlink()):
                from gap_exchange import read_decision, verify_incident
                key=json.dumps(request,sort_keys=True)
                if key in seen_controls:
                    self.wait(1);continue
                try:
                    if control.resolve()!=control:raise ValueError('Decision control escaped its incident')
                    verify_incident(self.state)
                    self.clarification=read_decision(self.state,request)
                except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as error:
                    seen_controls.add(key)
                    message=redact(str(error))
                    if self.state.get('decision_rejected') != message:
                        self.state['decision_rejected']=message;self.persist()
                    request={}
                else:
                    check_wait()
            if request.get('incident')==incident and request.get('action') in decisions:
                if not gap:validate_context(self.root,self.job_binding,self.requires_job)
                if self.stage=='basis-decision':
                    verify_basis_choice(self.state['checkpoint'])
                previous=self.state.copy()
                self.state.update(state='USER_DECIDED',control=request,decided_at_utc=execution.now())
                try:self.persist(required=gap)
                except OSError:
                    self.state=previous;self.persist();self.wait(1);continue
                if self.recorder is not None and self.task:
                    self.recorder.task(self.task,state='RUNNING',activity='USER_DECIDED')
                    self.recorder.flush(force=True)
                return self.state
            if request.get('incident') == incident and request.get('action') == 'resume' and resumable:
                key=request.get('id') or json.dumps(request,sort_keys=True)
                if key in seen_controls:
                    self.wait(1);continue
                seen_controls.add(key)
                try:
                    validate_context(self.root,self.job_binding,self.requires_job)
                    if self.stage=='source-material':
                        from material_exchange import received
                        received(self.logs,incident,self.job_binding)
                    elif self.stage=='lean-dependency':
                        from controller_common import verify_bindings
                        verify_bindings([self.state['checkpoint']['import_diagnostic']])
                except (OSError,ValueError,KeyError) as error:
                    self.state['resume_rejected']=redact(str(error));self.persist()
                    self.wait(1);continue
                self.state.update(state='RESUMED', resumed_at_utc=execution.now(), control=request)
                self.persist()
                path=self.logs/'error-incidents'/(incident+'.json')
                if path.is_file():
                    import hashlib
                    self.resumed.append({'path':str(path),'sha256':hashlib.sha256(path.read_bytes()).hexdigest()})
                if self.recorder is not None and self.task:
                    self.recorder.task(self.task, state='RUNNING', activity='ERROR_RESUMED')
                    self.recorder.flush(force=True)
                return self.state
            if request and not resumable and operation is None:
                self.state['resume_rejected'] = 'Verified software repair and an explicit supported checkpoint are required; no blind phase replay'
                self.persist()
            if time.monotonic() >= outbox_due:
                self.report();outbox_due = time.monotonic()+60
            self.wait(1)


def gate_for(stage):
    gate = getattr(stage, '_fault_gate', None)
    if gate is None:
        gate = Gate(stage.logs, recorder=getattr(stage, 'execution', None),
                    task=getattr(stage, 'execution_task', None), stage=getattr(stage, 'mode', None))
        stage._fault_gate = gate
    return gate


def incident_records(root, *, archived=None):
    """Read only error metadata; never traverse runtime snapshots or arguments."""
    rows=[]
    for directory, children, files in os.walk(Path(root).resolve()):
        children[:] = [n for n in children if n not in {'runtime','harness-snapshot','.git'}]
        name=archived+'.json' if archived else 'error-state.json'
        if name not in files or (archived and Path(directory).name!='error-incidents'):continue
        path=Path(directory)/name
        if archived and path.is_symlink():continue
        try:value=json.loads(path.read_text())
        except (OSError, ValueError):continue
        if isinstance(value,dict):rows.append({**value, 'path':str(path)})
    return rows


def pending(root):
    return [row for row in incident_records(root) if row.get('state')=='PAUSED_ERROR']


def resume(root, incident):
    matches=[row for row in pending(root) if row['incident']==incident]
    if len(matches)!=1:raise ValueError('Select exactly one current paused incident from errors RUN')
    row=matches[0]
    root=Path(root).resolve()
    if Path(row['root']).resolve()!=root or not Path(row['logs']).resolve().is_relative_to(root):
        raise ValueError('Error checkpoint escapes its explicitly selected run')
    if row.get('stage')=='source-material':
        raise ValueError('Use supply-material with the received attachment for this incident')
    if row.get('stage')=='gap-decision':
        raise ValueError('Use gap-decision on this live GAP report')
    if not row.get('resumable'):
        if case_deadline_error(row.get('error')):
            raise ValueError('The whole-case budget is exhausted; ordinary resume cannot extend it')
        raise ValueError('This checkpoint needs an explicit supported user action or verified repair; automatic phase replay is unsupported')
    if not row.get('owner_process') or not execution.same_process(row['owner_process']):
        raise ValueError('Paused owner process has exited or changed; do not silently start a new attempt')
    validate_context(root,row.get('job_binding'),row.get('requires_job_binding',False))
    path=Path(row['logs'])/'error-control'/(incident+'.json')
    execution.atomic(path, {'incident':incident, 'action':'resume', 'requested_at_utc':execution.now(), 'id':uuid.uuid4().hex})
    return {'status':'RESUME_REQUESTED', 'incident':incident, 'root':str(root)}


def final_decision(root,incident,action):
    """Request one human-selected B-final action; never decides mathematical truth."""
    root=Path(root).resolve();matches=[r for r in pending(root) if r['incident']==incident]
    if len(matches)!=1:raise ValueError('Select exactly one current B-final incident')
    row=matches[0]
    if row.get('stage')=='gap-decision' or action not in row.get('decisions',{}) or Path(row['root']).resolve()!=root:
        raise ValueError('This checkpoint does not authorize that final decision')
    logs=Path(row['logs']).resolve()
    if not logs.is_relative_to(root) or not execution.same_process(row.get('owner_process',{})):
        raise ValueError('Final decision owner has exited or changed')
    validate_context(root,row.get('job_binding'),row.get('requires_job_binding',False))
    if row.get('stage')=='basis-decision':
        verify_basis_choice(row['checkpoint'])
    path=logs/'error-control'/(incident+'.json')
    request={'incident':incident,'action':action,'requested_at_utc':execution.now(),'id':uuid.uuid4().hex}
    publish_decision(path, request)
    return {'status':'USER_DECISION_REQUESTED','incident':incident,'action':action,'root':str(root)}


def publish_decision(path, request):
    path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_name('.decision-'+request['id']+'.tmp')
    try:
        temporary.write_text(json.dumps(request)+'\n')
        # Publish complete bytes once. Simultaneous stop/continue must never replace a winner.
        try:os.link(temporary,path)
        except FileExistsError as error:
            raise ValueError('A decision was already requested for this incident') from error
    finally:temporary.unlink(missing_ok=True)


def cancel_paused(root):
    root=Path(root).resolve();rows=pending(root)
    if not rows or any(Path(row['root'])!=root or not row.get('owner_process')
                       or not execution.same_process(row['owner_process']) for row in rows):
        raise ValueError('No matching live owned error checkpoint at the selected path')
    execution.atomic(root/'cancel-request.json',{'external_cancel':True,'id':uuid.uuid4().hex,
        'requested_at_utc':execution.now()})
    return {'status':'CANCEL_REQUESTED','runs':[str(root)]}
