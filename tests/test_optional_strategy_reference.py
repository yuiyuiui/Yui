"""Use the real author tools and immutable reference data without a model service."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import harness_support as support
import basis
import basis_author
import clean_stage
import controller_common
import interrupted
import jobs
import model_pilot
import strategy_bank as bank
import translation_author
from basis_fixtures import TARGET
from lean_fixtures import LIFT, norm_plan


class AuthorReference(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def stage(self, cls, phase, **kwargs):
        stage = cls(self.root/phase, 'Use the supplied target.', phase=phase, **kwargs)
        self.addCleanup(shutil.rmtree, stage.work, True)
        return stage

    def prepare_run(self, name, *, core=controller_common.CORE, track='full'):
        problem = self.root/'problem.md'
        problem.write_text('Proof of True.')
        with patch.object(jobs, 'CORE', core), patch.object(controller_common, 'CORE', core):
            job = jobs.prepare(problem, track=track, profiles=support.PROFILES, output=self.root/name)
        return jobs.validate(job)

    def interrupted_run(self, core=controller_common.CORE):
        job = self.prepare_run('prior', core=core)
        root = Path(job['root'])
        stage = root/'nl0/0001/stage'
        controller_common.write(stage/'result.json', {'status':'UNFINISHED','transport_health':{
            'faults':[{'kind':'NATIVE_PROVIDER_ERROR','details':{'code':'server_is_overloaded'}}]}})
        event = {'method':'turn/completed','params':{
            'turn':{'status':'failed','error':{'codexErrorInfo':'serverOverloaded'}}}}
        (stage/'events.jsonl').write_text(json.dumps(event)+'\n')
        controller_common.write(root/'case-result.json', {'evidence':str(stage/'result.json')})
        return job

    def resume_run(self, prior, core):
        exited = {'inspection':{'controller_identity_matches':False,'residual_owned_processes':[]}}
        with patch.object(jobs, 'CORE', core), patch.object(controller_common, 'CORE', core), \
                patch.object(interrupted, 'inspect', return_value=exited):
            return interrupted.prepare(prior['root'])

    def installation(self, *, banks=True):
        core = (self.root/'installation').resolve()
        core.mkdir()
        (core/'SKILL.md').write_text('Minimal installation.')
        if banks:
            shutil.copytree(bank.BANK, core/'nl02lean/bank')
            shutil.copytree(bank.BASIS_BANK, core/'nl0/basis-bank')
        return core

    def run_bindings(self, job):
        core = Path(job['runtime_snapshot']['root'])
        with patch.object(bank, 'HERE', core/'nl02lean'), patch.object(bank, 'BANK', core/'nl02lean/bank'), \
                patch.object(bank, 'BASIS_BANK', core/'nl0/basis-bank'):
            return bank.reference_bindings(('lean','basis'), self.root/'unused')

    def test_continuation_keeps_the_frozen_banks_without_an_installed_source(self):
        prior = self.interrupted_run()
        first = self.run_bindings(prior)
        resumed = self.resume_run(prior, self.installation(banks=False))
        later = self.run_bindings(resumed)
        for name, card in [('lean','ST020'), ('basis','ST021')]:
            with self.subTest(name=name):
                self.assertIn('path', later[name])
                self.assertEqual(Path(later[name]['path']), Path(resumed['root'])/'strategy-reference'/name)
                for key in ('source','index'):
                    self.assertEqual(later[name][key], first[name][key])
                self.assertEqual(bank._consult_bank(name, later[name], [card]),
                                 bank._consult_bank(name, first[name], [card]))
        shutil.rmtree(Path(prior['root'])/'strategy-reference')
        self.assertEqual(bank.freeze_native_timeout_policy(
            self.root/'policy', binding=self.run_bindings(resumed)['lean'])['status'], 'READY')
        self.assertFalse((self.root/'unused').exists())

    def test_run_freezes_both_banks_before_first_lookup_outside_the_runtime(self):
        core = self.installation()
        job = self.prepare_run('first', core=core)
        shutil.rmtree(core)
        bindings = self.run_bindings(job)
        for name, card in [('lean','ST020'), ('basis','ST021')]:
            binding = bindings[name]
            self.assertEqual(bank._consult_bank(name, binding, [card])['status'], 'cards')
            self.assertEqual(Path(binding['path']), Path(job['root'])/'strategy-reference'/name)
            self.assertFalse(any(Path(r['path']).is_relative_to(binding['path'])
                                 for r in job['runtime'] + job['authority_bindings']))
        jobs.validate(job)
        nl0 = self.prepare_run('nl0', track='nl0')
        self.assertNotIn('optional_strategy_reference', nl0)
        self.assertFalse((Path(nl0['root'])/'strategy-reference').exists())

    def test_missing_run_bank_does_not_block_a_native_proof(self):
        job = self.prepare_run('missing', core=self.installation(banks=False))
        contract = support.FIXTURES/'lean/examples/case1_norm_sup/contract.json'
        stage = model_pilot.Stage(self.root/'proof', contract, 'proof', None, norm_plan(contract),
                                  'T001', strategy_banks=self.run_bindings(job))
        self.addCleanup(shutil.rmtree, stage.work, True)
        self.assertEqual(stage.dispatch('consult_strategy', {'bank':'lean'})['status'], 'unavailable')
        self.assertEqual(stage.native_timeout_snapshot['status'], 'UNAVAILABLE')
        self.assertTrue(stage.dispatch('check_transition', {'proof':LIFT})['accepted'])
        self.assertIsNone(stage.accepted)
        self.assertTrue(stage.dispatch('submit_transition', {'proof':LIFT})['stage_complete'])
        self.assertEqual(stage.accepted, {'proof':LIFT})
        self.assertEqual(stage.api_calls, 0)

    def test_damaged_current_and_prior_banks_never_switch_to_the_installation(self):
        core = self.installation()
        prior = self.interrupted_run(core)
        frozen = Path(prior['root'])/'strategy-reference/lean'
        for relative in ('index.json','strategies.json','cards/ST020.json',
                         'evidence/native-timeout-triage.md','reference-binding.json','escape','missing'):
            with self.subTest(damage=relative):
                path = frozen if relative in ('missing','escape') else frozen/relative
                saved = path.rename(self.root/'saved')
                try:
                    if relative == 'escape':
                        path.symlink_to(saved, target_is_directory=True)
                    elif relative != 'missing':
                        path.write_bytes(saved.read_bytes()+b' ' if relative!='reference-binding.json' else b'{}')
                    resumed = self.resume_run(prior, core)
                    for job in (prior, resumed):
                        bindings = self.run_bindings(job)
                        author = SimpleNamespace(mode='proof', instruction_arm='yui', strategy_banks=bindings)
                        reply = bank.consult(author, {'bank':'lean','ids':['ST020']})
                        self.assertEqual(reply['status'], 'unavailable')
                        self.assertTrue(reply['reason'])
                        policy = bank.freeze_native_timeout_policy(self.root/'policy', binding=bindings['lean'])
                        self.assertEqual(policy['status'], 'UNAVAILABLE')
                        self.assertEqual(bank._consult_bank('basis', bindings['basis'], ['ST021'])['status'], 'cards')
                finally:
                    path.unlink(missing_ok=True)
                    saved.rename(path)

    def test_standalone_relative_log_directory_keeps_st020(self):
        logs = Path(os.path.relpath(self.root))
        binding = bank.reference_bindings(('lean',), logs/'strategy-reference')['lean']
        snapshot = bank.freeze_native_timeout_policy(logs/'harness', binding=binding)
        self.assertEqual(snapshot['status'], 'READY', snapshot.get('reason'))
        self.assertEqual(snapshot['card_sha256'], bank.sha(bank.BANK/'cards/ST020.json'))

    def test_catalog_then_conditional_advice_before_foundation_draft(self):
        intake = basis.BasisContract(self.root, TARGET)
        stage = self.stage(basis_author.BasisStage, 'basis-authoring', validator=intake)
        self.assertFalse(intake.drafts)
        title = 'Choose a cost-preserving level of abstraction'
        self.assertNotIn(title, stage.input_prompt + stage.system)
        self.assertFalse((stage.logs/'tools.jsonl').exists() and 'consult_strategy' in (stage.logs/'tools.jsonl').read_text())
        catalog = stage.dispatch('consult_strategy', {'bank':'basis'})
        self.assertEqual(catalog['status'], 'catalog')
        self.assertTrue({f'ST0{i}' for i in range(21,26)} <= {c['id'] for c in catalog['catalog']})
        self.assertTrue(all(set(c)=={'id','title','revision','obstacle','family','reference_environments'} for c in catalog['catalog']))
        # Selection is by ID; the author need not spell English tags or diagnose a failure.
        request = {'bank':'basis','ids':['ST021']}
        read = stage.dispatch('consult_strategy', request)
        self.assertEqual(stage.dispatch('consult_strategy', request), read)
        card, = read['cards']
        self.assertEqual(card['title'], title)
        self.assertIn('resource_target_explicit', card['preconditions'])
        self.assertIn('bit cost', card['negative_example'])
        self.assertNotIn('path', card['evidence'][0])
        self.assertFalse(intake.drafts)
        self.assertIsNone(stage.accepted)
        self.assertEqual(stage.api_calls, 0)
        self.assertEqual(stage.dispatch('consult_strategy', {'bank':'basis','ids':[]})['cards'], [])
        self.assertEqual(stage.dispatch('consult_strategy', {'bank':'lean'})['status'], 'invalid_query')

    def test_role_handoff_and_blinded_review(self):
        stage = self.stage(translation_author.InterfaceStage, 'translation-source-preparation')
        self.assertNotIn('consult_strategy', stage.tool_names)
        self.assertIn('consult_strategy', {t['name'] for t in stage.native_tools})
        self.assertIn('error', stage.dispatch('consult_strategy', {'bank':'basis'}))
        author = self.stage(translation_author.InterfaceStage, 'interface-authoring')
        self.assertEqual(author.dispatch('consult_strategy', {'bank':'basis','ids':['ST022']})['status'], 'cards')
        reviewer = self.stage(clean_stage.ArtifactStage, 'interface-semantic-review')
        self.assertNotIn('consult_strategy', reviewer.tool_names)
        self.assertIn('error', reviewer.dispatch('consult_strategy', {'bank':'lean'}))

    def test_frozen_standalone_inputs_and_read_corruption(self):
        live = self.root/'editable'
        shutil.copytree(bank.BASIS_BANK, live)
        with patch.object(bank, 'BASIS_BANK', live):
            stage = self.stage(basis_author.BasisStage, 'basis-authoring',
                               validator=basis.BasisContract(self.root, TARGET))
        args = {'bank':'basis','ids':['ST023']}
        before = stage.dispatch('consult_strategy', args)
        self.assertEqual(before['status'], 'cards')
        (live/'strategies.json').write_text('[]')
        self.assertEqual(stage.dispatch('consult_strategy', args), before)
        with patch.object(bank, 'BASIS_BANK', live):
            resumed = bank.reference_bindings(('basis',), stage.logs/'strategy-reference')
        self.assertEqual(resumed, stage.strategy_banks)
        frozen = Path(stage.strategy_banks['basis']['path'])
        for relative in ('evidence/resource-models.md','cards/ST023.json','index.json','strategies.json'):
            with self.subTest(relative=relative):
                path = frozen/relative
                original = path.read_bytes()
                path.write_bytes(original+b' ')
                self.assertEqual(stage.dispatch('consult_strategy', args)['status'], 'unavailable')
                path.write_bytes(original)
                self.assertEqual(stage.dispatch('consult_strategy', args), before)
        unknown = stage.dispatch('consult_strategy', {'bank':'basis','ids':['ST023','ST999']})
        self.assertEqual((unknown['status'], unknown['ids']), ('not_in_catalog', ['ST999']))
        catalog_before = stage.dispatch('consult_strategy', {'bank':'basis'})['catalog']
        with patch.object(stage, 'native_timeout_lean_version', '0.0'):
            self.assertEqual(stage.dispatch('consult_strategy', {'bank':'basis'})['catalog'],
                             catalog_before)
            self.assertEqual(stage.dispatch('consult_strategy', args), before)

        (frozen/'cards/ST023.json').unlink()
        (frozen/'cards/ST023.json').symlink_to(live/'cards/ST023.json')
        self.assertEqual(stage.dispatch('consult_strategy', args)['status'], 'unavailable')

    def test_later_case_stages_use_the_run_manifest_not_changes_to_the_bank(self):
        core = self.root/'runtime'
        frozen = core/'nl0/basis-bank'
        shutil.copytree(bank.BASIS_BANK, frozen)
        manifest = self.root/'runtime-manifest.json'
        rows = [{'relative_path':str(path.relative_to(core)), 'sha256':bank.sha(path)}
                for path in (frozen/'strategies.json', frozen/'index.json')]
        manifest.write_text(json.dumps({'runtime_root':str(core), 'files':rows}))
        (self.root/'job.json').write_text(json.dumps({'runtime_snapshot':{'manifest':{'sha256':bank.sha(manifest)}}}))
        with patch.object(bank, 'HERE', core/'nl02lean'), patch.object(bank, 'BASIS_BANK', frozen):
            first = bank.reference_bindings(('basis',), self.root/'unused')
            bank.bound_bank_data(first['basis'])
            (frozen/'strategies.json').write_text('[]')
            bank.build(frozen)
            later = bank.reference_bindings(('basis',), self.root/'unused')
            self.assertEqual(first, later)
            with self.assertRaisesRegex(ValueError, 'changed'):
                bank.bound_bank_data(later['basis'])
        self.assertFalse((self.root/'unused').exists())

    def test_advisory_cards_stay_outside_the_required_runtime(self):
        bound = {Path(r['path']):r['sha256'] for r in controller_common.runtime_bindings()}
        ids = set()
        for root in (bank.BASIS_BANK, bank.BANK):
            cards = json.loads((root/'strategies.json').read_text())
            index = json.loads((root/'index.json').read_text())
            self.assertTrue(ids.isdisjoint(index['metadata']))
            self.assertEqual(set(index['metadata']), {c['id'] for c in cards})
            ids.update(index['metadata'])
            for row in cards:
                bank.validate_card(row, root)
                for relative in ('strategies.json','index.json',f"cards/{row['id']}.json",
                                 *(e['path'] for e in row['evidence'])):
                    path = root/relative
                    self.assertNotIn(path,bound)
        self.assertTrue({'ST012','ST015','ST020',*(f'ST0{i}' for i in range(21,27))} <= ids)

    def test_invalid_reference_does_not_displace_the_compiler_diagnostic(self):
        contract = support.FIXTURES/'lean/examples/case1_norm_sup/contract.json'
        stage = model_pilot.Stage(self.root/'proof', contract, 'proof', None,
                                  norm_plan(contract), 'T001')
        self.addCleanup(shutil.rmtree, stage.work, True)
        stage.last_diagnostic = 'prior Lean diagnostic'
        reply = stage.dispatch('consult_strategy', {'bank':'lean', 'ids':['../irrelevant']})
        self.assertEqual(reply['status'], 'invalid_query')
        self.assertEqual(stage.last_diagnostic, 'prior Lean diagnostic')
        self.assertIsNone(stage.accepted)

    def test_direct_proof_cannot_dispatch_either_lookup_by_name(self):
        directory = support.FIXTURES/'lean/examples/case1_norm_sup'
        contract = directory/'contract.json'
        stage = model_pilot.Stage(self.root/'direct', contract, 'proof', None,
                                  norm_plan(contract), 'T001', instruction_arm='direct')
        self.addCleanup(shutil.rmtree, stage.work, True)
        for name, args in [('consult_strategy', {'bank':'lean'}),
                           ('find_strategies', {'query_json':'{"family":"interface"}'})]:
            self.assertNotIn(name, stage.tool_names)
            with self.assertRaises(PermissionError):
                stage.dispatch(name, args)
        self.assertIsNone(stage.accepted)


if __name__ == '__main__':
    unittest.main()
