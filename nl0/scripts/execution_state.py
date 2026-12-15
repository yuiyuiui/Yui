"""Case-local execution snapshots and scoped cancellation. No model calls."""
from __future__ import annotations

import contextlib
import contextvars
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone


_scope = contextvars.ContextVar('yui_execution_scope', default=(None, None))
STALE_HEARTBEAT_SECONDS = 15
LAUNCH_MARKERS = ('case-launch-pending.json', 'batch-launch-pending.json')


class Cancelled(Exception):
    """An explicit external stop, never a model deadline or mathematical gap."""


def gap_stop_outcome(recorder):
    receipt = recorder.state.get('gap_stop') if recorder is not None else None
    if receipt is None:return {}
    return {'task_outcome':'USER_STOPPED_ON_GAP_REPORT','stop_reason':'USER_STOPPED_ON_GAP_REPORT',
            'gap_decision':receipt}


class ProcessIdentityUnconfirmed(RuntimeError):
    """A launched child has no fresh, complete OS start identity yet."""
    fault_code='PROCESS_IDENTITY_UNCONFIRMED'


class LaunchBlocked(RuntimeError):
    """A run could not be reserved for a new child."""


class CaseDeadlineExceeded(TimeoutError):
    """The shared case wall budget expired; this is not an external cancel."""


def now():
    return datetime.now(timezone.utc).isoformat()


