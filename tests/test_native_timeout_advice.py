"""Native failure routing controls; no provider, model or compiler is started."""
import harness_support
from copy import deepcopy
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import controller_common
import ir
import model_pilot
import pilot_common
import run_graph
import runtime_config
import strategy_bank as bank
from lean_fixtures import LIFT, norm_plan


REVISED = 'intro r\nexact (enorm_eq_iff_norm_eq).2 (h_H001 r)'


def wall_timeout():
    return dict(exit_code=124,stdout='',stderr='Retained native timeout diagnostic.',
                timed_out=True,error_kind='LEAN_TIMEOUT',timeout_scope='native_call',
                timeout_seconds=300,status='LEAN-CHECK-FAILED')


def native_timeout(file,work,**options):
    limit=options['timeout']
    return dict(wall_timeout(),timeout_seconds=limit,wall_seconds=limit,
                native_limits={'timeout_seconds':limit,'max_heartbeats':runtime_config.native_heartbeats()})


def heartbeat_timeout():
    return dict(exit_code=1,stdout=('Check.lean:20:4: error: (deterministic) timeout at '
        '`isDefEq`, maximum number of heartbeats (200000) has been reached\n'),stderr='',
        status='LEAN-CHECK-FAILED')


class NativeTimeoutAdviceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='native-timeout-advice-')
        self.addCleanup(self.temp.cleanup)  # Close registered recorders before removing their logs.
        self.root=Path(self.temp.name).resolve();self.stages=[]
        for name in ('source.json','contract.json'):
            shutil.copyfile(harness_support.FIXTURES/'lean/examples/case1_norm_sup'/name,
                            self.root/name)
        self.cp=self.root/'contract.json';self.plan=norm_plan(self.cp)

    def tearDown(self):
        for stage in self.stages:shutil.rmtree(stage.work,ignore_errors=True)

    def stage(self,arm='yui',**kwargs):
        stage=model_pilot.Stage(self.root/f'stage-{len(self.stages)}',self.cp,'proof',None,
                               self.plan,'T001',instruction_arm=arm,**kwargs)
        self.stages.append(stage);return stage

    def test_interrupted_launch_retains_only_yui_author_drafts(self):
        from types import SimpleNamespace
        class PowerLoss(BaseException):pass
        for arm,private in [('yui',False),('yui',True),('direct',False)]:
            for tool in ('check_transition','submit_transition','check_auxiliary'):
                with self.subTest(arm=arm,private=private,tool=tool):
                    stage=self.stage(arm,private_worker=private)
                    kind='auxiliary' if tool=='check_auxiliary' else 'proof'
                    path=stage.logs/'lean-drafts'/f'{kind}-0001.json'
                    args={'proof':LIFT}
                    if kind=='auxiliary':args['statement']=stage.bound_packet['target']
                    at_launch=[]
                    def launch(*args,**kwargs):
                        at_launch.append(ir.load(path) if path.exists() else None)
                        return SimpleNamespace(pid=123,returncode=None)
                    with patch.object(pilot_common,'subprocess') as native, \
                            patch.object(pilot_common,'capture_process',return_value={'pid':123}), \
                            patch.object(pilot_common,'terminate_owned',return_value=True), \
                            patch('run_resources.register_child',side_effect=PowerLoss):
                        native.Popen.side_effect=launch
                        with self.assertRaises(PowerLoss):stage.dispatch(tool,args)
                    self.assertIsNone(stage.accepted)
                    self.assertFalse(stage.local_helpers)
                    self.assertFalse((stage.logs/'local-helpers.json').exists())
                    if arm=='direct':
                        self.assertEqual(at_launch,[None])
                        self.assertFalse(path.exists())
                        continue
                    expected={'statement':stage.bound_packet['target'],'proof':LIFT,'check':{'status':'CHECK_PENDING'}}
                    if kind=='proof':expected['proof_package']=LIFT
                    self.assertEqual(at_launch,[expected])
                    self.assertEqual(ir.load(path),expected)
                    self.assertEqual(stage.own_lean_drafts[kind],{1:expected})

    def test_deadline_before_first_launch_consumes_no_draft(self):
        import execution_state as execution, lean_timeout_policy as policy, time
        for scope in ('stage','case'):
            for when in ('environment','snapshot','draft'):
                with self.subTest(scope=scope,when=when):
                    stage=self.stage()
                    recorder=execution.Recorder(self.root/f'{scope}-{when}','limits',model_pilot.concurrency.resolve(1))
                    self.addCleanup(recorder.close,'CONTROL_FINISHED')
                    def expire():
                        if scope=='stage':policy.stage_deadline.set(time.monotonic()-1)
                        else:recorder.deadline=time.monotonic()-1
                    target,method=(pilot_common,'lean_env') if when=='environment' else (recorder,'lean_started')
                    prepare=getattr(target,method)
                    def delayed(*args,**kwargs):
                        result=prepare(*args,**kwargs)
                        if when!='draft':expire()
                        return result
                    writes=[]
                    atomic=execution.atomic
                    def save(path,value):
                        atomic(path,value)
                        if Path(path).parent==stage.logs/'lean-drafts':
                            writes.append(value['check'])
                            if when=='draft':expire()
                    error=TimeoutError if scope=='stage' else execution.CaseDeadlineExceeded
                    with execution.activate(recorder,'T001'),patch.object(execution,'atomic',side_effect=save), \
                            patch.object(target,method,side_effect=delayed),patch.object(pilot_common,'subprocess') as native:
                        with self.assertRaises(error):
                            if scope=='case':
                                stage.dispatch('check_auxiliary',{'statement':stage.bound_packet['target'],'proof':LIFT})
                            else:stage.dispatch('submit_transition',{'proof':LIFT})
                        native.Popen.assert_not_called()
                    self.assertEqual(writes,[{'status':'CHECK_PENDING'}] if when=='draft' else [])
                    self.assertFalse(list((stage.logs/'lean-drafts').glob('*')))
                    self.assertEqual(stage.own_lean_drafts,{'proof':{},'auxiliary':{}})
                    self.assertEqual(stage.lean_calls,0)
                    self.assertIsNone(stage.accepted)
                    if when!='environment':
                        task=recorder.state['tasks']['T001']
                        self.assertEqual(ir.load(task['latest_lean_check']['log_path'])['status'],'NOT_STARTED')
                        self.assertFalse(task.get('last_target_check'))

    def test_private_author_uses_the_same_binding_for_lookup_and_st020(self):
        core=self.root/'runtime'
        bound=bank.reference_bindings(('lean',),self.root/'strategy-reference')
        manifest=self.root/'runtime-manifest.json'
        ir.write(manifest,{'runtime_root':str(core),'original_core':str(self.root/'absent'),'files':[]})
        ir.write(self.root/'job.json',{'runtime_snapshot':{'manifest':{'sha256':bank.sha(manifest)}}})
        with patch.object(bank,'reference_policy',return_value=bank.reference_policy()), \
                patch.object(bank,'HERE',core/'nl02lean'),patch.object(bank,'BANK',core/'nl02lean/bank'):
            policy=bank.freeze_native_timeout_policy(self.root/'queue',binding=bound['lean'])
            main=self.stage(strategy_banks=bound,timeout_policy=policy)
            private=self.stage(private_worker=True)
        for stage in (main,private):
            self.assertEqual(stage.strategy_banks,bound)
            self.assertEqual(stage.native_timeout_snapshot['status'],'READY')
            self.assertEqual(stage.native_timeout_snapshot['card_sha256'],policy['card_sha256'])
            self.assertNotIn('find_strategies',stage.tool_names)
        for query in ({'bank':'lean'},{'bank':'lean','ids':['ST020']}):
            reply=main.dispatch('consult_strategy',query)
            self.assertEqual(reply['status'],'cards' if 'ids' in query else 'catalog')
            self.assertEqual(private.dispatch('consult_strategy',query),reply)

    def test_main_and_private_authors_receive_bound_advice_only_on_resource_failure(self):
        bound=bank.reference_bindings(('lean',),self.root/'strategy-reference')
        policy=bank.freeze_native_timeout_policy(self.root/'queue',binding=bound['lean'])
        with patch.object(bank,'BANK',self.root/'absent'):
            stages=(self.stage(strategy_banks=bound,timeout_policy=policy),
                    self.stage(private_worker=True,strategy_banks=bound))
        for stage in stages:
            for result,kind in [(wall_timeout(),'NATIVE_WALL_TIMEOUT'),(heartbeat_timeout(),'NATIVE_HEARTBEAT_EXHAUSTED')]:
                with patch.object(ir,'check',return_value=result), \
                        patch.object(stage,'rpc',side_effect=AssertionError('No extra model call')):
                    failed=stage.dispatch('check_transition',{'proof':LIFT})
                self.assertFalse(failed['accepted'])
                self.assertIsNone(stage.accepted)
                advice=failed['repair_advice']
                self.assertEqual((advice['status'],advice['trigger']),('ADVICE_DELIVERED',kind))
                self.assertEqual(advice['strategy']['id'],'ST020')
                self.assertEqual(advice['card_sha256'],policy['card_sha256'])
                self.assertEqual(stage.api_calls,0)
        unavailable=bank.freeze_native_timeout_policy(self.root/'missing',bank=self.root/'absent')
        stage=self.stage(strategy_banks=bound,timeout_policy=unavailable)
        self.assertEqual(stage.native_timeout_snapshot['status'],'UNAVAILABLE')
        self.assertEqual(stage.dispatch('consult_strategy',{'bank':'lean'})['status'],'catalog')

    def test_author_can_raise_a_short_local_limit_but_cannot_bypass_the_cap(self):
        import project_config
        config=ir.load(project_config.template())
        config['timeouts']['initial_native_seconds']=180
        path=self.root/'limits.json';ir.write(path,config)
        with project_config.use(path),patch.object(pilot_common,'_run_lean',side_effect=native_timeout) as native:
            stage=self.stage()
            first=stage.dispatch('check_transition',{'proof':LIFT})
            self.assertEqual(first['timeout_seconds'],180)
            self.assertEqual(first['authorized_timeout_seconds'],1200)
            self.assertIn('Retained native timeout diagnostic.',first['stderr'])
            second=stage.dispatch('submit_transition',{'edit':{'base':1},'timeout_seconds':780})
            self.assertEqual(second['timeout_seconds'],780)
            self.assertEqual(first['lean_sha256'],second['lean_sha256'])
            self.assertEqual(stage.dispatch('check_transition',{'proof':LIFT})['prior_candidate'],1)
            third=stage.dispatch('check_transition',{'proof':LIFT,'timeout_seconds':5400})
            self.assertEqual(third['timeout_seconds'],1200)
            blocked=stage.dispatch('submit_transition',{'proof':LIFT,'timeout_seconds':2400})
            self.assertEqual(blocked['prior_candidate'],3)
            self.assertEqual([call.kwargs['timeout'] for call in native.call_args_list],[180,780,1200])
            self.assertEqual(stage.own_lean_drafts['proof'][2]['proof_package'],LIFT)
            self.assertEqual((stage.api_calls,stage.lean_calls),(0,3))
            fresh=self.stage()
            self.assertEqual(fresh.dispatch('check_transition',{'proof':LIFT,'timeout_seconds':780})['timeout_seconds'],780)
            for other in (self.stage(arm='direct'),self.stage(private_worker=True)):
                self.assertEqual(other.dispatch('check_transition',{'proof':LIFT})['timeout_seconds'],1200)
                for tool in other.tools:
                    if tool['name'] in ('check_transition','submit_transition'):
                        self.assertNotIn('timeout_seconds',tool['inputSchema']['properties'])

    def test_invalid_local_timeout_never_creates_a_draft_or_native_call(self):
        stage=self.stage()
        with patch.object(pilot_common,'_run_lean',side_effect=AssertionError('Invalid timeout reached Lean')):
            for name in ('check_transition','submit_transition'):
                for value in (None,0,-1,True,False,'60',float('inf'),float('nan')):
                    with self.subTest(name=name,value=value):
                        reply=stage.dispatch(name,{'proof':LIFT,'timeout_seconds':value})
                        self.assertFalse(reply['accepted'])
                        self.assertIn('error',reply)
        self.assertEqual(stage.own_lean_drafts['proof'],{})
        self.assertEqual(stage.lean_calls,0)

    def test_timeout_then_unchanged_submit_keeps_the_original_check(self):
        import execution_state
        import native_workspace
        stage=self.stage()
        recorder=execution_state.Recorder(self.root/'run','transition',model_pilot.concurrency.resolve(1))
        self.addCleanup(recorder.close,'CONTROL_FINISHED')
        stage.execution=recorder;stage.execution_task='T001'
        with execution_state.activate(recorder,'T001'), \
                patch.object(pilot_common,'_run_lean',side_effect=native_timeout) as native, \
                patch.object(native_workspace,'temporary',wraps=native_workspace.temporary) as workspace, \
                patch.object(recorder,'target_checked',wraps=recorder.target_checked) as checked:
            first=stage.dispatch('check_transition',{'proof':LIFT})
            self.assertEqual(first['error_kind'],'LEAN_TIMEOUT')
            self.assertEqual(first['timeout_seconds'],1200)
            proof=stage.logs/'lean-drafts/proof-0001.json'
            saved=proof.read_bytes()
            last=deepcopy(recorder.state['tasks']['T001']['last_target_check'])
            progress=stage.proof_progress.metadata()
            blocked=stage.dispatch('submit_transition',{'edit':{'base':1}})
            self.assertEqual(native.call_count,1)
            self.assertEqual((workspace.call_count,checked.call_count,stage.lean_calls),(1,1,1))
            self.assertEqual(recorder.state['tasks']['T001']['last_target_check'],last)
            self.assertEqual(stage.proof_progress.metadata(),progress)
            with patch.object(recorder,'cancelled',return_value=True), self.assertRaises(execution_state.Cancelled):
                stage.dispatch('check_transition',{'proof':LIFT})
            self.assertEqual(native.call_count,1)
        self.assertFalse(blocked['accepted'])
        self.assertFalse(blocked['stage_complete'])
        self.assertEqual(blocked['feedback_kind'],'candidate_rejected')
        self.assertEqual(blocked['prior_candidate'],1)
        self.assertIn('1200',blocked['error'])
        self.assertIn('Retained native timeout diagnostic.',blocked['error'])
        self.assertIn('read_lean_draft',blocked['next_action'])
        self.assertNotIn('exit_code',blocked)
        self.assertNotIn('candidate',blocked)
        self.assertNotIn('timed_out',blocked)
        self.assertIsNone(stage.accepted)
        self.assertEqual(list(stage.own_lean_drafts['proof']),[1])
        self.assertEqual(list(proof.parent.iterdir()),[proof])
        self.assertEqual(proof.read_bytes(),saved)
        logs=[json.loads(line) for line in (stage.logs/'tools.jsonl').read_text().splitlines()]
        self.assertEqual([row['tool'] for row in logs],['check_transition','submit_transition'])
        self.assertEqual(logs[-1]['result'],blocked)
        draft=stage.dispatch('read_lean_draft',dict(kind='proof',candidate=blocked['prior_candidate'],start=1,end=1))
        self.assertEqual(draft['actual_check'],json.loads(saved)['check'])

    def test_timeout_follows_rendered_proof_across_checks_edits_and_submissions(self):
        stage=self.stage(timeout_policy={'status':'UNAVAILABLE'})
        with patch.object(pilot_common,'_run_lean',side_effect=native_timeout) as native:
            first=stage.dispatch('submit_transition',{'proof':LIFT})
            self.assertEqual(first['repair_advice']['status'],'UNAVAILABLE')
            for args in ({'proof':LIFT},{'edit':{'base':1}},{'proof':'\n  '+LIFT+'\n'}):
                blocked=stage.dispatch('check_transition',args)
                self.assertEqual(blocked['prior_candidate'],1)
                self.assertNotIn('repair_advice',blocked)
            self.assertEqual(native.call_count,1)
            edit={'base':1,'old':'exact fun r => ','new':'intro r\nexact '}
            revised=stage.dispatch('check_transition',{'edit':edit})
            self.assertEqual(revised['candidate'],2)
            self.assertNotEqual(first['lean_sha256'],revised['lean_sha256'])
            self.assertEqual(stage.dispatch('check_transition',{'edit':{'base':2}})['prior_candidate'],2)
            self.assertEqual(stage.dispatch('submit_transition',{'proof':LIFT})['prior_candidate'],1)
            changed=stage.dispatch('submit_transition',{'proof':LIFT.replace(' r',' x')})
            self.assertEqual(changed['candidate'],3)
            self.assertEqual((native.call_count,stage.lean_calls),(3,3))
        self.assertEqual(stage.api_calls,0)

    def test_recheck_requires_changed_effective_limits_or_environment_for_same_source(self):
        import lean_libraries
        stage=self.stage()
        def check():
            return stage.dispatch('check_transition',{'proof':LIFT})
        with patch.object(pilot_common,'_run_lean',side_effect=native_timeout) as native:
            self.assertEqual(check()['timeout_seconds'],1200)
            with patch.object(stage,'lean_timeout',return_value=2400):
                self.assertEqual(check()['prior_candidate'],1)
                with patch.object(runtime_config,'configured_timeout',return_value=1800):
                    self.assertEqual(check()['timeout_seconds'],1800)
                    self.assertEqual(check()['prior_candidate'],2)
            with patch.object(runtime_config,'native_heartbeats',return_value=runtime_config.native_heartbeats()+1):
                self.assertEqual(check()['candidate'],3)
                self.assertEqual(check()['prior_candidate'],3)
            with patch.object(lean_libraries,'identity',return_value=['changed-library']):
                self.assertEqual(check()['candidate'],4)
            self.assertEqual(check()['prior_candidate'],1)
            self.assertEqual([c.kwargs['timeout'] for c in native.call_args_list],[1200,1800,1200,1200])

    def test_other_failures_never_suppress_the_next_transition(self):
        stage=self.stage()
        limit=dict(wall_timeout(),timeout_seconds=1200)
        cases=[dict(exit_code=1,stdout='type mismatch',stderr=''),heartbeat_timeout(),
               dict(limit,exit_code=130,cancelled=True),
               dict(limit,timeout_scope='stage',error_kind='STAGE_DEADLINE'),
               dict(limit,timeout_scope='whole_case',error_kind='CASE_DEADLINE'),
               dict(exit_code=124,stdout='',stderr='timeout'),limit]
        with patch.object(pilot_common,'_run_lean',side_effect=cases) as native:
            for number,case in enumerate(cases,1):
                reply=stage.dispatch('check_transition',{'proof':LIFT})
                self.assertEqual((reply['candidate'],reply['exit_code']),(number,case['exit_code']))
            self.assertEqual(native.call_count,len(cases))

    def test_transition_timeouts_stay_in_the_main_author_session(self):
        with patch.object(pilot_common,'_run_lean',side_effect=native_timeout) as native:
            for stage in (self.stage(),self.stage()):
                self.assertEqual(stage.dispatch('check_transition',{'proof':LIFT})['candidate'],1)
                self.assertEqual(stage.dispatch('check_transition',{'proof':LIFT})['prior_candidate'],1)
            for stage in (self.stage(arm='direct'),self.stage(private_worker=True)):
                for number in (1,2):
                    self.assertEqual(stage.dispatch('check_transition',{'proof':LIFT})['candidate'],number)
            for _ in range(2):
                result=ir.check(self.cp,self.plan,{'T001':LIFT},only='T001')
                self.assertEqual(result['error_kind'],'LEAN_TIMEOUT')
            self.assertEqual(native.call_count,8)
        stage=self.stage()
        with patch.object(ir,'check_auxiliary',side_effect=[wall_timeout(),wall_timeout()]) as auxiliary:
            for number in (1,2):
                failed=stage.dispatch('check_auxiliary',{'statement':'True','proof':'trivial'})
                self.assertEqual(failed['candidate'],number)
            self.assertEqual(auxiliary.call_count,2)

    def test_wall_timeout_delivers_advice_and_repair_stays_in_same_worker(self):
        stage=self.stage()
        with patch.object(ir,'check',return_value=wall_timeout()), \
                patch.object(stage,'rpc',side_effect=AssertionError('No extra model call')):
            failed=stage.dispatch('submit_transition',{'proof':LIFT})
        self.assertFalse(failed['accepted']);self.assertFalse(failed['stage_complete'])
        self.assertIsNone(stage.accepted)
        advice=failed['repair_advice']
        self.assertEqual(advice['status'],'ADVICE_DELIVERED')
        self.assertEqual(advice['strategy']['id'],'ST020')
        self.assertEqual(advice['card_sha256'],stage.native_timeout_snapshot['card_sha256'])
        saved=json.loads((stage.logs/'lean-drafts/proof-0001.json').read_text())
        self.assertEqual(saved['check']['repair_advice'],advice)
        logged=json.loads((stage.logs/'tools.jsonl').read_text().splitlines()[-1])
        self.assertEqual(logged['result']['repair_advice'],advice)
        self.assertEqual(stage.api_calls,0)
        passed=dict(exit_code=0,stdout='',stderr='',status='LOCAL-PROOF-CHECKED')
        with patch.object(ir,'check',return_value=passed):
            accepted=stage.dispatch('submit_transition',{'proof':REVISED})
        self.assertTrue(accepted['stage_complete'])
        self.assertEqual(stage.accepted,{'proof':REVISED})
        self.assertEqual(stage.api_calls,0)
        self.assertNotIn('repair_advice',accepted)

    def test_auxiliary_heartbeat_failure_receives_same_local_advice(self):
        stage=self.stage();result=heartbeat_timeout()
        with patch.object(ir,'check_auxiliary',return_value=result):
            failed=stage.dispatch('check_auxiliary',{'statement':'True','proof':'trivial'})
        self.assertEqual(failed['repair_advice']['trigger'],'NATIVE_HEARTBEAT_EXHAUSTED')
        self.assertIsNone(stage.accepted)
        self.assertEqual(failed['stdout'],result['stdout'])
        self.assertEqual(stage.own_lean_drafts['auxiliary'][1]['check'],failed)

    def test_success_ordinary_error_and_cancel_do_not_search(self):
        stage=self.stage()
        cases=[dict(exit_code=0,stdout='',stderr=''),
               dict(exit_code=1,stdout='Check.lean:1:1: error: type mismatch',stderr=''),
               dict(wall_timeout(),exit_code=130,cancelled=True)]
        with patch.object(bank,'search',side_effect=AssertionError('No advice lookup')):
            for result in cases:
                with self.subTest(result=result),patch.object(ir,'check',return_value=deepcopy(result)):
                    reply=stage.dispatch('check_transition',{'proof':'trivial'})
                    self.assertNotIn('repair_advice',reply)

    def test_provider_cleanup_and_unstructured_timeouts_are_not_native_routing(self):
        cases=[dict(wall_timeout(),error_kind='PROVIDER_ERROR'),
               dict(exit_code=124,stdout='',stderr='timeout'),
               dict(exit_code=1,stdout='RuntimeError: Native process cleanup could not be confirmed',stderr=''),
               dict(heartbeat_timeout(),exit_code=0),
               dict(heartbeat_timeout(),feedback_kind='candidate_rejected')]
        with patch.object(bank,'search',side_effect=AssertionError('No advice lookup')):
            for result in cases:
                with self.subTest(result=result):
                    self.assertIsNone(bank.native_timeout_feedback(result,'0.0.1',None))
        stage=self.stage()
        with patch.object(ir,'check',side_effect=RuntimeError('Native process cleanup could not be confirmed')):
            with self.assertRaisesRegex(RuntimeError,'cleanup'):stage.dispatch('check_transition',{'proof':'trivial'})

    def test_direct_arm_gets_no_timeout_strategy_or_snapshot(self):
        stage=self.stage(arm='direct')
        with patch.object(bank,'search',side_effect=AssertionError('Direct arm cannot query advice')), \
                patch.object(ir,'check',return_value=wall_timeout()):
            failed=stage.dispatch('check_transition',{'proof':'trivial'})
        self.assertNotIn('repair_advice',failed)
        self.assertIsNone(stage.native_timeout_snapshot)
        self.assertNotIn('ST020',stage.system)
        self.assertFalse((stage.logs/'harness-snapshot/nl02lean/bank').exists())

    def test_frozen_card_survives_live_bank_change_and_is_manifest_bound(self):
        live=self.root/'live-bank';shutil.copytree(bank.BANK,live)
        with patch.object(bank,'BANK',live):stage=self.stage()
        (live/'cards/ST020.json').write_text('damaged after stage entry')
        with patch.object(ir,'check',return_value=wall_timeout()):
            failed=stage.dispatch('check_transition',{'proof':'trivial'})
        self.assertEqual(failed['repair_advice']['status'],'ADVICE_DELIVERED')
        with patch.object(stage,'start_process',side_effect=RuntimeError('OFFLINE_PROCESS_BOUNDARY')), \
                patch.object(stage,'pause_error',side_effect=__import__('execution_state').Cancelled('Synthetic user cancellation')):
            stage._execute()
        manifest=json.loads((stage.logs/'execution-manifest.json').read_text())
        card=next(row for row in manifest['runtime_files'] if row['path']=='nl02lean/bank/cards/ST020.json')
        self.assertEqual(card['sha256'],stage.native_timeout_snapshot['card_sha256'])
        self.assertEqual(manifest['native_timeout_policy']['policy'],bank.NATIVE_TIMEOUT_POLICY)

    def test_cross_version_advice_and_missing_or_tampered_data_keep_failure_unaccepted(self):
        missing=bank.freeze_native_timeout_policy(self.root/'missing-snapshot',bank=self.root/'absent-bank')
        self.assertEqual(missing['status'],'UNAVAILABLE')
        stage=self.stage();snapshot=stage.native_timeout_snapshot
        other_version=bank.native_timeout_feedback(wall_timeout(),'0.0.3',snapshot)
        self.assertEqual(other_version['status'],'ADVICE_DELIVERED')
        self.assertTrue(other_version['reference_only'])
        self.assertTrue(other_version['current_environment_verification_required'])
        path=Path(snapshot['bank_root'])/'cards/ST020.json';path.write_bytes(path.read_bytes()+b' ')
        with patch.object(ir,'check',return_value=wall_timeout()):
            failed=stage.dispatch('submit_transition',{'proof':'trivial'})
        self.assertEqual(failed['repair_advice']['status'],'UNAVAILABLE')
        self.assertIn('changed',failed['repair_advice']['reason'])
        self.assertEqual(failed['exit_code'],124)
        self.assertEqual(failed['stderr'],wall_timeout()['stderr'])
        self.assertFalse(failed['accepted']);self.assertIsNone(stage.accepted)

    def test_optional_strategy_data_is_outside_mandatory_runtime_bindings(self):
        core=self.root/'runtime';core.mkdir(parents=True)
        (core/'SKILL.md').write_text('Test skill')
        shutil.copytree(bank.BANK,core/'nl02lean/bank')
        with patch.object(controller_common,'CORE',core):rows=controller_common.runtime_bindings()
        card=core/'nl02lean/bank/cards/ST020.json'
        self.assertNotIn(str(card.resolve()),{row['path'] for row in rows})
        card.write_bytes(card.read_bytes()+b' ')
        controller_common.verify_bindings(rows)

    def test_full_queue_delivers_phase_frozen_advice_with_free_form_bank_off(self):
        live=self.root/'queue-live-bank';shutil.copytree(bank.BANK,live)
        plan_path=self.root/'plan.json';ir.write(plan_path,self.plan)
        replies=[]

        def execute(stage):
            self.stages.append(stage)
            with patch.object(ir,'check',return_value=wall_timeout()):
                replies.append(stage.dispatch('check_transition',{'proof':'trivial'}))
            return {'status':'NO_ACCEPTED_ARTIFACT'},None

        def queue(cpath,plan,worker,**kwargs):
            # Phase entry has already frozen the card; later library edits must
            # not alter the newly started worker's advice.
            (live/'cards/ST020.json').write_text('changed after queue entry')
            worker('T001',ir.local_packet(cpath,plan,'T001'))
            return {'status':'GRAPH_UNFINISHED','proofs':{}}

        out=self.root/'queue'
        with patch.object(bank,'BANK',live),patch.object(model_pilot.Stage,'execute',execute), \
                patch.object(run_graph.scheduler,'prove_graph',side_effect=queue):
            result=run_graph.run(self.cp,plan_path,out,max_concurrency=1,bank=False)
        self.assertEqual(result['status'],'GRAPH_UNFINISHED')
        self.assertEqual(replies[0]['repair_advice']['status'],'ADVICE_DELIVERED')
        config=json.loads((out/'configuration.json').read_text())
        self.assertFalse(config['bank_enabled'])
        self.assertEqual(config['native_timeout_policy']['status'],'READY')


if __name__=='__main__':unittest.main()
