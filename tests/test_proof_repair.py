"""Offline progress/escalation controls; no provider or scientific proof runs."""
import harness_support
import copy
import io
import json
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import execution_state
import execution_health
import full_workflow as full
import ir
import model_pilot
import native_client
import proof_diagnosis
import proof_repair
import scheduler
import concurrency
from lean_fixtures import shared_fixture, LIFT


class ProofRepairTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.cpath,self.plan=shared_fixture(self.root/'source');self.stages=[]

    def tearDown(self):
        for stage in self.stages:shutil.rmtree(stage.work,ignore_errors=True)
        self.temp.cleanup()

    def stage(self,*,arm='yui',private=False,logs=None):
        stage=model_pilot.Stage(logs or self.root/f'worker-{len(self.stages)}',self.cpath,'proof',None,
            self.plan,'T001',instruction_arm=arm,private_worker=private)
        stage.budget=concurrency.Budget(concurrency.resolve(1),role='proof')
        # Synthetic qualified diagnosis for handoff-path controls only.
        stage.diagnose_obstruction=lambda author,report,out: {
            'route':'SOURCE_REVIEW_REQUIRED' if report['layer']=='source' else 'LOCAL_PROOF_REPAIR',
            'scope':'Synthetic controller fixture, not a mathematical review'}
        self.stages.append(stage);return stage

    def simulate(self,stage,actions=None,finish=None):
        number=[0]
        def rpc(method,params,seconds=30):
            self.assertEqual(method,'turn/start');number[0]+=1
            self.assertLess(number[0],30,'A no-progress loop escaped the controller')
            return {'turn':{'id':str(number[0])}}
        def receive(predicate,deadline):
            n=number[0]
            if actions:actions(stage,n)
            if finish and n==finish:stage.accepted={'proof':'synthetic fixture only'}
            event={'method':'turn/completed','params':{'turn':{'id':str(n),'status':'completed'}}}
            self.assertTrue(predicate(event));return event
        stage.thread_id='offline-control';stage.rpc=rpc;stage.receive_until=receive
        return stage.solve_turns('Synthetic fixed input; no external call'),number[0]

    def report(self):
        return {'layer':'source','explanation':'Compare the supplied target with its located source statement.',
                'locations':['/target','/source_steps/0/text'],'candidates':[],
                'source_issue':{'kind':'MISSING_JUSTIFICATION',
                    'source_quote':ir.local_packet(self.cpath,self.plan,'T001')['source_steps'][0]['text'],
                    'hypotheses':'Synthetic allowed hypotheses','claim':'Synthetic test claim',
                    'defect':'Synthetic missing mathematical implication',
                    'why_not_lean_difficulty':'Controller fixture only; no mathematical verdict'}}

    def test_empty_compiler_obstruction_does_not_close_the_author(self):
        stage=self.stage()
        result=stage.dispatch('report_proof_obstruction',dict(self.report(),layer='interface'))
        self.assertIn('failed own-context check',result['error'])
        self.assertIsNone(stage.repair_request);self.assertFalse(stage.submission_closed)

    def test_normal_body_error_stays_local_even_with_failed_candidate(self):
        stage=self.stage()
        with patch.object(ir,'check',return_value={'exit_code':1,'stdout':'fixture tactic error'}):
            stage.dispatch('check_transition',{'proof':'exact h_H001'})
        result=stage.dispatch('report_proof_obstruction',dict(self.report(),layer='local_proof',
            candidates=[{'kind':'proof','candidate':1}]))
        self.assertIn('stay with this author',result['error']);self.assertIsNone(stage.repair_request)

    def test_successful_helper_does_not_establish_interface_obstruction(self):
        stage=self.stage();stage.own_lean_drafts['auxiliary'][1]={'statement':'True',
            'proof':'trivial','check':{'exit_code':0}}
        result=stage.dispatch('report_proof_obstruction',dict(self.report(),layer='interface',
            candidates=[{'kind':'auxiliary','candidate':1}]))
        self.assertIn('failed own-context check',result['error']);self.assertIsNone(stage.repair_request)

    def test_failed_check_alone_does_not_establish_a_header_problem(self):
        stage=self.stage()
        with patch.object(ir,'check',return_value={'exit_code':1,'stdout':'fixture declaration header error'}):
            stage.dispatch('check_transition',{'proof':'exact h_H001'})
        result=stage.dispatch('report_proof_obstruction',dict(self.report(),layer='interface',
            candidates=[{'kind':'proof','candidate':1}]))
        self.assertFalse(result['repair_requested']);self.assertIsNone(stage.repair_request)

    def test_idle_turn_accounting_has_no_automatic_retirement_threshold(self):
        stage=self.stage();_,turns=self.simulate(stage,finish=8)
        self.assertEqual(turns,8);self.assertIsNone(stage.repair_request)
        self.assertGreaterEqual(stage.proof_progress.idle_turns,3)
        self.assertFalse((stage.logs/'proof-repair-request.json').exists())

    def test_many_distinct_failed_checks_have_no_model_call_or_turn_cap(self):
        stage=self.stage()
        def action(stage,n):stage.dispatch('check_transition',{'proof':f'have h{n} := h_H001\nexact h{n}'})
        with patch.object(ir,'check',return_value={'exit_code':1,'status':'LOCAL-REJECTED','stdout':'fixture error'}):
            _,turns=self.simulate(stage,action,finish=18)
        self.assertEqual(turns,18);self.assertIsNone(stage.repair_request)
        self.assertEqual(stage.proof_progress.metadata()['distinct_check_candidates'],18)

    def test_identical_candidates_are_counted_without_forcing_a_control_transition(self):
        stage=self.stage()
        with patch.object(ir,'check',return_value={'exit_code':1,'stdout':'fixture rejection'}):
            _,turns=self.simulate(stage,lambda s,n:s.dispatch('check_transition',{'proof':'exact h_H001'}),finish=7)
        self.assertEqual(turns,7);self.assertEqual(stage.lean_calls,7)
        self.assertEqual(stage.proof_progress.metadata()['distinct_check_candidates'],1)
        self.assertIsNone(stage.repair_request)

    def test_obstruction_is_located_and_never_a_submission(self):
        stage=self.stage()
        result=stage.dispatch('report_proof_obstruction',self.report())
        self.assertFalse(result['accepted']);self.assertFalse(result['stage_complete'])
        self.assertTrue(result['repair_requested'])
        self.assertIsNone(stage.accepted);self.assertEqual(stage.repair_request['step'],'T001')
        self.assertFalse((stage.logs/'accepted.json').exists())

    def test_fabricated_attempt_or_nonresolving_location_cannot_escalate(self):
        stage=self.stage()
        for value in [dict(self.report(),candidates=[{'kind':'proof','candidate':42}]),
                      dict(self.report(),locations=['/unprovided/claim']),
                      dict(self.report(),extra_premise='unproved')]:
            result=stage.dispatch('report_proof_obstruction',value)
            self.assertFalse(result['accepted']);self.assertIsNone(stage.repair_request)

    def test_obstruction_uses_actual_checked_own_draft(self):
        stage=self.stage()
        with patch.object(ir,'check',return_value={'exit_code':1,'stdout':'actual fixture feedback'}):
            stage.dispatch('check_transition',{'proof':'exact h_H001'})
        stage.dispatch('report_proof_obstruction',dict(self.report(),candidates=[{'kind':'proof','candidate':1}]))
        self.assertEqual(stage.repair_request['candidate_evidence'][0]['sha256'],
            proof_repair.digest(stage.own_lean_drafts['proof'][1]))

    def test_reworded_allegations_and_timestamps_do_not_change_evidence_identity(self):
        stage=self.stage();a=proof_repair.obstruction(stage,self.report())
        value=self.report();value['explanation']='Another account of the same evidence.'
        stage.proof_progress.idle_turns=999
        b=proof_repair.obstruction(stage,value)
        self.assertEqual(a['evidence_key'],b['evidence_key'])

    def test_direct_arm_has_neither_report_tool_nor_progress_policy(self):
        stage=self.stage(arm='direct')
        self.assertNotIn('report_proof_obstruction',stage.tool_names)
        self.assertFalse(stage.after_unaccepted_turn());self.assertIsNone(stage.proof_progress)
        _,turns=self.simulate(stage,finish=7)
        self.assertEqual(turns,7);self.assertIsNone(stage.repair_request)

    def test_report_does_not_interrupt_other_nodes_and_user_cancel_has_priority(self):
        stage=self.stage();other=self.stage()
        stage.dispatch('report_proof_obstruction',self.report())
        stage.check_runtime_state()
        other.check_runtime_state()
        other.execution=Mock();other.execution_task='T002'
        other.execution.check.side_effect=execution_state.Cancelled('Actual human stop')
        with self.assertRaises(execution_state.Cancelled):other.check_runtime_state()

    def test_remote_wait_does_not_increment_completed_idle_turns(self):
        stage=self.stage();stage.started=__import__('time').monotonic();stage.remote_retry_count=1
        stage.thread_id='same-thread';stage.execution=None;stage.api_calls=0
        stage.wait_remote_retry(0,{'kind':'synthetic'}, {'id':'failed','error':{'code':'server_is_overloaded'}},None)
        self.assertEqual(stage.proof_progress.idle_turns,0);self.assertIsNone(stage.repair_request)

    def test_scheduler_preserves_checked_bodies_and_does_not_claim_assembly(self):
        request={'step':'T002','acceptance':False,'evidence_key':'fixture'}
        def worker(sid,packet):
            if sid=='T001':return {'proof':LIFT}
            return {'proof':None,'stage':{'status':'REPAIR_REQUESTED','repair_request':request}}
        with patch.object(ir,'check',return_value={'exit_code':0}) as check:
            result=scheduler.prove_graph(self.cpath,self.plan,worker,max_workers=1)
        self.assertEqual(result['status'],'GRAPH_REPAIR_REQUIRED')
        self.assertEqual(result['proofs'],{'T001':LIFT});self.assertIsNone(result['assembly'])
        self.assertEqual(check.call_count,2) # Types and the one completed node, no assembly.

    def test_deferred_fragment_does_not_promote_failed_or_cancelled_local_work(self):
        for cancel in (False, True):
            execution=Mock(state={'run_id':'fixture'})
            execution.cancelled.return_value=False
            def checked(step, result, **kwargs):
                if cancel and step=='T002':
                    execution.cancelled.return_value=True
            execution.target_checked.side_effect=checked
            def check(*args, **kwargs):
                self.assertTrue(kwargs.get('types_only') or kwargs.get('only'))
                return {'exit_code':int(not cancel and kwargs.get('only')=='T002')}
            with self.subTest(cancel=cancel),patch.object(ir,'check',side_effect=check):
                result=scheduler.prove_graph(self.cpath,self.plan,lambda *_:{'proof':LIFT},
                    max_workers=1,execution=execution,defer_fragment=True)
                self.assertEqual(result['status'],'GRAPH_UNFINISHED')
                self.assertIsNone(result['assembly'])
                self.assertEqual(set(result['proofs']),{'T001','T002'} if cancel else {'T001'})

    def test_scheduler_preserves_other_running_workers_after_a_report(self):
        barrier=threading.Barrier(2)
        def worker(sid,packet):
            barrier.wait(timeout=3)
            if sid=='T001':
                request={'step':sid,'acceptance':False,'evidence_key':'fixture'}
                return {'proof':None,'stage':{'repair_request':request}}
            return {'proof':LIFT}
        with patch.object(ir,'check',return_value={'exit_code':0}):
            result=scheduler.prove_graph(self.cpath,self.plan,worker,max_workers=2)
        self.assertEqual({j['status'] for j in result['jobs']},{'REPAIR_REQUESTED','LOCAL_PROOFS_CHECKED'})
        self.assertNotIn('CANCELLED',json.dumps(result))
        self.assertEqual(result['repair_requests']['T001']['evidence_key'],'fixture')

    def test_local_diagnosis_repair_handoff_preserves_prior_round(self):
        import run_graph,workflow
        import run_resources
        budget=SimpleNamespace(execution=None);proof_budget=SimpleNamespace(execution=None)
        frozen={'contract':str(self.cpath),'plan':str(self.root/'plan.json')}
        request={'step':'T001','evidence_key':'one'}
        failure={'status':'GRAPH_REPAIR_REQUIRED','repair_requests':{'T001':request}}
        retained=self.stage()
        failure['jobs']=[{'step':'T001','worker':{'stage':{'status':'REPAIR_REQUESTED',
            'temporary_workspace_removed':False,
            'workspace_retention':run_resources.retention(retained.work,retained.logs)}}}]
        calls=[]
        def run(c,p,out,**kwargs):
            calls.append((out,copy.deepcopy(kwargs)));ir.write(out/'report.json',failure if len(calls)==1 else {'status':'FRAGMENT_ASSEMBLED'})
            return failure if len(calls)==1 else {'status':'FRAGMENT_ASSEMBLED'}
        advice={'route':'LOCAL_PROOF_REPAIR','repair_advice':'Inspect the actual binder type.'}
        with patch.object(run_graph,'run',side_effect=run),patch.object(workflow,'bound'),\
                patch.object(workflow,'select_proof_run') as select,patch.object(full,'stage_seconds',return_value=None),\
                patch.object(proof_diagnosis,'run',return_value=advice) as diagnose:
            result,path=full.prove_with_repair('neutral',frozen,self.root/'workflow',self.root/'interface',
                budget,proof_budget,lambda *a,**k:None)
        self.assertEqual(result['status'],'FRAGMENT_ASSEMBLED');self.assertEqual(diagnose.call_count,1)
        self.assertEqual(calls[1][1]['prior_run'],calls[0][0]);self.assertEqual(calls[1][1]['repair_guidance']['T001'],advice)
        self.assertEqual(ir.load(calls[0][0]/'report.json'),failure);select.assert_called_once()
        history=ir.load(self.root/'workflow/proof-repair-history.json')
        self.assertEqual(len(history['rounds']),2);self.assertEqual(len(history['diagnoses']),1)

    def test_repeated_evidence_retains_the_approved_repair_loop_and_every_prior_round(self):
        import run_graph,workflow
        from role_sessions import Sessions,current
        row={'status':'GRAPH_REPAIR_REQUIRED','repair_requests':{'T001':{'evidence_key':'same'}}}
        calls=[];roles=[];sessions=Sessions()
        def run(c,p,out,**kw):
            calls.append((out,kw));result=row if len(calls)<3 else {'status':'FRAGMENT_ASSEMBLED'}
            ir.write(out/'report.json',result);return result
        def diagnose(*args,**kwargs):roles.append(current());return {'route':'LOCAL_PROOF_REPAIR'}
        with patch.object(run_graph,'run',side_effect=run),patch.object(workflow,'bound'),\
                patch.object(workflow,'select_proof_run'),\
                patch.object(full,'stage_seconds',return_value=None),\
                patch.object(proof_diagnosis,'run',side_effect=diagnose) as diagnostics:
            result,_=full.prove_with_repair('neutral',{'contract':str(self.cpath),'plan':'unused'},self.root/'workflow',
                self.root/'interface',SimpleNamespace(execution=None),None,lambda *a,**k:None,sessions=sessions)
        self.assertEqual(result['status'],'FRAGMENT_ASSEMBLED');self.assertEqual(diagnostics.call_count,2)
        self.assertEqual(roles,[(sessions,'proof-connection')]*2)
        self.assertEqual(calls[2][1]['prior_run'],calls[1][0])
        history=ir.load(self.root/'workflow/proof-repair-history.json')
        self.assertEqual(len(history['rounds']),3);self.assertEqual(len(history['diagnoses']),2)
        self.assertTrue(all(path.is_file() for path in [out/'report.json' for out,kw in calls]))

    def test_source_or_unknown_diagnosis_cannot_weaken_an_interface_or_gain_acceptance(self):
        import run_graph,workflow
        row={'status':'GRAPH_REPAIR_REQUIRED','repair_requests':{'T001':{'evidence_key':'same'}}}
        def run(c,p,out,**kw):ir.write(out/'report.json',row);return row
        for route in ['SOURCE_REVIEW_REQUIRED','INTERFACE_REPAIR_REQUIRED']:
            with patch.object(run_graph,'run',side_effect=run),patch.object(workflow,'bound'),\
                    patch.object(full,'stage_seconds',return_value=None),\
                    patch.object(proof_diagnosis,'run',return_value={'route':route}):
                with self.assertRaises(full.StageFailure) as error:
                    full.prove_with_repair('neutral',{'contract':str(self.cpath),'plan':'unused'},self.root/route,
                        self.root/'interface',SimpleNamespace(execution=None),None,lambda *a,**k:None)
            self.assertEqual(error.exception.result['phase'],'frozen-interface' if route=='INTERFACE_REPAIR_REQUIRED' else 'proof-diagnosis')

    def test_unconfirmed_sibling_cleanup_blocks_interface_repair_and_new_model_dispatch(self):
        import run_graph,workflow
        row={'status':'GRAPH_REPAIR_REQUIRED','repair_requests':{'T001':{'evidence_key':'same'}},
            'jobs':[{'step':'T002','worker':{'stage':{'status':'REPAIR_WAIT','execution_fault':'Model process cleanup unconfirmed'}}}]}
        def run(c,p,out,**kw):ir.write(out/'report.json',row);return row
        with patch.object(run_graph,'run',side_effect=run),patch.object(workflow,'bound'),\
                patch.object(full,'stage_seconds',return_value=None),patch.object(proof_diagnosis,'run') as diagnose:
            with self.assertRaises(full.StageFailure) as error:
                full.prove_with_repair('neutral',{'contract':str(self.cpath),'plan':'unused'},self.root/'cleanup-fault',
                    self.root/'interface',SimpleNamespace(execution=None),None,lambda *a,**k:None)
        diagnose.assert_not_called();self.assertEqual(error.exception.result['status'],'EXECUTION_FAULT')
        self.assertEqual(error.exception.result['affected_steps'],['T002'])

    def test_selected_successful_round_does_not_overwrite_or_accept_old_failures(self):
        import workflow
        root=self.root/'selection';first=root/'proof-run';later=root/'proof-repairs/0002'
        ir.write(first/'report.json',{'status':'GRAPH_REPAIR_REQUIRED'})
        for name,value in [('report.json',{'status':'FRAGMENT_ASSEMBLED'}),('proofs.json',{'fixture':'no scientific proof'})]:
            ir.write(later/name,value)
        for name,path in [('contract.json',self.cpath),('plan.json',self.root/'plan.json')]:
            if name=='plan.json':ir.write(path,self.plan)
            dest=later/'inputs'/name;dest.parent.mkdir(exist_ok=True);shutil.copyfile(path,dest)
        frozen={'contract':str(self.cpath),'plan':str(self.root/'plan.json')}
        with patch.object(workflow,'bound',return_value=frozen):
            with self.assertRaisesRegex(ValueError,'missing local proof bodies'):workflow.select_proof_run(root,first)
            self.assertEqual(workflow.select_proof_run(root,later),later.resolve())
        self.assertEqual(ir.load(first/'report.json')['status'],'GRAPH_REPAIR_REQUIRED')
        ir.write(later/'proofs.json',{'modified':True})
        with self.assertRaisesRegex(ValueError,'stale'):workflow.proof_run(root)

    def test_artifact_status_reads_selected_repaired_round_instead_of_old_failure(self):
        import case_status,workflow
        source=self.root/'status-source';ir.write(source/'nl0.json',{});ir.write(source/'spec.json',{})
        root=self.root/'status-workflow';old=root/'proof-run';later=root/'proof-repairs/0002'
        ir.write(root/'manifest.json',{'fixture':'scope only; freeze gate mocked'})
        ir.write(old/'report.json',{'status':'GRAPH_REPAIR_REQUIRED'})
        ir.write(later/'report.json',{'status':'FRAGMENT_ASSEMBLED'});ir.write(later/'proofs.json',{})
        ir.write(self.root/'plan.json',self.plan)
        for name,file in [('contract.json',self.cpath),('plan.json',self.root/'plan.json')]:
            dest=later/'inputs'/name;dest.parent.mkdir(exist_ok=True);shutil.copyfile(file,dest)
        frozen={'contract':str(self.cpath),'plan':str(self.root/'plan.json'),'authority':{'graph':str(source/'nl0.json')}}
        with patch.object(workflow,'bound',return_value=frozen):
            workflow.select_proof_run(root,later)
            with patch.object(case_status.nl0,'validate',return_value=[{'case_id':'neutral'}]):
                status=case_status.project(source,workflow=root)
        self.assertEqual(status['gates']['lean_assembly'],'FRAGMENT_ASSEMBLED')
        self.assertFalse(status['full_acceptance']);self.assertEqual(status['gates']['audit_b'],'NOT_PASSED')

    def test_actual_repair_request_result_is_unaccepted_and_retains_context(self):
        stage=self.stage();stage.start_process=Mock();stage.interrupt_active_turn=Mock()
        stage.rpc=Mock(return_value={'thread':{'id':'offline-thread'}})
        stage.solve_turns=lambda user:stage.dispatch('report_proof_obstruction',self.report())
        result,value=stage._execute()
        self.assertEqual(result['status'],'REPAIR_REQUESTED');self.assertIsNone(value)
        self.assertEqual(result['task_outcome'],'PROOF_DIAGNOSIS_REQUIRED')
        self.assertFalse(result['temporary_workspace_removed']);self.assertTrue(stage.work.exists());self.assertFalse((stage.logs/'accepted.json').exists())

    def handoff(self,stage,events,*,repair=False,change=None,native=False,qualified=True,diagnose=None):
        """Run the actual submission, interrupt and outcome code against an offline FIFO."""
        stage.thread_id='worker'
        stage.rpc=Mock(return_value={'turn':{'id':'active'}})
        stage.pause_error=Mock()
        if stage.proc is None:
            stage.proc=SimpleNamespace(poll=lambda:None,stdin=io.StringIO(),stdout=io.StringIO())
            stage.process_owner={'synthetic':True}
        stage.diagnose_obstruction=diagnose or (lambda *a:{'route':'SOURCE_REVIEW_REQUIRED',
            'execution':{'submitted_record_qualified':qualified}})
        def call(name,arguments,key):
            return {'id':19,'method':'item/tool/call','params':{'tool':name,'arguments':arguments,
                'threadId':'worker','turnId':'active','callId':key}}
        submit=call('report_proof_obstruction',self.report(),'submit') if repair else call(
            'submit_transition',{'proof':LIFT},'submit')
        stage.inbox.put(submit)
        for event in events:
            if event=='ack':row={'id':1,'result':{}}
            elif event=='race':row={'id':1,'error':{'code':-32600,'message':'no active turn to interrupt'}}
            elif event=='bad':row={'id':1,'error':{'code':-32600,'message':'invalid thread'}}
            elif event=='late':row=call('check_transition',{'proof':LIFT},'late')
            elif event=='foreign':row={'method':'turn/started','params':{'threadId':'worker','turn':{'id':'other'}}}
            elif event=='tick':row={'method':'tick'}
            else:row={'method':'turn/completed','params':{'threadId':'worker',
                'turn':{'id':'other' if event=='other' else 'active','status':event}}}
            if event=='failed':
                row['params']['turn']['error']={'codexErrorInfo':'other',
                    'message':'stream disconnected before completion: Transport error: network error: error decoding response body'}
            stage.inbox.put(row)
        clock=[time.monotonic()]
        observe=native_client.observe
        def advance(owner,msg):
            if msg.get('method')=='tick':
                clock[0]+=16
                if change:change(stage)
            return observe(owner,msg)
        def stop(proc,owner):
            if owner.get('synthetic'):return True
            return terminate(proc,owner)
        terminate=execution_state.terminate_owned
        check={'status':'LOCAL-PROOF-CHECKED','exit_code':0,'stdout':'','stderr':'','scope':stage.step,
               'contract_sha256':ir.digest(stage.cpath),'lean_sha256':'a'*64}
        with patch.object(model_pilot.carrier,'time',SimpleNamespace(monotonic=lambda:clock[0])), \
             patch.object(native_client,'observe',side_effect=advance), \
             patch.object(execution_state,'terminate_owned',side_effect=stop), \
             patch.object(ir,'check',**({'wraps':ir.check} if native else {'return_value':check})) as lean:
            result=stage._execute()
            self.assertEqual(lean.call_count,0 if repair else 1)
            stage.rpc.assert_called_once()
            return result

    def test_submitted_proof_and_repair_drain_both_event_orders(self):
        for private in (False,True):
            for repair in (False,True):
                for events in (['ack','interrupted'],['tick','late','completed','race'],['ack','tick','interrupted']):
                    with self.subTest(private=private,repair=repair,events=events):
                        stage=self.stage(private=private)
                        result,value=self.handoff(stage,events,repair=repair)
                        self.assertEqual(result['status'],'REPAIR_REQUESTED' if repair else 'ACCEPTED',result)
                        self.assertEqual(result['stop_reason'],'PROOF_REPAIR_ESCALATION' if repair else 'ACCEPTED_ARTIFACT')
                        if repair:
                            self.assertIsNone(value)
                            self.assertFalse(result['repair_request']['acceptance'])
                            self.assertIn('No proof acceptance',result['submission_completion']['scope'])
                        else:self.assertEqual(value,ir.load(stage.logs/'accepted.json'))
                        self.assertTrue(stage.handoff_results['submit']['confirmed'])
                        self.assertFalse(stage.proc.stdin.closed)
                        stage.pause_error.assert_not_called()
                        self.assertFalse((stage.logs/'deadline.jsonl').exists())
                        log=(stage.logs/'cancellation.jsonl').read_text()
                        self.assertEqual(log.count('submission_wait_expired'),int('tick' in events))
                        if 'late' in events:self.assertIn('LATE_TOOL_NOT_EXECUTED',(stage.logs/'model-output-events.jsonl').read_text())

    def test_native_private_submission_survives_a_backlogged_interrupt(self):
        stage=self.stage(private=True)
        result,value=self.handoff(stage,['tick','ack','interrupted'],native=True)
        self.assertEqual(result['status'],'ACCEPTED',result)
        saved=ir.load(stage.logs/'lean-drafts/proof-0001.json')
        self.assertTrue(ir.native_succeeded(saved['check']))
        self.assertEqual(saved['proof_package'],value['proof'])

    def test_queued_disconnect_keeps_the_request_and_transport_fault_separate(self):
        stage=self.stage()
        ir.write(stage.logs/'native-client.json',{})
        exposure={'status':'NATIVE-CODEX-CONTEXT-CHECK-PASSED','configured_model':stage.model,'errors':[]}
        with patch.object(native_client,'audit',return_value=exposure):
            result,value=self.handoff(stage,['tick','failed','race'],repair=True)
        self.assertEqual(result['status'],'REPAIR_REQUESTED')
        self.assertIsNone(value)
        self.assertFalse(result['repair_request']['acceptance'])
        self.assertEqual(result['execution_health'],'FAULT')
        self.assertFalse(result['measurement_valid'])
        self.assertEqual(result['transport_health']['faults'][0]['details']['code'],'response_stream_disconnected')
        self.assertFalse(execution_health.record_qualification(result)['submitted_record_qualified'])
        self.assertFalse(execution_health.record_qualification(result)['record_context_qualified'])

    def faulted_repair(self,private=False):
        """Use real diagnosis packaging, validation and carrier handoff with offline model outputs."""
        import audit_b_mapping,run_graph
        previous=self.root/'proof-run'
        ir.write(self.root/'plan.json',self.plan)
        run_graph.package(self.cpath,self.root/'plan.json',previous)
        stage=self.stage(private=private,logs=previous/'workers/T001')
        interface=self.root/'interface'
        ir.write(interface/'inputs/spec.json',{'target':'fixture'})
        shutil.copyfile(self.cpath.parent/'source.json',interface/'inputs/nl0.json')
        ir.write(stage.logs/'native-client.json',{})
        exposure={'status':'NATIVE-CODEX-CONTEXT-CHECK-PASSED','configured_model':stage.model,'errors':[]}
        def review(reviewer):
            self.addCleanup(shutil.rmtree,reviewer.work,ignore_errors=True)
            ir.write(reviewer.logs/'result.json',{'status':'ACCEPTED','mode':'interface-proof-diagnosis',
                'native_thread_id':'reviewer','stage_log_path':str(reviewer.logs.resolve()),'model':stage.model,
                'temporary_workspace_removed':True,'execution_health':'NO_RECORDED_FAULT','exposure':exposure})
            ir.write(reviewer.logs/'accepted.json',{'route':'SOURCE_REVIEW_REQUIRED','explanation':'Fixture issue',
                'locations':[{'document':'local-packet.json','pointer':'/target'}],
                'repair_advice':'Review the source step','comparison':self.report()['source_issue']})
        def diagnose(author,report,out):
            if private:return proof_diagnosis.run_private(author,report,out,budget=author.budget)
            return proof_diagnosis.run_live(author,report,interface,out/'review',budget=author.budget)
        with patch.object(native_client,'audit',return_value=exposure),patch.object(proof_diagnosis,'notice_source'), \
             patch.object(audit_b_mapping.AssemblyStage,'execute',review):
            result,value=self.handoff(stage,['tick','failed','race'],repair=True,diagnose=diagnose)
        self.assertIsNone(value)
        self.assertEqual(result['status'],'REPAIR_REQUESTED',result)
        return stage,result

    def route_repair(self,result):
        row={'status':'GRAPH_REPAIR_REQUIRED','repair_requests':{'T001':result['repair_request']},
             'jobs':[{'step':'T001','worker':{'stage':result}}]}
        ir.write(self.root/'proof-run/report.json',row)
        with patch.object(full.run_graph,'run',return_value=row),patch.object(full.workflow,'bound'), \
             patch.object(full,'stage_seconds',return_value=None),patch.object(proof_diagnosis,'notice_source') as notice:
            with self.assertRaises(full.StageFailure) as error:
                full.prove_with_repair('neutral',{'contract':self.cpath,'plan':self.root/'plan.json'},self.root,
                    self.root/'interface',SimpleNamespace(execution=None),None,lambda *a,**kw:None)
        return error.exception.result['status'],notice.call_count

    def test_live_diagnosis_cannot_bypass_unqualified_faulted_worker(self):
        stage,result=self.faulted_repair()
        (stage.logs/'request-lifecycle.jsonl').unlink()
        self.assertFalse(execution_health.record_qualification(result)['record_context_qualified'])
        self.assertEqual(self.route_repair(result),('EXECUTION_FAULT',0))

    def test_transport_repair_is_context_only_and_superseded_role_can_close(self):
        import proof_reuse,role_sessions
        from controller_common import bind
        stage,result=self.faulted_repair()
        checked=execution_health.record_qualification(result,allow_blocked=True)
        self.assertTrue(checked['record_context_qualified'] and checked['recovered_transport'])
        self.assertEqual(checked['execution_health'],'FAULT')
        for flag in ('submitted_record_qualified','execution_qualified','measurement_valid'):
            self.assertFalse(checked[flag])
        with self.assertRaises(full.StageFailure):
            execution_health.require_review_execution(result,stage.logs)
        self.assertEqual(execution_health.budget_outcome([result]),'UNFINISHED_WITH_EXECUTION_FAULT')
        self.assertEqual(self.route_repair(result),('PROOF_REVIEW_REQUIRED',1))
        proof_diagnosis.prepare(self.root/'proof-run','T001',self.root/'interface',self.root/'prepared')
        ir.write(stage.logs/'lean-drafts/proof-0001.json',{'proof':LIFT,'statement':'own','check':{'exit_code':1}})
        current=self.stage()
        proof_reuse.restore_repair_drafts(current,self.root/'proof-run')
        self.assertEqual(current.own_lean_drafts['proof'][1]['check']['status'],'RETAINED_UNACCEPTED_CANDIDATE')
        self.assertIsNone(current.accepted)
        sessions=role_sessions.Sessions()
        sessions.roles['lean:T001']={'stage':stage,'records':[bind(stage.logs/'result.json')]}
        stage.proc=None  # Offline FIFO has no live child. Run the real workspace release.
        with self.assertRaises(ValueError):sessions.close_all('WORKFLOW_FINALIZED',[self.cpath])
        sessions.close_all('WORKFLOW_FINALIZED',[self.cpath],superseded={'lean:T001'})
        self.assertFalse(stage.work.exists())
        self.assertTrue(execution_health.record_qualification(result)['record_context_qualified'])
        self.assertEqual(ir.load(stage.logs/'role-completion.json')['submission'],bind(stage.logs/'result.json'))
        self.assertFalse((stage.logs/'accepted.json').exists())

    def test_private_transport_repair_returns_only_to_parent(self):
        import proof_obligations
        stage,result=self.faulted_repair(private=True)
        with patch.object(proof_obligations,'problem_result',side_effect=lambda *args,**kw:args[3]):
            self.assertEqual(proof_obligations.worker_outcome(None,stage.logs.parent,1,result,None),'needs_parent_repair')
            (stage.logs/'cancellation.jsonl').unlink()
            self.assertEqual(proof_obligations.worker_outcome(None,stage.logs.parent,1,result,None),'execution_error')

    def test_repair_rejects_mixed_faults_and_invalid_author_context(self):
        stage,result=self.faulted_repair()
        def reject(row):
            ir.write(stage.logs/'result.json',row)
            checked=execution_health.record_qualification(row,allow_blocked=True)
            self.assertFalse(checked['record_context_qualified'])
            self.assertFalse(checked['submitted_record_qualified'])
        for key,value in [('execution_fault','controller'),('tool_execution_fault','tool'),
                ('operational_fault',{'cleanup_confirmed':False}),('local_protocol_fault','invalid RPC'),
                ('carrier_reader_fault','invalid JSON'),('native_infrastructure_fault','host error'),
                ('carrier_exit_verified',False),('isolation_violation',True),('workspace_retention',{}),
                ('temporary_workspace_removed',True),
                ('exposure',{**result['exposure'],'configured_model':'other'}),('instruction_arm','direct'),
                ('native_thread_id','other'),('submission_completion',{}),('stop_reason','DEADLINE'),
                ('status','ACCEPTED'),('status','REPAIR_WAIT'),('repair_request',{})]:
            with self.subTest(key=key,value=value):reject({**result,key:value})
        # Include each additional error in the actual log and its corresponding summary.
        for name,event in [('native-errors.jsonl',{'error':{'code':'native_unknown_error'}}),
                           ('native-errors.jsonl',{'error':{'code':'local_tool_error'}}),
                           ('carrier-reader-errors.jsonl',{'message':'reader failed'})]:
            with self.subTest(event=event):
                path=stage.logs/name;before=path.read_bytes() if path.exists() else b''
                model_pilot.carrier.append(path,event)
                reject({**result,'transport_health':execution_health.inspect(stage.logs)})
                path.write_bytes(before)
        ir.write(stage.logs/'result.json',result)
        self.assertTrue(execution_health.record_qualification(result)['record_context_qualified'])

    def test_repair_rechecks_handoff_and_diagnosis_before_role_release(self):
        import role_sessions
        from controller_common import bind
        stage,result=self.faulted_repair()
        sessions=role_sessions.Sessions()
        sessions.roles['lean:T001']={'stage':stage,'records':[bind(stage.logs/'result.json')]}
        out=Path(result['repair_request']['diagnosis']['diagnosis_report']).parent
        handoff=next((stage.logs/'handoff-results').glob('*.json'))
        for path,changes in [(handoff,{'confirmed':False}),(handoff,{'turn_id':'other'}),
                (handoff,{'tool_result':{**ir.load(handoff)['tool_result'],'next_action':'changed'}}),
                (stage.logs/'proof-repair-request.json',{'acceptance':True}),
                (out/'stage/result.json',{'native_thread_id':'worker'}),
                (out/'stage/result.json',{'local_protocol_fault':'invalid RPC'}),
                (out/'stage/result.json',{'execution_health':'FAULT'}),
                (out/'stage/accepted.json',{'route':'UNRESOLVED'}),(out/'report.json',{'execution':{}}),
                (out/'bindings.json',{'evidence_key':'different'}),(out/'bindings.json',{'origins':[]}),
                (out/'inputs/plan.json',{'terminal':'T999'}),(out/'inputs/obstruction.json',{'step':'T999'}),
                (out/'inputs/local-packet.json',{'target':'other'}),(self.cpath,{'id':'changed'})]:
            with self.subTest(file=path.name,field=list(changes)):
                before=path.read_bytes()
                ir.write(path,{**ir.load(path),**changes})
                try:
                    self.assertFalse(execution_health.record_qualification(result)['record_context_qualified'])
                    with self.assertRaises(ValueError):
                        sessions.close_all('WORKFLOW_FINALIZED',[self.cpath],superseded={'lean:T001'})
                finally:path.write_bytes(before)
        self.assertTrue(stage.work.exists())
        self.assertFalse((stage.logs/'role-completion.json').exists())
        self.assertTrue(execution_health.record_qualification(result)['record_context_qualified'])

    def test_damaged_submission_cannot_authorize_a_drain(self):
        for name,repair in [('request-lifecycle.jsonl',False),('lean-drafts/proof-0001.json',False),
                            ('proof-repair-request.json',True),('turn',False),('diagnosis',True)]:
            with self.subTest(name=name):
                stage=self.stage()
                def damage(s):
                    if name=='turn':s.handoff_results['submit']['turn_id']='foreign'
                    elif name=='diagnosis':s.handoff_results['submit']['tool_result']['diagnosis'].clear()
                    else:(s.logs/name).write_text('{}\n')
                result,value=self.handoff(stage,['tick','ack','completed'],repair=repair,change=damage)
                self.assertEqual(result['status'],'UNFINISHED')
                self.assertTrue(result['execution_fault'])
                self.assertIsNone(value)
                self.assertFalse(stage.handoff_results['submit']['confirmed'])
                self.assertFalse((stage.logs/'accepted.json').exists())
        stage=self.stage()
        result,value=self.handoff(stage,['tick','ack','completed'],repair=True,qualified=False)
        self.assertEqual(result['status'],'UNFINISHED')
        self.assertIn('Unverified proof repair',result['execution_fault'])
        self.assertNotIn('repair_request',result)

    def test_direct_arm_has_no_proof_drain(self):
        stage=self.stage(arm='direct')
        stage.submission_closed=True
        stage.thread_id='worker'
        stage.active_turn_id='active'
        stage.handoff_interrupt=1
        stage.inbox.put({'id':1,'result':{}})
        with patch.object(model_pilot.carrier,'time',SimpleNamespace(monotonic=iter([0,16]).__next__)):
            with self.assertRaises(model_pilot.carrier.NativeEventTimeout):
                stage.interrupt_active_turn(reason='ACCEPTED_ARTIFACT')
        self.assertEqual(stage.inbox.qsize(),1)
        self.assertNotIn('submission_wait_expired',(stage.logs/'cancellation.jsonl').read_text())

    def test_unconfirmed_handoff_never_reopens_the_queue_or_reuses_the_role(self):
        for events in (['tick','race','other'],['ack','tick'],['tick','bad','completed'],['tick','ack'],
                       ['tick','ack','foreign','other']):
            with self.subTest(events=events):
                stage=self.stage()
                original=stage.inbox.get_nowait
                def consume():
                    row=original()
                    stage.inbox.put({'method':'turn/completed','params':{'turn':{'id':'active','status':'completed'}}})
                    return row
                with patch.object(stage.inbox,'get_nowait',side_effect=consume):
                    result,value=self.handoff(stage,events)
                self.assertEqual(result['status'],'UNFINISHED')
                self.assertEqual(result['execution_health'],'FAULT')
                self.assertNotEqual(result.get('stop_reason'),'DEADLINE')
                self.assertIsNone(value)
                self.assertFalse(stage.submission_closed)
                self.assertFalse(stage.handoff_results['submit']['confirmed'])
                self.assertTrue(result['carrier_exit_verified'])
                self.assertTrue((stage.logs/'lean-drafts/proof-0001.json').exists())
                self.assertFalse((stage.logs/'accepted.json').exists())
                self.assertEqual((stage.logs/'client.jsonl').read_text().count('turn/interrupt'),1)

    def test_unsubmitted_native_wait_is_an_execution_fault(self):
        stage=self.stage()
        stage.start_process=Mock()
        stage.rpc=Mock(return_value={'thread':{'id':'offline-thread'}})
        stage.pause_error=Mock()
        def check_only(user):
            with patch.object(ir,'check',return_value={'exit_code':0,'stdout':''}):
                self.assertTrue(stage.dispatch('check_transition',{'proof':LIFT})['accepted'])
            raise model_pilot.carrier.NativeEventTimeout('Missing event after provisional check')
        stage.solve_turns=check_only
        result,value=stage._execute()
        self.assertEqual((result['status'],result['stop_reason']),('UNFINISHED','NATIVE_EVENT_TIMEOUT'))
        self.assertEqual(result['execution_health'],'FAULT')
        self.assertIsNone(value)
        self.assertFalse((stage.logs/'accepted.json').exists())

    def test_submitted_proof_preserves_cancel_case_and_stage_deadlines(self):
        for reason in ('EXTERNAL_CANCEL','CASE_DEADLINE','DEADLINE'):
            with self.subTest(reason=reason):
                stage=self.stage(private=True)
                stage.execution_task='private'
                stage.parent_execution_task='parent'
                recorder=stage.execution=Mock(state={})
                recorder.remaining.side_effect=lambda n:n
                recorder.cancelled.return_value=False
                def expire(s):
                    s.started=time.monotonic()-2
                    s.timeout=1
                    if reason!='DEADLINE':
                        recorder.check.side_effect=execution_state.CaseDeadlineExceeded('Case deadline')
                    if reason=='EXTERNAL_CANCEL':
                        recorder.cancelled.side_effect=lambda key:key=='parent'
                if reason=='CASE_DEADLINE':
                    with self.assertRaises(execution_state.CaseDeadlineExceeded):
                        self.handoff(stage,['tick','ack','completed'],change=expire)
                    result=ir.load(stage.logs/'result.json')
                else:
                    result,value=self.handoff(stage,['tick','ack','completed'],change=expire)
                    self.assertIsNone(value)
                self.assertEqual(result['stop_reason'],reason)
                self.assertEqual(result['status'],'CANCELLED' if reason=='EXTERNAL_CANCEL' else 'UNFINISHED')
                self.assertFalse((stage.logs/'accepted.json').exists())
                self.assertFalse(stage.handoff_results['submit']['confirmed'])
                recorder.stop_process.assert_called_once()

    def test_missing_terminal_reaps_resistant_carrier_and_reader(self):
        stage=self.stage()
        program=('import signal,time;signal.signal(signal.SIGTERM,signal.SIG_IGN);'
                 'print("ready",flush=True);time.sleep(60)')
        with subprocess.Popen([sys.executable,'-B','-c',program],stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE,text=True,start_new_session=True) as proc:
            try:
                self.assertEqual(proc.stdout.readline(),'ready\n')
                stage.proc=proc
                stage.process_owner=execution_state.capture_process(proc,private_group=True)
                stage.reader_thread=threading.Thread(target=proc.stdout.read)
                stage.reader_thread.start()
                result,value=self.handoff(stage,['ack','tick'])
                self.assertIsNone(value)
                self.assertTrue(result['carrier_exit_verified'])
                self.assertEqual(proc.poll(),-signal.SIGKILL)
                self.assertFalse(stage.reader_thread.is_alive())
                self.assertTrue(stage.work.is_dir())
            finally:
                if proc.poll() is None:proc.kill()

    def test_unconfirmed_exit_blocks_role_reuse(self):
        for failure in ('ownership','reader'):
            with self.subTest(failure=failure):
                stage=self.stage()
                recorder=stage.execution=Mock(state={})
                stage.execution_task='node'
                recorder.remaining.side_effect=lambda n:n
                recorder.stop_process.return_value=failure!='ownership'
                stage.reader_thread=Mock()
                stage.reader_thread.is_alive.return_value=True
                result,value=self.handoff(stage,['ack','tick'],repair=True)
                self.assertFalse(result['carrier_exit_verified'])
                self.assertIn('cleanup unconfirmed' if failure=='ownership' else 'reader did not exit',
                              result['execution_fault'])
                self.assertEqual(result['execution_health'],'FAULT')
                self.assertFalse(stage.submission_closed)
                with self.assertRaisesRegex(RuntimeError,'Cannot reuse'):stage.check_runtime_state()
                self.assertNotIn('repair_request',result)
                self.assertTrue((stage.logs/'proof-repair-request.json').exists())
                self.assertIsNone(value)

    def repair_origin(self,stage,status):
        import run_graph
        previous=self.root/'repair-origin';ir.write(self.root/'plan.json',self.plan)
        run_graph.package(self.cpath,self.root/'plan.json',previous)
        old=previous/'workers/T001';shutil.copytree(stage.logs,old)
        ir.write(old/'prompt.txt',json.loads(stage.prompt()))
        ir.write(old/'result.json',{'status':status,'model':stage.model,'model_selection':stage.model_selection,
            'temporary_workspace_removed':True,'isolation_violation':False,'execution_health':'NO_RECORDED_FAULT',
            'exposure':{'status':'NATIVE-CODEX-CONTEXT-CHECK-PASSED','configured_model':stage.model,'errors':[]}})
        return previous

    def test_pending_draft_survives_interruption_without_a_verdict(self):
        import proof_reuse
        class PowerLoss(BaseException):pass
        stage=self.stage()
        native=ir.run_lean
        def interrupt(*args,**kwargs):
            native(*args,**kwargs)
            raise PowerLoss  # No result reached the author.
        with patch.object(ir,'run_lean',side_effect=interrupt),self.assertRaises(PowerLoss):
            stage.dispatch('submit_transition',{'proof':LIFT,'timeout_seconds':0.05})
        previous=self.repair_origin(stage,'REPAIR_WAIT')
        path=previous/'workers/T001/lean-drafts/proof-0001.json'
        self.assertEqual(ir.load(path)['check'],{'status':'CHECK_PENDING'})
        current=self.stage()
        proof_reuse.restore_repair_drafts(current,previous)
        draft=current.dispatch('read_lean_draft',dict(kind='proof',candidate=1,start=1,end=20))
        self.assertEqual(draft['proof'],LIFT)
        self.assertEqual(draft['actual_check']['status'],'RETAINED_UNACCEPTED_CANDIDATE')
        self.assertEqual(current.own_lean_drafts['proof'][1]['previous_check'],{'status':'CHECK_PENDING'})
        for author in (stage,current):
            self.assertIsNone(author.accepted)
            self.assertFalse(author.local_helpers)
            self.assertFalse((author.logs/'accepted.json').exists())
            with self.assertRaisesRegex(ir.Invalid,'failed own-context check'):
                proof_repair.obstruction(author,dict(self.report(),layer='interface',
                    candidates=[{'kind':'proof','candidate':1}]))
        accepted=current.dispatch('submit_transition',{'edit':{'base':1}})
        self.assertTrue(accepted['stage_complete'],accepted)
        self.assertEqual((accepted['candidate'],current.lean_calls),(2,1))
        path.write_text('{"proof":')
        fresh=self.stage()
        with self.assertRaises(ValueError):proof_reuse.restore_repair_drafts(fresh,previous)
        self.assertIsNone(fresh.accepted)
        self.assertEqual(fresh.own_lean_drafts['proof'],{})

    def test_warm_repair_restores_only_own_drafts_without_inheriting_acceptance(self):
        import proof_reuse
        stage=self.stage()
        with patch.object(ir,'check',return_value={'exit_code':1,'stdout':'actual own fixture error'}):
            stage.dispatch('check_transition',{'proof':'exact h_H001'})
        stage.dispatch('report_proof_obstruction',dict(self.report(),candidates=[{'kind':'proof','candidate':1}]))
        previous=self.repair_origin(stage,'REPAIR_REQUESTED')
        ir.write(previous/'workers/T002/lean-drafts/proof-0001.json',{'proof':'SIBLING_CANARY'})
        current=self.stage();receipt=proof_reuse.restore_repair_drafts(current,previous)
        self.assertIn('Warm own-node repair',receipt['scope']);self.assertIsNone(current.accepted)
        self.assertEqual(current.own_lean_drafts['proof'][1]['proof'],'exact h_H001')
        self.assertEqual(current.own_lean_drafts['proof'][1]['check']['status'],'RETAINED_UNACCEPTED_CANDIDATE')
        self.assertEqual(current.own_lean_drafts['proof'][1]['previous_check']['exit_code'],1)
        self.assertNotIn('SIBLING_CANARY',json.dumps(current.own_lean_drafts))
        self.assertEqual(stage.proof_progress.seen,current.proof_progress.seen)
        self.assertEqual(current.proof_progress.last_turn_revision,current.proof_progress.revision)

    def test_retired_startup_without_drafts_is_not_a_failed_recovery(self):
        import proof_reuse
        previous=self.root/'retired-startup';old=previous/'workers/T001'
        stage=self.stage();ir.write(old/'prompt.txt',json.loads(stage.prompt()))
        ir.write(old/'result.json',{'status':'REPAIR_WAIT','api_calls':0,'execution_health':'UNVERIFIED'})
        self.assertIsNone(proof_reuse.restore_repair_drafts(stage,previous))
        self.assertEqual(stage.own_lean_drafts,{'proof':{},'auxiliary':{}})
        self.assertEqual(ir.load(old/'result.json')['status'],'REPAIR_WAIT')

    def test_old_checked_body_that_fails_current_recheck_is_given_to_own_repair_worker(self):
        import proof_reuse
        stage=self.stage();candidate={'body':'exact h_H001','previous_run':'explicit same-case origin'}
        actual={'exit_code':1,'stdout':'Actual current check: target differs after a reviewed definition repair.'}
        proof_reuse.retain_recheck_failure(stage,candidate,actual)
        row=stage.own_lean_drafts['proof'][1]
        self.assertEqual(row['proof'],candidate['body']);self.assertEqual(row['check'],actual)
        self.assertIsNone(stage.accepted);self.assertIn('No prior proof is accepted',stage.system)
        self.assertEqual(stage.proof_progress.last_turn_revision,stage.proof_progress.revision)

    def test_diagnostic_inputs_include_only_reporting_workers_selected_actual_attempts(self):
        import run_graph
        stage=self.stage()
        with patch.object(ir,'check',return_value={'exit_code':1,'stdout':'located neutral failure'}):
            stage.dispatch('check_transition',{'proof':'exact h_H001'})
        value=dict(self.report(),candidates=[{'kind':'proof','candidate':1}])
        stage.dispatch('report_proof_obstruction',value)
        previous=self.root/'prior';ir.write(self.root/'plan.json',self.plan)
        run_graph.package(self.cpath,self.root/'plan.json',previous)
        destination=previous/'workers/T001';shutil.copytree(stage.logs,destination)
        model=stage.model
        ir.write(destination/'result.json',{'status':'REPAIR_REQUESTED','repair_request':stage.repair_request,
            'model':model,'temporary_workspace_removed':True,'isolation_violation':False,
            'execution_health':'NO_RECORDED_FAULT','usage':{'complete':False},
            'exposure':{'status':'NATIVE-CODEX-CONTEXT-CHECK-PASSED','configured_model':model,'errors':[]}})
        ir.write(previous/'report.json',{'repair_requests':{'T001':stage.repair_request}})
        (previous/'workers/T002').mkdir();(previous/'workers/T002/foreign.txt').write_text('SIBLING_PRIVATE_CANARY')
        author=self.root/'author';ir.write(author/'inputs/spec.json',{'conclusion':'a neutral source target'})
        shutil.copyfile(self.cpath.parent/'source.json',author/'inputs/nl0.json')
        (author/'inputs/author-history.txt').write_text('OLD_VERDICT_CANARY')
        out=self.root/'diagnosis';proof_diagnosis.prepare(previous,'T001',author,out)
        text=''.join(p.read_text() for p in (out/'inputs').iterdir())
        self.assertNotIn('SIBLING_PRIVATE_CANARY',text);self.assertNotIn('OLD_VERDICT_CANARY',text)
        attempts=ir.load(out/'inputs/own-attempts.json')
        self.assertEqual(attempts[0]['actual_attempt']['proof'],'exact h_H001')
        diagnosis={'route':'LOCAL_PROOF_REPAIR','explanation':'Inspect this actual binder.',
            'repair_advice':'Check the local binder type before applying it.',
            'locations':[{'document':'local-packet.json','pointer':'/inputs/0/type'}],'comparison':None}
        proof_diagnosis.validate(diagnosis,out)
        diagnosis['route']='INTERFACE_REPAIR_REQUIRED'
        with self.assertRaises(ValueError):proof_diagnosis.validate(diagnosis,out)
        record=destination/'lean-drafts/proof-0001.json';ir.write(record,{'tampered':True})
        with self.assertRaisesRegex(ValueError,'Changed own-attempt'):
            proof_diagnosis.prepare(previous,'T001',author,self.root/'tampered-diagnosis')


if __name__=='__main__':unittest.main()
