"""Offline carrier acceptance examples. No provider calls or personal settings."""
import argparse
import json
import os
from pathlib import Path
import queue
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import harness_support
import acp_client
import entrypoint
import fault_control
import jobs
import native_client
from native_carrier import NativeCarrier
import local_config
import project_config
import runtime_config


class CarrierTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.parser = argparse.ArgumentParser()
        entrypoint.parsers(self.parser.add_subparsers(dest='command'))

    def init(self, *args):
        return entrypoint.dispatch(self.parser.parse_args(['init-config', str(self.root), *args]))

    def test_new_projects_use_private_settings_and_legacy_projects_keep_their_bytes(self):
        with local_config.use(None):
            value = self.init('--carrier', 'agy')
            path = self.root/'.yui/yui-config.json'
            self.assertEqual(Path(value['path']), path)
            self.assertEqual(self.init()['configuration']['carrier'], 'agy')
            self.assertEqual(value['configuration']['model']['id'], 'gemini-4-neon')
            self.assertFalse((self.root/'yui-config.json').exists())
            original = path.read_bytes()
            with self.assertRaisesRegex(ValueError, 'Carrier differs'):
                self.init('--carrier', 'opencode')
            self.assertEqual(path.read_bytes(), original)
            previous = json.loads(project_config.template().read_bytes())
            previous.pop('carrier', None)
            path.unlink()
            legacy = self.root/'yui-config.json'
            raw = json.dumps(previous, indent=3)
            legacy.write_text(raw)
            self.assertEqual(Path(self.init()['path']), legacy)
            self.assertEqual(legacy.read_text(), raw)
            self.assertFalse(path.exists())
            for invalid in ('any', '', True, None, []):
                with self.assertRaises(ValueError):
                    project_config.validate(dict(previous, carrier=invalid))

    def test_project_symlink_cannot_redirect_configuration_into_installation(self):
        (self.root/'.yui').symlink_to(harness_support.CORE, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.init()

    def test_opencode_starts_unselected_and_never_dispatches_an_implicit_model(self):
        with local_config.use(self.opencode_host()):
            config = self.init('--carrier','opencode')['configuration']
            file = self.root/project_config.PROJECT_FILE
            original = file.read_bytes()
            for base in project_config.groups(config).values():
                self.assertIsNone(base['id'])
            with self.assertRaisesRegex(ValueError,'provider/model'):
                project_config.connection_project(self.root)
            with self.assertRaises(ValueError):
                project_config.validate(config)
            proof = self.root/'proof.md'
            proof.write_text('Synthetic proof')
            with patch.object(jobs,'prepare') as prepare, patch('target_selection.resolve') as target:
                for cmd in ('prepare','run'):
                    args = self.parser.parse_args([cmd,str(proof),'--track','nl0'])
                    with self.assertRaisesRegex(ValueError,'provider/model'):
                        entrypoint.dispatch(args)
                prepare.assert_not_called()
                target.assert_not_called()
            args.nl0_model = 'chosen/flash'
            self.assertEqual(entrypoint.profiles(args,config)['nl0']['id'],'chosen/flash')
            args.track = 'full'
            with self.assertRaisesRegex(ValueError,'provider/model'):
                entrypoint.profiles(args,config)
            args.lean_model = 'second/lean'
            self.assertEqual(entrypoint.profiles(args,config)['lean']['id'],'second/lean')
            self.assertEqual(file.read_bytes(),original)
            config['model']['id'] = 'chosen/flash'
            file.write_text(json.dumps(config))
            project = project_config.connection_project(self.root,lean=False)
            self.assertEqual(project['model']['id'],'chosen/flash')
            self.assertIsNone(json.loads(file.read_text())['phase_models']['nl0_to_lean']['id'])

    def test_opencode_null_is_only_an_installation_or_project_placeholder(self):
        local = self.opencode_host()
        native = local['host']['opencode']
        native['providers'] = []
        del native['account']
        local['profiles'] = {k:dict(p,id=None) for k,p in local['profiles'].items()}
        with local_config.use(local):
            with self.assertRaises(ValueError):
                runtime_config.model_profile('proof')
            with self.assertRaises(ValueError):
                local_config.rules.validate_runtime(local_config.for_job(local,local['profiles'],None))
        native['account'] = 'should not be selected'
        with self.assertRaises(ValueError):
            local_config.rules.validate_config(local)

    def relay(self, name='relay'):
        directory = self.root if name=='relay' else self.root/name
        directory.mkdir(exist_ok=True)
        with local_config.use(None):
            config = project_config.open_project(directory,carrier='opencode')
        for profile in project_config.groups(config).values():
            profile['id'] = name+'/flash'
        config['session_template'] = {'providers':{name:{
            'name':'Private service', 'env':['SERVICE_API_KEY'],
            'package':'@opencode/ai/providers/openai-compatible',
            'settings':{'baseURL':'https://example.invalid/v1'},
            'models':{'flash':{'capabilities':{'tools':True},'limit':{'context':32000}}}}}}
        return config

    def test_project_session_is_data_only_and_never_overrides_isolation(self):
        config = self.relay()
        template = config['session_template']
        self.assertEqual(project_config.validate(config),config)
        for bad in (None, [], {'permission':{'*':'allow'}}, {'plugin':['external']},
                    {'providers':[]}, {'accounts':{'relay':'--other'}},
                    {'providers':{'relay':{'settings':{'apiKey':'sensitive'}}}},
                    {'providers':{'relay':{'settings':{'headers':{'Authorization':'sensitive'}}}}},
                    {'providers':{'relay':{'settings':{'baseURL':'https://user:secret@example.invalid'}}}},
                    {'providers':{'relay':{'env':['NAME=secret']}}},
                    {'providers':{'relay':{'package':'file:///tmp/other'}}}):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                project_config.validate(dict(config,session_template=bad))
        for key in ('agy','codex'):
            with self.assertRaises(ValueError):
                project_config.validate(dict(config,carrier=key,session_template=template))

    def test_custom_endpoint_requires_an_explicit_project_before_dispatch(self):
        config = self.relay()
        (self.root/project_config.PROJECT_FILE).write_text(json.dumps(config))
        child = self.root/'nested'
        child.mkdir()
        source = child/'input.md'
        source.write_text('Synthetic input')
        with patch.object(jobs,'prepare') as prepare, patch('target_selection.resolve') as resolve:
            resolve.return_value = {'status':'NEEDS_TARGET'}
            for command in ('prepare','run'):
                args = [command,str(source),'--track','nl0']
                with self.assertRaisesRegex(ValueError,'--project-dir'):
                    entrypoint.dispatch(self.parser.parse_args(args))
                result = entrypoint.dispatch(self.parser.parse_args([*args,'--project-dir',str(self.root)]))
                self.assertEqual(result,resolve.return_value)
            self.assertEqual(resolve.call_count,2)
            prepare.assert_not_called()

    def opencode_host(self):
        from local_setup_fixtures import configuration
        local = configuration(self.root/'host')
        host = local['host']
        executable = host.pop('codex')
        host['opencode'] = {key:executable[key] for key in ('binary_path','sha256','version')}
        host['opencode'].update(carrier='opencode',providers=['previous'],account='old account')
        local['profiles'] = {k:dict(p,id='previous/model') for k,p in local['profiles'].items()}
        return local

    def test_project_checks_use_distinct_profiles_and_leave_local_defaults_alone(self):
        import setup_checks
        local = self.opencode_host()
        config = self.relay()
        config['stages']['audit-a'] = {'id':'review/model'}
        config['stages']['audit-b'] = {'id':'closure/model'}
        config['session_template']['accounts'] = {'relay':'project account'}
        file = self.root/project_config.PROJECT_FILE
        file.write_text(json.dumps(config))
        calls = []
        class Probe:
            def __init__(self, logs, contract, **kwargs):
                self.logs = logs
                self.mode = kwargs['phase']
                self.model = runtime_config.model_profile(self.mode)['id']
            def execute(self):
                calls.append((self.model,acp_client.stage_template(self),runtime_config.host_tools()['opencode']))
                self.logs.mkdir()
                (self.logs/'result.json').write_text('{}')
                return {'status':'ACCEPTED','execution_health':'NO_RECORDED_FAULT',
                        'identity_and_input_boundary_verified':True},None
            def release_resources(self,reason):
                pass
        with patch('clean_stage.ArtifactStage',Probe),local_config.use(local):
            for lean in (False,True):
                calls.clear()
                directory = self.root/str(lean)
                directory.mkdir()
                project = project_config.connection_project(self.root)
                setup_checks.project_provider(directory,project,lean=lean)
                self.assertCountEqual([m for m,_,_ in calls],
                                      ['relay/flash','review/model']+(['closure/model'] if lean else []))
                for _,template,native in calls:
                    self.assertEqual(template,config['session_template'])
                    self.assertNotIn('account',native)
                self.assertNotIn('example.invalid',(directory/'provider.json').read_text())
                self.assertEqual(local_config.current(),local)
            other = self.relay('other')
            self.assertEqual(acp_client.project_binding(local['host']['opencode'],other)['providers'],['other'])
            legacy = self.relay('previous')
            del legacy['session_template']
            self.assertEqual(acp_client.project_binding(local['host']['opencode'],legacy),local['host']['opencode'])

    def test_frozen_opencode_job_uses_project_provider_and_only_its_own_account(self):
        local = self.opencode_host()
        config = self.relay()
        config['stages']['audit-a'] = {'id':'review/model'}
        config['session_template']['accounts'] = {'review':'review account'}
        file = self.root/project_config.PROJECT_FILE
        file.write_text(json.dumps(config))
        problem = self.root/'proof.md'
        problem.write_text('A synthetic proof.')
        with local_config.use(local),local_config.select('opencode'):
            job = jobs.prepare(problem,track='nl0',profiles=project_config.groups(config),configuration=config)
            self.assertEqual(local_config.current(),local)
        self.assertEqual(job['native_components']['providers'],['relay','review'])
        self.assertNotIn('account',job['native_components'])
        self.assertEqual(job['local_configuration']['host']['opencode'],job['native_components'])
        file.write_text('{}')
        with jobs.scientific_context(job),patch.object(acp_client,'connect') as connect:
            for mode, name, account in [('nl0','relay',None), ('audit-a','review','review account')]:
                profile = runtime_config.model_profile(mode)
                stage = SimpleNamespace(model=profile['id'],model_selection=profile,
                    work=self.root/mode,logs=self.root,system='synthetic')
                env = {}
                acp_client.launch(stage,runtime_config.host_tools()['opencode'],env)
                settings = json.loads((stage.work/'state/config/opencode/opencode.json').read_bytes())
                self.assertEqual(settings['enabled_providers'],[name])
                self.assertEqual(settings.get('providers',{}),
                                 config['session_template']['providers'] if name=='relay' else {})
                self.assertEqual(settings['model'],profile['id'])
                self.assertEqual(settings['permission']['*'],'deny')
                self.assertEqual(env['OPENCODE_DISABLE_EXTERNAL_SKILLS'],'1')
                self.assertEqual(connect.call_args.args[-1],account)
                self.assertNotIn('baseURL',(stage.logs/'native-client.json').read_text())
            project_config.for_run(job).write_text('{}')
            with self.assertRaisesRegex(ValueError,'configuration changed'):
                acp_client.launch(stage,job['native_components'],{})
            self.assertEqual(connect.call_count,2)

    def test_each_carrier_has_its_own_setup_and_frozen_role(self):
        with local_config.use(None), local_config.select('agy'):
            self.assertEqual(local_config.path(), harness_support.CORE/'.runtime/agy/local-config.json')
            with self.assertRaises(local_config.rules.SetupRequired):
                runtime_config.verify()
            with local_config.use({'host':{'opencode':{}}}, provisional=True):
                self.assertEqual(local_config.carrier(), 'opencode')
            self.assertEqual(local_config.carrier(), 'agy')
        self.assertEqual(local_config.carrier(), 'codex')

    def test_owner_notification_stays_local_for_acp(self):
        for key in acp_client.TRANSPORTS:
            with local_config.use(None), local_config.select(key), patch.dict(os.environ, CODEX_THREAD_ID='other'):
                fault_control.capture_owner(self.root, carrier=key)
                context = json.loads((self.root/'owner-context.json').read_bytes())
                self.assertIsNone(context['thread_id'])
                with patch('fault_control.subprocess.run') as send:
                    self.assertEqual(fault_control.queue_notification('other', 'test')['status'], 'LOCAL_LOG_ONLY')
                    send.assert_not_called()

    def test_model_and_effort_must_match_the_chosen_provider(self):
        for key, field in [('agy','thought_level'), ('opencode','effort')]:
            profile = {'id':'chosen','reasoning_effort':'high'}
            actual = {'model':'chosen',field:'high'}
            self.assertEqual(acp_client.selection(key, profile, actual), actual)
            for bad in ({}, {**actual,'model':'fallback'}, {**actual,field:'low'}):
                with self.assertRaises(ValueError):
                    acp_client.selection(key, profile, bad)
        self.assertEqual(acp_client.provider('deepseek/deepseek-flash'), 'deepseek')
        with self.assertRaises(ValueError):
            acp_client.provider('unrouted')

    def test_permission_only_for_assigned_tools_and_their_local_schemas(self):
        stage = SimpleNamespace(work=self.root, tool_names={'submit_draft'})
        def request(name, args, reject=True):
            options = [{'kind':'allow_once','optionId':'yes'}]
            if reject:
                options.append({'kind':'reject_once','optionId':'no'})
            return acp_client.permission(stage, {'toolCall':{'name':name,'args':args},
                                                  'options':options})['outcome']
        args = {'ServerName':'yui_stage','ToolName':'submit_draft'}
        self.assertEqual(request('call_mcp_tool', args)['optionId'], 'yes')
        for other in ({'ServerName':'foreign'},{'ToolName':'shell'}):
            self.assertEqual(request('call_mcp_tool', {**args,**other})['optionId'], 'no')
        schema = self.root/'state/gemini/antigravity-cli/mcp/yui_stage/submit_draft.json'
        self.assertEqual(request('read_file', {'Path':str(schema)})['optionId'], 'yes')
        self.assertEqual(request('read_file', {'Path':str(self.root/'other.json')})['optionId'], 'no')
        self.assertEqual(request('shell', {}, reject=False), {'outcome':'cancelled'})

    def start_session(self):
        tools = [{'name':'submit_draft','description':'submit','inputSchema':{'type':'object'}}]
        stage = SimpleNamespace(work=self.root,logs=self.root,tools=tools,tool_names={'submit_draft'},
                                active_turn_id='acp-7',thread_id='one',submission_closed=False,
                                inbox=queue.Queue(),model_calls={})
        stage.acp = acp_client.Session(stage,'opencode')
        self.addCleanup(stage.acp.bridge.close)
        stage.acp.prompt_id = 7
        return stage

    def test_mcp_dispatch_stays_on_the_stage_thread_and_rejects_late_calls(self):
        stage = self.start_session()
        bridge = stage.acp.bridge
        replies = []
        bridge.handle({'method':'tools/list'}, replies.append)
        self.assertEqual(replies.pop()['result']['tools'], stage.tools)
        call = {'method':'tools/call','id':4,'params':{'name':'submit_draft','arguments':{'proof':1}}}
        bridge.handle({**call,'params':{'name':'shell'}}, replies.append)
        self.assertIn('error', replies.pop())
        thread = threading.Thread(target=bridge.handle,args=(call,replies.append))
        thread.start()
        msg = stage.acp.consume(stage.inbox.get(timeout=3))
        params = msg['params']
        native_client.validate_tool(stage,params)
        with self.assertRaises(PermissionError):
            native_client.validate_tool(stage,{**params,'arguments':{'proof':2}})
        with self.assertRaises(PermissionError):
            native_client.validate_tool(stage,{**params,'turnId':'acp-8'})
        NativeCarrier.reply_tool(stage,msg,{'result':{'success':True,'contentItems':[{'type':'inputText','text':'ok'}]}})
        thread.join(3)
        self.assertFalse(thread.is_alive())
        self.assertEqual(replies.pop()['result'],{'isError':False,'content':[{'type':'text','text':'ok'}]})
        stage.submission_closed = True
        bridge.handle(call,replies.append)
        self.assertIn('error', replies.pop())
        self.assertTrue(stage.inbox.empty())

    def test_terminal_requires_an_actual_reply_and_preserves_provider_faults(self):
        stage = self.start_session()
        consume = stage.acp.consume
        with self.assertRaises(PermissionError):
            consume({'method':'session/update','params':{'sessionId':'another'}})
        self.assertIsNone(consume({'method':'turn/completed','params':{}}))
        unrelated = {'id':3,'result':{'stopReason':'end_turn'}}
        self.assertEqual(consume(unrelated),unrelated)
        self.assertEqual(stage.acp.prompt_id,7)
        for reason,status in [('cancelled','interrupted'), ('end_turn','completed'), ('other','failed')]:
            stage.acp.prompt_id = 7
            msg = consume({'id':7,'result':{'stopReason':reason}})
            self.assertEqual(msg['params']['turn']['status'],status)
            self.assertIsNone(stage.acp.prompt_id)
        for name,code in [('provider.quota','insufficient_quota'),('provider.free-limit','usage_limit_reached')]:
            stage.acp.prompt_id = 7
            fault = {'code':-32000,'data':{'errorName':name}}
            msg = consume({'id':7,'error':fault})
            self.assertEqual(msg['params']['turn']['error'],{'code':code,'cause':fault})

    def test_opencode_routes_only_the_selected_provider_through_a_private_pipe(self):
        env = {'HOME':str(self.root/'private')}
        with patch('acp_client.subprocess.Popen') as launch, patch('acp_client.subprocess.run') as run:
            source = launch.return_value.__enter__.return_value
            source.wait.return_value = run.return_value.returncode = 0
            acp_client.connect('cli', 'opencode', self.root, env, None)
            launch.assert_not_called()
            acp_client.connect('cli', 'example', self.root, env, 'alternate')
            self.assertEqual(launch.call_args.args[0], ['cli','auth','export','example'])
            install, switch = run.call_args_list
            self.assertEqual(install.args[0], ['cli','auth','import','--standalone'])
            self.assertIs(install.kwargs['stdin'], source.stdout)
            self.assertEqual(switch.args[0], ['cli','auth','switch','example','alternate','--standalone'])
            for call in (install,switch):
                self.assertIs(call.kwargs['env'],env)
            run.reset_mock()
            run.return_value.returncode = 1
            with self.assertRaisesRegex(ValueError, 'could not connect'):
                acp_client.connect('cli', 'example', self.root, env, 'alternate')
            self.assertEqual(run.call_count,1)

    def test_session_confirms_choices_and_records_only_a_redacted_endpoint(self):
        import io
        stage = self.start_session()
        stage.rpc_id = 0
        stage.system = 'Review only the supplied proof.'
        stage.model = 'example/selected'
        stage.model_selection = {'id':stage.model,'reasoning_effort':'high'}
        stage.harness_version = 'test'
        stage.proc = SimpleNamespace(stdin=io.StringIO())
        stage.send = lambda method, params: NativeCarrier.send(stage,method,params)
        (self.root/'native-client.json').write_text('{}')
        actual = {'model':'example/other','effort':'low'}
        changes = []

        def respond(method, params, **kwargs):
            stage.send(method,params)
            if method=='initialize':
                return {'protocolVersion':1,'agentCapabilities':{'mcpCapabilities':{'http':True}}}
            if method=='session/set_config_option':
                self.assertEqual(params['sessionId'],'one')
                changes.append(params['configId'])
                actual[params['configId']] = params['value']
            return {'sessionId':'one','configOptions':[{'id':k,'currentValue':v} for k,v in actual.items()]}

        stage.rpc = respond
        stage.acp.open()
        self.assertEqual(changes,['model','effort'])
        self.assertEqual(stage.acp.confirmed,{'model':stage.model,'effort':'high'})
        stage.acp.begin('Bound work')
        stage.acp.cancel()
        messages = [json.loads(line) for line in stage.proc.stdin.getvalue().splitlines()]
        self.assertEqual(messages[1]['params']['mcpServers'], [stage.acp.bridge.descriptor])
        self.assertEqual(messages[-2]['params']['prompt'], [
            {'type':'text','text':stage.system},{'type':'text','text':'Bound work'}])
        self.assertEqual(messages[-1]['method'],'session/cancel')
        self.assertNotIn('id',messages[-1])
        self.assertIsNotNone(stage.acp.prompt_id)
        saved = (self.root/'client.jsonl').read_text()
        self.assertNotIn(stage.acp.bridge.path,saved)
        self.assertIn('loopback:redacted',saved)
