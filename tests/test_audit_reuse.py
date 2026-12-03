"""Synthetic inheritance controls. No actual model judgment is produced here."""
import harness_support
from audit_a_fixtures import AuditReuseFixture, synthetic_stage

from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
import hashlib
from pathlib import Path
import threading
from unittest.mock import patch
import unittest

import audit_a_campaign as a
import audit_reuse as reuse


class AuditReuseTests(AuditReuseFixture, unittest.TestCase):

    def test_same_scope_objections_precede_mixed_batch_skip_in_either_history_order(self):
        for verdict in ('FAIL','UNVERIFIED'):
            with self.subTest(verdict=verdict):
                adverse=self.root/('adverse-'+verdict)
                a.prepare(self.old,self.problem,adverse)
                _,raw=synthetic_stage(adverse/'global',global_verdict=verdict)
                row=raw['target_review']
                row['notes']='The actual historical objection.'
                if verdict=='FAIL':
                    loc='spec.json#/full_target'
                    raw['findings']=[{'verdict':'FAIL','explanation':row['notes'],'locations':[loc],
                                      'quotation':{'location':loc,'text':self.data[2]['full_target']}}]
                a.write(adverse/'global/stage/accepted.json',raw)
                for i,history in enumerate(((self.campaign,adverse),(adverse,self.campaign))):
                    out=self.root/f'recheck-{verdict}-{i}'
                    plan=a.prepare(self.new,self.problem,out,reuse_from=history)
                    self.assertEqual(plan['jobs'][0]['required_scopes'],['target'])
                    self.assertIn('structure',plan['inherited'])
                    self.assertIn('packet:R001',plan['inherited'])
                    evidence=out/'global/review-objections.json'
                    self.assertIn(row, [item['judgment'] for item in a.nl0.load(evidence)['target']])
                    inputs={p['id']:p['sha256'] for p in a.nl0.load(out/'global/inputs.json')['inputs']}
                    self.assertEqual(inputs[evidence.name],reuse.sha(evidence))
                if verdict=='FAIL':
                    # A mixed batch cannot seed an otherwise independent positive item.
                    self.assertNotIn('structure',reuse.select(self.data,[adverse]))

                synthetic_stage(out/'global')
                index=reuse.ReviewIndex(self.data[2]['case_id'],[self.campaign,adverse,out])
                self.assertNotIn('target',index.select(self.data))
                index.extend_current([out])
                fresh=index.select(self.data)['target']
                self.assertEqual(fresh['campaign'],str(out))
                evidence.write_text('{}')
                with self.assertRaisesRegex(ValueError,'Current Audit A objection input changed'):
                    index.select(self.data)

    def test_public_structure_objection_survives_an_unrelated_body_edit(self):
        adverse=self.root/'public-edge-objection';a.prepare(self.old,self.problem,adverse)
        _,raw=synthetic_stage(adverse/'global')
        raw['structure_review'].update(verdict='FAIL',notes='An assigned input edge is insufficient.',
                                       locations=['nl0.json#/inferences/1/inputs'])
        a.write(adverse/'global/stage/accepted.json',raw)
        graph=a.nl0.load(self.new/'nl0.json')
        graph['inferences'][0]['argument'][0]['text']+=' The same symmetry calculation.'
        a.write(self.new/'nl0.json',graph)
        new=a.nl0.validate(self.new/'nl0.json',self.new/'spec.json')
        self.assertEqual(a.public_scope_digest(self.data),a.public_scope_digest(new))
        hits=reuse.select(new,[self.campaign,adverse])
        self.assertNotIn('structure',hits)
        self.assertIn('target',hits)

    def test_contextual_source_objection_vetoes_standalone_only_on_exact_graph(self):
        from basis_fixtures import add_external_applications, artifact, dependency
        from frozen_graph import shape
        from nl0_review_loop import copy_source

        graph=a.nl0.load(self.new/'nl0.json')
        source=self.new/'citation.txt';source.write_text('For every natural number a, a+0=a.\n')
        add_external_applications(graph,artifact(dependency(category=2)),[{'path':source.name,'sha256':reuse.sha(source)}])
        a.nl0.usage.bind(graph,{e['path'] for e in self.data[2]['inputs']})
        a.write(self.new/'nl0.json',graph)
        coarse=self.root/'coarse';copy_source(self.new,coarse)
        a.write(coarse/'nl0.json',{**graph,**shape(graph)})
        positive=self.root/'positive'
        a.prepare(coarse,self.problem,positive,foundation_only=True)
        _,raw=synthetic_stage(positive/'global')
        row={'verdict':'PASS','notes':'Independent statement review.','locations':['nl0.json#/propositions/0/statement']}
        raw['source_reviews']['E001']={**row,'citation_checks':{k:row for k in a.nl0.EXTERNAL_CHECKS}}
        a.write(positive/'global/stage/accepted.json',raw)

        original=self.root/'original';copy_source(self.new,original)
        adverse=self.root/'adverse';a.prepare(original,self.problem,adverse)
        _,raw=synthetic_stage(adverse/'global')
        row={**row,'verdict':'FAIL','notes':'The statement needs a bridge.','locations':['nl0.json#/inferences/1/argument']}
        raw['source_reviews']['E001']={**row,'citation_checks':{k:row for k in a.nl0.EXTERNAL_CHECKS}}
        a.write(adverse/'global/stage/accepted.json',raw)
        complete=self.root/'complete';a.prepare(original,self.problem,complete)
        _,accepted=synthetic_stage(complete/'global')
        passing={**row,'verdict':'PASS'}
        accepted['source_reviews']['E001']={**passing,'citation_checks':{k:passing for k in a.nl0.EXTERNAL_CHECKS}}
        a.write(complete/'global/stage/accepted.json',accepted)
        _,local=synthetic_stage(adverse/'R002',local_verdict='FAIL')
        packet=a.nl0.load(adverse/'R002/packet.json')
        check=next(iter(local['checks'].values()))
        local['external_applications']={app['id']:{**check,'input':'E001','bindings_review':check,
            'hypothesis_reviews':[],'conclusion_review':check,'bridges':[]} for app in packet['inference']['applications']}
        a.write(adverse/'R002/stage/accepted.json',local)
        current=a.nl0.validate(self.new/'nl0.json',self.new/'spec.json')
        self.assertIn('source:E001',reuse.select(current,[positive]))
        self.assertIn('source:E001',reuse.select(current,[complete]))
        for verdict in ('FAIL','UNVERIFIED'):
            with self.subTest(verdict=verdict):
                adverse_row={**row,'verdict':verdict}
                a.write(adverse/'global/stage/accepted.json',{**raw,'source_reviews':{'E001':{
                    **adverse_row,'citation_checks':{k:adverse_row for k in a.nl0.EXTERNAL_CHECKS}}}})
                for prior in (positive,complete):
                    for history in ((prior,adverse),(adverse,prior)):
                        self.assertNotIn('source:E001',reuse.select(current,history))

        # A finding on a consumer alone cannot revoke the citation judgment.
        a.write(adverse/'global/stage/accepted.json',{**raw,'source_reviews':{'E001':{
            **row,'verdict':'PASS','citation_checks':{k:{**row,'verdict':'PASS'} for k in a.nl0.EXTERNAL_CHECKS}}}})
        self.assertIn('source:E001',reuse.select(current,[positive,adverse]))
        a.write(adverse/'global/stage/accepted.json',raw)

        graph['inferences'][0]['argument'][0]['text']+=' The same symmetry calculation.'
        a.write(self.new/'nl0.json',graph)
        changed=a.nl0.validate(self.new/'nl0.json',self.new/'spec.json')
        self.assertIn('source:E001',reuse.select(changed,[positive,adverse]))

    def test_optional_corruption_colds_only_verified_scope_or_the_whole_unknown_set(self):
        adverse=self.root/'corrupt-packet'
        a.prepare(self.old,self.problem,adverse)
        synthetic_stage(adverse/'R001')
        (adverse/'R001/stage/accepted.json').write_text('{')
        out=self.root/'limited'
        plan=a.prepare(self.new,self.problem,out,reuse_from=[self.campaign,adverse])
        self.assertNotIn('packet:R001',plan['inherited'])
        self.assertIn('packet:R002',plan['inherited'])
        self.assertIn('target',plan['inherited'])
        self.assertIn('packet:R001',str(plan['reuse_diagnostics']))

        (adverse/'campaign.json').unlink()
        index=reuse.ReviewIndex(self.data[2]['case_id'],[self.campaign,adverse])
        cold=self.root/'cold';plan=a.prepare(self.new,self.problem,cold,review_index=index)
        self.assertFalse(plan['inherited'])
        self.assertIn('campaign.json',str(plan['reuse_diagnostics']))
        synthetic_stage(cold/'R001')
        index.extend_current([cold])
        self.assertEqual(set(index.select(self.data)),{'packet:R001'})
        with self.assertRaises(FileNotFoundError):
            reuse.ReviewIndex(self.data[2]['case_id']).extend([adverse],optional=False)

    def test_selected_receipt_corruption_stays_an_evidence_failure(self):
        out=self.root/'selected'
        plan=a.prepare(self.new,self.problem,out,reuse_from=[self.campaign])
        selected=plan['inherited']['target']
        (self.new/selected['path']).write_text('{}')
        with self.assertRaisesRegex(ValueError,'Stale or escaping'):
            a.global_acceptance(out)

    def test_prepare_one_hundred_packets_reads_a_hundred_prior_campaigns_once(self):
        graph = a.nl0.load(self.new/'nl0.json')
        first, last = graph['inferences']
        middle = graph['propositions'][1]
        graph['propositions'] = [graph['propositions'][0], *[
            {**middle, 'id':f'N{i:03}'} for i in range(1,100)], graph['propositions'][-1]]
        steps = [first]
        for i in range(2,100):
            premise = f'N{i-1:03}'
            steps.append({**first, 'id':f'R{i:03}', 'inputs':[premise], 'output':f'N{i:03}',
                'argument':[{**first['argument'][0], 'uses':[premise], 'text':f'{premise} gives b=a.'}]})
        last = deepcopy(last); last['id']='R100'; last['inputs']=['N099']
        last['locals'][0]['scope']='R100/argument'
        last['argument'][1]['uses']=['N099']
        last['argument'][1]['text']=last['argument'][1]['text'].replace('N001','N099')
        graph['inferences']=[*steps,last]; a.write(self.new/'nl0.json',graph)
        data=a.nl0.validate(self.new/'nl0.json',self.new/'spec.json')
        prior=[]; jobs=[]
        for rid in data[4]:
            folder=self.root/'past'/rid; folder.mkdir(parents=True)
            packet=folder/rid; packet.mkdir(); job={'id':rid,'library':False}; jobs.append(job)
            a.write(folder/'campaign.json',{'case':str(self.new),'spec':a.bind(self.new/'spec.json'),
                'graph':a.bind(self.new/'nl0.json'),'jobs':[job]})
            a.write(packet/'packet.json',a.nl0.packet(data,rid)); synthetic_stage(packet)
            prior.append(folder)
        gate=self.root/'global-acceptance.json'; a.write(gate,{'accepted':True,
            'source':{k:data[0][k] for k in ('graph_sha256','spec_sha256')},
            'public_scope_sha256':a.public_scope_digest(data)})
        gate_receipt=a.bind(gate)
        with patch.object(reuse,'load',wraps=reuse.load) as reads, patch.object(a.nl0,'validate',wraps=a.nl0.validate) as validates:
            index=reuse.ReviewIndex(data[2]['case_id'],prior)
            for job in jobs:
                rid=job['id']; prepared=a.prepare_packet(self.new,self.root/'next'/rid,rid,
                    data=data,review_index=index,global_gate=gate_receipt)
                self.assertEqual(prepared['jobs'],[job])
                self.assertEqual(list(prepared['inherited']),['packet:'+rid])
            self.assertEqual(sum(c.args[0].name=='campaign.json' for c in reads.call_args_list),100)
            self.assertEqual(validates.call_count,1)
        changed=deepcopy(data);changed[0]['graph_sha256']='wrong';changed[4]['R002']['inputs']=['H001']
        with self.assertRaisesRegex(ValueError,'different public graph'):
            a.prepare_packet(self.new,self.root/'unrelated','R002',
                data=changed,review_index=index,global_gate=gate_receipt)

    def test_concurrent_evidence_publication_never_exposes_a_partial_file(self):
        source=self.root/'large-evidence';source.write_bytes(b'evidence'*10000)
        target=self.root/'shared-cache';digest=hashlib.sha256(source.read_bytes()).hexdigest()
        writers=threading.Barrier(5);release=threading.Event()
        def copying(src,dst):
            Path(dst).write_bytes(b'partial')
            writers.wait(timeout=5);release.wait(timeout=5)
            Path(dst).write_bytes(Path(src).read_bytes())
        with patch.object(reuse.shutil,'copyfile',copying),ThreadPoolExecutor(max_workers=4) as pool:
            futures=[pool.submit(reuse.publish_evidence,source,target,digest) for _ in range(4)]
            try:
                writers.wait(timeout=5)
                self.assertFalse(target.exists(),'Readers must not see any in-progress copy')
            finally:release.set()
            for future in futures:future.result(timeout=5)
        self.assertEqual(target.read_bytes(),source.read_bytes())
        self.assertFalse(list(self.root.glob('.evidence-*')))


    def test_unrelated_graph_change_reuses_only_identical_item_context(self):
        graph=a.nl0.load(self.new/'nl0.json');graph['inferences'][1]['argument'][0]['text']+=' This is the same local additive-identity calculation.'
        a.write(self.new/'nl0.json',graph)
        data=a.nl0.validate(self.new/'nl0.json',self.new/'spec.json')
        hits=reuse.select(data,[self.campaign])
        self.assertIn('packet:R001',hits);self.assertNotIn('packet:R002',hits);self.assertIn('structure',hits)
        inherited=reuse.materialize(hits['packet:R001'],self.new)
        checked=reuse.validate(self.new,inherited,data,'packet:R001')
        self.assertNotEqual(checked['previous_packet_sha256'],a.nl0.packet(data,'R001')['packet_sha256'])
        record=reuse.read_binding(self.new,inherited)[0]
        self.assertIn('Warm',record['cost_policy'])

    def test_changed_assumptions_domains_logic_inputs_output_or_scope_miss(self):
        hit=reuse.select(self.data,[self.campaign])['packet:R001']
        inherited=reuse.materialize(hit,self.new)
        changes=[lambda d:d[2]['parameters'][0].update(type='integer'),
                 lambda d:d[2]['hypotheses'][0].update(statement='a=b and a=0.'),
                 lambda d:d[2]['logic'].update(classical=True),
                 lambda d:d[2]['pins'].update(mathlib_commit='changed'),
                 lambda d:d[4]['R001']['argument'][0].update(text='Different inference.'),
                 lambda d:d[3]['H001'].update(statement='a=b and b=0.'),
                 lambda d:d[3]['N001'].update(statement='b=a and a=0.')]
        for change in changes:
            data=deepcopy(self.data);change(data)
            with self.assertRaisesRegex(ValueError,'context changed'):reuse.validate(self.new,inherited,data,'packet:R001')

    def test_changed_relevant_definition_guard_invalidates(self):
        data=deepcopy(self.data)
        data[5]['D001']={'id':'D001','symbol':'z','definition':'z=0.','type':'natural number','depends_on':[],'requires':[], 'binders':[],'objects':['0']}
        data[3]['H001']['definitions']=['D001']
        # The fixture closure was captured over the original definition map;
        # reconstruct the evidence-backed view before comparing guarded data.
        spec=deepcopy(data[2]);spec['definitions']=[data[5]['D001']]
        a.write(self.new/'spec.json',spec)
        graph=deepcopy(data[1]);graph['spec_sha256']=reuse.sha(self.new/'spec.json');a.write(self.new/'nl0.json',graph)
        guarded=reuse.data_from_files(self.new/'nl0.json',self.new/'spec.json')
        before=reuse.context(guarded,'packet:R001')
        guarded[5]['D001']['requires']=['H001']
        self.assertNotEqual(before,reuse.context(guarded,'packet:R001'))

    def test_changed_provenance_evidence_or_judgment_cannot_pass(self):
        hit=reuse.select(self.data,[self.campaign])['packet:R001'];inherited=reuse.materialize(hit,self.new)
        raw=reuse.raw_from_binding(self.new,inherited)
        row={'verdict':'PASS','notes':raw['notes'],'checks':raw['checks']}
        reuse.validate(self.new,inherited,self.data,'packet:R001',row)
        changed=deepcopy(row);changed['notes']='A different judgment.'
        with self.assertRaisesRegex(ValueError,'notes changed'):reuse.validate(self.new,inherited,self.data,'packet:R001',changed)
        record,paths=reuse.read_binding(self.new,inherited);paths['raw'].write_text('{}')
        with self.assertRaisesRegex(ValueError,'Stale'):reuse.validate(self.new,inherited,self.data,'packet:R001')

    def test_identity_or_rule_mismatch_never_qualifies(self):
        path=self.campaign/'R001/stage/result.json';result=a.nl0.load(path)
        result['exposure']['configured_model']='wrong-model';a.write(path,result)
        self.assertNotIn('packet:R001',reuse.select(self.data,[self.campaign]))
        path=self.campaign/'R002/stage/execution-manifest.json';manifest=a.nl0.load(path)
        manifest['rule_documents']['nl0/references/audit-a.md']='changed';a.write(path,manifest)
        self.assertNotIn('packet:R002',reuse.select(self.data,[self.campaign]))

    def test_complete_recovered_review_is_reused_with_fault_measurement_preserved(self):
        path=self.campaign/'R001/stage/result.json';result=a.nl0.load(path)
        result.update(transport='native-codex-stdio-v1',execution_health='FAULT',temporary_workspace_removed=True,
            transport_health={'status':'FAULT','faults':[{'kind':'NATIVE_PROVIDER_ERROR',
                'details':{'codexErrorInfo':'serverOverloaded'}}],'uncertainty':[]})
        a.write(path,result)
        hit=reuse.select(self.data,[self.campaign])['packet:R001']
        self.assertFalse(hit['measurement']['execution_qualified'])
        self.assertFalse(hit['measurement']['measurement_valid'])
        inherited=reuse.materialize(hit,self.new)
        reuse.validate(self.new,inherited,self.data,'packet:R001')
        for field,value in [('execution_fault','Local controller failure'),('isolation_violation',True)]:
            changed={**result,field:value};a.write(path,changed)
            self.assertNotIn('packet:R001',reuse.select(self.data,[self.campaign]))

    def test_reused_packet_receipt_is_accepted_only_with_checked_inheritance(self):
        hits=reuse.select(self.data,[self.campaign]);inheritance=reuse.materialize(hits['packet:R001'],self.new)
        receipt=a.nl0.closure.audit_template(self.data,a.nl0.CHECKS,a.nl0.EXTERNAL_CHECKS,'nl0.json','spec.json')
        raw=hits['packet:R001']['row'];row=receipt['inference_reviews']['R001']
        row.update(verdict='PASS',notes=raw['notes'],inheritance=inheritance)
        record=reuse.read_binding(self.new,inheritance)[0]
        evidence=[inheritance,*record['previous'].values()];row['evidence']=evidence
        row['checks']={key:{**value,'evidence':evidence} for key,value in raw['checks'].items()}
        row['replay'].update(mode='fresh_packet_only',carrier='synthetic fixture only',
            read_materials=['packet:'+raw['packet_sha256']])
        path=self.new/'diagnostic-audit.json';a.write(path,receipt)
        result=a.nl0.validate(self.new/'nl0.json',self.new/'spec.json',path,allow_unresolved=True)[0]
        self.assertFalse(result['current_standard_receipt_valid'])
        self.assertNotIn('R001',{r['review'] for r in result['unresolved_reviews']})
        row['checks']['argument']['notes']='Changed actual review.';a.write(path,receipt)
        with self.assertRaisesRegex(ValueError,'notes changed'):
            a.nl0.validate(self.new/'nl0.json',self.new/'spec.json',path,allow_unresolved=True)

    def test_partial_source_preparation_exposes_only_remaining_work(self):
        graph=a.nl0.load(self.new/'nl0.json');graph['inferences'][1]['argument'][0]['text']+=' Same declared local calculation.'
        a.write(self.new/'nl0.json',graph)
        out=self.root/'next';plan=a.prepare(self.new,self.problem,out,reuse_from=[self.campaign])
        self.assertEqual(plan['jobs'][0]['required_scopes'],[])
        self.assertIn('packet:R001',plan['inherited'])
        ids={r['id'] for r in a.nl0.load(out/'global/inputs.json')['inputs']}
        self.assertNotIn('accepted.json',ids);self.assertIn('review-selection.json',ids)

    def test_changed_public_graph_edge_invalidates_global_structure(self):
        before=reuse.context(self.data,'structure',structure_policy='public_graph')
        data=deepcopy(self.data);data[1]['inferences'][1]['inputs']=[]
        self.assertNotEqual(before,reuse.context(data,'structure',structure_policy='public_graph'))

    def test_full_audit_rereviews_target_when_only_a_hypothesis_definition_changes(self):
        spec=a.nl0.load(self.old/'spec.json')
        graph=a.nl0.load(self.old/'nl0.json')
        spec['definitions']=[{'id':'D001','symbol':'eligible','type':'predicate on the given numbers',
            'definition':'Eligibility is automatic.','depends_on':[],'requires':[],'binders':[],'objects':[]}]
        next(p for p in graph['propositions'] if p['id']=='H001')['definitions']=['D001']
        a.write(self.old/'spec.json',spec)
        a.write(self.old/'nl0.json',{**graph,'spec_sha256':reuse.sha(self.old/'spec.json')})
        campaign=self.root/'full'
        a.prepare(self.old,self.problem,campaign)
        _, raw=synthetic_stage(campaign/'global')
        raw['definition_reviews']['D001']={**raw['target_review'],'locations':['spec.json#/definitions/0']}
        a.write(campaign/'global/stage/accepted.json',raw)
        index=reuse.ReviewIndex(spec['case_id'],[campaign])
        original=a.nl0.validate(self.old/'nl0.json',self.old/'spec.json')
        self.assertIn('target',index.select(original))
        spec['definitions'][0]['definition']='Eligibility means that the given number is at least two.'
        a.write(self.new/'spec.json',spec)
        a.write(self.new/'nl0.json',{**graph,'spec_sha256':reuse.sha(self.new/'spec.json')})
        plan=a.prepare(self.new,self.problem,self.root/'recheck',review_index=index)
        self.assertIn('target',plan['jobs'][0]['required_scopes'])
        self.assertIn('definition:D001',plan['jobs'][0]['required_scopes'])
        self.assertNotIn('target',plan['inherited'])

    def test_foundation_target_reuses_canonical_evidence_but_rereviews_changed_assumptions(self):
        from frozen_graph import shape

        spec=a.nl0.load(self.old/'spec.json')
        graph=shape(a.nl0.load(self.old/'nl0.json'))
        graph.update(format_version=2,case_id=spec['case_id'])
        problem=self.problem/'problem.md'
        problem.write_text(spec['full_target']+'\n')
        spec['inputs']=[{'path':problem.name,'sha256':reuse.sha(problem)}]
        definition={'type':'predicate on natural numbers','requires':[],'binders':[],'objects':[]}
        spec['definitions']=[
            {**definition,'id':'D001','symbol':'admissible','definition':'The number is eligible.',
             'depends_on':['D002']},
            {**definition,'id':'D002','symbol':'eligible','definition':'The number is at least one.',
             'depends_on':[]},
        ]
        graph['propositions'][0]['definitions']=['D001']

        def save(directory, spec, graph):
            (directory/problem.name).write_bytes(problem.read_bytes())
            a.write(directory/'spec.json',spec)
            a.write(directory/'nl0.json',{**graph,'spec_sha256':reuse.sha(directory/'spec.json')})
            return a.nl0.validate(directory/'nl0.json',directory/'spec.json',global_only=True)

        original=save(self.old,spec,graph)
        campaign=self.root/'target-scope'
        a.prepare(self.old,self.problem,campaign,foundation_only=True)
        directory=campaign/'global'
        prompt=' '.join((directory/'prompt.txt').read_text().split())
        self.assertIn('Do not cite review-selection.json or global-overview.json in locations.',prompt)
        self.assertIn('cite the exact passage or edge',prompt)
        self.assertIn('Do not cite the entire spec.json#/definitions table.',prompt)
        self.assertIn("Review the graph's connections and the route to P in structure_review.",prompt)
        self.assertIn('last R that proves P. Keep those judgments out of target_review.',prompt)
        _,raw=synthetic_stage(directory)
        target=raw['target_review']
        target['locations']=['problem.md:1-1','spec.json#/hypotheses','nl0.json#/propositions/0',
                             'nl0.json#/propositions/2','spec.json#/definitions/0','spec.json#/definitions/1']
        raw['definition_reviews']={d['id']:{**target,'locations':[f'spec.json#/definitions/{i}']}
                                   for i,d in enumerate(spec['definitions'])}
        receipt=directory/'stage/accepted.json'
        a.write(receipt,raw)
        index=reuse.ReviewIndex(spec['case_id'],[campaign])

        rewired=deepcopy(graph)
        rewired['inferences'][-1]['inputs'].append('H001')
        data=save(self.new,spec,rewired)
        hit=index.select(data,['target'])['target']
        inherited=reuse.materialize(hit,self.new)
        reuse.validate(self.new,inherited,data,'target')

        for change in ('hypothesis','target','indirect definition'):
            with self.subTest(change=change):
                changed_spec,changed_graph=deepcopy(spec),deepcopy(rewired)
                if change=='hypothesis':
                    changed_spec['hypotheses'][0]['statement']='a=b and a is positive.'
                    changed_graph['propositions'][0]['statement']=changed_spec['hypotheses'][0]['statement']
                elif change=='target':
                    changed_spec['conclusion']='a+0=b+0.'
                    changed_spec['full_target']='For natural numbers a and b, if a=b, then a+0=b+0.'
                    next(row for row in changed_graph['propositions'] if row['id']=='P')['statement']=changed_spec['conclusion']
                else:
                    changed_spec['definitions'][1]['definition']='The number is at least two.'
                data=save(self.new,changed_spec,changed_graph)
                self.assertNotIn('target',index.select(data,['target']))

        for citation in ('review-selection.json#/required_scopes','global-overview.json#/graph_hypotheses','spec.json#/definitions',
                         'nl0.json#/inferences/0'):
            with self.subTest(citation=citation):
                raw['target_review']={**target,'locations':[*target['locations'],citation]}
                a.write(receipt,raw)
                self.assertNotIn('target',reuse.ReviewIndex(spec['case_id'],[campaign]).select(original,['target']))

    def test_guard_interpretation_invalidates_source_and_definition_but_keeps_unrelated_review(self):
        from basis_fixtures import add_external_applications, artifact, dependency
        from frozen_graph import shape

        graph=a.nl0.load(self.old/'nl0.json')
        spec=a.nl0.load(self.old/'spec.json')
        definition={'type':'predicate on the given numbers','binders':[],'objects':[],'depends_on':[]}
        spec['definitions']=[{**definition,'id':'D001','symbol':'construction','definition':'A guarded construction.',
                              'requires':['H001']},
                             {**definition,'id':'D002','symbol':'eligible','definition':'Eligibility is automatic.',
                              'requires':[]},
                             {**definition,'id':'D003','symbol':'independent','definition':'An independent convention.',
                              'requires':[]}]
        source=self.old/'citation.txt'
        source.write_text('For every natural number a, a+0=a.\n')
        add_external_applications(graph,artifact(dependency(category=2)),[{'path':source.name,'sha256':reuse.sha(source)}])
        indexed={p['id']:p for p in graph['propositions']}
        indexed['E001']['definitions']=['D001']
        indexed['H001']['definitions']=['D002']
        indexed['P']['definitions']=['D003']
        graph['inferences'][-1]['inputs'].append('H001')
        graph={**graph,**shape(graph)}
        a.write(self.old/'spec.json',spec)
        a.write(self.old/'nl0.json',{**graph,'spec_sha256':reuse.sha(self.old/'spec.json')})
        campaign=self.root/'ground'
        a.prepare(self.old,self.problem,campaign,foundation_only=True)
        directory=campaign/'global'
        _,raw=synthetic_stage(directory)
        row={'verdict':'PASS','notes':'Located synthetic judgment.','locations':['spec.json#/definitions/0']}
        source_index=next(i for i,p in enumerate(graph['propositions']) if p['id']=='E001')
        source_row={**row,'locations':[f'nl0.json#/propositions/{source_index}/statement']}
        raw['source_reviews']['E001']={**source_row,'citation_checks':{k:source_row for k in a.nl0.EXTERNAL_CHECKS}}
        for i,d in enumerate(spec['definitions']):
            raw['definition_reviews'][d['id']]={**row,'locations':[f'spec.json#/definitions/{i}']}
        a.write(directory/'stage/accepted.json',raw)
        old=a.nl0.validate(self.old/'nl0.json',self.old/'spec.json',global_only=True)
        index=reuse.ReviewIndex(spec['case_id'],[campaign])
        hit=index.select(old)['source:E001']
        receipt=reuse.materialize(hit,self.new)
        (self.new/'citation.txt').write_bytes(source.read_bytes())
        spec['definitions'][1]['definition']='Eligibility requires the number to be positive.'
        a.write(self.new/'spec.json',spec)
        a.write(self.new/'nl0.json',{**graph,'spec_sha256':reuse.sha(self.new/'spec.json')})
        plan=a.prepare(self.new,self.problem,self.root/'guard-recheck',review_index=index,foundation_only=True)
        self.assertEqual(set(plan['jobs'][0]['required_scopes']),{'target','source:E001','definition:D001','definition:D002'})
        self.assertIn('definition:D003',plan['inherited'])
        changed=a.nl0.validate(self.new/'nl0.json',self.new/'spec.json',global_only=True)
        with self.assertRaisesRegex(ValueError,'mathematical context changed'):
            reuse.validate(self.new,receipt,changed,'source:E001')

        # An already published v2 receipt remains readable. It cannot supply a new judgment.
        selection=directory/'review-selection.json'
        a.write(selection,{**reuse.load(selection),'context_policy':reuse.LEGACY_SCOPED_VERSION})
        manifest=directory/'stage/execution-manifest.json'
        documents=reuse.load(manifest)
        documents['task_documents'][selection.name]=reuse.sha(selection)
        a.write(manifest,documents)
        old_hash=reuse.hashed(reuse.context(old,'source:E001',review_scope='standalone',
                                         scoped_version=reuse.LEGACY_SCOPED_VERSION))
        binding=reuse.materialize({**hit,'context_sha256':old_hash},self.new)
        path=self.new/binding['path']
        a.write(path,{**reuse.load(path),'version':reuse.LEGACY_SCOPED_VERSION})
        binding['sha256']=reuse.sha(path)
        self.assertEqual(reuse.validate(self.new,binding,old,'source:E001')['record']['version'],reuse.LEGACY_SCOPED_VERSION)
        self.assertNotIn('source:E001',reuse.select(old,[campaign]))

    def test_source_fidelity_context_does_not_depend_on_consumer_proof_text(self):
        data=deepcopy(self.data)
        data[3]['M001']={'id':'M001','kind':'mathlib','statement':'Synthetic source context only.',
            'definitions':[],'source':{'declaration':'Nat.add_comm','signature':'synthetic full type'}}
        before=reuse.context(data,'source:M001')
        packet_before=reuse.context(data,'packet:R001')
        data[4]['R001']['argument'][0]['text']+=' A changed local argument.'
        self.assertEqual(before,reuse.context(data,'source:M001'))
        self.assertNotEqual(packet_before,reuse.context(data,'packet:R001'))
        data[3]['M001']['source']['signature']='a changed source contract'
        self.assertNotEqual(before,reuse.context(data,'source:M001'))

    def test_new_source_review_scope_ignores_consumers_only_for_standalone_evidence(self):
        from basis_fixtures import add_external_applications, artifact, dependency

        graph=a.nl0.load(self.old/'nl0.json')
        spec=a.nl0.load(self.old/'spec.json')
        spec['definitions']=[{'id':'D019','symbol':'d','definition':'The value a+0.','type':'natural number',
                              'depends_on':[],'requires':[],'binders':[],'objects':['a','0']}]
        a.write(self.old/'spec.json',spec)
        graph['spec_sha256']=reuse.sha(self.old/'spec.json')
        graph['inferences'][1]['definitions']=['D019']
        source=self.old/'citation.txt';source.write_text('For every natural number a, a+0=a.\n')
        add_external_applications(graph,artifact(dependency(category=2)),[{'path':source.name,'sha256':reuse.sha(source)}])
        a.nl0.usage.bind(graph,{r['path'] for r in self.data[2]['inputs']})
        a.write(self.old/'nl0.json',graph)
        ground,complete=self.root/'ground',self.root/'complete'
        for folder,early in ((ground,True),(complete,False)):
            if early:
                from frozen_graph import shape
                a.write(self.old/'nl0.json',{**graph,**shape(graph)})
            else:
                a.write(self.old/'nl0.json',graph)
            plan=a.prepare(self.old,self.problem,folder,foundation_only=early)
            # Keep the exact reviewed files alive after preparing the detailed version.
            from shutil import copytree
            snapshot=folder/'source';copytree(self.old,snapshot)
            plan.update(graph=a.bind(snapshot/'nl0.json'),spec=a.bind(snapshot/'spec.json'),case=str(snapshot))
            a.write(folder/'campaign.json',plan)
            _,raw=synthetic_stage(folder/'global')
            row={'verdict':'PASS','notes':'Synthetic located source review.',
                 'locations':(['nl0.json#/propositions/0/statement'] if early else
                              ['nl0.json#/inferences/1','spec.json#/definitions/0/definition'])}
            raw['source_reviews']['E001']={**row,'citation_checks':{k:row for k in a.nl0.EXTERNAL_CHECKS}}
            if not early:
                raw['definition_reviews']['D019']={**row,'locations':['spec.json#/definitions/0/definition']}
            stage=folder/'global/stage'
            a.write(stage/'accepted.json',raw)
            manifest=a.nl0.load(stage/'execution-manifest.json')
            manifest['task_documents']['review-selection.json']=reuse.sha(folder/'global/review-selection.json')
            a.write(stage/'execution-manifest.json',manifest)
        with self.assertRaisesRegex(ValueError,'cannot issue complete Audit A'):
            a.collect(ground,None)
        full=a.nl0.validate(self.old/'nl0.json',self.old/'spec.json')
        contextual=reuse.select(full,[complete])['source:E001']
        receipt=reuse.materialize(contextual,self.new)
        self.assertEqual(reuse.read_binding(self.new,receipt)[0]['review_scope'],'contextual')
        reuse.validate(self.new,receipt,full,'source:E001')
        changed_def=deepcopy(spec)
        changed_def['definitions'][0]['definition']='The value b+0.'
        a.write(self.old/'spec.json',changed_def)
        changed_graph={**graph,'spec_sha256':reuse.sha(self.old/'spec.json')}
        a.write(self.old/'nl0.json',changed_graph)
        self.assertNotIn('source:E001',reuse.select(a.nl0.validate(self.old/'nl0.json',self.old/'spec.json'),[complete]))
        a.write(self.old/'spec.json',spec)
        changed=deepcopy(graph)
        changed['inferences'][1]['id']='R159'
        changed['inferences'][1]['locals'][0]['scope']='R159/argument'
        for prop in changed['propositions']:
            prop.get('usage',{}).pop('inferences',None)
        a.nl0.usage.bind(changed,{r['path'] for r in self.data[2]['inputs']})
        a.write(self.old/'nl0.json',changed)
        renumbered=a.nl0.validate(self.old/'nl0.json',self.old/'spec.json')
        self.assertNotIn('source:E001',reuse.select(renumbered,[complete]))
        scoped=reuse.select(renumbered,[ground])['source:E001']
        receipt=reuse.materialize(scoped,self.new)
        self.assertEqual(reuse.validate(self.new,receipt,renumbered,'source:E001')['record']['review_scope'],'standalone')
        self.assertNotIn('structure',reuse.select(renumbered,[ground]))


if __name__=='__main__':unittest.main()
