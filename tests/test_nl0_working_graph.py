"""Independent boundaries for working NL0 revisions and protected mathematical inputs."""
from copy import deepcopy
from pathlib import Path
import json
import shutil
import tempfile
import unittest

import harness_support as support
from basis_fixtures import active_artifact,add_external_applications,artifact,checked_context,dependency
from controller_common import bind,manifest,write
import basis_graph
import frozen_graph as fg
import graph_repair
import nl0


class RevisionBudgets(unittest.TestCase):
    def test_ninth_local_and_audit_repairs_proceed_to_delivery(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        import runtime_snapshot
        import workflow_execution

        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw).resolve()
            package=root/'workflow'
            shutil.copytree(support.CORE/'workflow',package)
            shutil.copyfile(package/'test_adapters.py',package/'adapters.py')
            cases=[('nine-local-repairs',9,0),('nine-audit-repairs',0,9),('eight-local-then-audit',8,1)]
            for label,local,audit in cases:
                with self.subTest(case=label):
                    run=root/label
                    run.mkdir()
                    job={'root':str(run),'track':'nl0'}
                    case=SimpleNamespace(failure=None,result={'outcome':'audited'})
                    ref={'path':label,'sha256':'a'*64}
                    with (patch.object(runtime_snapshot,'root_for',return_value=root),
                          patch.object(workflow_execution,'block_module',return_value=SimpleNamespace(Case=lambda *_:case)),
                          patch.object(workflow_execution,'bind',return_value=ref)):
                        self.assertEqual(workflow_execution.run(job,None,None,None),case.result)
                    nodes=[step['node'] for step in nl0.load(run/'protocol/work/state.json')['trace']]
                    self.assertEqual(nodes.count('nl0-local/revise-graph'),local)
                    self.assertEqual(nodes.count('nl0-local/revise-audit-graph'),audit)


