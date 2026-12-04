"""Global author/reviewer handoff followed by isolated parallel node repair."""
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from copy import deepcopy
import json
from pathlib import Path
import re
import shutil
import threading

import audit_a_campaign as campaign
import audit_reuse
from audit_rejections import RejectedReviews
from clean_stage import ArtifactStage
from controller_common import bind, copy_problem_documents, manifest, write
from execution_health import StageFailure, require_review_execution
from role_sessions import Sessions
import nl0
from graph_repair import Request


def copy_source(source, destination):
    from staging_storage import copy_input
    source,destination=Path(source).resolve(),Path(destination)
    spec=json.loads((source/'spec.json').read_text())
    graph=json.loads((source/'nl0.json').read_text())
    files={}
    def declared(value):
        if isinstance(value,dict):
            if set(value)=={'path','sha256'}:
                key=value['path']
                if key in files and files[key]!=value['sha256']:raise ValueError('Conflicting input binding '+key)
                files[key]=value['sha256']
            else:
                for child in value.values():declared(child)
        elif isinstance(value,list):
            for child in value:declared(child)
    declared(spec);declared(graph)
    for name in ('spec.json','nl0.json'):files[name]=nl0.sha(source/name)
    paths=[]
    for name,digest in files.items():
        path=nl0.local_path(source,name)
        if not path.is_file() or nl0.sha(path)!=digest:raise ValueError('Changed declared proof input '+name)
        paths.append((path,destination/name))
    destination.mkdir(parents=True,exist_ok=False)
    for path,target in paths:
        target.parent.mkdir(parents=True,exist_ok=True)
        copy_input(path,target)


class NodePatch:
    def __init__(self, source, rid, out, *, rejections=None):
        self.source=Path(source);self.rid=rid;self.out=Path(out);self.selected=None;self.attempt=0
        self.rejections=rejections
        self.graph=json.loads((self.source/'nl0.json').read_text())
        self.original=next(r for r in self.graph['inferences'] if r['id']==rid)
        import artifact_protocol as p
        self.schema=p.choice(p.obj({'inference':{'type':'object','additionalProperties':True}}),
            p.obj({'status':p.literal('GLOBAL_REPAIR_REQUIRED'),'explanation':p.TEXT,
                   'locations':p.array(p.STRING,minItems=1)}))

    def __call__(self,value):
        import artifact_protocol as p
        p.validate(value,self.schema)
        if value.get('status')=='GLOBAL_REPAIR_REQUIRED':
            packet=nl0.packet(nl0.validate(self.source/'nl0.json',self.source/'spec.json'),self.rid)
            for pointer in value['locations']:nl0.closure.resolve(packet,pointer)
            self.selected='global'
            return {'scope':'Located global issue only; no mathematical acceptance'}
        row=value['inference']
        if any(row.get(k)!=self.original[k] for k in ('id','inputs','output','definitions')):
            raise ValueError('Public node interface changed; report GLOBAL_REPAIR_REQUIRED instead')
        graph=deepcopy(self.graph)
        graph['inferences']=[deepcopy(row) if r['id']==self.rid else r for r in graph['inferences']]
        self.attempt+=1;case=self.out/'candidates'/str(self.attempt).zfill(4)
        copy_source(self.source,case);write(case/'nl0.json',graph)
        data=nl0.validate(case/'nl0.json',case/'spec.json')
        if self.rejections is not None:
            feedback=self.rejections.check_submission(case,(self.rid,),data=data)
            if not feedback['accepted']:
                raise ValueError(feedback['error'])
        self.selected=case
        return {'scope':'Own R structural validation only; independent local review still required',
                'candidate':self.attempt}


