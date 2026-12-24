"""Antigravity and OpenCode ACP transports for the existing native stage loop."""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

from acp_mcp import Bridge, SERVER

TRANSPORTS = {'agy':'native-agy-acp-v1','opencode':'native-opencode-acp-v1'}
CONFIG = 'effective-acp.json'


def settings(key, profile):
    return {'transport':TRANSPORTS[key],'model':profile['id'],'effort':profile['reasoning_effort'],
            'mcp':SERVER,'allow_fallback':False,'filesystem':False,'terminal':False}


def sandbox(work, binary, key):
    # Both CLIs launch their own localhost service. The model has no host RPCs.
    reads = [work,Path('/System'),Path('/usr/lib'),Path('/usr/share'),
             Path('/private/var/db/dyld'),Path('/private/var/db/timezone'),Path('/private/etc/ssl')]
    files = [binary,Path('/dev/null'),Path('/dev/random'),Path('/dev/urandom'),
             Path('/private/etc/localtime'),Path('/private/etc/hosts'),Path('/private/etc/resolv.conf')]
    executables = [binary]
    if key=='agy':
        reads.extend([Path.home()/'Library/Keychains',Path('/Library/Keychains')])
        executables.append(Path('/usr/bin/security'))
        files.append(Path('/usr/bin/security'))
    def rules(op, paths):
        return ' '.join('('+op+' '+json.dumps(str(p))+')' for p in sorted(set(paths)))
    parents = {p for path in reads+files for p in path.parents}
    return '\n'.join([
        '(version 1)', '(allow default)',
        '(deny network-inbound (require-not (local ip "localhost:*")))',
        '(deny network-bind (require-not (local ip "localhost:*")))',
        '(deny process-exec (require-not (require-any '+rules('literal',executables)+')))',
        '(deny file-read-data (require-not (require-any '+rules('subpath',reads)+' '+
        rules('literal',files+list(parents))+')))',
        '(deny file-write* (require-not (require-any (literal "/dev/null") '+
        rules('subpath',[work/d for d in ('home','tmp','state')])+')))',
    ])+'\n'


def provider(model):
    name, sep, target = model.partition('/')
    if not sep or not target or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9._-]*',name):
        raise ValueError('OpenCode expects a provider/model ID')
    return name


def check_definition(value):
    """Keep connection secrets and external file/environment substitutions out of snapshots."""
    if isinstance(value,dict):
        for key,child in value.items():
            field = re.sub(r'[^a-z0-9]', '', key.lower())
            if (field in {'auth','authorization','headers','credentials','password','secret','token','key'}
                    or field.endswith(('apikey','accesstoken','refreshtoken','clientsecret'))):
                raise ValueError('Use OpenCode login for credentials, not session_template')
            if field in {'baseurl','url','endpoint'}:
                url = urlsplit(child) if isinstance(child,str) else None
                if not (url and url.hostname and url.scheme in {'http','https'} and
                        url.username is None and not url.query and not url.fragment):
                    raise ValueError('Use a service URL without embedded credentials, query or fragment')
            check_definition(child)
    elif isinstance(value,list):
        for child in value:
            check_definition(child)
    elif isinstance(value,str) and ('{file:' in value or '{env:' in value):
        raise ValueError('Session definitions must be self-contained')


def session_template(config):
    template = config.get('session_template',{})
    if not isinstance(template,dict) or set(template)-{'providers','accounts'}:
        raise ValueError('Expected only OpenCode providers and account labels in session_template')
    definitions, accounts = template.get('providers',{}), template.get('accounts',{})
    if not isinstance(definitions,dict) or not isinstance(accounts,dict):
        raise ValueError('Expected provider and account objects')
    for name in definitions.keys() | accounts.keys():
        if provider(name+'/model') != name:
            raise ValueError('Invalid OpenCode provider ID')
    for name,label in accounts.items():
        if name=='opencode' or not isinstance(label,str) or not label.strip() or label.startswith('-'):
            raise ValueError('Invalid OpenCode account label')
    for definition in definitions.values():
        if not isinstance(definition,dict) or not definition:
            raise ValueError('Expected an OpenCode provider definition')
        names = definition.get('env',[])
        if not isinstance(names,list) or not all(isinstance(n,str) and re.fullmatch(r'[A-Za-z_]\w*',n) for n in names):
            raise ValueError('OpenCode env may contain variable names only')
        package = definition.get('package')
        if package is not None and not (isinstance(package,str) and
                re.fullmatch(r'@opencode/ai/providers/[a-zA-Z0-9][\w.-]*',package)):
            raise ValueError('Select a built-in OpenCode provider package')
        check_definition(definition)
    return template


