#!/usr/bin/env python3
"""Fresh subscription-carried Yui model stages for typed Lean obligations.

Uses the official native Codex client; exposes neither owner references
nor shell/filesystem access. All actual transmitted inputs and usage are retained.
"""
from __future__ import annotations

import hashlib
import json
from contextlib import contextmanager, nullcontext
from pathlib import Path
import queue
import shutil
import sys
import tempfile
import threading
import time
import traceback

import ir
import project_config
import strategy_bank
import concurrency
import execution_state as execution
import proof_edits
import lean_timeout_policy
import proof_repair

sys.path.insert(0, str(ir.ROOT/'nl0/scripts'))
import native_carrier as carrier
import graph_repair
import runtime_config
from native_client import OUTPUT_POLICY, PROVIDER_WAIT_POLICY
from pilot_common import before_lean_launch, sha256, load_lock as runtime_lock

REMOTE_RETRY_POLICY = carrier.REMOTE_RETRY_POLICY
REPORTED_OBSTACLES = {'SUBSTANTIVE_GAP','SUSPECTED_GAP','SOURCE_UNAVAILABLE','MISSING_SOURCE_STATEMENT',
                      'INPUT_CONFLICT','BASIS_REVISION_REQUIRED',graph_repair.STATUS}
REPAIR_ROUTES = {'BASIS_REVISION_REQUIRED','SOURCE_REVIEW_REQUIRED','INTERNAL_INTERFACE_REPAIR','INTERFACE_REPAIR_REQUIRED'}


def load_lock():
    return runtime_lock()


HARNESS = 'yui-0.1.3'
BACKGROUND_NOTE_POLICY = 'local-background-on-demand-1'
LEAN_WRITING_PATH = ir.HERE/'references/lean-writing.md'
SYSTEM = ('You translate the supplied natural-language proof faithfully into Lean 4. '
          'Use the explicit project premises and any proved result in the pinned Mathlib environment. '
          'Preserve all assumptions, conclusions, equality modes and the supplied proof route. '
          'No reference answers, personal context, other tasks, shell or external services are available. '
          'Use the submit tool when the requested artifact is complete; if rejected, repair it. '
          'A strategy is advice, never an additional theorem or assumption.')


def json_tool(name, description, field):
    return carrier.tool(name, description, {field:{'type':'string'}}, [field])


class _RepeatedTransitionTimeout(ir.Invalid):
    def __init__(self, candidate, check):
        self.candidate = candidate
        super().__init__(f'No new Lean check was run. Candidate {candidate} timed out with identical '
                         'Lean input and limits.\n' + ir.compiler_feedback(check, 4000))


