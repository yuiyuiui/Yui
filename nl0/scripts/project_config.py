"""Project-owned settings and their immutable per-run copy."""
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

CORE = Path(__file__).resolve().parents[2]
NAME = 'yui-config.json'
PROJECT_FILE = Path('.yui')/NAME
STAGES = ('2basis', 'nl0', 'audit-a', 'nl02lean', 'audit-b', 'b2lean')
_active = ContextVar('yui_project_configuration', default=None)
_stage = ContextVar('yui_project_stage', default=None)


def template(core=CORE):
    return Path(core)/'nl0'/'templates'/NAME


def source(core=CORE):
    path = _active.get()
    if path is not None:
        return path
    frozen = Path(core)/NAME
    return frozen if frozen.is_file() else template(core)


def runtime_files(core, paths):
    for path in paths:
        yield path, path.relative_to(core)
    yield source(core), Path(NAME)


def for_run(job):
    runtime = Path(job['root'])/'runtime'
    path = runtime/NAME
    # Existing immutable jobs captured the former installation file by this name.
    if not path.exists() and (runtime/'config.json').is_file():
        return runtime/'config.json'
    return path


@contextmanager
def use(path):
    token = _active.set(Path(path))
    try:
        yield
    finally:
        _active.reset(token)


@contextmanager
def stage(name):
    token = _stage.set(name)
    try:
        yield
    finally:
        _stage.reset(token)


def stage_name(phase, translation):
    if _stage.get():
        return _stage.get()
    if phase in STAGES:
        return phase
    if phase.startswith('basis-final-') or phase.startswith('b2lean'):
        return 'b2lean'
    if phase.startswith('basis-'):
        return '2basis'
    if phase.startswith('audit-b'):
        return 'audit-b'
    if phase.startswith('audit-a'):
        return 'audit-a'
    return 'nl02lean' if translation else 'nl0'


def groups(config):
    return {'nl0': config['model'], 'lean': config['phase_models']['nl0_to_lean']}


def set_groups(config, profiles):
    config['model'] = dict(profiles['nl0'])
    config['phase_models']['nl0_to_lean'] = dict(profiles['lean'])


def defaults(carrier, config):
    if carrier == 'codex':
        return groups(config)
    # An OpenCode connection check never chooses a provider for another project.
    model, effort = {'agy': ('gemini-4-neon', 'high'),
                     'opencode': (None, 'none')}[carrier]
    return {k:dict(v, id=model, reasoning_effort=effort) for k,v in groups(config).items()}


def selected_profiles(bases, track):
    """Keep the two-slot run format without asking for an unused phase."""
    from runtime_config import validate_profile
    selected = dict(bases)
    for group, profile in bases.items():
        if profile['id'] is None:
            if track=='full' or group==('nl0' if track=='nl0' else 'lean'):
                raise ValueError(f'Choose an OpenCode provider/model for {group} in the project or pass --{group}-model')
            selected[group] = bases['lean' if group=='nl0' else 'nl0']
    return {key:validate_profile(value) for key,value in selected.items()}


def project_file(directory):
    directory = Path(directory).expanduser().resolve()
    path = directory/PROJECT_FILE
    if path.parent.is_symlink():
        raise ValueError('Project .yui must be a real directory')
    legacy = directory/NAME
    return legacy if os.path.lexists(legacy) and not os.path.lexists(path) else path


def lean_process_limit(lean):
    # Older projects omit this setting. Resolve it without rewriting their files.
    value = lean.get('max_processes', 5)
    if type(value) is not int or value <= 0:
        raise ValueError('lean.max_processes must be a positive integer')
    return value


def refine_audited_graph(lean):
    value = lean.get('refine_audited_graph', False)
    if type(value) is not bool:
        raise ValueError('lean.refine_audited_graph must be a boolean')
    return value