def project_binding(native, config):
    """Keep the installation identity. Each job selects its own integrations."""
    import project_config
    profiles = [*project_config.groups(config).values(), *config['stages'].values()]
    names = sorted({provider(p['id']) for p in profiles if 'id' in p})
    result = dict(native,providers=names)
    if names != native['providers'] or config.get('session_template'):
        result.pop('account',None)
    return result


def stage_template(stage):
    # First-install probes have no frozen job. Keep the reviewed connection
    # in memory so the machine's setup evidence never becomes a project template.
    if getattr(stage,'mode',None)=='setup-provider' and hasattr(stage,'probe_template'):
        return stage.probe_template
    import project_config
    raw = project_config.source().read_bytes()
    if hashlib.sha256(raw).hexdigest()!=stage.model_selection['config_sha256']:
        raise ValueError('OpenCode project configuration changed before session start')
    return session_template(json.loads(raw))


def connect(binary, name, work, env, account):
    """Only the selected integration crosses a direct pipe between official CLIs."""
    if name=='opencode':
        return
    quiet = dict(cwd=work/'input',stderr=subprocess.DEVNULL)
    with subprocess.Popen([binary,'auth','export',name],stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE,**quiet) as source:
        try:
            dest = subprocess.run([binary,'auth','import','--standalone'],stdin=source.stdout,
                                  stdout=subprocess.DEVNULL,env=env,timeout=20,**quiet)
            if source.wait(timeout=5) or dest.returncode:
                raise ValueError('OpenCode could not connect the selected integration: '+name)
        finally:
            if source.poll() is None:source.kill()
    if account:
        result = subprocess.run([binary,'auth','switch',name,account,'--standalone'],env=env,
                                stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,timeout=15,**quiet)
        if result.returncode:
            raise ValueError('OpenCode could not activate the requested account in isolation')


def launch(stage, native, env):
    key = native['carrier']
    work = stage.work
    command = [native['binary_path'],'acp']
    no_proxy = env.get('NO_PROXY',env.get('no_proxy',''))
    env['NO_PROXY'] = env['no_proxy'] = '127.0.0.1,localhost'+(','+no_proxy if no_proxy else '')
    if key=='agy':
        env['HOME'] = str(Path.home())  # keychain login, file access still sandboxed
        gemini = work/'state/gemini'
        gemini.mkdir(mode=0o700)
        command.extend(['--stdio','--gemini-dir',str(gemini),'--app-data-dir','antigravity-cli',
                        '--include-default-customizations=false','--disable-telemetry'])
    else:
        for area in ('data','state','cache','config'):
            env['XDG_'+area.upper()+'_HOME'] = str(work/'state'/area)
        env.update(OPENCODE_DISABLE_AUTOUPDATE='1',OPENCODE_DISABLE_PROJECT_CONFIG='1',
                   OPENCODE_DISABLE_CLAUDE_CODE='1',OPENCODE_DISABLE_EXTERNAL_SKILLS='1')
        # Use a fresh private server with no user plugins, history or global projects.
        template = stage_template(stage)
        name = provider(stage.model)
        if name not in native['providers']:
            raise ValueError('Select the OpenCode provider in the project model settings')
        config = work/'state/config/opencode'
        config.mkdir(parents=True)
        isolated = {
            'enabled_providers':[name],'model':stage.model,'small_model':stage.model,
            'permission':{'*':'deny', SERVER+'_*':'allow'},'autoupdate':False,'snapshot':False}
        if name in template.get('providers',{}):
            isolated['providers'] = {name:template['providers'][name]}
        (config/'opencode.json').write_text(json.dumps(isolated))
        connect(command[0],name,work,env,template.get('accounts',{}).get(name,native.get('account')))
    data = json.dumps(settings(key,stage.model_selection),sort_keys=True)
    (stage.logs/CONFIG).write_text(data)
    receipt = {'transport':TRANSPORTS[key],'profile':stage.model_selection,'native_components':native,
               'config_sha256':hashlib.sha256(data.encode()).hexdigest(),
               'role_system_sha256':hashlib.sha256(stage.system.encode()).hexdigest()}
    (stage.logs/'native-client.json').write_text(json.dumps(receipt,indent=2)+'\n')
    return command,sandbox(work,Path(native['binary_path']),key)


def permission(stage, params):
    # No filesystem, shell, browser or arbitrary MCP grants, even if the client
    # offers only an "allow" choice. agy asks for its generated tool schemas.
    call = params.get('toolCall') or {}
    args = call.get('args') or {}
    allowed = False
    if call.get('name')=='call_mcp_tool':
        allowed = args.get('ServerName')==SERVER and args.get('ToolName') in stage.tool_names
    elif call.get('name')=='read_file' and isinstance(args.get('Path'),str):
        path = Path(args['Path']).resolve()
        allowed = path.is_relative_to(stage.work/'state/gemini/antigravity-cli/mcp'/SERVER) and path.suffix=='.json'
    kind = 'allow_once' if allowed else 'reject_once'
    choice = next((o.get('optionId') for o in params.get('options',[]) if o.get('kind')==kind),None)
    return {'outcome':{'outcome':'selected','optionId':choice} if choice is not None else {'outcome':'cancelled'}}


