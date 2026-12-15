"""Exercise private proof publication, replay and use through the real Lean parent."""
import builtins
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
import symtable
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import harness_support as support
import concurrency
import execution_state
import ir
import local_helpers
import model_pilot
import private_handoff as handoff
import project_config
import proof_obligations as obligations
from controller_common import write


class HandoffStaticTests(unittest.TestCase):
    def test_private_delivery_has_no_unbound_global_reads(self):
        def undefined(source, filename):
            tree=symtable.symtable(source,filename,'exec')
            defined={s.get_name() for s in tree.get_symbols() if s.is_imported() or s.is_assigned() or s.is_namespace()}
            defined.update(dir(builtins));defined.update(('__file__','__name__'))
            tables=[tree];missing=set()
            while tables:
                table=tables.pop()
                missing.update(s.get_name() for s in table.get_symbols()
                               if s.is_referenced() and s.is_global() and s.get_name() not in defined)
                tables.extend(table.get_children())
            return missing
        self.assertEqual(undefined('def prepare():\n    source = 1\ndef deliver():\n    return source\n','incident'),{'source'})
        for path in (support.LEAN/'scripts/proof_obligations.py',support.LEAN/'scripts/private_handoff.py',
                     support.CORE/'workflow/blocks/private_proof_handoff.py'):
            with self.subTest(file=path.name):
                self.assertEqual(undefined(path.read_text(),str(path)),set())