def validate(config, *, draft=False):
    import concurrency
    from runtime_config import time_limit, validate_profile
    factory = json.loads(template().read_bytes())
    import local_config
    if (not isinstance(config, dict) or ((set(config) - {'session_template'}) | {'carrier'}) != set(factory)
            or config.get('carrier','codex') not in local_config.rules.CARRIERS
            or type(config['version']) is not int or config['version'] != 1):
        raise ValueError('Invalid project configuration fields or version')
    if 'session_template' in config:
        if config.get('carrier')!='opencode':
            raise ValueError('Only OpenCode projects use session_template')
        from acp_client import session_template
        session_template(config)
    for key in ('phase_models','stages','timeouts','lean','owner_observation'):
        if not isinstance(config[key],dict):
            raise ValueError('Expected an object for '+key)
    if set(config['phase_models']) != {'nl0_to_lean'} or set(config['stages']) - set(STAGES):
        raise ValueError('Unknown project stage or model group')
    bases = groups(config)
    unset = draft and config.get('carrier')=='opencode'
    for base in bases.values():
        validate_profile(base,allow_unset=unset)
    for name, fields in config['stages'].items():
        if not isinstance(fields, dict):
            raise ValueError('Expected model settings for '+name)
        validate_profile({**bases['nl0'], **fields},allow_unset=unset and 'id' not in fields)
    concurrency.resolve(config['max_concurrency'])
    limits = config['timeouts']
    optional = {'initial_native_seconds':'native_seconds', 'initial_export_seconds':'whole_file_seconds'}
    if set(limits) | optional.keys() != set(factory['timeouts']):
        raise ValueError('Invalid project timeout settings')
    for value in limits.values():
        time_limit(value)
    for initial, cap in optional.items():
        if limits.get(initial) is not None and limits[cap] is not None and limits[initial] > limits[cap]:
            raise ValueError(f'{initial} cannot exceed {cap}')
    beats = config['lean'].get('max_heartbeats')
    if set(config['lean']) - {'max_heartbeats','max_processes','refine_audited_graph'} or type(beats) is not int or beats <= 0:
        raise ValueError('lean.max_heartbeats must be a positive integer')
    lean_process_limit(config['lean'])
    refine_audited_graph(config['lean'])
    policy = config['owner_observation']
    interval = policy.get('interval_seconds')
    default_policy = factory['owner_observation']
    if (type(interval) is not int or interval <= 0 or interval % 60
            or {**policy,'interval_seconds':default_policy['interval_seconds']} != default_policy):
        raise ValueError('Invalid project owner observation settings')
    if config['isolation'] != factory['isolation'] or config['token_budget'] is not None:
        raise ValueError('Unsupported isolation policy or token budget')
    return config


def directory_for(input_file):
    directory = Path(input_file).resolve().parent
    for parent in (directory, *directory.parents):
        if parent.parent == parent or (parent == Path.home() and parent != directory):
            break
        if os.path.lexists(parent/PROJECT_FILE) or os.path.lexists(parent/NAME):
            return parent
        if (parent/'.git').exists():
            break
    return directory


def open_project(directory, *, profiles=None, model_overrides=None, workers=None, seconds=None, carrier=None):
    """Create once without clobbering another prepare or a user-edited file."""
    import local_config
    directory = Path(directory).expanduser().resolve(strict=True)
    if not directory.is_dir() or directory.is_relative_to(CORE):
        raise ValueError('Choose a project directory outside the installed Yui skill')
    path = project_file(directory)
    if not path.exists() and not path.is_symlink():
        config = json.loads(template().read_bytes())
        config['carrier'] = carrier or local_config.carrier()
        if config['carrier']=='opencode':
            config['session_template'] = {}
        with local_config.select(config['carrier']):
            local = local_config.current() if profiles is None and config['carrier']!='opencode' else None
        bases = profiles or (local['profiles'] if local else defaults(config['carrier'], config))
        set_groups(config, {k:{**v, **(model_overrides or {}).get(k,{})} for k,v in bases.items()})
        if workers is not None:
            config['max_concurrency'] = workers
        if seconds is not None:
            config['timeouts']['case_seconds'] = seconds
        validate(config,draft=True)
        path.parent.mkdir(exist_ok=True)
        with NamedTemporaryFile(dir=path.parent, prefix='.'+NAME+'-', delete=False) as tmp:
            candidate = Path(tmp.name)
            try:
                tmp.write((json.dumps(config,indent=2)+'\n').encode())
                tmp.flush()
                try:
                    os.link(candidate, path)
                except FileExistsError:
                    pass
            finally:
                candidate.unlink(missing_ok=True)
    if path.is_symlink() or not path.is_file():
        raise ValueError('Expected a regular project configuration file: '+str(path))
    config = validate(json.loads(path.read_bytes()),draft=True)
    if carrier and carrier != config.get('carrier','codex'):
        raise ValueError('Carrier differs from '+str(path)+'. Use a separate --project-dir or edit carrier and profiles together.')
    return config


def connection_project(directory, *, lean=True):
    """Read an explicitly selected project without initializing one during a probe."""
    import local_config
    if local_config.carrier()!='opencode':
        raise ValueError('Project connection checks require --carrier opencode')
    path = project_file(directory)
    if path.is_symlink() or not path.is_file():
        raise ValueError('Initialize the project with init-config before checking its connection')
    config = validate(json.loads(path.read_bytes()),draft=True)
    if config.get('carrier')!='opencode':
        raise ValueError('Select an OpenCode project for this connection check')
    set_groups(config,selected_profiles(groups(config),'full' if lean else 'nl0'))
    return config


def effective(config, profiles, workers, seconds):
    result = deepcopy(config)
    result.setdefault('carrier','codex')
    result['lean']['max_processes'] = lean_process_limit(config['lean'])
    result['lean']['refine_audited_graph'] = refine_audited_graph(config['lean'])
    set_groups(result, profiles)
    result['max_concurrency'] = workers
    result['timeouts']['case_seconds'] = seconds
    return validate(result)
