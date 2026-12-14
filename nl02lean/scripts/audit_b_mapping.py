#!/usr/bin/env python3
"""Author an Audit B mapping with actual native build/dependency feedback."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'nl0/scripts'))
from controller_common import CORE, bind, write, manifest
sys.path.insert(0,str(CORE/'nl0/scripts'))
sys.path.insert(0,str(CORE/'nl02lean/scripts'))
import ir
import artifact_protocol as protocol
import audit_b
import helper_modules
import lean_timeout_policy
import local_helpers
import workflow
import concurrency
from execution_state import current
from clean_stage import ArtifactStage, read_page
import model_pilot as pilot


PROMPT='''Act as the single postprocessing/assembly author after all required local
proofs have been checked. Read nl02lean/references/assembly.md. Close the
dependency graph using the actual frozen proof bodies; complete any retained M
library discharges and source-facing export through the checked assembly tool.
You are not the independent Audit B reviewer. Do not rerun local proof authors,
reconstruct NL0, change a frozen interface, add assumptions or declare a PASS.
Your submission is the complete mapping object used to build the proof, not a
progress report. The tool compiles the Proof.lean source and expected types
together in YuiProof. Audit.lean imports that module to inspect actual kernel
signatures and dependencies. Normal final acceptance is a
machine check inheriting frozen pre-proof semantics; only proof-valid interface
drift may open B-final. Routine correctable mapping,
library application or diagnostic issues are local implementation work.
For an implementation obstacle you may browse the Lean catalog with
consult_strategy({"bank":"lean"}) and request specific cards by ID.
Check any advice against the frozen problem. No lookup is required.
Preserve your draft and use the exact candidate number in feedback. The
read_assembly_feedback tool pages your own generated source and complete
compiler/mechanical records; do not stop merely because a short excerpt ends.
When initial-feedback.json is present, read it first. Candidate 0 is the
automatic build. Use its input_kind with read_assembly_feedback to inspect
the exact lines reported by Lean. After an export timeout, editing only
correspondence text cannot change the compilation. Repair the Lean input
before requesting another check at the same limit.
Use read_assembly_feedback with kind="local_timings" for that candidate
before probing. The slowest historical local checks appear first. These
times help prioritize investigation and do not measure the export itself.
If needed, use probe_assembly on one step or one of its helpers under a
short limit. An optional trial_body applies only to this probe. A probe
cannot update a helper or accept a proof. A short timeout alone does not
identify the cause.
Address the bottlenecks you can locate before the next complete check.
Normally omit timeout_seconds on the first attempt. If measured work justifies
a different limit, pass positive timeout_seconds alongside artifact or
artifact_json on a check or submission. It applies only to this YuiProof
export, capped by its authorization and remaining stage and case budgets.
Changing a request without changing the effective limit cannot retry the
same timed-out input. Audit.lean inspection uses its own allowance.
Complete endpoint correspondence and the standalone proof export for the frozen
proof. Read the source inventory, contract/plan and initial mapping; consult
original definitions and relevant proof bodies when needed. Preserve the
version, policy and source_inventory_sha256. entries contains exactly every E
and P, not H/M/N/D rows. E selectors are premise:ID; P is decl:AuditBExport.P.
Supply each complete expected Lean type and {mode:direct|equivalent,
explanation:<concise account>} in its correspondence field. Reuse the interface
author's notes, correcting inaccurate explanations against the actual encoding.
The target means the whole theorem, including parameters and hypotheses.
For a direct encoding a short explanation is enough. For equivalent encodings,
explain the identification, assumptions and both directions; do not invent a
duplicate formal representation solely to make a literal-name match. Actual
cross-representation steps in the proof must have checked conversions.

library_terms contains a Lean tactic body for each intermediate M port still
in the contract; discharge it using the pinned Mathlib environment. Any pinned
library theorem is available: no name whitelist, library_type copy, source M
matching or calculation_links is required. Audit A notes are optional local
references. They neither restrict library use nor add assumptions. Do not
restate or retype every note. No sorry, admit, unproved local axiom, changed
frozen theorem or extra project premise is permitted. check_draft returns real
standalone compilation and endpoint type/kernel-closure feedback. Passing it
is not the independent semantic Audit B. Preserve and repair your own mapping
and assembly candidates after actual feedback.
Optional proof_patches maps existing T IDs to replacement internal tactic bodies.
To repair existing helpers, include only the ones you change in helper_patches.
List each {step, helper, proof} once, with the tactic body after `by` in proof.
Each candidate starts from the selected proof bundle. Include all intended
edits together. Helpers are checked in declaration order before the node body.
Preserve E/P, definitions, the frozen plan and all helper declarations.
Never replace a missing producer by a premise.
'''


def native_feedback(directory, number):
    """Identify the actual failing invocation. A failed export never ran Audit.lean."""
    inspection=directory/'inspection.json'
    inspected=inspection.is_file() and ir.load(inspection)['status']!='NOT_STARTED'
    native=ir.load(directory/('compiler.json' if inspected else 'assembly-compiler.json'))
    module=ir.load(directory/'compiled-module.json')
    return {'candidate':number,'module':module['name'],
            'input_kind':'audit_source' if inspected else 'assembly_inputs',
            'source_sha256':ir.digest(directory/'Audit.lean') if inspected else module['source']['sha256'],
            'diagnostic':ir.compiler_feedback(native,4000),
            'authorized_timeout_seconds':lean_timeout_policy.authorized('whole_file'),
            'timeout_seconds':native.get('timeout_seconds',native.get('native_limits',{}).get('timeout_seconds')),
            **{key:native.get(key) for key in ('exit_code','wall_seconds','timed_out','error_kind',
                                              'timeout_scope','cancelled','native_limits')}}


def prepare(directory,out):
    directory,out=[Path(p).resolve() for p in (directory,out)]
    frozen=workflow.bound(directory)
    selected=workflow.proof_run(directory)
    if not workflow.proof_rounds.locally_complete(ir.load(selected/'report.json').get('status')):raise ValueError('All actual local proof bodies required')
    if not (directory/'audit-b').exists():workflow.prepare_audit(directory)
    out.mkdir(parents=True,exist_ok=False);inputs=out/'inputs';inputs.mkdir()
    for name in ['mapping.json','source-inventory.json']:
        shutil.copyfile(directory/'audit-b'/name,inputs/name)
    if (directory/'audit-b/assembly-compiler.json').is_file():
        write(inputs/'initial-feedback.json',native_feedback(directory/'audit-b',0))
    for name,path in [('contract.json',selected/'inputs/contract.json'),
                      ('plan.json',selected/'inputs/plan.json'),
                      ('proofs.json',selected/'proofs.json'),
                      ('spec.json',Path(frozen['authority']['spec'])),
                      ('nl0.json',Path(frozen['authority']['graph']))]:shutil.copyfile(path,inputs/name)
    write(inputs/'source-outputs.json',frozen['source_outputs'])
    manifest(inputs);(out/'prompt.txt').write_text(PROMPT)
    write(out/'authority.json',{'workflow':str(directory),'manifest':bind(directory/'manifest.json')})
    shutil.copyfile(__file__,out/'controller.py.snapshot.txt')


class MappingContract:
    def __init__(self,out):
        self.out=Path(out).resolve();self.attempt=0;self.checked={}
        self.stage=None
        self.checked_helpers={}
        self.timeouts={}
        initial=self.out/'inputs/initial-feedback.json'
        self.initial=None
        if initial.is_file():
            self.initial=Path(ir.load(self.out/'authority.json')['workflow'])/'audit-b'
            self.remember_timeout(ir.load(initial))
        for name in ('drafts','feedback'):(self.out/name).mkdir(parents=True,exist_ok=True)

    def remember_timeout(self,feedback):
        if (feedback['input_kind']=='assembly_inputs' and feedback['timed_out'] and not feedback['cancelled']
                and feedback['error_kind']=='LEAN_TIMEOUT' and feedback['timeout_scope']=='native_call'
                and feedback['timeout_seconds'] is not None):
            self.timeouts[feedback['module'],feedback['timeout_seconds']]=feedback

    def before_export(self,out,source,checks):
        """Suppress only a repeat of a native export timeout in this repair session."""
        name=helper_modules.proof_module_spec(source,checks)[0]
        recorder,_=current()
        with lean_timeout_policy.whole_file_scope():
            limit,_=lean_timeout_policy.allowance(lean_timeout_policy.export_request.get())
        if recorder:limit=recorder.remaining(limit)
        prior=self.timeouts.get((name,limit))
        # A receipt still has to pass normal verification under the compiler lock.
        if prior and not (helper_modules.proof_module_cache(out,name,recorder)/'module.json').is_file():
            raise ValueError(f"Export not run. Candidate {prior['candidate']} timed out at the same "
                f"{limit:g}s limit with identical Lean input. Revise the proof or library discharge, or request a "
                f"different effective timeout_seconds if justified. Authorized seconds: {lean_timeout_policy.authorized('whole_file')}. Read the original input with "
                f"read_assembly_feedback(candidate={prior['candidate']}, kind='assembly_inputs', start=1, end=250).\n"
                +prior['diagnostic'])

    @property
    def schema(self):
        directory=Path(ir.load(self.out/'authority.json')['workflow'])
        selected=workflow.proof_run(directory)
        c=ir.contract(selected/'inputs/contract.json')
        shape=audit_b.mapping_schema(c,ir.load(directory/'audit-b/source-inventory.json'))
        steps=ir.load(selected/'inputs/plan.json')['steps']
        shape['properties']['proof_patches']=protocol.obj({s['id']:protocol.TEXT for s in steps},required=[])
        if self.stage is None or self.stage.connection_author:
            shape['properties']['helper_patches']=protocol.array(protocol.obj(
                {'step':protocol.TEXT,'helper':protocol.TEXT,'proof':protocol.TEXT}))
        return shape

    def edited_helpers(self,cpath,plan,sid,rows,edits):
        # A mapping-only correction or an identical submit needs no second helper run.
        original={row['name']:row['proof'] for row in rows}
        edits={name:body for name,body in edits.items() if original.get(name)!=body}
        if not edits:return rows
        key=local_helpers.digest([rows,edits])
        cached=self.checked_helpers.get(sid)
        if cached and cached[0]==key:
            return cached[1]
        out=self.out/'helper-checks'/f'{self.attempt:04d}'/sid
        def check(name,statement,proof,prefix):
            result=ir.check_auxiliary(cpath,plan,sid,statement,proof,helpers=prefix,out=out/name,
                                      cache=self.stage.work/'output/compiled-helpers' if self.stage else None)
            if self.stage:
                self.stage.lean_calls+=result.get('native_calls',1)
            return result
        result,revised=local_helpers.replace_bodies(cpath,plan,sid,rows,edits,check)
        if revised is None:
            reason=result.get('error_kind') or result.get('status') or (
                'CANCELLED' if result.get('cancelled') else 'Lean check failed')
            raise ValueError(f"{sid} {result['failed_helper']}: {reason}\n"+ir.compiler_feedback(result,4000))
        self.checked_helpers[sid]=(key,revised)
        return revised

    def apply_patches(self,cpath,plan,proofs,submission):
        bodies=submission.get('proof_patches',{})
        helpers={}
        for patch in submission.get('helper_patches',[]):
            sid,name=patch['step'],patch['helper']
            edits=helpers.setdefault(sid,{})
            ir.need(name not in edits,f'Duplicate helper patch: {sid} {name}')
            edits[name]=patch['proof']
        targets=bodies.keys() | helpers.keys()
        ir.need(targets<=proofs.keys(),'Connection repair cannot create a missing node or change its interface')
        for sid in sorted(targets):
            rows,body=local_helpers.unpack(cpath,plan,sid,proofs[sid])
            if sid in helpers:
                rows=self.edited_helpers(cpath,plan,sid,rows,helpers[sid])
            proofs[sid]=local_helpers.package(cpath,plan,sid,bodies.get(sid,body),rows)

    def __call__(self,value):
        authority=ir.load(self.out/'authority.json');directory=Path(authority['workflow'])
        frozen=workflow.bound(directory)
        selected=workflow.proof_run(directory)
        cpath=selected/'inputs/contract.json';ppath=selected/'inputs/plan.json'
        c=ir.contract(cpath);inventory=ir.load(directory/'audit-b/source-inventory.json')
        self.attempt+=1;candidate=self.out/'candidates'/str(self.attempt).zfill(4)
        write(self.out/'drafts'/f'{self.attempt:04d}.json',value)
        try:
            protocol.validate(value,self.schema)
            submission=value
            value={k:v for k,v in submission.items() if k not in ('proof_patches','helper_patches')}
            if value.get('source_inventory_sha256')!=ir.digest(directory/'audit-b/source-inventory.json'):
                raise ValueError('Map the exact original inventory')
            audit_b.validate_mapping(c,inventory,value)
            bundle=ir.load(selected/'proofs.json')
            self.apply_patches(cpath,ir.load(ppath),bundle['proofs'],submission)
            key=local_helpers.digest([value,bundle])
            cached=self.checked.get(key)
            if cached:
                old=Path(cached['candidate']);audit_b.bound_inputs(old)
                mechanical=ir.load(old/'mechanical.json')
                if (ir.load(old/'mapping.json')==value and mechanical['passed']
                        and all(ir.digest(old/name)==sha for name,sha in mechanical['artifacts'].items())):
                    candidate=old;result={**cached['result'],'reused_exact_native_check':True}
                else:
                    cached=None
            if not cached:
                bpath=self.out/'proof-bundles'/f'{self.attempt:04d}.json';write(bpath,bundle)
                audit_b.prepare(cpath,ppath,bpath,candidate,**{k:Path(v) if v else None for k,v in frozen['authority'].items()})
                write(candidate/'mapping.json',value)
                result=audit_b.build(candidate,frozen_contract=frozen['contract'],
                                     before_export=self.before_export if self.timeouts else None)
                if result['assembly']=='ASSEMBLY-FAILED':
                    self.remember_timeout(native_feedback(candidate,self.attempt))
            if result['status']!='AUDIT-B-MECHANICAL-PASSED':
                from final_acceptance import proof_integrity
                proof_integrity(candidate)
                result.update(interface_deviation_requires_b_final=True)
        except (ValueError,KeyError,TypeError) as error:
            report={'candidate':self.attempt,'error':str(error),
                    'native_candidate':str(candidate) if (candidate/'compiled-module.json').is_file() else None}
            write(self.out/'feedback'/f'{self.attempt:04d}.json',report)
            message=f'Candidate {self.attempt}: {error}'
            if report['native_candidate']:
                message+=f'\n{diagnostics(candidate)}\nRead complete own feedback with read_assembly_feedback(candidate={self.attempt}, kind=..., start=1, end=250).'
            raise ValueError(message) from error
        self.checked[key]={'candidate':str(candidate),'result':result}
        write(self.out/'feedback'/f'{self.attempt:04d}.json',{'candidate':self.attempt,'native_candidate':str(candidate),'result':result})
        write(self.out/'accepted-mapping-path.json',{'candidate':str(candidate),'mapping':bind(candidate/'mapping.json'),
            'status':'PROOF_INTEGRITY_CHECKED_FINAL_INTERFACE_GATE_REQUIRED',
            'submission_sha256':submission_digest(submission,candidate)})
        return result


def submission_digest(submission,candidate):
    # The mechanical receipt binds the manifest, including the exact compiled proof bundle.
    return local_helpers.digest([submission,bind(candidate/'mechanical.json')])


def diagnostics(candidate):
    """Put actual errors ahead of long printed signatures; preserve full files."""
    excerpts=[]
    for name in ('assembly-compiler.json','compiler.json'):
        path=Path(candidate)/name
        if not path.exists():continue
        native=ir.load(path)
        if name=='assembly-compiler.json' and native.get('timed_out'):
            excerpts.append(f"Authorized YuiProof seconds: {lean_timeout_policy.authorized('whole_file')}")
        excerpts.append(name+':\n'+ir.compiler_feedback(native,12000))
    return '\n'.join(excerpts)[:24000]


def local_timings(proofs, checks):
    """Page original native durations, including the observation behind a cache hit."""
    rows=[]
    def add(label, check):
        seconds=check.get('observed_native_wall_seconds')
        if seconds is None and not check.get('native_reused'):
            seconds=check.get('wall_seconds')
        if seconds is not None:
            rows.append((seconds,label))
    for step,proof in proofs.items():
        add(step,checks.get(step,{}))
        if isinstance(proof,dict):
            for row in proof['helpers']:
                add(step+' '+row['name'],row['check'])
    return '\n'.join(f'{label} {seconds:.3f}s' for seconds,label in sorted(rows,reverse=True))


def probe_source(manifest, proofs, step, helper=None, trial_body=None):
    """Render one local target without changing the candidate's registered proofs."""
    ir.need(step in proofs,'Select an existing step in this candidate')
    cp=Path(manifest['contract']);plan=ir.load(manifest['plan'])
    proof=proofs[step]
    if helper is None:
        if trial_body is not None:
            proof={**proof,'body':trial_body} if isinstance(proof,dict) else trial_body
        return ir.render(cp,plan,{step:proof},only=step)
    rows=proof['helpers'] if isinstance(proof,dict) else []
    for index,row in enumerate(rows):
        if row['name']==helper:
            body=row['proof'] if trial_body is None else trial_body
            # Audit B validated the full package. Its bound receipts may require a
            # larger prefix than the transitive declarations used by this probe.
            needed=local_helpers.required(rows[:index],row['statement']+'\n'+body)
            return ir.render_auxiliary(cp,plan,step,row['statement'],body,helpers=needed,validated=True)
    raise ValueError('Select an existing helper of the requested step')