def options(result):
    return {option['id']:option['currentValue'] for option in result.get('configOptions',[])}


def selection(key, profile, actual):
    expected = {'model':profile['id']}
    effort = profile['reasoning_effort']
    if key=='agy':
        expected['thought_level'] = effort
    elif 'effort' in actual or effort!='none':
        expected['effort'] = effort
    if any(actual.get(k)!=v for k,v in expected.items()):
        raise ValueError('ACP did not confirm the selected model and effort: '+str(expected))
    return expected


def record_usage(stage, raw):
    if not isinstance(raw,dict):return
    inp,out,read,write,thought,total = (raw.get('inputTokens'),raw.get('outputTokens'),
        raw.get('cachedReadTokens',0),raw.get('cachedWriteTokens',0),raw.get('thoughtTokens',0),raw.get('totalTokens'))
    if (not all(type(x) is int and x>=0 for x in (inp,out,read,write,thought,total))
            or inp+read+write+out!=total or thought>out):return
    from native_client import observe
    delta = {'inputTokens':inp+read+write,'outputTokens':out,'cachedInputTokens':read,
             'reasoningOutputTokens':thought,'totalTokens':total}
    prior = getattr(stage,'native_usage_total',{})
    observe(stage,{'method':'thread/tokenUsage/updated','params':{'threadId':stage.thread_id,
        'turnId':stage.active_turn_id,'tokenUsage':{'total':{k:prior.get(k,0)+v for k,v in delta.items()}}}})


class Session:
    def __init__(self, stage, key):
        self.stage = stage
        self.key = key
        self.bridge = Bridge(stage)
        self.prompt_id = None

    def open(self):
        stage = self.stage
        initialized = stage.rpc('initialize',{'protocolVersion':1,'clientInfo':{'name':'yui','version':stage.harness_version},
            'clientCapabilities':{'fs':{'readTextFile':False,'writeTextFile':False},'terminal':False}})
        if initialized.get('protocolVersion')!=1 or not initialized.get('agentCapabilities',{}).get('mcpCapabilities',{}).get('http'):
            raise ValueError('ACP client requires HTTP MCP support')
        result = stage.rpc('session/new',{'cwd':str(stage.work/'input'),
            'mcpServers':[self.bridge.descriptor]},seconds=60)
        stage.thread_id = result.get('sessionId')
        if not isinstance(stage.thread_id,str) or not stage.thread_id:
            raise ValueError('Missing ACP session identity')
        def configure(field,value):
            return stage.rpc('session/set_config_option',{'sessionId':stage.thread_id,
                'configId':field,'value':value})
        if options(result).get('model')!=stage.model:
            result = configure('model',stage.model)
        field = 'thought_level' if self.key=='agy' else 'effort'
        effort = stage.model_selection['reasoning_effort']
        if (self.key=='agy' or field in options(result) or effort!='none') and options(result).get(field)!=effort:
            result = configure(field,effort)
        self.confirmed = selection(self.key,stage.model_selection,options(result))
        path = stage.logs/'native-client.json'
        receipt = json.loads(path.read_bytes())
        receipt.update(session_id=stage.thread_id,confirmed=self.confirmed,catalog=self.bridge.catalog)
        path.write_text(json.dumps(receipt,indent=2)+'\n')

    def begin(self, message):
        stage = self.stage
        # ACP does not have a portable developer role. Bind the exact role text
        # and the task separately on every turn, including retained revisions.
        self.prompt_id = stage.send('session/prompt',{'sessionId':stage.thread_id,'prompt':[
            {'type':'text','text':stage.system},{'type':'text','text':message}]})
        return 'acp-'+str(self.prompt_id)

    def cancel(self):
        stage = self.stage
        if self.prompt_id is not None:
            request = {'jsonrpc':'2.0','method':'session/cancel','params':{'sessionId':stage.thread_id}}
            stage.proc.stdin.write(json.dumps(request)+'\n')
            stage.proc.stdin.flush()
            from native_carrier import append
            append(stage.logs/'client.jsonl',request)

    def consume(self, msg):
        """Translate only actual prompt replies. Cancellation is a notification."""
        from native_carrier import append
        stage = self.stage
        if callable(msg.get('_mcp_reply')):
            append(stage.logs/'events.jsonl',{k:v for k,v in msg.items() if k!='_mcp_reply'})
            return msg
        if 'method' in msg:
            params = msg.get('params') or {}
            sid = params.get('sessionId')
            if sid and getattr(stage,'thread_id',None) and sid!=stage.thread_id:
                raise PermissionError('Another ACP session sent an event')
            if 'id' in msg:
                response = {'jsonrpc':'2.0','id':msg['id']}
                if msg['method']=='session/request_permission' and sid and sid==stage.thread_id:
                    response['result'] = permission(stage,params)
                    append(stage.logs/'permissions.jsonl',{'tool':(params.get('toolCall') or {}).get('name'),
                                                           'decision':response['result']})
                else:
                    response['error'] = {'code':-32601,'message':'No host tools'}
                stage.proc.stdin.write(json.dumps(response)+'\n')
                stage.proc.stdin.flush()
            update = params.get('update') or {}
            if update.get('sessionUpdate')=='config_option_update' and hasattr(self,'confirmed'):
                selection(self.key,stage.model_selection,options(update))
            return None
        if self.prompt_id is None or msg.get('id')!=self.prompt_id:
            return msg
        self.prompt_id = None
        result = msg.get('result') or {}
        error = msg.get('error')
        # Keep the original RPC reply. Only normalize explicit provider failures
        # for the shared fault policy, including quota 429s that need action.
        if error and self.key=='opencode':
            code = (error.get('data') or {}).get('errorName')
            if code=='provider.free-limit':
                error = {'code':'usage_limit_reached','cause':error}
            elif code=='provider.quota':
                error = {'code':'insufficient_quota','cause':error}
            elif error.get('code')==-32000:
                error = {'code':'authentication_error','cause':error}
        reason = result.get('stopReason')
        if not error and reason not in {'end_turn','cancelled'}:
            error = {'code':'acp_stop','message':'Unexpected ACP stop reason: '+str(reason)}
        status = 'failed' if error else 'interrupted' if reason=='cancelled' else 'completed'
        record_usage(stage,result.get('usage'))
        return {'method':'turn/completed','params':{'threadId':stage.thread_id,
            'turn':{'id':stage.active_turn_id,'status':status,'error':error}}}


