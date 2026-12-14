"""Postprocessing feedback/isolation and exact native-check reuse; no models."""
import harness_support

import json
from pathlib import Path
import shutil
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import audit_b_mapping as mapping
import native_client
import pilot_common
import strategy_bank as bank

from audit_b_fixtures import fixture
from final_acceptance_fixtures import frozen_case, qualified_artifact


def export_timeout(limit):
    return dict(exit_code=124,stdout='YuiProof.lean:24:3: expensive declaration',stderr='original stderr',
        wall_seconds=limit,timed_out=True,error_kind='LEAN_TIMEOUT',timeout_scope='native_call',
        timeout_seconds=limit,native_limits={'timeout_seconds':limit})


class PostprocessingTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='yui-postprocessing-control-')
        self.addCleanup(self.temp.cleanup)  # Let recorders finish writing before removing their logs.
        self.root=Path(self.temp.name)

    def connection(self):
        workflow=frozen_case(self.root/'case')
        mapping.workflow.prepare_audit(workflow)
        audit=workflow/'audit-b'
        result=mapping.audit_b.build(audit,frozen_contract=mapping.workflow.bound(workflow)['contract'])
        self.assertEqual(result['status'],'AUDIT-B-MECHANICAL-FAILED')
        out=self.root/'author'
        mapping.prepare(workflow,out)
        stage=mapping.AssemblyStage(out/'stage',(out/'prompt.txt').read_text(),phase='audit-b-assembly',
            inputs=out/'inputs/inputs.json',library=False,validator=mapping.MappingContract(out))
        self.addCleanup(shutil.rmtree,stage.work)
        return stage,mapping.ir.load(out/'inputs/mapping.json')

    def test_initial_export_timeout_blocks_wording_only_checks_until_proof_changes(self):
        import execution_state
        actual=pilot_common._run_lean
        exports=[];inspections=[]
        def controlled(file,work,**options):
            if file.name.startswith('YuiProof'):
                exports.append(file.name)
                if len(exports)==1:return export_timeout(options['timeout'])
            if file.name=='Audit.lean':inspections.append(file.name)
            return actual(file,work,**options)
        with patch.object(pilot_common,'_run_lean',side_effect=controlled) as native:
            stage,value=self.connection()
            initial=stage.dispatch('read_task_input',{'id':'initial-feedback.json','start':1,'end':100})
            self.assertIn('LEAN_TIMEOUT',initial['text'])
            self.assertIn('YuiProof.lean:24:3',initial['text'])
            self.assertIn('1800',initial['text'])
            def page(kind):
                return stage.dispatch('read_assembly_feedback',{'candidate':0,'kind':kind,'start':1,'end':250})
            self.assertIn('YuiExpected',page('assembly_inputs')['text'])
            self.assertIn('original stderr',page('assembly_stderr')['text'])
            self.assertFalse(page('../../outside')['accepted'])
            self.assertIn('T001',page('local_timings')['text'])
            recorder=execution_state.Recorder(self.root/'probe-run','probe',mapping.concurrency.resolve(1),
                                              time_budget_seconds=50)
            self.addCleanup(recorder.close,'CONTROL_FINISHED')
            with execution_state.activate(recorder,'assembly'):
                trial=stage.dispatch('probe_assembly',dict(candidate=0,step='T001',trial_body='simpa using h_H001.symm'))
            self.assertTrue(trial.get('probe_compiled'),trial)
            self.assertFalse(trial['stage_complete'])
            self.assertLess(trial['timeout_seconds'],50)
            count=native.call_count
            value['entries']['P']['correspondence']['explanation']='The same target by the same direct encoding.'
            blocked=stage.dispatch('check_draft',{'artifact':value})
            self.assertEqual(len(exports),1,exports)
            self.assertFalse(blocked['accepted'])
            self.assertIn('1800',blocked['error'])
            self.assertIn('original stderr',blocked['error'])
            self.assertIn('candidate=0',blocked['error'])
            self.assertFalse(stage.dispatch('submit_artifact',{'artifact_json':json.dumps(value)})['accepted'])
            self.assertEqual((len(exports),len(inspections)),(1,0))
            self.assertEqual(native.call_count,count)
            for n in ('0001','0002'):
                self.assertIsNone(mapping.ir.load(stage.validator.out/'feedback'/f'{n}.json')['native_candidate'])
                self.assertFalse((stage.validator.out/'candidates'/n/'assembly-compiler.json').exists())
            self.assertIsNone(stage.accepted)
            self.assertFalse((stage.validator.out/'accepted-mapping-path.json').exists())
            value['proof_patches']={'T002':'have h := h_T001.symm\nsimpa only [Nat.add_zero] using h'}
            accepted=stage.dispatch('submit_draft',{'artifact':value})
            self.assertTrue(accepted['stage_complete'],accepted)
            self.assertEqual(accepted['validation']['status'],'AUDIT-B-MECHANICAL-PASSED')
            self.assertEqual((len(exports),len(set(exports)),len(inspections)),(2,2,1))

    def test_candidate_timeout_uses_the_module_and_effective_whole_file_limit(self):
        import runtime_config
        validator,value,frozen=self.prepared()
        attempts=[]
        def timeout(file,work,**options):
            attempts.append((file.name,options['timeout']))
            return export_timeout(options['timeout'])
        with patch.object(mapping.workflow,'bound',return_value=frozen), \
                patch.object(mapping.ir,'check',return_value={'exit_code':0}), \
                patch.object(pilot_common,'_run_lean',side_effect=timeout):
            with self.assertRaisesRegex(ValueError,'Proof integrity failed'):validator(value)
            # A longer stage budget leaves the same 1800-second native cap in force.
            with mapping.lean_timeout_policy.stage_scope(SimpleNamespace(started=None,timeout=5400)):
                with self.assertRaisesRegex(ValueError,'Candidate 1 timed out'):validator(value)
            self.assertEqual(len(attempts),1)
            with patch.object(runtime_config,'configured_timeout',return_value=2400):
                with self.assertRaisesRegex(ValueError,'Proof integrity failed'):validator(value)
            self.assertEqual(attempts,[(attempts[0][0],1800),(attempts[0][0],2400)])
            with self.assertRaisesRegex(ValueError,'Candidate 1 timed out'):validator(value)
            value['library_terms']['M001']='simpa using Nat.add_comm a b'
            with self.assertRaisesRegex(ValueError,'Proof integrity failed'):validator(value)
            self.assertNotEqual(attempts[0][0],attempts[-1][0])
            with patch.object(mapping.helper_modules,'PROOF_MODULE_JOBS',1):
                with self.assertRaisesRegex(ValueError,'Proof integrity failed'):validator(value)
            self.assertNotEqual(attempts[-1][0],attempts[-2][0])
            self.assertEqual(len(attempts),4)

    def test_author_timeout_wrappers_reject_invalid_and_block_same_effective_limit(self):
        stage,value,frozen=self.failed_connection()
        requests={'check_draft':{'artifact':value},'submit_draft':{'artifact':value},
                  'check_artifact':{'artifact_json':json.dumps(value)},
                  'submit_artifact':{'artifact_json':json.dumps(value)}}
        with patch.object(mapping.workflow,'bound',return_value=frozen), \
                patch.object(mapping.ir,'check',return_value={'exit_code':0}), \
                patch.object(pilot_common,'_run_lean',side_effect=AssertionError('Unexpected repeat export')):
            for name,args in requests.items():
                tool=next(t for t in stage.tools if t['name']==name)
                self.assertIn('timeout_seconds',tool['inputSchema']['properties'])
                for invalid in (None,0,-1,False,True,'120',float('inf'),float('nan')):
                    with self.subTest(name=name,invalid=invalid):
                        reply=stage.dispatch(name,dict(args,timeout_seconds=invalid))
                        self.assertFalse(reply['accepted'])
                        self.assertIn('error',reply)
            self.assertEqual(stage.validator.attempt,1)
            for name,args in requests.items():
                blocked=stage.dispatch(name,dict(args,timeout_seconds=5400))
                self.assertIn('Candidate 1 timed out',blocked['error'])
                self.assertIn('1800',blocked['error'])
                self.assertFalse(blocked['accepted'])
        self.assertIsNone(stage.accepted)
        self.assertEqual(len(stage.validator.timeouts),1)
        self.assertIsNone(mapping.lean_timeout_policy.export_request.get())

    def test_export_limit_is_per_call_and_uses_the_remaining_stage_budget(self):
        validator,value,frozen=self.prepared()
        stage=mapping.AssemblyStage(validator.out/'stage',mapping.PROMPT,phase='audit-b-assembly',
                                    library=False,validator=validator)
        self.addCleanup(stage.release_resources,'USER_CANCELLED')
        def timeout(file,work,**options):return export_timeout(options['timeout'])
        with patch.object(mapping.workflow,'bound',return_value=frozen), \
                patch.object(mapping.ir,'check',return_value={'exit_code':0}), \
                patch.object(pilot_common,'_run_lean',side_effect=timeout) as native:
            first=stage.dispatch('check_artifact',dict(artifact_json=json.dumps(value),timeout_seconds=300))
            self.assertIn('300',first['error'])
            second=stage.dispatch('submit_draft',dict(artifact=value))
            self.assertIn('1800',second['error'])
            stage.timeout=130
            stage.dispatch('check_draft',dict(artifact=value,timeout_seconds=4200))
            self.assertEqual([c.kwargs['timeout'] for c in native.call_args_list[:2]],[300,1800])
            self.assertEqual(native.call_count,3)
            self.assertTrue(native.call_args.kwargs['stage_limited'])
            self.assertLessEqual(native.call_args.kwargs['timeout'],130)
        self.assertIsNone(mapping.lean_timeout_policy.export_request.get())

    def test_other_failures_do_not_suppress_the_next_export(self):
        validator,value,frozen=self.prepared()
        failures=[dict(exit_code=1,stdout='error: unknown identifier',stderr='',wall_seconds=1),
                  dict(export_timeout(1800),error_kind='STAGE_DEADLINE',timeout_scope='stage'),
                  dict(export_timeout(1800),error_kind='CASE_DEADLINE',timeout_scope='whole_case'),
                  dict(export_timeout(1800),cancelled=True),export_timeout(1800)]
        with patch.object(mapping.workflow,'bound',return_value=frozen), \
                patch.object(mapping.ir,'check',return_value={'exit_code':0}), \
                patch.object(pilot_common,'_run_lean',side_effect=failures) as native:
            for _ in failures:
                with self.assertRaisesRegex(ValueError,'Proof integrity failed'):validator(value)
            with self.assertRaisesRegex(ValueError,'Candidate 5 timed out'):validator(value)
            self.assertEqual(native.call_count,len(failures))

    def test_successful_module_from_an_independent_retry_still_requires_inspection(self):
        import execution_state
        validator,value,frozen=self.prepared()
        recorder=execution_state.Recorder(self.root/'run','export',mapping.concurrency.resolve(1))
        self.addCleanup(recorder.close,'CONTROL_FINISHED')
        with execution_state.activate(recorder),patch.object(mapping.workflow,'bound',return_value=frozen), \
                patch.object(mapping.ir,'check',return_value={'exit_code':0}):
            with patch.object(pilot_common,'_run_lean',return_value=export_timeout(1800)):
                with self.assertRaisesRegex(ValueError,'Proof integrity failed'):validator(value)
            audit=self.root/'workflow/audit-b'
            mapping.ir.write(audit/'mapping.json',value)
            independent=mapping.audit_b.build(audit,frozen_contract=frozen['contract'])
            self.assertEqual(independent['status'],'AUDIT-B-MECHANICAL-PASSED')
            with patch.object(pilot_common,'_run_lean',return_value=export_timeout(1800)) as inspection:
                with self.assertRaisesRegex(ValueError,'Proof integrity failed'):validator(value)
            self.assertEqual([c.args[0].name for c in inspection.call_args_list],['Audit.lean'])
            candidate=validator.out/'candidates/0002'
            self.assertEqual(mapping.native_feedback(candidate,2)['input_kind'],'audit_source')
            with patch.object(pilot_common,'_run_lean',wraps=pilot_common._run_lean) as native:
                self.assertEqual(validator(value)['status'],'AUDIT-B-MECHANICAL-PASSED')
            self.assertEqual([c.args[0].name for c in native.call_args_list],['Audit.lean'])
            self.assertTrue(mapping.ir.load(validator.out/'candidates/0003/compiled-module.json')['reused'])

    def test_error_tail_is_visible_ahead_of_printed_signatures(self):
        candidate=self.root/'candidate';candidate.mkdir()
        text='A very long printed signature\n'*1500+'Audit.lean:648:0: error: unresolved universe\nactual diagnostic tail\n'
        mapping.ir.write(candidate/'compiler.json',{'stdout':text,'stderr':''})
        shown=mapping.diagnostics(candidate)
        self.assertIn('unresolved universe',shown)
        self.assertIn('actual diagnostic tail',shown)
        self.assertLess(len(shown),14000)

    def test_feedback_tool_is_registered_and_confined_to_own_candidate(self):
        out=self.root/'author';validator=SimpleNamespace(out=out,attempt=1)
        mapping.ir.write(out/'drafts/0001.json',{'own':'saved input'})
        candidate=out/'candidates/0001';candidate.mkdir(parents=True)
        mapping.ir.write(out/'feedback/0001.json',{'native_candidate':str(candidate)})
        mapping.ir.write(candidate/'compiler.json',{'stdout':'\n'.join(str(i) for i in range(600)),'stderr':''})
        stage=mapping.AssemblyStage(out/'stage','Synthetic assembly control.',phase='audit-b-assembly',
                                    library=False,validator=validator)
        try:
            self.assertIn('read_assembly_feedback',stage.tool_names)
            self.assertTrue(any(t['name']=='read_assembly_feedback' for t in stage.tools))
            page=stage.dispatch('read_assembly_feedback',{'candidate':1,'kind':'compiler_stdout','start':1,'end':1000})
            self.assertEqual(page['end'],250);self.assertEqual(page['next_start'],251)
            self.assertIsNone(stage.accepted)
            for args in [{'candidate':0,'kind':'mapping','start':1,'end':2},
                         {'candidate':1,'kind':'../../outside','start':1,'end':2}]:
                self.assertFalse(stage.dispatch('read_assembly_feedback',args)['accepted'])
            mapping.ir.write(out/'feedback/0001.json',{'native_candidate':str(self.root/'another-case')})
            bad=stage.dispatch('read_assembly_feedback',{'candidate':1,'kind':'proof_source','start':1,'end':2})
            self.assertFalse(bad['accepted']);self.assertIsNone(stage.accepted)
        finally:shutil.rmtree(stage.work)

    def prepared(self):
        directory=self.root/'workflow';inputs=directory/'proof-run/inputs'
        cp,pp,bp,ip=fixture(inputs,'mathlib')
        shutil.copyfile(bp,directory/'proof-run/proofs.json')
        mapping.audit_b.prepare(cp,pp,bp,directory/'audit-b',fragment=ip)
        value=mapping.ir.load(directory/'audit-b/mapping.json')
        value['library_terms']['M001']='exact Nat.add_comm a b'
        out=self.root/'author';mapping.ir.write(out/'authority.json',{'workflow':str(directory)})
        frozen={'authority':{'fragment':str(ip)},'contract':str(cp)}
        return mapping.MappingContract(out),value,frozen

    def failed_connection(self, *, helpers=False):
        import local_helpers
        validator,value,frozen=self.prepared()
        if helpers:
            cp=Path(frozen['contract']);plan=mapping.ir.load(cp.parent/'plan.json')
            path=cp.parent.parent/'proofs.json';bundle=mapping.ir.load(path)
            rows=[]
            for i,body in enumerate(('exact h_M001','exact h_M001','exact @yui_aux_0001 a b h_M001')):
                result=mapping.ir.check_auxiliary(cp,plan,'T001','a+b=b+a',body,helpers=rows,
                                                  out=self.root/'helper-checks'/str(i))
                self.assertTrue(result.get('auxiliary_valid'),result)
                rows.append(local_helpers.append(cp,plan,'T001',rows,'a+b=b+a',body,result))
            bundle['proofs']['T001']=local_helpers.package(cp,plan,'T001','exact @yui_aux_0003 a b h_M001',rows)
            mapping.ir.write(path,bundle)
        stage=mapping.AssemblyStage(validator.out/'stage',mapping.PROMPT,phase='audit-b-assembly',
                                    library=False,validator=validator)
        self.addCleanup(stage.release_resources,'USER_CANCELLED')
        self.assertIn('probe_assembly',stage.tool_names)
        prior=dict(exit_code=0,wall_seconds=0,native_reused=True,observed_native_wall_seconds=633.74)
        with patch.object(mapping.workflow,'bound',return_value=frozen), \
                patch.object(mapping.ir,'check',return_value=prior), \
                patch.object(pilot_common,'_run_lean',return_value=export_timeout(1800)):
            failed=stage.dispatch('check_draft',{'artifact':value})
        self.assertFalse(failed['accepted'])
        self.assertIn('1800',failed['error'])
        return stage,value,frozen

    def test_connection_author_consults_only_lean_without_changing_proof_state(self):
        with patch.object(bank,'_consult_bank',wraps=bank._consult_bank) as lookup, \
                patch.object(bank,'search',side_effect=AssertionError('No ranked search')), \
                patch.object(bank,'freeze_native_timeout_policy',side_effect=AssertionError('No automatic ST020')), \
                patch.object(bank,'native_timeout_feedback',side_effect=AssertionError('No automatic advice')):
            stage,_,_=self.failed_connection()
            lookup.assert_not_called()
            self.assertIn('consult_strategy',stage.tool_names)
            self.assertNotIn('find_strategies',stage.tool_names)
            tools=native_client.thread_parameters(stage)['dynamicTools']
            tool,=[row for row in tools if row['name']=='consult_strategy']
            self.assertEqual(tool['inputSchema']['properties']['bank']['enum'],['lean'])
            self.assertEqual(set(stage.strategy_banks),{'lean'})
            self.assertIsNone(stage.native_timeout_snapshot)
            log=stage.logs/'tools.jsonl'
            def state():
                return ({p:mapping.ir.digest(p) for p in self.root.rglob('*') if p.is_file() and p!=log},
                        stage.validator.attempt,dict(stage.validator.checked),dict(stage.validator.timeouts),
                        stage.accepted,stage.last_diagnostic,stage.lean_calls,stage.api_calls)
            before=state()
            with patch.object(mapping.audit_b,'build',side_effect=AssertionError('Lookup ran Audit B')), \
                    patch.object(pilot_common,'_run_lean',side_effect=AssertionError('Lookup ran Lean')):
                catalog=stage.dispatch('consult_strategy',{'bank':'lean'})
                cards=stage.dispatch('consult_strategy',{'bank':'lean','ids':['ST020']})
                denied=stage.dispatch('consult_strategy',{'bank':'basis','ids':['ST021']})
            self.assertEqual(lookup.call_count,2)
            self.assertEqual(denied['status'],'invalid_query')
            self.assertIn('ST020',{row['id'] for row in catalog['catalog']})
            self.assertEqual(cards['cards'][0]['id'],'ST020')
            for reply in (catalog,cards):
                self.assertTrue(reply['reference_only'])
                self.assertEqual(reply['revision'],stage.strategy_banks['lean']['source'])
                self.assertNotIn('accepted',reply)
                self.assertNotIn('stage_complete',reply)
            self.assertEqual(state(),before)
            self.assertIsNone(stage.accepted)
            reads=[json.loads(line) for line in log.read_text().splitlines()]
            self.assertEqual([r['result'] for r in reads if r['tool']=='consult_strategy'],[catalog,cards,denied])

    def test_connection_lookup_rejects_diagnosis_review_and_direct_roles(self):
        import proof_diagnosis
        diagnostic=mapping.protocol.Contract(proof_diagnosis.artifact_schema(),lambda value: {})
        validator,_,_=self.prepared()
        cases=[
            (mapping.AssemblyStage,'interface-proof-diagnosis',diagnostic,'yui'),
            (mapping.AssemblyStage,'interface-proof-diagnosis',validator,'yui'),
            (mapping.AssemblyStage,'audit-b-assembly',diagnostic,'yui'),
            (mapping.ArtifactStage,'audit-b-assembly',None,'yui'),
            (mapping.ArtifactStage,'audit-b-semantic-review',None,'yui'),
            (mapping.AssemblyStage,'audit-b-assembly',validator,'direct')]
        with patch.object(bank,'reference_bindings',side_effect=AssertionError('Unauthorized bank binding')):
            for i,(cls,phase,contract,arm) in enumerate(cases):
                with self.subTest(role=i,phase=phase,arm=arm):
                    stage=cls(self.root/f'role-{i}','Isolated role.',phase=phase,arm=arm,
                              library=False,validator=contract)
                    self.addCleanup(stage.release_resources,'USER_CANCELLED')
                    self.assertNotIn('consult_strategy',stage.tool_names)
                    if isinstance(contract,mapping.MappingContract):
                        self.assertNotIn('helper_patches',contract.schema['properties'])
                    tools=native_client.thread_parameters(stage)['dynamicTools']
                    self.assertNotIn('consult_strategy',{t['name'] for t in tools})
                    query={'bank':'lean','ids':['ST020']}
                    denied=stage.dispatch('consult_strategy',query)
                    self.assertIn('error',denied)
                    self.assertFalse(denied['accepted'])
                    self.assertEqual(bank.consult(stage,query)['status'],'invalid_query')
                    self.assertIsNone(stage.accepted)

    def test_local_timings_and_real_probes_leave_formal_submission_unchecked(self):
        import execution_state
        stage,value,frozen=self.failed_connection(helpers=True)
        author=stage.validator.out
        problem=self.root/'problem.md';problem.write_text('Assembly probe isolation.')
        job=harness_support.direct_controller_job(problem,track='full',profiles=harness_support.PROFILES,
                                                  output=self.root/'owned')
        recorder=execution_state.Recorder(Path(job['root']),'probe',mapping.concurrency.resolve(1))
        self.addCleanup(recorder.close,'CONTROL_FINISHED')
        args={'candidate':1,'step':'T001'}
        def snapshot():
            return {p:mapping.ir.digest(p) for p in author.rglob('*') if p.is_file() and stage.logs not in p.parents}
        saved=snapshot()
        actual=pilot_common._run_lean
        sources=[]
        def trace(file,work,**options):
            sources.append((file.name,file.read_text(),options['timeout']))
            return actual(file,work,**options)
        with execution_state.activate(recorder,'assembly'),patch.object(pilot_common,'_run_lean',side_effect=trace), \
                patch.object(mapping.workflow,'bound',return_value=frozen), \
                patch.object(mapping.audit_b,'build',wraps=mapping.audit_b.build) as build:
            page=stage.dispatch('read_assembly_feedback',dict(candidate=1,kind='local_timings',start=1,end=4))
            self.assertIn('Historical local',page['scope'])
            self.assertIn('T001 633.740s',page['text'])
            self.assertIn('T001 yui_aux_0003',page['text'])
            forward=stage.dispatch('probe_assembly',dict(args,helper='yui_aux_0001',
                trial_body='exact @yui_aux_0002 a b h_M001'))
            self.assertIn('forward',forward['error'])
            self.assertEqual(sources,[])
            node=stage.dispatch('probe_assembly',args)
            helper=stage.dispatch('probe_assembly',dict(args,helper='yui_aux_0003',
                trial_body='exact @yui_aux_0002 a b h_M001'))
            for result in (node,helper):
                self.assertTrue(result.get('probe_compiled'),result)
                self.assertFalse(result['accepted'])
                self.assertFalse(result['stage_complete'])
                self.assertEqual(result['scope'],'DIAGNOSTIC_ONLY')
                self.assertEqual(result['timeout_seconds'],60)
            self.assertEqual([(n,s) for n,_,s in sources],[('Probe.lean',60)]*2)
            self.assertIn('theorem T001',sources[0][1])
            self.assertIn('theorem yui_aux_0002',sources[1][1])
            self.assertNotIn('theorem yui_aux_0001',sources[1][1])
            self.assertNotIn('theorem yui_aux_0003',sources[1][1])
            self.assertEqual(snapshot(),saved)
            self.assertIsNone(stage.accepted)
            self.assertEqual(stage.validator.attempt,1)
            self.assertFalse(stage.validator.checked)
            self.assertFalse(stage.local_helpers)
            self.assertFalse((stage.logs/'lean-drafts').exists())
            self.assertFalse((recorder.root/'native-local-checks').exists())
            self.assertFalse((recorder.root/'compiled-proofs').exists())
            build.assert_not_called()
            value['library_terms']['M001']='simpa using Nat.add_comm a b'
            final=stage.dispatch('submit_draft',{'artifact':value})
            self.assertTrue(final['stage_complete'],final)
            self.assertEqual(final['validation']['status'],'AUDIT-B-MECHANICAL-PASSED')
            self.assertFalse((stage.logs/'lean-drafts').exists())
            self.assertEqual(build.call_count,1)
            self.assertEqual(sources[2][0],'Check.lean')
            self.assertTrue(sources[3][0].startswith('YuiProof'))
            self.assertEqual(sources[4][0],'Audit.lean')
            self.assertEqual(len(sources),5)
            self.assertIn('exact @yui_aux_0001 a b h_M001',sources[3][1])
            self.assertIn('error',stage.dispatch('probe_assembly',args))

    def test_probe_rejects_unbound_inputs_and_diagnosis_role(self):
        stage,_,_=self.failed_connection()
        args={'candidate':1,'step':'T001'}
        with patch.object(mapping.ir,'run_lean',side_effect=AssertionError('Invalid probe ran Lean')):
            for change in ({'candidate':0},{'candidate':2},{'candidate':True},{'step':'T099'},
                           {'helper':'yui_aux_0001'},{'trial_body':'sorry'},{'trial_body':''},
                           {'path':'../other'},{'timeout_seconds':1000}):
                with self.subTest(change=change):
                    reply=stage.dispatch('probe_assembly',{**args,**change})
                    self.assertFalse(reply['stage_complete'])
                    self.assertFalse(reply['accepted'])
                    self.assertIn('error',reply)
            import proof_diagnosis
            diagnostic=mapping.protocol.Contract(proof_diagnosis.artifact_schema(),lambda value: {})
            for i,(phase,validator) in enumerate([('interface-proof-diagnosis',diagnostic),
                                                 ('interface-proof-diagnosis',stage.validator),
                                                 ('audit-b-assembly',diagnostic)]):
                diagnosis=mapping.AssemblyStage(self.root/f'diagnosis-{i}','Isolated diagnosis.',
                    phase=phase,library=False,validator=validator)
                self.addCleanup(diagnosis.release_resources,'USER_CANCELLED')
                self.assertNotIn('probe_assembly',diagnosis.tool_names)
                denied=diagnosis.dispatch('probe_assembly',args)
                self.assertFalse(denied['stage_complete'])
                self.assertIn('error',denied)
                denied=diagnosis.dispatch('read_assembly_feedback',dict(candidate=1,kind='local_timings',start=1,end=10))
                self.assertIn('error',denied)
            bundle=stage.validator.out/'proof-bundles/0001.json'
            bundle.write_bytes(bundle.read_bytes()+b' ')
            self.assertIn('stale audit input',stage.dispatch('probe_assembly',args)['error'])
            feedback=stage.validator.out/'feedback/0001.json'
            mapping.ir.write(feedback,{'native_candidate':str(self.root/'foreign')})
            self.assertIn('Invalid own native candidate',stage.dispatch('probe_assembly',args)['error'])

    def test_probe_failures_are_diagnostics_only_and_respect_short_limits(self):
        from test_native_timeout_advice import heartbeat_timeout
        stage,_,_=self.failed_connection()
        args=dict(candidate=1,step='T001',trial_body='simpa using h_M001')
        cases=[(export_timeout(60),'NATIVE_WALL_TIMEOUT'),
               (heartbeat_timeout(),'NATIVE_HEARTBEAT_EXHAUSTED'),
               (dict(export_timeout(60),exit_code=0,stdout='partial successful output'),'INCOMPLETE_OUTPUT'),
               (dict(exit_code=1,stdout='type mismatch',stderr=''),'LEAN_ERROR')]
        with patch.object(pilot_common,'_run_lean',side_effect=[r for r,_ in cases]) as native:
            for raw,kind in cases:
                reply=stage.dispatch('probe_assembly',args)
                self.assertEqual(reply.get('failure_kind'),kind,reply)
                self.assertEqual(reply['error_kind'],raw.get('error_kind'))
                self.assertFalse(reply['stage_complete'] or reply['accepted'] or reply['probe_compiled'])
                self.assertIn(raw['stdout'].strip(),reply['diagnostic'])
            self.assertEqual([c.kwargs['timeout'] for c in native.call_args_list],[60]*len(cases))
        stage.timeout=15
        with patch.object(pilot_common,'_run_lean',return_value=heartbeat_timeout()) as native:
            stage.dispatch('probe_assembly',args)
            self.assertTrue(native.call_args.kwargs['stage_limited'])
            self.assertLessEqual(native.call_args.kwargs['timeout'],15)
        self.assertEqual(stage.lean_calls,len(cases)+1)
        self.assertEqual(stage.validator.attempt,1)
        self.assertEqual(list(stage.validator.timeouts.values())[0]['timeout_seconds'],1800)
        self.assertEqual(len(stage.validator.timeouts),1)
        self.assertFalse(stage.validator.checked)
        self.assertFalse((stage.validator.out/'accepted-mapping-path.json').exists())
        self.assertIsNone(stage.accepted)
        logs=[json.loads(line) for line in (stage.logs/'tools.jsonl').read_text().splitlines()]
        self.assertEqual(sum(row['tool']=='probe_assembly' for row in logs),len(cases)+1)

    def test_assembly_input_reader_keeps_the_actual_failed_module_and_expected_type_lines(self):
        import helper_modules
        out=self.root/'author';candidate=out/'candidates/0001';candidate.mkdir(parents=True)
        source='import Mathlib\nnamespace AuditBExport\ntheorem P : True := True.intro\nend AuditBExport\n'
        (candidate/'Proof.lean').write_text(source)
        work=self.root/'native';(work/'input').mkdir(parents=True);(work/'output').mkdir()
        checks=[('P','decl:AuditBExport.P','YuiMissingExpectedSymbol',['AuditBExport','P'])]
        native,link=helper_modules.compile_proof_module(source,checks,candidate,work)
        self.assertNotEqual(native['exit_code'],0);self.assertIsNone(link['receipt'])
        mapping.ir.write(out/'feedback/0001.json',{'native_candidate':str(candidate)})
        stage=mapping.AssemblyStage(out/'stage','Synthetic assembly control.',phase='audit-b-assembly',
            library=False,validator=SimpleNamespace(out=out,attempt=1))
        try:
            page=stage.dispatch('read_assembly_feedback',{'candidate':1,'kind':'assembly_inputs','start':1,'end':250})
            self.assertIn('YuiMissingExpectedSymbol',page['text'])
            self.assertNotIn('YuiMissingExpectedSymbol',(candidate/'Proof.lean').read_text())
            path=Path(link['source']['path']);path.write_text(path.read_text()+'\n-- changed input\n')
            rejected=stage.dispatch('read_assembly_feedback',{'candidate':1,'kind':'assembly_inputs','start':1,'end':250})
            self.assertFalse(rejected['accepted'])
        finally:shutil.rmtree(stage.work)

    def test_helper_patch_changes_export_identity_and_blocks_unchanged_retry(self):
        stage,value,frozen=self.failed_connection(helpers=True)
        actual=pilot_common._run_lean
        exports=[]
        def controlled(file,work,**options):
            if file.name.startswith('YuiProof'):
                exports.append(file.name)
                return export_timeout(options['timeout'])
            return actual(file,work,**options)
        def candidate(body):
            return dict(value,helper_patches=[dict(step='T001',helper='yui_aux_0003',proof=body)])
        with patch.object(mapping.workflow,'bound',return_value=frozen), \
                patch.object(mapping.ir,'check',return_value={'exit_code':0}), \
                patch.object(mapping.ir,'check_auxiliary',wraps=mapping.ir.check_auxiliary) as helpers, \
                patch.object(pilot_common,'_run_lean',side_effect=controlled) as native:
            unchanged=candidate('exact @yui_aux_0001 a b h_M001')
            blocked=stage.dispatch('check_draft',dict(artifact=unchanged))
            self.assertIn('Candidate 1 timed out',blocked['error'])
            native.assert_not_called()
            edited=candidate('exact @yui_aux_0002 a b h_M001')
            failed=stage.dispatch('check_artifact',dict(artifact_json=json.dumps(edited)))
            self.assertFalse(failed['accepted'])
            self.assertEqual(len(exports),1)
            count=native.call_count
            edited['entries']['P']['correspondence']['explanation']='The same target, stated directly.'
            blocked=stage.dispatch('submit_draft',dict(artifact=edited))
            self.assertIn('Candidate 3 timed out',blocked['error'])
            self.assertEqual((helpers.call_count,native.call_count),(1,count))
            self.assertIsNone(stage.accepted)

    def test_helper_patch_rejections_leave_the_selection_and_allow_a_corrected_submit(self):
        stage,value,frozen=self.failed_connection(helpers=True)
        out=stage.validator.out
        selected=Path(frozen['contract']).parent.parent/'proofs.json'
        original=selected.read_bytes()
        edit=dict(step='T001',helper='yui_aux_0003',proof='exact @yui_aux_0002 a b h_M001')
        def submit(*edits):
            request=dict(value,helper_patches=list(edits))
            return stage.dispatch('submit_draft',dict(artifact=request))
        with patch.object(mapping.workflow,'bound',return_value=frozen), \
                patch.object(mapping.audit_b,'build',wraps=mapping.audit_b.build) as build:
            with patch.object(mapping.ir,'check_auxiliary',side_effect=AssertionError('Invalid helper ran Lean')):
                for changes in [dict(step='T999'),dict(helper='yui_aux_9999'),dict(statement='False'),
                                dict(name='renamed'),dict(order=2),dict(axioms=[]),dict(proof='sorry'),
                                dict(proof='axiom hidden : False'),dict(proof='exact yui_aux_0003'),
                                dict(helper='yui_aux_0001',proof='exact yui_aux_0002')]:
                    with self.subTest(changes=changes):
                        self.assertFalse(submit({**edit,**changes})['accepted'])
                duplicate=submit(edit,dict(edit,proof='exact h_M001'))
                self.assertIn('Duplicate helper patch',duplicate['error'])
            for failure in [export_timeout(1200),dict(exit_code=0,cancelled=True,auxiliary_valid=True),
                            dict(exit_code=None,status='NOT_STARTED'),dict(exit_code=1,status='AXIOM-CHECK-FAILED')]:
                with self.subTest(failure=failure),patch.object(mapping.ir,'check_auxiliary',return_value=failure):
                    denied=submit(edit)
                    self.assertFalse(denied['accepted'])
                    self.assertIn('T001 yui_aux_0003',denied['error'])
            check=mapping.ir.check_auxiliary
            def fail_dependent(*args,**kw):
                if kw['out'].name=='yui_aux_0003':return export_timeout(1200)
                return check(*args,**kw)
            with patch.object(mapping.ir,'check_auxiliary',side_effect=fail_dependent):
                dependent=submit(dict(edit,helper='yui_aux_0001',proof='exact (h_M001)'))
                self.assertIn('T001 yui_aux_0003: LEAN_TIMEOUT',dependent['error'])
            bad=submit(dict(edit,proof='exact True.intro'))
            self.assertFalse(bad['accepted'])
            number=stage.validator.attempt
            page=stage.dispatch('read_assembly_feedback',dict(candidate=number,kind='feedback',start=1,end=50))
            self.assertIn('T001 yui_aux_0003',page['text'])
            self.assertIn('True.intro',page['text'])
            self.assertIn('True.intro',mapping.ir.load(out/'drafts'/f'{number:04d}.json')['helper_patches'][0]['proof'])
            self.assertFalse((out/'accepted-mapping-path.json').exists())
            self.assertIsNone(stage.accepted)
            build.assert_not_called()
            self.assertEqual(selected.read_bytes(),original)
            repaired=submit(edit)
            self.assertTrue(repaired['stage_complete'],repaired)
            self.assertEqual(repaired['validation']['status'],'AUDIT-B-MECHANICAL-PASSED')
            self.assertEqual(build.call_count,1)
            self.assertEqual(selected.read_bytes(),original)

    def test_helper_and_node_patches_share_one_checked_bundle_and_exact_submission(self):
        stage,value,frozen=self.failed_connection(helpers=True)
        out=stage.validator.out
        root=Path(frozen['contract']).parents[2]
        selected=root/'proof-run/proofs.json'
        original=selected.read_bytes()
        value['helper_patches']=[
            dict(step='T001',helper='yui_aux_0003',proof='exact @yui_aux_0002 a b h_M001'),
            dict(step='T001',helper='yui_aux_0002',proof='exact @yui_aux_0001 a b h_M001')]
        value['proof_patches']={'T001':'have revised := @yui_aux_0003 a b h_M001\nexact revised'}
        raw=json.dumps(value)
        with patch.object(mapping.workflow,'bound',return_value=frozen), \
                patch.object(mapping.ir,'check_auxiliary',wraps=mapping.ir.check_auxiliary) as helpers, \
                patch.object(mapping.audit_b,'build',wraps=mapping.audit_b.build) as build, \
                patch.object(pilot_common,'_run_lean',wraps=pilot_common._run_lean) as native:
            trial=stage.dispatch('probe_assembly',dict(candidate=1,step='T001',helper='yui_aux_0003',
                trial_body=value['helper_patches'][0]['proof']))
            self.assertTrue(trial['probe_compiled'],trial)
            self.assertFalse(trial['stage_complete'])
            helpers.assert_not_called()
            checked=stage.dispatch('check_draft',dict(artifact=value,timeout_seconds=300))
            self.assertTrue(checked['accepted'],checked)
            self.assertFalse(checked['stage_complete'])
            self.assertIsNone(stage.accepted)
            self.assertEqual(json.dumps(value),raw)
            self.assertEqual([c.kwargs['out'].name for c in helpers.call_args_list],
                             ['yui_aux_0002','yui_aux_0003'])
            calls=native.call_args_list[1:]  # Exclude the short diagnostic probe.
            self.assertEqual(calls[-3].args[0].name,'Check.lean')
            self.assertTrue(calls[-2].args[0].name.startswith('YuiProof'))
            self.assertEqual(calls[-1].args[0].name,'Audit.lean')
            self.assertEqual([c.kwargs['timeout'] for c in calls],
                [mapping.lean_timeout_policy.authorized('native')]*(len(calls)-2)
                +[300,mapping.lean_timeout_policy.authorized('whole_file')])
            count=native.call_count
            submitted=stage.dispatch('submit_artifact',{'artifact_json':raw})
            self.assertTrue(submitted['stage_complete'],submitted)
            self.assertTrue(submitted['validation']['reused_exact_native_check'])
            self.assertEqual((helpers.call_count,build.call_count,native.call_count),(2,1,count))
            self.assertEqual(stage.accepted,value)
            self.assertFalse(stage.local_helpers)
            self.assertFalse((stage.logs/'local-helpers.json').exists())
            choice=mapping.ir.load(out/'accepted-mapping-path.json')
            candidate=Path(choice['candidate'])
            path=Path(mapping.audit_b.bound_inputs(candidate)['proofs'])
            bundle=mapping.ir.load(path)
            package=bundle['proofs']['T001']
            self.assertEqual(package['body'],value['proof_patches']['T001'])
            self.assertEqual([h['dependencies'] for h in package['helpers']],[[],['yui_aux_0001'],['yui_aux_0002']])
            self.assertNotIn('helper_patches',mapping.ir.load(candidate/'mapping.json'))
            self.assertIn('have revised', (candidate/'Proof.lean').read_text())
            for field in ('proof_patches','helper_patches'):
                tampered=json.loads(raw)
                if field=='proof_patches':tampered[field]['T001']='exact h_M001'
                else:tampered[field][0]['proof']='exact h_M001'
                qualified_artifact(stage.logs,tampered)
                with self.assertRaisesRegex(ValueError,'differ from the checked candidate'):
                    mapping.adopt(out)
            qualified_artifact(stage.logs,stage.accepted)
            saved=path.read_bytes()
            path.write_bytes(original)
            with self.assertRaisesRegex(ValueError,'stale audit input'):mapping.adopt(out)
            self.assertFalse((root/'audit-b.initial-pending').exists())
            path.write_bytes(saved)
            mapping.adopt(out)
            self.assertEqual(mapping.ir.load(root/'assembly-proof-patches.json')['patches']['T001'],package)
            self.assertEqual(selected.read_bytes(),original)

    def test_check_then_identical_submit_reuses_only_unchanged_native_evidence(self):
        validator,value,frozen=self.prepared()
        original=mapping.audit_b.build
        with patch.object(mapping.workflow,'bound',return_value=frozen),patch.object(mapping.audit_b,'build',wraps=original) as build:
            first=validator(value)
            second=validator(json.loads(json.dumps(value)))
            self.assertEqual(first['status'],'AUDIT-B-MECHANICAL-PASSED')
            self.assertTrue(second['reused_exact_native_check'])
            self.assertEqual(build.call_count,1)
            self.assertEqual(second['semantic_review'],'UNVERIFIED')
            accepted=mapping.ir.load(validator.out/'accepted-mapping-path.json')
            proof=Path(accepted['candidate'])/'Proof.lean';proof.write_text(proof.read_text()+'\n-- changed artifact\n')
            third=validator(value)
            self.assertEqual(third['status'],'AUDIT-B-MECHANICAL-PASSED')
            self.assertEqual(build.call_count,2)
            self.assertNotIn('reused_exact_native_check',third)
            selected=validator.out.parent/'workflow/proof-run/proofs.json'
            bundle=mapping.ir.load(selected);bundle['proofs']['T001']='simpa using h_M001'
            mapping.ir.write(selected,bundle)
            fourth=validator(value)
            self.assertEqual(fourth['status'],'AUDIT-B-MECHANICAL-PASSED')
            self.assertEqual(build.call_count,3,'Changed effective proof input must be checked, even with identical mapping')
            self.assertNotIn('reused_exact_native_check',fourth)

    def test_rejected_mapping_is_saved_with_located_feedback(self):
        validator,value,frozen=self.prepared()
        def duplicate():return json.loads(json.dumps(value))
        explanation=duplicate();explanation['entries']['P']['correspondence']['explanation']=''
        extra=duplicate();extra['unregistered_field']=True
        term=duplicate();term['library_terms']['M001']=False
        node=duplicate();node['proof_patches']={'T099':'exact True.intro'}
        variants=[(explanation,'/entries/P/correspondence/explanation'),
                  (extra,'unregistered_field'),(term,'/library_terms/M001'),(node,'T099')]
        with patch.object(mapping.workflow,'bound',return_value=frozen):
            for number,(invalid,location) in enumerate(variants,1):
                with self.subTest(location=location):
                    before=json.loads(json.dumps(invalid))
                    with self.assertRaisesRegex(ValueError,f'Candidate {number}:'):
                        validator(invalid)
                    self.assertEqual(invalid,before)
                    self.assertEqual(mapping.ir.load(validator.out/'drafts'/f'{number:04d}.json'),before)
                    self.assertIn(location,mapping.ir.load(validator.out/'feedback'/f'{number:04d}.json')['error'])
                    self.assertFalse((validator.out/'accepted-mapping-path.json').exists())
            result=validator(value)
            self.assertEqual(result['status'],'AUDIT-B-MECHANICAL-PASSED')
            self.assertTrue((validator.out/'accepted-mapping-path.json').is_file())


if __name__=='__main__':unittest.main()
