"""Assembly recovery over real Lean inputs, with synthetic model decisions."""
import harness_support
import argparse
from contextlib import contextmanager, redirect_stderr
from io import StringIO
from pathlib import Path
import shutil
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from basis_fixtures import artifact, checked_context, dependency, TARGET
from controller_common import bind, manifest, write
from final_acceptance_fixtures import frozen_case, qualified_artifact
from test_b2lean import attach
import assembly_recovery as recovery
import audit_b_mapping as mapping
import b2lean
import basis
import case_outcomes
import case_runner
import concurrency
import delivery
import entrypoint
import execution_state
import fault_control
import frozen_graph
import full_workflow
import ir
import jobs
import local_helpers
import pilot_common
import run_graph
import shared_lemmas
import strategy_bank
import target_selection
import workflow


@contextmanager
def replace(path, value=None):
    original = path.read_bytes()
    try:
        if value is None:
            path.unlink()
        else:
            write(path,value)
        yield
    finally:
        path.write_bytes(original)


class AssemblyRecovery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.base = Path(temp.name).resolve()
        problem = cls.base/'proof.md'
        problem.write_bytes((harness_support.FIXTURES/'closed-addition/problem.txt').read_bytes())
        cls.old = jobs.prepare(problem,track='full',formalization='unconditional',profiles=harness_support.PROFILES,
            max_concurrency=1,target=target_selection.resolve(problem,requested=TARGET),output=cls.base/'prior')
        root = cls.root = Path(cls.old['root'])
        value = artifact(dependency(category=2,typ='∀ (A : Type u) (B : Type v), True',proof='intro A B; trivial'))
        value['lean_header'] += 'universe u v\n'
        context = checked_context(root/'2basis/0001',value,documents=root/'inputs')
        active = root/'active-inputs'
        write(active/basis.CONTEXT,context)
        manifest(active)
        write(root/'basis-selection.json',{'context':bind(active/basis.CONTEXT),'inputs':bind(active/'inputs.json')})

        def transform(payload):
            payload['header'] = value['lean_header']
            payload['premise_types']['E001'] = value['dependencies'][0]['lean']['type']
            payload['steps'][-1]['inputs'].append('E001')
            payload['endpoint_correspondence']['E001'] = {'mode':'direct','explanation':'Synthetic polymorphic proposition.'}

        out = cls.out = frozen_case(root/'nl0-to-lean/0001',prepare_source=lambda s:attach(s,context),
            transform_interface=transform,bodies={'T001':'exact h_H001.symm',
                'T002':'have h := h_E001 (ULift.{u} Unit) (ULift.{v} Unit)\ncases h\nsimpa only [Nat.add_zero] using h_T001.symm'})
        frozen = workflow.bound(out)
        authority = {k:v for k,v in frozen['authority'].items() if v is not None}
        write(root/'source-selection.json',authority)
        global_root = root/'nl0/global'
        shutil.copytree(Path(authority['graph']).parent,global_root)
        graph = ir.load(global_root/'nl0.json')
        graph['inferences'] = [{k:row[k] for k in frozen_graph.GLOBAL_FIELDS} for row in graph['inferences']]
        write(global_root/'nl0.json',graph)
        working = global_root/'working.json'
        write(working,{'version':'yui-working-graph-2','owner':frozen_graph.BASIS,
            'previous':None,'spec':bind(global_root/'spec.json'),'graph':bind(global_root/'nl0.json')})
        write(root/'global-selection.json',bind(working))

        # Feed bodies into the real proof scheduler. The retained round has actual graph rechecks.
        seed = (out/'proof-run').rename(cls.base/'seed')
        cp, plan = seed/'inputs/contract.json',ir.load(seed/'inputs/plan.json')
        body = 'exact h_H001.symm'
        checked = ir.check_auxiliary(cp,plan,'T001','b = a',body,out=cls.base/'helper')
        helper = local_helpers.append(cp,plan,'T001',[],'b = a',body,checked)
        bundle = ir.load(seed/'proofs.json')
        bundle['proofs']['T001'] = local_helpers.package(cp,plan,'T001','exact @yui_aux_0001 a b h_H001',[helper])
        second = bundle['proofs'].pop('T002')
        write(seed/'proofs.json',bundle)
        write(seed/'report.json',dict(status='GRAPH_UNFINISHED',contract_sha256=ir.digest(cp),
            plan_digest=shared_lemmas.hashed(plan),proofs=bundle['proofs'],
            jobs=[dict(step='T001',status='LOCAL_PROOFS_CHECKED',
                       verification=ir.check(cp,plan,bundle['proofs'],only='T001'))]))
        recorder = execution_state.Recorder(root,cls.old['case'],concurrency.resolve(1))
        budgets = concurrency.CaseBudgets(1,execution=recorder)
        def progress(case,phase,**artifacts):
            recorder.update(phase=phase,stage_artifacts=artifacts)
        def author(logs,cp,mode,timeout,plan,step,*args,**kwargs):
            assert step=='T002'
            def submit():
                assert ir.native_succeeded(ir.check(cp,plan,{step:second},only=step))
                accepted = {'proof':second}
                qualified_artifact(logs,accepted)
                row = dict(ir.load(logs/'result.json'),mode=mode,step=step,instruction_arm='yui',stage_log_path=str(logs))
                write(logs/'result.json',row)
                return row,accepted
            return SimpleNamespace(step=step,execute=submit)
        try:
            with execution_state.activate(recorder), patch.object(run_graph.pilot,'Stage',side_effect=author):
                report,cls.selected = full_workflow.prove_with_repair(cls.old['case'],frozen,out,out.parent/'author',
                    budgets.serial,budgets.proof,progress,prior_run=seed,reviewed_interface=Path(frozen['interface_review']))
                assert report['status'] == 'GRAPH_ASSEMBLY_PENDING', report.get('jobs')
                workflow.prepare_audit(out)
        finally:
            recorder.close('CANCELLED')
        state = ir.load(root/'execution-status.json')
        state['controller'].update(pid=99999991,pgid=99999991,started='synthetic exited')
        write(root/'execution-status.json',state)
        write(root/'case-result.json',{'job':bind(root/'job.json'),'result':{'status':'CANCELLED',
              'usage':{'status':'PARTIAL','confirmed_tokens':1234}}})

    def setUp(self):
        guard = patch.object(fault_control.Gate,'pause',side_effect=lambda error,**kw:self.fail(str(error)))
        guard.start()
        self.addCleanup(guard.stop)

    def test_selected_round_to_delivery_and_read_only_origin(self):
        def evidence():
            return {p:ir.digest(p) for p in self.root.rglob('*') if p.is_file()}
        before = evidence()
        parser = argparse.ArgumentParser()
        entrypoint.parsers(parser.add_subparsers(dest='command'))
        args = ['resume',str(self.root),'--repair-assembly','--prepare-only']
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            parser.parse_args(args+['--repair-basis-closure'])
        prepared = entrypoint.dispatch(parser.parse_args(args))
        self.assertEqual(prepared['status'],'PREPARED_NOT_STARTED')
        root = Path(prepared['runs'][0])
        job = ir.load(root/'job.json')
        self.assertEqual(job['resume']['prior_proof_run'],str(self.selected))
        self.assertFalse((root/'execution-status.json').exists())
        with patch.object(full_workflow,'prove_with_repair',side_effect=AssertionError), \
                patch.object(case_runner,'translation_work',side_effect=AssertionError), \
                patch.object(basis,'run',side_effect=AssertionError), \
                patch.object(mapping,'run',side_effect=AssertionError), \
                patch.object(pilot_common,'_run_lean',wraps=pilot_common._run_lean) as native:
            result = case_runner.execute(job)
        self.assertEqual(result['status'],'WORKFLOW-PASSED')
        self.assertTrue(result['completion']['acceptance_target_satisfied'])
        files = [call.args[0].name for call in native.call_args_list]
        self.assertEqual(sum(name.startswith('YuiProof') for name in files),1)
        self.assertIn('Audit.lean',files)
        out = root/'nl0-to-lean/0001/workflow'
        self.assertEqual(ir.load(root/'audit-b/0001.json')['review'],bind(out/'audit-b/machine-acceptance.json'))
        checks = ir.load(out/'audit-b/mechanical.json')['local_checks']
        self.assertEqual({k for k,v in checks.items() if v.get('native_reused')},{'T001','T002'})
        self.assertEqual(ir.digest(out/'proof-run/proofs.json'),ir.digest(self.selected/'proofs.json'))
        self.assertEqual(result['recovery']['prior_observed_usage']['confirmed_tokens'],1234)
        b2lean.validate_receipt(root/'b2lean')
        self.assertEqual(delivery.verify(root/'delivery')['scope'],'UNCONDITIONAL_LEAN')
        self.assertTrue(case_outcomes.terminal(root,result))
        with replace(root/'delivery-finalization.json'):
            self.assertFalse(case_outcomes.terminal(root,result))
        with self.assertRaisesRegex(ValueError,'original workflow'):
            recovery.prepare(root)
        self.assertEqual(evidence(),before)

    def test_connection_repair_rechecks_changed_helper_only(self):
        from test_postprocessing import export_timeout
        state = self.root/'execution-status.json'
        stopped = dict(ir.load(state),phase='PROOF_CONNECTION_REPAIR',
                       stage_artifacts={'directory':str(self.out.parent/'assembly')})
        actual = pilot_common._run_lean
        exports = []
        def trace(file,work,**options):
            if file.name.startswith('YuiProof'):
                exports.append((file.name,options['timeout']))
                if len(exports)==1:
                    return export_timeout(options['timeout'])
            return actual(file,work,**options)

        def repair(directory,*args,**kwargs):
            stage = mapping.AssemblyStage(directory/'stage',mapping.PROMPT,phase='audit-b-assembly',library=False,
                                          validator=mapping.MappingContract(directory))
            self.addCleanup(stage.release_resources,'USER_CANCELLED')
            cards = stage.dispatch('consult_strategy',{'bank':'lean','ids':['ST020']})
            self.assertEqual(cards['cards'][0]['id'],'ST020')
            self.assertEqual(stage.strategy_banks['lean']['path'],str(root/'strategy-reference/lean'))
            timings = stage.dispatch('read_assembly_feedback',dict(kind='local_timings',candidate=0,start=1,end=10))
            self.assertIn('T001 yui_aux_0001',timings['text'])
            edit = dict(step='T001',helper='yui_aux_0001',proof='exact (h_H001.symm)')
            probe = stage.dispatch('probe_assembly',dict(candidate=0,step='T001',helper=edit['helper'],trial_body=edit['proof']))
            self.assertTrue(probe.get('probe_compiled'),probe)
            self.assertFalse(probe['stage_complete'])
            self.assertIsNone(stage.accepted)
            value = dict(ir.load(directory/'inputs/mapping.json'),helper_patches=[edit])
            submitted = stage.dispatch('submit_draft',dict(artifact=value,timeout_seconds=300))
            self.assertTrue(submitted['stage_complete'],submitted)
            qualified_artifact(directory/'stage',stage.accepted)

        with replace(state,stopped):
            job = recovery.prepare(self.root)
            root = Path(job['root'])
            self.assertEqual(job['optional_strategy_reference'],self.old['optional_strategy_reference'])
            with patch.object(strategy_bank,'HERE',root/'runtime/nl02lean'), \
                    patch.object(pilot_common,'_run_lean',side_effect=trace),patch.object(mapping,'run',side_effect=repair):
                result = case_runner.execute(job)
        self.assertTrue(result['completion']['acceptance_target_satisfied'])
        self.assertEqual(len(exports),2)
        self.assertNotEqual(exports[0][0],exports[1][0])
        self.assertEqual(exports[1][1],300)
        out = root/'nl0-to-lean/0001/workflow'
        initial = ir.load(out/'audit-b.initial-pending/mechanical.json')['local_checks']
        final = ir.load(out/'audit-b/mechanical.json')['local_checks']
        self.assertTrue(all(c['native_reused'] for c in initial.values()))
        self.assertTrue(final['T002']['native_reused'])
        self.assertFalse(final['T001'].get('native_reused'))
        self.assertNotEqual(final['T001']['lean_sha256'],initial['T001']['lean_sha256'])
        self.assertEqual(ir.digest(out/'proof-run/proofs.json'),ir.digest(self.selected/'proofs.json'))
        self.assertEqual(set(ir.load(out/'assembly-proof-patches.json')['patches']),{'T001'})
        b2lean.validate_receipt(root/'b2lean')
        delivery.verify(root/'delivery')

    def test_corrupt_prior_bank_never_substitutes_the_installation(self):
        for name in ('index.json','cards/ST020.json'):
            with self.subTest(name=name), replace(self.root/'strategy-reference/lean'/name,{}):
                job = recovery.prepare(self.root)
                root = Path(job['root'])
                with patch.object(strategy_bank,'HERE',root/'runtime/nl02lean'):
                    bindings = strategy_bank.reference_bindings(('lean',),root/'unused')
                    author = SimpleNamespace(mode='audit-b-assembly',instruction_arm='yui',
                                             connection_author=True,strategy_banks=bindings)
                    reply = strategy_bank.consult(author,{'bank':'lean','ids':['ST020']})
                self.assertEqual(reply['status'],'unavailable')
                self.assertTrue(reply['reason'])

    def test_missing_incompatible_and_changed_cache(self):
        job = recovery.prepare(self.root)
        root = Path(job['root'])
        report = ir.load(self.selected/'report.json')
        refs = {j['step']:j['verification']['reused_native'] for j in report['jobs']}
        native = Path(refs['T001']['path'])
        receipt = native.parent.parent/'receipt.json'
        for path in (native,receipt):
            with self.subTest(path=path), replace(path,{}), self.assertRaisesRegex(ValueError,'Changed prior native'):
                recovery._seed_cache(self.root,root,report)
        # One absent receipt, one genuine receipt under a different pilot digest.
        with replace(receipt):
            recovery._seed_cache(self.root,root,report)
        self.assertFalse((root/'native-local-checks'/receipt.parent.name).exists())
        recorder = execution_state.Recorder(root,job['case'],concurrency.resolve(1))
        cp = self.selected/'inputs/contract.json'
        plan = ir.load(self.selected/'inputs/plan.json')
        def check(step):
            return ir.check(cp,plan,{step:report['proofs'][step]},only=step)
        try:
            with execution_state.activate(recorder), patch.object(ir,'run_lean',wraps=ir.run_lean) as launches:
                self.assertTrue(check('T002')['native_reused'])
                self.assertFalse(check('T001').get('native_reused'))
                with patch.object(pilot_common,'__file__',__file__):
                    self.assertFalse(check('T002').get('native_reused'))
                    self.assertTrue(check('T002')['native_reused'])
                self.assertEqual(launches.call_count,2)
        finally:
            recorder.close('CANCELLED')

    def test_unsafe_or_incomplete_checkpoint_is_rejected(self):
        selection = self.out/'proof-selection.json'
        state = self.root/'execution-status.json'
        config = self.selected/'configuration.json'
        for path,value in ((selection,None),(self.selected/'proofs.json',{}),
                (self.selected/'workers/T002/accepted.json',{'proof':'skip'}),
                (config,dict(ir.load(config),arm='direct')),
                (state,dict(ir.load(state),phase='proof')),
                (state,dict(ir.load(state),cancellation={'cleanup':'UNKNOWN'})),
                (state,dict(ir.load(state),result={'status':'PAUSED_ERROR'})),
                (state,dict(ir.load(state),controller={'state':'RUNNING'}))):
            with self.subTest(path=path), replace(path,value), self.assertRaises(ValueError):
                recovery.qualify(self.root)
        for exits,terminal in ((False,True),(True,False)):
            with self.subTest(exits=exits), patch.object(recovery.owner_observation,'snapshot',
                    return_value=dict(all_process_exits_verified=exits,all_terminal=terminal)), self.assertRaises(ValueError):
                recovery.qualify(self.root)
        job = recovery.prepare(self.root)
        with replace(self.selected/'report.json',{}), self.assertRaises(ValueError):
            jobs.validate(job)
        for change in ({'authority_bindings':[]},{'root':str(self.root)},{'time_budget_seconds':120}):
            with self.subTest(change=list(change)), self.assertRaises(ValueError):
                recovery.validate_descriptor(dict(job,**change))

    def test_pending_or_repair_records_are_never_completed_proofs(self):
        path = self.selected/'report.json'
        history = self.out/'proof-repair-history.json'
        frozen = workflow.bound(self.out)
        for mutation in ('pending','request','diagnosis','failed','missing','unqualified'):
            report = ir.load(path)
            task = report['jobs'][0]
            if mutation=='pending':
                task['status'] = 'CHECK_PENDING'
            elif mutation=='request':
                task['worker']['stage'] = dict(status='REPAIR_REQUESTED',execution_health='FAULT',
                    record_context_qualified=True,submitted_record_qualified=False)
            elif mutation=='diagnosis':
                report['repair_requests'][task['step']] = {'diagnosis':{'route':'INTERFACE_REPAIR_REQUIRED'}}
            elif mutation=='failed':
                task['verification']['timed_out'] = True
            elif mutation=='missing':
                report['jobs'].pop()
            else:
                task['model_worker_called'] = True
                task['worker']['stage'] = dict(status='ACCEPTED',instruction_arm='yui',execution_fault=True)
            with self.subTest(mutation=mutation), replace(path,report), self.assertRaises(ValueError):
                recovery._local_checks(self.selected,frozen)
        prior = self.base/'previous-diagnosis.json'
        write(prior,{'proof_run':str(self.base/'seed'),'diagnoses':{'T001':{'route':'LOCAL_PROOF_REPAIR'}}})
        with replace(history,dict(ir.load(history),diagnoses=[bind(prior)])):
            recovery.qualify(self.root)
        write(prior,{'proof_run':str(self.selected),'diagnoses':{'T001':{'route':'SOURCE_REVIEW_REQUIRED'}}})
        with replace(history,dict(ir.load(history),diagnoses=[bind(prior)])), self.assertRaisesRegex(ValueError,'diagnosis'):
            recovery.qualify(self.root)

    def test_historical_protocol_and_required_tool_pins_cannot_be_migrated(self):
        path = self.root/'job.json'
        with replace(path,dict(self.old,resume={'mode':'native-proof-mac'})), self.assertRaisesRegex(ValueError,'original workflow'):
            recovery.qualify(self.root)
        # Simulate a different active renderer without editing any runtime files.
        with patch.object(ir,'__file__',__file__), self.assertRaisesRegex(ValueError,'type check'):
            recovery.qualify(self.root)
        import helper_modules
        with patch.object(helper_modules,'__file__',__file__), self.assertRaisesRegex(ValueError,'helper receipt'):
            recovery.qualify(self.root)

    def test_failed_closure_or_cancelled_publication_never_completes(self):
        import basis_native
        for failure in ('closure','publication'):
            job = recovery.prepare(self.root)
            root = Path(job['root'])
            interrupt = (patch.object(basis_native,'check',return_value={'passed':False,'errors':['rejected']})
                         if failure=='closure' else patch.object(delivery,'publish',side_effect=OSError('publication failed')))
            with self.subTest(failure=failure), interrupt as attempt, \
                    patch.object(fault_control.Gate,'pause',side_effect=execution_state.Cancelled('fixture stop')):
                result = case_runner.execute(job)
                attempt.assert_called_once()
                self.assertEqual(result['status'],'CANCELLED')
                self.assertFalse(result['completion']['workflow_completed'])
                self.assertFalse(result['completion']['acceptance_target_satisfied'])
                self.assertFalse((root/'delivery-finalization.json').exists())
                if failure=='closure':
                    self.assertEqual(result['retained_error']['status'],'BASIS_FINAL_CLOSURE_FAILED')
                    self.assertFalse((root/'b2lean/report.json').exists())
                else:
                    b2lean.validate_receipt(root/'b2lean')
                    self.assertFalse(ir.load(root/'pending-delivery.json')['workflow_completed'])
                with self.assertRaisesRegex(ValueError,'original workflow'):
                    recovery.prepare(root)
