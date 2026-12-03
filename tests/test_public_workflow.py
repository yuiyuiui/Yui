"""Exercise the public Yui CLI, snapshotted case, native model carrier, real Lean and final cleanup."""
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import harness_support as support
from basis_fixtures import TARGET
import cleanup
import delivery
import frozen_graph
import nl0
from controller_common import bind


class PublicEntryTests(unittest.TestCase):
    def test_source_preflight_returns_a_located_defect_before_any_local_body(self):
        import jobs
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw).resolve()
            proof=root/'proof.md';proof.write_text(TARGET)
            job=jobs.prepare(proof,track='nl0',profiles=support.PROFILES,output=root/'case',max_concurrency=1)
            run=Path(job['root'])
            cmd=[sys.executable,'-B',str(support.TESTS/'tooling/basis_path_control.py'),str(run/'job.json'),
                 'direct-source-preflight']
            result=subprocess.run(cmd,text=True,capture_output=True,timeout=120)
            self.assertEqual(result.returncode,0,(result.stdout+result.stderr)[-4500:])
            self.assertEqual(delivery.verify(run/'delivery')['scope'],'NL0')
            ground=run/'audit-a-foundations'
            failed=ground/'0001/global/stage/accepted.json'
            self.assertEqual(nl0.load(failed)['source_reviews']['E001']['verdict'],'FAIL')
            pending=run/'global-graphs/0002/inputs/foundation-findings.json'
            feedback=nl0.load(pending)
            self.assertEqual(len(feedback['issues']),2)
            self.assertTrue(all('the stated source conditions are incomplete' in row['note'] for row in feedback['issues']))
            [advice]=feedback['advisory_unverified']['source:E001']
            self.assertEqual(advice['notes'],'Edition locator needs confirmation.')
            self.assertEqual(set(advice['checks']),{'citation_checks.literature_identity','citation_checks.version_and_eligibility'})
            self.assertEqual(advice['locations'],['nl0.json#/propositions/0/source/context'])
            selected=nl0.load(run/'global-selection.json')
            self.assertEqual(Path(selected['path']).parents[2].name,'0002')
            self.assertLess(failed.stat().st_mtime_ns,(run/'nl0/local/stage/execution-manifest.json').stat().st_mtime_ns)
            second=nl0.load(ground/'0002/campaign.json')
            self.assertIn('target',second['inherited'])
            audit=nl0.load(run/'delivery/nl0/audit-a.json')
            self.assertIn('inheritance',audit['source_reviews']['E001'])
            self.assertIn('structure_review',audit)

    def test_public_package_matches_accepted_maintenance_baseline(self):
        command=str(support.CORE/'workflow/scripts/flow.py')
        result=subprocess.run([sys.executable,'-B',command,'audit','--require-baseline'],text=True,capture_output=True,timeout=90)
        audit=json.loads(result.stdout)
        self.assertTrue(audit['passed'],audit.get('checks'))
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(audit['tests']['generated_coverage']['entries'],4)
        self.assertFalse(any(audit['tests']['missing'].values()))
    def test_builder_entry_runs_a_fresh_prepared_case_exactly_once(self):
        import jobs
        with tempfile.TemporaryDirectory() as raw:
            base=Path(raw).resolve()
            problem=base/'proof.md'
            problem.write_text(TARGET)
            job=jobs.prepare(problem,track='nl0',profiles=support.PROFILES,output=base/'case',max_concurrency=1)
            run=Path(job['root'])
            problem.rename(base/'moved-proof.md')
            bridge=support.TESTS/'tooling/public_entry_control.py'
            cmd=[sys.executable,'-B',str(bridge),'standalone-flow-refinement','start',str(base/'outer'),'audit',
                 json.dumps({'job':bind(run/'job.json')})]
            result=subprocess.run(cmd,capture_output=True,text=True,timeout=180)
            self.assertEqual(result.returncode,0,(result.stdout+result.stderr)[-1800:])
            self.assertEqual(json.loads(result.stdout)['status'],'completed',result.stdout+result.stderr)
            self.assertEqual(delivery.verify(run/'delivery')['scope'],'NL0')
            self.assertEqual(len(list(run.glob('global-graphs/*/stage/accepted.json'))),1)
            selected=nl0.load(run/'global-selection.json')
            self.assertEqual(Path(selected['path']).parents[2].name,'0001')
            self.assertEqual(nl0.load(run/'handoffs/audited-nl0.json')['global'],selected)
            final=nl0.load(run/'delivery/nl0/nl0.json')
            self.assertEqual({row['id'] for row in final['inferences']},{'R001','R002'})
            tools=[json.loads(line) for line in (run/'nl0/local/stage/tools.jsonl').read_text().splitlines()]
            attempts=[row['result'] for row in tools if row['tool']=='submit_draft']
            self.assertEqual(len(attempts),1)
            self.assertTrue(attempts[-1]['stage_complete'])
            ground=run/'audit-a-foundations/0001/global/stage/result.json'
            self.assertLess(ground.stat().st_mtime_ns,(run/'nl0/local/stage/execution-manifest.json').stat().st_mtime_ns)
            audit=nl0.load(run/'delivery/nl0/audit-a.json')
            self.assertEqual(set(audit['inference_reviews']),{'R001','R002'})
            self.assertIn('inheritance',audit['target_review'])

    def test_consecutive_graph_reports_reach_split_author_and_keep_independent_draft(self):
        import jobs
        with tempfile.TemporaryDirectory() as raw:
            base=Path(raw).resolve()
            problem=base/'problem.md';problem.write_text(TARGET)
            job=jobs.prepare(problem,track='nl0',profiles=support.PROFILES,
                             output=base/'case',max_concurrency=1)
            run=Path(job['root'])
            program=support.TESTS/'tooling/basis_path_control.py'
            result=subprocess.run([sys.executable,'-B',str(program),str(run/'job.json'),'serial-graph'],
                                  capture_output=True,text=True,timeout=180)
            self.assertEqual(result.returncode,0,(result.stdout+result.stderr)[-4000:])
            report=nl0.load(run/'global-graphs/0003/inputs/global-findings.json')
            spans=report['consecutive_blockers']
            self.assertEqual([(group['consumer'],group['interface']) for group in spans],[('R002','N001')])
            history=spans[0]['reports']
            self.assertEqual(len(history),2)
            self.assertNotEqual(history[0]['graph'],history[1]['graph'])
            for row in history:
                self.assertEqual(row['receipt'],bind(row['receipt']['path']))
                self.assertEqual(row['findings'][0]['source_spans'],
                                 [{'from_task':'problem.md','start_line':1,'end_line':1}])
                tools=Path(row['evidence']['path']).with_name('tools.jsonl')
                calls=[json.loads(line) for line in tools.read_text().splitlines()]
                self.assertTrue(any('invalid line range' in call['result'].get('error','') for call in calls))
            next_author=nl0.load(run/'nl0/local-0003/inputs/global-findings.json')
            self.assertEqual([row['id'] for row in next_author['local_proofs']],['R001'])
            self.assertEqual(set(next_author['changed_inferences']),{'R002','R003'})
            final=nl0.load(run/'delivery/nl0/nl0.json')
            self.assertIn('R003',{row['id'] for row in final['inferences']})
            self.assertEqual(delivery.verify(run/'delivery')['scope'],'NL0')

    def test_three_real_entries_from_cli_through_clean_and_standalone_readback(self):
        for track,goal,mode,scope,ids in [('nl0','conditional','direct','NL0',[]),
                ('full','conditional','direct-external','CONDITIONAL_LEAN',['P','E001']),
                ('full','unconditional','planned-conditional','CONDITIONAL_LEAN',['P','E003']),
                ('full','unconditional','planned-closed','UNCONDITIONAL_LEAN',['P'])]:
            with self.subTest(track=track,goal=goal),tempfile.TemporaryDirectory() as raw:
                base=Path(raw).resolve();problem=base/'document.md';problem.write_text(TARGET)
                out=base/'output'
                argv=['yui','run',str(problem),'--target',TARGET,'--track',track,'--formalization',goal,
                      '--use-config-profiles','--output',str(out),'--max-concurrency','1']
                program=support.TESTS/'tooling/public_entry_control.py'
                checkpoint_stage={'direct-external':'nl0','planned-closed':'2basis'}.get(mode)
                if checkpoint_stage:argv+=['--stop-after',checkpoint_stage]
                reads_reference = mode in {'planned-closed', 'direct-external'}
                fixture_mode = mode+'+reference' if reads_reference else mode
                command=[sys.executable,'-B',str(program),fixture_mode,*argv[1:]]
                with subprocess.Popen(command,text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE) as child:
                    if checkpoint_stage:
                        import workflow_checkpoint
                        until=time.monotonic()+160
                        checkpoint=out/'stage-checkpoint.json'
                        while not checkpoint.is_file() and child.poll() is None and time.monotonic()<until:
                            time.sleep(.1)
                        if not checkpoint.is_file():
                            child.kill()
                            self.fail('No verified NL0 checkpoint: '+str(child.communicate())[-1800:])
                        row=nl0.load(checkpoint)
                        self.assertEqual(row['stage'],checkpoint_stage)
                        if checkpoint_stage=='2basis':
                            self.assertFalse((out/'global-graphs').exists())
                            self.assertFalse((out/'nl0').exists())
                            self.assertFalse((out/'audit-a').exists())
                            self.assertTrue((out/'active-inputs/global-nl0.json').is_file())
                            self.assertEqual(row['artifact'],bind(out/'handoffs/foundations.json'))
                            seed=out/'active-inputs/global-nl0.json'
                            original=seed.read_bytes()
                            seed.write_bytes(original+b' ')
                            with self.assertRaises(ValueError):workflow_checkpoint.resume(out,row['id'])
                            seed.write_bytes(original)
                        self.assertFalse((out/'nl0-to-lean').exists())
                        with self.assertRaisesRegex(ValueError,'current waiting'):
                            workflow_checkpoint.resume(out,'stale-id')
                        cp=subprocess.run([sys.executable,'-B',str(support.CORE/'nl0/scripts/yui.py'),
                            'resume-checkpoint',str(out),'--id',row['id']],capture_output=True,text=True)
                        self.assertEqual(cp.returncode,0,cp.stdout+cp.stderr)
                    stdout,stderr=child.communicate(timeout=360)
                    self.assertEqual(child.returncode,0,(stderr+stdout)[-2500:])
                user=out/'delivery'
                self.assertEqual(delivery.verify(user)['scope'],scope)
                read_ids = set()
                for tool_log in out.rglob('tools.jsonl'):
                    rows = [json.loads(line) for line in tool_log.read_text().splitlines()]
                    for position, event in enumerate(rows):
                        if event.get('tool') != 'consult_strategy':
                            continue
                        self.assertTrue(reads_reference)
                        result = event['result']
                        self.assertIn(result.get('status'), {'catalog','cards'}, result)
                        self.assertFalse(any(r.get('tool') in {'submit_draft','submit_transition',
                                             'prepare_basis_graph'} for r in rows[:position]))
                        read_ids.update(card['id'] for card in result.get('cards', []))
                expected = {'ST021','ST024','ST022','ST026'} if goal=='unconditional' else {'ST022','ST026'}
                self.assertEqual(read_ids, expected if reads_reference else set())
                steps=[r['node'].split('/')[-1] for r in nl0.load(out/'protocol/work/state.json')['trace']]
                self.assertEqual(steps.count('outline')+steps.count('basis-outline'),1)
                self.assertEqual(steps.count('freeze-basis'),int(goal=='unconditional'))
                producer='basis-outline' if goal=='unconditional' else 'outline'
                self.assertLess(steps.index(producer),steps.index('detail'))
                if goal=='unconditional':self.assertLess(steps.index('freeze-basis'),steps.index(producer))
                self.assertLess(steps.index('audit'),steps.index('seal-audit'))
                self.assertEqual(steps.count('detail'),1)
                self.assertEqual(steps.count('close'),int(goal=='unconditional'))
                self.assertEqual([r['id'] for r in nl0.load(user/delivery.STATEMENTS)['entries']],ids)
                if track=='nl0':self.assertEqual(list((user/'formalization').iterdir()),[])
                rec=nl0.load(user/'run.json')
                self.assertTrue(rec['audit_a'])
                self.assertGreater(rec['elapsed_seconds'],0)
                self.assertIsNone(rec['usage']['total'])
                self.assertEqual(rec['remaining_extra_premises'],ids[1:])
                self.assertTrue(all(b['elapsed_seconds'] is not None for b in rec['blocks']))
                if goal=='unconditional':
                    import b2lean
                    result=nl0.load(out/'case-result.json')['result']
                    b2lean.validate_receipt(out/'b2lean')
                    proofs=list(out.glob('2basis/*/stage/foundation-proofs/*/checked.json'))
                    self.assertEqual(len(proofs),1)
                    if mode=='planned-closed':
                        self.assertEqual(result['status'],'WORKFLOW-PASSED')
                        self.assertEqual(result['closure']['remaining_premises'],['H001'])
                        deps=nl0.load(out/'active-inputs/basis-registry.json')['dependencies']
                        self.assertEqual([d['category'] for d in deps],[2,3])
                        self.assertIn('YuiBasis.B001',deps[1]['lean']['proof'])
                        self.assertEqual(len(list(out.glob('2basis/*/stage/frontier/*/*/checked.json'))),2)
                        self.assertEqual(len(list(out.glob('nl0-to-lean/**/private-proofs/*/checked.json'))),2)
                    else:
                        self.assertEqual(result['status'],'WORKFLOW-CONDITIONAL')
                        self.assertEqual(set(result['closure']['remaining_premises']),{'H001','E003'})
                        decisions=list(out.glob('2basis/*/plans/*/decision/error-incidents/*.json'))
                        self.assertEqual(len(decisions),1)
                        self.assertFalse(list(out.glob('2basis/*/decision/error-incidents/*.json')))
                        self.assertLess(decisions[0].stat().st_mtime_ns,proofs[0].stat().st_mtime_ns)
                if track=='nl0':
                    contents=(user/'nl0/nl0.json').read_bytes()
                    (user/'nl0/nl0.json').write_bytes(contents+b'\n')
                    with self.assertRaises(ValueError):cleanup.clean(outputs=[out],apply=True,grace=0)
                    self.assertTrue((out/'runtime').exists())
                    (user/'nl0/nl0.json').write_bytes(contents)
                    # Exercise the public builder CLI against the real completed case trace.
                    cp=subprocess.run([sys.executable,'-B',str(support.CORE/'workflow/scripts/flow.py'),'start',
                        str(base/'independent-replay'),'audit',json.dumps({'job':bind(out/'job.json')})],
                        text=True,capture_output=True,timeout=30)
                    self.assertEqual(cp.returncode,0,cp.stderr+cp.stdout)
                    self.assertEqual(json.loads(cp.stdout)['status'],'completed')
                (out/'.owned-scratch').write_text('discard')
                self.assertEqual(cleanup.clean(outputs=[out],apply=True,grace=0)['status'],'CLEANED')
                self.assertEqual({p.name for p in out.iterdir()},{'delivery'})
                self.assertTrue(problem.exists())
                releases=list((user/'nl0/review-evidence/execution').glob('*/release.json'))
                self.assertTrue(releases)
                saved=releases[0].read_bytes()
                releases[0].write_text('{}')
                with self.assertRaisesRegex(ValueError,'inventory'):delivery.verify(user)
                releases[0].write_bytes(saved)
                self.assertEqual(delivery.verify(user)['scope'],scope)
                saved_report=(user/'run.json').read_bytes()
                wrong_exit='nl02lean' if rec['exit']=='b2lean' else 'b2lean'
                wrong_goal='conditional' if goal=='unconditional' else 'unconditional'
                for changes in ({'exit':wrong_exit},{'case_status':'QUEUED'},
                                {'requested_goal':wrong_goal,'entry':'2basis' if wrong_goal=='unconditional' else 'nl0'},
                                {'audit_b':'AUDIT-B-CONDITIONAL'}):
                    with self.subTest(scope=scope,changes=changes),self.assertRaises(ValueError):
                        (user/'run.json').write_text(json.dumps({**rec,**changes}))
                        delivery.verify(user)
                if scope=='NL0':
                    changed={**rec,'actual_result':'NL0_SOURCE_QUALIFIED','case_status':'DRAFT-AUDIT-CONDITIONAL'}
                    (user/'run.json').write_text(json.dumps(changed))
                    with self.assertRaisesRegex(ValueError,'source review'):delivery.verify(user)
                (user/'run.json').write_bytes(saved_report)
                binary=os.environ.get('YUI_TEST_COMPARATOR')
                if binary and scope in delivery.LEAN:
                    self.assertEqual(delivery.compare(user,binary)['status'],'COMPARATOR_PASSED')
                if mode=='planned-closed':
                    check=base/'wrong-selector'
                    shutil.copytree(user,check)
                    config=nl0.load(check/'formalization/config.json')
                    config['theorem_names']=[]
                    (check/'formalization/config.json').write_text(json.dumps(config))
                    report=nl0.load(check/'run.json')
                    report['files']=delivery.files(check)
                    (check/'run.json').write_text(json.dumps(report))
                    with self.assertRaisesRegex(ValueError,'published theorem'):delivery.verify(check)
                if binary and mode=='planned-closed':
                    package=base/'modified-proof'
                    shutil.copytree(user/'formalization',package)
                    for declaration in ['theorem P : True := True.intro',
                            'theorem P (a b : ℕ) (h : a=b) (extra : False) : a+0=b := extra.elim']:
                        (package/'Solution.lean').write_text('import Mathlib\nnamespace YuiClosed\n'+declaration+'\nend YuiClosed\n')
                        with self.assertRaisesRegex(ValueError,'theorem statement do not match'):
                            delivery.compare_package(package,binary)
                self.assertEqual(cleanup.clean(outputs=[out],apply=True,grace=0)['status'],'CLEANED')


