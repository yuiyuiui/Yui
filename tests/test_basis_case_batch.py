"""Actual case children, native loopback clients and real Lean, with scripted judgments only."""
import harness_support
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from basis_fixtures import TARGET
import execution_state
import fault_control
import ir
import jobs
import project_config
import queue_controller
import target_selection


class BasisCaseBatchTests(unittest.TestCase):
    def test_native_source_handoff_reaches_real_public_export_and_safe_cleanup(self):
        import cleanup
        import delivery
        import b2lean
        import json
        with tempfile.TemporaryDirectory() as raw:
            program=('import sys,json;from pathlib import Path;sys.path.insert(0,'+repr(str(harness_support.TESTS))+');'
                     'from test_basis_case_batch import BasisCaseBatchTests;'
                     '[(run,result)]=BasisCaseBatchTests().batch(Path(sys.argv[1]),["native-source"]);'
                     '(Path(sys.argv[1])/"terminal.json").write_text(json.dumps({"run":str(run),"result":result}))')
            completed=subprocess.run([sys.executable,'-B','-c',program,raw],capture_output=True,text=True,timeout=240)
            self.assertEqual(completed.returncode,0,completed.stdout+completed.stderr)
            terminal=ir.load(Path(raw)/'terminal.json');run=Path(terminal['run']);result=terminal['result']
            self.assertEqual(result['status'],'WORKFLOW-PASSED',result)
            self.assertEqual(result['closure']['remaining_premises'],['H001'])
            graph=ir.load(run/'delivery/nl0/global.json')['graph']
            native=next(p for p in graph['propositions'] if p['id']=='M001')
            self.assertEqual(native['source']['declaration'],'Nat.div_right_comm')
            b2lean.validate_receipt(run/'b2lean')
            self.assertFalse(list((run/'nl0-to-lean/0001/workflow/audit-b/native-workspaces').glob('resources/workspace-*')))
            cleaned=cleanup.clean(outputs=[run],apply=True,grace=0)
            self.assertEqual(cleaned['status'],'CLEANED',cleaned)
            self.assertEqual(cleaned['residual_pids'],[])
            self.assertEqual({p.name for p in run.iterdir()},{'delivery'})
            delivery.verify(run/'delivery')

    def batch(self, root, modes, prepared=None):
        selected=list(prepared or []);children=[]
        for index, mode in enumerate(modes if prepared is None else []):
            problem=root/f'case-{index}-{mode}'/'proof.md'
            problem.parent.mkdir();problem.write_text(TARGET)
            selected.append(jobs.prepare(problem,track='full',formalization='unconditional',
                profiles=harness_support.PROFILES,max_concurrency=1,time_budget_seconds=240,
                stop_after='nl0' if mode=='evidence-repair' else None,
                policy='first-pass' if mode in ('first-pass','first-pass-edge') else 'normal',
                target=target_selection.resolve(problem,requested=TARGET)))
        routes={j['root']:mode for j,mode in zip(selected,modes)}
        def launch(job,out):
            with (out/'control.log').open('w') as log:
                child=subprocess.Popen([sys.executable,'-B',str(harness_support.TESTS/'tooling/basis_path_control.py'),
                    str(job),routes[str(out)]],stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
            children.append((child,execution_state.capture_process(child,private_group=True)))
            return child
        class UnexpectedPause(BaseException):pass
        def unexpected(gate,error,**kw):
            raise UnexpectedPause(f"{error}\n{(gate.root/'control.log').read_text()[-4000:]}")
        try:
            with patch.object(queue_controller,'launch_case',launch), patch.object(fault_control.Gate,'pause',unexpected):
                try: results=queue_controller.serve(selected,case_concurrency=1)
                except UnexpectedPause as error:self.fail(str(error))
            for (child,_),job in zip(children,selected):
                if child.returncode==2:self.fail('Fixture failure: '+(Path(job['root'])/'control.log').read_text()[:6000])
            self.assertEqual(len(children),len(selected))
            return [(Path(j['root']),results[j['id']]) for j in selected]
        finally:
            for child, owner in children:
                if child.poll() is None:execution_state.terminate_owned(child,owner)
                child.wait(timeout=10)

    def test_class4_stop_releases_the_batch_slot_and_preserves_the_decision(self):
        with tempfile.TemporaryDirectory() as raw:
            import case_outcomes
            from controller_common import bind,write
            cases=self.batch(Path(raw),['stop','stop'])
            for run,result in cases:
                self.assertEqual(result['status'],'STOPPED_BY_USER')
                self.assertFalse(result['completion']['acceptance_target_satisfied'])
                self.assertFalse((run/'nl0').exists())
                self.assertTrue(ir.load(run/'batch-result.json')['children_exited'])
                self.assertFalse((run/'logs/batch-errors/error-state.json').exists())
                self.assertTrue(case_outcomes.terminal(run,result))
                event=ir.load(result['user_decision']['path'])
                self.assertEqual(event['checkpoint']['semantic_review'],bind(run/'2basis/0001/review/report.json'))
                self.assertEqual([r['port'] for r in event['error']['reviewed_premises']],['E001'])
                self.assertEqual(ir.load(run/'delivery/run.json')['unresolved_foundations'],['B001'])
                self.assertEqual(ir.load(run/'delivery/nl0/basis-decision.json')['unresolved'][0]['port'],'E001')
                self.assertFalse(case_outcomes.terminal(run,{'status':'STOPPED_BY_USER'}))
            (first,outcome),(other,_)=cases
            self.assertFalse(case_outcomes.terminal(other,outcome))
            path=Path(outcome['user_decision']['path'])
            saved=ir.load(path);changed={**saved,'incident':'0'*32}
            write(path,changed)
            self.assertFalse(case_outcomes.terminal(first,{**outcome,'user_decision':bind(path)}))
            write(path,saved)
            control=path.parent.parent/'error-control'/path.name
            write(control,{**ir.load(control),'action':'continue'})
            self.assertFalse(case_outcomes.terminal(first,outcome))

    def test_external_dependency_repair_continues_past_three_failures(self):
        import case_outcomes
        from controller_common import write
        import json
        import test_imported_lean
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw).resolve()
            fixture=test_imported_lean.ImportedLeanTests();fixture.root=root
            remote,repository,revision=fixture.git_source('budget-source',{
                'Budget/Blocked.lean':'import Dep.Base\nexample : True := by exact missingOriginal\n',
                'Dep/Base.lean':'import Init\ntheorem externalSupport : True := trivial\n',
            })
            write(root/'dependency-fixture.json',{'remote':remote,'checkout':str(repository),'revision':revision})
            healthy=root/'healthy.lean';healthy.write_text('import Init\ntheorem independentFoundation : True := trivial\n')
            selected=[]
            for label in ('affected','independent'):
                problem=root/(label+'.md');problem.write_text(TARGET)
                selected.append(jobs.prepare(problem,track='full',formalization='unconditional',output=root/label,
                    profiles=harness_support.PROFILES,max_concurrency=1,time_budget_seconds=420,
                    target=target_selection.resolve(problem,requested=TARGET),materials=[healthy]))
            (run,result),(other,independent)=self.batch(root,['dependency-repair','stop'],selected)
            self.assertEqual(result['status'],'WORKFLOW-PASSED',result)
            self.assertTrue(case_outcomes.terminal(run,result),result)
            self.assertFalse(case_outcomes.terminal(other,result))
            stage=run/'2basis/0001/stage'
            calls=[row['result'] for row in map(json.loads,(stage/'tools.jsonl').read_text().splitlines())
                   if row['tool']=='check_imported_lean']
            self.assertEqual(calls[1]['public_library']['missing_module'],'Dep.Base')
            self.assertEqual(calls[3]['status'],'PUBLIC_LEAN_BUILD_FAILED')
            self.assertIn('missingOriginal',calls[3]['diagnostics']['current'])
            failures=[row for row in calls[4:] if row['status']=='PUBLIC_LEAN_BUILD_FAILED']
            self.assertEqual(len(failures),5)
            self.assertEqual(failures[0]['public_library']['receipt'],failures[1]['public_library']['receipt'])
            self.assertTrue(failures[1]['current_cache_reused'])
            self.assertEqual(sum(row['current_cache_reused'] for row in failures),1)
            self.assertEqual(calls[-1]['import'],'import Budget.Blocked')
            self.assertTrue(any(entry['library']['name'].startswith('YuiImported')
                                for entry in ir.load(run/'imported-lean/index.json')['entries']))
            self.assertEqual(independent['status'],'STOPPED_BY_USER')
            self.assertTrue(ir.load(run/'batch-result.json')['children_exited'])
            self.assertFalse(fault_control.pending(run))

    def test_review_repair_and_all_positive_routes_reach_the_final_export(self):
        for mode in ('continue','accept-conditional','mismatch'):
            with self.subTest(mode=mode),tempfile.TemporaryDirectory() as raw:
                [(run,result)]=self.batch(Path(raw),[mode])
                conditional=mode=='accept-conditional'
                self.assertEqual(result['status'],'WORKFLOW-CONDITIONAL' if conditional else 'WORKFLOW-PASSED')
                self.assertEqual(result['completion']['acceptance_target_satisfied'],not conditional)
                self.assertEqual(result['closure']['remaining_premises'],['E001','H001'] if conditional else ['H001'])
                import b2lean
                b2lean.validate_receipt(run/'b2lean')
                authors=sorted((run/'2basis').glob('*/stage/result.json'))
                reviewers=sorted((run/'2basis').glob('*/review/stage/result.json'))
                self.assertEqual(len(authors),2 if mode in {'continue','mismatch'} else 1)
                self.assertEqual(len(reviewers),len(authors))
                author_ids={ir.load(p)['native_thread_id'] for p in authors}
                reviewer_ids={ir.load(p)['native_thread_id'] for p in reviewers}
                self.assertEqual(len(author_ids),1)
                self.assertEqual(len(reviewer_ids),1)
                self.assertTrue(author_ids.isdisjoint(reviewer_ids))
                self.assertTrue(ir.load(run/'batch-result.json')['children_exited'])

    def test_prepared_and_internal_universe_calls_reach_the_actual_unconditional_export(self):
        with tempfile.TemporaryDirectory() as raw:
            [(root,result)]=self.batch(Path(raw),['universe-use'])
            self.assertEqual(result['status'],'WORKFLOW-PASSED',result)
            self.assertEqual(result['closure']['remaining_premises'],['H001'])
            proof=(root/'b2lean/Proof.lean').read_text()
            self.assertIn('(@YuiBasis.B001.{u})',proof)
            self.assertIn('@__connected_T003.{0}',proof)
            import b2lean
            b2lean.validate_receipt(root/'b2lean')

    def test_repaired_source_reaches_its_independent_reviewer_and_nl0(self):
        import json
        import basis_review
        with tempfile.TemporaryDirectory() as raw:
            [(root,result)]=self.batch(Path(raw),['evidence-repair'])
            self.assertEqual(result['status'],'CANCELLED',result)
            stage=root/'2basis/0001/stage'
            events=[json.loads(line) for line in (stage/'tools.jsonl').read_text().splitlines()]
            self.assertIn('misspelled.pdf',next(e['result'] for e in events if e['tool']=='prepare_basis_graph')['error'])
            self.assertTrue(next(e['result'] for e in events if e['tool']=='submit_draft')['stage_complete'])
            review=stage.parent/'review'
            self.assertNotEqual(ir.load(stage/'result.json')['native_thread_id'],
                                ir.load(review/'stage/result.json')['native_thread_id'])
            self.assertFalse((root/'2basis/0002').exists())
            packet=ir.load(review/'inputs'/basis_review.PACKET)
            self.assertEqual(packet['items']['B001']['documents'],['problem.md'])
            checkpoint=ir.load(root/'stage-checkpoint.json')
            self.assertEqual(checkpoint['stage'],'nl0')
            graph=ir.load(ir.load(checkpoint['artifact']['path'])['graph'])
            self.assertIn('E001',next(r for r in graph['inferences'] if r['output']=='P')['inputs'])
            self.assertFalse((root/'nl0-to-lean').exists())
            self.assertTrue(ir.load(root/'batch-result.json')['children_exited'])

    def test_audit_a_returns_intermediate_statement_to_nl0_without_repeating_basis(self):
        with tempfile.TemporaryDirectory() as raw:
            [(root,result)]=self.batch(Path(raw),['global-revision'])
            self.assertEqual(result['status'],'WORKFLOW-PASSED')
            self.assertEqual(len(list(root.glob('2basis/*/stage/accepted.json'))),1)
            self.assertEqual(len(list(root.glob('global-graphs/*/stage/accepted.json'))),2)
            first=ir.load(root/'active-inputs/global-nl0.json')
            steps=[r['node'] for r in ir.load(root/'protocol/work/state.json')['trace']]
            self.assertEqual(steps.count('nl0-local/revise-audit-graph'),1)
            final=ir.load(root/'delivery/nl0/global.json')['graph']
            statement=lambda g:next(p['statement'] for p in g['propositions'] if p['id']=='N001')
            self.assertEqual(statement(first),'Both numbers vanish.')
            self.assertEqual(statement(final),'b=a.')
            self.assertTrue(ir.load(root/'delivery/run.json')['audit_a'])

    def test_local_author_can_repair_a_missing_edge_before_first_audit(self):
        with tempfile.TemporaryDirectory() as raw:
            [(root,result)]=self.batch(Path(raw),['local-edge'])
            self.assertEqual(result['status'],'WORKFLOW-PASSED')
            steps=[r['node'] for r in ir.load(root/'protocol/work/state.json')['trace']]
            self.assertLess(steps.index('nl0-local/revise-graph'),steps.index('nl0-local/audit'))
            self.assertEqual(steps.count('basis/reduce'),1)
            self.assertEqual(steps.count('nl0-local/detail'),2)
            before=ir.load(root/'active-inputs/global-nl0.json')
            after=ir.load(root/'delivery/nl0/global.json')['graph']
            inputs=lambda g:next(r['inputs'] for r in g['inferences'] if r['id']=='R002')
            self.assertNotIn('H001',inputs(before))
            self.assertIn('H001',inputs(after))
            self.assertEqual(result['closure']['remaining_premises'],['H001'])
            import b2lean
            b2lean.validate_receipt(root/'b2lean')

    def test_relabel_approved_theorem_through_local_repair_lean_discharge_and_delivery(self):
        import b2lean
        for mode in ('relabel-closed','relabel-residual'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as raw:
                [(root,result)]=self.batch(Path(raw),[mode])
                residual=mode=='relabel-residual'
                self.assertEqual(result['status'],'WORKFLOW-CONDITIONAL' if residual else 'WORKFLOW-PASSED')
                frozen=ir.load(root/'active-inputs/basis-registry.json')['dependencies'][0]
                self.assertEqual(frozen['port'],'E001')
                delivered=ir.load(root/'delivery/nl0/global.json')['graph']
                self.assertEqual(delivered['foundation_ports']['labels'],{'B001':'E014'})
                self.assertIn('E014',delivered['inferences'][-1]['inputs'])
                self.assertNotIn('E001',delivered['inferences'][-1]['inputs'])
                self.assertEqual(result['closure']['residual_class4'],['B001'] if residual else [])
                self.assertEqual(result['closure']['remaining_premises'],['E014','H001'] if residual else ['H001'])
                b2lean.validate_receipt(root/'b2lean')

    def test_first_pass_does_not_request_new_graphs(self):
        with tempfile.TemporaryDirectory() as raw:
            [(root,result)]=self.batch(Path(raw),['first-pass-edge'])
            self.assertEqual(result['retained_error']['status'],'NL0_GRAPH_REVISION_REQUIRED')
            self.assertEqual(ir.load(root/'logs/controller-errors/error-state.json')['fault']['category'],'workflow_blocked')
            self.assertFalse((root/'global-graphs/0002').exists())
            self.assertFalse((root/'audit-a').exists())
            self.assertFalse((root/'nl0-to-lean').exists())

    def test_clarified_basis_gap_finishes_in_same_turn_and_runs_independent_audit(self):
        import delivery
        from controller_common import bind, verify_bindings
        with tempfile.TemporaryDirectory() as raw:
            [(root,result)]=self.batch(Path(raw),['gap-continue'])
            self.assertEqual(result['status'],'WORKFLOW-PASSED',result)
            stage=root/'2basis/0001/stage'
            [receipt]=list((stage/'gap-decision/error-incidents').glob('*.json'))
            event=ir.load(receipt)
            self.assertEqual(event['error']['report']['status'],'SUSPECTED_GAP')
            self.assertEqual(event['checkpoint']['drafts'],[bind(root/'2basis/0001/candidates/0001/basis.json')])
            verify_bindings([event['control']['clarification']])
            tools=list(map(json.loads,(stage/'tools.jsonl').read_text().splitlines()))
            gap=next(row['result'] for row in tools if row['tool']=='report_obstacle')
            self.assertFalse(gap['stage_complete']);self.assertFalse(gap['mathematical_acceptance'])
            self.assertEqual(gap['decision_receipt'],bind(receipt))
            events=[row['params'] for row in map(json.loads,(stage/'events.jsonl').read_text().splitlines())
                    if row.get('method')=='item/tool/call']
            submitted=next(row for row in events if row['tool']=='submit_draft')
            self.assertEqual(submitted['turnId'],event['checkpoint']['native_call']['turn_id'])
            self.assertEqual(submitted['threadId'],event['checkpoint']['native_call']['thread_id'])
            self.assertTrue((root/'delivery/nl0/audit-a.json').is_file())
            self.assertEqual(delivery.verify(root/'delivery')['scope'],'UNCONDITIONAL_LEAN')

    def test_multistep_graph_goes_directly_from_audit_to_translation_by_default(self):
        with tempfile.TemporaryDirectory() as raw:
            base=Path(raw).resolve();problem=base/'proof.md';problem.write_text(TARGET)
            job=jobs.prepare(problem,track='full',profiles=harness_support.PROFILES,output=base/'run',
                             max_concurrency=1,time_budget_seconds=180)
            # Changing the project after preparation must not change this run.
            config=ir.load(base/project_config.PROJECT_FILE)
            config['lean']['refine_audited_graph']=True
            ir.write(base/project_config.PROJECT_FILE,config)
            [(root,result)]=self.batch(base,['direct-refinement'],[job])
            self.assertEqual(result['status'],'WORKFLOW-PASSED',result)
            self.assertFalse(list((root/'nl0').glob('refine-*')))
            self.assertFalse(list((root/'handoffs').glob('audited-coarse-*')))
            selection=ir.load(root/'global-selection.json')
            outline=ir.load(ir.load(selection['path'])['outline']['path'])
            self.assertEqual(len(outline['inferences']['R002']['steps']),2)
            receipt=ir.load(root/'handoffs/audited-nl0.json')
            self.assertEqual(receipt['global'],selection)
            authority={k:v['path'] for k,v in receipt['files'].items()}
            self.assertEqual(set(ir.load(authority['audit_a'])['inference_reviews']),{'R001','R002'})
            interface=root/'nl0-to-lean/0001/interface'
            self.assertEqual(ir.load(interface/'authority.json')['source_authority'],authority)
            self.assertEqual(set(ir.load(interface/'inputs/source-map.json')['direct_boundaries']),{'R001','R002'})

    def test_refinement_gap_resumes_the_original_turn_and_requires_audit_of_the_cut(self):
        from controller_common import bind
        import source_preparation
        with tempfile.TemporaryDirectory() as raw:
            base=Path(raw).resolve();problem=base/'proof.md';problem.write_text(TARGET)
            config=ir.load(project_config.template())
            config['lean']['refine_audited_graph']=True
            job=jobs.prepare(problem,track='full',profiles=harness_support.PROFILES,output=base/'run',
                             max_concurrency=1,time_budget_seconds=150,stop_after='nl0',configuration=config)
            [(root,result)]=self.batch(base,['direct-refinement+refinement-gap'],[job])
            self.assertEqual(result['status'],'CANCELLED',result)  # Fixture stops at the audited NL0 checkpoint.
            [stage]=(root/'nl0').glob('refine-*/stage')
            [path]=(stage/'gap-decision/error-incidents').glob('*.json')
            event=ir.load(path)
            self.assertEqual(event['state'],'USER_DECIDED')
            self.assertEqual(event['control']['action'],'continue')
            self.assertIn(bind(stage/'case/candidate-0001.json'),event['checkpoint']['drafts'])
            calls=[row['params'] for row in map(json.loads,(stage/'events.jsonl').read_text().splitlines())
                   if row.get('method')=='item/tool/call']
            submitted=next(row for row in calls if row['tool']=='submit_draft')
            self.assertEqual(submitted['turnId'],event['checkpoint']['native_call']['turn_id'])
            self.assertEqual(submitted['threadId'],event['checkpoint']['native_call']['thread_id'])
            checkpoint=ir.load(root/'stage-checkpoint.json')
            authority={k:b['path'] for k,b in ir.load(root/'handoffs/audited-nl0.json')['files'].items()}
            self.assertEqual(ir.load(checkpoint['artifact']['path']),authority)
            coarse=ir.load(root/'handoffs/audited-coarse-0001.json')['files']
            self.assertNotEqual(coarse['graph'],bind(authority['graph']))
            self.assertNotIn('R003',ir.load(coarse['audit_a']['path'])['inference_reviews'])
            self.assertEqual(ir.load(authority['audit_a'])['inference_reviews']['R003']['verdict'],'PASS')
            self.assertTrue(source_preparation.read_source(**authority)[0][0]['current_standard_receipt_valid'])

    def test_substantive_local_gap_requires_source_chain_and_stops_with_receipt(self):
        from controller_common import bind, verify_bindings
        with tempfile.TemporaryDirectory() as raw:
            [(root,result)]=self.batch(Path(raw),['local-gap'])
            self.assertEqual(result['status'],'CANCELLED')
            self.assertEqual(result['task_outcome'],'USER_STOPPED_ON_GAP_REPORT')
            self.assertEqual(result['stop_reason'],result['task_outcome'])
            stage=root/'nl0/local/stage'
            [receipt]=list((stage/'gap-decision/error-incidents').glob('*.json'))
            self.assertEqual(result['gap_decision'],bind(receipt))
            self.assertEqual(ir.load(stage/'result.json')['gap_decision'],result['gap_decision'])
            event=ir.load(receipt)
            self.assertEqual(event['state'],'USER_DECIDED')
            self.assertEqual(event['control']['action'],'stop')
            self.assertEqual(event['error']['report']['status'],'SUBSTANTIVE_GAP')
            self.assertTrue(event['checkpoint']['drafts'])
            verify_bindings(event['checkpoint']['drafts'])
            tools=[row['result'] for row in map(json.loads,(stage/'tools.jsonl').read_text().splitlines())
                   if row['tool']=='report_obstacle']
            self.assertIn('source_chain',tools[0]['error'])
            for path in (stage/'accepted.json', root/'global-graphs/0002', root/'audit-a', root/'nl0-to-lean', root/'.execution-owner.lock'):
                self.assertFalse(path.exists(),path)

    def test_an_approved_but_unused_residual_requires_a_checked_closed_export(self):
        import b2lean
        with tempfile.TemporaryDirectory() as raw:
            [(root,result)]=self.batch(Path(raw),['planned-unused-residual'])
            foundations=ir.load(root/'handoffs/foundations.json')
            self.assertEqual(foundations['authorized_class4'],['B003'])
            self.assertEqual(foundations['approved_scope'],foundations['approval']['checkpoint']['approved_scope'])
            self.assertEqual(len(list(root.glob('2basis/*/plans/*/decision/error-incidents/*.json'))),1)
            trace=ir.load(root/'protocol/work/state.json')['trace']
            self.assertEqual(sum(t['node']=='nl0-local/revise-graph' for t in trace),1)
            self.assertEqual(sum(t['node']=='basis/reduce' for t in trace),1)
            self.assertEqual(result['status'],'WORKFLOW-PASSED')
            closure=b2lean.validate_receipt(root/'b2lean')['closure']
            self.assertEqual(closure['residual_class4'],[])
            self.assertEqual(closure['remaining_premises'],['H001'])
            self.assertEqual(ir.load(root/'delivery/run.json')['remaining_extra_premises'],[])

    def test_unchanged_working_graph_returns_to_the_same_author_before_review(self):
        import json
        with tempfile.TemporaryDirectory() as raw:
            [(root,result)]=self.batch(Path(raw),['stalled-graph'])
            self.assertEqual(result['status'],'WORKFLOW-PASSED',result)
            logs=root/'global-graphs/0002/stage/tools.jsonl'
            rows=[json.loads(line) for line in logs.read_text().splitlines()]
            submissions=[r['result'] for r in rows if r['tool']=='submit_draft']
            self.assertIn('GRAPH_REPAIR_UNCHANGED',submissions[0]['error'])
            self.assertIn('both numbers vanish',submissions[0]['error'].lower())
            self.assertTrue(submissions[1]['stage_complete'])
            self.assertEqual(len(list(root.glob('audit-a/*/global/stage/result.json'))),2)

    def test_preparation_decision_precedes_paid_proofs_and_is_reused(self):
        for mode in ('planned-stop','planned-continue'):
            with self.subTest(mode=mode),tempfile.TemporaryDirectory() as raw:
                [(root,result)]=self.batch(Path(raw),[mode])
                decisions=list(root.glob('2basis/*/plans/*/decision/error-incidents/*.json'))
                self.assertEqual(len(decisions),1)
                self.assertFalse(list(root.glob('2basis/*/decision/error-incidents/*.json')))
                proofs=list(root.glob('2basis/*/stage/foundation-proofs/*/checked.json'))
                if mode=='planned-stop':
                    self.assertEqual(result['status'],'STOPPED_BY_USER')
                    self.assertFalse(proofs)
                else:
                    self.assertEqual(result['status'],'WORKFLOW-PASSED')
                    self.assertEqual(set(result['closure']['remaining_premises']),{'H001'})
                    self.assertEqual(len(proofs),1)
                    self.assertLess(decisions[0].stat().st_mtime_ns,proofs[0].stat().st_mtime_ns)
                    import b2lean
                    b2lean.validate_receipt(root/'b2lean')

    def test_located_late_defect_pauses_then_explicit_CLI_revises_and_rechecks(self):
        import json
        import basis_defect
        from controller_common import bind
        with tempfile.TemporaryDirectory() as raw:
            [(old,outcome)]=self.batch(Path(raw),['late'])
            self.assertEqual(outcome['status'],'CANCELLED')
            error=outcome['retained_error']
            self.assertEqual(error['status'],basis_defect.STATUS)
            self.assertFalse((old/'b2lean').exists())
            self.assertEqual(len(list((old/'nl0-to-lean').glob('*/interface-review'))),1)
            stage=Path(error['basis_defect']['path']).parent
            events=[json.loads(line) for line in (stage/'tools.jsonl').read_text().splitlines()]
            reports=[e for e in events if e['tool']==basis_defect.TOOL]
            self.assertEqual([e['result']['accepted'] for e in reports],[False,True])
            before=bind(old/'case-result.json')
            cli=harness_support.CORE/'nl0/scripts/yui.py'
            cp=subprocess.run([sys.executable,'-B',str(cli),'resume',str(old),'--repair-basis','--prepare-only'],
                              check=True,capture_output=True,text=True)
            new=Path(json.loads(cp.stdout)['runs'][0])
            job=jobs.validate(ir.load(new/'job.json'))
            self.assertLess(job['time_budget_seconds'],ir.load(old/'job.json')['time_budget_seconds'])
            self.assertFalse((new/'execution-status.json').exists())
            [(new,result)]=self.batch(Path(raw),['revised'],[job])
            self.assertEqual(result['status'],'WORKFLOW-PASSED')
            self.assertEqual(bind(old/'case-result.json'),before)
            self.assertEqual(ir.load(new/'2basis/0001/inputs/prior-basis.json'),ir.load(job['resume']['basis']['path']))
            self.assertEqual(ir.load(new/'2basis/0001/inputs/repair-findings.json')['B001'],reports[-1]['arguments'])
            self.assertTrue(list((new/'audit-a').glob('*/global/stage/result.json')))
            self.assertLessEqual(ir.load(new/'execution-status.json')['time_budget']['deadline_at_utc'],
                                 ir.load(old/'execution-status.json')['time_budget']['deadline_at_utc'])
            import b2lean
            b2lean.validate_receipt(new/'b2lean')

    def test_cancellations_deadline_and_first_pass_never_release_downstream(self):
        for mode in ('cancel-native','cancel-review','deadline-decision','first-pass'):
            with self.subTest(mode=mode),tempfile.TemporaryDirectory() as raw:
                [(run,result)]=self.batch(Path(raw),[mode])
                self.assertEqual(result['status'],'CANCELLED')
                self.assertFalse((run/'nl0').exists())
                self.assertFalse((run/'active-inputs').exists())
                self.assertFalse(result['completion']['acceptance_target_satisfied'])
                if mode=='deadline-decision':
                    self.assertEqual(result['retained_error']['stop_reason'],'CASE_DEADLINE')
                    event=next((run/'2basis/0001/decision/error-incidents').glob('*.json'))
                    self.assertEqual(ir.load(event)['state'],'EXPIRED')
                    with self.assertRaises(ValueError):fault_control.final_decision(run,event.stem,'continue')
                if mode=='first-pass':
                    self.assertEqual(result['retained_error']['status'],'BASIS_SEMANTIC_NONPASS')
                    self.assertFalse((run/'2basis/0002').exists())

    def test_live_local_proof_diagnosis_hands_a_basis_defect_back_to_the_case(self):
        with tempfile.TemporaryDirectory() as raw:
            [(run,result)]=self.batch(Path(raw),['late-proof'])
            self.assertEqual(result['retained_error']['status'],'BASIS_REVISION_REQUIRED')
            report=Path(result['retained_error']['basis_defect']['path'])
            self.assertIn('diagnosis-requests',report.parts)
            self.assertEqual(ir.load(report)['finding']['basis_id'],'B001')
            self.assertTrue(list((run/'nl0-to-lean').glob('*/workflow/proof-run/workers/T001/result.json')))
            self.assertFalse((run/'b2lean').exists())
            import basis_defect
            job=jobs.validate(basis_defect.prepare(run))
            self.assertIsNotNone(job['resume']['prior_proof_run'])
            [(new,revised)]=self.batch(Path(raw),['revised'],[job])
            self.assertEqual(revised['status'],'WORKFLOW-PASSED')
            recheck=next((new/'nl0-to-lean').glob('*/workflow/proof-run/reused/T001/origin.json'))
            self.assertEqual(ir.load(recheck)['previous_run'],job['resume']['prior_proof_run'])
            current=recheck.parents[2]
            self.assertFalse((current/'workers/T001').exists())
            self.assertTrue((current/'workers/T002/result.json').is_file())
            t1=next(j for j in ir.load(current/'report.json')['jobs'] if j['step']=='T001')
            self.assertEqual(t1['verification']['exit_code'],0)
            self.assertFalse(t1['worker']['model_worker_called'])
