"""Standalone installation, profile and repair-wiring controls. No model is invoked."""
import harness_support
from harness_support import PROFILES
import argparse
from contextvars import copy_context
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

CORE=Path(__file__).resolve().parents[1]
import jobs
import entrypoint
import runtime_config as config
import nl0_author
import case_runner
import full_workflow
import execution_state
from execution_health import StageFailure


def run_case_pause_fixture(job_path, phase):
    import fault_control
    import run_resources
    import workflow_execution
    from clean_stage import ArtifactStage
    from controller_common import write

    job = json.loads(Path(job_path).read_text())
    root = Path(job['root'])
    stage = ArtifactStage(root/'fixture-stage', 'Offline resource fixture.', phase='interface-authoring', library=False)
    child = subprocess.Popen([sys.executable, '-B', '-c', 'import time; time.sleep(45)'],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, start_new_session=True)
    def fail_case(job, recorder, budgets, progress, *, snapshot):
        progress(job['case'], phase)
        recorder.register_process(child, 'fixture-carrier', private_group=True)
        stage.execution, stage.proc = recorder, child
        stage.workspace_retention = run_resources.retention(stage.work, stage.logs)
        write(stage.logs/'result.json', {'temporary_workspace_removed':False,
                                        'workspace_retention':stage.workspace_retention})
        (stage.logs/'draft.txt').write_text('Retained checked work')
        recorder.retain_stage(stage, 'lean')
        status = 'BASIS_FINAL_CLOSURE_FAILED' if phase == 'BASIS_FINAL_CLOSURE' else 'INPUT_CONFLICT'
        raise StageFailure(status, 'Injected case fault')

    pause = fault_control.Gate.pause
    def bounded(gate, error, **options):
        def unexpected_wait(_):
            raise AssertionError('An unwound case pause should exit promptly')
        gate.wait = unexpected_wait
        return pause(gate, error, **options)

    try:
        with patch.object(workflow_execution, 'run', fail_case), patch.object(fault_control.Gate, 'pause', bounded), \
             patch.object(fault_control, 'queue_notification', return_value={'status':'PENDING'}):
            case_runner.execute(job)
            if child.poll() is None or stage.work.exists():
                raise AssertionError('The case controller left a carrier or temporary workspace behind')
    finally:
        if child.poll() is None:child.kill()
        child.wait(timeout=5)
        if stage.work.exists():shutil.rmtree(stage.work)



class JobEntryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name).resolve()
        self.problem=self.root/'arbitrary-paper/proof.md';self.problem.parent.mkdir();self.problem.write_text('An explicitly supplied proof.\n')
    def tearDown(self):self.temp.cleanup()
    def job(self,track='nl0',**kwargs):return jobs.prepare(self.problem,track=track,profiles=PROFILES,**kwargs)

    def test_default_output_is_beside_arbitrary_problem_not_installed_skill(self):
        job=self.job();root=Path(job['root']);jobs.validate(job)
        self.assertEqual(root.parent,self.problem.parent/'rigorous-proof')
        self.assertEqual(self.problem.read_text(),'An explicitly supplied proof.\n')
        self.assertEqual((root/'inputs/problem.md').read_bytes(),self.problem.read_bytes())
        self.assertEqual(job['policy'],'normal');self.assertIsNone(job['time_budget_seconds'])

    def test_only_explicit_materials_are_staged(self):
        secret=self.problem.parent/'personal-memory.md';secret.write_text('DO NOT EXPOSE')
        extra=self.root/'allowed.tex';extra.write_text('Supplied external theorem statement.')
        job=self.job(materials=[extra]);root=Path(job['root'])
        self.assertEqual(len(job['documents']),2)
        self.assertNotIn('DO NOT EXPOSE',''.join(p.read_text() for p in (root/'inputs').iterdir()))

    def test_new_job_has_no_personal_catalog_state_or_external_discovery(self):
        obsolete=self.root/'catalog';obsolete.mkdir()
        (obsolete/'foundations.json').write_text('Invalid obsolete catalog: never open this.')
        with patch.dict(os.environ,{'YUI_LIBRARY_ROOT':str(obsolete)}):
            job=self.job();jobs.validate(job)
        self.assertEqual(job['version'],'yui-case-job-6')
        self.assertNotIn('library_catalog',job)
        self.assertNotIn('library_root',job['runtime_snapshot'])
        self.assertFalse((Path(job['runtime_snapshot']['root'])/'library').exists())
        self.assertTrue(all(Path(row['path']).is_relative_to(Path(job['root'])/'runtime') for row in job['runtime']))

    def test_current_job_rejects_retired_catalog_fields(self):
        job=self.job();job['library_catalog']={'path':'/obsolete/foundations.json','files':[]}
        with self.assertRaisesRegex(ValueError,'Unsupported explicit job fields'):jobs.validate(job)


    def test_current_job_cannot_select_a_retired_snapshot_format(self):
        job=self.job();job['runtime_snapshot']['library_root']=str(Path(job['root'])/'runtime/library')
        with self.assertRaisesRegex(ValueError,'current executable snapshot format'):jobs.validate(job)


    def test_old_job_formats_are_rejected_without_environment_lookup(self):
        import lean_environment
        for version in ('yui-case-job-2','yui-case-job-3','yui-case-job-4','yui-case-job-5'):
            job=self.job();job['version']=version
            job.pop('lean_environment')
            with self.subTest(version=version), patch.object(lean_environment,'resolve',side_effect=AssertionError('No old environment lookup')):
                with self.assertRaisesRegex(ValueError,'Unsupported task format'):
                    jobs.validate(job)

    def test_current_job_needs_no_historical_environment_file(self):
        job=self.job()
        self.assertFalse((CORE/'toolchain/legacy').exists())
        self.assertFalse(any('/toolchain/' in row['path'] for row in job['runtime']))
        self.assertFalse((Path(job['root'])/'runtime/toolchain').exists())
        jobs.validate(job)

    def test_job_uses_frozen_inputs_and_cannot_write_into_installation(self):
        job=self.job();self.problem.rename(self.root/'moved-proof.md')
        jobs.validate(job)
        frozen=Path(job['root'])/'inputs/problem.md'
        frozen.write_text('Changed after freeze')
        with self.assertRaisesRegex(ValueError,'Frozen task input changed.*problem.md'):jobs.validate(job)
        (self.root/'moved-proof.md').rename(self.problem)
        with self.assertRaises(ValueError):self.job(output=CORE/'not-a-run')
        with self.assertRaises(ValueError):self.job(output=self.problem.parent)

    def test_case_pause_releases_temporary_resources_and_frees_the_batch_slot(self):
        import fault_control
        import owner_observation
        import queue_controller
        import run_resources
        from controller_common import bind

        first = self.job()
        other = self.root/'sibling.md'
        other.write_text('A second explicitly supplied proof.')
        second = jobs.prepare(other, track='nl0', profiles=PROFILES)
        phases = ('BASIS_FINAL_CLOSURE', 'INTERFACE_AUTHORING')
        jobs_and_phases = list(zip((first, second), phases))
        routes = {job['root']: phase for job, phase in jobs_and_phases}
        children = []

        def launch(job_path, root):
            python = ("import sys; sys.path.insert(0, sys.argv[1]); "
                      "from test_job_entry import run_case_pause_fixture; "
                      "run_case_pause_fixture(*sys.argv[2:])")
            child = subprocess.Popen([sys.executable, '-B', '-c', python, str(harness_support.TESTS),
                                      str(job_path), routes[str(root)]], start_new_session=True)
            children.append(child)
            return child

        with patch.object(queue_controller, 'launch_case', launch), \
             patch.object(fault_control.Gate, 'pause', side_effect=AssertionError('Unexpected batch fault')):
            outcomes = queue_controller.serve([first, second], case_concurrency=1)
        self.assertEqual([child.returncode for child in children], [0, 0])
        for job, phase in jobs_and_phases:
            root = Path(job['root'])
            result = outcomes[job['id']]
            self.assertEqual(result['status'], 'PAUSED_ERROR')
            self.assertFalse(result['completion']['workflow_completed'])
            expected = 'BASIS_FINAL_CLOSURE_FAILED' if phase == 'BASIS_FINAL_CLOSURE' else 'INPUT_CONFLICT'
            self.assertEqual(result['retained_error']['status'], expected)
            incident, = fault_control.pending(root)
            self.assertEqual(incident['stage'], phase)
            self.assertFalse(incident['resumable'])
            stage_result = json.loads((root/'fixture-stage/result.json').read_text())
            self.assertFalse(Path(stage_result['workspace_retention']['workspace']).exists())
            self.assertTrue(run_resources.safe_stage_workspace(stage_result))
            self.assertEqual((root/'fixture-stage/draft.txt').read_text(), 'Retained checked work')
            status = execution_state.inspect(root)
            self.assertEqual(status['inspection']['residual_owned_processes'], [])
            observation = owner_observation.snapshot([root])
            self.assertFalse(observation['all_terminal'])
            self.assertEqual(observation['cases'][0]['progress']['status'], 'PAUSED_ERROR')
            for _ in range(2):queue_controller.cancel_batch([root])
            self.assertEqual(fault_control.pending(root), [])
            cancelled = json.loads((root/'case-result.json').read_text())['result']
            self.assertEqual(cancelled['status'], 'CANCELLED')
            self.assertEqual(cancelled['retained_error'], result['retained_error'])
            self.assertEqual(bind(result['pause_incident']['path']), result['pause_incident'])
            observation = owner_observation.snapshot([root])
            self.assertTrue(observation['all_terminal'])
            self.assertEqual(observation['cases'][0]['progress']['status'], 'TERMINAL')

    def test_altering_the_staging_manifest_cannot_add_undeclared_files(self):
        job=self.job();path=Path(job['root'])/'inputs/inputs.json'
        path.write_text(json.dumps({'inputs':[{'id':'secret','path':'../../outside','sha256':'0'*64}]}))
        with self.assertRaisesRegex(ValueError,'manifest changed'):jobs.validate(job)

    def test_freezing_rejects_unknown_tracks_and_missing_authority(self):
        for track in ('unknown','translate','audit-b'):
            with self.assertRaises(ValueError):self.job(track)
        with self.assertRaises(ValueError):self.job(time_budget_seconds=0)
        with self.assertRaises(ValueError):self.job(max_concurrency=0)

    def test_accepted_source_cannot_be_attached_to_a_different_supplied_problem(self):
        source=self.root/'other-source';source.mkdir()
        data=[{'current_standard_receipt_valid':True},{},{'inputs':[{'sha256':'0'*64}]}]
        with patch.object(case_runner.source_preparation,'read_source',return_value=(data,[])):
            with self.assertRaisesRegex(ValueError,'differs from the accepted'):
                self.job('translate',source=source)

    def test_run_profiles_are_phase_local_and_survive_worker_thread_context(self):
        original=(CORE/'nl0/templates/yui-config.json').read_bytes()
        with config.use_profiles(PROFILES):
            self.assertEqual(config.model_profile('audit-a-global')['id'],'gpt-6.1-sol')
            self.assertEqual(config.model_profile('audit-b-review')['id'],'gpt-6-luna')
            with ThreadPoolExecutor(1) as pool:
                result=pool.submit(copy_context().run,config.model_profile,'proof').result()
            self.assertEqual(result['reasoning_effort'],'medium')
        self.assertEqual((CORE/'nl0/templates/yui-config.json').read_bytes(),original)
        self.assertEqual(config.model_profile('proof')['selection_origin'],'installation_defaults')

    def test_first_intake_creates_project_settings_before_target_selection(self):
        command=[sys.executable,'-B',str(CORE/'nl0/scripts/yui.py'),'prepare',str(self.problem),'--track','full']
        r=subprocess.run(command,capture_output=True,text=True)
        self.assertEqual(r.returncode,0,r.stdout+r.stderr)
        self.assertIn(json.loads(r.stdout)['status'],{'TARGET_SELECTION_REQUIRED','TARGET_REVIEW_REQUIRED'})
        self.assertTrue((self.problem.parent/'.yui/yui-config.json').is_file())
        self.assertFalse((self.problem.parent/'rigorous-proof').exists())

    def test_invalid_worker_limits_fail_before_preparation(self):
        parser=argparse.ArgumentParser()
        entrypoint.parsers(parser.add_subparsers(dest='command'))
        for command in ('prepare','run'):
            for track in ('nl0','full','translate'):
                for count in ('0','-1','2.5','true','unknown'):
                    argv=[command,str(self.problem),'--track',track,'--use-config-profiles']
                    if count is not None:argv+=['--max-concurrency',count]
                    with self.subTest(command=command,track=track,count=count), \
                         patch.object(jobs,'prepare') as prepare, \
                         patch.object(entrypoint,'launch') as launch:
                        with self.assertRaisesRegex(ValueError,'concurrency'):
                            entrypoint.dispatch(parser.parse_args(argv))
                        prepare.assert_not_called();launch.assert_not_called()
        self.assertFalse((self.problem.parent/'rigorous-proof').exists())

    def test_omitted_or_auto_workers_prepare_all_tracks_without_confirmation(self):
        from controller_common import bind
        parser=argparse.ArgumentParser()
        entrypoint.parsers(parser.add_subparsers(dest='command'))
        source=self.root/'accepted';source.mkdir()
        for track in ('nl0','full','translate'):
            for count in (None,'auto'):
                argv=['prepare',str(self.problem),'--track',track,'--use-config-profiles',
                      '--target','An explicit synthetic target.']
                if count is not None:argv+=['--max-concurrency',count]
                if track=='translate':argv+=['--source',str(source)]
                with self.subTest(track=track,count=count),patch.object(
                    case_runner.source_preparation,'read_source',return_value=([
                        {'current_standard_receipt_valid':True},{},{'inputs':[{'sha256':bind(self.problem)['sha256']}]}],[])):
                    result=entrypoint.dispatch(parser.parse_args(argv))
                job=json.loads((Path(result['runs'][0])/'job.json').read_text())
                self.assertEqual(job['max_concurrency'],'auto')
                jobs.validate(job)
                for name in ('audit_r_concurrency','proof_concurrency'):
                    if result[name] is not None:
                        self.assertEqual(result[name]['requested'],'auto')
                        self.assertIsNone(result[name]['effective'])

    def test_nl0_public_entry_needs_its_profile_and_local_review_capacity(self):
        parser=argparse.ArgumentParser()
        entrypoint.parsers(parser.add_subparsers(dest='command'))
        args=parser.parse_args(['prepare',str(self.problem),'--track','nl0',
            '--nl0-model','gpt-6.1-sol','--nl0-effort','high','--nl0-speed','standard',
            '--max-concurrency','3','--target','An explicit synthetic target.'])
        result=entrypoint.dispatch(args)
        self.assertIsNone(result['proof_concurrency'])
        job=json.loads((Path(result['runs'][0])/'job.json').read_text())
        self.assertEqual(job['track'],'nl0')
        self.assertEqual(job['profiles']['nl0'],PROFILES['nl0'])
        self.assertEqual(result['audit_r_concurrency']['effective'],3)

    def test_full_public_entry_freezes_both_profiles_and_confirmed_workers(self):
        parser=argparse.ArgumentParser()
        entrypoint.parsers(parser.add_subparsers(dest='command'))
        args=parser.parse_args(['prepare',str(self.problem),'--track','full',
            '--nl0-model','gpt-6.1-sol','--nl0-effort','high','--nl0-speed','standard',
            '--lean-model','gpt-6-luna','--lean-effort','medium','--lean-speed','standard',
            '--max-concurrency','5','--target','An explicit synthetic target.'])
        result=entrypoint.dispatch(args)
        job=json.loads((Path(result['runs'][0])/'job.json').read_text())
        self.assertEqual(job['profiles'],PROFILES)
        self.assertEqual(job['max_concurrency'],5)
        self.assertEqual(result['proof_concurrency']['effective'],5)
        import concurrency
        budgets=concurrency.CaseBudgets(job['max_concurrency'])
        self.assertEqual(budgets.proof.configuration['effective'],5)
        self.assertEqual(budgets.serial.configuration['effective'],1)

    def test_translation_public_entry_needs_only_lean_profile_and_workers(self):
        source=self.root/'accepted';source.mkdir()
        from controller_common import bind
        parser=argparse.ArgumentParser()
        entrypoint.parsers(parser.add_subparsers(dest='command'))
        args=parser.parse_args(['prepare',str(self.problem),'--track','translate',
            '--source',str(source),'--lean-model','gpt-6-luna','--lean-effort','medium',
            '--lean-speed','standard','--max-concurrency','3'])
        with patch.object(case_runner.source_preparation,'read_source',return_value=([
            {'current_standard_receipt_valid':True},{},{'inputs':[{'sha256':bind(self.problem)['sha256']}]}],[])):
            result=entrypoint.dispatch(args)
        job=json.loads((Path(result['runs'][0])/'job.json').read_text())
        self.assertEqual(job['track'],'translate')
        self.assertEqual(job['profiles']['lean'],PROFILES['lean'])
        self.assertEqual(job['max_concurrency'],3)
        self.assertEqual(result['proof_concurrency']['effective'],3)

    def test_public_cli_defaults_workers_to_auto_after_selecting_model_defaults(self):
        result=subprocess.run([sys.executable,'-B',str(CORE/'nl0/scripts/yui.py'),
            'prepare',str(self.problem),'--track','full','--use-config-profiles',
            '--target','An explicit synthetic target.'],
            capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr+result.stdout)
        prepared=json.loads(result.stdout)
        job=json.loads((Path(prepared['runs'][0])/'job.json').read_text())
        self.assertEqual(job['max_concurrency'],'auto')
        self.assertIsNone(prepared['proof_concurrency']['effective'])
        self.assertIsNone(prepared['audit_r_concurrency']['effective'])

    def test_default_run_dispatches_auto_to_frozen_case_without_starting_a_model(self):
        parser=argparse.ArgumentParser()
        entrypoint.parsers(parser.add_subparsers(dest='command'))
        args=parser.parse_args(['run',str(self.problem),'--track','full','--use-config-profiles',
            '--target','An explicit synthetic target.','--detach'])
        with patch.object(entrypoint,'launch',return_value={'status':'SYNTHETIC_DISPATCH'}) as launch:
            entrypoint.dispatch(args)
        job=launch.call_args.args[0][0]
        self.assertEqual(job['max_concurrency'],'auto')
        jobs.validate(job)

    def test_backend_checks_selected_model_and_effort_without_fallback(self):
        job=self.job();home=self.root/'auth';home.mkdir()
        (home/'models_cache.json').write_text(json.dumps({'models':[{'slug':'gpt-6.1-sol','supported_reasoning_levels':[{'effort':'low'}]}]}))
        with patch.object(entrypoint,'auth_home',return_value=home):
            with self.assertRaisesRegex(ValueError,'does not advertise'):entrypoint.preflight_profiles(job)
        with self.assertRaisesRegex(ValueError,'Standard speed only'):
            config.validate_profile({**PROFILES['nl0'],'speed':'unsupported'})

    def test_run_and_execute_dispatch_to_the_actual_launcher(self):
        parser=argparse.ArgumentParser()
        entrypoint.parsers(parser.add_subparsers(dest='command'))
        for command in ('run','execute'):
            with self.subTest(command=command):
                if command=='run':
                    argv=['run',str(self.problem),'--track','nl0',
                          '--nl0-model','gpt-6.1-sol','--nl0-effort','high','--nl0-speed','standard',
                          '--max-concurrency','2','--target','An explicit synthetic target.']
                else:
                    argv=['execute',self.job()['root']]
                args=parser.parse_args(argv+['--detach','--case-concurrency','3'])
                with patch.object(entrypoint,'launch',return_value={'status':'LAUNCH_CONTROL_ONLY'}) as launcher:
                    result=entrypoint.dispatch(args)
                    self.assertEqual(result['status'],'LAUNCH_CONTROL_ONLY')
                    if command=='run':self.assertIn('source_policy_notice',result)
                launcher.assert_called_once()
                self.assertEqual(launcher.call_args.kwargs,{'detached':True,'case_concurrency':3})
                self.assertEqual(len(launcher.call_args.args[0]),1)
                jobs.validate(launcher.call_args.args[0][0])

    def test_author_and_reviewer_inputs_do_not_include_sibling_or_prior_verdict(self):
        job=self.job();root=Path(job['root']);out=root/'nl0/0001'
        (self.problem.parent/'old-verdict.json').write_text('{"verdict":"PASS"}')
        nl0_author.prepare(root/'inputs',out)
        docs=json.loads((out/'inputs/inputs.json').read_text())['inputs']
        self.assertEqual([r['id'] for r in docs],['problem.md'])

    def test_normal_public_entry_dispatches_the_retained_role_controller(self):
        import nl0_review_loop
        import concurrency
        job=self.job();root=Path(job['root']);serial=concurrency.serial_budget()
        local=concurrency.Budget(concurrency.resolve(2),role='audit_r')
        expected={'graph':str(root/'nl0/current/nl0.json'),'spec':str(root/'nl0/current/spec.json'),'audit_a':str(root/'nl0/current/audit-a.json')}
        with patch.object(nl0_review_loop,'run',return_value=expected) as runner,patch.object(full_workflow,'audit_source') as legacy:
            result=case_runner.nl0_work(job,None,serial,lambda *a,**k:None,audit_budget=local)
        self.assertEqual(result,expected);self.assertEqual(runner.call_count,1);legacy.assert_not_called()
        self.assertIs(runner.call_args.args[1],serial);self.assertIs(runner.call_args.args[2],local)
        self.assertEqual(runner.call_args.kwargs,{'restored':None,'prior':[],'initial_issues':None,
                                                 'sessions':None,'route_graph':True,'derived':False})

    def test_first_pass_policy_stops_after_actual_first_nonpass(self):
        job=self.job(policy='first-pass')
        with patch.object(case_runner,'source_key',return_value='source'), \
             patch.object(case_runner,'author_stage',return_value=self.root/'source') as author, \
             patch.object(full_workflow,'audit_source',return_value={'full_acceptance':False}), \
             patch.object(case_runner,'repair_obligations') as repair:
            with self.assertRaises(StageFailure):case_runner.nl0_work(job,None,None,lambda *a,**k:None)
        self.assertEqual(author.call_count,1);repair.assert_not_called()

    def test_case_has_separate_serial_and_five_proof_slots_and_no_new_a_for_translation(self):
        source=self.root/'accepted';source.mkdir()
        from controller_common import bind
        with patch.object(case_runner.source_preparation,'read_source',return_value=([
            {'current_standard_receipt_valid':True},{},{'inputs':[{'sha256':bind(self.problem)['sha256']}]}],[])):
            job=self.job('translate',source=source,max_concurrency=5)
        def translate(job,authority,budgets,progress):
            self.assertEqual(budgets.serial.configuration['effective'],1)
            self.assertEqual(budgets.proof.configuration['effective'],5)
            self.assertEqual(config.model_profile('proof')['id'],'gpt-6-luna')
            return {'status':'SYNTHETIC_CONTROL_ONLY'}
        with patch.object(case_runner.source_preparation,'read_source'), \
             patch.object(case_runner,'translation_work',side_effect=translate), \
             patch.object(case_runner,'nl0_work') as author, \
             patch('fault_control.Gate.pause',side_effect=execution_state.Cancelled('Synthetic user cancellation')):
            result=case_runner.execute(job)
        author.assert_not_called();self.assertFalse(result['completion']['acceptance_target_satisfied'])
        self.assertFalse(execution_state.inspect(Path(job['root']))['inspection']['residual_owned_processes'])

    def test_progress_snapshot_write_failure_does_not_abort_the_active_case(self):
        import workflow_execution
        import runtime_snapshot

        job = self.job()
        root = Path(job['root'])
        ordinary_write = execution_state.atomic
        misses = []

        def transient(path, value):
            if Path(path) == root/'execution-status.json' and value.get('phase') == 'BASIS_TEST_PROGRESS' and not misses:
                misses.append(path)
                raise OSError('transient observation snapshot failure')
            ordinary_write(path, value)

        def execute(job, recorder, budgets, progress, *, snapshot):
            self.assertEqual(snapshot,job['runtime_snapshot'])
            progress(job['case'], 'BASIS_TEST_PROGRESS')
            self.assertEqual(json.loads(recorder.path.read_text())['phase'], 'BASIS_TEST_PROGRESS')
            return {'status':'CANCELLED', 'fixture_progress_returned':True}

        with patch.object(workflow_execution, 'run', execute), patch.object(execution_state, 'atomic', transient), \
                patch.object(case_runner.case_outcomes,'terminal',wraps=case_runner.case_outcomes.terminal) as terminal, \
                patch.object(runtime_snapshot,'validate',wraps=runtime_snapshot.validate) as snapshot, \
                patch('fault_control.Gate.pause', side_effect=execution_state.Cancelled('Unexpected fixture pause')) as pause:
            result = case_runner.execute(job)
        self.assertEqual(len(misses), 1)
        self.assertTrue(result.get('fixture_progress_returned'), result)
        self.assertEqual(json.loads((root/'execution-status.json').read_text())['observation_write']['failures'], 1)
        pause.assert_not_called()
        self.assertEqual((terminal.call_count,snapshot.call_count),(1,1))

    def test_execute_launch_scans_runtime_once_before_the_batch_process(self):
        import runtime_snapshot
        from types import SimpleNamespace
        job=self.job();root=Path(job['root'])
        parser=argparse.ArgumentParser();entrypoint.parsers(parser.add_subparsers(dest='command'))
        args=parser.parse_args(['execute',str(root),'--detach'])
        child=SimpleNamespace(pid=123,poll=lambda:None)
        with patch.object(runtime_snapshot,'validate',wraps=runtime_snapshot.validate) as validate, \
             patch.object(entrypoint,'preflight_profiles'), patch('runtime_config.verify'), \
             patch.object(entrypoint,'subprocess') as process_api, \
             patch('owner_observation.handoff',return_value={}), \
             patch.object(execution_state,'observe_launched_child',return_value=None):
            process_api.Popen.return_value=child
            result=entrypoint.dispatch(args)
        self.assertEqual(result['status'],'DISPATCHED',result)
        self.assertEqual(validate.call_count,1)
        self.assertIn(str(root/'runtime/nl0/scripts/queue_controller.py'),process_api.Popen.call_args.args[0])

    def test_synchronous_batch_reuses_the_launcher_preflight(self):
        import queue_controller
        import runtime_snapshot
        job=self.job()
        def child(job_file,out):
            from controller_common import write
            write(out/'case-result.json',{'result':{'status':'CANCELLED'}})
            return subprocess.Popen([sys.executable,'-B','-c','pass'],start_new_session=True)
        with patch.object(entrypoint,'preflight_profiles'),patch('runtime_config.verify'), \
             patch.object(queue_controller,'launch_case',side_effect=child), \
             patch.object(runtime_snapshot,'validate',wraps=runtime_snapshot.validate) as validate:
            response=entrypoint.launch([job])
        self.assertEqual(response['outcomes'][job['id']]['status'],'CANCELLED',response)
        self.assertEqual(validate.call_count,1)

    def test_standalone_copy_prepares_and_reports_without_repository_or_test_support(self):
        elsewhere=self.root/'unrelated working directory';elsewhere.mkdir()
        parent=self.root/'standalone';install=parent/'renamed skill root'
        shutil.copytree(CORE,install,ignore=shutil.ignore_patterns('__pycache__','results','.git','.venv','tests'))
        foreign=parent/'library';foreign.mkdir()
        (foreign/'foundations.json').write_text('Unrelated sibling; must never be read.')
        for obsolete_override in (None,str(foreign)):
            with self.subTest(obsolete_override=obsolete_override):
                env=os.environ.copy();env.pop('YUI_LIBRARY_ROOT',None)
                if obsolete_override:env['YUI_LIBRARY_ROOT']=obsolete_override
                command=[sys.executable,'-B',str(install/'nl0/scripts/yui.py')]
                result=subprocess.run(command+['prepare',str(self.problem),'--track','nl0',
                    '--nl0-model','gpt-6.1-sol','--nl0-effort','high','--nl0-speed','standard',
                    '--max-concurrency','2','--target','An explicit synthetic target.'],
                    cwd=elsewhere,env=env,capture_output=True,text=True)
                self.assertEqual(result.returncode,0,result.stderr+result.stdout)
                prepared=json.loads(result.stdout);run=Path(prepared['runs'][0])
                status=subprocess.run(command+['status',str(run)],cwd=elsewhere,env=env,capture_output=True,text=True)
                self.assertEqual(status.returncode,0,status.stderr)
                self.assertEqual(json.loads(status.stdout)[str(run)]['phase'],'PREPARED_NOT_STARTED')
                self.assertFalse((install/'tests').exists())
                self.assertFalse((install/'rigorous-proof').exists())
                job=json.loads((run/'job.json').read_text())
                frozen=run/'runtime'
                self.assertTrue(all(Path(row['path']).is_relative_to(frozen) for row in job['runtime']))
                self.assertNotIn('library_catalog',job)
                self.assertNotIn('library_root',job['runtime_snapshot'])
                self.assertFalse((frozen/'library').exists())


if __name__=='__main__':unittest.main()