class GlobalBoundaryTests(unittest.TestCase):
    def test_edges_declarations_locals_and_previous_success_remain_separate(self):
        from copy import deepcopy
        source=support.FIXTURES/'closed-addition'
        spec=nl0.load(source/'spec.json')
        graph=nl0.load(source/'nl0.json')
        outline={'spec':spec,'graph':{**graph,**frozen_graph.shape(graph)}}
        frozen_graph.check_assignment(outline,spec,graph)
        mutations=[('prop',lambda s,g:g['propositions'][-1].update(statement='True')),
                   ('edge',lambda s,g:g['inferences'][0].update(inputs=[])),
                   ('target',lambda s,g:s.update(full_target='True')),
                   ('hypotheses',lambda s,g:s.update(hypotheses=[])),
                   ('definitions',lambda s,g:s.update(definitions=[{}])),
                   ('params',lambda s,g:s.update(parameters=[]))]
        for label,change in mutations:
            with self.subTest(label=label),self.assertRaisesRegex(ValueError,'Assigned global'):
                s,g=deepcopy(spec),deepcopy(graph);change(s,g);frozen_graph.check_assignment(outline,s,g)
        graph['inferences'][0]['argument'][0]['text']='A local revision.'
        frozen_graph.check_assignment(outline,spec,graph)

    def test_explicit_clean_can_retry_a_previously_packaged_interruption(self):
        import execution_state
        import jobs
        with tempfile.TemporaryDirectory() as raw:
            base=Path(raw).resolve()
            source=base/'original.md'
            source.write_text(TARGET)
            job=jobs.prepare(source,track='nl0',profiles=support.PROFILES,output=base/'case')
            run=Path(job['root'])
            with subprocess.Popen([sys.executable,'-c','import time;time.sleep(15)']) as process:
                owner=execution_state.identity(process.pid)
                process.terminate()
            state={'schema_version':'yui-execution-1','controller':owner,'phase':'NL0_GLOBAL_FREEZE',
                'usage':{},'processes':{},'elapsed_seconds':3,'started_at_utc':'2026-01-01T00:00:00+00:00',
                'updated_at_utc':'2026-01-01T00:00:03+00:00'}
            execution_state.atomic(run/'execution-status.json',state)
            execution_state.atomic(run/'case-result.json',{'result':{'status':'CANCELLED','error':'external cancellation'}})
            anchor=delivery.partial(job)
            self.assertEqual(delivery.partial(job),anchor)
            self.assertEqual(cleanup.clean(outputs=[run],apply=True,grace=0)['status'],'CLEANED')
            self.assertEqual(delivery.verify(run/'delivery',anchor=anchor)['scope'],'INTERRUPTED')
            report=nl0.load(run/'delivery/run.json')
            self.assertEqual(report['exit'],'nl0')
            self.assertEqual(report['elapsed_seconds'],3)
            self.assertIsNone(report['usage']['total'])
            self.assertTrue(source.exists())

    def test_located_findings_return_to_the_owner_of_the_field(self):
        for pointer,basis_owner,direct_owner in [
            ('/spec/definitions/0','global','global'),('/graph/propositions/2/statement','global','global'),
            ('/graph/propositions/1/source/reference','global','global'),('/graph/inferences/0/inputs/1','global','global'),
            ('/graph/inferences/0/output','global','global'),('/graph/inferences','global','global'),
            ('/graph/inferences/0/definitions/0','global','global'),('/graph/inferences/0/argument/2','local','local')]:
            issue={'location':pointer,'criterion':'structure'}
            self.assertEqual(frozen_graph.issue_owner(issue,frozen_graph.BASIS),basis_owner)
            self.assertEqual(frozen_graph.issue_owner(issue,frozen_graph.DIRECT),direct_owner)

    def test_attachment_claim_does_not_acknowledge_a_missing_file(self):
        import fault_control
        import jobs
        import material_exchange
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw).resolve();problem=root/'original.md';problem.write_text(TARGET)
            job=jobs.prepare(problem,track='nl0',profiles=support.PROFILES,output=root/'run')
            run=Path(job['root']);gate=fault_control.Gate(run/'nl0/local/material',stage='source-material',
                notify=lambda *_:{'status':'QUEUED'})
            material=root/'book.txt';material.write_text('A complete source statement.')
            def respond(_):
                incident=gate.state['incident']
                with self.assertRaisesRegex(ValueError,'supply-material'):
                    fault_control.resume(run,incident)
                self.assertEqual(material_exchange.supply(run,incident)['status'],'WAITING_FOR_ATTACHMENT')
                with self.assertRaisesRegex(ValueError,'actual attached file'):material_exchange.supply(run,incident,root)
                with self.assertRaises(OSError):material_exchange.supply(run,incident,root/'unavailable.pdf')
                self.assertFalse((gate.logs/'error-control'/(incident+'.json')).exists())
                self.assertEqual(material_exchange.supply(run,incident,material)['status'],'ATTACHMENT_RECEIVED')
                material_exchange.supply(run,incident,material)
                other=root/'other.txt';other.write_text('Another book')
                with self.assertRaisesRegex(ValueError,'different'):material_exchange.supply(run,incident,other)
            gate.wait=respond
            state=gate.pause({'code':'workflow_blocked','message':'Provide the cited edition'},checkpoint={'required_material':'Edition A'})
            received=material_exchange.received(gate.logs,state['incident'],state['job_binding'])
            self.assertEqual(received['original']['sha256'],bind(material)['sha256'])
            (gate.logs/'attachments'/state['incident']/received['readback']['name']).write_text('modified')
            with self.assertRaisesRegex(ValueError,'changed'):material_exchange.received(gate.logs,state['incident'],state['job_binding'])

if __name__=='__main__':unittest.main()
