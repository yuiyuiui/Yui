#!/usr/bin/env python3
"""Author an Audit B mapping with actual native build/dependency feedback."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'nl0/scripts'))
from controller_common import CORE, bind, write, manifest
sys.path.insert(0,str(CORE/'nl0/scripts'))
sys.path.insert(0,str(CORE/'nl02lean/scripts'))
import ir
import audit_b
import helper_modules
import lean_timeout_policy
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
progress report. The tool first compiles standalone Proof.lean, then separately
inspects actual kernel signatures/dependencies. Normal final acceptance is a
machine check inheriting frozen pre-proof semantics; only proof-valid interface
drift may open B-final. Routine correctable mapping,
library application or diagnostic issues are local implementation work.
Preserve your draft and use the exact candidate number in feedback. The
read_assembly_feedback tool pages your own generated source and complete
compiler/mechanical records; do not stop merely because a short excerpt ends.
When initial-feedback.json is present, read it first. Candidate 0 is the
automatic build. Use its input_kind with read_assembly_feedback to inspect
the exact lines reported by Lean. After an export timeout, editing only
correspondence text cannot change the compilation. Repair the Lean input
before requesting another check at the same limit.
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
Prove helpers inside those bodies as needed; do not change E/P, the frozen plan,
definitions determining their meaning, or replace a missing producer by a premise.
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
            limit,_=lean_timeout_policy.allowance()
        if recorder:limit=recorder.remaining(limit)
        prior=self.timeouts.get((name,limit))
        # A receipt still has to pass normal verification under the compiler lock.
        if prior and not (helper_modules.proof_module_cache(out,name,recorder)/'module.json').is_file():
            raise ValueError(f"Export not run. Candidate {prior['candidate']} timed out at the same "
                f"{limit:g}s limit with identical Lean input. Revise the proof or library discharge. Read the original input with "
                f"read_assembly_feedback(candidate={prior['candidate']}, kind='assembly_inputs', start=1, end=250).\n"
                +prior['diagnostic'])

    @property
    def schema(self):
        import artifact_protocol as protocol
        directory=Path(ir.load(self.out/'authority.json')['workflow'])
        selected=workflow.proof_run(directory)
        c=ir.contract(selected/'inputs/contract.json')
        shape=audit_b.mapping_schema(c,ir.load(directory/'audit-b/source-inventory.json'))
        steps=ir.load(selected/'inputs/plan.json')['steps']
        shape['properties']['proof_patches']=protocol.obj({s['id']:protocol.TEXT for s in steps},required=[])
        return shape

    def __call__(self,value):
        import artifact_protocol as protocol
        authority=ir.load(self.out/'authority.json');directory=Path(authority['workflow'])
        frozen=workflow.bound(directory)
        selected=workflow.proof_run(directory)
        cpath=selected/'inputs/contract.json';ppath=selected/'inputs/plan.json'
        c=ir.contract(cpath);inventory=ir.load(directory/'audit-b/source-inventory.json')
        self.attempt+=1;candidate=self.out/'candidates'/str(self.attempt).zfill(4)
        write(self.out/'drafts'/f'{self.attempt:04d}.json',value)
        try:
            protocol.validate(value,self.schema)
            patches=value.get('proof_patches',{})
            value={k:v for k,v in value.items() if k!='proof_patches'}
            ir.need(isinstance(patches,dict),'Internal proof patches must be an object')
            patches=dict(patches)
            bundle=ir.load(selected/'proofs.json')
            ir.need(set(patches)<=set(bundle['proofs']),'Connection repair cannot create a missing node or change its interface')
            import local_helpers
            for sid,body in list(patches.items()):
                ir.proof_text(body)
                existing=bundle['proofs'][sid]
                if isinstance(existing,dict):
                    patches[sid]=local_helpers.package(cpath,ir.load(ppath),sid,body,existing['helpers'])
            bundle['proofs'].update(patches)
            if value.get('source_inventory_sha256')!=ir.digest(directory/'audit-b/source-inventory.json'):
                raise ValueError('Map the exact original inventory')
            audit_b.validate_mapping(c,inventory,value)
            key=hashlib.sha256(json.dumps([value,patches,bundle],sort_keys=True,ensure_ascii=False).encode()).hexdigest()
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
            'proof_patches':patches})
        return result


def diagnostics(candidate):
    """Put actual errors ahead of long printed signatures; preserve full files."""
    excerpts=[]
    for name in ('assembly-compiler.json','compiler.json'):
        path=Path(candidate)/name
        if not path.exists():continue
        excerpts.append(name+':\n'+ir.compiler_feedback(ir.load(path),12000))
    return '\n'.join(excerpts)[:24000]


class AssemblyStage(ArtifactStage):
    """One author thread with read-only access to its own assembly feedback."""
    FILES={'proof_source':'Proof.lean','audit_source':'Audit.lean','assembly_inputs':None,
           'mechanical':'mechanical.json','assembly':'assembly.json','inspection':'inspection.json',
           'compiler_stdout':'compiler.json','compiler_stderr':'compiler.json',
           'assembly_stdout':'assembly-compiler.json','assembly_stderr':'assembly-compiler.json'}

    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.tools.append(pilot.carrier.tool('read_assembly_feedback',
            'Read own generated proof or native diagnostics by candidate ID and inclusive line bounds. Use 0 for the automatic build when initial-feedback.json is present.',
            {'candidate':{'type':'integer'},'kind':{'type':'string','enum':['mapping','feedback',*self.FILES]},
             'start':{'type':'integer'},'end':{'type':'integer'},'column':{'type':'integer'}},['candidate','kind','start','end']))
        self.tool_names={t['name'] for t in self.tools}

    def dispatch(self,name,args):
        if name!='read_assembly_feedback':return super().dispatch(name,args)
        if not hasattr(self.validator,'attempt'):
            return {'accepted':False,'error':'This assignment is connection diagnosis; read its declared inputs before reporting the repair route.'}
        try:
            number=args['candidate'];kind=args['kind']
            initial=getattr(self.validator,'initial',None)
            first=0 if initial is not None else 1
            if type(number) is not int or not first<=number<=self.validator.attempt:
                raise ValueError('Read an existing own candidate number')
            out=self.validator.out
            if kind in {'mapping','feedback'}:
                if number==0:
                    path=out/'inputs'/('mapping.json' if kind=='mapping' else 'initial-feedback.json')
                else:
                    path=out/('drafts' if kind=='mapping' else 'feedback')/f'{number:04d}.json'
                text=path.read_text()
            else:
                if number==0:
                    native=initial
                    if native.is_symlink():raise ValueError('Invalid initial audit binding')
                else:
                    feedback=ir.load(out/'feedback'/f'{number:04d}.json')
                    native=Path(feedback.get('native_candidate') or out/'candidates'/f'{number:04d}')
                    if not native.resolve().is_relative_to((out/'candidates').resolve()):raise ValueError('Invalid own native candidate binding')
                path=(helper_modules.compiled_input(native) if kind=='assembly_inputs'
                      else native/self.FILES[kind])
                text=(ir.load(path)['stdout' if kind.endswith('stdout') else 'stderr']
                      if kind.endswith(('stdout','stderr')) else path.read_text())
            result=read_page(text,args['start'],args['end'],column=args.get('column',0),metadata={'candidate':number,'kind':kind})
        except (OSError,ValueError,KeyError,TypeError) as error:
            result={'accepted':False,'error':str(error)}
        pilot.carrier.append(self.logs/'tools.jsonl',{'tool':name,'arguments':args,'result':result,'wall_seconds':0})
        return result


def run(out,timeout=None,budget=None):
    out=Path(out).resolve();stage=AssemblyStage(out/'stage',(out/'prompt.txt').read_text(),phase='audit-b-assembly',
        inputs=out/'inputs/inputs.json',library=True,timeout=timeout,validator=MappingContract(out),
        budget=concurrency.serial_budget(budget))
    return stage.execute()[0]


def adopt(out):
    out=Path(out).resolve();result=ir.load(out/'stage/result.json')
    if result.get('status')!='ACCEPTED' or not __import__('execution_health').record_qualification(result)['submitted_record_qualified']:
        raise ValueError('Actual submitted, exposure-qualified mapping required')
    choice=ir.load(out/'accepted-mapping-path.json');candidate=Path(choice['candidate'])
    actual=ir.load(out/'stage/accepted.json');actual.pop('proof_patches',None)
    if actual!=ir.load(candidate/'mapping.json'):raise ValueError('Candidate differs from actual final mapping')
    directory=Path(ir.load(out/'authority.json')['workflow']);workflow.bound(directory)
    if (directory/'audit-b.initial-pending').exists():raise ValueError('Preserve prior adopted audit; use a new workflow')
    (directory/'audit-b').rename(directory/'audit-b.initial-pending')
    shutil.copytree(candidate,directory/'audit-b',ignore=lambda parent,names:
                    {'resources'} if Path(parent).name=='native-workspaces' else set())
    if choice.get('proof_patches'):
        write(directory/'assembly-proof-patches.json',{'patches':choice['proof_patches'],
            'actual_author_submission':bind(out/'stage/accepted.json'),'compiled_proof':bind(directory/'audit-b/Proof.lean')})
    audit_b.bound_inputs(directory/'audit-b')
    return {'status':'ACTUAL_BUILD_READY_FOR_FRESH_SEMANTIC_AUDIT','audit':str(directory/'audit-b')}


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('command',choices=['prepare','run','adopt']);p.add_argument('--out',required=True);p.add_argument('--workflow');p.add_argument('--timeout-seconds',type=int,default=None)
    args=p.parse_args();result=prepare(args.workflow,args.out) if args.command=='prepare' else run(args.out,args.timeout_seconds) if args.command=='run' else adopt(args.out)
    print(json.dumps(result,ensure_ascii=False,indent=2))