class WorkingGraphTests(unittest.TestCase):
    def setUp(self):
        self.registry=active_artifact(artifact(dependency(category=4)))
        self.seed=self.registry['global_graph']
        self.source=support.TESTS/'fixtures/closed-addition'

    def test_foundation_retry_presents_the_latest_candidate_but_checks_against_the_selected_graph(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        class InputsPrepared(Exception):
            pass

        spec, graph = (nl0.load(self.source/name) for name in ('spec.json','nl0.json'))
        graph=fg.shape(graph)
        outline=support.elementary_outline(graph['inferences'])
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw).resolve()
            problem=root/'problem';problem.mkdir()
            docs={'problem.md':'Given a=b, derive a+0=b.'}
            (problem/'problem.md').write_text(docs['problem.md'])
            job={'root':str(root),'case':spec['case_id']}

            def candidate(number, origin, proof_outline, previous=None):
                directory=root/'global-graphs'/number/'stage/case'
                proposed=deepcopy(graph)
                proposed['propositions'][1]['origin']=origin
                author=fg.AuthorContract(directory,docs,spec['case_id'],fg.DIRECT)
                author({'spec':deepcopy(spec),**proposed,'proof_outline':deepcopy(proof_outline)})
                return fg.checked_receipt(directory,fg.DIRECT,previous=previous)

            previous=fg.select(job,candidate('0001','Earlier selected argument.',outline))
            old_rejection=candidate('0002','Previously rejected argument.',outline,previous)
            revised_outline=deepcopy(outline)
            revised_outline['R001']['steps'][0]['conclusion']='b=a by symmetry with both variables fixed.'
            latest=candidate('0003','Use the corrected hypothesis in the latest argument.',revised_outline,previous)
            findings={'issues':[{'consumer':'R001','explanation':'Original selected-graph finding.'}]}
            last_issues=[{'subject':'P','explanation':'Latest target review finding.'}]

            def prepare_stage(logs, prompt, *, phase, kind, case_id, inputs, **kwargs):
                documents={row['id']:(inputs.parent/row['path']).read_text() for row in nl0.load(inputs)['inputs']}
                self.assertNotIn('prior-global.json',documents)
                self.assertNotIn(fg.PRIOR_OUTLINE,documents)
                self.assertIn('Use revision-base.json as your editing base',prompt)
                self.assertEqual(json.loads(documents['revision-base.json']),fg.read_receipt(latest))
                self.assertEqual(json.loads(documents[fg.graph_outline.FILENAME]),fg.read_outline(nl0.load(latest['path'])))
                self.assertEqual(json.loads(documents[fg.FOUNDATION_FINDINGS]),{'issues':last_issues})
                self.assertEqual(json.loads(documents['global-findings.json']),findings)
                validator=fg.AuthorContract(logs/'case',documents,case_id,phase)
                self.assertEqual(validator.prior,fg.read_working(previous))
                self.assertEqual(validator.outline_documents(),docs)
                raise InputsPrepared

            with (patch('basis.problem_inputs',return_value=problem),
                  patch('clean_stage.ArtifactStage',side_effect=prepare_stage),self.assertRaises(InputsPrepared)):
                fg.global_stage(job,SimpleNamespace(execution=None),owner=fg.DIRECT,previous=previous,findings=findings,
                    foundation_feedback=[(old_rejection,{'issues':[]}),(latest,{'issues':last_issues})])

    def test_local_input_only_edit_preserves_other_drafts_and_checks_revision(self):
        spec, graph = (nl0.load(self.source/name) for name in ('spec.json','nl0.json'))
        graph = {**graph,**fg.shape(graph)}
        docs = {'problem.md':'Given a=b, derive a+0=b.'}
        outline = support.elementary_outline(graph['inferences'])
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw).resolve()
            global_case=root/'global-graphs/0001/stage/case'
            author=fg.AuthorContract(global_case,docs,spec['case_id'],fg.DIRECT)
            author({'spec':spec,**fg.shape(graph),'proof_outline':outline})
            job={'root':str(root)}
            selected=fg.select(job,fg.checked_receipt(global_case,fg.DIRECT))
            frozen=fg.read_working(selected)
            local=fg.AuthorContract(root/'nl0/local/stage/case',{
                **docs,fg.ASSIGNED:json.dumps(frozen),
                fg.graph_outline.FILENAME:json.dumps(fg.read_outline(nl0.load(selected['path']))),
            },spec['case_id'],fg.LOCAL)
            [first,last]=[{k:row[k] for k in ('id',*fg.BODY_FIELDS)} for row in nl0.load(self.source/'nl0.json')['inferences']]
            local({'local_proofs':[first,last]})
            edit={'base_revision':0,'inference':'R002','premise':'H001','outline_step':1}
            with self.assertRaisesRegex(ValueError,'NL0_EDGE_CYCLE'):
                local({'attach_input':{**edit,'inference':'R001','premise':'N001'}})
            with self.assertRaisesRegex(ValueError,'unexpected|Additional'):
                local({'attach_input':{**edit,'statement':'New declaration'}})
            self.assertEqual(local({'attach_input':edit})['graph_revision'],1)
            with self.assertRaisesRegex(ValueError,'NL0_EDGE_STALE'):
                local({'attach_input':edit})
            self.assertEqual(local.assigned_proofs,{'R001':first})
            self.assertEqual(local.local_scope['graph']['inferences'][-1]['inputs'],['N001','H001'])
            self.assertEqual(fg.read_working(selected),frozen)
            last['argument'][-1]['uses'].append('H001')
            local({'local_proofs':[last]})
            amended=fg.select_edges(job,selected,local)
            self.assertEqual(nl0.load(amended['path'])['previous'],selected)
            self.assertEqual(fg.read_working(amended),local.edge_scope)
            self.assertEqual(nl0.load(local.directory/'nl0.json')['inferences'][0],
                             nl0.load(self.source/'nl0.json')['inferences'][0])

    def test_added_input_rechecks_transitive_definition_guards(self):
        spec, graph = (nl0.load(self.source/name) for name in ('spec.json','nl0.json'))
        hypothesis=deepcopy(graph['propositions'][0])
        hypothesis.update(id='H002',definitions=['D002'])
        graph['propositions'].append(hypothesis)
        spec['definitions']=[
            {'id':'D001','requires':['H001'],'depends_on':[]},
            {'id':'D002','requires':[],'depends_on':['D001']},
        ]
        outline=support.elementary_outline(graph['inferences'])
        edit={'base_revision':0,'inference':'R002','premise':'H002','outline_step':1}
        with self.assertRaisesRegex(ValueError,'DIRECT-GUARD.*D001'):
            graph_repair.attach_input({'spec':spec,'graph':graph},outline,edit,0)
        graph['inferences'][-1]['inputs'].append('H001')
        outline['R002']['steps'][0]['uses'].append('H001')
        checked,_=graph_repair.attach_input({'spec':spec,'graph':graph},outline,edit,0)
        self.assertEqual([row['id'] for row in graph_repair.context(checked)['R002'][2]],['D001','D002'])

    def test_target_inventory_and_core_definition_repair_remain_valid_in_later_graphs(self):
        import audit_a_campaign as audit

        spec, graph = (nl0.load(self.source/name) for name in ('spec.json','nl0.json'))
        spec['definitions']=[{'id':did,'symbol':symbol,'definition':statement,'type':'natural number',
                              'requires':[],'depends_on':[],'binders':[],'objects':[]}
            for did,symbol,statement in [('D016','aux','An auxiliary value.'),('D027','u','A value representing a.')]]
        props=fg.indexed(graph['propositions'])
        props['P']['definitions']=['D016','D027']
        props['P']['objects']+=['aux','u']
        props['N001']['definitions']=['D016']
        docs={'problem.md':'Given a=b, derive a+0=b.'}
        spec['hypotheses'][0]['origin']='problem.md:1'
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw).resolve()
            job={'root':str(root)}
            problem=root/'problem'
            problem.mkdir()
            (problem/'problem.md').write_text(docs['problem.md'])

            def submit(number, spec, graph, previous=None, earlier=()):
                stage=root/f'global-graphs/{number:04d}/stage/case'
                inputs=dict(docs)
                if previous:
                    inputs.update({'prior-global.json':json.dumps(fg.read_working(previous)),
                                   'protected-roots.json':json.dumps(earlier)})
                author=fg.AuthorContract(stage,inputs,spec['case_id'],fg.DIRECT)
                author(deepcopy({'spec':spec,**fg.shape(graph),
                    'proof_outline':support.elementary_outline(graph['inferences'])}))
                return fg.select(job,fg.checked_receipt(stage,fg.DIRECT,previous=previous),previous=previous)

            first=submit(1,spec,graph)
            original=fg.read_working(first)
            props['P']['definitions'].remove('D016')
            props['P']['objects'].remove('aux')
            spec['definitions'][0]['definition']='The auxiliary zero.'
            spec['definitions'][1]['definition']='The value of the given parameter a.'
            second=submit(2,spec,graph,first)
            revised=fg.read_working(second)
            self.assertEqual(fg.indexed(revised['graph']['propositions'])['N001']['definitions'],['D016'])
            self.assertEqual(fg.indexed(revised['graph']['propositions'])['P']['definitions'],['D027'])
            self.assertEqual(fg.read_working(first),original)
            early=audit.prepare(Path(second['path']).parent,problem,root/'early',foundation_only=True)
            self.assertIn('definition:D027',early['jobs'][0]['required_scopes'])
            self.assertNotIn('definition:D016',early['jobs'][0]['required_scopes'])

            author=fg.AuthorContract(root/'written',{
                **docs,fg.ASSIGNED:json.dumps(revised),
                fg.graph_outline.FILENAME:json.dumps(fg.read_outline(nl0.load(second['path']))),
            },spec['case_id'],fg.LOCAL,require_refinement=False)
            author({'local_proofs':[{k:r[k] for k in ('id',*fg.BODY_FIELDS)} for r in graph['inferences']]})
            full=audit.prepare(author.directory,problem,root/'full')
            self.assertIn('definition:D016',full['jobs'][0]['required_scopes'])

            graph['inferences'][-1]['inputs'].append('H001')
            third=submit(3,spec,graph,second,earlier=(original,))
            self.assertEqual(fg.read_working(third)['spec']['definitions'],revised['spec']['definitions'])
            weakened=deepcopy(spec)
            weakened['full_target']='True.'
            with self.assertRaisesRegex(ValueError,'SOURCE_CHANGE_REQUIRES_USER'):
                submit(4,weakened,graph,third,earlier=(original,revised))

    def test_both_entry_prompts_preserve_source_scope_and_revisions_keep_valid_claims(self):
        import nl0_author

        granularity=('Use ordinary rigorous mathematical granularity. '
            'Divide the proof into inference nodes following the natural structure of the argument, choosing the boundaries you would use to write the proof clearly. '
            'Keep closely linked calculations serving a single step together, and separate intermediate results that are reused downstream or form a distinct mathematical step. '
            'For each node, state the premises it uses, the conclusion it establishes, and the main steps connecting them.')
        basis_guide=(support.CORE/'nl0/references/basis-planning.md').read_text()
        self.assertIn(granularity,basis_guide)
        self.assertIn(granularity,nl0_author.PROMPT)
        for owner in (fg.DIRECT,fg.BASIS):
            with self.subTest(owner=owner):
                initial=fg.global_author_prompt(owner,revision=False)
                self.assertIn('Preserve each explicit source lemma',initial)
                self.assertIn('real consumer application',initial)
                self.assertIn(granularity,initial)
                self.assertEqual('Use the compact submission to retain the numbered seed' in initial,owner==fg.BASIS)
                self.assertNotRegex(initial,r'oversized block|resolves granularity|manageable source-backed block')
                revised=fg.global_author_prompt(owner,revision=True)
                self.assertIn('shared_proposition_reports',revised)
                self.assertIn('Preserve an existing valid statement',revised)
                self.assertIn('specialized bounds and absorption conditions',revised)

    def test_global_and_local_authors_route_an_unreadable_formula_to_the_existing_attachment_request(self):
        from clean_stage import ArtifactStage
        from unittest.mock import patch

        spec,graph=(nl0.load(self.source/name) for name in ('spec.json','nl0.json'))
        report={'status':'MISSING_SOURCE_STATEMENT','location':'E001, printed p. 80, display in Proposition 6.4',
                'explanation':'The display is missing and the comparison in R002 needs its denominator.',
                'basis':'The bound text has a blank at the display.',
                'partial_progress':'The source edition and the needed comparison are located.'}
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw).resolve()
            write(root/'.yui-run.json',{})
            write(root/'job.json',{'workflow_protocol':'yui-workflow-1'})
            for phase in (fg.DIRECT,fg.LOCAL):
                with self.subTest(phase=phase):
                    inputs=root/phase/'inputs';inputs.mkdir(parents=True)
                    (inputs/'problem.md').write_text(spec['full_target']+'\n')
                    if phase==fg.LOCAL:write(inputs/fg.ASSIGNED,{'spec':spec,'graph':fg.shape(graph)})
                    manifest(inputs)
                    stage=ArtifactStage(inputs.parent/'stage','Author the NL0 draft.',phase=phase,
                        kind='nl0',case_id=spec['case_id'],inputs=inputs/'inputs.json',library=False)
                    try:
                        self.assertIn('unreadable displayed formula blocks a required derivation',stage.prompt())
                        self.assertIn('MISSING_SOURCE_STATEMENT before returning the graph',stage.prompt())
                        with patch('material_exchange.request',return_value={'stage_complete':False}) as request:
                            self.assertFalse(stage.dispatch('report_obstacle',report)['stage_complete'])
                            description=report['location']+' — '+report['explanation']
                            request.assert_called_once_with(stage,description)
                        self.assertIsNone(stage.accepted)
                    finally:
                        stage.release_resources('USER_CANCELLED')

    def test_first_drafts_rank_unsaved_shared_results(self):
        graph={'inferences':[
            {'id':'R001','output':'N001','inputs':[]},
            {'id':'R002','output':'N002','inputs':['N001']},
            {'id':'R003','output':'N003','inputs':['N001','N002']},
            {'id':'R004','output':'N004','inputs':['N001','N003']},
            {'id':'R005','output':'P','inputs':['N002','N003','N004']},
        ]}
        self.assertEqual(fg.first_drafts(graph,[]),[('R001','N001',3),('R002','N002',2),('R003','N003',2)])
        self.assertEqual(fg.first_drafts(graph,[{'id':'R001'}]),[('R002','N002',2),('R003','N003',2)])

    def test_shared_proposition_reports_connect_distinct_consumers_over_other_repairs(self):
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw).resolve()
            write(root/'job.json',{})
            job=bind(root/'job.json')
            previous_graph=previous_repair=None
            for number, (rid,subject) in enumerate((('R002','N001'),('R003','N003'),('R004','N001')),1):
                graph_path=root/f'global-graphs/{number:04d}/working.json'
                write(graph_path,{'previous':previous_graph})
                graph=bind(graph_path)
                evidence=root/f'nl0/local-{number:04d}/stage/accepted.json'
                blockers=[{'inference':rid,'subject':subject,'kind':'wrong_input','explanation':str(number),
                           'source_spans':[{'from_task':'problem.md','start_line':number,'end_line':number}]}]
                write(evidence,{'version':graph_repair.VERSION,'status':graph_repair.STATUS,
                                'batch':{'findings':blockers}})
                receipt=root/f'handoffs/graph-repair-{number:04d}.json'
                write(receipt,{'global':graph,'job':job,'previous_repair':previous_repair,
                               'obligations':{'blockers':blockers},'evidence':[bind(evidence)]})
                previous_graph,previous_repair=graph,bind(receipt)
            current={'propositions':[{'id':'N001'},{'id':'N003'}],
                     'inferences':[{'id':rid,'inputs':['N001']} for rid in ('R004','R008')]}
            [summary]=graph_repair.shared_proposition_reports(root,previous_repair,current)
            self.assertEqual(summary['interface'],'N001')
            self.assertEqual(summary['current_consumers'],['R004','R008'])
            self.assertEqual([row['findings'][0]['inference'] for row in summary['reports']],['R002','R004'])
            self.assertEqual([row['findings'][0]['source_spans'][0]['start_line'] for row in summary['reports']],[1,3])
            evidence=root/'nl0/local-0001/stage/accepted.json'
            evidence.write_text('{}')
            self.assertEqual(graph_repair.shared_proposition_reports(root,previous_repair,current),[])

    def test_pre_usage_basis_review_only_applies_to_the_original_format(self):
        import basis_review
        packet = {'items':{'B001':{}}, 'global_graph':{'propositions':[{'id':'P'}]}}
        rule = basis_review.PRE_USAGE_RULE
        self.assertEqual(basis_review.rule_for(packet, rule), rule)
        for row in (packet['items']['B001'], packet['global_graph']['propositions'][0]):
            row['usage'] = {'references':[]}
            with self.assertRaisesRegex(ValueError, 'Unknown basis review rules'):
                basis_review.rule_for(packet, rule)
            del row['usage']
        with self.assertRaisesRegex(ValueError, 'Unknown basis review rules'):
            basis_review.rule_for(packet, 'unknown')

    def test_direct_global_and_local_authors_share_usage_and_revision_rebuilds_consumers(self):
        spec = nl0.load(self.source/'spec.json')
        complete = nl0.load(self.source/'nl0.json')
        docs = {'paper.md':'First manuscript.', 'appendix.md':'Separate appendix.'}
        refs = [{'document':'inputs/'+name, 'locator':'Lemma 2.1'} for name in docs]
        draft = {'spec':deepcopy(spec), **fg.shape(deepcopy(complete))}
        draft['proof_outline'] = support.elementary_outline(draft['inferences'])
        claim = next(p for p in draft['propositions'] if p['id']=='N001')
        claim['statement'] += ' Used in Lemma 2.1 (see H001).'
        claim['usage'] = {'references':refs}
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            directory = root/'global-graphs/0001/stage/case'
            author = fg.AuthorContract(directory,docs,spec['case_id'],fg.DIRECT)
            malformed = deepcopy(draft)
            next(p for p in malformed['propositions'] if p['id']=='N001')['usage']['references'] = ['Lemma 2.1']
            with self.assertRaisesRegex(ValueError, 'usage/references/0'):
                fg.protocol.validate(malformed, author.schema)
            author(draft)
            chosen = fg.select({'root':str(root)},fg.checked_receipt(directory,fg.DIRECT))
            assigned = fg.read_working(chosen)
            prop = next(p for p in assigned['graph']['propositions'] if p['id']=='N001')
            self.assertEqual(prop['usage'], {'inferences':['R002'], 'references':refs})
            local = fg.AuthorContract(root/'local',{**docs,fg.ASSIGNED:json.dumps(assigned)},spec['case_id'],fg.LOCAL)
            proofs = [{k:r[k] for k in ('id',*fg.BODY_FIELDS)} for r in complete['inferences']]
            local({'local_proofs':proofs})
            self.assertEqual(nl0.load(local.directory/'nl0.json')['propositions'],assigned['graph']['propositions'])
            next_author = fg.AuthorContract(root/'revised',{**docs,'prior-global.json':json.dumps(assigned)},
                                           spec['case_id'],fg.DIRECT)
            revision = {'spec':deepcopy(assigned['spec']), **fg.shape(deepcopy(assigned['graph']))}
            revision['inferences'][-1]['inputs'].append('H001')
            revision['proof_outline'] = support.elementary_outline(revision['inferences'])
            next_author(revision)
            changed = nl0.load(next_author.directory/'nl0.json')['propositions']
            self.assertEqual(next(p for p in changed if p['id']=='H001')['usage']['inferences'],['R001','R002'])
            self.assertEqual(next(p for p in changed if p['id']=='N001')['usage'],prop['usage'])

    def test_both_entries_extract_from_the_written_proof_before_audit(self):
        spec = nl0.load(self.source/'spec.json')
        proof = 'First derivation. ' + 'x' * 8200 + '\nSecond derivation. ' + 'y' * 8200 + '\n'
        with tempfile.TemporaryDirectory() as raw:
            for owner in (fg.DIRECT,fg.BASIS):
                with self.subTest(owner=owner):
                    root = Path(raw)/owner
                    directory = root/'global-graphs/0001/stage/case'
                    docs = {'problem.md':proof}
                    complete = nl0.load(self.source/'nl0.json')
                    if owner==fg.BASIS:
                        registry = artifact(dependency(category=2))
                        originals = root/'originals'
                        originals.mkdir(parents=True)
                        (originals/'problem.md').write_text(proof)
                        manifest(originals)
                        context = checked_context(root/'foundations',registry,documents=originals)
                        docs['basis-registry.json'] = Path(context['basis']['path']).read_text()
                        docs['proof-context.json'] = json.dumps(context)
                        add_external_applications(complete,registry,[{'input':'problem.md'}])
                    author = fg.AuthorContract(directory,docs,spec['case_id'],owner)
                    bundled = {'spec':deepcopy(spec),**fg.shape(deepcopy(complete))}
                    outline = support.elementary_outline(bundled['inferences'])
                    span = lambda line: [{'from_task':'problem.md','start_line':line,'end_line':line}]
                    identity = ['E001'] if owner==fg.BASIS else []
                    outline['R002'] = {'steps':[
                        {'conclusion':'The additive identity gives a+0=a.', 'uses':identity, 'source_spans':span(1)},
                        {'conclusion':'By N001 and symmetry, a+0=b.', 'uses':['N001','S001'], 'source_spans':span(2)}]}
                    checked = author({**bundled,'proof_outline':outline})
                    self.assertEqual(checked['outline_reviewed'],['R002'])
                    job = {'root':str(root)}
                    foundation = bind(context['basis']['path']) if owner==fg.BASIS else None
                    selected = fg.select(job,fg.checked_receipt(directory,owner,foundation=foundation))
                    record = nl0.load(selected['path'])
                    assignment = fg.read_working(selected)
                    local = root/'nl0/local/stage/case'
                    write(local.parent.parent/'inputs'/fg.ASSIGNED,assignment)
                    validator = fg.AuthorContract(local,{
                        **docs,fg.ASSIGNED:json.dumps(assignment),
                        fg.graph_outline.FILENAME:json.dumps(fg.read_outline(record)),
                    },spec['case_id'],fg.LOCAL)
                    split = support.addition_split(complete)
                    for line, rid in enumerate(('R003','R002'),1):
                        split['proof_outline'][rid]['steps'][0]['source_spans'] = span(line)
                    with self.assertRaisesRegex(ValueError,'first check the written local proof'):
                        validator({'refine_candidate':1,'splits':[split]})
                    drafts = [{k:row[k] for k in ('id',*fg.BODY_FIELDS)} for row in complete['inferences']]
                    first = validator({'local_proofs':drafts[:1]})
                    self.assertEqual(first['remaining_local_proofs'],['R002'])
                    validator({'local_proofs':drafts[1:]})
                    self.assertFalse(validator.author_check.status(1)['author_release_ready'])
                    self.assertEqual(validator.author_check.status(1)['granularity_pending']['R002'],
                                     ['multiple_main_steps','large_source_span'])
                    with self.assertRaisesRegex(ValueError,'resolve the written blocks'):
                        validator.author_check.record(1,'context',[],[],readiness='no_known_issue')
                    escaped = deepcopy(split)
                    escaped['inferences'][0]['inputs'].append('H001')
                    with self.assertRaisesRegex(ValueError,'must preserve its outside premises'):
                        validator({'refine_candidate':1,'splits':[escaped]})
                    leaked = deepcopy(split)
                    leaked['propositions'][0]['objects'].append('c')
                    with self.assertRaisesRegex(ValueError,"undeclared 'c'"):
                        validator({'refine_candidate':1,'splits':[leaked]})
                    detailed = {'refine_candidate':1,'splits':[split]}
                    self.assertEqual(validator(detailed)['granularity_pending'],{})
                    self.assertEqual(detailed['graph']['inferences'][0],complete['inferences'][0])
                    number = validator.last_valid_candidate
                    sibling = deepcopy(complete['inferences'][0])
                    producer = deepcopy(sibling)
                    producer.update(id='R006',output='N006')
                    producer['argument'][0]['text']='The supplied H001 gives a=b.'
                    sibling.update(inputs=['N006'])
                    sibling['argument'][0].update(uses=['N006'],text='Symmetry of N006 gives b=a.')
                    other = {'inference':'R001','propositions':[
                        {'id':'N006','kind':'internal','statement':'a=b.','origin':'The input equality in R001.',
                         'definitions':[],'binders':[],'objects':['a','b']}],
                        'inferences':[producer,sibling],'proof_outline':support.elementary_outline([producer,sibling])}
                    with_sibling={'refine_candidate':number,'splits':[other]}
                    self.assertEqual(validator(with_sibling)['granularity_pending'],{})
                    number=validator.last_valid_candidate
                    prior=deepcopy(validator.valid_drafts[number])
                    persisted={name:(local/name).read_bytes() for name in ('spec.json','nl0.json',fg.graph_outline.FILENAME)}

                    redo=deepcopy(split)
                    redo['replace_original']=True
                    redo['inferences'][0]['argument'][0]['text']+=' This is the identity at the same a.'
                    private_dependency=deepcopy(redo)
                    private_dependency['inferences'][0]['inputs'].append('N006')
                    with self.assertRaisesRegex(ValueError,'must preserve its outside premises'):
                        validator({'refine_candidate':number,'splits':[private_dependency]})
                    escaped=deepcopy(redo)
                    escaped['inferences'][0]['inputs'].append('H001')
                    with self.assertRaisesRegex(ValueError,'must preserve its outside premises'):
                        validator({'refine_candidate':number,'splits':[escaped]})
                    collision=deepcopy(redo)
                    collision['propositions'][0]['id']='N006'
                    with self.assertRaisesRegex(ValueError,'fresh IDs'):
                        validator({'refine_candidate':number,'splits':[collision]})
                    invalid=deepcopy(redo)
                    invalid['propositions'][0]['objects'].append('c')
                    with self.assertRaisesRegex(ValueError,"undeclared 'c'"):
                        validator({'refine_candidate':number,'splits':[invalid]})
                    self.assertEqual(validator.last_valid_candidate,number)
                    self.assertEqual(validator.valid_drafts[number],prior)
                    self.assertEqual({name:(local/name).read_bytes() for name in persisted},persisted)

                    redone={'refine_candidate':number,'splits':[redo]}
                    self.assertEqual(validator(redone)['granularity_pending'],{})
                    prior_rows=fg.indexed(prior['graph']['inferences'])
                    current_rows=fg.indexed(redone['graph']['inferences'])
                    self.assertNotEqual(current_rows['R003'],prior_rows['R003'])
                    for rid in ('R001','R006'):
                        self.assertEqual(current_rows[rid],prior_rows[rid])
                    number=validator.last_valid_candidate
                    packet = validator.author_check.packet(number,'R002')
                    self.assertEqual(packet['new_cut_producers']['N002']['producer'],'R003')
                    self.assertEqual(packet['new_cut_producers']['N002']['output'],packet['inputs'][-1])
                    for rid in ('R001','R003','R006'):
                        validator.author_check.packet(number,rid)
                    note='The last step uses the additive identity for the same a and the symmetry of a=b.'
                    status=validator.author_check.record(number,note,
                        [{'id':p,'note':note} for p in ('N001','N002','N006','P')],
                        [{'id':rid,'dependency_and_local_assumption_check':note,
                          'source_application_check':note,'declaration_check':note} for rid in ('R001','R003','R002','R006')],
                        readiness='no_known_issue')
                    self.assertTrue(status['author_release_ready'])
                    with self.assertRaisesRegex(ValueError,'latest checked candidate'):
                        validator({'refine_candidate':1,'splits':[split]})
                    validator({'accept_candidate':number})
                    final = fg.select_detail(job,selected,local)
                    self.assertEqual(final,fg.select_detail(job,selected,local))
                    final_record = nl0.load(final['path'])
                    self.assertEqual(final_record.get('foundation'),foundation)
                    if owner==fg.BASIS:
                        self.assertEqual(fg.read_working(final)['graph']['foundation_ports'],
                                         assignment['graph']['foundation_ports'])
                        self.assertEqual(packet['new_cut_producers']['N002']['inputs'][0]['id'],'E001')
                    self.assertEqual(final_record['previous'],selected)
                    readback = fg.read_outline(final_record)
                    self.assertEqual(readback['workload']['R003']['consumers'],['R002'])
                    self.assertEqual(sum(row['source_characters'] for row in readback['workload'].values()),len(proof))
                    self.assertLess(max(row['source_characters'] for row in readback['workload'].values()),len(proof))
                    self.assertEqual(fg.shape(fg.read_working(final)['graph']),fg.shape(redone['graph']))
                    (directory/fg.graph_outline.FILENAME).write_text('{}')
                    with self.assertRaisesRegex(ValueError,'Frozen input/runtime changed'):
                        fg.read_working(selected)

    def test_outline_rechecks_local_scope_and_actual_source_ranges(self):
        graph = {'inferences':[{'id':'R001','inputs':['H001'],'output':'P'}]}
        first = {'conclusion':'Choose a witness under H001.','uses':['H001'],
                 'source_spans':[{'from_task':'proof.md','start_line':1,'end_line':1}]}
        last = {'conclusion':'Prove both properties for that witness.','uses':['S001'],
                'source_spans':[{'from_task':'proof.md','start_line':1,'end_line':2}]}
        entry = {'steps':[first,last]}
        documents = {'proof.md':'Choose w.\nVerify its two properties.\n'}
        with self.assertRaisesRegex(ValueError,'OUTLINE_REVIEW:.*R001'):
            fg.graph_outline.check(graph,{'R001':entry},documents)
        entry['keep_together'] = {'kind':'shared_witness','reason':'Both properties concern the same chosen w.'}
        report = fg.graph_outline.check(graph,{'R001':entry},documents)
        self.assertEqual(report['workload']['R001']['source_characters'],len(documents['proof.md']))
        last['uses'] = []
        with self.assertRaisesRegex(ValueError,'OUTLINE_INPUT:.*S001'):
            fg.graph_outline.check(graph,{'R001':entry},documents)
        last['uses'] = ['S001']
        last['source_spans'][0]['end_line'] = 3
        with self.assertRaisesRegex(ValueError,'OUTLINE_SOURCE:.*proof.md:1-3'):
            fg.graph_outline.check(graph,{'R001':entry},documents)

    def test_explicit_foundation_uses_move_to_a_split_producer(self):
        docs = {'basis-registry.json':json.dumps(self.registry), 'problem.md':'A synthetic proof.'}
        with tempfile.TemporaryDirectory() as raw:
            author = fg.AuthorContract(Path(raw)/'draft',docs,None,fg.BASIS)
            graph = deepcopy(self.seed)
            next(p for p in graph['propositions'] if p['id']=='E001')['kind'] = 'external'
            first,final = graph['inferences']
            first['basis'] = ['B001']
            final['basis'] = []
            final['inputs'].remove('E001')
            author.bind_graph(graph,{})
            self.assertIn('E001',first['inputs'])
            self.assertNotIn('E001',final['inputs'])

    def test_a_matching_graph_label_cannot_substitute_an_unrelated_native_theorem(self):
        import basis
        import basis_sources
        from controller_common import manifest
        from test_basis_sources import direct
        row=direct()
        row['usage']={'references':[{'document':'inputs/problem.md','locator':'Lemma 2.1'}]}
        registry=artifact(row)
        rules=basis_graph.handoff()
        graph,labels=rules.numbered_seed(registry)
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw)
            (root/'inputs').mkdir()
            (root/'inputs/problem.md').write_text(registry['full_target'])
            manifest(root/'inputs')
            author=basis.BasisContract(root,registry['full_target'])
            author(registry)
            context=nl0.load(author.last_receipt['path'])
            native=next(p for p in graph['propositions'] if p['id']=='M001')
            native.update(kind='mathlib',source=basis_sources.material(registry,context['native'])['B001']['source'])
            rules.attach(registry,graph,labels)
            basis.check_graph_sources(context,registry,graph)
            native['source']['declaration']='Nat.mul_zero'
            with self.assertRaisesRegex(ValueError,'M001.*B001'):
                basis.check_graph_sources(context,registry,graph)

    def test_frozen_foundations_allow_splitting_merging_and_reusing_intermediates(self):
        draft=deepcopy(self.seed)
        middle=next(p for p in draft['propositions'] if p['id']=='N001')
        middle['statement']='Equality holds in the reverse order.'
        draft['propositions'].append({'id':'N002','statement':'The two numbers are equal.'})
        draft['inferences'].insert(1,{'id':'R003','inputs':['N001'],'output':'N002','basis':[]})
        draft['inferences'][-1]['inputs'].append('N002')
        basis_graph.verify_handoff(self.registry,draft)
        basis_graph.active({**self.registry,'global_graph':draft})
        merged=deepcopy(draft)
        merged['propositions']=[p for p in merged['propositions'] if not p['id'].startswith('N')]
        last=merged['inferences'][-1]
        last['inputs']=['H001','E001']
        merged['inferences']=[last]
        basis_graph.verify_handoff(self.registry,merged)
        basis_graph.active({**self.registry,'global_graph':merged})

    def test_a_graph_edit_cannot_replace_a_hypothesis_target_or_external_statement(self):
        for key in ('P','H001','E001'):
            draft=deepcopy(self.seed)
            next(p for p in draft['propositions'] if p['id']==key)['statement']='A weaker statement.'
            with self.subTest(key=key),self.assertRaises(ValueError):
                basis_graph.verify_handoff(self.registry,draft)
        for prefix in ('H','M','E'):
            draft=deepcopy(self.seed)
            draft['propositions'].append({'id':prefix+'999','statement':'New assumption.'})
            with self.subTest(prefix=prefix),self.assertRaises(ValueError):
                basis_graph.verify_handoff(self.registry,draft)

    def test_consent_names_exact_residual_but_allows_another_intermediate(self):
        scope=basis_graph.residual_scope(self.registry)
        other=deepcopy(self.registry)
        other['proof']='Another route through the same premises.'
        next(p for p in other['global_graph']['propositions'] if p['id']=='N001')['statement']='Intermediate.'
        self.assertEqual(basis_graph.residual_scope(other),scope)
        for mutate in (lambda r:r.update(full_target='True'),lambda r:r.update(lean_header='import Lean'),
                       lambda r:r['dependencies'][0]['lean'].update(type='False'),
                       lambda r:r['dependencies'][0].update(statement='False.'),
                       lambda r:r['dependencies'][0]['origin'].update(revision='Other edition')):
            other=deepcopy(self.registry);mutate(other)
            self.assertNotEqual(basis_graph.residual_scope(other),scope)

    def test_stale_and_cyclic_revisions_never_replace_the_current_assignment(self):
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw).resolve()
            def candidate(index,statement,previous=None):
                source=root/'global-graphs'/str(index).zfill(4)/'stage/case'
                shutil.copytree(self.source,source)
                graph=nl0.load(source/'nl0.json')
                graph.update(fg.shape(graph))
                next(p for p in graph['propositions'] if p['id']=='N001')['statement']=statement
                nl0.usage.bind(graph, set())
                write(source/'nl0.json',graph)
                return fg.checked_receipt(source,fg.DIRECT,previous=previous)
            job={'root':str(root)}
            first=fg.select(job,candidate(1,'b=a.'))
            second=fg.select(job,candidate(2,'The second number equals the first.',first),previous=first)
            stale=candidate(3,'The two numbers coincide.',first)
            with self.assertRaisesRegex(ValueError,'Stale'):fg.select(job,stale,previous=first)
            repeated=candidate(4,'b=a.',second)
            with self.assertRaisesRegex(ValueError,'unchanged NL0'):fg.select(job,repeated,previous=second)
            self.assertEqual(nl0.load(root/'global-selection.json'),second)
            self.assertFalse(Path(repeated['path']).with_name('working.json').exists())
            self.assertEqual(bind(first['path']),first)

    def test_located_repair_has_valid_coordinates_and_no_mathematical_verdict(self):
        assigned={'graph':self.seed}
        finding={'inference':'R002','related_propositions':['H001'],'explanation':'The chosen equality uses H001 directly.'}
        issue=graph_repair.locate(assigned,finding)
        self.assertEqual(issue['location'],'/graph/inferences/1/inputs')
        self.assertNotIn('verdict',issue)
        for field in ('inputs','output','definitions'):
            with self.subTest(field=field):
                self.assertEqual(graph_repair.locate(assigned,{**finding,'field':field})['location'],
                                 '/graph/inferences/1/'+field)
        middle_index=next(i for i,p in enumerate(self.seed['propositions']) if p['id']=='N001')
        for index in ('R001','R002'):
            located=graph_repair.locate(assigned,{**finding,'inference':index,'field':'statement','related_propositions':['N001']})
            self.assertEqual(located['location'],f'/graph/propositions/{middle_index}/statement')
        assigned['graph']['propositions'].append({'id':'N999','statement':'Unrelated intermediate.'})
        for edit in ({'inference':'R999'},{'related_propositions':['E999']},{'related_propositions':['H001','H001']},
                     {'explanation':''},{'verdict':'PASS'},{'field':'body'},{'field':'statement'},
                     {'field':'statement','related_propositions':['N999']},{'field':'statement','related_propositions':['P']},
                     {'field':'statement','related_propositions':[]},{'field':'statement','related_propositions':['N001','H001']}):
            with self.subTest(edit=edit),self.assertRaises(ValueError):graph_repair.locate(assigned,{**finding,**edit})

    def test_repair_boundary_uses_effective_scope_and_retains_unaffected_drafts(self):
        from clean_stage import ArtifactStage
        from controller_common import manifest

        spec=nl0.load(self.source/'spec.json')
        complete=nl0.load(self.source/'nl0.json')
        spec['definitions']=[{'id':key,'symbol':symbol,'type':'natural number','definition':symbol+'=0.',
            'binders':[],'objects':[],'depends_on':dependencies,'requires':[]}
            for key,symbol,dependencies in [('D001','u',['D002']),('D002','v',[]),('D003','w',[])]]
        shape=fg.shape(deepcopy(complete))
        next(p for p in shape['propositions'] if p['id']=='N001')['definitions']=['D001']
        docs={'problem.txt':(self.source/'problem.txt').read_text()}

        def draft(spec, graph):
            return {'spec':deepcopy(spec), **deepcopy(graph),
                    'proof_outline':support.elementary_outline(graph['inferences'])}

        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw).resolve()
            initial=fg.AuthorContract(root/'global-graphs/0001/stage/case',docs,spec['case_id'],fg.DIRECT)
            guarded=deepcopy(spec)
            guarded['definitions'][1]['requires']=['H001']
            with self.assertRaisesRegex(ValueError,'DIRECT-GUARD: R002/D002'):
                initial(draft(guarded,shape))
            initial(draft(spec,shape))
            job={'root':str(root)}
            previous=fg.select(job,fg.checked_receipt(initial.directory,fg.DIRECT))
            assigned=fg.read_working(previous)

            local=root/'local'
            (local/'inputs').mkdir(parents=True)
            (local/'inputs/problem.txt').write_text(docs['problem.txt'])
            write(local/'inputs'/fg.ASSIGNED,assigned)
            manifest(local/'inputs')
            stage=ArtifactStage(local/'stage','Synthetic local graph repair.',phase=fg.LOCAL,kind='nl0',
                                inputs=local/'inputs/inputs.json',library=False)
            def report(kind,subject):
                return {'inference':'R002','kind':kind,'subject':subject,
                        'explanation':'Synthetic located requirement for the assigned proof.'}
            try:
                # D001 is delivered through R002's premise and R001's output.
                # D002 is delivered transitively, while the ancestor H001 is not.
                for rid,premise in [('R001','H001'),('R002','N001')]:
                    packet=stage.dispatch('read_author_packet',{'inference':rid})
                    self.assertEqual([d['id'] for d in packet['definitions']],['D001','D002'])
                    self.assertEqual([p['id'] for p in packet['inputs']],[premise])
                self.assertEqual(stage.validator.author_check.reads,{})
                for kind,subject in [('missing_definition','D001'),('missing_definition','D002'),
                                     ('missing_input','N001'),('output','N001')]:
                    with self.subTest(kind=kind,subject=subject):
                        reply=stage.dispatch(graph_repair.TOOL,{'findings':[report(kind,subject)]})
                        self.assertFalse(reply['accepted'])
                        self.assertIsNone(stage.accepted)
                        if kind!='output':self.assertIn('already supplied in the conditional packet',reply['error'])

                blockers=[report('missing_input','H001'),report('missing_definition','D003')]
                for kind,subject in [('wrong_input','N001'),('wrong_definition','D001'),('wrong_statement','N001')]:
                    self.assertEqual(graph_repair.assess(assigned,{'findings':[report(kind,subject)]})
                                     ['blockers'][0]['subject'],subject)
                bodies=[{k:r[k] for k in ('id',*fg.BODY_FIELDS)} for r in complete['inferences']]
                batch={'findings':blockers,'local_proofs':bodies}
                reply=stage.dispatch(graph_repair.TOOL,batch)
                self.assertTrue(reply['stage_complete'])
                self.assertFalse(reply['mathematical_acceptance'])
                evidence=local/'stage/accepted.json'
                write(evidence,stage.accepted)
                obligations=graph_repair.assess(assigned,batch)
            finally:
                stage.release_resources('USER_CANCELLED')

            global_docs={**docs,'prior-global.json':json.dumps(assigned),
                         graph_repair.FEEDBACK:json.dumps(obligations)}
            revise=fg.AuthorContract(root/'global-graphs/0002/stage/case',global_docs,spec['case_id'],fg.DIRECT)
            revised=fg.shape(deepcopy(assigned['graph']))
            revised['inferences'][-1]['definitions'].append('D001')  # Already inherited at R002.
            with self.assertRaisesRegex(ValueError,'GRAPH_REPAIR_SCOPE:.*R002'):
                revise(draft(assigned['spec'],revised))
            revised['inferences'][-1]['inputs'].append('H001')
            revised['inferences'][-1]['definitions'].append('D003')
            revise(draft(assigned['spec'],revised))
            checked=fg.checked_receipt(revise.directory,fg.DIRECT,previous=previous)
            selected=fg.select(job,checked,previous=previous)
            current=fg.read_working(selected)
            feedback=graph_repair.revision_feedback(
                {'global':previous,'obligations':obligations,'evidence':[bind(evidence)]},selected,current)
            self.assertEqual(feedback['blockers'],blockers)
            self.assertEqual(feedback['changed_inferences'],['R002'])
            self.assertEqual(feedback['local_proofs'],bodies[:1])

            author=fg.AuthorContract(root/'next',{**docs,fg.ASSIGNED:json.dumps(current),
                graph_repair.FEEDBACK:json.dumps(feedback)},spec['case_id'],fg.LOCAL)
            last=deepcopy(bodies[-1])
            last['argument'][-1]['uses'].append('H001')
            last['argument'][-1]['text']+=' Compose with the original equality a=b.'
            checked=author({'local_proofs':[last]})
            self.assertFalse(checked['mathematical_acceptance'])
            self.assertFalse(author.author_check.status(1)['author_release_ready'])
            final=nl0.load(author.directory/'nl0.json')['inferences']
            self.assertEqual(final[0]['argument'],bodies[0]['argument'])

    def test_assignment_keeps_only_drafts_with_already_visible_definition_registrations(self):
        from audit_a_fixtures import synthetic_stage
        from audit_rejections import RejectedReviews
        from nl0_review_loop import copy_source
        import audit_reuse

        spec,complete=(nl0.load(self.source/name) for name in ('spec.json','nl0.json'))
        spec['definitions']=[{'id':did,'symbol':symbol,'definition':text,'type':'natural number',
            'depends_on':[],'requires':[],'binders':[],'objects':objects}
            for did,symbol,text,objects in [('D002','u','u is v+a.',['a']),('D003','v','v is zero.',[]),
                                           ('D004','w','w is zero.',[])]]
        complete['propositions'][1]['definitions']=['D002','D003']
        last=complete['inferences'][-1]
        last['inputs'].append('H001')
        last['argument'][-1]['uses'].append('H001')
        last['argument'][-1]['text']+=' The given equality H001 also holds.'
        shape=fg.shape(complete)
        docs={'problem.txt':(self.source/'problem.txt').read_text()}
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw).resolve();job={'root':str(root)}

            def working(number, specification, graph, previous=None):
                stage=fg.AuthorContract(root/'global-graphs'/number/'stage/case',docs,spec['case_id'],fg.DIRECT)
                stage({'spec':deepcopy(specification),**deepcopy(graph),
                       'proof_outline':support.elementary_outline(graph['inferences'])})
                return fg.checked_receipt(stage.directory,fg.DIRECT,previous=previous)

            previous=fg.select(job,working('0001',spec,shape))
            before=fg.read_working(previous)
            original=Path(nl0.load(previous['path'])['graph']['path']).parent
            baseline=root/'baseline';copy_source(original,baseline)
            graph=deepcopy(before['graph'])
            bodies=[{key:r[key] for key in ('id',*fg.BODY_FIELDS)} for r in complete['inferences']]
            for row,body in zip(graph['inferences'],bodies):row.update(body)
            write(baseline/'nl0.json',graph)
            baseline_data=nl0.validate(baseline/'nl0.json',baseline/'spec.json')
            issue={'location':'/graph/inferences/1','criterion':'structure','note':'Locate the unresolved final join.'}
            evidence=root/'finding.json';write(evidence,{'local_proofs':bodies})
            history={'global':previous,'obligations':{'issues':[issue]},'evidence':[bind(evidence)],
                     'baseline':{name:bind(baseline/(name+'.json')) for name in ('spec','nl0')}}

            for number,(field,value) in enumerate((('registration',None),('definition','u is v+a+1.'),
                    ('type','integer'),('binders',[{'symbol':'k','type':'natural number'}]),('requires',['H001']),
                    ('depends_on',['D003','D004']),('objects',['v'])),2):
                with self.subTest(field=field):
                    changed=deepcopy(before['spec'])
                    changed['definitions'][0].update(depends_on=['D003'],objects=['a','v'])
                    if value is not None:changed['definitions'][0][field]=value
                    checked=working(str(number).zfill(4),changed,shape,previous)
                    current=fg.read_receipt(checked)
                    feedback=graph_repair.revision_feedback(history,checked,current)
                    if field=='registration':
                        self.assertEqual(feedback['local_proofs'],bodies[:1])
                        self.assertFalse(graph_repair.same_scope(graph_repair.context(before)['R001'],
                                                                 graph_repair.context(current)['R001']))
                        revised,assigned=checked,current
                    else:self.assertEqual(feedback['local_proofs'],[])

            author=fg.AuthorContract(root/'next', {**docs,fg.ASSIGNED:json.dumps(assigned),
                graph_repair.FEEDBACK:json.dumps(graph_repair.revision_feedback(history,revised,assigned))},spec['case_id'],fg.LOCAL)
            author({'local_proofs':[bodies[1]]})
            new_data=nl0.validate(author.directory/'nl0.json',author.directory/'spec.json')
            self.assertEqual(new_data[4]['R001']['argument'],bodies[0]['argument'])
            self.assertNotEqual(audit_reuse.context(baseline_data,'packet:R001'),
                                audit_reuse.context(new_data,'packet:R001'))

            campaign=root/'old-audit';packet=campaign/'R001';packet.mkdir(parents=True)
            write(packet/'packet.json',nl0.packet(baseline_data,'R001'))
            _,rejection=synthetic_stage(packet,local_verdict='FAIL')
            write(campaign/'campaign.json',{'case':str(baseline),**{
                key:bind(baseline/name) for key,name in [('graph','nl0.json'),('spec','spec.json')]},
                'jobs':[{'id':'R001','library':False}]})
            RejectedReviews(()).record(campaign,baseline,'R001',data=baseline_data)
            history['campaigns']=[bind(campaign/'campaign.json')]
            for returned_drafts in (False,True):
                with self.subTest(returned_drafts=returned_drafts):
                    if returned_drafts:
                        history['baseline']={}
                        history['obligations']['blockers']=[{'inference':'R002'}]
                    feedback=graph_repair.revision_feedback(history,revised,assigned)
                    self.assertEqual(feedback['local_proofs'],[])
                    self.assertEqual([row['review'] for row in feedback['unresolved_reviews']],[rejection])
            updated=deepcopy(bodies)
            updated[0]['argument'][0]['text']+=' The symmetry argument is now explicit.'
            write(evidence,{'local_proofs':updated});history['evidence']=[bind(evidence)]
            self.assertEqual(graph_repair.revision_feedback(history,revised,assigned)['local_proofs'],updated[:1])

    def test_audit_return_uses_the_same_incremental_author_submission(self):
        self.audit_return()

    def test_audit_return_preserves_other_unresolved_review_without_retaining_its_body(self):
        self.audit_return(other_rejection=True)

    def audit_return(self, *, other_rejection=False):
        from controller_common import bind

        spec=nl0.load(self.source/'spec.json')
        complete=nl0.load(self.source/'nl0.json')
        docs={'problem.txt':(self.source/'problem.txt').read_text()}
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw).resolve(); job={'root':str(root)}
            first=fg.AuthorContract(root/'global-graphs/0001/stage/case',docs,spec['case_id'],fg.DIRECT)
            shape=fg.shape(deepcopy(complete))
            first({'spec':spec,**shape,'proof_outline':support.elementary_outline(shape['inferences'])})
            previous=fg.select(job,fg.checked_receipt(first.directory,fg.DIRECT))
            assigned=fg.read_working(previous)
            baseline=root/'baseline'; baseline.mkdir()
            detailed=deepcopy(assigned['graph'])
            for row,old in zip(detailed['inferences'],complete['inferences']):
                row.update({key:old[key] for key in fg.BODY_FIELDS})
            write(baseline/'spec.json',assigned['spec']); write(baseline/'nl0.json',detailed)
            report=root/'audit-finding.json'
            issue={'id':'ISSUE001','criterion':'structure','location':'/graph/inferences/1/inputs',
                   'note':'The final calculation uses the original equality directly.'}
            write(report,issue)
            revised=fg.shape(deepcopy(assigned['graph']))
            revised['inferences'][-1]['inputs'].append('H001')
            author=fg.AuthorContract(root/'global-graphs/0002/stage/case',
                {**docs,'prior-global.json':json.dumps(assigned)},spec['case_id'],fg.DIRECT)
            author({'spec':assigned['spec'],**revised,'proof_outline':support.elementary_outline(revised['inferences'])})
            selected=fg.select(job,fg.checked_receipt(author.directory,fg.DIRECT,previous=previous),previous=previous)
            current=fg.read_working(selected)
            history={'global':previous,'obligations':{'issues':[issue]},'evidence':[bind(report)],
                     'baseline':{key:bind(baseline/(key+'.json')) for key in ('spec','nl0')}}
            if other_rejection:
                from audit_a_fixtures import synthetic_stage
                from audit_rejections import RejectedReviews

                old_source=Path(nl0.load(previous['path'])['spec']['path']).parent
                for row in assigned['spec']['inputs']:
                    relative=Path(row['path']); target=baseline/relative
                    target.parent.mkdir(parents=True,exist_ok=True)
                    shutil.copyfile(old_source/relative,target)
                data=nl0.validate(baseline/'nl0.json',baseline/'spec.json')
                campaign=root/'other-local-audit'; packet=campaign/'R001'; packet.mkdir(parents=True)
                write(packet/'packet.json',nl0.packet(data,'R001'))
                _, rejection=synthetic_stage(packet,local_verdict='FAIL')
                write(campaign/'campaign.json',{'case':str(baseline),'graph':bind(baseline/'nl0.json'),
                      'spec':bind(baseline/'spec.json'),'jobs':[{'id':'R001','library':False}]})
                RejectedReviews(()).record(campaign,baseline,'R001',data=data)
                history['campaigns']=[bind(campaign/'campaign.json')]
            feedback=graph_repair.revision_feedback(history,selected,current)
            self.assertEqual(feedback['changed_inferences'],['R002'])
            self.assertEqual([row['id'] for row in feedback['local_proofs']],[] if other_rejection else ['R001'])
            if other_rejection:
                backlog=feedback['unresolved_reviews']
                self.assertEqual([(row['inference'],row['review']) for row in backlog],[('R001',rejection)])
            next_author=fg.AuthorContract(root/'next', {**docs,fg.ASSIGNED:json.dumps(current),
                graph_repair.FEEDBACK:json.dumps(feedback)},spec['case_id'],fg.LOCAL)
            fixed={key:deepcopy(complete['inferences'][-1][key]) for key in ('id',*fg.BODY_FIELDS)}
            fixed['argument'][-1]['uses'].append('H001')
            fixed['argument'][-1]['text']+=' Use the supplied equality H001.'
            first_submit=next_author({'local_proofs':[fixed]})
            expected=deepcopy(detailed['inferences'][0]['argument'])
            if other_rejection:
                self.assertEqual(first_submit['remaining_local_proofs'],['R001'])
                repaired={key:deepcopy(detailed['inferences'][0][key]) for key in ('id',*fg.BODY_FIELDS)}
                repaired['argument'][0]['text']+=' Repaired to address the retained finding.'
                expected=repaired['argument']
                next_author({'local_proofs':[repaired]})
            self.assertEqual(next_author.valid_drafts[1]['graph']['inferences'][0]['argument'],expected)
            self.assertFalse(next_author.author_check.status(1)['author_release_ready'])
