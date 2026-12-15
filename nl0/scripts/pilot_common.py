"""Pinned Lean invocation and the native, offline execution boundary."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
from contextlib import nullcontext
from contextvars import ContextVar
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
from runtime_config import load_lock
from execution_state import current, Cancelled, terminate_owned, capture_process, ProcessIdentityUnconfirmed

# A local author request can span multiple native checks. Only the first launch
# prepares its draft and owns the rollback if no process starts.
before_lean_launch = ContextVar('before_lean_launch', default=None)


def lean_paths(extra: list[Path] = (), *, library_paths=None) -> list[str]:
    import lean_libraries
    __import__('runtime_config').require_environment()
    lock = load_lock()
    ml = Path(lock['mathlib']['local_path'])
    libraries = lean_libraries.paths() if library_paths is None else library_paths
    paths = [str(p) for p in extra] + libraries + [str(ml / '.lake/build/lib/lean')]
    paths += [str((ml / '.lake/packages' / p['name']).resolve() / '.lake/build/lib/lean')
              for p in lock['dependencies']]
    return paths


def lean_env(work: Path, extra: list[Path] = (), *, library_paths=None) -> dict[str, str]:
    lock = load_lock()
    return {'PATH': str(Path(lock['lean']['local_path']) / 'bin') + ':/usr/bin:/bin',
            'HOME': str(work / 'home'), 'TMPDIR': str(work / 'tmp'),
            'LEAN_PATH': ':'.join(lean_paths(extra,library_paths=library_paths)), 'LANG': 'en_US.UTF-8'}


def sandbox_profile(work: Path, *, library_paths=None) -> str:
    import lean_libraries
    lock = load_lock()
    ml = Path(lock['mathlib']['local_path'])
    roots = [Path(lock['lean']['local_path']), ml]
    roots += [Path(p) for p in (lean_libraries.paths() if library_paths is None else library_paths)]
    roots += [(ml / '.lake/packages' / p['name']).resolve() for p in lock['dependencies']]
    roots += [work / 'input', work / 'output', work / 'tmp', work / 'home']
    read = ' '.join('(subpath ' + json.dumps(str(p.resolve())) + ')' for p in roots)
    parents = {str(q) for p in roots for q in p.resolve().parents}
    parents.update(['/', '/usr', '/private', '/private/var', '/private/var/db'])
    read += ' ' + ' '.join('(literal ' + json.dumps(q) + ')' for q in sorted(parents))
    return '\n'.join([
        '(version 1)', '(allow default)', '(deny network*)',
        '(deny process-exec (require-not (literal ' + json.dumps(str(Path(lock['lean']['local_path']) / 'bin/lean')) + ')))',
        '(deny file-read-data (require-not (require-any (subpath "/System") (subpath "/usr/lib") (subpath "/usr/share") '
        '(literal "/dev/null") (literal "/dev/random") (literal "/dev/urandom") '
        '(subpath "/private/var/db/dyld") (literal "/private/etc/localtime") ' + read + ')))',
        '(deny file-write* (require-not (require-any (literal "/dev/null") (subpath ' + json.dumps(str((work / 'output').resolve())) + ') '
        '(subpath ' + json.dumps(str((work / 'tmp').resolve())) + '))))',
    ]) + '\n'


def transport_sandbox_profile(work: Path) -> str:
    """Restrict native Codex files/processes; Codex owns outbound model connections."""
    native=__import__('runtime_config').host_tools()['codex']
    binary = Path(native['binary_path']).resolve()
    helper=Path(native['code_mode_host']['path']).resolve()
    roots = [binary.parent,helper.parent,work.resolve()]
    read = ' '.join('(subpath ' + json.dumps(str(p)) + ')' for p in roots)
    parents = {str(q) for p in roots for q in p.parents}
    parents.update(['/', '/usr', '/private', '/private/var', '/private/var/db'])
    read += ' ' + ' '.join('(literal ' + json.dumps(q) + ')' for q in sorted(parents))
    if native.get('package_manifest'):
        read += ' (literal '+json.dumps(native['package_manifest']['path'])+')'
    write = ' '.join('(subpath ' + json.dumps(str((work / name).resolve())) + ')'
                     for name in ['state', 'home', 'tmp'])
    return '\n'.join([
        '(version 1)', '(allow default)',
        '(deny network-inbound)', '(deny network-bind)',
        '(deny process-exec (require-not (require-any (literal ' + json.dumps(str(binary)) + ') '
        '(literal '+json.dumps(str(helper))+'))))',
        '(deny file-read-data (require-not (require-any (subpath "/System") '
        '(subpath "/usr/lib") (subpath "/usr/share") (subpath "/private/var/db/dyld") (subpath "/private/etc/ssl") '
        '(literal "/dev/null") (literal "/dev/random") (literal "/dev/urandom") '
        '(literal "/private/etc/localtime") ' + read + ')))',
        '(deny file-write* (require-not (require-any (literal "/dev/null") ' + write + ')))',
    ]) + '\n'


def native_succeeded(result):
    """Completed compilation only; partial output and timeout flags cannot pass."""
    return (type(result.get('exit_code')) is int and result['exit_code'] == 0
            and not result.get('timed_out') and not result.get('cancelled')
            and result.get('error_kind') not in {'LEAN_TIMEOUT', 'CASE_DEADLINE', 'STAGE_DEADLINE'})


def run_lean(file: Path, work: Path, *, extra: list[Path] = (), sandbox: bool = True,
             output: Path | None = None, timeout: float | None = None, module_root: Path | None = None,
             jobs: int | None = 1) -> dict:
    """Use one worker unless the caller explicitly leaves thread selection to Lean."""
    import lean_timeout_policy
    import native_workspace
    from staging_storage import reserve, NATIVE_RESERVE
    native_workspace.record(work, confirmed=True, phase='not-started')
    recorder, task = current()
    slot = recorder.lean_slot(task) if recorder else nullcontext()
    with slot as retain_slot, reserve(work, NATIVE_RESERVE):
        limit, stage_limited = lean_timeout_policy.allowance(timeout)
        return _run_lean(file, work, extra=extra, sandbox=sandbox, output=output,
                         timeout=limit, stage_limited=stage_limited, module_root=module_root, jobs=jobs,
                         retain_slot=retain_slot)


def _run_lean(file, work, *, extra, sandbox, output, timeout, stage_limited, module_root=None, jobs=1,
              retain_slot=None):
    import lean_libraries
    import lean_timeout_policy
    import native_workspace
    config = __import__('runtime_config')
    config.require_environment()
    heartbeats = config.native_heartbeats()
    lock = load_lock()
    libraries=lean_libraries.compiler_snapshot()
    library_paths=[str(Path(row['root'])/'lib') for row in libraries]
    for name in ['home', 'tmp', 'output']:
        (work / name).mkdir(parents=True, exist_ok=True)
    cmd = [str(Path(lock['lean']['local_path']) / 'bin/lean'), '-R', str(module_root or file.parent)]
    if jobs is not None: cmd += ['-j', str(jobs)]
    cmd += ['-DmaxHeartbeats='+str(heartbeats)]
    if output: cmd += ['-o', str(output)]
    cmd += [str(file)]
    if sandbox:
        profile = work / 'sandbox.sb'
        profile.write_text(sandbox_profile(work,library_paths=library_paths))
        cmd = ['/usr/bin/sandbox-exec', '-f', str(profile)] + cmd
    env = lean_env(work,extra,library_paths=library_paths)
    recorder, task = current()
    from run_resources import MARKER, register_workspace, register_child
    if (recorder and not (work/MARKER).exists() and
        work.resolve().parent == Path(__import__('tempfile').gettempdir()).resolve()):
        register_workspace(work, recorder.root)
    if recorder:
        recorder.check(task)
        lean_timeout_policy.stage_remaining()
    check = recorder.lean_started(task,file) if recorder else None
    process = None; owner = None; launched = None
    rollback = None
    observed_stdout = observed_stderr = ''
    def stop_native(native, *, diagnose=True):
        def confirm():
            return recorder.stop_process(process) if recorder else terminate_owned(process,owner)
        stopped=confirm()
        if not stopped and diagnose:
            import process_recovery
            native_workspace.record(work,confirmed=False,phase='cleanup-unconfirmed',process=owner or launched,
                                    exit_code=process.returncode)
            evidence=dict(native)
            if recorder and check:
                evidence['_record_path']=check['log_path']
                evidence['source_path']=check['source_path']
            stopped=process_recovery.recover(process,owner,work,file,evidence,recorder,task,confirm)
        return stopped
    try:
        native_workspace.record(work, confirmed=False, phase='launching')
        # Both the native source snapshot and a draft write can exhaust a budget.
        try:
            prepare = before_lean_launch.get()
            if prepare is not None:
                if recorder:recorder.check(task)
                lean_timeout_policy.stage_remaining()
                before_lean_launch.set(None)
                rollback = prepare()
            if recorder:recorder.check(task)
            started = time.monotonic()
            left = lean_timeout_policy.stage_remaining()
            if left is not None and (timeout is None or left <= timeout):
                timeout,stage_limited = left,True
            remaining = recorder.remaining(timeout) if recorder else timeout
            case_limited = remaining != timeout
            timeout = remaining
        except (TimeoutError,Cancelled) as error:
            if check:
                recorder.lean_finished(task,check,{'status':'NOT_STARTED','reason':str(error)})
            raise
        process = subprocess.Popen(cmd, cwd=work/'output', env=env,
            stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,start_new_session=True)
        launched={'pid':process.pid,'pgid':process.pid,'started':None,
                  'cleanup_uncertainty':'Native child launched; OS start identity not yet confirmed'}
        native_workspace.record(work,confirmed=False,phase='capturing-child',process=launched)
        try:
            owner = recorder.register_process(process,'lean',task,private_group=True) if recorder else capture_process(process,private_group=True)
        except ProcessIdentityUnconfirmed:
            import process_recovery
            def capture_again():
                nonlocal owner
                owner=recorder.register_process(process,'lean',task,private_group=True) if recorder else capture_process(process,private_group=True)
                return True
            pending={'phase':'child-identity','exit_code':None}
            if recorder and check:pending['source_path']=check['source_path']
            recovered=process_recovery.recover(process,launched,work,file,pending,
                                               recorder,task,capture_again)
            if not recovered:raise
        register_child(work, process, 'lean',private_group=True,identity_record=owner)
        while True:
            try:
                stdout,stderr=process.communicate(timeout=.1)
                observed_stdout,observed_stderr=stdout,stderr
                result={'exit_code':process.returncode,'stdout':stdout,'stderr':stderr,'wall_seconds':time.monotonic()-started}
                break
            except subprocess.TimeoutExpired as interruption:
                def decoded(value):
                    return value.decode(errors='replace') if isinstance(value,bytes) else value or ''
                observed_stdout,observed_stderr=decoded(interruption.output),decoded(interruption.stderr)
                cancelled=recorder is not None and recorder.cancelled(task)
                if cancelled or (timeout is not None and time.monotonic()-started>=timeout):
                    stopped=stop_native({'exit_code':124,'timed_out':not cancelled,'cancelled':cancelled,
                                         'stdout':observed_stdout,'stderr':observed_stderr},diagnose=not cancelled)
                    if not stopped: raise native_workspace.unconfirmed('Native process cleanup could not be confirmed',work)
                    stdout,stderr=process.communicate()
                    observed_stdout,observed_stderr=stdout,stderr
                    result={'exit_code':130 if cancelled else 124,'stdout':stdout,
                        'stderr':stderr,
                        'wall_seconds':time.monotonic()-started,'cancelled':cancelled}
                    if not cancelled:
                        scope = ('whole_case' if case_limited else 'stage' if stage_limited else 'native_call')
                        kind = {'whole_case':'CASE_DEADLINE','stage':'STAGE_DEADLINE','native_call':'LEAN_TIMEOUT'}[scope]
                        result.update(timed_out=True,error_kind=kind,timeout_seconds=timeout,timeout_scope=scope)
                    break
        result['native_limits'] = {'timeout_seconds': timeout, 'max_heartbeats': heartbeats}
        if jobs is None:
            result['native_limits']['thread_selection'] = 'lean-native-default'
        result['selected_environment'] = {'lean_version':lock['lean']['version_number'],
            'lean_binary_sha256':lock['lean']['binary_sha256'],'mathlib_commit':lock['mathlib']['rev'],
            'dependency_manifest_sha256':lock['mathlib']['manifest_sha256']}
        if libraries:
            result['selected_environment']['lean_libraries']=[
                {'name':row['name'],'manifest_sha256':row['manifest']['sha256']} for row in libraries]
        if recorder: recorder.lean_finished(task,check,result)
        if result.get('cancelled'): raise Cancelled('Native Lean check cancelled externally')
        if recorder:recorder.check(task)
        return result
    finally:
        stopped = process is None
        if process is not None:
            try:
                if owner:
                    stopped=stop_native(locals().get('result',{}),diagnose=sys.exc_info()[0] is None)
            except (OSError,ValueError,subprocess.SubprocessError):
                stopped=False
            finally:
                if retain_slot and not stopped:
                    retain_slot()
            if recorder and stopped: recorder.process_finished(process)
        native_workspace.record(work,confirmed=bool(stopped),
            phase='exited' if process is not None and stopped else 'not-started' if stopped else 'cleanup-unconfirmed',
            process=owner or launched,exit_code=process.returncode if process is not None else None)
        if process is None and rollback is not None:
            rollback()
        if not stopped:
            (work/'output/native-retained.stdout').write_text(observed_stdout)
            (work/'output/native-retained.stderr').write_text(observed_stderr)
            if sys.exc_info()[0] is None:
                raise native_workspace.unconfirmed('Native process group cleanup could not be confirmed',work)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()