class PrivateHandoffTests(unittest.TestCase):
    def lean_limit(self,limit):
        config=ir.load(project_config.template())
        config['lean']['max_processes']=limit
        path=self.root/project_config.NAME
        write(path,config)
        return project_config.use(path)

    def setUp(self):
        storage=tempfile.TemporaryDirectory();self.addCleanup(storage.cleanup)
        self.root=Path(storage.name).resolve()
        self.budget=concurrency.Budget(concurrency.resolve(1))
        self.task={'identity':'child01','header':'import Mathlib\n','parameters':[],'premises':[],
                   'target':'True','statement':'Truth.','route':'Use True.intro.'}
        parent=handoff.read_request(handoff.issue(self.root/'context',**self.task))
        self.stage=model_pilot.Stage(self.root/'parent',parent.contract,'proof',None,parent.plan,'T001',budget=self.budget)
        self.addCleanup(shutil.rmtree,self.stage.work,True)

    def issue(self, **changes):
        options={**self.task,**changes}
        return handoff.issue(self.stage.logs/'private-proofs',**options,parent_node=self.stage.step,
                             parent_context=local_helpers.context(self.stage.cpath,self.stage.plan,self.stage.step))

    def scheduled_stage(self, name, recorder, width):
        budget=concurrency.Budget(concurrency.resolve(width),execution=recorder,role='proof')
        stage=model_pilot.Stage(self.root/name,self.stage.cpath,'proof',None,self.stage.plan,'T001',budget=budget)
        self.addCleanup(shutil.rmtree,stage.work,True)
        stage.execution=recorder
        stage.execution_task='T001'
        return stage

    @staticmethod
    def helper(statement='True', sources=()):
        return {'statement':statement,'gap':'Need a proof of truth at this position.',
                'use':'Apply it at the remaining goal.','source_steps':list(sources)}

    def author(self,stage):
        self.addCleanup(shutil.rmtree,stage.work,True)
        aux=stage.dispatch('check_auxiliary',{'statement':'True','proof':'exact True.intro'})
        self.assertTrue(aux['accepted'],aux)
        accepted=stage.dispatch('submit_transition',{'proof':'exact '+aux['helper']['application']})
        self.assertTrue(accepted['stage_complete'],accepted)
        report={'status':'ACCEPTED'}
        write(stage.logs/'result.json',report);write(stage.logs/'accepted.json',stage.accepted)
        return report,stage.accepted

    def test_publication_and_parent_registration_resume_without_duplicate_work(self):
        request=self.issue()
        original=handoff.publish
        class PowerLoss(BaseException):pass
        def stop_at(filename):
            def publish(path,value):
                if path.name==filename:raise PowerLoss()
                return original(path,value)
            return publish
        with patch.object(model_pilot.Stage,'execute',autospec=True,side_effect=self.author) as author, \
             patch('execution_health.require_review_execution'),patch.object(obligations,'complete_private'):
            for failed_file in ('proof.json','check.json','result-001.json'):
                with patch.object(handoff,'publish',side_effect=stop_at(failed_file)),self.assertRaises(PowerLoss):
                    obligations.deliver(request,self.budget)
            with patch.object(ir,'check',side_effect=AssertionError('already checked')),ThreadPoolExecutor(2) as pool:
                results=list(pool.map(lambda _i:obligations.deliver(request,self.budget),range(2)))
            self.assertEqual(author.call_count,1)
        result=results[0];self.assertEqual(results,[result,result])
        row,files=handoff.wire.read_result(result,request)
        self.assertEqual(row['status'],'checked')
        self.assertTrue(ir.load(files['proof'])['proof']['helpers'])
        with patch.object(handoff,'publish',side_effect=stop_at('checked.json')),self.assertRaises(PowerLoss):
            obligations.receive(self.stage,result)
        self.stage.local_helpers=[]  # Reopen the parent's persisted registry.
        with patch.object(self.stage,'dispatch',side_effect=AssertionError('duplicate parent check')):
            once=obligations.receive(self.stage,result)
            self.assertEqual(once,obligations.receive(self.stage,result))
        self.assertEqual(len(self.stage.local_helpers),1)
        receipt=ir.load(request.parent/'checked.json')
        self.assertEqual(receipt['helper'],once['helper']['name'])
        self.assertTrue(handoff.wire.resolve(request.parent,receipt['parent_check'],'parent_check').is_file())
        final=self.stage.dispatch('submit_transition',{'proof':'exact '+once['helper']['application']})
        self.assertTrue(final['stage_complete'],final)
        other=self.issue(identity='other')
        with self.assertRaisesRegex(ValueError,'request'):
            obligations.receive(self.stage,result,expected_request=other)
        with patch.object(self.stage,'step','T999'),self.assertRaisesRegex(ValueError,'parent'):
            obligations.receive(self.stage,result)
        actual=ir.load(files['check'])
        actual['native']['selected_environment']['lean_version']='foreign'
        write(files['check'],actual);row['files']['check']=handoff.wire.reference(request.parent,files['check']);write(result,row)
        with self.assertRaisesRegex(ValueError,'native check'):
            obligations.receive(self.stage,result)

    def test_ill_typed_request_returns_located_repair_before_author_start(self):
        request=self.issue(target='UnknownPrivateProposition')
        with patch.object(obligations,'start_worker',side_effect=AssertionError('ill-typed declaration')), \
             patch.object(ir,'check',wraps=ir.check) as native,ThreadPoolExecutor(2) as pool:
            result,repeated=pool.map(lambda _i:obligations.deliver(request,self.budget),range(2))
            self.assertEqual(result,repeated)
            self.assertEqual(native.call_count,1)
        received=obligations.receive(self.stage,result)
        self.assertEqual(received['status'],'needs_parent_repair')
        self.assertIn('UnknownPrivateProposition',received['required_change'])
        self.assertIn('contract',received['location'])
        self.assertEqual(self.stage.local_helpers,[])

    def test_failed_publication_keeps_numbered_error_and_reuses_native_proof(self):
        request=self.issue()
        publish=obligations.publish_result
        def fail_once(req,number,status,files):
            if status=='checked':raise OSError('synthetic publication failure')
            return publish(req,number,status,files)
        with patch.object(model_pilot.Stage,'execute',autospec=True,side_effect=self.author), \
             patch('execution_health.require_review_execution'),patch.object(obligations,'publish_result',side_effect=fail_once):
            first=obligations.deliver(request,self.budget)
        before=first.read_bytes()
        record,error=handoff.read_result(request,first)
        self.assertEqual(record['status'],'execution_error');self.assertIn('check.json',error['records'])
        with patch.object(obligations,'start_worker',side_effect=AssertionError('duplicate author')), \
             patch.object(ir,'check',side_effect=AssertionError('duplicate native check')):
            second=obligations.deliver(request,self.budget)
        self.assertEqual(first.read_bytes(),before)
        self.assertEqual(second.name,'result-002.json')
        self.assertEqual(handoff.read_result(request,second)[0]['status'],'checked')

    def test_unfinished_and_located_diagnosis_have_separate_persisted_outcomes(self):
        request=self.issue()
        def stop(stage):
            self.addCleanup(shutil.rmtree,stage.work,True)
            row={'status':'UNFINISHED','stop_reason':'DEADLINE'}
            write(stage.logs/'result.json',row);return row,None
        def repair(stage):
            self.addCleanup(shutil.rmtree,stage.work,True)
            report={'locations':['/source_steps/0'],'explanation':'Supply the missing implication.'}
            write(stage.logs/'proof-repair-request.json',report)
            row={'status':'REPAIR_REQUESTED','repair_request':report}
            write(stage.logs/'result.json',row);return row,None
        with patch.object(model_pilot.Stage,'execute',stop):
            first=obligations.deliver(request,self.budget)
        with patch.object(model_pilot.Stage,'execute',repair),patch('execution_health.record_qualification',return_value={'record_context_qualified':True}):
            second=obligations.deliver(request,self.budget)
        self.assertEqual(obligations.receive(self.stage,first)['reason'],'DEADLINE')
        detail=obligations.receive(self.stage,second)
        self.assertEqual((detail['status'],detail['location']),('needs_parent_repair','/source_steps/0'))
        self.assertEqual(self.stage.local_helpers,[])

    def test_legacy_checked_body_is_a_candidate_for_a_new_native_check(self):
        base=self.stage.logs/'private-proofs'
        task={('type' if k=='target' else k):v for k,v in self.task.items()}
        old={**task,'pins':handoff.environment()['mathlib_commit'],'evidence':[]}
        directory=base/local_helpers.digest(old);attempt=directory/'attempt-old'
        source=attempt/'source.json';complete=attempt/'complete.json'
        write(source,old);body='exact True.intro'
        write(complete,{'exit_code':0,'proof_sha256':local_helpers.digest(body)})
        from controller_common import bind
        write(directory/'checked.json',{'source':bind(source),'result':bind(complete),'proof':body})
        request=self.issue()
        with patch.object(obligations,'start_worker',side_effect=AssertionError('legacy body available')), \
             patch.object(ir,'check',wraps=ir.check) as checks:
            result=obligations.deliver(request,self.budget)
        self.assertEqual(checks.call_count,2)
        self.assertEqual(handoff.read_result(request,result)[1],body)

    def test_explicit_continuation_restores_an_unpublished_check_in_the_same_case(self):
        write(self.root/'.yui-run.json',{'root':str(self.root),'run_id':'test-owned-case'})
        item=self.helper()
        route='Gap: '+item['gap']+'\nUse at parent: '+item['use']
        request=self.issue(identity=local_helpers.digest([item['statement'],route])[:16],statement=item['gap'],route=route)
        publish=obligations.publish_result
        class PowerLoss(BaseException):pass
        def interrupt(req,number,status,files):
            if status=='checked':raise PowerLoss()
            return publish(req,number,status,files)
        with patch.object(model_pilot.Stage,'execute',autospec=True,side_effect=self.author), \
             patch('execution_health.require_review_execution'),patch.object(obligations,'publish_result',side_effect=interrupt), \
             self.assertRaises(PowerLoss):
            obligations.deliver(request,self.budget)
        recorder=execution_state.Recorder(self.root/'execution', 'continued-proof', concurrency.resolve(1))
        self.addCleanup(recorder.close,'FINISHED')
        current=self.scheduled_stage('continued',recorder,1)
        current.previous_private_stage=self.stage.logs
        candidate=current.dispatch('check_transition',{'proof':'exact Nat.zero'})['candidate']
        with patch.object(obligations,'start_worker',side_effect=AssertionError('proof already completed')), \
             patch.object(ir,'check',side_effect=AssertionError('child already checked')),current.helper_work:
            sid=current.dispatch('dispatch_helpers',{'candidate':candidate,'obligations':[item]})['task_ids'][0]
            self.assertEqual(sid,request.parent.name)
            current.helper_work.jobs[sid][2].result(timeout=10)
            accepted=current.dispatch('collect_helper',{'task_id':sid})
        self.assertTrue(accepted['accepted'],accepted)
        final=current.dispatch('submit_transition',{'proof':'exact '+accepted['helper']['application']})
        self.assertTrue(final['stage_complete'],final)
        self.assertFalse((request.parent/'result-001.json').exists())

    def test_ready_helper_and_obstruction_do_not_wait_for_slow_sibling(self):
        recorder=execution_state.Recorder(self.root/'execution','incremental-proof',concurrency.resolve(3))
        self.addCleanup(recorder.close,'FINISHED')
        stage=self.scheduled_stage('async-parent',recorder,3)
        started=threading.Event()
        stopped=threading.Event()
        deliver=obligations.deliver

        def synthetic_author(child):
            self.addCleanup(shutil.rmtree,child.work,True)
            child.accepted={'proof':'exact True.intro'}
            report={'status':'ACCEPTED'}
            write(child.logs/'accepted.json',child.accepted)
            write(child.logs/'result.json',report)
            return report,child.accepted

        def controlled_delivery(request,budget):
            child=handoff.read_request(request)
            if child.source['type']=='True':
                self.assertEqual(len(child.documents),1)
                source=Path(next(iter(child.documents.values()))['path'])
                self.assertEqual(source.read_text(),'Use True.intro.')
                return deliver(request,budget)
            try:
                with budget:
                    started.set()
                    for _ in range(1200):
                        recorder.check(execution_state.current()[1])
                        stopped.wait(.1)
                    raise AssertionError('Parent did not stop its slow helper')
            finally:
                stopped.set()

        with patch.object(obligations,'deliver',side_effect=controlled_delivery), \
             patch.object(model_pilot.Stage,'execute',autospec=True,side_effect=synthetic_author), \
             patch('execution_health.require_review_execution'), \
             execution_state.activate(recorder,stage.execution_task),stage.helper_work,stage.budget:
            items=[self.helper('True ∧ True'),self.helper(sources=['S001'])]
            args={'candidate':1,'obligations':items}
            self.assertIn('latest saved failed check',stage.dispatch('dispatch_helpers',args)['error'])
            self.assertEqual(stage.dispatch('check_transition',{'proof':'exact Nat.zero'})['candidate'],1)
            foreign={'candidate':1,'obligations':[self.helper(sources=['S082'])]}
            self.assertIn('outside the parent',stage.dispatch('dispatch_helpers',foreign)['error'])
            slow,fast=stage.dispatch('dispatch_helpers',args)['task_ids']
            self.assertTrue(started.wait(5))
            self.assertEqual(stage.dispatch('dispatch_helpers',args)['task_ids'],[slow,fast])
            self.assertEqual(stage.dispatch('collect_helper',{'task_id':slow})['status'],'running')
            stage.helper_work.jobs[fast][2].result(timeout=90)
            accepted=stage.dispatch('collect_helper',{'task_id':fast})
            self.assertTrue(accepted['accepted'],accepted)
            self.assertEqual(stage.dispatch('collect_helper',{'task_id':fast}),accepted)
            stage.diagnose_obstruction=lambda *args: {'route':'LOCAL_PROOF_REPAIR'}
            diagnosis=stage.dispatch('report_proof_obstruction',{'layer':'interface','locations':['/target'],
                'explanation':'Synthetic located diagnostic control.','candidates':[{'kind':'proof','candidate':1}]})
            self.assertEqual(diagnosis['diagnosis']['route'],'LOCAL_PROOF_REPAIR')
            self.assertFalse(stopped.is_set())
            result=stage.dispatch('submit_transition',{'proof':'exact '+accepted['helper']['application']})
            self.assertTrue(result['stage_complete'],result)
        self.assertTrue(stopped.is_set())
        key=stage.helper_work.jobs[slow][0]
        self.assertEqual(recorder.state['tasks'][key]['state'],'CANCELLED')
        self.assertEqual(stage.budget.report()['active_model_stages'],0)

    def batch_parent(self, name, budget, header='import Init\n'):
        # Small declarations keep the concurrent native checks inexpensive.
        req=handoff.read_request(handoff.issue(self.root/'batch',**{**self.task,'header':header}))
        stage=model_pilot.Stage(self.root/name,req.contract,'proof',None,req.plan,'T001',budget=budget)
        self.addCleanup(shutil.rmtree,stage.work,True)
        stage.execution=budget.execution
        stage.execution_task=name
        stage.thread_id=name
        stage.active_turn_id='dispatch'
        stage.execution.task(name,state='RUNNING',role='proof')
        with execution_state.activate(stage.execution,name),budget:
            failed=stage.dispatch('check_transition',{'proof':'exact Nat.zero'})
            self.assertEqual((failed['status'],failed['candidate']),('LEAN-CHECK-FAILED',1))
        return stage

    def test_helper_pool_uses_full_budget_after_small_first_batch(self):
        config=concurrency.resolve(6,known_limit=4)
        recorder=execution_state.Recorder(self.root/'batches','proof',config)
        self.addCleanup(recorder.close,'FINISHED')
        budget=concurrency.Budget(config,execution=recorder,role='proof')
        items=[self.helper(f'({i} : Nat) = {i}') for i in range(6)]
        for first in (6,1):
            parent=self.batch_parent(f'parent-{first}',budget)
            started=[]
            lock=threading.Lock()
            full,release=threading.Event(),threading.Event()

            def hold(request,shared):
                with shared:
                    with lock:
                        started.append(request.parent.name)
                        if len(started)==4:full.set()
                    self.assertTrue(release.wait(10))

            def issue(batch):
                return parent.dispatch('dispatch_helpers',{'candidate':1,'obligations':batch})['task_ids']

            with self.subTest(first=first),patch.object(obligations,'deliver',new=hold), \
                    execution_state.activate(recorder,parent.execution_task),parent.helper_work,budget:
                ids=issue(items[:first])
                if first<6:ids.extend(issue(items[first:]))
                self.assertEqual(issue([items[0],items[0]]),ids[:1])
                with budget.suspended():
                    try:
                        self.assertTrue(full.wait(3),f'Only {len(started)} helpers started')
                        states=parent.dispatch('helper_status',{})['tasks']
                        self.assertEqual([row['task_id'] for row in states],ids)
                        self.assertEqual([row['status'] for row in states],['running']*4+['queued']*2)
                    finally:
                        release.set()
                    for sid in ids:parent.helper_work.job(sid)[2].result(timeout=5)
                self.assertCountEqual(started,ids)

    def test_private_batches_share_model_and_native_limits_and_resume(self):
        for width,limit,count in ((4,2,2),(1,1,1)):
            with self.subTest(width=width),self.lean_limit(limit):
                config=concurrency.resolve('auto',node_count=width)
                recorder=execution_state.Recorder(self.root/f'run-{width}','proof',config,time_budget_seconds=60)
                self.addCleanup(recorder.close,'FINISHED')
                budget=concurrency.Budget(config,execution=recorder,role='proof')
                parents=[self.batch_parent(f'parent-{width}-{i}',budget) for i in range(count)]
                together=threading.Barrier(count,timeout=10)
                full=threading.Event()
                lock=threading.Lock()
                active=set()
                models,processes=[],[]
                register=recorder.register_process

                def observe(*args,**kwargs):
                    result=register(*args,**kwargs)
                    with recorder.lock:
                        processes.append(sum(p.poll() is None for p in recorder._handles.values()))
                    return result

                def offline_model(child):
                    # Stage.execute has acquired the real shared model budget.
                    with lock:
                        active.add(child.execution_task)
                        models.append(len(active))
                        if len(active)==width:full.set()
                    try:
                        full.wait(15)
                        report={'status':'UNFINISHED','stop_reason':'DEADLINE'}
                        write(child.logs/'result.json',report)
                        return report,None
                    finally:
                        with lock:active.remove(child.execution_task)
                        shutil.rmtree(child.work)

                def run(parent):
                    work=parent.helper_work
                    with execution_state.activate(recorder,parent.execution_task),work,budget:
                        together.wait()
                        ids=parent.dispatch('dispatch_helpers',{'candidate':1,
                            'obligations':[self.helper(f'({i} : Nat) = {i}') for i in range(3)]})['task_ids']
                        while pending:=[sid for sid in ids if not work.job(sid)[2].done()]:
                            if parent.dispatch('wait_for_helpers',{'task_ids':pending})['wait_registered']:
                                work.after_turn()
                        self.assertEqual(ir.load(parent.logs/'helper-wait.json')['status'],'RESUMED')
                        for sid in ids:
                            self.assertEqual(parent.dispatch('collect_helper',{'task_id':sid})['status'],'unfinished')
                    self.assertFalse(any(t.is_alive() for t in work.pool._threads))

                with patch.object(recorder,'register_process',new=observe), \
                        patch.object(model_pilot.Stage,'_execute',new=offline_model),ThreadPoolExecutor(count) as pool:
                    list(pool.map(run,parents))
                self.assertEqual((len(models),max(models)),(3*count,width))
                self.assertEqual((len(processes),max(processes)),(3*count,limit))
                self.assertEqual(budget.report()['observed_peak_model_stages'],width)
                self.assertEqual(budget.report()['active_model_stages'],0)
                self.assertFalse(active)
                self.assertTrue(all(p.poll() is not None for p in recorder._handles.values()))

    def test_out_of_order_batch_registers_only_checked_helpers(self):
        config=concurrency.resolve(4)
        recorder=execution_state.Recorder(self.root/'mixed','proof',config)
        self.addCleanup(recorder.close,'FINISHED')
        budget=concurrency.Budget(config,execution=recorder,role='proof')
        parent=self.batch_parent('author',budget,'import Lean\n')
        deliver=obligations.deliver
        release=threading.Event()
        proofs={'True':'exact True.intro','(1 : Nat) = 1':'rfl','False':'exact True.intro'}
        targets=[*proofs,'MissingPrivateGoal','(2 : Nat) = 3','(3 : Nat) = 4']

        def delayed(request,shared):
            req=handoff.read_request(request)
            target=req.source['type']
            if target=='True':self.assertTrue(release.wait(60))
            if target in proofs:
                handoff.publish(req.root/'legacy-candidate.json',
                    {'request_sha256':ir.digest(request),'proof':proofs[target]})
            return deliver(request,shared)

        def offline_model(child):
            report={'status':'UNFINISHED','stop_reason':'DEADLINE'}
            if ir.contract(child.cpath)['conclusion']['type']==targets[-1]:
                # A claimed diagnosis without a confirmed submission has no repair authority.
                report={'status':'REPAIR_REQUESTED','execution_health':'FAULT',
                        'repair_request':{'locations':['/target'],'explanation':'Unverified request'}}
            write(child.logs/'result.json',report)
            shutil.rmtree(child.work)
            return report,None

        with patch.object(obligations,'deliver',new=delayed),patch.object(model_pilot.Stage,'_execute',new=offline_model), \
                execution_state.activate(recorder,parent.execution_task),parent.helper_work,budget:
            ids=parent.dispatch('dispatch_helpers',{'candidate':1,
                'obligations':[self.helper(t) for t in targets]})['task_ids']
            future=[parent.helper_work.job(sid)[2] for sid in ids]
            try:
                future[3].result(timeout=45)
                self.assertFalse(future[0].done())
            finally:
                release.set()
            for job in future:job.result(timeout=60)
            self.assertEqual(parent.dispatch('helper_status',{})['tasks'],
                             [{'task_id':sid,'status':'ready'} for sid in ids])
            results={sid:parent.dispatch('collect_helper',{'task_id':sid}) for sid in reversed(ids)}
            self.assertEqual([results[sid]['status'] for sid in ids],
                ['checked','checked','execution_error','needs_parent_repair','unfinished','execution_error'])
            self.assertEqual([results[sid]['accepted'] for sid in ids],[True,True,False,False,False,False])
            self.assertEqual(parent.dispatch('collect_helper',{'task_id':ids[0]}),results[ids[0]])
            self.assertEqual([h['statement'] for h in parent.local_helpers],[targets[1],targets[0]])
            self.assertIsNone(parent.accepted)

    def test_private_batch_interrupts_stop_running_and_queued_work(self):
        for reason,error in (('parent',execution_state.Cancelled),('stage',TimeoutError),
                             ('case',execution_state.CaseDeadlineExceeded)):
            with self.subTest(reason=reason):
                config=concurrency.resolve(4)
                recorder=execution_state.Recorder(self.root/f'run-{reason}','proof',config,time_budget_seconds=30)
                self.addCleanup(recorder.close,'FINISHED')
                budget=concurrency.Budget(config,execution=recorder,role='proof')
                parent=self.batch_parent(f'interrupt-{reason}',budget)
                work=parent.helper_work

                def interrupt():
                    # The fourth helper can hold a slot only once the parent has yielded.
                    if reason=='parent':
                        recorder.flush(force=True)
                        execution_state.request_cancel(recorder.root,parent.execution_task)
                    elif reason=='stage':
                        parent.started=time.monotonic()-2
                        parent.timeout=1
                    else:
                        recorder.deadline=time.monotonic()-1

                running=threading.Barrier(4,action=interrupt,timeout=10)
                def blocked(request,shared):
                    with shared:
                        running.wait()
                        while True:
                            recorder.check(execution_state.current()[1])
                            time.sleep(.01)

                with patch.object(obligations,'deliver',new=blocked),self.assertRaises(error) as stopped, \
                        execution_state.activate(recorder,parent.execution_task),work,budget:
                    ids=parent.dispatch('dispatch_helpers',{'candidate':1,
                        'obligations':[self.helper(f'({i} : Nat) = {i}') for i in range(6)]})['task_ids']
                    self.assertTrue(parent.dispatch('wait_for_helpers',{'task_ids':ids})['wait_registered'])
                    work.after_turn()
                self.assertIs(type(stopped.exception),error)
                self.assertEqual(len(work.jobs),6)
                for key,_,future in work.jobs.values():
                    self.assertTrue(future.done())
                    self.assertIn(recorder.state['tasks'][key]['state'],{'CANCELLED','UNFINISHED'})
                self.assertFalse(any(t.is_alive() for t in work.pool._threads))
                self.assertEqual(budget.report()['active_model_stages'],0)
                self.assertEqual(recorder.state['concurrency']['active_model_stages'],0)
                self.assertFalse(parent.local_helpers)
                self.assertIsNone(parent.accepted)

    def test_private_declarations_share_the_parent_lean_limit(self):
        for limit in (1,2):
            with self.subTest(limit=limit),self.lean_limit(limit):
                recorder=execution_state.Recorder(self.root/f'run-{limit}','proof',concurrency.resolve(2))
                self.addCleanup(recorder.close,'FINISHED')
                parent=self.scheduled_stage(f'parent-{limit}',recorder,2)
                ready=threading.Barrier(3,timeout=30)
                native,register=ir.run_lean,recorder.register_process
                counts=[]

                def together(*args,**kwargs):
                    ready.wait()
                    return native(*args,**kwargs)

                def observe(*args,**kwargs):
                    result=register(*args,**kwargs)
                    with recorder.lock:
                        counts.append(sum(p.poll() is None for p in recorder._handles.values()))
                    return result

                with execution_state.activate(recorder,'T001'),parent.budget,parent.helper_work:
                    first=parent.dispatch('check_transition',{'proof':'exact Nat.zero'})
                    # Stop after the real declaration checks, before any private model call.
                    with patch.object(obligations,'start_worker',side_effect=RuntimeError('fixture stop')) as worker, \
                            patch.object(ir,'run_lean',side_effect=together), \
                            patch.object(recorder,'register_process',side_effect=observe):
                        batch=parent.dispatch('dispatch_helpers',{'candidate':first['candidate'],
                            'obligations':[self.helper(),self.helper('True ∧ True')]})
                        main=parent.dispatch('check_transition',{'proof':'exact True.intro'})
                        for sid in batch['task_ids']:
                            result=parent.helper_work.jobs[sid][2].result(timeout=60)
                            self.assertTrue(ir.native_succeeded(ir.load(result.parent/'declaration-check.json')))
                    self.assertEqual(main['status'],'LOCAL-PROOF-CHECKED')
                    self.assertEqual(worker.call_count,2)
                    self.assertEqual((len(counts),max(counts)),(3,limit))
                    self.assertEqual(recorder.state['concurrency']['observed_peak_model_stages'],1)
                    self.assertTrue(all(p.poll() is not None for p in recorder._handles.values()))

    def test_one_slot_wait_resumes_the_same_native_author(self):
        from native_fixture import NativeFixture

        def call(name, **arguments):
            return 'text(await tools.'+name+'('+json.dumps(arguments)+'));'

        def respond(fixture, handler, number, payload):
            stage=fixture.stage
            if number==1:
                code=call('check_transition',proof='exact Nat.zero')+call('dispatch_helpers',candidate=1,
                    obligations=[self.helper()])
            elif number==2:
                code=call('wait_for_helpers',task_ids=list(stage.helper_work.jobs))
            elif number==3:
                fixture.message(handler,number,'Waiting for the helper.')
                return
            elif number==4:
                self.assertEqual(ir.load(stage.logs/'helper-wait.json')['status'],'WAITING')
                code=call('submit_transition',proof='exact True.intro')
            elif number==5:
                self.assertEqual(ir.load(stage.logs/'helper-wait.json')['status'],'RESUMED')
                code=call('collect_helper',task_id=next(iter(stage.helper_work.jobs)))
            elif number==6:
                helper=local_helpers.callable_helper(stage,stage.local_helpers[0])
                code=call('submit_transition',proof='exact '+helper['application'])
            else:
                raise AssertionError('Unexpected extra model request')
            fixture.code(handler,number,code)

        with self.lean_limit(1),NativeFixture(self.root/'native-wait',responder=respond) as fixture:
            fixture.stage.release_resources('USER_CANCELLED')
            stage=self.scheduled_stage('waiting-parent',fixture.recorder,1)
            fixture.stage=stage
            self.assertEqual(fixture.recorder.state['concurrency']['lean_max_processes'],1)
            fixture.start()
            fixture.wait(seconds=90)
            self.assertEqual(fixture.failures,[])
            self.assertEqual(fixture.outcomes[0][0]['status'],'ACCEPTED')
            self.assertEqual(len(stage.local_helpers),1)
            checkpoint=ir.load(stage.logs/'helper-wait.json')
            self.assertEqual(checkpoint['status'],'RESUMED')
            self.assertEqual(checkpoint['thread_id'],stage.thread_id)
            self.assertNotEqual(checkpoint['turn_id'],stage.active_turn_id)
            self.assertEqual(checkpoint['ready'],checkpoint['task_ids'])
            self.assertEqual(stage.budget.report()['observed_peak_model_stages'],1)

    def test_old_check_interrupted_before_its_delivery_receipt_can_be_reissued(self):
        base=self.stage.logs/'private-proofs'
        task={('type' if k=='target' else k):v for k,v in self.task.items()}
        old={**task,'pins':handoff.environment()['mathlib_commit'],'evidence':[]}
        attempt=base/local_helpers.digest(old)/'attempt-retained'
        source=attempt/'source.json';write(source,old)
        contract={**ir.contract(self.stage.cpath),'source':handoff.wire.reference(attempt,source)}
        write(attempt/'contract.json',contract)
        body='exact True.intro'
        write(attempt/'worker/accepted.json',{'proof':body})
        write(attempt/'complete.json',{'exit_code':0,'proof_sha256':local_helpers.digest(body)})
        request=self.issue()
        with patch.object(obligations,'start_worker',side_effect=AssertionError('old proof was saved')):
            manifest=obligations.deliver(request,self.budget)
        self.assertEqual(handoff.read_result(request,manifest)[1],body)
        self.assertFalse((attempt.parent/'checked.json').exists())
