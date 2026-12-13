"""Select a native allowance without delegating execution control to a model."""
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
import time

import runtime_config

whole_file = ContextVar('whole_file_lean', default=False)
stage_deadline = ContextVar('lean_stage_deadline', default=None)
export_request = ContextVar('yui_proof_export_seconds', default=None)
TIMEOUT_OPTION = {'type':'number', 'exclusiveMinimum':0}


def author_timeout(kind, args):
    """A per-call request, before applying the compiler and enclosing deadlines."""
    if 'timeout_seconds' in args:
        if args['timeout_seconds'] is None:
            raise ValueError('Omit timeout_seconds or supply positive finite seconds')
        return runtime_config.time_limit(args['timeout_seconds'])
    try:
        return runtime_config.configured_timeout('initial_'+kind)
    except KeyError:
        return None  # Earlier project configurations have no shorter first attempt.


@contextmanager
def export_scope(seconds):
    """Only the YuiProof compiler and its repeat guard consume this request."""
    token = export_request.set(seconds)
    try:
        yield
    finally:
        export_request.reset(token)


@contextmanager
def whole_file_scope():
    token = whole_file.set(True)
    try:
        yield
    finally:
        whole_file.reset(token)


@contextmanager
def stage_scope(stage=None):
    """Use the author's existing deadline or start the automatic Audit B stage."""
    old = stage_deadline.get()
    timeout = stage.timeout if stage is not None else runtime_config.configured_timeout('stage')
    started = stage.started if stage is not None else None
    end = (started or time.monotonic()) + timeout if timeout is not None else None
    token = stage_deadline.set(min(old,end) if old is not None and end is not None else old or end)
    try:
        yield
    finally:
        stage_deadline.reset(token)


@lru_cache(maxsize=1)
def rules():
    from workflow_execution import block_module
    return block_module(runtime_config.CORE/'workflow','lean_limits')


def probe_seconds():
    return rules().PROBE_SECONDS


def authorized(scope):
    try: return runtime_config.configured_timeout(scope)
    except KeyError:
        if scope!='whole_file':raise
        return rules().WHOLE_FILE_SECONDS


def stage_remaining():
    deadline = stage_deadline.get()
    remaining = deadline-time.monotonic() if deadline is not None else None
    if remaining is not None and remaining <= 0:
        raise TimeoutError('Stage deadline elapsed before the Lean check')
    return remaining


def allowance(requested=None):
    configured = authorized('whole_file' if whole_file.get() else 'native')
    return rules().allowance(configured,runtime_config.time_limit(requested),stage_remaining())
