#!/usr/bin/env python3
"""Yui runtime entry: environment checks, regressions, clean artifact stages and accounting."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys
sys.dont_write_bytecode = True

import local_config
from runtime_config import CORE, verify


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    import entrypoint
    entrypoint.parsers(commands)
    import local_setup
    local_setup.parsers(commands)
    doctor=commands.add_parser('doctor')
    doctor.add_argument('--carrier',choices=local_config.rules.CARRIERS,default='codex')
    doctor.add_argument('--no-lean',action='store_true',help='Check the host carrier/isolation for pure NL0 without selecting Lean')
    doctor.add_argument('--project-dir',type=Path,help='Also test this OpenCode project with a short live request per distinct profile (may use quota)')
    delivered=commands.add_parser('verify-delivery',help='Recheck a retained public delivery directory')
    delivered.add_argument('directory',type=Path)
    delivered.add_argument('--comparator',type=Path,help='Also run this compatible upstream Comparator executable on a disposable copy')
    tests=commands.add_parser('selftest')
    tests.add_argument('--verbose',action='store_true')
    tests.add_argument('--group',choices=['none','current','exact','all'],default='all')
    scope=tests.add_mutually_exclusive_group()
    scope.add_argument('--all',action='store_true')
    scope.add_argument('--quick',action='store_true',help='Run the quick core and selected areas')
    tests.add_argument('--area',action='append',default=[],help='Quick test area (repeatable)')
    tests.add_argument('--environment',type=Path)
    tests.add_argument('--historical-environment',type=Path)
    tests.add_argument('--comparison-environment',type=Path)
    tests.add_argument('--report',type=Path)
    stage = commands.add_parser('stage')
    stage.add_argument('--carrier',choices=local_config.rules.CARRIERS,default='codex')
    stage.add_argument('prompt', type=Path)
    stage.add_argument('--phase', required=True)
    stage.add_argument('--arm', choices=['direct', 'yui'], default='yui')
    stage.add_argument('--out', type=Path, required=True)
    stage.add_argument('--timeout-seconds', type=int, default=None, help='Optional wall limit in seconds; omitted means unlimited')
    stage.add_argument('--inputs', type=Path, help='Frozen explicit task-document manifest')
    stage.add_argument('--kind', choices=['json','nl0'], default='json', help='Built-in structural contract; no automatic semantic certification')
    stage.add_argument('--case-id', help='Required case identity for NL0 authoring')
    stage.add_argument('--no-library', action='store_true',
                       help='Disable library search/read/probe tools, including for packet-only replay')
    tokens = commands.add_parser('usage')
    tokens.add_argument('directory', type=Path)
    commands.add_parser('metrics',help='Read recorded phase/tool/request costs; no model calls').add_argument('directory',type=Path)
    exposure = commands.add_parser('exposure')
    exposure.add_argument('directory', type=Path)
    status=commands.add_parser('case-status',help='Read artifact-scoped progress without running a model')
    status.add_argument('source',type=Path)
    for name in ['interface','interface-review','workflow']:status.add_argument('--'+name,type=Path)
    args = parser.parse_args()
    if args.command in ('stage','doctor'):
        with local_config.select(args.carrier):
            return execute(args)
    return execute(args)


def execute(args):
    import local_setup
    import entrypoint
    if args.command=='setup':
        try:result=local_setup.run(args)
        except Exception as error:
            result=getattr(error,'request',{'status':'FAILED','error':type(error).__name__+': '+str(error)})
        print(json.dumps(result,indent=2))
        return 0 if result['status'] in {'READY','BOOTSTRAPPED'} else 1
    if args.command=='verify-delivery':
        import delivery
        try:
            result=delivery.verify(args.directory)
            if args.comparator:result['comparator']=delivery.compare(args.directory,args.comparator)
        except (ValueError,KeyError,OSError,subprocess.SubprocessError) as error:
            print(json.dumps({'status':'VALIDATION_FAILED','error':str(error)}));return 1
        print(json.dumps(result,indent=2));return 0
    if args.command in {'init-config','prepare','run','execute','resume','continue-graph','status','observe','cancel','cleanup','targets','errors','resume-error','supply-material','resume-checkpoint','final-decision','basis-decision','gap-decision','lean-environments','process-diagnose','process-decision'}:
        try:
            result=entrypoint.dispatch(args)
            print(json.dumps(result,indent=2))
            if result.get('status') in {'BLOCKED','VALIDATION_FAILED'}:return 1
            if args.command in {'run','execute','resume','continue-graph'} and result.get('outcomes'):
                return 0 if all(r.get('completion',{}).get('workflow_completed',r.get('completion',{}).get('acceptance_target_satisfied')) for r in result['outcomes'].values()) else 1
            return 0
        except (OSError,ValueError,KeyError,subprocess.SubprocessError) as error:
            print(json.dumps(getattr(error,'request',{'status':'REQUEST_NOT_STARTED_OR_BLOCKED','error':str(error)}),indent=2));return 1
    elif args.command == 'doctor':
        from execution_state import Cancelled
        try:
            from contextlib import nullcontext
            from runtime_config import use_environment
            with use_environment(None) if args.no_lean else nullcontext():
                environment=verify()
                result={'status':'ENVIRONMENT-CHECKED','resolved_environment':environment}
                if args.project_dir is not None:
                    import project_config, setup_checks, tempfile
                    project=project_config.connection_project(args.project_dir,lean=environment['lean'] is not None)
                    with tempfile.TemporaryDirectory(prefix='yui-provider-check-') as directory:
                        setup_checks.project_provider(directory,project,lean=environment['lean'] is not None)
                        checks=json.loads((Path(directory)/'provider.json').read_bytes())
                        result['project_models_checked']=[row['actual_model'] for row in checks['actual_carriers']]
                print(json.dumps(result,indent=2))
        except (OSError,ValueError,Cancelled,subprocess.SubprocessError) as error:
            print(json.dumps(getattr(error,'request',{'status':'ENVIRONMENT_CHECK_FAILED','error':str(error)}),indent=2));return 1
    elif args.command == 'selftest':
        directory = CORE / 'tests'
        command=[sys.executable,'-B',str(directory/'run_tests.py'),'--group',args.group]
        if args.all:command.append('--all')
        if args.quick:command.append('--quick')
        for area in args.area:command.extend(['--area',area])
        if args.verbose:command.append('-v')
        for flag in ('environment','historical_environment','comparison_environment','report'):
            value=getattr(args,flag)
            if value is not None:command.extend(['--'+flag.replace('_','-'),str(value)])
        result = subprocess.run(command,
                                capture_output=True,text=True)
        if args.verbose or result.returncode:
            print(result.stdout,end='')
            print(result.stderr,end='')
        else:
            summary=[s for s in (result.stderr+'\n'+result.stdout).splitlines()
                     if s.startswith(('Ran ','test cleanup:')) or s=='OK']
            summary.extend(s for s in result.stdout.splitlines() if s.startswith(('test profile:','test result:','test groups:','test report:')))
            print('tests: '+'; '.join(summary),flush=True)
        return result.returncode
    elif args.command == 'usage':
        from usage import aggregate
        print(json.dumps(aggregate(args.directory), indent=2))
    elif args.command=='metrics':
        from phase_metrics import summarize
        print(json.dumps(summarize(args.directory),indent=2))
    elif args.command == 'exposure':
        from exposure import audit_run
        result = audit_run(args.directory)
        print(json.dumps(result,indent=2))
        return 0 if result and all(__import__('native_client').context_passed(x) for x in result) else 1
    elif args.command=='case-status':
        from case_status import project
        print(json.dumps(project(args.source,interface=args.interface,interface_review=args.interface_review,workflow=args.workflow),indent=2))
    else:
        if args.kind=='nl0' and not args.case_id:
            raise SystemExit('--kind nl0 requires an explicit --case-id')
        if args.out.resolve().is_relative_to(CORE):
            raise ValueError('Choose a stage directory outside the Yui installation')
        verify()
        from clean_stage import ArtifactStage
        sys.path.insert(0, str(CORE / 'nl02lean/scripts'))
        import concurrency
        budget = concurrency.serial_budget()
        print(json.dumps({'model_concurrency': budget.configuration}), flush=True)
        worker = ArtifactStage(args.out, args.prompt.read_text(), phase=args.phase, arm=args.arm,
                               timeout=args.timeout_seconds, budget=budget, inputs=args.inputs,
                               kind=args.kind, case_id=args.case_id, library=not args.no_library)
        try:
            result, artifact = worker.execute()
        finally:
            worker.release_resources('WORKFLOW_FINALIZED')
        print(json.dumps({'stage': result, 'concurrency': budget.report()}, indent=2))
        blocked = {'SUBSTANTIVE_GAP','SUSPECTED_GAP','SOURCE_UNAVAILABLE','MISSING_SOURCE_STATEMENT','INPUT_CONFLICT'}
        return 0 if artifact is not None and artifact.get('status') not in blocked and result.get('execution_qualified') else 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