def audit(root, receipt, errors):
    """Check real ACP session negotiation and every prompt against the frozen stage."""
    key = receipt['native_components']['carrier']
    profile = receipt['profile']
    raw = (root/CONFIG).read_bytes()
    if (hashlib.sha256(raw).hexdigest()!=receipt['config_sha256']
            or json.loads(raw)!=settings(key,profile) or TRANSPORTS[key]!=receipt['transport']):
        errors.append('native_config_changed')
    session = receipt.get('session_id')
    confirmed = receipt.get('confirmed',{})
    try:selection(key,profile,confirmed)
    except ValueError:errors.append('session_profile')
    active = json.loads((root/'tools.json').read_bytes())
    registered = {t['name']:t for t in receipt.get('catalog',[])}
    if any(registered.get(t['name'])!={k:t[k] for k in ('name','description','inputSchema')} for t in active):
        errors.append('role_tool_catalog_changed')
    system = (root/'system.txt').read_text().removesuffix('\n')
    replies = {}
    events = root/'events.jsonl'
    if events.is_file():
        with events.open() as stream:
            for row in map(json.loads,stream):
                if 'id' in row and 'method' not in row:
                    value = row.get('result') or {}
                    if 'sessionId' in value or 'configOptions' in value:
                        replies[row['id']] = value
    dispatched = False
    selected = None
    for line in (root/'client.jsonl').read_text().splitlines():
        row = json.loads(line)
        method = row['method']
        params = row.get('params') or {}
        if method=='session/new':
            if params.get('mcpServers')!=[{'name':SERVER,'type':'http','url':'loopback:redacted','headers':[]}]:
                errors.append('mcp_registration')
            selected = replies.get(row['id'],{})
            if not session or selected.get('sessionId')!=session:errors.append('session_identity')
        elif method=='session/set_config_option':
            if params.get('sessionId')!=session:errors.append('session_identity')
            selected = replies.get(row['id'],{})
        elif method=='session/prompt':
            dispatched = True
            if not session or params.get('sessionId')!=session:errors.append('session_identity')
            blocks = params.get('prompt',[])
            if len(blocks)!=2 or blocks[0]!={'type':'text','text':system}:
                errors.append('role_instructions_changed')
            elif (set(blocks[1])!={'type','text'} or blocks[1]['type']!='text' or
                    hashlib.sha256(blocks[1]['text'].encode()).hexdigest() not in receipt['allowed_user_message_sha256']):
                errors.append('unbound_work_input')
    if selected is not None:
        try:selection(key,profile,options(selected))
        except ValueError:errors.append('session_profile')
    elif not receipt.get('retained_session'):
        errors.append('missing_session_registration')
    if not dispatched:errors.append('no_native_work_dispatched')
