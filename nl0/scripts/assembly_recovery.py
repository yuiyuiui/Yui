"""Resume a stopped assembly from one explicitly selected, complete proof round."""
import hashlib
from pathlib import Path
import re
import shutil

import audit_b
import basis
from controller_common import bind, verify_bindings, write
from execution_health import record_qualification
import frozen_graph
import interface_review
import interface_types
import ir
import jobs
import owner_observation
import shared_lemmas
import workflow

MODE = 'proof-assembly'
VERSION = 'yui-assembly-recovery-1'


def _stopped(root):
    state = ir.load(root/'execution-status.json')
    case = ir.load(root/'case-result.json')
    cleanup = state['cancellation']
    ir.need(case['job'] == bind(root/'job.json') and
            case['result']['status'] == state['result']['status'] == 'CANCELLED' and
            {'pid','started','pgid'} <= state['controller'].keys() and
            state['controller']['state'] == 'FINALIZED' and
            cleanup.get('cleanup') == 'CONFIRMED_NO_OWNED_PROCESSES' and
            cleanup.get('resource_cleanup_errors') == [] and cleanup.get('residual_owned_processes') == [],
            'Assembly recovery requires a cancelled, finalized case with confirmed cleanup')
    observed = owner_observation.snapshot([root])
    ir.need(observed['all_terminal'] and observed['all_process_exits_verified'],
            'Resolve prior incidents and verify all process and group exits first')
    # The recorded stage identifies the current interface, even after earlier revisions.
    phase = state['phase']
    ir.need(phase in {'assembly','PROOF_CONNECTION_REPAIR'}, 'Not an assembly checkpoint')
    current = Path(state['stage_artifacts']['directory'])
    attempts = root/'nl0-to-lean'
    relative = current.relative_to(attempts)
    ir.need(len(relative.parts)>=2 and relative.parts[0].isdigit(), 'Invalid translation attempt')
    directory = attempts/relative.parts[0]/'workflow'
    ir.need(directory.resolve() == directory and (directory/'proof-selection.json').is_file(),
            'An explicit selected proof round for the stopped assembly is required')
    selected = workflow.proof_run(directory)
    expected = directory.parent/'assembly' if phase == 'PROOF_CONNECTION_REPAIR' else selected
    ir.need(current == expected and state['proof_result'] == ir.load(selected/'report.json')['status'],
            'Stopped assembly does not match the selected round')
    ir.need(not any(p.exists() for p in (directory/'report.json',directory/'audit-b/machine-acceptance.json',
            directory.parent/'assembly/stage/accepted.json',root/'b2lean',root/'delivery',root/'delivery-input.json')),
            'Do not repeat an accepted assembly or a later delivery stage')
    return directory, selected


def _checks(task):
    for name in task['consumers']:
        yield name, task['verification'] if name == task['step'] else task['alias_verification'][name]