class Stage(carrier.NativeCarrier):
    def __init__(self, logs, cpath, mode, timeout, plan=None, step=None, bank_enabled=False, budget=None, instruction_arm='yui', timeout_policy=None, private_worker=False, private_sources=None, strategy_banks=None, task_request=None, *, draft_revisions=True):
        from run_resources import check_cleanup_lock, register_workspace
        check_cleanup_lock(logs)
        self.cpath = Path(cpath)
        self.bound_packet = None
        self.task_request = None
        if task_request is not None:
            import lean_task
            from controller_common import bind
            self.bound_packet = lean_task.read(task_request,self.cpath,plan,step)
            self.task_request = bind(task_request)
        elif mode == 'proof':
            self.bound_packet = ir.local_packet(self.cpath,plan,step)
        self.logs = Path(logs)
        self.logs.mkdir(parents=True, exist_ok=False)
        self.work = Path(tempfile.mkdtemp(prefix='nl0-ir-model-')).resolve()
        register_workspace(self.work, self.logs)
        for n in ('input','output','tmp','home','state'):
            (self.work/n).mkdir(mode=0o700)
        self.mode, self.plan, self.step = mode, plan, step
        self.model_selection = runtime_config.model_profile(mode)
        self.budget = budget
        self.private_sources=private_sources or {}
        if self.private_sources and not private_worker:raise ValueError('Private sources require a private proof worker')
        self.timeout = runtime_config.time_limit(timeout)
        self.harness_version = HARNESS
        self.system = SYSTEM
        if instruction_arm not in {'yui','direct'}:
            raise ValueError('Unknown instruction arm')
        self.instruction_arm = instruction_arm
        local_author = mode == 'proof' and instruction_arm == 'yui' and not private_worker
        self.draft_revisions = draft_revisions and local_author
        self.transition_timeouts = {} if local_author else None
        self.proof_progress=proof_repair.Progress() if mode=='proof' and instruction_arm=='yui' else None
        self.repair_request=None
        self.lean_writing_rules = None
        self.native_timeout_snapshot = None
        self.native_timeout_lean_version = None
        if mode == 'proof' and instruction_arm == 'yui':
            self.lean_writing_rules = LEAN_WRITING_PATH.read_text(encoding='utf-8')
            self.system += '\n\n'+self.lean_writing_rules
            self.native_timeout_lean_version = ir.contract(self.cpath)['pins']['lean_version']
            self.system += (' A native resource failure may include repair_advice from frozen ST020. '
                'Its diagnostic suggestions are optional. Recheck a repair against the unchanged target.')
        if instruction_arm == 'direct':
            if bank_enabled:
                raise ValueError('The direct arm cannot use the Yui strategy bank')
            self.system = ('Prove the exact supplied Lean target from its explicit mathematical inputs. '
                           'Use only the declared library and checking tools. Submit a tactic proof body '
                           'through submit_transition; preserve the target and permitted assumptions.')
        if bank_enabled:
            self.system += ' The optional tagged strategy query accepts observed diagnostics.'
        self.system += (' End this stage immediately when a submit tool reports stage_complete:true; '
                        'the controller handles later stages. Within a proof stage, checked helper attempts '
                        'are available through read_lean_draft. After a context reset, query its index '
                        'before claiming no draft or helper exists. Helpers never become new premises.')
        self.phase = 'proof'
        self.tools = [dict(t) for t in carrier.TOOLS]
        self.tools[0]['description']='Search the pinned mathlib Lean source using a regular expression; at most 100 lines.'
        self.tools[1]['description']='Read specified lines of a Mathlib/*.lean source file from the pinned checkout.'
        import lean_libraries
        self.tools += lean_libraries.tools()
        if mode in {'proof','interface','plan'}:
            import lean_imports
            self.tools += lean_imports.tools()
            self.system += (' Check substantial imported Lean units locally with check_imported_lean before porting. '
                'Only after a definite failure check the declared original environment and imports. '
                'This frozen role can check retained public sources but cannot publish new context imports.')
        if lean_libraries.current():
            self.system += '\nExplicit bound Lean libraries (not semantic approval): '+json.dumps(lean_libraries.summary())
        if mode == 'interface':
            self.tools += [json_tool('check_interface','Check a proposed typed interface. JSON string has parameters [{name,type}], premises [{id,type}], conclusion_type, representation_notes.','interface_json'),
                           json_tool('submit_interface','Submit the same typed interface after checking.','interface_json')]
        elif mode == 'plan':
            self.tools += [json_tool('check_plan','Check an IR plan structurally and elaborate its Lean proposition types.','plan_json'),
                           json_tool('submit_plan','Submit a complete IR plan; same checks as check_plan.','plan_json')]
        else:
            self.tools += [json_tool('check_transition','Compile a tactic body for the fixed target; no leading by, declarations, or placeholders.','proof'),
                           json_tool('submit_transition','Submit and check the final tactic body for the same target.','proof')]
            if self.draft_revisions:
                self.system += (' For check_transition and submit_transition, normally omit timeout_seconds on the first try. '
                    'After a wall timeout, use the diagnostic and measured work to repair bottlenecks or request '
                    'a different positive timeout_seconds for this call within the authorized and remaining budgets. '
                    'Keep the limit outside the proof or edit. Unchanged Lean input at the same effective limit is skipped.')
                for spec in self.tools[-2:]:
                    spec['inputSchema'] = proof_edits.SUBMISSION
                    spec['description'] += (' Supply proof, or edit with a retained candidate number as base. '
                        'Give old (unique exact text) and new (its replacement), or omit both to reuse the body.')
                self.system += (' When a check returns draft_errors, inspect the first relevant failure in the saved candidate. '
                    'For a local repair, use edit with its base number and exact old/new text to retain other steps. '
                    'Read only the required draft lines if needed. Send a full proof for a changed route. '
                    'Submit a checked draft using edit with only its base number. Every edit checks the complete resulting body.')
        if mode in {'interface','plan'}:
            import artifact_protocol
            schema=ir.interface_draft_schema() if mode=='interface' else ir.plan_schema()
            field='interface_json' if mode=='interface' else 'plan_json'
            for tool in self.tools:
                parameter=tool.get('inputSchema',{}).get('properties',{}).get(field)
                if parameter is not None:
                    parameter.update(contentMediaType='application/json',contentSchema=schema)
            self.system+=artifact_protocol.instructions(schema)
        if mode=='proof':
            self.tools += [carrier.tool('check_auxiliary','Compile one helper proposition and tactic body in exactly this local port context. This never accepts the final goal or adds a premise.',
                {'statement':{'type':'string'},'proof':{'type':'string'},
                 'replace':{'type':'string','description':'Existing helper name for a body repair that preserves its statement and name.'}},['statement','proof']),
                carrier.tool('read_lean_draft','Read only your own same-stage proof/helper attempts. kind=index lists attempts. '
                    'For proof/auxiliary, request inclusive 1-based body lines. Each page returns up to 250 lines and the actual check. Continue from next_start when has_more is true.',
                {'kind':{'type':'string','enum':['index','proof','auxiliary']},'candidate':{'type':'integer'},'start':{'type':'integer'},'end':{'type':'integer'}},['kind','candidate','start','end'])]
            if instruction_arm=='yui':
                self.tools.append(carrier.tool('report_proof_obstruction',
                    'Request diagnosis while retaining this author. Use JSON pointers rooted inside the local packet (e.g. /target or /inputs/0) and at most six actual own attempts. '
                    'For a source allegation, locate the relevant step (e.g. /source_steps/0) and include source_issue with a verbatim source_quote from that step and the mathematical defect. '
                    'Ordinary errors, resource exhaustion or inability do not authorize ending the task.',
                    {},[]))
                self.tools[-1]['inputSchema']=__import__('proof_repair').obstruction_schema()
                self.system+=(' If the fixed interface or source appears inconsistent, report_proof_obstruction '
                    'with located actual evidence instead of silently changing it or repeating a blocker. '
                    'Compiler/interface reports require a relevant failed own-context check; successful helpers or bare inability are insufficient. Rejected reports leave you active. Ordinary proof-body errors remain your local repair work. '
                    'The controller routes the reported issue; it does not change frozen endpoints or retire sibling work on an idle-turn counter.')
        self.background_note_policy = None
        if (mode == 'proof' and instruction_arm == 'yui'
                and self.bound_packet.get('accepted_background_notes')):
            self.background_note_policy = BACKGROUND_NOTE_POLICY
            self.tools.append(carrier.tool('read_background_note',
                'Read one complete audited background note from this task index by its qualified ID. No other task, file or proof is accessible; this is guidance, not a checked Lean proof.',
                {'id':{'type':'string'}}, ['id']))
            self.system += (
                ' Use familiar interfaces directly; no background-note scan is required. '
                'For a relevant obstacle, select a matching local background_note_index entry and '
                'read_background_note if its details may help. Relate the actual Lean goal/context '
                'to its NL step: use the note grounds to identify a small missing application premise '
                'or transport, prove it from permitted inputs, then check the intended application. '
                'Verify actual types and conditions; a note is not a Lean proof or extra assumption. '
                'If it does not fit, continue ordinary allowed search or repair without insisting '
                'on that note or rebuilding a larger argument by default.')
        if bank_enabled:
            self.tools += [json_tool('find_strategies','Query the indexed bank using a JSON diagnostic. Fields: family, tags, facts, lean_version. Advice is not a premise.','query_json')]
        if mode in {'interface','plan','proof'}:
            strategy_bank.install_reference(self, strategy_banks)
        if mode == 'proof' and instruction_arm == 'yui':
            if timeout_policy is not None and timeout_policy.get('status')!='READY':
                self.native_timeout_snapshot={**timeout_policy,'files':[]}
            else:
                self.native_timeout_snapshot = strategy_bank.freeze_native_timeout_policy(
                    self.logs/'harness-snapshot/nl02lean/bank',
                    binding=self.strategy_banks['lean'] if timeout_policy is None else None,
                    bank=timeout_policy['bank_root'] if timeout_policy is not None else None)
        if self.private_sources:
            self.tools.append(carrier.tool('read_private_source','Read one bound source of this obligation, by document ID and inclusive line range.',
                {'id':{'type':'string','enum':list(self.private_sources)},'start':{'type':'integer'},'end':{'type':'integer'},'column':{'type':'integer'}},['id','start','end']))
        self.helper_work=None
        if mode=='proof' and instruction_arm=='yui' and not private_worker and getattr(budget,'execution',None):
            import proof_obligations
            self.helper_work=proof_obligations.HelperWork(self)
            self.tools+=proof_obligations.helper_tools()
            self.system+=(' Check a complete target draft before dispatching helpers. Tie every helper to '
                'a concrete gap exposed by that check. Collect each ready helper independently, integrate it '
                'and recheck the target when useful. Continue other local work while helpers run.')
        self.tools += carrier.native_recovery.tools()
        self.tool_names = {t['name'] for t in self.tools}
        self.accepted = None
        self.own_lean_drafts={'proof':{},'auxiliary':{}}
        self.local_helpers=[]
        self.diagnose_obstruction=None
        self.diagnosis_cache={}
        if mode=='proof':
            self.system += (' Successful check_auxiliary results register a same-node yui_aux_... theorem. '
                'Use its returned application in later helpers or the final proof instead of copying its body. '
                'All helper proofs remain in standalone assembly and use only the listed inputs. '
                'Unknown difficulty or repeated failure does not end this task. A source issue must locate '
                'a false implication or major missing mathematical justification; not missing Lean syntax or APIs.')
            self.continuation_prompt=('Continue the same proof from saved drafts, checked helpers and actual feedback. '
                'Repair the next concrete implementation error. Repeated failures or inability alone are not '
                'a source defect and do not end the task. Submit the complete unchanged target when checked.')
            if self.helper_work is not None:
                self.continuation_prompt+=' If you were waiting for private proofs, use helper_status and collect_helper.'
        self.stop_on_submission=True
        self.submission_closed=False
        self.api_calls = self.lean_calls = self.rpc_id = 0
        self.request_lock = threading.Lock()
        self.native_turn_generation = 0
        self.request_turns = {}
        self.last_response_success = None
        self.inbox = queue.Queue()
        self.started = None
        self.allowed_user_messages = set()
        self.proc = None
        self.model_calls, self.tool_history = {}, {}
        self.recovery_calls = {}
        self.continuation_count = 0
        self.turn_results = []
        self.last_turn_event = self.active_turn_id = self.pending_turn_start_id = None
        self.initial_user_message = None
        self.last_diagnostic = ''

    def dispatch(self, name, args):
        key = {'submit_transition':'transition', 'check_transition':'transition',
               'submit_plan':'plan', 'check_plan':'plan',
               'submit_interface':'interface', 'check_interface':'interface'}.get(name, name)
        if name == 'check_auxiliary' and self.mode == 'proof':
            key = args.get('replace') or f'yui_aux_{len(self.local_helpers)+1:04d}'
        with lean_timeout_policy.stage_scope(self):
            return self.dispatch_tool(name, args)

    def _check_transition(self, packaged, revisions, requested):
        """Compare only the rendered input that would require a new native check."""
        timeout = self.lean_timeout()
        if requested is not None:
            timeout = min(timeout, requested) if timeout is not None else requested
        options = {'locate_body': True} if revisions else {}
        identity = None

        def before_local_check(rendered_identity):
            nonlocal identity
            identity = rendered_identity
            if not self.transition_timeouts:
                return
            limit, _ = lean_timeout_policy.allowance(timeout)
            recorder, task = execution.current()
            if recorder:
                recorder.check(task)
                limit = recorder.remaining(limit)
            prior = self.transition_timeouts.get((identity, runtime_config.native_heartbeats(), limit))
            if prior is not None:
                raise _RepeatedTransitionTimeout(prior, self.own_lean_drafts['proof'][prior]['check'])

        if self.transition_timeouts is not None:
            options['before_local_check'] = before_local_check
        result = ir.check(self.cpath, self.plan, {self.step: packaged}, only=self.step,
                          timeout=timeout, **options)
        return result, identity

    @contextmanager
    def _candidate_draft(self, kind, record):
        """Reserve a path for this request. Only a launch or a result consumes it."""
        rows = self.own_lean_drafts[kind]
        number = max(rows, default=0) + 1
        path = self.logs/'lean-drafts'/f'{kind}-{number:04d}.json'

        def save(check):
            row = {**record, 'check': dict(check)}
            execution.atomic(path, row)
            rows[number] = row

        def pending():
            save({'status': 'CHECK_PENDING'})
            def not_started():
                path.unlink()
                del rows[number]
            return not_started

        enabled = self.mode == 'proof' and self.instruction_arm == 'yui'
        token = before_lean_launch.set(pending if enabled else None)
        try:
            yield number, save
        except (TimeoutError, execution.Cancelled) as error:
            # A later helper check may lose its budget after the prefix ran.
            if number in rows:
                save({'status': 'UNFINISHED', 'reason': str(error)})
            raise
        finally:
            before_lean_launch.reset(token)

    def dispatch_tool(self, name, args):
        observed_args = args
        if name in ('search_mathlib','read_mathlib'):
            result=super().dispatch(name,args)
            self.observe_proof_progress(name,args,result)
            return result
        begin = time.monotonic()
        save_draft=None
        try:
            if self.accepted or self.repair_request:
                raise ir.Invalid('stage already closed; no overwrite')
            if name=='check_imported_lean' and name in self.tool_names:
                import lean_imports
                result=lean_imports.check(self,allow_publish=False,**args)
            elif name in {'read_lean_library','search_lean_library'} and name in self.tool_names:
                import lean_libraries
                result=lean_libraries.dispatch(name,args,self.logs)
            elif self.mode=='proof' and self.instruction_arm=='yui' and name=='report_proof_obstruction':
                report=proof_repair.obstruction(self,args)
                result=self.request_proof_repair(report)
            elif name=='read_private_source' and name in self.tool_names:
                from controller_common import verify_bindings
                from read_views import read_page
                source=self.private_sources[args['id']];verify_bindings([source])
                result=read_page(Path(source['path']).read_text(),args['start'],args['end'],column=args.get('column',0))
            elif name == 'consult_strategy' and name in self.tool_names:
                result = strategy_bank.consult(self, args)
            elif name == 'find_strategies' and name in self.tool_names:
                c=ir.contract(self.cpath)
                if self.mode=='proof':
                    packet=self.bound_packet
                    goal=packet['target'];context='\n'.join(p['type'] for p in packet['inputs'])
                else:
                    goal=c['conclusion']['type'];context='\n'.join(p['type'] for p in c['premises'])
                query,receipt=strategy_bank.grounded_query(json.loads(args['query_json']),goal,context,
                    c['pins']['lean_version'],self.last_diagnostic)
                root, _, _ = strategy_bank.bound_bank_data(self.strategy_banks['lean'])
                result = strategy_bank.search(query, root)
                result['routing_receipt']=receipt
            elif name == 'read_background_note':
                ir.need(self.background_note_policy == BACKGROUND_NOTE_POLICY,
                        'background note access is unavailable for this stage')
                ir.contract(self.cpath)
                packet = self.bound_packet
                ir.need(ir.digest(self.cpath) == packet['contract_sha256'], 'Local task contract changed')
                notes = packet.get('accepted_background_notes', {})
                key = args['id']
                ir.need(isinstance(key, str) and key in notes,
                        'background note is outside this local task')
                result = {'id':key, 'note':notes[key],
                    'background_supplement_sha256':packet['background_supplement_sha256'],
                    'scope':('Audited local guidance only. Ground locations address the source NL packet, '
                             'not positional Lean binders; match their content to this local context. '
                             'Prove required Lean facts under the unchanged permitted inputs.')}
            elif self.mode == 'interface' and name in ('check_interface','submit_interface'):
                value = ir.load_json_text(args['interface_json']) if hasattr(ir,'load_json_text') else json.loads(args['interface_json'],object_pairs_hook=ir.unique)
                result = ir.check_interface(self.cpath,value,timeout=self.lean_timeout())
                self.lean_calls += 1
                if ir.native_succeeded(result) and name.startswith('submit'):
                    self.accepted = value
            elif self.mode == 'plan' and name in ('check_plan','submit_plan'):
                value = json.loads(args['plan_json'],object_pairs_hook=ir.unique)
                result = ir.check(self.cpath,value,types_only=True,timeout=self.lean_timeout())
                self.lean_calls += 1
                if ir.native_succeeded(result) and name.startswith('submit'):
                    self.accepted = value
            elif name in ('check_transition','submit_transition'):
                revisions = getattr(self, 'draft_revisions', False)
                ir.need(revisions or 'timeout_seconds' not in args,'Timeout selection requires the local proof author')
                requested = lean_timeout_policy.author_timeout('native',args) if revisions else None
                value = proof_edits.expand(args, self.own_lean_drafts['proof']) if revisions else args['proof']
                observed_args = {'proof': value}
                import local_helpers
                packaged=local_helpers.package(self.cpath,self.plan,self.step,value,self.local_helpers)
                record={'proof':value,'statement':self.bound_packet['target'],'proof_package':packaged}
                with self._candidate_draft('proof',record) as (number,save):
                    result, identity = self._check_transition(packaged, revisions, requested)
                save_draft=save
                self.lean_calls += 1
                result['candidate']=number
                if (identity is not None and result.get('timeout_seconds') is not None
                        and strategy_bank.native_timeout_kind(result) == 'NATIVE_WALL_TIMEOUT'):
                    beats = result.get('native_limits', {}).get('max_heartbeats') or runtime_config.native_heartbeats()
                    self.transition_timeouts[identity, beats, result['timeout_seconds']] = number
                    result['authorized_timeout_seconds'] = runtime_config.configured_timeout('native')
                if ir.native_succeeded(result) and name.startswith('submit'):
                    self.accepted = {'proof':packaged}
            elif name in {'dispatch_helpers','helper_status','collect_helper','wait_for_helpers'} and name in self.tool_names:
                result=self.helper_work.dispatch(name,args)
            elif self.mode=='proof' and name=='check_auxiliary':
                record={'statement':args['statement'],'proof':args['proof']}
                if 'replace' in args:record['replace']=args['replace']
                import local_helpers
                with self._candidate_draft('auxiliary',record) as (number,save_draft):
                    result,helper=local_helpers.check_edit(self,args,number)
                result['candidate']=number
                if helper is not None:
                    result['helper']=local_helpers.callable_helper(self,helper)
            elif self.mode=='proof' and name=='read_lean_draft':
                kind=args['kind']
                if kind=='index':
                    result={'local_helpers':[{'name':r['name'],'statement':r['statement']} for r in self.local_helpers],
                        'own_same_stage_attempts':{key:[{'candidate':n,'statement_preview':r['statement'][:300],
                        'actual_check':{k:r.get('check',{}).get(k) for k in ['status','exit_code','auxiliary_valid','error']}}
                        for n,r in rows.items()] for key,rows in self.own_lean_drafts.items()},
                        'scope':'Only actual own-stage attempts; no helper has been added as a premise.'}
                else:
                    ir.need(kind in self.own_lean_drafts,'unknown draft kind')
                    number=args['candidate'];ir.need(type(number) is int and number in self.own_lean_drafts[kind],'unknown own-stage draft')
                    start,end=args['start'],args['end']
                    ir.need(type(start) is int and type(end) is int and 1<=start<=end,'Use positive inclusive start/end line numbers')
                    row=self.own_lean_drafts[kind][number];lines=row['proof'].splitlines()
                    stop=min(end,start+249,len(lines))
                    result={'statement':row['statement'],'proof':'\n'.join(lines[start-1:stop]),'actual_check':row.get('check'),
                            'start':start,'end':stop,'total_lines':len(lines),'has_more':stop<len(lines),
                            'next_start':stop+1 if stop<len(lines) else None}
            else:
                raise PermissionError('tool not allowed for this stage')
            if 'exit_code' in result:
                result['accepted'] = ir.native_succeeded(result)
                result['stage_complete'] = bool(self.accepted)
                from compiler_feedback import excerpt
                self.last_diagnostic = excerpt(result.get('stdout','')+'\n'+result.get('stderr',''),14000)[0] if result['exit_code'] else ''
                if (self.mode=='proof' and self.instruction_arm=='yui'
                        and name in {'check_transition','submit_transition','check_auxiliary'}):
                    advice=strategy_bank.native_timeout_feedback(result,
                        self.native_timeout_lean_version,self.native_timeout_snapshot)
                    if advice is not None:result['repair_advice']=advice
        except (ir.Invalid, KeyError, ValueError, TypeError, IndexError) as e:
            result = {'accepted':False,'error':str(e),'feedback_kind':'candidate_rejected'}
            if isinstance(e, _RepeatedTransitionTimeout):
                result.update(stage_complete=False, prior_candidate=e.candidate,
                    next_action='Use read_lean_draft to review the prior check. Repair the proof or helpers, or select a different effective timeout_seconds if measurements justify it.')
            self.last_diagnostic=str(e)[:14000]
        if save_draft is not None:
            save_draft(result)
            recorder=getattr(self,'execution',None)
            if recorder and name in {'check_transition','submit_transition'} and 'exit_code' in result:
                recorder.target_checked(self.execution_task,result,source=name)
        self.observe_proof_progress(name,observed_args,result)
        carrier.append(self.logs/'tools.jsonl',{'tool':name,'arguments':args,'result':result,
                                               'wall_seconds':time.monotonic()-begin})
        # Keep owner oracle signatures out of compiler feedback for interface work.
        if self.mode == 'interface' and result.get('exit_code',0) != 0:
            return {'accepted':False,'status':result['status'],
                    'feedback':'Interface did not match the original premise/target ports. Re-read the supplied NL input; do not change assumptions or equality/range conventions.'}
        if 'stdout' in result:
            from compiler_feedback import compact_result
            return compact_result(result)
        return result

    def observe_proof_progress(self,name,args,result):
        progress=getattr(self,'proof_progress',None)
        if progress is None:return
        progress.observe(name,args,result,carrier.now())
        ir.write(self.logs/'proof-progress.json',progress.metadata())
        ir.write(self.logs/'proof-progress-actions.json',{'actions':sorted(progress.seen)})
        recorder=getattr(self,'execution',None)
        if recorder:recorder.task(self.execution_task,proof_progress=progress.metadata())

    def request_proof_repair(self,report):
        key=report['evidence_key']
        out=self.logs/'diagnosis-requests'/key
        ir.write(out/'request.json',report)
        recorder=getattr(self,'execution',None)
        failed=[self.own_lean_drafts[x['kind']][x['candidate']]['check'] for x in report['candidates']
                if self.own_lean_drafts[x['kind']][x['candidate']]['check'].get('exit_code',0)!=0]
        if report['layer']!='source' and failed and all(proof_repair.resource_only(r) for r in failed):
            result={'accepted':False,'stage_complete':False,'repair_requested':False,
                'next_action':'Continue the same author. ST020 and checked helpers are available for local repair.',
                'diagnosis':{'route':'LOCAL_PROOF_REPAIR','basis':'RECORDED_RESOURCE_LIMIT_ONLY'}}
            ir.write(out/'diagnosis.json',result['diagnosis'])
            return result
        if self.diagnose_obstruction is None:
            return {'accepted':False,'stage_complete':False,'repair_requested':False,
                    'next_action':'No qualified diagnosis is available. Retain your work and continue the unchanged local obligation.'}
        if key in self.diagnosis_cache:
            diagnosis=self.diagnosis_cache[key]
        else:
            if recorder:recorder.task(self.execution_task,activity='WAITING_FOR_DIAGNOSIS')
            try:
                with self.budget.suspended():
                    diagnosis=self.diagnose_obstruction(self,report,out)
            finally:
                if recorder:recorder.task(self.execution_task,activity='MODEL_RUNNING')
            self.diagnosis_cache[key]=diagnosis
        ir.write(out/'diagnosis.json',diagnosis)
        route=diagnosis['route']
        handoff=route in REPAIR_ROUTES
        if handoff:
            self.repair_request={**report,'diagnosis':diagnosis}
            ir.write(self.logs/'proof-repair-request.json',self.repair_request)
            ir.write(self.logs/'proof-progress-actions.json',{'actions':sorted(self.proof_progress.seen)})
            self.submission_closed=True;self.stage_close_reason='QUALIFIED_PROOF_DEFECT'
            if recorder:recorder.task(self.execution_task,activity='REPAIR_REQUESTED',repair_route=route,
                repair_requested_at_utc=execution.now(),
                repair_request=str(self.logs/'proof-repair-request.json'),proof_progress=self.proof_progress.metadata())
        return {'accepted':False,'stage_complete':False,'repair_requested':handoff,
                'diagnosis':diagnosis,'same_author_retained':True,
                'next_action':('Hand off the qualified defect to the controller.' if handoff else
                    'Continue this same obligation using the diagnosis; preserve checked helpers. Difficulty is not a source defect.')}

    def after_unaccepted_turn(self):
        progress=getattr(self,'proof_progress',None)
        if progress is None:return False
        recorder=getattr(self,'execution',None)
        if recorder:recorder.check(self.execution_task)
        progress.completed_turn()
        ir.write(self.logs/'proof-progress.json',progress.metadata())
        if recorder:recorder.task(self.execution_task,proof_progress=progress.metadata())
        if getattr(self,'helper_work',None) is not None:self.helper_work.after_turn()
        return False

    def check_runtime_state(self):
        if getattr(self,'_closing_carrier',False):
            raise RuntimeError('Cannot reuse a carrier after shutdown was requested')
        super().check_runtime_state()
        if not getattr(self,'_stopping',False) and not getattr(self,'submission_closed',False):
            recorder=getattr(self,'execution',None)
            if recorder:
                recorder.check(self.execution_task)
                parent=getattr(self,'parent_execution_task',None)
                if parent:recorder.check(parent)

    def _check_proof_limits(self):
        """A submission interrupt still belongs to the author and its parent task."""
        recorder=getattr(self,'execution',None)
        if recorder:
            parent=getattr(self,'parent_execution_task',None)
            if parent and recorder.cancelled(parent):
                raise execution.Cancelled('Parent task cancelled')
            recorder.check(self.execution_task)
        lean_timeout_policy.stage_remaining()
        if self.timeout is not None and self.started is not None and time.monotonic() >= self.started+self.timeout:
            raise TimeoutError('Proof stage deadline elapsed')

    def _verify_proof_submission(self):
        """Only a durable tool result for this turn can use the queued-event allowance."""
        from compiler_feedback import compact_result
        saved=self.submission_completion
        call=saved['call_id']
        handoff=self.handoff_results[call]
        reply=handoff['tool_result']
        row=self.recovery_calls[call]
        recovery=carrier.native_recovery
        ir.need(handoff['call_id']==row['call_id']==call and handoff['turn_id']==row['turn_id']==self.active_turn_id
                and row['state']=='RETURNED' and row['tool']==saved['tool']
                and row['result_sha256']==recovery.digest(recovery.text(reply))
                and any(r.get('event')=='TOOL_RESULT_SAVED' and all(r.get(k)==row[k] for k in
                        ('call_id','tool','arguments_sha256','result_sha256'))
                        for r in recovery.records(self.logs/'request-lifecycle.jsonl')),
                'Unbound proof submission')
        if saved['tool']=='submit_transition':
            number=reply['candidate']
            path=self.logs/'lean-drafts'/f'proof-{number:04d}.json'
            draft=ir.load(path)
            check=draft['check']
            ir.need(not path.is_symlink() and draft==self.own_lean_drafts['proof'][number]
                    and self.accepted=={'proof':draft['proof_package']} and self.repair_request is None
                    and check['scope']==self.step and check['contract_sha256']==ir.digest(self.cpath)
                    and ir.native_succeeded(check) and check['status']=='LOCAL-PROOF-CHECKED'
                    and check['accepted'] is True and check['stage_complete'] is True
                    and compact_result(check)==reply, 'Unverified proof submission')
        else:
            path=self.logs/'proof-repair-request.json'
            request=self.repair_request
            diagnosis=reply['diagnosis']
            ir.need(saved['tool']=='report_proof_obstruction' and self.accepted is None
                    and not path.is_symlink() and ir.load(path)==request and request['step']==self.step
                    and request['acceptance'] is False and reply['repair_requested'] is True
                    and reply['accepted'] is False and reply['stage_complete'] is False
                    and request['diagnosis']==diagnosis and diagnosis['route'] in REPAIR_ROUTES
                    and diagnosis['execution']['submitted_record_qualified'] is True
                    and request['contract_sha256']==ir.digest(self.cpath)
                    and request['plan_sha256']==proof_repair.digest(self.plan)
                    and request['packet_sha256']==proof_repair.digest(self.bound_packet),
                    'Unverified proof repair request')

    def timeout_policy_metadata(self):
        snapshot=getattr(self,'native_timeout_snapshot',None)
        return {k:v for k,v in snapshot.items() if k not in {'bank_root','files'}} if snapshot else None

    def proof_packet(self):
        bound = getattr(self, 'bound_packet', None)
        packet = dict(bound) if bound is not None else ir.local_packet(self.cpath, self.plan, self.step)
        sources = getattr(self, 'private_sources', None)
        if sources:
            packet['source_documents'] = list(sources)
        if self.background_note_policy:
            notes = packet.pop('accepted_background_notes')
            packet['background_note_index'] = [
                {'id':key, 'at':note['at'], 'kind':note['kind'], 'fact':note['fact'],
                 **({'declaration':note['source']['declaration']} if note.get('source') else {})}
                for key, note in notes.items()]
        return packet

    def prompt(self):
        c = ir.contract(self.cpath)
        if self.mode == 'interface':
            return json.dumps({'task':'Translate this NL fragment into typed Lean parameter, premise and output interfaces, without writing a proof. Preserve listed names and IDs/order.',
                'header':c['header'],'source':ir.load(self.cpath.parent/c['source']['path'])['mathematical_input'],
                'parameters':[{'name':p['name'],'binder_kind':p.get('binder_kind','explicit')} for p in c['parameters']],
                'premises':[{'id':p['id'],'statement':p['statement']} for p in c['premises']],
                'conclusion':c['conclusion']['statement'],'representation':c['representation'],
                'output_schema':{'parameters':[{'name':'supplied name','type':'Lean type','binder_kind':'preserve supplied explicit/implicit/instance kind'}],
                    'premises':[{'id':'supplied ID','type':'Lean Prop'}],
                    'conclusion_type':'Lean Prop','representation_notes':'explain choices'}},ensure_ascii=False)
        if self.mode == 'plan':
            public = {k:c[k] for k in ('header','parameters','premises','conclusion','representation','source_steps')}
            if c['source'].get('background_supplement'):
                public['background_supplement']=c['source']['background_supplement']
            if c['version'] == 2:
                public.update({k:c.get(k, []) for k in ('objects','shared_obligations')})
            return json.dumps({'task':'Construct a small typed transition plan following every supplied NL paragraph. Do not write proof bodies. Prefer a small number of useful closed obligations; each has only listed direct inputs. All retained steps must reach terminal.',
                'contract':public,'contract_sha256':ir.digest(self.cpath),
                'output_schema':{'version':c['version'],'contract_sha256':ir.digest(self.cpath),'representation_notes':'describe the actual ranges, equality modes and representation bridges',
                    'steps':[{'id':'T001','statement':'complete Lean Prop','inputs':['H001'],
                              'source_steps':['S001'],'explanation':'mathematical mechanism'}],'terminal':'last T ID'},
                'constraint':'Terminal statement must be exactly the supplied conclusion type; local premise proof names are h_H001 or h_T001. Cover all source paragraphs. When background notes are supplied, add background_notes:["Rnnn.BGnnn"] to each corresponding step; retain the checked facts and conditions, never add H. In version 2, mark shared_lemma only for an exact frozen shared_obligations entry. Never create or approve a new export.'},ensure_ascii=False)
        return json.dumps({'task':'Prove exactly this local conditional obligation using the supplied NL route. Return only the tactic body through submit_transition. All displayed parameter and input proof binders are already in context.',
                           'packet':self.proof_packet()},ensure_ascii=False)

    def execute(self):
        from role_sessions import current
        session=current()
        if session and not getattr(self,'_role_dispatching',False):
            return session[0].execute(self,session[1])
        self.execution=getattr(self.budget,'execution',None) or execution.current()[0]
        self.execution_task=execution.current()[1] or self.step or 'stage-'+hashlib.sha256(str(self.logs).encode()).hexdigest()[:12]
        recorder=self.execution
        if recorder and getattr(self,'role_session',None):
            recorder.task(self.execution_task,state='PENDING',finished_at_utc=None,stage_result=None,
                role_session=self.role_session)
        if recorder:recorder.task(self.execution_task,activity='WAITING_FOR_MODEL_SLOT',log_path=str(self.logs),stage=self.mode,
            role=getattr(self.budget,'role',None) or ('proof' if self.mode=='proof' else 'preparation_review'),model=self.model,
            model_selection=self.model_selection)
        queued = time.monotonic()
        limiter = self.budget
        try:
            with execution.activate(recorder,self.execution_task), getattr(self,'helper_work',None) or nullcontext():
                if recorder:recorder.check(self.execution_task)
                if limiter is None:
                    if recorder:self.timeout=recorder.remaining(self.timeout)
                    self.check_runtime_state()
                    with lean_timeout_policy.stage_scope(self):
                        return self._execute()
                with limiter:
                    self.queue_seconds = time.monotonic()-queued
                    if recorder:self.timeout=recorder.remaining(self.timeout)
                    self.check_runtime_state()
                    with lean_timeout_policy.stage_scope(self):
                        return self._execute()
        except proof_repair.RoundInterrupted as error:
            result={'status':'REPAIR_WAIT','task_outcome':'PROOF_ROUND_RETIRED',
                    'error':str(error),'api_calls':0,'acceptance':False}
            if recorder:recorder.retain_stage(self,'lean')
            ir.write(self.logs/'result.json',result)
            return result,None
        except execution.Cancelled as error:
            return self.cancel_before_start(error)
        except execution.CaseDeadlineExceeded as error:
            if not (self.logs/'result.json').is_file():
                from run_resources import retention
                result={'status':'UNFINISHED','stop_reason':'CASE_DEADLINE',
                    'task_outcome':'UNFINISHED_ATTRIBUTION_UNVERIFIED','error':str(error),
                    'execution_health':'UNVERIFIED','identity_and_input_boundary_verified':False,
                    'model_work_started':False,'temporary_workspace_removed':False,
                    'workspace_retention':retention(self.work,getattr(self,'workspace_owner_logs',self.logs))}
                ir.write(self.logs/'result.json',result)
                if recorder:
                    recorder.retain_stage(self,'nl0' if self.mode.startswith(('nl0-','audit-a')) else 'lean')
                    recorder.record_stage(self.execution_task,self.logs,result)
                    recorder.task(self.execution_task,state='UNFINISHED',activity='CASE_DEADLINE')
                    recorder.flush(force=True)
            raise
        except Exception as error:
            try:self.pause_error(error,resumable=False)
            except execution.Cancelled as cancelled:return self.cancel_before_start(cancelled)

    def cancel_before_start(self,error):
        result={'status':'CANCELLED','task_outcome':'EXTERNAL_CANCELLED','stop_reason':'EXTERNAL_CANCEL',
            'error':str(error),'api_calls':getattr(self,'api_calls',0),'lean_calls':getattr(self,'lean_calls',0),
            'remote_retries':getattr(self,'remote_retry_count',0),'measurement_valid':False,
            'execution_health':'FAULT' if getattr(self,'_fault_gate',None) else 'NO_RECORDED_FAULT'}
        if not getattr(self,'_resources_released',False):self.release_resources('USER_CANCELLED')
        ir.write(self.logs/'result.json',result)
        if self.execution:self.execution.task(self.execution_task,state='CANCELLED',finished_at_utc=execution.now())
        return result,None

    def _stop_carrier(self):
        """Reap the owned process group without releasing the saved workspace."""
        if self.proc is None or getattr(self,'_carrier_stopped',False):return
        self._closing_carrier=True
        if getattr(self,'execution',None):
            stopped=self.execution.stop_process(self.proc)
        else:
            owner=getattr(self,'process_owner',None) or execution.capture_process(self.proc,private_group=True)
            stopped=execution.terminate_owned(self.proc,owner)
        if not stopped:raise RuntimeError('Model process group cleanup unconfirmed')
        reader=getattr(self,'reader_thread',None)
        if reader:
            reader.join(timeout=1)
            if reader.is_alive():raise RuntimeError('Model carrier reader did not exit')
        for stream in (self.proc.stdin,self.proc.stdout):
            if stream:stream.close()
        self._carrier_stopped=True

    def _stop_unconfirmed_handoff(self,result):
        """Keep the submitted draft or request on disk, but never publish or reuse this turn."""
        self.submission_closed=False
        try:
            self._stop_carrier()
            result['carrier_exit_verified']=getattr(self,'_carrier_stopped',False)
        except Exception as error:
            result['carrier_exit_verified']=False
            result['execution_fault']=' | '.join(filter(None,[result.get('execution_fault'),str(error)]))
        carrier.append(self.logs/'cancellation.jsonl',{'event':'unconfirmed_handoff',
            'turn_id':self.active_turn_id,'reason':result.get('stop_reason'),
            'fault':result.get('execution_fault'),'carrier_exit_verified':result['carrier_exit_verified']})

    def release_resources(self, authorization):
        from run_resources import RELEASE_AUTHORIZATIONS
        if authorization not in RELEASE_AUTHORIZATIONS:
            raise ValueError('Missing authorization for process/workspace release')
        if authorization=='ROLE_COMPLETED':
            from role_sessions import BOUNDARIES
            record=ir.load(self.logs/'role-completion.json')
            if record['boundary'] not in BOUNDARIES or not record['evidence']:
                raise ValueError('Missing successful role boundary')
            for row in [record['submission'],*record['evidence']]:
                if ir.digest(row['path'])!=row['sha256']:raise ValueError('Role completion evidence changed')
        if authorization=='AUDIT_A_FINALIZED' and not self.mode.startswith(('nl0-','audit-a')):
            raise ValueError('Audit A cannot authorize release of translation/proof resources before Audit B')
        if getattr(self,'_resources_released',False):return
        self._stop_carrier()
        for name in ('auth.json','models_cache.json'):
            (self.work/'state'/name).unlink(missing_ok=True)
        retained=getattr(self,'workspace_retention',None)
        if self.work.exists():shutil.rmtree(self.work)
        if retained and (self.logs/'result.json').is_file():
            owner_logs=Path(retained['logs'])
            ir.write(owner_logs/'resources/release.json',{
                'authorization':authorization,'workspace_retention':retained,
                'result_sha256':sha256(owner_logs/'result.json'),'cleanup_confirmed':True,
                'at_utc':carrier.now()})
        self._resources_released=True

    def _execute(self):
        user = self.prompt()
        if not (self.logs/'execution-manifest.json').exists():
            files = []
            paths = [*ir.ROOT.glob('nl0/scripts/*.py'), *ir.HERE.glob('scripts/*.py'),
                     *ir.ROOT.glob('workflow/blocks/*.py')]
            for path,relative in project_config.runtime_files(ir.ROOT,paths):
                target = self.logs/'harness-snapshot'/relative
                target.parent.mkdir(parents=True,exist_ok=True)
                shutil.copyfile(path,target)
                files.append({'path':str(relative),'sha256':sha256(target)})
            if self.lean_writing_rules is not None:
                relative = 'nl02lean/references/lean-writing.md'
                target = self.logs/'harness-snapshot'/relative
                target.parent.mkdir(parents=True,exist_ok=True)
                target.write_text(self.lean_writing_rules,encoding='utf-8')
                files.append({'path':relative,'sha256':sha256(target)})
            if self.native_timeout_snapshot is not None:
                files.extend({'path':'nl02lean/bank/'+row['path'],'sha256':row['sha256']}
                             for row in self.native_timeout_snapshot['files'])
            ir.write(self.logs/'execution-manifest.json',{'model':self.model,'model_selection':self.model_selection,'effort':self.model_selection['reasoning_effort'],'speed':self.model_selection['speed'],
                'arm':self.instruction_arm,'phase':self.mode,'runtime_files':files,
                'native_timeout_policy':self.timeout_policy_metadata(),
                'background_note_policy':self.background_note_policy,
                'draft_revision_policy':proof_edits.POLICY if self.draft_revisions else None,
                'model_output_policy':OUTPUT_POLICY,
                'provider_wait_policy':PROVIDER_WAIT_POLICY,
                'remote_retry_policy':REMOTE_RETRY_POLICY,
                **({'local_task_request':self.task_request} if getattr(self,'task_request',None) else {}),
                'proof_progress_policy':proof_repair.POLICY if self.proof_progress is not None else None,
                'resolved_environment':load_lock(),'scope':'Only the declared frozen obligation is model-visible.'})
        (self.logs/'prompt.txt').write_text(user+'\n')
        (self.logs/'system.txt').write_text(self.system+'\n')
        ir.write(self.logs/'tools.json',self.tools)
        result = {'mode':self.mode,'step':self.step,'model':self.model,'model_selection':self.model_selection,'effort':self.model_selection['reasoning_effort'],
                  'stage_log_path':str(self.logs.resolve()),
                  'native_timeout_policy':self.timeout_policy_metadata(),
                  'background_note_policy':self.background_note_policy,
                  'output_verbosity':getattr(self,'output_verbosity','low'),
                  'harness':self.harness_version,'time_budget_seconds':self.timeout,
                  'queue_seconds':getattr(self, 'queue_seconds', 0),
                  'model_output_policy':OUTPUT_POLICY,
                  'provider_wait_policy':PROVIDER_WAIT_POLICY,
                  'owner_reference_visible_to_worker':False,'started_at_utc':carrier.now()}
        result['acceptance_scope'] = (('NL0_STRUCTURE_ONLY' if self.artifact_kind=='nl0' else 'JSON_ARTIFACT_ONLY')
            if hasattr(self,'artifact_kind') else 'LEAN_LOCAL_OBLIGATION_OR_TYPED_INTERFACE')
        case_deadline = None
        try:
            if self.proc is None:
                self.start_process()
                inventory = self.rpc('skills/list',{'cwds':[str(self.work/'input')],'forceReload':True})
                ir.write(self.logs/'skills-inventory.json',inventory)
                thread = self.rpc('thread/start',__import__('native_client').thread_parameters(self))
                __import__('native_client').verify_thread(self,thread)
                self.thread_id = thread['thread']['id']
            elif self.proc.poll() is not None:
                raise RuntimeError('Retained role carrier exited; preserve its checkpoint, do not restart silently')
            result['role_session']=getattr(self,'role_session',None)
            result['native_thread_id']=self.thread_id
            if getattr(self,'execution',None):
                self.execution.task(self.execution_task,state='RUNNING',activity='MODEL_RUNNING',
                    model_started_at_utc=execution.now(),model_thread_id=self.thread_id)
            self.solve_turns(user)
            result['status'] = 'REPAIR_REQUESTED' if self.repair_request else 'ACCEPTED' if self.accepted else 'NO_ACCEPTED_ARTIFACT'
            if self.repair_request:
                result.update(task_outcome='PROOF_DIAGNOSIS_REQUIRED',repair_request=self.repair_request,
                              stop_reason='PROOF_REPAIR_ESCALATION')
            if self.accepted and self.accepted.get('status') in REPORTED_OBSTACLES:
                result['status'] = 'BLOCKED'
                result['task_outcome'] = self.accepted['status']
            if self.accepted and self.accepted.get('status')=='REVIEW_BLOCKED_INCOMPLETE':
                result.update(status='BLOCKED',task_outcome='MATHEMATICAL_REVIEW_FAILED',review_coverage='INCOMPLETE')
        except proof_repair.RoundInterrupted as e:
            result.update(status='REPAIR_WAIT',task_outcome='PROOF_ROUND_RETIRED',error=str(e),stop_reason='CASE_LOCAL_REPAIR')
            try:self.interrupt_active_turn(reason='PROOF_ROUND_RETIRED')
            except Exception as error:result['execution_fault']='Proof-round retirement unconfirmed: '+str(error)
        except execution.Cancelled as e:
            result.update(status='CANCELLED',task_outcome='EXTERNAL_CANCELLED',stop_reason='EXTERNAL_CANCEL',error=str(e))
            result.update(execution.gap_stop_outcome(self.execution))
            if not self._closing_proof:
                try:self.interrupt_active_turn(reason=result['stop_reason'])
                except Exception as error:result['interrupt_error']=str(error)
        except execution.CaseDeadlineExceeded as e:
            case_deadline=e;self.budget_exhausted=True
            result.update(status='UNFINISHED',stop_reason='CASE_DEADLINE',error=str(e))
            if (self.pending_turn_start_id is not None or self.active_turn_id) and not self._closing_proof:
                try:
                    self.interrupt_active_turn(reason='CASE_DEADLINE')
                    result['deadline_interrupt_completed']=True
                except Exception as error:
                    result['execution_fault']='Whole-case interruption unconfirmed: '+str(error)
        except TimeoutError as e:
            if self._yui_proof_author and isinstance(e,carrier.NativeEventTimeout):
                result.update(status='UNFINISHED',stop_reason='NATIVE_EVENT_TIMEOUT',
                              execution_fault='NativeEventTimeout: '+str(e))
            else:
                result.update({'status':'UNFINISHED','stop_reason':'DEADLINE','error':str(e)})
                if not self._closing_proof:
                    try:
                        self.interrupt_active_turn()
                        result['deadline_interrupt_completed'] = True
                    except Exception as stop_error:
                        result['interrupt_error'] = str(stop_error)
        except KeyboardInterrupt:
            result.update({'status':'CANCELLED','stop_reason':'EXTERNAL_CANCEL',
                           'task_outcome':'EXTERNAL_CANCELLED'})
            if not self._closing_proof:
                try:self.interrupt_active_turn()
                except Exception as stop_error:result['interrupt_error'] = str(stop_error)
        except Exception as e:
            result.update({'status':'UNFINISHED','execution_fault':type(e).__name__+': '+str(e)})
            if getattr(e,'fault_code',None) in {'NATIVE_CLEANUP_UNCONFIRMED','PROCESS_IDENTITY_UNCONFIRMED'}:
                result['operational_fault']={'code':e.fault_code,'cleanup_confirmed':False,
                                            'workspace':getattr(e,'native_workspace',None)}
            result['traceback']=traceback.format_exc()
            if getattr(self,'tool_execution_fault',None):
                result.update(stop_reason='LOCAL_TOOL_EXECUTION_FAULT',
                              tool_execution_fault=self.tool_execution_fault)
        finally:
            if self._yui_proof_author and result.get('status') in {'UNFINISHED','CANCELLED'}:
                self.accepted=None
                if self.submission_closed:self._stop_unconfirmed_handoff(result)
            if case_deadline is None and result.get('status') not in {'ACCEPTED','BLOCKED','REPAIR_REQUESTED','REPAIR_WAIT','CANCELLED'}:
                from fault_control import outcome_error
                error=outcome_error(result)
                try:self.pause_error(error,resumable=False)
                except execution.Cancelled:
                    result['paused_outcome']=dict(result)
                    result.update(status='CANCELLED',task_outcome='EXTERNAL_CANCELLED',stop_reason='EXTERNAL_CANCEL')
            if getattr(self,'local_protocol_fault',None):
                result['local_protocol_fault']=self.local_protocol_fault
            if getattr(self,'submission_completion',None):
                result['submission_completion']=self.submission_completion
                if result['status'] in {'ACCEPTED','BLOCKED'}:result['stop_reason']=('REPORTED_OBSTACLE' if self.accepted and self.accepted.get('status') in REPORTED_OBSTACLES else
                    'LOCATED_REVIEW_BLOCKER' if self.accepted and self.accepted.get('status')=='REVIEW_BLOCKED_INCOMPLETE' else 'ACCEPTED_ARTIFACT')
            if getattr(self,'post_acceptance_closing_error',None):
                result['execution_fault']='Post-acceptance closing: '+self.post_acceptance_closing_error
            result['error_pauses']=getattr(getattr(self,'_fault_gate',None),'resumed',[])
            result.update({'wall_seconds':time.monotonic()-self.started if self.started else None,
                           'api_calls':self.api_calls,'lean_calls':self.lean_calls,
                           'continuations':self.continuation_count,'finished_at_utc':carrier.now(),
                           'remote_retry_policy':REMOTE_RETRY_POLICY,
                           'remote_retries':getattr(self,'remote_retry_count',0)})
            if self.proof_progress is not None:result['proof_progress']=self.proof_progress.metadata()
            violations = self.logs/'isolation-violations.jsonl'
            result['isolation_violation'] = violations.exists() and bool(violations.read_text().strip())
            from execution_health import inspect
            result['transport_health']=inspect(self.logs)
            result['execution_health'] = ('FAULT' if result.get('execution_fault') or
                result['isolation_violation'] else result['transport_health']['status'])
            if result['status']=='UNFINISHED' and result.get('stop_reason')=='DEADLINE':
                result['task_outcome'] = ('MODEL_BUDGET_EXHAUSTED' if result['execution_health']=='NO_RECORDED_FAULT'
                    else 'UNFINISHED_WITH_EXECUTION_FAULT' if result['execution_health']=='FAULT' else 'UNFINISHED_ATTRIBUTION_UNVERIFIED')
            from usage import summarize_stage
            result['usage'] = summarize_stage(self.logs, phase=self.mode)
            result['speed_policy'] = 'standard'
            result['instruction_arm'] = getattr(self, 'instruction_arm', 'yui')
            result['measurement_valid'] = False
            if (self.logs/'native-client.json').exists():
                try:
                    result['exposure']=__import__('native_client').audit(self.logs)
                    if result['exposure']['errors']:
                        initialization_only=(case_deadline is not None and not self.native_turn_generation
                            and set(result['exposure']['errors'])<={'no_native_work_dispatched','unbound_initial_prompt'})
                        if initialization_only:
                            if result['execution_health']!='FAULT':result['execution_health']='UNVERIFIED'
                        else:result['execution_health']='FAULT';result['execution_fault']='Native context readback failed'
                except (ValueError,KeyError,OSError) as error:
                    result['execution_health']='FAULT';result['execution_fault']='Native context readback error: '+str(error)
                result['transport']='native-codex-stdio-v1'
                result['native_turns']=self.api_calls
                result['api_calls']=None
            if result.get('task_outcome')=='MODEL_BUDGET_EXHAUSTED' and result['execution_health']=='FAULT':
                result['task_outcome']='UNFINISHED_WITH_EXECUTION_FAULT'
            result['transport']='native-codex-stdio-v1'
            result['native_turns']=self.api_calls
            result['api_calls']=None
            from execution_health import qualification
            result.update(qualification(result))
            if result.get('task_outcome')=='MODEL_BUDGET_EXHAUSTED' and not result['identity_and_input_boundary_verified']:
                result['task_outcome']='UNFINISHED_ATTRIBUTION_UNVERIFIED'
            if case_deadline is not None:
                from execution_health import budget_outcome
                result['task_outcome']=budget_outcome([result])
            from run_resources import retention
            self.workspace_retention=retention(self.work,getattr(self,'workspace_owner_logs',self.logs))
            result.update(temporary_workspace_removed=False,workspace_retention=self.workspace_retention)
            recorder=getattr(self,'execution',None)
            if recorder:
                group='nl0' if self.mode.startswith(('nl0-','audit-a')) else 'lean'
                recorder.retain_stage(self,group)
            ir.write(self.logs/'result.json',result)
            if self.accepted: ir.write(self.logs/'accepted.json',self.accepted)
            if getattr(self,'execution',None):
                self.execution.record_stage(self.execution_task,self.logs,result)
                values={'activity':'CASE_DEADLINE' if case_deadline is not None else 'STAGE_FINISHED',
                        'usage_ledger':str(self.logs/'usage.json')}
                if self.step is None:values.update(state='CANCELLED' if result['status']=='CANCELLED' else 'FINISHED',finished_at_utc=execution.now())
                if getattr(self,'role_session',None):
                    values['role_state']='WAITING_FOR_FEEDBACK' if result['status']=='ACCEPTED' else result['status']
                    if self.step is None and result['status']=='ACCEPTED':
                        values.update(state='WAITING_REVIEW',activity='ASSIGNMENT_SUBMITTED',finished_at_utc=None)
                self.execution.task(self.execution_task,**values);self.execution.flush(force=True)
            if result.get('status')=='CANCELLED':self.release_resources('USER_CANCELLED')
        if case_deadline is not None:raise case_deadline
        return result,self.accepted
