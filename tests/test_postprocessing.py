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
import pilot_common

from audit_b_fixtures import fixture
from final_acceptance_fixtures import frozen_case


def export_timeout(limit):
    return dict(exit_code=124,stdout='YuiProof.lean:24:3: expensive declaration',stderr='original stderr',
        wall_seconds=limit,timed_out=True,error_kind='LEAN_TIMEOUT',timeout_scope='native_call',
        timeout_seconds=limit,native_limits={'timeout_seconds':limit})


class PostprocessingTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='yui-postprocessing-control-')
        self.root=Path(self.temp.name)

    def tearDown(self):self.temp.cleanup()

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
