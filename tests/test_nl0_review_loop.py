"""Actual controller/merge/receipt paths with scripted, explicitly synthetic actors."""
import harness_support
from audit_a_fixtures import synthetic_stage, canonical_propositional_case
from copy import deepcopy
import json
from pathlib import Path
import shutil
import tempfile
import threading
import unittest
from unittest.mock import patch

import audit_a_campaign as campaign
import case_runner
from clean_stage import ArtifactStage
from controller_common import bind, manifest, write
import concurrency
import nl0_review_loop as loop
from run_resources import retention


class NL0ReviewLoopTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        (self.root/'inputs').mkdir();(self.root/'inputs/problem.md').write_text('Synthetic controller fixture only.')
        self.serial=concurrency.Budget(concurrency.resolve(1),role='preparation_review')
        self.local=concurrency.Budget(concurrency.resolve(2),role='audit_r')
        self.calls=[];self.lock=threading.Lock();self.counts={};self.workspaces=[]
        self.repair_reports=[];self.submission_feedback=[]

    def tearDown(self):
        for path in self.workspaces:shutil.rmtree(path,ignore_errors=True)
        self.tmp.cleanup()

    def exercise(self,global_failure=False,global_escalation=False,both_local_fail=False,remove_blocked_node=False,
                 source=None,repeat=None,route_graph=False,seed=None,merge_review=None,missing_packet=False):
        source=source or harness_support.CORE/'tests/fixtures/closed-addition'
        if merge_review:
            from basis_fixtures import add_external_applications, artifact, dependency
            fixture=self.root/'merge-fixture';loop.copy_source(source,fixture);source=fixture
            graph=campaign.nl0.load(source/'nl0.json');spec=campaign.nl0.load(source/'spec.json')
            text=source/'citation.txt';text.write_text('For every natural number a, a+0=a.\n')
            add_external_applications(graph,artifact(dependency(category=2)),[{'path':text.name,'sha256':bind(text)['sha256']}])
            campaign.nl0.usage.bind(graph,{row['path'] for row in spec['inputs']})
            write(source/'nl0.json',graph)
        node_count=len(json.loads((source/'nl0.json').read_text())['inferences'])
        turns=threading.Barrier(node_count) if both_local_fail else None
        def author(job,directory,budget,*,baseline=None,obligations=None,check_handoff=None):
            stage=ArtifactStage(directory/'stage','Synthetic global author assignment.',phase='nl0-authoring',budget=budget,library=False)
            self.workspaces.append(stage.work)
            source=directory/'stage/case'
            loop.copy_source(baseline or initial_source,source)
            if obligations:self.repair_reports.append(obligations)
            if baseline:
                graph=json.loads((source/'nl0.json').read_text())
                if repeat=='global' or (repeat=='cycle' and self.counts.get('audit-a-global')==2):
                    if repeat=='cycle':write(source/'nl0.json',json.loads((initial_source/'nl0.json').read_text()))
                    feedback=check_handoff(source)
                    self.submission_feedback.append(feedback)
                    self.assertFalse(feedback['accepted'],feedback)
                if repeat=='evidence':
                    problem=source/'problem.txt'
                    problem.write_text(problem.read_text()+'\nCorrected evidence supplied by the operator.')
                    spec=campaign.nl0.load(source/'spec.json')
                    spec['inputs'][0]['sha256']=bind(problem)['sha256']
                    write(source/'spec.json',spec);graph['spec_sha256']=bind(source/'spec.json')['sha256']
                else:
                    graph['inferences'][0]['argument'][0]['text']+=' Global exposition repaired.'
                if remove_blocked_node:
                    graph['propositions']=[p for p in graph['propositions'] if p['id']!='N001']
                    graph['inferences']=[r for r in graph['inferences'] if r['id']=='R002']
                    r=graph['inferences'][0];r['inputs']=['H001']
                    r['argument'][1]['uses']=['H001']
                    r['argument'][1]['text']='H001 gives a=b. F001 gives c=a, hence c=b. Substituting c=a+0 yields a+0=b.'
                write(source/'nl0.json',graph)
                self.assertTrue(check_handoff(source)['accepted'])
            stage.execute();return source

        def execute(stage):
            role=stage.role_session['role']
            with self.lock:
                n=self.counts.get(role,0)+1;self.counts[role]=n
                self.calls.append((role,n,stage.role_session['restored_role']))
                self.workspaces.append(stage.work)
            if stage.mode=='nl0-authoring':
                artifact={'synthetic':'global draft'}
                exposure={'status':'NATIVE-CODEX-CONTEXT-CHECK-PASSED','configured_model':stage.model,'errors':[]}
                result={'status':'ACCEPTED','execution_health':'NO_RECORDED_FAULT','exposure':exposure,'usage':{'complete':True}}
            elif stage.mode=='nl0-local-repair':
                validator=stage.validator
                if n==1 and (global_escalation is True or global_escalation==role):
                    artifact={'status':'GLOBAL_REPAIR_REQUIRED','explanation':'Synthetic shared context clarification.', 'locations':['/inference/argument']}
                else:
                    row=deepcopy(validator.original)
                    if repeat=='local' and n==1:
                        reply=stage.dispatch('submit_draft',{'artifact':{'inference':row}})
                        self.submission_feedback.append(reply)
                        self.assertFalse(reply.get('stage_complete'),reply)
                        self.assertIn('AUDIT_A_REPAIR_REQUIRED',reply['error'])
                    row['argument'][0]['text']+=' Local explanation completed.'
                    artifact={'inference':row}
                validator(artifact)
                exposure={'status':'NATIVE-CODEX-CONTEXT-CHECK-PASSED','configured_model':stage.model,'errors':[]}
                result={'status':'ACCEPTED','execution_health':'NO_RECORDED_FAULT','exposure':exposure,'usage':{'complete':True}}
            else:
                failed=(role=='audit-a-global' and (global_failure or seed in {'global','merge'})
                        and (n==1 or repeat=='cycle' and n==2))
                local_failed=(role.startswith('audit-a:') and n==1 and (both_local_fail or role=='audit-a:R001'))
                if merge_review=='repair' and role=='audit-a:R002' and n==2:
                    self.assertIn('-final-',stage.logs.parent.parent.name)
                    local_failed=True
                result,artifact=synthetic_stage(stage.logs.parent,global_verdict='FAIL' if failed else 'PASS',local_verdict='FAIL' if local_failed else 'PASS')
                if merge_review and role=='audit-a-global':
                    selection=campaign.nl0.load(stage.logs.parent/'review-selection.json')
                    if 'source:E001' in selection['required_scopes']:
                        final=stage.logs.parent.parent.name.startswith('final-')
                        row={'verdict':'FAIL' if final and merge_review=='reject' else 'PASS',
                            'notes':'Synthetic source review of the assembled graph.',
                            'locations':['nl0.json#/propositions/0/source']}
                        artifact['source_reviews']['E001']={**row,'citation_checks':{key:row for key in campaign.nl0.EXTERNAL_CHECKS}}
                if merge_review and role.startswith('audit-a:'):
                    packet=campaign.nl0.load(stage.logs.parent/'packet.json')
                    check=next(iter(artifact['checks'].values()))
                    apps={app['id']:{**check,'input':app['input'],'bindings_review':check,'hypothesis_reviews':[],
                        'conclusion_review':check,'bridges':[]} for app in packet['inference']['applications']}
                    if apps:artifact['external_applications']=apps
                if remove_blocked_node and role=='audit-a:R001' and n==1:
                    packet=json.loads((stage.logs.parent/'packet.json').read_text());location='/inference/argument/0/text'
                    finding={'verdict':'FAIL','explanation':'Synthetic located shared-context defect.',
                        'locations':[location],'quotation':{'location':location,'text':packet['inference']['argument'][0]['text']}}
                    stage.validator.record(sorted(stage.validator.required)[0],'assessed',
                        {'verdict':'FAIL','notes':finding['explanation'],'locations':[location]})
                    artifact=stage.validator.blocker(finding)
                    result.update(status='BLOCKED',task_outcome='MATHEMATICAL_REVIEW_FAILED')
            if turns and (not global_escalation or n==1) and (role.startswith('audit-a:') or role.startswith('nl0-author:')):
                self.assertLessEqual(self.local.report()['active_model_stages'],node_count)
                self.assertEqual(self.serial.report()['active_model_stages'],0)
                turns.wait(timeout=8)
            stage.accepted=artifact;stage.submission_closed=True
            stage.workspace_retention=retention(stage.work,getattr(stage,'workspace_owner_logs',stage.logs))
            result.update(temporary_workspace_removed=False,workspace_retention=stage.workspace_retention,role_session=stage.role_session)
            write(stage.logs/'accepted.json',artifact);write(stage.logs/'result.json',result)
            return result,artifact

        initial_source=source
        if seed:
            initial_source=self.root/'initial-source';loop.copy_source(source,initial_source)
        prepare=campaign.prepare
        def prepare_with_cache_miss(case,problem,out,**options):
            if missing_packet and out.name=='final-0001':
                items=options['review_index'].items
                for key in list(items):
                    if key[0]=='packet:R002':del items[key]
            return prepare(case,problem,out,**options)

        with patch.object(ArtifactStage,'_execute',execute), patch.object(campaign,'prepare',prepare_with_cache_miss):
            prior=[]
            if seed:
                directory=self.root/'audit-a/0001-0001'
                previous=self.root/'prior-source';loop.copy_source(initial_source,previous)
                if seed=='merge':
                    graph=campaign.nl0.load(previous/'nl0.json')
                    graph['inferences'][0]['argument'][0]['text']+=' Local explanation completed.'
                    write(previous/'nl0.json',graph)
                campaign.prepare(previous,self.root/'inputs',directory)
                campaign.run(directory,budget=self.serial,audit_budget=self.local,
                             only=None if seed=='local' else 'global',sessions=loop.Sessions())
                gate=campaign.global_acceptance(directory)
                self.assertEqual(gate['accepted'],seed=='local')
                loop.RejectedReviews(()).record(directory,previous,'R001' if seed=='local' else 'global')
                prior.append(directory)
            result=loop.run({'root':str(self.root),'case':'closed-addition','policy':'normal'},self.serial,self.local,
                lambda *a,**k:None,author,case_runner.repair_obligations,route_graph=route_graph,prior=prior,
                restored=(previous if seed!='merge' else initial_source) if seed else None)
        data=campaign.nl0.validate(result['graph'],result['spec'],result['audit_a'])[0]
        self.assertTrue(data['current_standard_receipt_valid'])
        self.assertEqual(self.local.report()['active_model_stages'],0)
        return result

    def test_warm_repair_envelope_is_ignored_but_changed_original_evidence_reopens_global_review(self):
        from audit_rejections import review_key
        from controller_common import bind
        source=self.root/'key-source'
        shutil.copytree(harness_support.FIXTURES/'closed-addition',source)
        before=review_key(source,'global')
        spec=json.loads((source/'spec.json').read_text());graph=json.loads((source/'nl0.json').read_text())
        def save():
            write(source/'spec.json',spec);graph['spec_sha256']=bind(source/'spec.json')['sha256']
            write(source/'nl0.json',graph)
        (source/'repair-obligations.json').write_text('Located earlier verdict.')
        spec['inputs'].append({'path':'repair-obligations.json','sha256':bind(source/'repair-obligations.json')['sha256']})
        save();self.assertEqual(review_key(source,'global'),before)
        (source/'problem.txt').write_text((source/'problem.txt').read_text()+'\nClarifying original evidence.')
        spec['inputs'][0]['sha256']=bind(source/'problem.txt')['sha256'];save()
        self.assertNotEqual(review_key(source,'global'),before)

    def test_rejected_global_submission_returns_original_findings_to_the_same_author(self):
        self.exercise(global_failure=True,repeat='global')
        [feedback]=self.submission_feedback
        self.assertIn('AUDIT_A_REPAIR_REQUIRED',feedback['error'])
        original=campaign.nl0.load(self.root/'audit-a/0001-0001/global-acceptance.json')['review']
        self.assertEqual(json.loads(feedback['error'].split(': ',2)[2]),[{'scope':'global','review':original}])
        self.assertEqual(self.counts['audit-a-global'],2)
        self.assertEqual(self.counts['nl0-author'],2)

    def test_return_to_an_older_global_rejection_reuses_its_original_findings(self):
        self.exercise(global_failure=True,repeat='cycle')
        [feedback]=self.submission_feedback
        original=campaign.nl0.load(self.root/'audit-a/0001-0001/global-acceptance.json')['review']
        self.assertEqual(json.loads(feedback['error'].split(': ',2)[2]),[{'scope':'global','review':original}])
        self.assertEqual(self.counts['audit-a-global'],3)

    def test_local_rejection_does_not_hold_slots_or_dispatch_identical_packet(self):
        self.exercise(repeat='local')
        [feedback]=self.submission_feedback
        original=campaign.nl0.load(self.root/'audit-a/local-0001-R001-0001/R001/stage/accepted.json')
        self.assertEqual(json.loads(feedback['error'].split(': ',2)[2]),[{'scope':'R001','review':original}])
        self.assertEqual(self.counts['audit-a:R001'],2)
        self.assertEqual(self.counts['nl0-author:R001'],1)
        self.assertEqual(self.local.report()['active_model_stages'], 0)

    def test_restored_local_rejection_opens_new_repair_and_preserves_passing_sibling(self):
        self.exercise(seed='local')
        original=campaign.nl0.load(self.root/'audit-a/0001-0001/R001/stage/accepted.json')
        current=campaign.nl0.load(self.root/'nl0/local-0002-R001-0001/inputs/findings.json')
        self.assertEqual(current,original)
        self.assertEqual(self.counts['audit-a:R001'],2)
        self.assertEqual(self.counts['audit-a:R002'],1)

    def test_restored_global_rejection_opens_a_new_author_revision(self):
        self.exercise(seed='global')
        self.assertTrue((self.root/'nl0/0002-0002/stage/accepted.json').is_file())
        self.assertEqual(self.counts['nl0-author'],1)
        self.assertEqual(self.counts['audit-a-global'],2)
        self.assertEqual(len(self.repair_reports),1)

    def test_merged_global_rejection_keeps_passing_sibling_and_uses_original_findings(self):
        self.exercise(seed='merge')
        self.assertEqual(self.counts['audit-a:R002'],1)
        self.assertEqual(self.counts['nl0-author'],1)
        self.assertEqual(len(self.repair_reports),1)
        original=case_runner.repair_obligations(self.root/'nl0/merged-0002',self.root/'audit-a/0001-0001')
        self.assertEqual(self.repair_reports,[original])

    def assert_final_rejection_retains_siblings(self, missing):
        from graph_repair import Request
        with self.assertRaises(Request) as caught:
            self.exercise(merge_review='reject',missing_packet=missing,route_graph=True)
        request=caught.exception
        merged=campaign.nl0.load(request.baseline/'nl0.json')
        self.assertIn('Local explanation completed.',merged['inferences'][0]['argument'][0]['text'])
        self.assertTrue(any('/graph/propositions/0/source'==row['location'] for row in request.obligations['issues']))
        final=next(p for p in request.prior if p.name.startswith('final-'))
        self.assertTrue((final/'rejected-review.json').is_file())
        self.assertFalse((final/'R002/stage/result.json').exists())
        self.assertEqual(self.counts['audit-a:R002'],1)

    def test_new_final_global_rejection_returns_even_with_all_local_receipts(self):
        self.assert_final_rejection_retains_siblings(False)

    def test_new_final_global_rejection_returns_before_collecting_any_missing_packets(self):
        self.assert_final_rejection_retains_siblings(True)

    def test_final_global_pass_dispatches_only_the_missing_packet_and_collects_its_fresh_receipt(self):
        result=self.exercise(merge_review='pass',missing_packet=True)
        self.assertEqual(self.counts['audit-a-global'],2)
        self.assertEqual(self.counts['audit-a:R001'],2)  # original rejection and local repair
        self.assertEqual(self.counts['audit-a:R002'],2)  # original and exact merged packet
        receipt=campaign.nl0.load(result['audit_a'])
        self.assertEqual(receipt['source_reviews']['E001']['verdict'],'PASS')
        self.assertEqual(receipt['inference_reviews']['R002']['verdict'],'PASS')

    def test_failed_supplemental_packet_repairs_its_body_and_preserves_passed_sibling(self):
        result=self.exercise(merge_review='repair',missing_packet=True)
        self.assertEqual(self.counts['nl0-author:R002'],1)
        self.assertEqual(self.counts['audit-a:R002'],3)
        self.assertEqual(self.counts['audit-a:R001'],2)
        graph=campaign.nl0.load(result['graph'])
        self.assertTrue(all('Local explanation completed.' in row['argument'][0]['text']
                            for row in graph['inferences']))

    def test_changed_original_evidence_sends_unchanged_proof_for_new_independent_review(self):
        self.exercise(global_failure=True,repeat='evidence')
        self.assertFalse(self.submission_feedback)
        self.assertEqual(self.counts['audit-a-global'],2)

    def test_global_repair_handoff_retains_an_independent_local_nonpass(self):
        import graph_repair
        with self.assertRaises(graph_repair.Request) as caught:
            self.exercise(global_escalation='nl0-author:R002',both_local_fail=True,repeat='local',route_graph=True)
        rejection_files = [Path(folder)/'rejected-review.json' for folder in caught.exception.prior]
        scopes = {campaign.nl0.load(path)['scope'] for path in rejection_files if path.is_file()}
        self.assertEqual(scopes, {'R001','R002'})

    def test_global_revision_then_parallel_local_repair_merge(self):
        result=self.exercise(global_failure=True)
        self.assertEqual(self.counts['nl0-author'],2)
        self.assertEqual(self.counts['audit-a-global'],2)
        self.assertEqual(self.counts['nl0-author:R001'],1)
        self.assertEqual(self.counts['audit-a:R001'],2)
        self.assertEqual(self.counts['audit-a:R002'],1)
        first_local=next(i for i,row in enumerate(self.calls) if row[0].startswith('audit-a:'))
        self.assertGreater(first_local,next(i for i,row in enumerate(self.calls) if row[:2]==('audit-a-global',2)))
        final=json.loads(Path(result['graph']).read_text())
        self.assertIn('Local explanation completed.',final['inferences'][0]['argument'][0]['text'])

    def test_local_global_escalation_restores_global_role_and_rechecks_affected_packets(self):
        self.exercise(global_escalation=True)
        self.assertTrue(any(role=='nl0-author' and restored for role,n,restored in self.calls))
        self.assertGreaterEqual(self.counts['audit-a:R001'],2)
        self.assertEqual(self.serial.report()['active_model_stages'],0)
        [issue] = self.repair_reports[0]['issues']
        self.assertEqual(issue['location'],'/graph/inferences/0')
        review = campaign.nl0.load(self.root/'audit-a/local-0001-R001-0001/R001/stage/accepted.json')
        current = json.loads(issue['note'].split('\nCurrent independent Audit A diagnosis: ',1)[1])
        self.assertEqual(current['notes'],review['notes'])
        self.assertEqual(current['findings'],review['findings'])

    def test_local_repair_escalation_delivers_current_review_and_validates_packet_locations(self):
        def assignment(name, note, argument_suffix):
            directory=self.root/name
            source=directory/'case'
            loop.copy_source(harness_support.FIXTURES/'closed-addition',source)
            graph=campaign.nl0.load(source/'nl0.json')
            graph['inferences'][0]['argument'][0]['text']+=argument_suffix
            write(source/'nl0.json',graph)
            data=campaign.nl0.validate(source/'nl0.json',source/'spec.json')
            inputs=directory/'inputs';inputs.mkdir()
            write(inputs/'packet.json',campaign.nl0.packet(data,'R001'))
            write(inputs/'findings.json',{'notes':note})
            manifest(inputs)
            return ArtifactStage(directory/'stage','Repair the current assignment.',phase='nl0-local-repair',
                validator=loop.NodePatch(source,'R001',directory),inputs=inputs/'inputs.json',library=False)

        previous=assignment('previous','The claimed property lacks its domain.','')
        revised=assignment('revised','The domain is now fixed. The construction needs a witness.',' Restrict to the stated domain.')
        try:
            previous.dispatch('read_task_input',{'id':'findings.json','pointer':''})
            previous.dispatch('read_task_input',{'id':'packet.json','pointer':'/inference'})
            revision=revised.prepare_role_revision(previous)
            self.assertEqual(revision['changed_documents'],['findings.json','packet.json'])
            stale={'status':'GLOBAL_REPAIR_REQUIRED','explanation':'Add the missing domain.','locations':['/inference/argument/999']}
            rejected=revised.dispatch('submit_draft',{'artifact':stale})
            self.assertFalse(rejected['accepted'])
            self.assertIsNone(revised.validator.selected)
            self.assertIn('construction needs a witness',revised.task_inputs['findings.json'])
            current={**stale,'explanation':'Supply the construction witness for the current domain.',
                     'locations':['/inference/argument/0']}
            accepted=revised.dispatch('submit_draft',{'artifact':current})
            self.assertTrue(accepted['stage_complete'],accepted)
            self.assertEqual(revised.accepted,current)
        finally:
            previous.release_resources('USER_CANCELLED')
            revised.release_resources('USER_CANCELLED')

    def test_reviewers_and_repair_authors_share_n_active_slots_while_idle_roles_remain(self):
        self.exercise(both_local_fail=True)
        self.assertEqual(self.local.report()['observed_peak_model_stages'],2)
        for rid in ('R001','R002'):
            self.assertEqual(self.counts['nl0-author:'+rid],1)
            self.assertEqual(self.counts['audit-a:'+rid],2)

    def test_auto_review_and_repair_use_all_three_r_nodes(self):
        source=canonical_propositional_case(self.root/'three-node-source')
        self.local=concurrency.Budget(concurrency.resolve(),role='audit_r')
        self.exercise(source=source,both_local_fail=True)
        self.assertEqual(self.local.configuration['effective'],3)
        self.assertEqual(self.local.report()['observed_peak_model_stages'],3)
        for rid in ('R001','R002','R003'):
            self.assertEqual(self.counts['nl0-author:'+rid],1)
            self.assertEqual(self.counts['audit-a:'+rid],2)

    def test_auto_resizes_after_a_global_revision_removes_an_r_node(self):
        self.local=concurrency.Budget(concurrency.resolve(),role='audit_r')
        self.exercise(global_escalation=True,remove_blocked_node=True)
        self.assertEqual(self.local.configuration['effective'],1)
        self.assertEqual([c['effective'] for c in self.local.report()['configuration_history']],[None,2,1])

    def test_global_revision_can_remove_an_obsolete_blocked_node_and_finalize_current_graph(self):
        result=self.exercise(global_escalation=True,remove_blocked_node=True)
        self.assertEqual({r['id'] for r in json.loads(Path(result['graph']).read_text())['inferences']},{'R002'})
        stage=self.root/'audit-a/local-0001-R001-0001/R001/stage'
        self.assertEqual(json.loads((stage/'result.json').read_text())['status'],'BLOCKED')
        self.assertTrue(json.loads((stage/'role-completion.json').read_text())['superseded_by_accepted_revision'])

    def test_node_patch_cannot_change_public_interface_or_another_node(self):
        source=self.root/'source';loop.copy_source(harness_support.CORE/'tests/fixtures/closed-addition',source)
        validator=loop.NodePatch(source,'R001',self.root/'author')
        row=deepcopy(validator.original);row['inputs']=[]
        with self.assertRaisesRegex(ValueError,'Public node interface changed'):validator({'inference':row})
        with self.assertRaisesRegex(ValueError,'unexpected=.*other_node'):validator({'inference':validator.original,'other_node':{}})
        self.assertIsNone(validator.selected)


if __name__=='__main__':unittest.main()