class AssemblyStage(ArtifactStage):
    """One connection author with read-only diagnostics for its own candidates."""
    EXPORT_TOOLS={'check_draft','submit_draft','check_artifact','submit_artifact'}
    FILES={'proof_source':'Proof.lean','audit_source':'Audit.lean','assembly_inputs':None,
           'mechanical':'mechanical.json','assembly':'assembly.json','inspection':'inspection.json',
           'compiler_stdout':'compiler.json','compiler_stderr':'compiler.json',
           'assembly_stdout':'assembly-compiler.json','assembly_stderr':'assembly-compiler.json'}

    @property
    def connection_author(self):
        # ArtifactStage registers optional tools during its own initialization.
        return self.arm=='yui' and self.artifact_phase=='audit-b-assembly' and isinstance(self.validator,MappingContract)

    def __init__(self,*args,**kwargs):
        if isinstance(kwargs.get('validator'),MappingContract):
            kwargs['validator'].stage=self
        super().__init__(*args,**kwargs)
        kinds=['mapping','feedback',*self.FILES]
        if self.connection_author:
            for tool in self.tools:
                if tool['name'] in self.EXPORT_TOOLS:
                    tool['inputSchema']['properties']['timeout_seconds']=lean_timeout_policy.TIMEOUT_OPTION
            kinds.append('local_timings')
            self.tools.append(pilot.carrier.tool('probe_assembly',
                'Diagnose one candidate step or named helper. Optional temporary tactic body. No acceptance or edits.',
                {'candidate':{'type':'integer','minimum':0},'step':protocol.TEXT,
                 'helper':protocol.TEXT,'trial_body':protocol.TEXT},['candidate','step']))
            self.probe_schema=self.tools[-1]['inputSchema']
        self.tools.append(pilot.carrier.tool('read_assembly_feedback',
            'Read own generated proof or native diagnostics by candidate ID and inclusive line bounds. Use 0 for the automatic build when initial-feedback.json is present.',
            {'candidate':{'type':'integer'},'kind':{'type':'string','enum':kinds},
             'start':{'type':'integer'},'end':{'type':'integer'},'column':{'type':'integer'}},['candidate','kind','start','end']))
        self.tool_names={t['name'] for t in self.tools}

    def _native_candidate(self,number):
        if number==0:
            native=self.validator.initial
            ir.need(not native.is_symlink(),'Invalid initial audit binding')
        else:
            out=self.validator.out
            feedback=ir.load(out/'feedback'/f'{number:04d}.json')
            native=Path(feedback.get('native_candidate') or out/'candidates'/f'{number:04d}')
            ir.need(native.resolve().is_relative_to((out/'candidates').resolve()),'Invalid own native candidate binding')
        return native

    def _probe(self,source):
        from native_workspace import temporary
        from strategy_bank import native_timeout_kind
        with temporary('yui-assembly-probe-',logs=self.logs) as work:
            (work/'input').mkdir();(work/'output').mkdir()
            file=work/'output/Probe.lean';file.write_text(source)
            native=ir.run_lean(file,work,timeout=lean_timeout_policy.probe_seconds())
            self.lean_calls+=1
        compiled=ir.native_succeeded(native)
        failure=native_timeout_kind(native) or native.get('error_kind')
        if native.get('cancelled'):failure='CANCELLED'
        elif not compiled and native.get('exit_code')==0:failure='INCOMPLETE_OUTPUT'
        return {'scope':'DIAGNOSTIC_ONLY','accepted':False,'stage_complete':False,
                'probe_compiled':compiled,'failure_kind':None if compiled else failure or 'LEAN_ERROR',
                'lean_sha256':hashlib.sha256(source.encode()).hexdigest(),
                'timeout_seconds':native.get('timeout_seconds',native.get('native_limits',{}).get('timeout_seconds')),
                'diagnostic':ir.compiler_feedback(native,4000),
                **{key:native.get(key) for key in ('exit_code','timed_out','timeout_scope','error_kind','cancelled','wall_seconds')}}

    def dispatch(self,name,args):
        if self.connection_author and name in self.EXPORT_TOOLS:
            try:
                seconds=lean_timeout_policy.author_timeout('export',args)
            except ValueError as error:
                result={'accepted':False,'stage_complete':False,'feedback_kind':'candidate_rejected','error':str(error)}
                pilot.carrier.append(self.logs/'tools.jsonl',{'tool':name,'arguments':args,'result':result,'wall_seconds':0})
                return result
            with lean_timeout_policy.stage_scope(self),lean_timeout_policy.export_scope(seconds):
                return super().dispatch(name,args)
        if name not in ('read_assembly_feedback','probe_assembly'):return super().dispatch(name,args)
        start=time.monotonic()
        try:
            ir.need(hasattr(self.validator,'attempt'),'This assignment is connection diagnosis. Read its declared inputs.')
            probe=name=='probe_assembly'
            kind=None if probe else args['kind']
            if probe or kind=='local_timings':
                ir.need('probe_assembly' in self.tool_names,'Only the connection author can diagnose a candidate')
            if probe:
                ir.need(self.accepted is None,'Stage is already complete')
                protocol.validate(args,self.probe_schema)
            number=args['candidate']
            initial=getattr(self.validator,'initial',None)
            first=0 if initial is not None else 1
            if type(number) is not int or not first<=number<=self.validator.attempt:
                raise ValueError('Read an existing own candidate number')
            out=self.validator.out
            if probe or kind=='local_timings':
                native=self._native_candidate(number)
                mechanical=ir.load(native/'mechanical.json')
                ir.need(mechanical['manifest_sha256']==ir.digest(native/'manifest.json'),'Changed candidate manifest')
                manifest=audit_b.bound_inputs(native)
                proofs=ir.load(manifest['proofs'])['proofs']
                if probe:
                    source=probe_source(manifest,proofs,args['step'],args.get('helper'),args.get('trial_body'))
                else:
                    text=local_timings(proofs,mechanical['local_checks'])
            elif kind in {'mapping','feedback'}:
                if number==0:
                    path=out/'inputs'/('mapping.json' if kind=='mapping' else 'initial-feedback.json')
                else:
                    path=out/('drafts' if kind=='mapping' else 'feedback')/f'{number:04d}.json'
                text=path.read_text()
            else:
                native=self._native_candidate(number)
                path=(helper_modules.compiled_input(native) if kind=='assembly_inputs'
                      else native/self.FILES[kind])
                text=(ir.load(path)['stdout' if kind.endswith('stdout') else 'stderr']
                      if kind.endswith(('stdout','stderr')) else path.read_text())
            if not probe:
                metadata={'candidate':number,'kind':kind}
                if kind=='local_timings':
                    metadata['scope']='Historical local checks for diagnosis only. Missing durations omitted. Not export timings.'
                result=read_page(text,args['start'],args['end'],column=args.get('column',0),metadata=metadata)
        except TimeoutError:
            raise
        except (OSError,ValueError,KeyError,TypeError) as error:
            result={'accepted':False,'stage_complete':False,'error':str(error)}
        else:
            if probe:
                with lean_timeout_policy.stage_scope(self):
                    result=self._probe(source)
        pilot.carrier.append(self.logs/'tools.jsonl',{'tool':name,'arguments':args,'result':result,'wall_seconds':time.monotonic()-start})
        return result