def atomic(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def identity(pid):
    """PID plus OS process-start identity; never authorize a signal by PID alone."""
    try:
        from process_queries import query, started
        def parse(result):
            if result.returncode or not result.stdout.strip():return None
            return {'pid':int(pid),'started':started(result.stdout),'pgid':os.getpgid(int(pid))}
        return query(['ps', '-p', str(int(pid)), '-o', 'lstart='],parse,check=False)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def same_process(record):
    current = identity(record['pid'])
    return current is not None and matches_identity(record, current)


def matches_identity(record, current):
    return (all(current.get(k) == record.get(k) for k in ('pid', 'pgid'))
            and isinstance(record.get('started'), str) and bool(record['started'])
            and isinstance(current.get('started'), str)
            and ' '.join(current.get('started', '').split()) == ' '.join(record['started'].split()))


@contextlib.contextmanager
def launch_intent(roots, marker):
    """Publish uncertainty before Popen, then check the cleaner's lock."""
    if marker not in LAUNCH_MARKERS:
        raise ValueError('Invalid launch marker')
    token = uuid.uuid4().hex
    acquired = []
    try:
        for root in sorted({Path(root) for root in roots}):
            path = root/marker
            try:
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError as error:
                raise LaunchBlocked('Another launch is pending for '+str(root)) from error
            acquired.append(path)
            with os.fdopen(fd, 'w') as handle:
                json.dump({'token': token}, handle)
            if (root/'.cleanup.lock').exists() or (root/'cancel-request.json').exists() or not (root/'job.json').is_file():
                raise LaunchBlocked('The run is being cancelled or cleaned: '+str(root))
        yield token
    except BaseException:
        for path in acquired:
            path.unlink(missing_ok=True)
        raise


def finish_launch(root, marker, token):
    """Only the launcher or its acknowledging child may release the fence."""
    if not token:
        return
    path = Path(root)/marker
    try:
        if json.loads(path.read_text()) == {'token': token}:
            path.unlink(missing_ok=True)
    except FileNotFoundError:
        return


def pending_launches(root):
    return [path for path in (Path(root)/name for name in LAUNCH_MARKERS)
            if path.is_symlink() or path.exists()]


def observe_launched_child(process, *, lookup=None):
    """Use the held child handle to bridge a missing OS identity at exit."""
    if process.poll() is not None:
        return None
    record = (lookup or identity)(process.pid)
    if record is None:
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(timeout=.2)
    return record


def unregistered_group_exited(process):
    if process.poll() is None:
        return False
    try:
        members, _ = remaining_processes({'pid':process.pid,'pgid':process.pid}, process_table())
        return not members
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def process_table():
    """A fresh bounded snapshot; only transient query timeouts are retried."""
    from process_queries import query, started
    def parse(result):
        rows = {}
        for line in result.stdout.splitlines():
            parts = line.split(None, 3)
            if len(parts) != 4: raise ValueError('Incomplete OS process identity')
            pid, pgid = map(int, parts[:2])
            if pid in rows or pid < 0 or pgid < 0:raise ValueError('Invalid OS process identity')
            rows[pid] = {'pid':pid, 'pgid':pgid, 'stat':parts[2], 'started':started(parts[3])}
        if os.getpid() not in rows: raise ValueError('Incomplete OS process snapshot')
        return rows
    return query(['ps','-ax','-o','pid=,pgid=,stat=,lstart='],parse)


def remaining_processes(record, table):
    """Return live members and whether current identities authorize their signals.

    A private group's surviving known member anchors ownership after its leader
    exits. An unrecognized orphan group is reported but never signalled. A new
    leader with another start identity positively establishes numeric PGID reuse.
    """
    pgid = record.get('pgid')
    if pgid is None: return [], bool(record.get('reaped_pid_only'))
    if pgid != record['pid']:
        row = table.get(record['pid'])
        if (row and isinstance(record.get('started'),str) and record['started']
                and ' '.join(row['started'].split())!=' '.join(record['started'].split())):
            return [], True
        return ([row], matches_identity(record, row)) if row and not row['stat'].startswith('Z') else ([], True)
    leader = table.get(pgid)
    if (leader and leader['pgid'] == pgid and isinstance(record.get('started'),str) and record['started']
            and not matches_identity(record, leader)):
        return [], True
    members = [p for p in table.values() if p['pgid'] == pgid and not p['stat'].startswith('Z')]
    known = [record, *record.get('group_members', [])]
    authorized = not members or any(matches_identity(old, member) for old in known for member in members)
    if authorized:
        identities = {(p['pid'], p['started'], p['pgid']):p for p in record.get('group_members', [])}
        identities.update({(p['pid'], p['started'], p['pgid']):{k:p[k] for k in ('pid','started','pgid')} for p in members})
        record['group_members'] = list(identities.values())
    return members, authorized


def capture_process(process, *, private_group=False):
    record = identity(process.pid)
    if record is None:
        # The child can disappear from ps before its exit is waitable. Only the
        # held child handle can bridge that gap; the caller still owns its pipes.
        try:
            process.wait(timeout=0.2)
        except subprocess.TimeoutExpired:
            raise ProcessIdentityUnconfirmed('Cannot establish child process ownership') from None
        record={'pid':process.pid,'started':None,'pgid':process.pid if private_group else None}
        # A reaped PID-only child owns no private group. Group-owning callers
        # explicitly opt in so even a fast-exiting leader still requires inspection.
        if not private_group:record['reaped_pid_only']=True
    try:remaining_processes(record, process_table())
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        record['cleanup_uncertainty']=type(error).__name__+': '+str(error)
    return record


def cleanup_pending(record, table):
    members, authorized = remaining_processes(record, table)
    return bool(members) or not authorized


def terminate_owned(process, record, grace=1):
    """Reap the parent and confirm its owned group, without signalling reused IDs."""
    record.pop('cleanup_uncertainty', None)
    if record['pid'] == os.getpid(): return False
    if process.poll() is None and not same_process(record):
        # A child can enter its OS exit state between poll() and ps readback.
        # Waiting on this Popen handle cannot signal a reused or foreign PID.
        try: process.wait(timeout=grace)
        except subprocess.TimeoutExpired: return False
        if process.poll() is None: return False
    try:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            members, authorized = remaining_processes(record, process_table())
            if not authorized:
                record['cleanup_uncertainty'] = 'Live group ownership could not be established'
                return False
            for member in members:
                if member['pid'] == os.getpid(): return False
                if same_process(member):
                    try: os.kill(member['pid'], sig)
                    except ProcessLookupError: pass
            until = time.monotonic()+grace
            while True:
                process.poll()  # Reap the registered parent independently of its members.
                members, authorized = remaining_processes(record, process_table())
                if authorized and not members and process.poll() is not None: return True
                if not authorized or time.monotonic() >= until: break
                time.sleep(min(.05, max(0, until-time.monotonic())))
        record['cleanup_uncertainty'] = 'Owned group termination was not confirmed'
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        record['cleanup_uncertainty'] = type(error).__name__+': '+str(error)
    return False


@contextlib.contextmanager
def activate(recorder, task=None):
    token = _scope.set((recorder, task))
    try: yield
    finally: _scope.reset(token)


def current():
    return _scope.get()


def request_cancel(directory, task=None):
    directory = Path(directory).resolve()
    status = json.loads((directory/'execution-status.json').read_text())
    if task is not None and task not in status['tasks']:
        raise ValueError('Unknown task in this run')
    name = 'stop.json' if task is None else hashlib.sha256(task.encode()).hexdigest()+'.json'
    path = directory/'control'/name
    request = {'run_id': status['run_id'], 'task': task, 'requested_at_utc': now()}
    if path.exists():
        prior = json.loads(path.read_text())
        if prior['run_id'] == request['run_id'] and prior['task'] == task: return prior
        raise ValueError('Preserve cancellation from a different run')
    atomic(path, request)
    return request


def inspect(directory):
    value = json.loads((Path(directory)/'execution-status.json').read_text())
    try:
        table = process_table()
        residual = [p for p in value['processes'].values() if cleanup_pending(p, table)]
        uncertainty = None
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        residual = list(value['processes'].values())
        uncertainty = type(error).__name__+': '+str(error)
    value['inspection'] = {'at_utc': now(), 'controller_identity_matches': same_process(value['controller']),
        'residual_owned_processes': residual, 'process_inspection_error':uncertainty}
    if value['controller']['state'] == 'RUNNING' and not value['inspection']['controller_identity_matches']:
        value['inspection']['state'] = 'STALE_UNKNOWN_CLEANUP'
    elif value['controller']['state']=='RUNNING':
        age=(datetime.now(timezone.utc)-datetime.fromisoformat(value['controller_heartbeat_at_utc'])).total_seconds()
        if age>STALE_HEARTBEAT_SECONDS:value['inspection']['state']='STALE_HEARTBEAT'
    return value


class Recorder:
    def __init__(self, root, case_id, configuration, *, phase='proof', time_budget_seconds=None, absolute_deadline=None):
        import project_config
        lean = json.loads(project_config.source().read_bytes())['lean']
        limit = project_config.lean_process_limit(lean)
        self._lean_slots = threading.BoundedSemaphore(limit)
        self._lean_capacity = limit
        self.retained_stages = []
        self.resource_cleanup_errors = []
        self.root = Path(root).resolve(); self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root/'execution-status.json'
        if self.path.exists(): raise ValueError('Preserve the existing run; use a new output directory')
        self.lock = threading.RLock(); self.write_lock = threading.Lock()
        self.done = threading.Event(); self.dirty = True
        self.started = time.monotonic(); self.last_write = 0.; self._heartbeat = 0.
        time_budget_seconds = __import__('runtime_config').time_limit(time_budget_seconds)
        started_utc=datetime.now(timezone.utc)
        deadline_utc=started_utc+timedelta(seconds=time_budget_seconds) if time_budget_seconds is not None else None
        if absolute_deadline is not None:
            inherited=datetime.fromisoformat(absolute_deadline.replace('Z','+00:00'))
            if deadline_utc is None or inherited.tzinfo is None:
                raise ValueError('An inherited case deadline requires a bounded budget and UTC timestamp')
            deadline_utc=min(deadline_utc,inherited)
        self.deadline=self.started+(deadline_utc-started_utc).total_seconds() if deadline_utc else None
        self._cancel_all = threading.Event(); self._cancel_tasks = set(); self._control_seen = set()
        self._handles = {}; self._native_usage = {}
        self._usage_errors = []; self._signals = {}; self._locals = threading.local()
        owner = identity(os.getpid())
        if owner is None: raise RuntimeError('Cannot establish controller process identity')
        profile = __import__('runtime_config').model_profile(phase)
        self.state = {'schema_version': 'yui-execution-1', 'case_id': case_id, 'run_id': str(uuid.uuid4()),
            'started_at_utc':started_utc.isoformat(),'updated_at_utc': now(), 'controller_heartbeat_at_utc': now(),
            'controller': {**owner, 'ppid': os.getppid(), 'state': 'RUNNING'}, 'phase': phase,
            'bindings': {}, 'model': {'id':profile['id'],'effort':profile['reasoning_effort'],'speed':profile['speed']}, 'model_selection':profile,
            'concurrency': {**configuration, 'lean_max_processes':limit, 'active_model_stages':0,'observed_peak_model_stages':0,
                'roles': {}, 'proof_limit_scope': 'Auto uses the current R/T node count; explicit N caps each separate phase'},
            'tasks': {}, 'processes': {}, 'usage': {},
            'cancellation': {'requests':[], 'cleanup':'NOT_REQUESTED'}, 'result': {'status':'RUNNING'}}
        self.state['time_budget'] = {'scope':'whole_case_wall_clock','seconds':time_budget_seconds,
                                    'expired':False}
        if deadline_utc is not None:self.state['time_budget']['deadline_at_utc']=deadline_utc.isoformat()
        self.owner_lock = self.root/'.execution-owner.lock'
        fd = os.open(self.owner_lock, os.O_WRONLY|os.O_CREAT|os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w') as handle: json.dump({'run_id': self.state['run_id'], **owner}, handle)
        self.flush(force=True)
        self.thread = threading.Thread(target=self._loop, daemon=True); self.thread.start()

    def _loop(self):
        while not self.done.wait(.1):
            self.poll_control()
            self.flush_progress()

    def flush_progress(self, *, force=False):
        """A missing progress snapshot does not invalidate accepted work."""
        for _ in range(2 if force else 1):
            try:
                self.flush(force=force)
                return
            except OSError as error:
                with self.lock:
                    prior = self.state.get('observation_write', {})
                    self.state['observation_write'] = {
                        'failures':prior.get('failures', 0)+1,
                        'last_failure_at_utc':now(), 'error':type(error).__name__+': '+str(error)}
                    self.dirty = True

    def poll_control(self):
        for path in (self.root/'control').glob('*.json'):
            if path.name in self._control_seen: continue
            try: value = json.loads(path.read_text())
            except (OSError, ValueError): continue
            if value.get('run_id') != self.state['run_id']: continue
            task = value.get('task')
            with self.lock:
                if path.name in self._control_seen:continue
                if task is not None and task not in self.state['tasks']: continue
                self._control_seen.add(path.name)
                if task is None: self._cancel_all.set()
                else: self._cancel_tasks.add(task)
                self.state['cancellation']['requests'].append(value)
                self.state['cancellation']['cleanup'] = 'REQUESTED'
                for key,row in self.state['tasks'].items():
                    if (task is None or key==task) and row['state'] in {'PENDING','RUNNING'}:
                        row['state']='CANCEL_REQUESTED'
                self.dirty = True
            self.flush(force=True)

    def cancelled(self, task=None):
        self.poll_control()
        if self._cancel_all.is_set():return True
        with self.lock:
            seen=set()
            while task is not None and task not in seen:
                if task in self._cancel_tasks:return True
                seen.add(task)
                task=self.state['tasks'].get(task,{}).get('parent_task')
        return False

    def check(self, task=None):
        if self.cancelled(task): raise Cancelled('External cancellation requested for this run/task')
        self.remaining()

    def remaining(self, limit=None):
        if self.deadline is None:
            return limit
        left = self.deadline-time.monotonic()
        if left <= 0:
            with self.lock:
                self.state['time_budget']['expired'] = True
                self.dirty = True
            raise CaseDeadlineExceeded('The shared whole-case wall-clock budget is exhausted')
        return min(left,limit) if limit is not None else left

    def update(self, **values):
        with self.lock: self.state.update(values); self.dirty = True

    def task(self, key, **values):
        with self.lock:
            row = self.state['tasks'].setdefault(key, {'id':key,'state':'PENDING','queued_at_utc':now(),
                'attempt_id':self.state['run_id']+':'+key})
            previous=row.get('usage_ledger')
            if previous and values.get('usage_ledger',previous)!=previous:
                ledgers=self.state.setdefault('archived_usage_ledgers',[])
                if previous not in ledgers:ledgers.append(previous)
            if 'activity' in values and (values['activity'] != row.get('activity')
                    or values.get('attempt_id',row['attempt_id']) != row['attempt_id']):
                row['activity_since_utc'] = now()
            row.update(values); self.dirty = True

    def target_checked(self, task, result, *, source):
        fields = ('candidate', 'status', 'exit_code', 'timed_out', 'error_kind', 'native_reused')
        self.task(task,last_target_check={'at_utc':now(),'source':source,
            **{key:result[key] for key in fields if key in result}})

    def record_stage(self, task, logs, result):
        """Retain each immutable stage's health independently of role/usage reuse."""
        path = Path(logs).resolve()/'result.json'
        binding = {'path':str(path), 'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}
        summary = {k:result.get(k) for k in ('status','task_outcome','stop_reason','execution_health',
            'identity_and_input_boundary_verified','execution_fault','acceptance_scope')}
        with self.lock:
            history = self.state.setdefault('stage_history', {})
            entry = {'task':task, 'record':binding, 'summary':summary}
            if str(path) in history and history[str(path)] != entry:
                raise ValueError('Recorded stage health evidence changed')
            history[str(path)] = entry
            self.task(task, stage_result=summary)
            self.dirty = True

    def deadline_result(self, error):
        from execution_health import budget_outcome
        with self.lock:
            history = deepcopy(list(self.state.get('stage_history', {}).values()))
            recorded = {row['task'] for row in history}
            stages = [row['summary'] for row in history]
            stages += [deepcopy(row['stage_result']) for task,row in self.state['tasks'].items()
                       if task not in recorded and row.get('stage_result')]
        for entry in history:
            binding = entry['record']
            try: unchanged=hashlib.sha256(Path(binding['path']).read_bytes()).hexdigest()==binding['sha256']
            except OSError: unchanged=False
            if not unchanged:
                entry['summary'].update(execution_health='FAULT', execution_fault='Bound stage result changed or disappeared')
        return {'status':'UNFINISHED', 'stop_reason':'CASE_DEADLINE', 'error':str(error),
                'task_outcome':budget_outcome(stages), 'stage_health_evidence':history}

    def activity(self, key, activity):
        if key is not None: self.task(key, activity=activity, last_activity_at_utc=now())

    @contextlib.contextmanager
    def lean_slot(self, task):
        """Admit one native call, including checks outside model slots."""
        from lean_timeout_policy import stage_remaining
        def retain():
            # An unconfirmed child still owns this permit. Other slots remain usable.
            nonlocal acquired
            with self.lock:
                self._lean_capacity -= 1
            acquired = False

        acquired = self._lean_slots.acquire(blocking=False)
        try:
            if not acquired:
                self.activity(task, 'WAITING_FOR_LEAN_SLOT')
                try:
                    while not acquired:
                        self.check(task)
                        delay = self.remaining(.1)
                        left = stage_remaining()
                        if not self._lean_capacity:
                            raise LaunchBlocked('No Lean slot has confirmed process cleanup')
                        acquired = self._lean_slots.acquire(timeout=min(delay, left) if left is not None else delay)
                finally:
                    self.activity(task, 'CONTROLLER_CHECK')
            self.check(task)
            stage_remaining()
            yield retain
        finally:
            if acquired:
                self._lean_slots.release()

    def model_configuration(self, role, configuration):
        with self.lock:
            c = self.state['concurrency']
            row = c['roles'].setdefault(role, {'active': 0, 'observed_peak': 0})
            row['configuration'] = dict(configuration)
            if role in {'audit_r', 'proof'}:
                c.update(configuration)
                c['resolved_role'] = role
            self.dirty = True

    def model_slot(self, delta, *, role='unspecified'):
        with self.lock:
            c = self.state['concurrency']
            roles = c['roles']
            phase_roles={'proof','preparation_review','audit_r'}
            if delta > 0 and role in phase_roles:
                if any(roles.get(other,{}).get('active',0) for other in phase_roles-{role}):
                    raise ValueError('Model phases cannot overlap in the same case')
                if role == 'preparation_review' and roles.get(role, {}).get('active', 0):
                    raise ValueError('Only one preparation/review context may execute per case')
            row = roles.setdefault(role, {'active': 0, 'observed_peak': 0})
            if row['active'] + delta < 0: raise ValueError('Model slot underflow')
            row['active'] += delta
            row['observed_peak'] = max(row['observed_peak'], row['active'])
            c['active_model_stages'] += delta
            c['observed_peak_model_stages'] = max(c['observed_peak_model_stages'],c['active_model_stages'])
            self.dirty = True

    def register_process(self, process, kind, task=None, *, private_group=False):
        record = capture_process(process, private_group=private_group)
        key = str(process.pid)
        with self.lock:
            self._handles[key] = process
            self.state['processes'][key] = {**record,'kind':kind,'task':task,'state':'ACTIVE' if process.poll() is None else 'EXITED',
                'run_id':self.state['run_id'],'registered_at_utc':now()}
            self.dirty = True
        return record

    def process_finished(self, process):
        with self.lock:
            row = self.state['processes'].get(str(process.pid))
            if row and process.poll() is not None:
                row.update(state='EXITED',exit_code=process.returncode,finished_at_utc=now()); self.dirty=True

    def stop_process(self, process):
        with self.lock: record = dict(self.state['processes'][str(process.pid)])
        confirmed = terminate_owned(process, record)
        with self.lock:
            row = self.state['processes'][str(process.pid)]
            row.update({k:record[k] for k in ('group_members','cleanup_uncertainty') if k in record})
            if confirmed: row.pop('cleanup_uncertainty', None)
            self.dirty = True
        self.process_finished(process)
        return confirmed

    def native_event(self, task, stage, method, usage=None):
        with self.lock:
            self.dirty=True
        if task:
            values={'last_transport_event_at_utc':now()}
            if method.startswith(('item/','rawResponseItem/')):
                values.update(last_model_event_at_utc=now(),last_substantive_model_event_at_utc=now())
            self.task(task,**values)
        if usage is not None:
            with self.lock:
                self._native_usage[str(Path(stage).resolve())]=usage
                self.state['usage']['accounting_source']='native_cumulative_stage_deltas'
                self.state['usage']['usage_last_observed_at_utc']=now();self.dirty=True



    def lean_started(self, task, file):
        check_id=uuid.uuid4().hex
        source=Path(file).read_bytes()
        source_path=self.root/'native-checks'/(check_id+'.lean')
        source_path.parent.mkdir(parents=True,exist_ok=True)
        source_path.write_bytes(source)
        row={'check_id':check_id,'state':'CHECKING','started_at_utc':now(),
            'source_sha256':hashlib.sha256(source).hexdigest(),'source_path':str(source_path),
            'log_path':str(self.root/'native-checks'/(check_id+'.json'))}
        if task:self.task(task,current_lean_check=row,activity='LEAN_CHECKING')
        else:self.update(current_lean_check=row)
        return row

    def lean_finished(self, task, check, result):
        if check.get('source_path'):
            result.update(source_path=check['source_path'],source_sha256=check['source_sha256'])
        atomic(check['log_path'],result)
        summary={**check,'state':'FINISHED','finished_at_utc':now(),
            **{k:result.get(k) for k in ['exit_code','wall_seconds','cancelled',
                                        'timed_out','error_kind','timeout_seconds','timeout_scope']}}
        if task:self.task(task,current_lean_check=None,latest_lean_check=summary,activity='CONTROLLER_CHECK')
        else:self.update(current_lean_check=None,latest_lean_check=summary)

    def flush(self, force=False):
        # One writer takes its snapshot after acquiring this lock: an older
        # ordinary snapshot can never overwrite a newer final/stop snapshot.
        with self.write_lock:
            with self.lock:
                mono=time.monotonic(); heartbeat=mono-self._heartbeat>=5
                if not force and (mono-self.last_write<1 or not (self.dirty or heartbeat)): return
                if heartbeat:
                    self.state['controller_heartbeat_at_utc']=now();self._heartbeat=mono
                keys=('input_tokens','output_tokens','total_tokens','cached_input_tokens','reasoning_tokens')
                totals={k:sum(x[k] for x in self._native_usage.values()) for k in keys} if self._native_usage else None
                self.state['usage'].update(status='PARTIAL' if totals else 'UNKNOWN',
                    confirmed_tokens=totals,requests=None,requests_with_usage=None,
                    in_flight_or_unreported_requests=None,errors=list(self._usage_errors))
                states=['PENDING','RUNNING','WAITING_REVIEW','PAUSED_ERROR','LOCAL_CHECKED','UNFINISHED','BLOCKED','REPAIR_WAIT','CANCEL_REQUESTED','CANCELLED','FINISHED']
                self.state['counts']={s:sum(t['state']==s for t in self.state['tasks'].values()) for s in states}
                groups=self.state.get('proof_group_sizes')
                proof_counts=dict.fromkeys(states,0)
                for key,row in self.state['tasks'].items():
                    if row.get('role')=='proof' and row['state'] in proof_counts:
                        proof_counts[row['state']] += groups.get(key,0) if groups is not None else 1
                self.state['proof_counts']=proof_counts
                self.state['updated_at_utc']=now();self.state['elapsed_seconds']=mono-self.started
                snapshot=deepcopy(self.state);self.last_write=mono;self.dirty=False
            try: atomic(self.path,snapshot)
            except BaseException:
                with self.lock: self.dirty=True
                raise

    @contextlib.contextmanager
    def signals(self):
        if threading.current_thread() is not threading.main_thread():
            yield; return
        def stop(signum, frame): request_cancel(self.root)
        previous={s:signal.getsignal(s) for s in (signal.SIGINT,signal.SIGTERM)}
        for s in previous:signal.signal(s,stop)
        try:yield
        finally:
            for s,handler in previous.items():signal.signal(s,handler)

    def close(self, status, **result):
        if status=='DIFFERENT_RESULT_DELIVERED':
            from translation_reset import authorization
            authorization(result['outcome']['user_decision'],'deliver-actual')
        if status=='STOPPED_BY_USER':
            from case_outcomes import verify_basis_decision
            verify_basis_decision(self.root,result['outcome']['user_decision'],'stop')
        if status=='PAUSED_ERROR':
            from case_outcomes import saved_pause
            from controller_common import bind
            if not saved_pause(self.root,{'job':bind(self.root/'job.json'),'result':result.get('outcome')}):
                raise ValueError('An exited case pause needs its saved incident')
        self.retained_stages=[(s,g) for s,g in self.retained_stages if not getattr(s,'_resources_released',False)]
        authorization=('USER_CANCELLED' if status in {'CANCELLED','DIFFERENT_RESULT_DELIVERED','STOPPED_BY_USER'} else 'WORKFLOW_FINALIZED'
            if status in {'WORKFLOW-PASSED','WORKFLOW-CONDITIONAL','AUDIT-B-PASSED','AUDIT-B-CONDITIONAL'}
            else 'AUDIT_A_FINALIZED' if status in {'DRAFT-AUDIT-PASSED','DRAFT-AUDIT-CONDITIONAL'}
            else 'CASE_PAUSED' if status=='PAUSED_ERROR' else None)
        if authorization is None and (self.retained_stages or self._handles):
            table = process_table()
            pending = any(cleanup_pending(row, table) for row in self.state['processes'].values())
            if self.retained_stages or pending:
                raise ValueError('Unfinished/error status cannot authorize retained workflow cleanup')
        if authorization:self.release_retained('all',authorization)
        self.done.set();self.thread.join(timeout=2)
        residual=[]
        try:table=process_table() if self._handles else {}
        except (OSError,ValueError,subprocess.SubprocessError):table=None
        for key,process in list(self._handles.items()):
            row=self.state['processes'][key]
            if table is None:
                row['cleanup_uncertainty']='Final process snapshot failed';residual.append(int(key))
            elif cleanup_pending(row,table) or process.poll() is None:
                if not self.stop_process(process):residual.append(int(key))
            else:row.pop('cleanup_uncertainty',None)
            self.process_finished(process)
        with self.lock:
            ledgers={row['usage_ledger'] for row in self.state['tasks'].values() if row.get('usage_ledger')}|set(self.state.get('archived_usage_ledgers',[]))
            actual={};missing=[];ledger_errors=[]
            for path in sorted(ledgers):
                ledger=Path(path).with_name('usage-ledger.jsonl')
                if not ledger.is_file():missing.append(path);continue
                try:
                    with ledger.open() as stream:
                        for line in stream:
                            row=json.loads(line)
                            actual[row.get('response_id') or row['record_id']]=row['usage']
                except (OSError, ValueError, TypeError, AttributeError, KeyError) as error:
                    ledger_errors.append({'path':str(ledger),'error':type(error).__name__+': '+str(error)})
            if ledgers:
                expected={'native-stage:'+k:v for k,v in self._native_usage.items()}
                matches=actual==expected and not missing and not ledger_errors
                self.state['usage']['final_ledger_reconciliation']={'status':'MATCHED' if matches else 'INCOMPLETE_OR_MISMATCH',
                    'stage_usage_files':sorted(ledgers),'missing_ledgers':missing,'ledger_errors':ledger_errors}
                if not matches:self._usage_errors.append('Final ledger reconciliation incomplete/mismatched')
            self.state['controller']['state']='FINALIZED'
            self.state['result']={'status':status,**result}
            self.state['cancellation'].update(residual_owned_processes=residual,
                resource_cleanup_errors=list(self.resource_cleanup_errors),
                cleanup='UNKNOWN' if residual or self.resource_cleanup_errors else 'CONFIRMED_NO_OWNED_PROCESSES')
        self.flush(force=True)
        self.owner_lock.unlink(missing_ok=True)

    def retain_stage(self, stage, group):
        with self.lock:
            if not any(s is stage for s,_ in self.retained_stages):self.retained_stages.append((stage,group))

    def release_retained(self, group, authorization):
        # The case owner authorizes release at the recorded lifecycle boundary.
        for stage,scope in list(self.retained_stages):
            if group!='all' and scope!=group:continue
            try:stage.release_resources(authorization)
            except Exception as error:
                if authorization!='USER_CANCELLED':raise
                self.resource_cleanup_errors.append({'logs':str(stage.logs),
                    'error':type(error).__name__+': '+str(error),'workspace_preserved':True})
                continue
            self.retained_stages.remove((stage,scope))