def run(job, budget, audit_budget, progress, author_stage, repair_obligations, *, restored=None, prior=(),initial_issues=None,
        sessions=None, route_graph=False, derived=False):
    root=Path(job['root']);sessions=sessions or Sessions();source=restored;issues=initial_issues;prior=list(prior)
    epochs=(re.match(r'^(?:(?:local|final|merged)-)?(\d{4,})(?:-|$)', path.name)
            for parent in ('nl0','audit-a') for path in (root/parent).glob('*'))
    epoch=max((int(match[1]) for match in epochs if match),default=0)
    from basis import problem_inputs
    rejected=RejectedReviews(prior)
    review_index=None

    def global_feedback(source, directory):
        feedback=repair_obligations(source,directory)
        if not feedback['issues']:
            raise StageFailure('REVIEW_INCOMPLETE','Global review has no complete located repair findings',
                               evidence=directory/'global-acceptance.json')
        return feedback

    def review_packets(source, data, plan, global_gate, label, rids):
        stop=threading.Event();outcomes={}

        def local(rid, history):
            own=source;own_data=data;revision=0
            while not stop.is_set():
                previous=rejected.match(own,rid,data=own_data)
                if not previous and not revision and 'packet:'+rid in plan['inherited']:
                    return {'case':own,'campaign':None,'rid':rid}
                revision+=1
                if previous:
                    path=Path(previous['review']['path']);directory=path.parents[2]
                    review=nl0.load(path)
                else:
                    directory=root/'audit-a'/f'local-{label}-{rid}-{revision:04d}'
                    prepared=campaign.prepare_packet(own,directory,rid,data=own_data,
                        review_index=review_index,global_gate=global_gate)
                    if 'packet:'+rid in prepared['inherited']:
                        return {'case':own,'campaign':directory,'rid':rid}
                    campaign.run(directory,budget=budget,audit_budget=audit_budget,only=rid,sessions=sessions)
                    stage=directory/rid/'stage';result=json.loads((stage/'result.json').read_text())
                    try:require_review_execution(result,stage/'result.json',phase='audit-a-local')
                    except StageFailure as error:
                        if result['status']!='BLOCKED' or not error.result.get('record_context_qualified'):raise
                    review=json.loads((stage/'accepted.json').read_text())
                    if result['status']=='ACCEPTED' and review.get('verdict')=='PASS' and audit_reuse.all_pass(review):
                        return {'case':own,'campaign':directory,'rid':rid}
                    rejected.record(directory,own,rid,data=own_data)
                    history.append(directory)
                if stop.is_set():return None
                author=root/'nl0'/f'local-{label}-{rid}-{revision:04d}'
                inputs=author/'inputs';inputs.mkdir(parents=True)
                copy_problem_documents(root/'inputs',inputs)
                write(inputs/'packet.json',nl0.packet(own_data,rid))
                write(inputs/'findings.json',review);manifest(inputs)
                validator=NodePatch(own,rid,author,rejections=rejected)
                prompt=('Repair only the supplied R proof under its unchanged public input/output and definitions. '
                    'Return {inference:<complete repaired own R>}. Read packet.json and findings.json. '
                    'If shared definitions, assumptions, public input/output or graph edges must change, submit '
                    '{status:GLOBAL_REPAIR_REQUIRED, explanation:<located need>, locations:[<packet pointers>]}. '
                    'Do not invent premises, edit another node or self-certify a proof. The same reviewer will assess your revision.')
                candidate=ArtifactStage(author/'stage',prompt,phase='nl0-local-repair',inputs=inputs/'inputs.json',
                    validator=validator,budget=audit_budget,library=False)
                with sessions.use('nl0-author:'+rid):candidate.execute()
                require_review_execution(json.loads((author/'stage/result.json').read_text()),author/'stage/result.json',phase='nl0-local-repair')
                if validator.selected=='global':
                    diagnosis={key:review[key] for key in ('notes','findings') if key in review}
                    return {'global':nl0.load(author/'stage/accepted.json'),'rid':rid,
                            'campaign':directory,'audit_diagnosis':diagnosis}
                own=validator.selected
                if own is None:raise StageFailure('LOCAL_REPAIR_INCOMPLETE','No selected own-node patch')
                own_data=nl0.validate(own/'nl0.json',own/'spec.json')
            return None

        def run_local(rid):
            history=[]
            try:return local(rid,history),history
            except BaseException:
                stop.set()
                raise

        audit_budget.configure(len(rids))
        progress(job['case'],'AUDIT_A_LOCAL',workers=audit_budget.configuration['effective'])
        if rids:
            with ThreadPoolExecutor(max_workers=audit_budget.configuration['effective']) as pool:
                pending={rid:pool.submit(copy_context().run,run_local,rid) for rid in sorted(rids)}
                for rid,future in pending.items():
                    outcomes[rid],history=future.result()
                    prior.extend(history)
        return outcomes

    def merge_outcomes(source, merged, outcomes):
        copy_source(source,merged)
        graph=json.loads((source/'nl0.json').read_text());reviewed=[]
        for rid,value in outcomes.items():
            if value and 'case' in value:
                patch=next(r for r in json.loads((value['case']/'nl0.json').read_text())['inferences'] if r['id']==rid)
                graph['inferences']=[patch if r['id']==rid else r for r in graph['inferences']]
                if value['campaign'] is not None:reviewed.append(value['campaign'])
        write(merged/'nl0.json',graph);merged_data=nl0.validate(merged/'nl0.json',merged/'spec.json')
        prior.extend(reviewed)
        review_index.extend(prior,optional=False)
        review_index.extend_current(reviewed)
        global_issues=[v for v in outcomes.values() if v and 'global' in v]
        feedback=None
        if global_issues:
            indices={row['id']:index for index,row in enumerate(graph['inferences'])}
            located=[]
            for outcome in global_issues:
                rid=outcome['rid']
                current=json.dumps(outcome['audit_diagnosis'],ensure_ascii=False)
                note=rid+': '+outcome['global']['explanation']+'\nCurrent independent Audit A diagnosis: '+current
                located.append({'id':f'ISSUE{len(located)+1:03d}','criterion':'structure',
                    'location':f'/graph/inferences/{indices[rid]}','note':note})
            feedback={'version':'yui-repair-obligations-1','baseline_input':'baseline.json',
                'baseline_content_sha256':__import__('author_check').digest({'spec':nl0.load(merged/'spec.json'),'graph':graph}),
                'issues':located}
        return merged_data,feedback

    while True:
        epoch+=1
        author_number=len(prior)
        # A restored global role uses the saved accepted draft and actual local
        # findings; it does not restart the original proof from an empty prompt.
        while True:
            if issues and route_graph:
                from frozen_graph import issue_owner
                if derived or any(issue_owner(item)=='global' for item in issues['issues']):
                    raise Request(issues,baseline=source,evidence=[Path(d)/'campaign.json' for d in prior],prior=prior)
            if source is None or issues is not None:
                author_number+=1
                directory=root/'nl0'/f'{epoch:04d}-{author_number:04d}'
                with sessions.use('nl0-author'):
                    try:
                        source=author_stage(job,directory,budget,baseline=source,obligations=issues,
                                            check_handoff=rejected.check_submission)
                    except Request as request:
                        request.prior=list(prior)
                        raise
                issues=None
            previous=rejected.match(source,'global')
            if previous:
                issues=global_feedback(source,Path(previous['review']['path']).parent)
                continue
            global_dir=root/'audit-a'/f'{epoch:04d}-{len(prior)+1:04d}'
            problem=problem_inputs(job)
            if review_index is None:
                foundations=sorted(p.parent for p in (root/'audit-a-foundations').glob('*/campaign.json'))
                review_index=audit_reuse.ReviewIndex(nl0.load(source/'spec.json')['case_id'],foundations)
                review_index.extend(prior,optional=False)
            global_plan=campaign.prepare(source,problem,global_dir,review_index=review_index)
            progress(job['case'],'AUDIT_A_GLOBAL',directory=str(global_dir))
            campaign.run(global_dir,budget=budget,audit_budget=audit_budget,only='global',sessions=sessions)
            gate=campaign.global_acceptance(global_dir)
            if gate['accepted']:break
            rejected.record(global_dir,source,'global')
            issues=global_feedback(source,global_dir);prior.append(global_dir)
            review_index.extend((global_dir,),optional=False)
        sessions.close(['nl0-author','audit-a-global'],'GLOBAL_REVIEW_PASSED',[global_dir/'global-acceptance.json'])
        prior.append(global_dir)
        review_index.extend_current((global_dir,))
        global_gate=bind(global_dir/'global-acceptance.json')
        data=nl0.validate(source/'nl0.json',source/'spec.json')

        outcomes=review_packets(source,data,global_plan,global_gate,f'{epoch:04d}',data[4])
        merged=root/'nl0'/f'merged-{epoch:04d}'
        merged_data,issues=merge_outcomes(source,merged,outcomes)
        if issues:
            source=merged
            continue
        previous=rejected.match(merged,'global',data=merged_data)
        if previous:
            source=merged
            issues=global_feedback(merged,Path(previous['review']['path']).parent)
            continue
        if any(rejected.match(merged,rid,data=merged_data) for rid in merged_data[4]):
            source=merged
            continue

        final=root/'audit-a'/f'final-{epoch:04d}'
        final_plan=campaign.prepare(merged,problem,final,review_index=review_index)
        campaign.run(final,budget=budget,audit_budget=audit_budget,only='global',sessions=sessions)
        gate=campaign.global_acceptance(final)
        prior.append(final)
        if not gate['accepted']:
            rejected.record(final,merged,'global',data=merged_data)
            source=merged
            issues=global_feedback(merged,final)
            review_index.extend((final,),optional=False)
            continue
        review_index.extend_current((final,))

        missing=[rid for rid in merged_data[4] if 'packet:'+rid not in final_plan['inherited']]
        supplement=review_packets(merged,merged_data,final_plan,bind(final/'global-acceptance.json'),
                                  f'{epoch:04d}-final',missing) if missing else {}
        if any('global' in value or value['case']!=merged for value in supplement.values()):
            source=root/'nl0'/f'merged-{epoch:04d}-final'
            _,issues=merge_outcomes(merged,source,supplement)
            continue
        accepted=campaign.collect(final,None,reviewed_packets={rid:value['campaign'] for rid,value in supplement.items()})
        if not (accepted['full_acceptance'] or accepted.get('conditional_acceptance')):
            raise StageFailure('INVALID_AUDIT_MERGE','Complete passing reviews did not assemble into usable Audit A evidence',
                               evidence=final/'inspection.json')
        current_rids=set(merged_data[4])
        obsolete={role for role in sessions.roles if role.startswith(('audit-a:','nl0-author:'))
            and role.split(':',1)[1] not in current_rids}
        sessions.close_all('LOCAL_REVIEWS_PASSED',[final/'inspection.json'],superseded=obsolete)
        return {'graph':str(merged/'nl0.json'),'spec':str(merged/'spec.json'),'audit_a':str(merged/'audit-a.json')}
