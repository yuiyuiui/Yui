"""Actual Lean round failure/repair and final gates; semantic judgments are synthetic."""
import harness_support
import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import audit_b_mapping
import basis_defect
import case_status
import concurrency
import full_workflow
import ir
import proof_reuse
import run_graph
import shared_lemmas
import workflow
from final_acceptance_fixtures import frozen_case, qualified_artifact


class ProofRoundNative(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='yui-round-native-')
        self.root = Path(self.temp.name).resolve()

    def tearDown(self):
        self.temp.cleanup()

    def seed(self):
        out = frozen_case(self.root / 'seed')
        prior = out / 'proof-run'
        report = ir.load(prior / 'report.json')
        report.update(contract_sha256=ir.digest(prior / 'inputs/contract.json'),
                      plan_digest=shared_lemmas.hashed(ir.load(prior / 'inputs/plan.json')))
        ir.write(prior / 'report.json', report)
        return out, prior

    def test_automatic_export_retries_only_yuiproof_at_the_author_requested_limit(self):
        import json
        import pilot_common,project_config,lean_timeout_policy
        from test_postprocessing import export_timeout
        seed,prior=self.seed()
        source=seed.parent/'source'
        out=self.root/'nl0-to-lean/0001/workflow'
        reviewed=ir.load(seed.parent/'interface-review/stage/accepted.json')
        config=ir.load(project_config.template())
        config['timeouts'].update(initial_native_seconds=180,initial_export_seconds=1800,whole_file_seconds=5400)
        path=self.root/'limits.json';ir.write(path,config)
        actual=pilot_common._run_lean
        exports=[];checks=[];inspections=[]
        def trace(file,work,**options):
            if file.name.startswith('YuiProof'):
                exports.append((file.name,options['timeout']))
                if len(exports)==1:return export_timeout(options['timeout'])
            elif file.name=='Check.lean':checks.append(options['timeout'])
            elif file.name=='Audit.lean':inspections.append(options['timeout'])
            return actual(file,work,**options)
        def repair(directory,*args,**kwargs):
            feedback=ir.load(directory/'inputs/initial-feedback.json')
            self.assertEqual(feedback['timeout_seconds'],1800)
            self.assertEqual(feedback['authorized_timeout_seconds'],5400)
            stage=audit_b_mapping.AssemblyStage(directory/'stage',audit_b_mapping.PROMPT,phase='audit-b-assembly',
                library=False,validator=audit_b_mapping.MappingContract(directory))
            self.addCleanup(stage.release_resources,'USER_CANCELLED')
            value=ir.load(directory/'inputs/mapping.json')
            repeated=stage.dispatch('submit_draft',{'artifact':value})
            self.assertIn('Candidate 0 timed out',repeated['error'])
            checked=stage.dispatch('check_draft',{'artifact':value,'timeout_seconds':4200})
            self.assertTrue(checked['accepted'],checked)
            self.assertFalse(checked['stage_complete'])
            submitted=stage.dispatch('submit_artifact',{'artifact_json':json.dumps(value),'timeout_seconds':2700})
            self.assertTrue(submitted['stage_complete'],submitted)
            self.assertTrue(submitted['validation']['reused_exact_native_check'])
            self.assertEqual(stage.accepted,value)
            self.assertEqual(ir.load(directory/'drafts/0002.json'),value)
            qualified_artifact(directory/'stage',stage.accepted)
        def review(directory,*args,**kwargs):qualified_artifact(directory/'stage',reviewed)
        with project_config.use(path),patch.object(full_workflow.interface_review,'run',side_effect=review), \
                patch.object(run_graph.pilot,'Stage',side_effect=AssertionError('Unexpected proof author')), \
                patch.object(pilot_common,'_run_lean',side_effect=trace), \
                patch.object(audit_b_mapping,'run',side_effect=repair):
            result=full_workflow.from_interface('closed-addition',source,seed.parent/'author',out,
                concurrency.serial_budget(),lambda *args,**kwargs:None,prior_run=prior)
            self.assertIsNone(lean_timeout_policy.export_request.get())
        self.assertEqual(result['status'],'WORKFLOW-PASSED')
        self.assertEqual([s for _,s in exports],[1800,4200])
        self.assertEqual(exports[0][0],exports[1][0])
        self.assertTrue(checks)
        self.assertEqual(set(checks),{1200})
        self.assertEqual(inspections,[5400])

    def test_pending_export_failure_routes_to_repair_without_a_fragment_retry(self):
        seed, prior = self.seed()
        source = seed.parent / 'source'
        out = self.root / 'nl0-to-lean/0001/workflow'
        reviewed = ir.load(seed.parent / 'interface-review/stage/accepted.json')
        bodies = ir.load(prior / 'proofs.json')['proofs']
        render = ir.render

        def broken_connection(cpath, plan, proofs=None, only=None, types_only=False, **kwargs):
            text = render(cpath, plan, proofs, only, types_only, **kwargs)
            if not only and not types_only and proofs == bodies:
                # Break only the initial terminal connection. Both isolated bodies are valid.
                return text.replace('  exact h_T002\n', '  exact h_T001\n')
            return text

        def repair(directory, *args, **kwargs):
            selected = workflow.proof_run(out)
            report = ir.load(selected / 'report.json')
            self.assertEqual(report['status'], 'GRAPH_ASSEMBLY_PENDING')
            self.assertIsNone(report['assembly'])
            self.assertFalse(workflow.proof_rounds.compiler_accepted(report['status']))
            self.assertEqual(basis_defect.previous_program(out / 'audit-b', self.root)[0], str(selected))
            candidate = proof_reuse.candidate(selected, selected / 'inputs/contract.json',
                                              ir.load(selected / 'inputs/plan.json'), 'T001')
            self.assertEqual(candidate['body'], bodies['T001'])
            status = case_status.project(source, workflow=out)
            self.assertEqual(status['gates']['lean_assembly'], report['status'])
            self.assertFalse(status['full_acceptance'])
            initial = out / 'audit-b'
            self.assertIn('SOURCE_FACING_ASSEMBLY_FAILED', ir.load(initial / 'mechanical.json')['errors'])
            failure = ir.load(initial / 'assembly-compiler.json')
            self.assertNotEqual(failure['exit_code'], 0)
            feedback = ir.load(directory / 'inputs/initial-feedback.json')
            self.assertEqual(feedback['input_kind'], 'assembly_inputs')
            self.assertEqual(feedback['diagnostic'], ir.compiler_feedback(failure, 4000))
            self.assertFalse(feedback['timed_out'])
            with self.assertRaises(ValueError):
                workflow.finish(out, machine=True)
            self.assertFalse((out / 'report.json').exists())
            mapping = ir.load(directory / 'inputs/mapping.json')
            mapping['proof_patches'] = {'T002': 'have h := h_T001.symm\nsimpa only [Nat.add_zero] using h'}
            result = audit_b_mapping.MappingContract(directory)(mapping)
            self.assertEqual(result['status'], 'AUDIT-B-MECHANICAL-PASSED')
            qualified_artifact(directory / 'stage', mapping)

        def review(directory, *args, **kwargs):
            qualified_artifact(directory / 'stage', reviewed)

        with patch.object(full_workflow.interface_review, 'run', side_effect=review), \
                patch.object(run_graph.pilot, 'Stage', side_effect=AssertionError('Do not redispatch proof authors')), \
                patch.object(ir, 'render', side_effect=broken_connection), \
                patch.object(ir, 'check', wraps=ir.check) as checks, \
                patch.object(audit_b_mapping, 'run', side_effect=repair) as connection:
            result = full_workflow.from_interface('closed-addition', source, seed.parent / 'author', out,
                concurrency.serial_budget(), lambda *a, **k: None, prior_run=prior)
        connection.assert_called_once()
        self.assertFalse(any(not c.kwargs.get('only') and not c.kwargs.get('types_only')
                             for c in checks.call_args_list))
        self.assertEqual(result['status'], 'WORKFLOW-PASSED')
        self.assertTrue((out / 'audit-b.initial-pending/assembly-compiler.json').is_file())
        self.assertEqual(case_status.project(source, workflow=out)['gates']['lean_assembly'], 'ASSEMBLY-PASSED')

    def test_actual_failed_graph_reaches_connection_repair_and_final_acceptance(self):
        out, prior = self.seed()
        frozen = workflow.bound(out)
        selected = out / 'proof-repairs/0002'
        render = ir.render

        def generated_failure(cpath, plan, proofs=None, only=None, types_only=False, *, body_locations=None):
            text = render(cpath, plan, proofs, only, types_only, body_locations=body_locations)
            if proofs and only is None and not types_only:
                # The standalone entry still runs and records a real failing fragment check.
                text += '\nexample : False := by trivial\n'
            return text

        with patch.object(ir, 'render', side_effect=generated_failure), \
                patch.object(run_graph.pilot, 'Stage', side_effect=AssertionError('Freshly recheck retained bodies; no model call')):
            result = run_graph.run(frozen['contract'], frozen['plan'], selected, max_concurrency=1,
                                   prior_run=prior, _frozen_types=frozen['types_check'])
        workflow.select_proof_run(out, selected)
        self.assertEqual(result['status'], 'GRAPH_ASSEMBLY_REPAIR_REQUIRED', result)
        self.assertTrue(all(job['status'] == 'LOCAL_PROOFS_CHECKED' for job in result['jobs']))
        self.assertTrue(all(job['verification']['exit_code'] == 0 for job in result['jobs']))
        self.assertEqual(ir.load(selected / 'graph/assembly/result.json'), result['assembly'])
        self.assertNotEqual(result['assembly']['exit_code'], 0)
        self.assertEqual(result['worker_calls'], 0)
        recorded_tools = ir.load(selected / 'configuration.json')['script_sha256']
        self.assertIn('proof_round_policy.py', recorded_tools)
        self.assertIn('proof_rounds.py', recorded_tools)
        self.assertIn(str(ir.ROOT / 'workflow/blocks/proof_rounds.py'),
                      {item['path'] for item in frozen['tools']})
        self.assertTrue((selected / 'proofs.json').is_file())
        self.assertEqual(workflow.proof_run(out), selected)
        original_report = (selected / 'report.json').read_bytes()
        with self.assertRaises((ValueError, OSError)):
            workflow.finish(out, machine=True)
        self.assertFalse((out / 'report.json').exists())

        workflow.prepare_audit(out)
        mapping_dir = self.root / 'connection-repair'
        audit_b_mapping.prepare(out, mapping_dir)
        validator = audit_b_mapping.MappingContract(mapping_dir)
        mapping = ir.load(mapping_dir / 'inputs/mapping.json')
        invalid = {**copy.deepcopy(mapping), 'proof_patches': {'T002': 'exact DefinitelyMissing'}}
        with self.assertRaisesRegex(ValueError, 'Candidate 1:'):
            validator(invalid)
        self.assertFalse((mapping_dir / 'accepted-mapping-path.json').exists())
        self.assertFalse((out / 'report.json').exists())
        fixed = {**copy.deepcopy(mapping), 'proof_patches': {
            'T002': 'have h := h_T001.symm\nsimpa only [Nat.add_zero] using h'}}
        self.assertEqual(validator(fixed)['status'], 'AUDIT-B-MECHANICAL-PASSED')
        qualified_artifact(mapping_dir / 'stage', fixed)
        audit_b_mapping.adopt(mapping_dir)

        native_file = out / 'audit-b/assembly-compiler.json'
        mechanical_file = out / 'audit-b/mechanical.json'
        old_native, old_mechanical = native_file.read_bytes(), mechanical_file.read_bytes()
        try:
            native = ir.load(native_file)
            native.update(timed_out=True, error_kind='LEAN_TIMEOUT')
            ir.write(native_file, native)
            mechanical = ir.load(mechanical_file)
            mechanical['artifacts']['assembly-compiler.json'] = ir.digest(native_file)
            ir.write(mechanical_file, mechanical)
            with self.assertRaises(ValueError):
                workflow.finish(out, machine=True)
            self.assertFalse((out / 'report.json').exists())
        finally:
            native_file.write_bytes(old_native)
            mechanical_file.write_bytes(old_mechanical)

        final = workflow.finish(out, machine=True)
        self.assertEqual(final['status'], 'WORKFLOW-PASSED')
        self.assertEqual((selected / 'report.json').read_bytes(), original_report)
        self.assertEqual(ir.load(selected / 'report.json')['status'], 'GRAPH_ASSEMBLY_REPAIR_REQUIRED')
        self.assertTrue((out / 'audit-b/Proof.lean').is_file())
        self.assertFalse(final['audit_b']['final_semantic_model_called'])

    def test_real_preparation_agrees_between_default_and_selected_repair_origins(self):
        out = frozen_case(self.root / 'case')
        selected = out / 'proof-run'
        report = ir.load(selected / 'report.json')
        report['status'] = 'GRAPH_ASSEMBLY_REPAIR_REQUIRED'
        ir.write(selected / 'report.json', report)
        original = (selected / 'report.json').read_bytes()
        self.assertEqual(workflow.prepare_audit(out)['status'], 'AUDIT-B-PREPARED')
        default_mapping = self.root / 'default-mapping'
        audit_b_mapping.prepare(out, default_mapping)
        workflow.select_proof_run(out, selected)
        explicit_mapping = self.root / 'selected-mapping'
        audit_b_mapping.prepare(out, explicit_mapping)
        for name in ('mapping.json', 'source-inventory.json', 'contract.json', 'plan.json',
                     'proofs.json', 'spec.json', 'nl0.json', 'source-outputs.json'):
            with self.subTest(name=name):
                self.assertEqual((default_mapping / 'inputs' / name).read_bytes(),
                                 (explicit_mapping / 'inputs' / name).read_bytes())
        status = case_status.project(out.parent / 'source', workflow=out)
        self.assertEqual(status['gates']['lean_assembly'], 'GRAPH_ASSEMBLY_REPAIR_REQUIRED')
        self.assertFalse(status['full_acceptance'])
        self.assertEqual((selected / 'report.json').read_bytes(), original)
        self.assertFalse((out / 'report.json').exists())

    def test_complete_status_alone_cannot_supply_a_missing_proof_to_real_preparation(self):
        out = frozen_case(self.root / 'case')
        selected = out / 'proof-run'
        report = ir.load(selected / 'report.json')
        report['status'] = 'GRAPH_ASSEMBLY_REPAIR_REQUIRED'
        ir.write(selected / 'report.json', report)
        bundle = ir.load(selected / 'proofs.json')
        del bundle['proofs']['T002']
        ir.write(selected / 'proofs.json', bundle)
        workflow.select_proof_run(out, selected)
        with self.assertRaises(ValueError):
            workflow.prepare_audit(out)
        self.assertFalse((out / 'report.json').exists())
        self.assertFalse((out / 'audit-b/mechanical.json').exists())


if __name__ == '__main__':
    unittest.main()
