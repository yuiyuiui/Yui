import harness_support
import shutil
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

import ir
import run_graph
from lean_fixtures import shared_fixture as fixture, LIFT, SUP


def draft_writes(writer,stage):
    return [(Path(call.args[0]).name,call.args[1]['check']) for call in writer.call_args_list
            if Path(call.args[0]).parent==stage.logs/'lean-drafts']


class PackagingTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix='graph-package-'))
        self.addCleanup(shutil.rmtree, self.temp)
        self.cpath, self.plan = fixture(self.temp/'original')
        self.ppath = self.cpath.parent/'plan.json'
        ir.write(self.ppath, self.plan)

    def owned_recorder(self):
        import concurrency,execution_state
        problem=self.temp/'problem.md';problem.write_text('Synthetic local repair cache test.')
        job=harness_support.direct_controller_job(problem,track='full',profiles=harness_support.PROFILES,output=self.temp/'owned')
        recorder=execution_state.Recorder(Path(job['root']),'synthetic',concurrency.resolve(1))
        self.addCleanup(recorder.close, 'CANCELLED')
        return recorder

    def test_body_repair_reuses_only_identical_case_owned_native_checks(self):
        import execution_state
        recorder=self.owned_recorder()
        with execution_state.activate(recorder,'T001'),patch.object(ir,'run_lean',wraps=ir.run_lean) as native:
            first=ir.check(self.cpath,self.plan,{'T001':LIFT},only='T001')
            repeat=ir.check(self.cpath,self.plan,{'T001':LIFT},only='T001')
            self.assertEqual(native.call_count,1);self.assertTrue(repeat['native_reused'])
            self.assertEqual(repeat['axioms'],first['axioms'])
            ir.check(self.cpath,self.plan,{'T002':SUP},only='T002')
            failed=ir.check(self.cpath,self.plan,{'T001':'exact True.intro'},only='T001')
            self.assertNotEqual(failed['exit_code'],0)
            ir.check(self.cpath,self.plan,{'T002':SUP},only='T002')
            self.assertEqual(native.call_count,3)
            file=Path(repeat['reused_native']['path']);file.write_text('{}')
            with self.assertRaises(ValueError):ir.check(self.cpath,self.plan,{'T001':LIFT},only='T001')

    def test_verified_local_success_precedes_the_author_timeout(self):
        import execution_state, model_pilot, pilot_common
        from test_native_timeout_advice import native_timeout
        stage = model_pilot.Stage(self.temp/'author', self.cpath, 'proof', None, self.plan, 'T001')
        self.addCleanup(stage.release_resources, 'USER_CANCELLED')
        recorder = self.owned_recorder()
        with execution_state.activate(recorder, 'T001'):
            with patch.object(pilot_common, '_run_lean', side_effect=native_timeout):
                first = stage.dispatch('check_transition', {'proof': LIFT, 'timeout_seconds': 180})
                blocked = stage.dispatch('submit_transition', {'edit': {'base': 1}, 'timeout_seconds': 180})
                self.assertEqual(blocked['prior_candidate'], first['candidate'])
            with patch.object(ir, 'run_lean', wraps=ir.run_lean) as native:
                independent = ir.check(self.cpath, self.plan, {'T001': LIFT}, only='T001')
                self.assertTrue(ir.native_succeeded(independent), independent)
                with patch.object(execution_state,'atomic',wraps=execution_state.atomic) as writes:
                    submitted = stage.dispatch('submit_transition', {'edit': {'base': 1}, 'timeout_seconds': 180})
                self.assertTrue(submitted['stage_complete'], submitted)
                self.assertTrue(submitted['native_reused'])
                self.assertEqual(submitted['candidate'], 2)
                self.assertEqual(native.call_count, 1)
                self.assertEqual(draft_writes(writes,stage),[('proof-0002.json',stage.own_lean_drafts['proof'][2]['check'])])

    def test_native_timeout_finishes_one_draft_and_blocks_an_unchanged_submit(self):
        import execution_state, model_pilot
        stage=model_pilot.Stage(self.temp/'timed',self.cpath,'proof',None,self.plan,'T001')
        self.addCleanup(stage.release_resources,'USER_CANCELLED')
        with patch.object(execution_state,'atomic',wraps=execution_state.atomic) as writes, \
                patch.object(ir,'run_lean',wraps=ir.run_lean) as native:
            first=stage.dispatch('check_transition',{'proof':LIFT,'timeout_seconds':0.05})
            self.assertEqual(first['error_kind'],'LEAN_TIMEOUT')
            blocked=stage.dispatch('submit_transition',{'edit':{'base':1},'timeout_seconds':0.05})
            self.assertEqual(blocked['prior_candidate'],1)
        self.assertEqual((native.call_count,stage.lean_calls),(1,1))
        path=stage.logs/'lean-drafts/proof-0001.json'
        self.assertEqual(list(path.parent.iterdir()),[path])
        row=ir.load(path)
        self.assertEqual(stage.own_lean_drafts['proof'],{1:row})
        self.assertEqual(row['check']['status'],'LEAN-CHECK-FAILED')
        self.assertTrue(row['check']['timed_out'])
        self.assertEqual(draft_writes(writes,stage),[(path.name,{'status':'CHECK_PENDING'}),(path.name,row['check'])])

    def test_helper_prefix_survives_unstarted_target_and_only_one_draft_is_finalized(self):
        import execution_state as execution, lean_timeout_policy, model_pilot, time
        stage=model_pilot.Stage(self.temp/'prefix',self.cpath,'proof',None,self.plan,'T001')
        self.addCleanup(stage.release_resources,'USER_CANCELLED')
        recorder=self.owned_recorder()
        args={'statement':stage.bound_packet['target'],'proof':LIFT}
        checks=[]
        start=recorder.lean_started
        def snapshot(*args):
            row=start(*args)
            checks.append(row['log_path'])
            if len(checks)==2:lean_timeout_policy.stage_deadline.set(time.monotonic()-1)
            return row
        with execution.activate(recorder,'T001'),patch.object(recorder,'lean_started',side_effect=snapshot), \
                patch.object(execution,'atomic',wraps=execution.atomic) as writes:
            with self.assertRaisesRegex(TimeoutError,'Stage deadline'):
                stage.dispatch('check_auxiliary',args)
        self.assertEqual(len(checks),2)
        self.assertTrue(ir.native_succeeded(ir.load(checks[0])))
        self.assertEqual(ir.load(checks[1])['status'],'NOT_STARTED')
        row=ir.load(stage.logs/'lean-drafts/auxiliary-0001.json')
        self.assertEqual(row,stage.own_lean_drafts['auxiliary'][1])
        self.assertEqual(row['proof'],LIFT)
        self.assertEqual(row['check']['status'],'UNFINISHED')
        self.assertNotIn('exit_code',row['check'])
        self.assertEqual(draft_writes(writes,stage),[('auxiliary-0001.json',{'status':'CHECK_PENDING'}),
                                                   ('auxiliary-0001.json',row['check'])])
        self.assertFalse(stage.local_helpers)
        self.assertFalse((stage.logs/'local-helpers.json').exists())
        with execution.activate(recorder,'T001'),patch.object(execution,'atomic',wraps=execution.atomic) as writes:
            checked=stage.dispatch('check_auxiliary',args)
            self.assertTrue(checked['auxiliary_valid'],checked)
            self.assertEqual(checked['native_calls'],1)
            cached=stage.dispatch('check_auxiliary',dict(args,replace=checked['helper']['name']))
            self.assertEqual(cached['native_calls'],0)
        self.assertEqual((checked['candidate'],cached['candidate']),(2,3))
        self.assertEqual([(file,check.get('status'),check.get('auxiliary_valid')) for file,check in draft_writes(writes,stage)],
                         [('auxiliary-0002.json','CHECK_PENDING',None),('auxiliary-0002.json',None,True),
                          ('auxiliary-0003.json',None,True)])
        self.assertEqual(len(stage.local_helpers),1)
        self.assertIsNone(stage.accepted)

    def test_timeout_recheck_follows_the_checked_helper_source(self):
        import model_pilot, pilot_common
        from test_native_timeout_advice import native_timeout, REVISED
        stage = model_pilot.Stage(self.temp/'helpers', self.cpath, 'proof', None, self.plan, 'T001')
        self.addCleanup(stage.release_resources, 'USER_CANCELLED')
        statement = stage.bound_packet['target']
        original = stage.dispatch('check_auxiliary', {'statement': statement, 'proof': LIFT})
        self.assertTrue(original.get('auxiliary_valid'), original)
        name = original['helper']['name']
        body = 'exact ' + original['helper']['application']
        retry = {'edit': {'base': 1}}
        with patch.object(pilot_common, '_run_lean', side_effect=native_timeout) as native:
            first = stage.dispatch('check_transition', {'proof': body})
            self.assertEqual(first['error_kind'], 'LEAN_TIMEOUT')
            self.assertEqual(native.call_count, 1)
        failed = stage.dispatch('check_auxiliary', dict(statement=statement, replace=name, proof='exact True.intro'))
        self.assertFalse(failed['accepted'])
        with patch.object(ir, 'run_lean', side_effect=AssertionError('Unchanged helper source')):
            self.assertEqual(stage.dispatch('submit_transition', retry)['prior_candidate'], 1)
            stage.local_helpers[0]['check']['wall_seconds'] += 1
            self.assertEqual(stage.dispatch('check_transition', retry)['prior_candidate'], 1)
        fixed = stage.dispatch('check_auxiliary', dict(statement=statement, replace=name, proof=REVISED))
        self.assertEqual(fixed['helper']['name'], name, fixed)
        with patch.object(pilot_common, '_run_lean', wraps=pilot_common._run_lean) as native:
            final = stage.dispatch('submit_transition', retry)
            self.assertTrue(final['stage_complete'], final)
            self.assertEqual(native.call_count, 1)
        self.assertEqual(final['candidate'], 2)
        self.assertNotEqual(final['lean_sha256'], first['lean_sha256'])
        self.assertEqual(stage.accepted['proof']['body'], body)
        self.assertEqual([h['proof'] for h in stage.accepted['proof']['helpers']], [REVISED])

    def test_own_draft_pages_preserve_lines_and_check_evidence(self):
        import model_pilot
        stage=model_pilot.Stage(self.temp/'read',self.cpath,'proof',None,self.plan,'T001')
        self.addCleanup(stage.release_resources,'USER_CANCELLED')
        check={'status':'CHECK_PENDING'}
        for kind,count in [('proof',120),('auxiliary',412)]:
            lines=[f'-- line {i}' for i in range(count)]
            stage.own_lean_drafts[kind][1]={'statement':'True','proof':'\n'.join(lines),'check':check}
            args=dict(kind=kind,candidate=1,start=1,end=500)
            page=stage.dispatch('read_lean_draft',args)
            self.assertNotIn('error',page)
            self.assertEqual((page['start'],page['end'],page['total_lines']),(1,min(count,250),count))
            self.assertEqual(page['actual_check'],check)
            self.assertEqual(page['has_more'],count>250)
            self.assertEqual(page['next_start'],251 if count>250 else None)
            body=page['proof'].splitlines()
            if page['has_more']:
                last=stage.dispatch('read_lean_draft',{**args,'start':page['next_start']})
                self.assertEqual((last['start'],last['end'],last['next_start']),(251,count,None))
                body.extend(last['proof'].splitlines())
            self.assertEqual(body,lines)
        for bad in ({'start':0},{'start':501},{'end':True},{'candidate':2},{'kind':'foreign'}):
            with self.subTest(bad=bad):
                self.assertIn('error',stage.dispatch('read_lean_draft',{**args,**bad}))
        self.assertIsNone(stage.accepted)
        self.assertEqual(stage.lean_calls,0)

    def test_retained_draft_edit_checks_the_whole_result_with_real_lean(self):
        import model_pilot
        stage = model_pilot.Stage(self.temp/'edit', self.cpath, 'proof', None, self.plan, 'T001')
        self.addCleanup(stage.release_resources, 'USER_CANCELLED')
        broken = '\n  have h : True := True.intro\n  exact True.intro'
        failure = stage.dispatch('check_transition', {'proof': broken})
        self.assertFalse(failure['accepted'])
        self.assertEqual(failure['draft_errors'][0]['draft_line'], 3)
        # The end-to-end native path must still reject an unresolved suffix.
        missing = stage.dispatch('submit_transition', {'edit': {'base': 1, 'old': 'exact True.intro', 'new': 'done'}})
        self.assertFalse(missing['stage_complete'])
        self.assertIsNone(stage.accepted)
        fixed = stage.dispatch('check_transition', {'edit': {'base': 1, 'old': 'exact True.intro', 'new': LIFT}})
        self.assertTrue(fixed['accepted'])
        self.assertFalse(fixed['stage_complete'])
        final = stage.dispatch('submit_transition', {'edit': {'base': fixed['candidate']}})
        self.assertTrue(final['stage_complete'])
        self.assertEqual(stage.own_lean_drafts['proof'][1]['proof'], broken)
        expected = broken.replace('exact True.intro', LIFT)
        self.assertEqual(stage.accepted['proof'], expected)
        for number in range(1,5):
            row=ir.load(stage.logs/'lean-drafts'/f'proof-{number:04d}.json')
            self.assertEqual(row,stage.own_lean_drafts['proof'][number])
            self.assertEqual(row['check']['status'],'LEAN-CHECK-FAILED' if number<=2 else 'LOCAL-PROOF-CHECKED')
            self.assertEqual(row['check']['stage_complete'],number==4)
        independent = ir.check(self.cpath, self.plan, {'T001': expected}, only='T001')
        self.assertEqual(independent['lean_sha256'],
                         stage.own_lean_drafts['proof'][final['candidate']]['check']['lean_sha256'])

    def test_private_proof_constructor_connects_diagnosis_to_the_actual_owner_path(self):
        import proof_obligations,proof_diagnosis,model_pilot,concurrency,private_handoff
        observed=[]
        class StopBeforeModel(BaseException):pass
        def execute(stage):
            self.assertIsNotNone(stage.diagnose_obstruction)
            with patch.object(proof_diagnosis,'run_private',return_value={'route':'UNRESOLVED'}) as diagnostic:
                self.assertEqual(stage.diagnose_obstruction(stage,{'located':'actual'},stage.logs/'diagnostic'),{'route':'UNRESOLVED'})
                observed.append(diagnostic.call_args.args[1])
            stage.release_resources('USER_CANCELLED')
            raise StopBeforeModel()
        with patch.object(model_pilot.Stage,'execute',execute),self.assertRaises(StopBeforeModel):
            request=private_handoff.issue(self.temp/'private',identity='B001',header='import Mathlib\n',parameters=[],
                premises=[],target='True',statement='Truth.',route='Use True.intro.')
            proof_obligations.deliver(request,concurrency.Budget(concurrency.resolve(1)))
        self.assertEqual(observed,[{'located':'actual'}])

    def test_packaged_graph_keeps_exact_input_binding(self):
        copied, plan = run_graph.package(self.cpath, self.ppath, self.temp/'run')
        self.assertEqual(ir.digest(copied), ir.digest(self.cpath))
        self.assertEqual(ir.validate(copied, plan)[2], ['T001','T002'])
        self.assertEqual(ir.local_packet(copied, plan, 'T002'), ir.local_packet(self.cpath, self.plan, 'T002'))

    def test_packaging_rejects_source_path_escape(self):
        shutil.copyfile(self.cpath.parent/'source.json', self.temp/'source.json')
        c = ir.load(self.cpath)
        c['source']['path'] = '../source.json'
        ir.write(self.cpath, c)
        self.plan['contract_sha256'] = ir.digest(self.cpath)
        ir.write(self.ppath, self.plan)
        with self.assertRaisesRegex(ir.Invalid, 'stage the source'):
            run_graph.package(self.cpath, self.ppath, self.temp/'run')

    def test_native_assembly_records_fresh_node_stages_without_model_calls(self):
        objects=[];packets={}
        def fake_execute(stage):
            objects.append(stage)
            packets[stage.step]=stage.proof_packet()
            self.assertEqual(packets[stage.step],ir.local_packet(stage.cpath,stage.plan,stage.step))
            path=Path(stage.task_request['path'])
            self.assertEqual(path.name,stage.step+'.json')
            self.assertEqual(ir.load(path)['node'],stage.step)
            self.assertEqual(stage.own_lean_drafts,{'proof':{},'auxiliary':{}})
            shutil.rmtree(stage.work)
            return {'status':'NEUTRAL_SOFTWARE_CONTROL','api_calls':0},{'proof':LIFT if stage.step=='T001' else SUP}
        out=self.temp/'native-control'
        with patch.object(run_graph.pilot.Stage,'execute',fake_execute):
            result=run_graph.run(self.cpath,self.ppath,out)
        self.assertEqual(result['status'],'FRAGMENT_ASSEMBLED')
        self.assertEqual(len({id(x) for x in objects}),2)
        self.assertEqual(len({str(x.work) for x in objects}),2)
        self.assertEqual([x['id'] for x in packets['T002']['inputs']],['T001'])
        self.assertNotIn('execution-status',str(packets))
        state=ir.load(out/'execution-status.json')
        self.assertEqual(state['controller']['state'],'FINALIZED')
        self.assertEqual(state['counts']['LOCAL_CHECKED'],2)
        self.assertIsNone(state['usage']['confirmed_tokens'])
        self.assertIn('execution_state.py',ir.load(out/'configuration.json')['script_sha256'])

    def test_same_case_exact_bodies_are_natively_rechecked_without_a_model_stage(self):
        previous=self.temp/'prior-software-fixture'
        oldc,_=run_graph.package(self.cpath,self.ppath,previous)
        ir.write(previous/'report.json',{'status':'FRAGMENT_ASSEMBLED','contract_sha256':ir.digest(oldc)})
        ir.write(previous/'proofs.json',{'contract_sha256':ir.digest(oldc),
            'plan_sha256':ir.digest(previous/'inputs/plan.json'),'proofs':{'T001':LIFT,'T002':SUP}})
        out=self.temp/'current-native-recheck'
        with patch.object(run_graph.pilot,'Stage',side_effect=AssertionError('No model stage for an identical checked program')):
            result=run_graph.run(self.cpath,self.ppath,out,prior_run=previous)
        self.assertEqual(result['status'],'FRAGMENT_ASSEMBLED')
        self.assertEqual(result['worker_calls'],0)
        self.assertEqual(len(list((out/'reused').glob('*/origin.json'))),2)

    def test_rejected_reuse_reaches_own_worker_with_current_failure_and_retained_body(self):
        import proof_reuse
        previous=self.temp/'explicit-prior';previous.mkdir();observed={}
        candidate={'body':'exact True.intro','previous_run':str(previous),
                   'scope':'Synthetic cache candidate; eligibility tested separately.'}
        def lookup(prior,cpath,plan,step,**kwargs):return candidate if step=='T001' else None
        def execute(stage):
            if stage.step=='T001':
                row=stage.own_lean_drafts['proof'][1]
                observed.update(row);self.assertNotEqual(row['check']['exit_code'],0)
                self.assertEqual(row['proof'],candidate['body']);self.assertIsNone(stage.accepted)
            else:self.assertEqual(stage.own_lean_drafts,{'proof':{},'auxiliary':{}})
            shutil.rmtree(stage.work)
            return {'status':'NEUTRAL_SOFTWARE_CONTROL','api_calls':0},{'proof':LIFT if stage.step=='T001' else SUP}
        with patch.object(proof_reuse,'candidate',side_effect=lookup),patch.object(run_graph.pilot.Stage,'execute',execute):
            result=run_graph.run(self.cpath,self.ppath,self.temp/'reuse-repair',prior_run=previous,max_concurrency=1)
        self.assertEqual(result['status'],'FRAGMENT_ASSEMBLED');self.assertTrue(observed)


if __name__ == '__main__': unittest.main()
