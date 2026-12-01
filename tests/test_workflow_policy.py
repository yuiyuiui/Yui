"""End-to-end wiring controls with mocked model gates, never exercise passes."""
import harness_support

from pathlib import Path
import tempfile
import unittest
import shutil
from unittest.mock import patch

import audit_a_campaign as a
import full_workflow as f
from execution_health import StageFailure
import execution_state as e


class WorkflowPolicyTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.results=self.root/'generated';self.results.mkdir(parents=True)
        self.source=self.results/'source';self.source.mkdir()
        for name in ['spec.json','nl0.json']:(self.source/name).write_text('{}')

    def tearDown(self):self.tmp.cleanup()

    def submitted_fixture(self):
        from author_check import digest
        import acceptance
        directory=self.results/'author';stage=directory/'stage';case=stage/'case'
        case.mkdir(parents=True)
        for p in (a.CORE/'tests/fixtures/closed-addition').iterdir():
            if p.is_file() and p.name!='audit-a.json':shutil.copyfile(p,case/p.name)
        value={'spec':a.json.loads((case/'spec.json').read_text()),
               'graph':a.json.loads((case/'nl0.json').read_text())}
        authority=acceptance.current().metadata();key=digest(value)
        a.write(stage/'accepted.json',value)
        a.write(case/'author-check-progress.json',{'content_sha256':key,'author_release_ready':True,
            'reported_readiness':'no_known_issue','open_issues':[],'acceptance_contract':authority})
        row={'status':'ACCEPTED','temporary_workspace_removed':True,'isolation_violation':False,
            'execution_health':'NO_RECORDED_FAULT','usage':{'complete':True},
            'transport_health':{'status':'NO_RECORDED_FAULT','faults':[],'uncertainty':[]},
            'exposure':{'status':'NATIVE-CODEX-CONTEXT-CHECK-PASSED','configured_model':__import__('native_carrier').MODEL,'errors':[] ,'acceptance_contract':authority}}
        a.write(stage/'result.json',row)
        (stage/'tools.jsonl').write_text(a.json.dumps({'tool':'submit_draft','result':{
            'stage_complete':True,'author_closing_check':{'author_release_ready':True,'content_sha256':key}}})+'\n')
        return directory,row

    def test_complete_source_recovered_transport_can_be_audited_without_timing_upgrade(self):
        directory,row=self.submitted_fixture();row['execution_health']='FAULT'
        row['usage']['complete']=False
        row['transport']='native-codex-stdio-v1'
        row['transport_health']={'status':'FAULT','faults':[{'kind':'NATIVE_PROVIDER_ERROR',
            'details':{'codexErrorInfo':'responseStreamDisconnected'}}],'uncertainty':[]}
        a.write(directory/'stage/result.json',row)
        result=f.nl0_artifact_for_audit(directory)
        self.assertTrue(result['author_artifact_ready_for_audit'])
        self.assertFalse(result['author_timing_qualified'])
        self.assertFalse(result['execution']['execution_qualified'])
        self.assertEqual(result['transport_recovery_disclosure'],row['transport_health'])
        self.assertEqual(f.accepted(directory),row)
        self.assertEqual(a.json.loads((directory/'stage/result.json').read_text()),row)

    def test_native_unknown_stream_disconnect_needs_the_exact_resume_receipt(self):
        from copy import deepcopy
        from execution_health import known_transport_recovery

        directory,row=self.submitted_fixture()
        stage=directory/'stage'
        incident='recorded-disconnect'
        receipt=stage/'error-incidents'/f'{incident}.json'
        receipt.parent.mkdir()
        error={'code':'native_unknown_error','codexErrorInfo':'other',
               'message':'stream disconnected before completion: The request ended early.'}
        row.update(mode='nl0-local-authoring',stage_log_path=str(stage),native_thread_id='same-thread',
            execution_health='FAULT',transport='native-codex-stdio-v1',
            transport_health={'status':'FAULT','faults':[{'kind':'NATIVE_PROVIDER_ERROR','details':error}],
                              'uncertainty':[]})
        resume={'incident':incident,'state':'RESUMED','resumable':True,'resumed_at_utc':'2026-11-30T08:20:23+00:00',
                'fault':{'category':'model_unknown'},'logs':str(stage),'stage':row['mode'],
                'checkpoint':{'thread_id':row['native_thread_id'],'turn_id':'interrupted-turn'},
                'error':error,'control':{'incident':incident,'action':'resume'}}

        def store(value, *, bind_receipt=True):
            a.write(receipt,value)
            if bind_receipt:
                row['error_pauses']=[a.bind(receipt)]
            a.write(stage/'result.json',row)

        store(resume)
        ready=f.nl0_artifact_for_audit(directory)
        self.assertTrue(ready['author_artifact_ready_for_audit'])
        self.assertFalse(ready['author_timing_qualified'])

        archive=self.root/'archived-execution';archive.mkdir()
        shutil.copyfile(receipt,archive/(a.bind(receipt)['sha256']+'.json'))
        self.assertTrue(known_transport_recovery(row,archived=(archive,stage/'result.json')))

        for mutation in (
            {'state':'PAUSED_ERROR'}, {'logs':str(stage.with_name('other-stage'))},
            {'stage':'audit-a-global'}, {'checkpoint':{'thread_id':'other-thread'}},
            {'error':{**error,'message':error['message']+' Different interruption.'}},
        ):
            with self.subTest(mutation=mutation):
                store({**resume,**mutation})
                with self.assertRaisesRegex(StageFailure,'disclosed recovered transport'):
                    f.nl0_artifact_for_audit(directory)

        store(resume)
        store({**resume,'resumable':False},bind_receipt=False)
        with self.assertRaisesRegex(StageFailure,'disclosed recovered transport'):
            f.nl0_artifact_for_audit(directory)
        receipt.unlink()
        with self.assertRaisesRegex(StageFailure,'disclosed recovered transport'):
            f.nl0_artifact_for_audit(directory)

        unrelated=deepcopy(row)
        for details in ({**error,'message':'Unknown provider error.'},
                        {**error,'code':'local_protocol_rejected'}):
            row['transport_health']['faults'][0]['details']=details
            store({**resume,'error':details})
            with self.assertRaisesRegex(StageFailure,'disclosed recovered transport'):
                f.nl0_artifact_for_audit(directory)
        store(resume)
        unrelated['error_pauses']=row['error_pauses']
        unrelated['local_protocol_fault']={'reason':'synthetic protocol rejection'}
        a.write(stage/'result.json',unrelated)
        with self.assertRaisesRegex(StageFailure,'disclosed recovered transport'):
            f.nl0_artifact_for_audit(directory)

    def test_incomplete_or_faulted_sources_cannot_bypass_first_a_eligibility(self):
        directory,original=self.submitted_fixture()
        import copy
        variants=[]
        for status in ['UNFINISHED','BLOCKED','CANCELLED']:
            row=copy.deepcopy(original);row['status']=status;variants.append(row)
        row=copy.deepcopy(original);row['isolation_violation']=True;variants.append(row)
        row=copy.deepcopy(original);row['execution_fault']='controller error';variants.append(row)
        row=copy.deepcopy(original);row['exposure']['configured_model']='other-model';variants.append(row)
        row=copy.deepcopy(original);row['exposure']['errors']=['configuration mismatch'];variants.append(row)
        row=copy.deepcopy(original);row['execution_health']='UNVERIFIED';variants.append(row)
        row=copy.deepcopy(original);row['execution_health']='FAULT'
        row['transport_health']['faults']=[{'kind':'TOOL_SERVICE_ERROR'}];variants.append(row)
        for row in variants:
            a.write(directory/'stage/result.json',row)
            with self.assertRaises((StageFailure,e.Cancelled)):f.nl0_artifact_for_audit(directory)
            with self.assertRaises((StageFailure,e.Cancelled)):f.accepted(directory)

    def test_source_must_match_real_submit_and_current_release_binding(self):
        directory,row=self.submitted_fixture()
        progress=directory/'stage/case/author-check-progress.json'
        value=a.json.loads(progress.read_text());value['author_release_ready']=False;a.write(progress,value)
        with self.assertRaises(StageFailure):f.nl0_artifact_for_audit(directory)
        value['author_release_ready']=True;a.write(progress,value)
        (directory/'stage/tools.jsonl').write_text('')
        with self.assertRaisesRegex(StageFailure,'matching complete author submit'):
            f.nl0_artifact_for_audit(directory)

    def test_tool_execution_fault_survives_the_missing_submission_gate(self):
        directory,row=self.submitted_fixture()
        row.update(status='UNFINISHED',execution_health='FAULT',
            execution_fault='OSError: Synthetic disk failure',
            tool_execution_fault={'tool':'probe_library','error_type':'OSError','retryable':False})
        a.write(directory/'stage/result.json',row)
        with self.assertRaises(StageFailure) as stopped:f.nl0_artifact_for_audit(directory)
        result=stopped.exception.result
        self.assertEqual(result['status'],'EXECUTION_FAULT')
        self.assertIn('disk failure',result['error'])
        self.assertEqual(result['tool_execution_fault']['tool'],'probe_library')
        self.assertTrue(result['checkpoint']['preserve_completed_work'])
        self.assertFalse(result['checkpoint']['restart_whole_workflow'])

    def test_unchanged_accepted_source_does_not_launch_a_new_audit(self):
        (self.source/'audit-a.json').write_text('{}')
        with patch.object(a.nl0,'validate',return_value=({'current_standard_receipt_valid':True,'audit_status':'SYNTHETIC_ONLY'},)),\
             patch.object(a,'prepare') as prepare,patch.object(a,'run') as run,patch.object(a,'collect') as collect:
            result=f.audit_source('neutral',self.source,'new-audit',None,lambda *args,**kwargs:None)
        self.assertTrue(result['reused_unchanged_acceptance'])
        prepare.assert_not_called();run.assert_not_called();collect.assert_not_called()


if __name__=='__main__':unittest.main()
