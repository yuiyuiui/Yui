"""The configured resource policy reaches the actual Lean executable."""
import harness_support
import json
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

import execution_state as execution
import ir
import lean_timeout_policy as policy
import model_pilot
import native_workspace
import owner_observation
import project_config
import runtime_config
import pilot_common
from lean_fixtures import LIFT, shared_fixture


class NativeResourceTests(unittest.TestCase):
    def test_helpers_local_proofs_and_fragment_still_launch_with_one_job(self):
        from audit_b_fixtures import fixture
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw)
            cp,pp,bp,_=fixture(root/'case')
            plan,proofs=ir.load(pp),ir.load(bp)['proofs']
            with patch.object(subprocess,'Popen',wraps=subprocess.Popen) as launch:
                helper=ir.check_auxiliary(cp,plan,'T001','p','exact h_H001',out=root/'helper')
                local=ir.check(cp,plan,proofs,only='T001')
                fragment=ir.check(cp,plan,proofs)
            self.assertTrue(helper['auxiliary_valid'],helper)
            self.assertEqual(local['status'],'LOCAL-PROOF-CHECKED',local)
            self.assertEqual(fragment['status'],'FRAGMENT-ASSEMBLED',fragment)
            commands=[c.args[0] for c in launch.call_args_list if c.args and
                      str(c.args[0][-1]).endswith('.lean')]
            self.assertGreaterEqual(len(commands),3)
            for command in commands:
                with self.subTest(source=Path(command[-1]).name):
                    self.assertEqual(command.count('-j'),1)
                    self.assertEqual(command[command.index('-j')+1],'1')

    def test_heartbeat_config_rejects_unlimited_bool_negative_and_noninteger(self):
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw)
            for value in [0,-1,True,False,None,'20000000',2.5]:
                ir.write(root/'yui-config.json',{'lean':{'max_heartbeats':value}})
                with self.subTest(value=value),patch.object(runtime_config,'CORE',root),self.assertRaises(ValueError):
                    runtime_config.native_heartbeats()
            ir.write(root/'yui-config.json',{'lean':{'max_heartbeats':20000000}})
            with patch.object(runtime_config,'CORE',root):self.assertEqual(runtime_config.native_heartbeats(),20000000)

    def test_real_lean_reads_20m_and_shorter_call_deadline_is_recorded(self):
        with tempfile.TemporaryDirectory(prefix='native-limit-test-') as raw:
            work=Path(raw);(work/'output').mkdir()
            path=work/'output/Policy.lean'
            path.write_text('import Lean\nopen Lean Elab Command\nrun_cmd logInfo m!"actualHeartbeats={maxHeartbeats.get (← getOptions)}"\n')
            result=pilot_common.run_lean(path,work,timeout=20)
            self.assertEqual(result['exit_code'],0,result)
            self.assertIn('actualHeartbeats=20000000',result['stdout'])
            self.assertEqual(result['native_limits'],{'timeout_seconds':20,'max_heartbeats':20000000})

    def test_real_lean_deadline_reaps_process_and_preserves_policy(self):
        with tempfile.TemporaryDirectory(prefix='native-limit-timeout-') as raw:
            work=Path(raw);(work/'output').mkdir()
            path=work/'output/Slow.lean'
            path.write_text('import Lean\n#eval IO.sleep 5000\n')
            result=pilot_common.run_lean(path,work,timeout=.05)
            self.assertEqual(result['exit_code'],124,result)
            self.assertTrue(result['timed_out'])
            self.assertEqual(result['native_limits'],{'timeout_seconds':.05,'max_heartbeats':20000000})
            self.assertEqual(result['timeout_scope'],'native_call')


class NativeAdmissionTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()

    def recorder(self,root,limit=1):
        self.config=self.root/project_config.NAME
        config=ir.load(project_config.template())
        config['lean']['max_processes']=limit
        ir.write(self.config,config)
        with project_config.use(self.config):
            recorder=execution.Recorder(root,'admission',{})
        self.addCleanup(recorder.close,'CONTROL_FINISHED')
        recorder.task('parent',state='RUNNING')
        recorder.task('T001',state='RUNNING',parent_task='parent')
        return recorder

    def author(self,name):
        cp,plan=shared_fixture(self.root/name/'case')
        stage=model_pilot.Stage(self.root/name/'author',cp,'proof',None,plan,'T001')
        self.addCleanup(stage.release_resources,'USER_CANCELLED')
        return stage

    def test_free_slot_needs_only_one_nonblocking_acquisition(self):
        recorder=self.recorder(self.root/'run')
        slots=recorder._lean_slots
        with patch.object(slots,'acquire',wraps=slots.acquire) as acquire, \
                patch.object(recorder,'activity') as activity,patch('time.sleep') as sleep:
            with recorder.lean_slot('T001'):
                pass
            acquire.assert_called_once_with(blocking=False)
            activity.assert_not_called()
            sleep.assert_not_called()

    def test_wait_stops_before_reservation_environment_draft_or_launch(self):
        for scope,error in [('parent',execution.Cancelled),('stage',TimeoutError),
                            ('case',execution.CaseDeadlineExceeded)]:
            with self.subTest(scope=scope):
                recorder=self.recorder(self.root/scope/'run')
                stage=self.author(scope)
                activity=recorder.activity
                def interrupt(task,kind):
                    activity(task,kind)
                    if kind!='WAITING_FOR_LEAN_SLOT':return
                    rows=recorder.state['tasks']
                    instant=owner_observation.timestamp(execution.now())
                    self.assertEqual(owner_observation.longest_blocker(rows,rows,instant)['activity'],kind)
                    if scope=='stage':policy.stage_deadline.set(time.monotonic()+.03)
                    elif scope=='case':recorder.deadline=time.monotonic()+.03
                    else:
                        recorder.flush(force=True)
                        execution.request_cancel(recorder.root,'parent')
                with execution.activate(recorder,'T001'),recorder.lean_slot('other'), \
                        patch.object(recorder,'activity',side_effect=interrupt), \
                        patch.object(native_workspace,'record',wraps=native_workspace.record) as fence, \
                        patch('staging_storage.reserve') as reserve,patch.object(pilot_common,'lean_env') as env, \
                        patch.object(recorder,'lean_started') as start:
                    with self.assertRaises(error):
                        stage.dispatch('check_transition',{'proof':LIFT})
                    self.assertFalse(recorder._lean_slots.acquire(blocking=False))
                    reserve.assert_not_called()
                    env.assert_not_called()
                    start.assert_not_called()
                    fence.assert_called_once()
                    self.assertEqual(fence.call_args.kwargs,{'confirmed':True,'phase':'not-started'})
                    self.assertFalse(fence.call_args.args[0].exists())
                    self.assertFalse(stage.own_lean_drafts['proof'])
                    self.assertFalse((stage.logs/'lean-drafts').exists())
                    self.assertEqual(stage.lean_calls,0)
                    self.assertNotEqual(recorder.state['tasks']['T001']['activity'],'WAITING_FOR_LEAN_SLOT')

    def test_compiler_failure_timeout_and_launch_error_release_only_after_cleanup(self):
        recorder=self.recorder(self.root/'run')
        work=self.root/'native'
        path=work/'output/Example.lean'
        path.parent.mkdir(parents=True)
        stop=recorder.stop_process
        def confirm(process):
            self.assertFalse(recorder._lean_slots.acquire(blocking=False))
            return stop(process)
        with execution.activate(recorder,'T001'),patch.object(recorder,'stop_process',side_effect=confirm):
            path.write_text('example : False := True.intro\n')
            with patch.object(pilot_common.subprocess,'Popen',side_effect=OSError('launch failed')), \
                    self.assertRaisesRegex(OSError,'launch failed'):
                pilot_common.run_lean(path,work)
            self.assertEqual(pilot_common.run_lean(path,work)['exit_code'],1)
            path.write_text('#eval IO.sleep 5000\n')
            self.assertTrue(pilot_common.run_lean(path,work,timeout=.1)['timed_out'])
            path.write_text('example : True := True.intro\n')
            self.assertTrue(ir.native_succeeded(pilot_common.run_lean(path,work)))
            self.assertTrue(all(p.poll() is not None for p in recorder._handles.values()))

    def test_unconfirmed_exit_retains_only_its_slot_and_never_strands_waiters(self):
        for limit in (1,2):
            recorder=self.recorder(self.root/f'run-{limit}',limit)
            work=self.root/f'native-{limit}'
            path=work/'output/Example.lean'
            path.parent.mkdir(parents=True)
            path.write_text('example : True := True.intro\n')
            with self.subTest(limit=limit),execution.activate(recorder,'T001'):
                with patch.object(recorder,'stop_process',return_value=False), \
                        self.assertRaisesRegex(RuntimeError,'cleanup could not be confirmed'):
                    pilot_common.run_lean(path,work)
                recorder.deadline=time.monotonic()+5
                if limit==1:
                    with self.assertRaises(execution.LaunchBlocked):
                        with recorder.lean_slot('other'):self.fail('uncertain slot reused')
                else:
                    with recorder.lean_slot('other'):
                        self.assertFalse(recorder._lean_slots.acquire(blocking=False))
                self.assertEqual(len(recorder._handles),1)
                self.assertTrue(all(p.poll() is not None for p in recorder._handles.values()))

    def test_success_cache_and_repeated_timeout_bypass_admission(self):
        from test_native_timeout_advice import native_timeout
        problem=self.root/'problem.md'
        problem.write_text('Synthetic cache test.')
        job=harness_support.direct_controller_job(problem,track='full',profiles=harness_support.PROFILES,
                                                  output=self.root/'owned')
        recorder=self.recorder(Path(job['root']))
        stage=self.author('cache')
        with execution.activate(recorder,'T001'):
            with patch.object(pilot_common,'_run_lean',side_effect=native_timeout):
                first=stage.dispatch('check_transition',{'proof':LIFT})
            with patch.object(recorder,'lean_slot',side_effect=AssertionError('duplicate admission')):
                repeated=stage.dispatch('submit_transition',{'proof':LIFT})
                self.assertEqual(repeated['prior_candidate'],first['candidate'])
            self.assertTrue(ir.native_succeeded(ir.check(stage.cpath,stage.plan,{'T001':LIFT},only='T001')))
            with patch.object(recorder,'lean_slot',side_effect=AssertionError('cache admission')):
                submitted=stage.dispatch('submit_transition',{'proof':LIFT})
                self.assertTrue(submitted['native_reused'])
                self.assertTrue(submitted['stage_complete'])

    def test_wait_after_helper_prefix_keeps_one_unfinished_draft(self):
        for scope,error in [('parent',execution.Cancelled),('stage',TimeoutError)]:
            with self.subTest(scope=scope):
                recorder=self.recorder(self.root/scope/'run')
                stage=self.author(scope)
                path=stage.logs/'lean-drafts/auxiliary-0001.json'
                native,activity=ir.run_lean,recorder.activity
                results=[]
                def interrupt(task,kind):
                    activity(task,kind)
                    if kind!='WAITING_FOR_LEAN_SLOT':return
                    self.assertEqual(ir.load(path)['check'],{'status':'CHECK_PENDING'})
                    if scope=='stage':policy.stage_deadline.set(time.monotonic()-1)
                    else:
                        recorder.flush(force=True)
                        execution.request_cancel(recorder.root,'parent')
                def compete(*args,**kwargs):
                    if not results:
                        results.append(native(*args,**kwargs))
                        return results[0]
                    with recorder.lean_slot('other'):
                        return native(*args,**kwargs)
                with execution.activate(recorder,'T001'),patch.object(ir,'run_lean',side_effect=compete), \
                        patch.object(recorder,'activity',side_effect=interrupt),self.assertRaises(error):
                    stage.dispatch('check_auxiliary',{'proof':LIFT,'statement':stage.bound_packet['target']})
                self.assertTrue(ir.native_succeeded(results[0]))
                row=ir.load(path)
                self.assertEqual(row['check']['status'],'UNFINISHED')
                self.assertNotIn('exit_code',row['check'])
                self.assertEqual(stage.own_lean_drafts['auxiliary'],{1:row})
                self.assertEqual(len(recorder._handles),1)
                self.assertFalse(stage.local_helpers)


if __name__=='__main__':unittest.main()