def _local_checks(selected, frozen):
    cp, pp = selected/'inputs/contract.json', selected/'inputs/plan.json'
    config = ir.load(selected/'configuration.json')
    ir.need(config['arm'] == 'yui' and config['contract_sha256'] == ir.digest(cp) == ir.digest(frozen['contract'])
            and config['plan_sha256'] == ir.digest(pp) == ir.digest(frozen['plan']),
            'Only the frozen Yui contract and plan can supply local proofs')
    plan, proofs = audit_b.proof_bundle(cp, pp, selected/'proofs.json')
    report = ir.load(selected/'report.json')
    ir.need(report['contract_sha256'] == config['contract_sha256'] and
            report['plan_digest'] == shared_lemmas.hashed(plan) and report['proofs'] == proofs and
            report['repair_requests'] == {}, 'Unresolved repair or inconsistent local proof bundle')
    checked = set()
    for task in report['jobs']:
        sid = task['step']
        stage = task.get('worker',{}).get('stage',{})
        ir.need(task['status'] == 'LOCAL_PROOFS_CHECKED' and not task.get('repair_request') and
                not stage.get('repair_request') and stage.get('status') != 'REPAIR_REQUESTED',
                'Unfinished proof or repair request: '+sid)
        ir.need(sid in proofs and sid in task['consumers'], 'Missing local job owner')
        if task['model_worker_called']:
            logs = selected/'workers'/sid
            ir.need(stage.get('instruction_arm') == 'yui' and stage.get('step') == sid
                    and stage.get('stage_log_path') == str(logs) and logs.resolve() == logs
                    and record_qualification(stage)['submitted_record_qualified']
                    and ir.load(logs/'result.json') == stage
                    and ir.load(logs/'accepted.json') == {'proof':proofs[sid]},
                    'Unqualified proof submission: '+sid)
        else:
            ir.need(task['source'] == 'VERIFIED_SOURCE_CACHE' or stage.get('status') == 'SAME_CASE_NATIVE_RECHECKED',
                    'Missing local proof provenance: '+sid)
        for name,row in _checks(task):
            ir.need(name in proofs and name not in checked, 'Foreign or duplicate proof check')
            lean = ir.render(cp, plan, {name:proofs[name]}, only=name)
            ir.need(ir.native_succeeded(row) and row['status'] == 'LOCAL-PROOF-CHECKED'
                    and row['scope'] == name and row['contract_sha256'] == config['contract_sha256']
                    and row['lean_sha256'] == hashlib.sha256(lean.encode()).hexdigest()
                    and set(row['axioms']) <= audit_b.AXIOMS, 'Invalid local proof check: '+name)
            checked.add(name)
    ir.need(checked == proofs.keys(), 'Incomplete local proof checks')


@jobs.prior_context
def qualify(previous):
    root = Path(previous).resolve()
    old = ir.load(root/'job.json')
    ir.need(not old.get('resume') and old.get('workflow_protocol') == 'yui-workflow-1',
            'Use an original workflow job, not a chained or custom continuation')
    jobs.validate(old)
    ir.need(Path(old['root']) == root and old['track'] == 'full' and basis.mode(old) == 'unconditional'
            and old['policy'] == 'normal' and old['time_budget_seconds'] is None,
            'Assembly recovery requires an unlimited normal full/unconditional job')
    directory, selected = _stopped(root)
    frozen, data = workflow.bound_source(directory)
    authority = jobs.source_authority(root)
    ir.need({k:v for k,v in authority.items() if v is not None} ==
            {k:v for k,v in frozen['authority'].items() if v is not None} and
            ir.load(basis.problem_inputs(old)/basis.CONTEXT) == frozen['basis_context'],
            'Changed active source or basis')
    global_ref = ir.load(root/'global-selection.json')
    frozen_graph.check_assignment(frozen_graph.read_working(global_ref), data[2], data[1])
    review = Path(frozen['interface_review'])
    paths = ir.load(review.parent/'bindings.json')
    cp, pp = (Path(paths[key]['path']) for key in ('contract','plan'))
    ir.need(ir.digest(cp) == ir.digest(frozen['contract']) and ir.digest(pp) == ir.digest(frozen['plan']),
            'Reviewed interface differs from the selected freeze')
    reviewed = interface_review.verify_receipt(review,cp,pp,ir.digest(authority['graph']))
    interface_types.read(cp,pp,reviewed['types_receipt'])
    history = ir.load(directory/'proof-repair-history.json')
    ir.need(history['rounds'] and history['rounds'][-1] == bind(selected/'report.json'),
            'Selected proof round is not the final retained round')
    verify_bindings(history['rounds'] + history['diagnoses'])
    ir.need(all(Path(ir.load(ref['path'])['proof_run']).resolve() != selected for ref in history['diagnoses']),
            'The selected proof round still has a diagnosis')
    _local_checks(selected, frozen)
    files = {root/name for name in ('job.json','case-result.json','execution-status.json',
                                    'source-selection.json','global-selection.json')}
    files.update(directory/name for name in ('freeze-seal.json','manifest.json','proof-selection.json',
                                            'proof-repair-history.json'))
    files.update(selected/name for name in ('configuration.json','report.json','proofs.json',
                                           'inputs/plan.json','inputs/contract.json'))
    files.update(Path(ref['path']) for ref in [global_ref,*frozen['bindings'],*frozen['frozen_input_bindings']])
    ir.need(all(p.resolve() == p for p in files), 'Unsafe assembly checkpoint path')
    descriptor = dict(version=VERSION,mode=MODE,prior_run=str(root),workflow=str(directory),
                      prior_proof_run=str(selected),source_authority=authority)
    return old, descriptor, [bind(p) for p in sorted(files)]


