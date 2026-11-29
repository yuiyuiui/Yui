#!/usr/bin/env python3
"""Preview or stop and remove explicit owned Yui runs; never call a model.

Run from any directory. Default is a read-only preview; --apply performs cleanup.
Problem inputs, installed code, regression fixtures and shared Lean
installations are preserved. Unconfirmed process ownership blocks deletion.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import shlex
import subprocess
import sys
import tempfile
import time

CORE = Path(__file__).resolve().parents[2]
REPO = CORE
from execution_state import atomic, now, pending_launches, request_cancel, remaining_processes
from run_resources import MARKER, SCHEMA


def process_table():
    from process_queries import query, started
    def parse(result):
        rows = {}
        for line in result.stdout.splitlines():
            parts = line.split(None, 9)
            if len(parts) != 10:raise ValueError('Incomplete cleanup process identity')
            pid, ppid, pgid = map(int, parts[:3])
            if pid in rows or min(pid,ppid,pgid)<0:raise ValueError('Invalid cleanup process identity')
            rows[pid] = {'pid':pid,'ppid':ppid,'pgid':pgid,'stat':parts[3],
                         'started':started(' '.join(parts[4:9])),'command':parts[9]}
        if os.getpid() not in rows:raise ValueError('Incomplete cleanup process snapshot')
        return rows
    return query(['ps','-axww','-o','pid=,ppid=,pgid=,stat=,lstart=,command='],parse)


def matching(record, table):
    row = table.get(record.get('pid'))
    return bool(row and not row['stat'].startswith('Z') and
                all(row[k] == record.get(k) for k in ('pid', 'pgid')) and
                row['started'] == ' '.join(str(record.get('started', '')).split()))


def load(path):
    limit = 16 * 1024 * 1024 if path.name == 'execution-status.json' else 2_000_000
    if path.stat().st_size > limit:
        raise ValueError('Oversized ownership record: '+str(path))
    return json.loads(path.read_text())


def generated_roots(repo):
    raise ValueError('Select explicit owned run directories; no global output tree is scanned')


def selected_path(raw):
    path = Path(raw).absolute()
    # macOS exposes its system-owned /private/var and /private/tmp through aliases.
    aliases = {Path('/var'):Path('/private/var'), Path('/tmp'):Path('/private/tmp')}
    for ancestor in (path,*path.parents):
        if ancestor.is_symlink() and not (
                sys.platform=='darwin' and ancestor in aliases and ancestor.resolve()==aliases[ancestor]
                and ancestor!=path):
            raise ValueError('Refuse symlink selected output: '+str(path))
    return path.resolve()


def selected_roots(repo, outputs=None):
    if outputs is None:
        raise ValueError('Explicit --output run directories are required')
    selected = []
    for raw in outputs:
        path = selected_path(raw)
        import jobs
        if path.is_relative_to(CORE) or not (path/jobs.MARKER).is_file():
            raise ValueError('Select a marked Yui run outside the installed skill: '+str(path))
        from controller_common import bind
        job=json.loads((path/'job.json').read_text());marker=load(path/jobs.MARKER)
        if (str(path)!=job['root'] or marker.get('root')!=str(path)
                or marker.get('run_id')!=job.get('run_id') or marker.get('job')!=bind(path/'job.json')):
            raise ValueError('Output marker belongs to another directory or its job changed')
        if not any(parent == path or parent in path.parents for parent in selected):
            selected = [p for p in selected if path not in p.parents] + [path]
    if not selected:
        raise ValueError('An explicit cleanup selection cannot be empty')
    return selected


def inventory(repo, outputs=None):
    roots = selected_roots(repo, outputs)
    records, workspaces, snapshots, batches, errors = [], {}, [], [], []
    temp_root = Path(tempfile.gettempdir()).resolve()
    for root in roots:
        errors.extend('Unconfirmed controller launch: '+str(path) for path in pending_launches(root))
        if root.is_symlink():
            errors.append('Refuse symlink output root: '+str(root)); continue
        if not root.exists():
            continue
        for directory, dirs, files in os.walk(root, followlinks=False):
            base = Path(directory)
            dirs[:] = [d for d in dirs if not (base/d).is_symlink() and not (base==root and d=='delivery')]
            for filename in files:
                path = base/filename
                if path.is_symlink():
                    continue
                try:
                    if filename == 'execution-status.json':
                        row = load(path)
                        if row.get('schema_version') != 'yui-execution-1':
                            raise ValueError('Unknown execution ownership schema: '+str(path))
                        records.extend([row['controller'], *row['processes'].values()])
                        snapshots.append(base)
                    elif filename == 'batch.json':
                        row = load(path)
                        if row.get('controller') and set(row.get('case_run_roots',[]))<=set(str(p) for p in roots):
                            records.append(row['controller'])
                        batches.append(base)
                    elif filename == 'case-process.json' or (base.name == 'resources' and filename.startswith('process-')):
                        row = load(path)
                        if row.get('schema_version') != 'yui-owned-process-1':
                            raise ValueError('Unknown child ownership schema: '+str(path))
                        records.append(row['process'])
                    elif base.name == 'resources' and filename.startswith('workspace-'):
                        row = load(path); work = Path(row['workspace'])
                        owner_base=base
                        if Path(row['logs']).resolve()!=base.parent.resolve():
                            # Older assembly publication copied an already released
                            # workspace receipt. Only its intact authoritative
                            # original in this exact run can establish ownership.
                            original=Path(row['logs'])/'resources'/filename
                            if (work.exists() or not original.is_file() or original.is_symlink()
                                    or not original.resolve().is_relative_to(root)
                                    or any(p.is_symlink() for p in original.parents if p.is_relative_to(root))
                                    or original.read_bytes()!=path.read_bytes()):
                                raise ValueError('Invalid copied workspace binding: '+str(path))
                            row=load(original)
                            # Validate against the original location, never the copy.
                            owner_base=original.parent
                        if (row.get('schema_version') != SCHEMA or work.is_symlink() or
                            work.resolve().parent != temp_root or
                            Path(row['logs']).resolve() != owner_base.parent.resolve()):
                            raise ValueError('Invalid workspace binding: '+str(path))
                        if work.exists():
                            if not (work/MARKER).is_file() or (work/MARKER).is_symlink() or load(work/MARKER) != row:
                                raise ValueError('Workspace owner marker differs: '+str(work))
                            workspaces[work.resolve()] = str(path)
                        records.append(row['owner'])
                except (OSError, ValueError, KeyError, TypeError) as error:
                    errors.append(str(error))
    # A launch can succeed before OS identity capture fails. Retain that group
    # as uncertainty even when no ordinary child-registration receipt exists.
    import native_workspace
    for work in workspaces:
        if not (work/native_workspace.FENCE).exists():continue
        try:
            fence=native_workspace.read_cleanup(work)
            if fence['cleanup_confirmed']:continue
            child=fence.get('process')
            if (not isinstance(child,dict) or type(child.get('pid')) is not int
                    or child['pid']<=0 or child.get('pgid')!=child['pid']):
                raise ValueError('Native launch identity is unconfirmed; retain '+str(work))
            records.append(child)
        except (OSError,ValueError,TypeError) as error:errors.append(str(error))
    records.extend(member for record in list(records) for member in record.get('group_members',[]))
    return {'roots': roots, 'records': records, 'workspaces': workspaces,
            'snapshots': snapshots, 'batches': batches, 'errors': errors}


def workspace_cwd_pids(candidates, workspaces, table, errors):
    """Read cwd records for candidate PIDs from this snapshot. lsof uses NUL field delimiters."""
    directories={os.fsencode(Path(path)/subdir) for path in workspaces for subdir in ('input','output')}
    owned=set()
    for start in range(0,len(candidates),256):
        batch=candidates[start:start+256]
        missing=set(batch)
        result=subprocess.run(['lsof','-a','-p',','.join(map(str,batch)),'-d','cwd','-F0pn'],
                              capture_output=True,timeout=5)
        # A process exiting during the query gives status 1, even with valid rows for its peers.
        if result.returncode not in (0,1):
            raise OSError('lsof cwd query failed with exit code '+str(result.returncode))
        pid=None
        for field in result.stdout.split(b'\0'):
            field=field.removeprefix(b'\n')
            if field.startswith(b'p'):
                pid=int(field[1:])
                if pid not in batch:raise ValueError('Unexpected PID in lsof cwd response')
            elif field.startswith(b'n/') and pid is not None:
                missing.discard(pid)
                if field[1:].rstrip(b'/') in directories:
                    owned.add(pid)
        if missing:
            fresh=process_table()
            for pid in sorted(missing):
                if matching(table[pid],fresh):
                    errors.append('Unconfirmed working directory for live process '+str(pid))
    return owned


def discover(inv, table, repo):
    """Exact identities, their descendants, and processes using owned workspaces."""
    owned = {r['pid']: table[r['pid']] for r in inv['records'] if matching(r, table)}
    roots = [str(p.resolve())+'/' for p in inv['roots']]
    workspaces = [str(p)+'/' for p in inv['workspaces']]
    entries = [str(CORE/'nl0/scripts/case_runner.py')]
    cwd_candidates=[]
    for pid, row in table.items():
        if pid == os.getpid() or row['stat'].startswith('Z'):
            continue
        cmd = row['command']
        try:
            args = shlex.split(cmd)
        except ValueError:
            args = []
        if any(entry in args for entry in entries) and any(arg.startswith(root) for arg in args for root in roots):
            owned[pid] = row
        elif any(arg.startswith(work) for arg in args for work in workspaces):
            owned[pid] = row
        elif args and Path(args[0]).name in {'lean', 'sandbox-exec'} and any(arg.startswith(root) for arg in args for root in roots):
            owned[pid] = row
        elif workspaces and pid not in owned and re.search(r'\bapp-server\b|/lean(?:\s|$)', cmd):
            # Old app-server argv can omit its sandbox profile after exec.
            cwd_candidates.append(pid)
    for pid in workspace_cwd_pids(cwd_candidates,inv['workspaces'],table,inv['errors']):
        owned[pid]=table[pid]
    changed = True
    while changed:
        added = {pid: row for pid, row in table.items() if row['ppid'] in owned and
                 pid not in owned and not row['stat'].startswith('Z')}
        changed = bool(added); owned.update(added)
    for record in inv['records']:
        if record.get('pid')!=record.get('pgid') or record.get('pgid') is None:continue
        group={**record,'group_members':[r for r in inv['records'] if r.get('pgid')==record['pgid']]}
        members,authorized=remaining_processes(group,table)
        if members and not authorized:
            message='Unconfirmed orphan process group; preserve its ownership evidence: '+str(record['pgid'])
            if message not in inv['errors']:inv['errors'].append(message)
        elif authorized:
            owned.update({member['pid']:table[member['pid']] for member in members})
    return owned


@contextlib.contextmanager
def cleanup_lock(repo):
    path = Path(repo)/'.cleanup.lock'
    path.parent.mkdir(parents=True, exist_ok=True)
    table = process_table()
    if path.exists():
        previous = load(path)
        if previous.get('schema_version') != 'yui-run-cleanup-1' or matching(previous.get('owner', {}), table):
            raise ValueError('Another cleanup is active or lock ownership is unknown: '+str(path))
        path.unlink()  # Only a known schema with an expired exact identity.
    owner = table[os.getpid()]
    value = {'schema_version': 'yui-run-cleanup-1',
             'owner': {k: owner[k] for k in ('pid', 'started', 'pgid')}}
    fd = os.open(path, os.O_WRONLY|os.O_CREAT|os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w') as handle:
        json.dump(value, handle)
    try:
        yield
    finally:
        if path.is_file() and load(path) == value:
            path.unlink()


def signal_owned(rows, sig):
    table = process_table()
    for pid, row in rows.items():
        if pid == os.getpid():
            raise ValueError('Cleanup cannot delete a test owned by its own live process')
        if matching(row, table):
            try:
                # Signal identities individually: never kill an unrelated process group.
                os.kill(pid, sig)
            except ProcessLookupError:
                pass


def clean(repo=REPO, *, apply=False, grace=10, outputs=None):
    repo = Path(repo).resolve()
    if grace < 0 or grace > 60:
        raise ValueError('Grace must be between zero and sixty seconds')
    # Completed public deliveries survive clean. A second call only verifies them.
    import delivery
    pending=[]
    retained=[]
    for raw in outputs or []:
        path=selected_path(raw)
        if path.is_dir() and {p.name for p in path.iterdir()}=={'delivery'}:
            delivery.verify(path/'delivery')
            retained.append(str(path/'delivery'))
        else:
            pending.append(raw)
    if retained and not pending:
        return {'status':'CLEANED' if apply else 'PREVIEW','retained_deliveries':retained,'residual_pids':[]}
    outputs=pending if outputs is not None else None
    roots=selected_roots(repo,outputs)
    with contextlib.ExitStack() as locks:
        if apply:
            for root in sorted(roots):locks.enter_context(cleanup_lock(root))
        anchors={}
        def verified_anchor(root,job):
            if delivery.verify(root/'delivery')['scope']=='INTERRUPTED':
                return delivery.partial(job)
            return (delivery.cleanup_anchor(root) if job.get('workflow_protocol')
                    else delivery.finalization_anchor(root))
        for root in roots:
            job=json.loads((root/'job.json').read_text())
            if (job.get('workflow_protocol') or (root/'delivery-finalization.json').is_file()) and (root/'delivery').exists():
                anchors[root]=verified_anchor(root,job)
        inv = inventory(repo, outputs)
        table = process_table(); owned = discover(inv, table, repo)
        report = {'mode': 'APPLY' if apply else 'PREVIEW', 'at_utc': now(),
                  'generated_roots': [str(p) for p in inv['roots'] if p.exists()],
                  'owned_temporary_directories': len(inv['workspaces']),
                  'matching_processes': [{k: row[k] for k in ('pid', 'started', 'pgid')}
                                         for row in owned.values()],
                  'errors': inv['errors'], 'warnings': [], 'removed_roots': [], 'removed_temporary_directories': 0,
                  'scope': 'Explicit owned runs and verifiably owned temporary resources only; no model calls.',
                  'process_query_recoveries':__import__('process_queries').history()}
        if not apply or inv['errors']:
            report['status'] = 'BLOCKED' if inv['errors'] else 'PREVIEW'
            return report
        if os.getpid() in owned:
            raise ValueError('Run cleanup in a separate process from the test owner')
        for root in inv['snapshots']:
            if matching(load(root/'execution-status.json')['controller'], table):
                try:
                    request_cancel(root)
                except (OSError, ValueError) as error:
                    report['warnings'].append('Cancellation request failed; use exact-identity signals: '+str(error))
        for root in roots:
            atomic(root/'cancel-request.json', {'external_cancel':True,'reason':'RUN_CLEANUP'})
        # A shared batch owner must acknowledge removing a queued case before
        # its directory is deleted; cancelling one case must not kill siblings.
        deadline=time.monotonic()+grace
        while True:
            table=process_table();waiting=[]
            for root in roots:
                batch=root/'batch.json'
                if not batch.is_file() or (root/'case-result.json').is_file() or (root/'case-process.json').is_file():continue
                row=load(batch)
                if matching(row.get('controller',{}),table):waiting.append(str(root))
            if not waiting:break
            if time.monotonic()>=deadline:
                report.update(status='BLOCKED',errors=['Queued-case cancellation not acknowledged'],waiting_runs=waiting)
                return report
            time.sleep(.1)
        inv = inventory(repo, outputs); table = process_table()
        owned = discover(inv, table, repo)
        if inv['errors']:
            report.update(status='BLOCKED', errors=inv['errors'], residual_pids=sorted(owned))
            return report
        signal_owned(owned, signal.SIGTERM)
        deadline = time.monotonic()+grace
        while owned and time.monotonic() < deadline:
            time.sleep(.1)
            inv = inventory(repo, outputs); table = process_table()
            found = discover(inv, table, repo)
            owned = {**{pid: r for pid, r in owned.items() if matching(r, table)}, **found}
        # Rescan after graceful shutdown to include children registered during cancellation.
        inv = inventory(repo, outputs); table = process_table()
        owned = {**{pid: r for pid, r in owned.items() if matching(r, table)}, **discover(inv, table, repo)}
        if inv['errors']:
            report.update(status='BLOCKED', errors=inv['errors'], residual_pids=sorted(owned))
            return report
        signal_owned(owned, signal.SIGKILL)
        deadline = time.monotonic()+3
        while owned and time.monotonic() < deadline:
            time.sleep(.05); table = process_table()
            owned = {pid: r for pid, r in owned.items() if matching(r, table)}
        inv = inventory(repo, outputs); table = process_table()
        owned.update(discover(inv, table, repo))
        if owned or inv['errors']:
            report.update(status='BLOCKED', errors=inv['errors'], residual_pids=sorted(owned))
            return report  # Keep every ownership record if shutdown is not confirmed.
        for root in roots:
            job=json.loads((root/'job.json').read_text())
            if (job.get('workflow_protocol') or (root/'delivery-finalization.json').is_file()) and (root/'delivery').exists():
                anchors[root]=verified_anchor(root,job)
            elif job.get('workflow_protocol') and (root/'execution-status.json').is_file():
                anchors[root]=delivery.partial(job)
        for work in inv['workspaces']:
            if any(pending_launches(root) for root in roots):
                report.update(status='BLOCKED', errors=['A controller launch is still unconfirmed'])
                return report
            shutil.rmtree(work)
            report['removed_temporary_directories'] += 1
        for root in inv['roots']:
            if pending_launches(root):
                report.update(status='BLOCKED', errors=['A controller launch is still unconfirmed: '+str(root)])
                return report
            if root in anchors:
                delivery.verify(root/'delivery',anchor=anchors[root])
                for path in root.iterdir():
                    if path.name in {'delivery','.cleanup.lock'}:continue
                    if path.is_dir() and not path.is_symlink():shutil.rmtree(path)
                    else:path.unlink()
                delivery.verify(root/'delivery',anchor=anchors[root])
                retained.append(str(root/'delivery'))
            elif root.exists():
                shutil.rmtree(root); report['removed_roots'].append(str(root))
        report['retained_deliveries']=retained
        caches = []
        for parent in (() if outputs is not None else (repo/'nl0', repo/'nl02lean', repo/'tests')):
            for directory, dirs, _ in os.walk(parent, followlinks=False):
                dirs[:] = [d for d in dirs if not (Path(directory)/d).is_symlink()]
                if '__pycache__' in dirs:
                    caches.append(Path(directory)/'__pycache__'); dirs.remove('__pycache__')
        for path in caches:
            shutil.rmtree(path)
        report.update(status='CLEANED', residual_pids=[], removed_python_caches=len(caches),
                      process_query_recoveries=__import__('process_queries').history())
        return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='Stop owned run processes and delete their generated outputs')
    parser.add_argument('--grace-seconds', type=float, default=10)
    parser.add_argument('--output', type=Path, action='append', required=True, help='Explicit owned run; repeat for several')
    args = parser.parse_args()
    try:
        result = clean(apply=args.apply, grace=args.grace_seconds, outputs=args.output)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        result = {'status':'BLOCKED','error':str(error),
                  'process_query_recoveries':__import__('process_queries').history()}
    print(json.dumps(result, indent=2))
    return 1 if result['status'] == 'BLOCKED' else 0


if __name__ == '__main__':
    raise SystemExit(main())