def run(out,timeout=None,budget=None):
    out=Path(out).resolve();stage=AssemblyStage(out/'stage',(out/'prompt.txt').read_text(),phase='audit-b-assembly',
        inputs=out/'inputs/inputs.json',library=True,timeout=timeout,validator=MappingContract(out),
        budget=concurrency.serial_budget(budget))
    return stage.execute()[0]


def adopt(out):
    from final_acceptance import proof_integrity
    out=Path(out).resolve();result=ir.load(out/'stage/result.json')
    if result.get('status')!='ACCEPTED' or not __import__('execution_health').record_qualification(result)['submitted_record_qualified']:
        raise ValueError('Actual submitted, exposure-qualified mapping required')
    choice=ir.load(out/'accepted-mapping-path.json');candidate=Path(choice['candidate'])
    actual=ir.load(out/'stage/accepted.json')
    ir.need(choice['submission_sha256']==submission_digest(actual,candidate),
            'Submitted mapping or proof patches differ from the checked candidate')
    manifest,_,_=proof_integrity(candidate)
    targets=set(actual.pop('proof_patches',{})) | {p['step'] for p in actual.pop('helper_patches',[])}
    if actual!=ir.load(candidate/'mapping.json'):raise ValueError('Candidate differs from actual final mapping')
    if targets:
        proofs=ir.load(manifest['proofs'])['proofs']
        patches={sid:proofs[sid] for sid in sorted(targets)}
    directory=Path(ir.load(out/'authority.json')['workflow']);workflow.bound(directory)
    if (directory/'audit-b.initial-pending').exists():raise ValueError('Preserve prior adopted audit; use a new workflow')
    (directory/'audit-b').rename(directory/'audit-b.initial-pending')
    shutil.copytree(candidate,directory/'audit-b',ignore=lambda parent,names:
                    {'resources'} if Path(parent).name=='native-workspaces' else set())
    if targets:
        write(directory/'assembly-proof-patches.json',{'patches':patches,
            'actual_author_submission':bind(out/'stage/accepted.json'),'compiled_proof':bind(directory/'audit-b/Proof.lean')})
    audit_b.bound_inputs(directory/'audit-b')
    return {'status':'ACTUAL_BUILD_READY_FOR_FRESH_SEMANTIC_AUDIT','audit':str(directory/'audit-b')}


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('command',choices=['prepare','run','adopt']);p.add_argument('--out',required=True);p.add_argument('--workflow');p.add_argument('--timeout-seconds',type=int,default=None)
    args=p.parse_args();result=prepare(args.workflow,args.out) if args.command=='prepare' else run(args.out,args.timeout_seconds) if args.command=='run' else adopt(args.out)
    print(json.dumps(result,ensure_ascii=False,indent=2))