def validate_descriptor(job):
    old, expected, bindings = qualify(job['resume']['prior_run'])
    ir.need(job['resume'] == expected and not job.get('workflow_protocol')
            and not Path(job['root']).resolve().is_relative_to(old['root'])
            and job['source_authority'] == expected['source_authority'], 'Changed assembly recovery checkpoint')
    for key in ('case','track','formalization','profiles','max_concurrency','policy',
                'target_selection','documents','time_budget_seconds'):
        ir.need(job.get(key) == old.get(key), 'Assembly recovery changed '+key)
    ir.need(all(row in job['authority_bindings'] for row in bindings), 'Missing assembly evidence')


@jobs.prior_context
def prepare(previous):
    old, descriptor, bindings = qualify(previous)
    job = jobs.prepare(old['problem'],track='full',formalization='unconditional',profiles=old['profiles'],
                       max_concurrency=old['max_concurrency'],policy=old['policy'],source=Path(old['root']),
                       resume=descriptor,resume_bindings=bindings)
    validate_descriptor(job)
    return job


def _seed_cache(previous, root, report):
    """Offer only native checks cited by this round. ir.check selects the current key."""
    cache = root/'native-local-checks'
    ir.need(not cache.exists() and not cache.is_symlink(), 'Assembly recovery needs a fresh local cache')
    receipts = {}
    for task in report['jobs']:
        for _,check in _checks(task):
            ref = check.get('reused_native')
            if not ref:
                continue
            native = Path(ref['path'])
            folder = native.parent.parent
            receipt = folder/'receipt.json'
            ir.need(folder.parent == previous/'native-local-checks' and re.fullmatch('[0-9a-f]{64}',folder.name)
                    and native.name == 'native.json' and native.resolve() == native and receipt.resolve() == receipt,
                    'Unsafe prior native check')
            if not receipt.exists() or not native.exists():
                continue
            row = ir.load(receipt)
            ir.need(row == {'identity':folder.name,'native':ref} and bind(native) == ref
                    and ir.load(native)['lean_sha256'] == check['lean_sha256'],
                    'Changed prior native check')
            receipts[folder.name] = row
    # Keep the original immutable reference. Never migrate modules or re-key a check.
    for key,row in receipts.items():
        write(cache/key/'receipt.json',row)


def run(job, budget, progress):
    import full_workflow
    from role_sessions import Sessions
    import run_graph

    root = Path(job['root'])
    checkpoint = job['resume']
    prior = Path(checkpoint['prior_proof_run'])
    directory = root/'nl0-to-lean/0001/workflow'
    progress(job['case'],'ASSEMBLY_RECOVERY',directory=str(directory),prior_proof_run=str(prior))
    original, data = workflow.bound_source(checkpoint['workflow'])
    if data[0].get('source_warnings'):
        import source_qualification
        source_qualification.publish(root,data)
    review = Path(original['interface_review'])
    paths = ir.load(review.parent/'bindings.json')
    frozen = workflow.freeze(**original['authority'],contract=paths['contract']['path'],plan=paths['plan']['path'],
        interface_review=review,interface_binding=original.get('interface_binding'),out=directory,
        max_concurrency=job['max_concurrency'])
    selected = directory/'proof-run'
    run_graph.package(Path(frozen['contract']),Path(frozen['plan']),selected)
    for name in ('report.json','proofs.json'):
        shutil.copyfile(prior/name,selected/name)
        ir.need({'path':str(prior/name),'sha256':ir.digest(selected/name)} in job['authority_bindings'],
                'Changed selected proof artifact')
    workflow.select_proof_run(directory,selected)
    _seed_cache(Path(checkpoint['prior_run']),root,ir.load(selected/'report.json'))
    result = full_workflow.assemble(job['case'],frozen,directory,budget,progress,sessions=Sessions())
    return directory,result
