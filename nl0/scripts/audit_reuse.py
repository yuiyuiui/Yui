"""Conservative, evidence-bound Audit A item inheritance. Never synthesize PASS."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from pathlib import Path
import shutil
import os
import tempfile
import background

from execution_health import qualification, record_qualification
from execution_state import atomic
from collections import defaultdict

VERSION='yui-review-reuse-1'
LEGACY_SCOPED_VERSION='yui-review-reuse-2'
SCOPED_VERSION='yui-review-reuse-3'
SCOPED_VERSIONS={LEGACY_SCOPED_VERSION,SCOPED_VERSION}
SCOPED_ITEMS={'source','definition','target'}
SEMANTIC_RULES=('nl0/references/nl0-format.md','nl0/references/self-containment.md',
                'nl0/references/audit-a.md','nl0/references/external-theorems.md','nl0/references/logical-rules.md',
                'nl0/references/background-notes.md')


class EvidenceIndexError(ValueError):
    """Intact source evidence is associated with the wrong cached key."""


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def load(path):return json.loads(Path(path).read_text())
def hashed(value):return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def publish_evidence(source,target,digest):
    """Publish a complete immutable file once, including concurrent readers."""
    descriptor,raw=tempfile.mkstemp(prefix='.evidence-',dir=target.parent)
    os.close(descriptor);temporary=Path(raw)
    try:
        shutil.copyfile(source,temporary)
        if sha(temporary)!=digest:raise ValueError('Original evidence changed during transport')
        try:os.link(temporary,target)
        except FileExistsError:pass
        if target.is_symlink() or sha(target)!=digest:raise ValueError('Cached evidence was changed')
    finally:temporary.unlink(missing_ok=True)


def rules():
    core=Path(__file__).resolve().parents[2]
    return {name:sha(core/name) for name in SEMANTIC_RULES}


def data_from_files(graph_path,spec_path):
    """Reconstruct a review view from hashed bytes; caller validates live sources."""
    graph=load(graph_path);spec=load(spec_path)
    props={p['id']:p for p in graph['propositions']};steps={r['id']:r for r in graph['inferences']}
    defs={d['id']:d for d in spec['definitions']}
    def closure(ids):
        result=set();active=set()
        def visit(key):
            if key in active:raise ValueError('Cyclic definition context')
            if key in result:return
            active.add(key)
            for dep in defs[key]['depends_on']:visit(dep)
            active.remove(key);result.add(key)
        for key in ids:visit(key)
        return result
    return ({'graph_sha256':sha(graph_path),'spec_sha256':sha(spec_path)},graph,spec,props,steps,defs,closure,None)


def review_dependencies(data, scope, *, follow_guards=True):
    """Find the declarations needed to interpret one global judgment."""
    _,_,spec,props,_,defs,closure,_=data
    kind,_,key=scope.partition(':')
    ports=({'P',*[h['id'] for h in spec['hypotheses']]} if kind=='target' else
           {key} if kind=='source' else set())
    pending=closure([key] if kind=='definition' else (d for p in ports for d in props[p]['definitions']))
    definitions=set()
    while pending:
        definitions.update(pending)
        guards={p for d in pending for p in defs[d]['requires']}-ports
        ports.update(guards)
        if not follow_guards:
            break
        pending=closure(d for p in guards for d in props[p]['definitions'])-definitions
    return ports,definitions


def context(data,scope,*,semantic_rules=None,structure_policy='whole_graph',review_scope='legacy',
            scoped_version=SCOPED_VERSION):
    import nl0
    _,graph,spec,props,steps,defs,closure,_=data
    common={'version':VERSION,'semantic_rules':rules() if semantic_rules is None else semantic_rules,
            'approved_task':{k:spec[k] for k in ['case_id','full_target','conclusion','parameters','hypotheses','logic','pins']}}
    active=[r['sha256'] for r in spec.get('inputs',[]) if Path(r['path']).name=='proof-context.json']
    if active:common['active_proof_context']=active
    kind,_,key=scope.partition(':')
    if review_scope=='standalone' and scoped_version==SCOPED_VERSION:
        ports,definitions=review_dependencies(data,scope)
        propositions=deepcopy({p:props[p] for p in sorted(ports)})
        for proposition in propositions.values():
            proposition.get('usage',{}).pop('inferences',None)
        return {**common,'version':scoped_version,'frozen_inputs':spec['inputs'],
                'propositions':propositions,'definitions':[defs[d] for d in sorted(definitions)]}
    if kind=='packet':
        packet=deepcopy(nl0.packet(data,key))
        # Only these known envelope fields are excluded. Other hashes, guards,
        # types, complete prose/scopes, source contracts and pins remain.
        for field in ['graph_sha256','spec_sha256','packet_sha256']:packet.pop(field)
        common['packet']=packet
        common['source_contracts']={p:props[p]['source'] for p in steps[key]['inputs'] if props[p]['kind'] in {'external','mathlib'}}
    elif kind=='definition':
        common['definitions']=[defs[d] for d in sorted(closure([key]))]
        common['guards']={p:props[p] for d in closure([key]) for p in defs[d]['requires']}
    elif kind=='source':
        common['source']=props[key]
        common['definitions']=[defs[d] for d in sorted(closure(props[key]['definitions']))]
        # Source fidelity has no consumer-body dependency under A7. Actual
        # application and proof changes invalidate their packet contexts.
    elif kind=='target':
        common['target']=props['P']
        common['definitions']=[defs[d] for d in sorted(closure(props['P']['definitions']))]
    elif kind=='structure':
        common['graph']={k:v for k,v in graph.items() if k!='spec_sha256'}
        if structure_policy=='public_graph':
            common['graph']['inferences']=[{k:r[k] for k in ('id','inputs','output','definitions')} for r in graph['inferences']]
        elif structure_policy!='whole_graph':raise ValueError('Unknown global structure scope')
        common['definitions']=spec['definitions']
    else:raise ValueError('Unknown review scope '+scope)
    common=deepcopy(common)
    if review_scope=='standalone':
        # Previously issued scoped receipts keep their original hash computation.
        common['version']=scoped_version
        common['frozen_inputs']=spec['inputs']
        if kind=='target':
            ids=[*props['P']['definitions'],*(d for h in spec['hypotheses'] for d in props[h['id']]['definitions'])]
            common['definitions']=[defs[d] for d in sorted(closure(ids))]
            common['hypothesis_ports']=deepcopy({h['id']:props[h['id']] for h in spec['hypotheses']})
        common['guards']=deepcopy({p:props[p] for d in common['definitions'] for p in d['requires']})
        for field in ('source','target'):
            if field in common:
                common[field].get('usage',{}).pop('inferences',None)
        for item in [*common['guards'].values(),*common.get('hypothesis_ports',{}).values()]:
            item.get('usage',{}).pop('inferences',None)
    elif review_scope=='contextual':
        common['version']=scoped_version
        # A source statement can rely on an undeclared definition or bridge.
        # Qualify the exact context until that support has an explicit scope.
        common['reviewed_graph']=data[0]['graph_sha256']
        common['reviewed_spec']=data[0]['spec_sha256']
    elif review_scope!='legacy':
        raise ValueError('Unknown review inheritance scope')
    return common


def reviewed_scope(data, scope, row, selection):
    """Use the limited footprint only for judgments that cite that footprint."""
    kind,_,key=scope.partition(':')
    version=selection.get('context_policy')
    if version not in SCOPED_VERSIONS or kind not in SCOPED_ITEMS:
        return 'legacy'
    early=selection.get('foundation_only',False)
    if not early and (version==LEGACY_SCOPED_VERSION or kind=='source'):
        return 'contextual' if kind=='source' else 'legacy'
    _,graph,spec,props,*_=data
    ids,ds=review_dependencies(data,scope,follow_guards=version==SCOPED_VERSION)
    fallback=None if early else 'contextual'
    prop_indices={str(i) for i,p in enumerate(graph['propositions']) if p['id'] in ids}
    def_indices={str(i) for i,d in enumerate(spec['definitions']) if d['id'] in ds}
    documents={Path(r['path']).name for r in spec['inputs']}
    if kind=='source':
        documents.update('source-'+r['sha256']+'.txt' for r in props[key]['source']['evidence'])
        if props[key]['kind']=='mathlib':
            documents.add(props[key]['source']['source_path'])
    for check in [row,*row.get('citation_checks',{}).values()]:
        for location in check.get('locations',[]):
            doc,sep,pointer=location.partition('#')
            name=doc.partition(':')[0]
            fields=pointer.strip('/').split('/')
            if name=='nl0.json':
                if (not sep or len(fields)<2 or fields[0]!='propositions'
                        or fields[1] not in prop_indices or fields[2:3]==['usage']):
                    return fallback
            elif name=='spec.json':
                if (not sep or (fields[0]=='definitions' and
                               (len(fields)<2 or fields[1] not in def_indices))):
                    return fallback
            elif name in {'external-source-evidence.json','signature-evidence.json'}:
                if kind!='source' or not sep or fields[0]!=key:
                    return fallback
            elif name not in documents:
                return fallback
    return 'standalone'


def all_pass(row, *, allowed=('PASS',)):
    if isinstance(row,dict):
        if 'verdict' in row and row['verdict'] not in allowed:return False
        return all(all_pass(v,allowed=allowed) for v in row.values())
    if isinstance(row,list):return all(all_pass(v,allowed=allowed) for v in row)
    return True


CACHE_ERRORS=(OSError,ValueError,KeyError,TypeError,IndexError,AttributeError)


class ReviewIndex:
    """Verify explicit history once, then look up the actual receiving scope."""

    def __init__(self, case_id, campaigns=()):
        self.case_id = case_id
        self.rules = rules()
        self.campaigns = set()
        self.current_campaigns = set()
        self.sources = {}
        self.items = defaultdict(list)
        self.objections = defaultdict(list)
        self.unavailable = set()
        self.cold = False
        self.diagnostics = {}
        self.extend(campaigns)

    def extend(self, campaigns, *, optional=True):
        for directory in campaigns:
            campaign = Path(directory).resolve()
            if campaign in self.campaigns:
                if not optional and campaign in self.diagnostics:
                    raise ValueError('Damaged bound review history: '+str(self.diagnostics[campaign]))
                continue
            try:
                self.add(campaign,optional=optional)
            except CACHE_ERRORS as error:
                if not optional:raise
                self.disable(campaign,None,error)
            self.campaigns.add(campaign)

    def extend_current(self, campaigns):
        """Index completed, explicitly reviewed assignments in this controller."""
        paths=[Path(directory).resolve() for directory in campaigns]
        self.extend(paths,optional=False)
        self.current_campaigns.update(str(path) for path in paths)

    def disable(self,campaign,scopes,error):
        if scopes is None:self.cold=True
        else:self.unavailable.update(scopes)
        self.diagnostics.setdefault(campaign,[]).append({
            'campaign':str(campaign),'scopes':sorted(scopes) if scopes is not None else None,
            'error':type(error).__name__+': '+str(error)})

    def add(self, campaign, *, optional):
        import nl0
        plan=load(campaign/'campaign.json')
        graph, spec = plan['graph'], plan['spec']
        key = (graph['path'], graph['sha256'], spec['path'], spec['sha256'], plan.get('foundation_only',False))
        if key not in self.sources:
            for ref in (graph, spec):
                if sha(ref['path']) != ref['sha256']:
                    raise ValueError('Previous audit source changed')
            self.sources[key] = nl0.validate(graph['path'], spec['path'],global_only=key[-1])
        old = self.sources[key]
        if old[2]['case_id'] != self.case_id:
            raise ValueError('Review reuse cannot cross case identities')
        for job in plan['jobs']:
            rid=job['id']
            if rid not in (('global',) if job['library'] else old[4]):
                raise ValueError('Invalid historical review assignment: '+str(rid))
            directory=campaign/rid;stage=directory/'stage'
            raw_file=stage/'accepted.json';result_file=stage/'result.json'
            if not raw_file.exists() and not result_file.exists():continue
            scopes=None
            try:
                manifest=load(stage/'execution-manifest.json')
                saved_rules=manifest['rule_documents']
                if {k:saved_rules[k] for k in SEMANTIC_RULES}!=self.rules:continue
                selection,packet,scopes=self.assignment(old,directory,job,manifest['task_documents'])
                result=load(result_file)
                if not record_qualification(result,allow_blocked=not job['library'])['submitted_record_qualified']:
                    continue
                if load(stage/'exposure-audit.json')!=result['exposure']:
                    raise ValueError('Previous review exposure record changed')
                raw_bytes=raw_file.read_bytes();raw=json.loads(raw_bytes)
                self.add_review(plan,old,directory,job,selection,packet,result,raw,
                                hashlib.sha256(raw_bytes).hexdigest())
            except CACHE_ERRORS as error:
                if not optional:raise
                self.disable(campaign,scopes,error)

    @staticmethod
    def assignment(old,directory,job,documents):
        import nl0
        if not job['library']:
            path=directory/'packet.json';packet=load(path)
            if documents.get(path.name)!=sha(path) or packet!=nl0.packet(old,job['id']):
                raise ValueError('Previous packet review saw a different input')
            return {},packet,{'packet:'+job['id']}
        for name,key in [('nl0.json','graph_sha256'),('spec.json','spec_sha256')]:
            if documents.get(name)!=old[0][key] or sha(directory/name)!=old[0][key]:
                raise ValueError('Previous global review did not see the bound source')
        selected=directory/'review-selection.json'
        scopes={'target','structure',*('definition:'+key for key in old[5]),
                *('source:'+key for key,p in old[3].items() if p['kind'] in {'external','mathlib'})}
        if selected.name in documents or selected.exists():
            if documents.get(selected.name)!=sha(selected):
                raise ValueError('Previous review assignment changed')
            selection=load(selected)
            required=selection['required_scopes']
            if not isinstance(required,list) or not set(required)<=scopes:
                raise ValueError('Unknown scope in previous review assignment')
            return selection,None,set(required)
        return {},None,scopes

    def add_review(self,plan,old,directory,job,selection,packet,result,raw,digest):
        from audit_a_campaign import blocking_finding, validate_review, validate_finding
        from source_qualification import source_only_finding

        base=Path(plan['case'])
        incomplete=result['status']=='BLOCKED'
        if incomplete:
            if raw['status']!='REVIEW_BLOCKED_INCOMPLETE' or not raw['findings']:
                raise ValueError('Invalid earlier incomplete packet review')
            for finding in raw['findings']:validate_finding(finding,directory,packet)
        else:
            validate_review(raw,directory,job['library'])
        blocked=incomplete or any(blocking_finding(f) and (
            not job['library'] or not source_only_finding(f,old,base)) for f in raw['findings'])
        if job['library']:
            items=[(scope,'/'+field,raw[field]) for scope,field in
                   [('target','target_review'),('structure','structure_review')] if field in raw]
            for group,kind in [('definition_reviews','definition'),('source_reviews','source')]:
                items.extend((kind+':'+key,'/'+group+'/'+key,row) for key,row in raw[group].items())
        else:
            items=[('packet:'+job['id'],'',raw)]
        for scope,selector,row in items:
            scoped=scope.partition(':')[0] in SCOPED_ITEMS
            current_selection=selection.get('context_policy')==SCOPED_VERSION
            review_scope=reviewed_scope(old,scope,row,selection) if current_selection else 'legacy'
            context_bound=review_scope is not None and (not scoped or current_selection)
            has_objection=not all_pass(row)
            passing=row.get('verdict')=='PASS' and not has_objection
            policy='public_graph' if scope=='structure' else 'whole_graph'
            record={'scope':scope,'selector':selector,'row':deepcopy(row),
                'campaign':str(directory.parent),'directory':str(directory),
                'graph':plan['graph'],'spec':plan['spec'],'measurement':qualification(result),
                'raw_sha256':digest}
            def key_for(mode):
                original=context(old,scope,structure_policy=policy,semantic_rules=self.rules,review_scope=mode)
                return (scope,mode,hashed(original)),original
            if has_objection:
                mode=review_scope if context_bound else 'contextual'
                key,original=key_for(mode)
                self.objections[key].append((original,record))
            if blocked or not context_bound or (plan.get('foundation_only') and not passing):
                continue
            if not (passing or scope.startswith('source:') and row.get('verdict')=='UNVERIFIED'):
                continue
            key,original=key_for(review_scope)
            hit={**record,'context_sha256':key[2],'structure_policy':policy,'review_scope':review_scope}
            self.items[key].append((original,hit,base,passing))

    def select(self, data, scopes=None, *, objections=None):
        if data[2]['case_id'] != self.case_id:
            raise ValueError('Review reuse cannot cross case identities')
        hits = {}
        if scopes is None:
            scopes = dict.fromkeys(scope for scope, _, _ in self.items)
        for scope in scopes:
            choices=('standalone','contextual') if scope.partition(':')[0] in SCOPED_ITEMS else ('legacy',)
            adverse=[];fresh=[]
            warm=not self.cold and scope not in self.unavailable
            for review_scope in choices:
                policy='public_graph' if scope=='structure' else 'whole_graph'
                try:
                    current=context(data,scope,structure_policy=policy,semantic_rules=self.rules,review_scope=review_scope)
                except (KeyError,ValueError):
                    continue
                key=(scope,review_scope,hashed(current))
                adverse.extend(hit for old,hit in self.objections.get(key,()) if old==current)
                for old, hit, base, passing in self.items.get(key, ()):
                    if old!=current:continue
                    if passing and hit['campaign'] in self.current_campaigns:
                        fresh.append({**hit,'conditional_source':False})
                    if (warm and scope not in hits
                            and (passing or conditional_source(data,scope,hit['row'],base))):
                        hits[scope]={**hit,'conditional_source':not passing}
                        if not self.current_campaigns:break
            resolved=next((hit for hit in fresh if self.addressed_objections(hit,adverse)),None)
            if resolved:
                hits[scope]=resolved
                continue
            if not adverse:continue
            hit=hits.get(scope)
            if hit and hit['conditional_source']:
                # The existing conditional warning already discloses uncertainty.
                adverse=[row for row in adverse if not all_pass(row['row'],allowed=('PASS','UNVERIFIED'))]
            if adverse:
                hits.pop(scope,None)
                if objections is not None:
                    objections[scope]=sorted(adverse,key=lambda row:(row['raw_sha256'],row['selector']))
        return hits

    @staticmethod
    def addressed_objections(hit,adverse):
        """The current independent review can supersede objections it was given."""
        if not adverse:return True
        directory=Path(hit['directory']);path=directory/'review-objections.json'
        document=load(directory/'stage/execution-manifest.json')['task_documents'].get(path.name)
        if document is None and not path.exists():return False
        if document!=sha(path):raise ValueError('Current Audit A objection input changed')
        addressed={(row['receipt_sha256'],row['selector']) for row in load(path).get(hit['scope'],[])}
        return all((row['raw_sha256'],row['selector']) in addressed for row in adverse)


def select(data, campaigns):
    """Explicit prior campaigns only; no cross-case or implicit warm cache."""
    return ReviewIndex(data[2]['case_id'], campaigns).select(data)


def conditional_source(data,scope,row,base):
    """Preserve an actual qualified source warning without promoting it to PASS."""
    if not scope.startswith('source:') or row.get('verdict')!='UNVERIFIED':return False
    import source_qualification
    key=scope.split(':',1)[1]
    if data[3][key]['kind']!='external' or not source_qualification.deferred(key,data[3][key]['source'],base):return False
    unresolved=[{'review':key,'verdict':'UNVERIFIED'}]
    for name,item in row.get('citation_checks',{}).items():
        if item.get('verdict')!='PASS':unresolved.append({'review':key+'.citation_checks.'+name,'verdict':item.get('verdict')})
    return source_qualification.classify(unresolved,{key:data[3][key]},base)[0]


def materialize(hit,case):
    """Copy bounded original evidence once by content hash, keeping it portable."""
    case=Path(case).resolve();folder=case/'review-evidence/reuse';folder.mkdir(parents=True,exist_ok=True)
    directory=Path(hit['directory']);previous={}
    files={'graph':Path(hit['graph']['path']),'spec':Path(hit['spec']['path']),
           **{name:directory/'stage'/filename for name,filename in [('raw','accepted.json'),('result','result.json'),
               ('manifest','execution-manifest.json'),('exposure','exposure-audit.json')]}}
    if hit['scope'].startswith('packet:'):files['packet']=directory/'packet.json'
    review_scope=hit.get('review_scope','legacy')
    if review_scope!='legacy':files['selection']=directory/'review-selection.json'
    background_sources={}
    notes=background.available(hit['row'].get('background_notes'),load(files['packet']),directory/'stage') if 'packet' in files else []
    for note in notes:
        for ev in note.get('source',{}).get('evidence',[]):
            source=directory/'stage'/ev['path']
            if ev['path'] in background_sources:
                continue
            key='background_'+str(len(background_sources))
            files[key]=source;background_sources[ev['path']]=key
    if hit['scope'].startswith('packet:') and (directory/'stage/tools.jsonl').is_file():
        files['tools']=directory/'stage/tools.jsonl'
    for name,path in files.items():
        digest=sha(path)
        expected=hit[name]['sha256'] if name in {'graph','spec'} else hit.get('raw_sha256') if name=='raw' else None
        if expected is not None and expected!=digest:raise ValueError('Indexed audit evidence changed: '+str(path))
        target=folder/(digest+'-'+path.name)
        publish_evidence(path,target,digest)
        previous[name]={'path':str(target.relative_to(case)),'sha256':digest}
    record={'version':VERSION,'scope':hit['scope'],'selector':hit['selector'],
            'previous':previous,'context_sha256':hit['context_sha256'],'previous_campaign':hit['campaign'],
            'qualification':hit['measurement'],
            'structure_policy':hit.get('structure_policy','whole_graph'),
            'conditional_source':hit.get('conditional_source',False),
            'background_sources':background_sources,
            'cost_policy':'Warm inherited judgment; original result retains actual usage. No cold benchmark or parent campaign acceptance is inferred.'}
    if review_scope!='legacy':
        record.update(version=SCOPED_VERSION,review_scope=review_scope)
    path=folder/(hashed(record)+'.json');atomic(path,record)
    return {'path':str(path.relative_to(case)),'sha256':sha(path)}


def read_binding(case,binding,*,strict_background=False):
    case=Path(case).resolve()
    def checked(row):
        path=(case/row['path']).resolve()
        if not path.is_relative_to(case) or not path.is_file() or sha(path)!=row['sha256']:
            raise ValueError('Stale or escaping inherited review evidence')
        return path
    record=load(checked(binding))
    if record['version'] not in {VERSION,*SCOPED_VERSIONS}:raise ValueError('Unsupported review inheritance')
    paths={}
    for key,row in record['previous'].items():
        try:
            paths[key]=checked(row)
        except (OSError,ValueError):
            if not key.startswith('background_') or strict_background:
                raise
    if 'index_repair' in record:
        original=load(checked(record['index_repair']['original']))
        fields=set(record)-{'background_sources','index_repair'}
        if fields!=set(original)-{'background_sources','index_repair'} or any(record[k]!=original[k] for k in fields):
            raise ValueError('An index repair changed non-index review evidence')
    return record,paths


def raw_from_binding(case,binding):
    record,paths=read_binding(case,binding)
    raw=load(paths['raw'])
    for part in record['selector'].split('/')[1:]:raw=raw[part]
    return raw


def validate(case,binding,data,scope,entry=None,*,strict_background=False):
    import nl0
    record,paths=read_binding(case,binding,strict_background=strict_background)
    if record['scope']!=scope:raise ValueError('Inherited review scope changed')
    kind,_,key=scope.partition(':')
    selector={'packet':'','target':'/target_review','structure':'/structure_review',
              'definition':'/definition_reviews/'+key,'source':'/source_reviews/'+key}[kind]
    if record['selector']!=selector:raise ValueError('Inherited review selector differs from its scope')
    old=data_from_files(paths['graph'],paths['spec'])
    policy=record.get('structure_policy','whole_graph')
    version=record['version']
    review_scope=record['review_scope'] if version in SCOPED_VERSIONS else 'legacy'
    raw=raw_from_binding(case,binding)
    if review_scope!='legacy':
        selection=load(paths['selection'])
        manifest=load(paths['manifest'])
        if (manifest['task_documents'].get('review-selection.json')!=sha(paths['selection'])
                or selection.get('context_policy')!=version
                or scope not in selection['required_scopes']
                or reviewed_scope(old,scope,raw,selection)!=review_scope):
            raise ValueError('Inherited review did not assess its claimed context')
    archive=Path(case)/'review-evidence/execution'
    semantic_rules=({key:sha(archive/'rules'/Path(key).name) for key in SEMANTIC_RULES}
                    if archive.is_dir() else rules())
    old_context=context(old,scope,structure_policy=policy,semantic_rules=semantic_rules,review_scope=review_scope,
                        scoped_version=version)
    new_context=context(data,scope,structure_policy=policy,semantic_rules=semantic_rules,review_scope=review_scope,
                        scoped_version=version)
    if old_context!=new_context or hashed(new_context)!=record['context_sha256']:
        raise ValueError('Inherited review mathematical context changed')
    result=load(paths['result']);manifest=load(paths['manifest']);exposure=load(paths['exposure'])
    archived=(archive/record['previous']['result']['sha256'],paths['result']) if archive.is_dir() else None
    if result.get('status')!='ACCEPTED' or not record_qualification(result,archived=archived)['submitted_record_qualified'] or exposure!=result['exposure']:
        raise ValueError('Inherited review execution is unqualified')
    if {k:manifest.get('rule_documents',{}).get(k) for k in SEMANTIC_RULES}!=semantic_rules:
        raise ValueError('Inherited review semantic rules changed')
    if scope.startswith('packet:'):
        packet=load(paths['packet']);rid=scope.split(':')[1]
        if packet!=nl0.packet(old,rid) or manifest['task_documents'].get('packet.json')!=sha(paths['packet']):
            raise ValueError('Inherited packet does not match actual reviewed input')
        previous_packet=packet['packet_sha256']
    else:
        if (manifest['task_documents'].get('nl0.json')!=sha(paths['graph']) or
                manifest['task_documents'].get('spec.json')!=sha(paths['spec'])):
            raise ValueError('Inherited source does not match actual review inputs')
        previous_packet=None
    if not (all_pass(raw) and raw.get('verdict')=='PASS'):
        if not record.get('conditional_source') or not conditional_source(data,scope,raw,Path(case)):
            raise ValueError('Only passing items or exact qualified source warnings can be inherited')
    if entry is not None:match_judgment(entry,raw)
    advisory=raw.get('background_notes')
    notes=[]
    if scope.startswith('packet:') and isinstance(advisory,list):
        for note in advisory:
            if not isinstance(note,dict):
                continue
            note=deepcopy(note)
            sources=note.get('source')
            refs=sources.get('evidence',[]) if isinstance(sources,dict) else []
            if not isinstance(refs,list):
                continue
            for ev in refs:
                previous=record.get('background_sources',{}).get(ev.get('path')) if isinstance(ev,dict) else None
                if previous not in paths or record['previous'][previous]['sha256']!=ev['sha256']:
                    if strict_background:
                        raise EvidenceIndexError('Inherited background index does not match the original evidence hash')
                    break
                ev.update(record['previous'][previous])
            else:
                notes.append(note)
        notes=background.available(notes,nl0.packet(data,scope.split(':')[1]),case)
    return {'previous_packet_sha256':previous_packet,'record':record,'raw':raw,'background_notes':notes}


def checked_reindex(case,binding,data,scope):
    """Reconstruct metadata from bound original hashes; no file or judgment edit."""
    import nl0
    try:validate(case,binding,data,scope,strict_background=True)
    except EvidenceIndexError:pass
    else:raise ValueError('No verified inherited evidence-index mismatch to repair')
    record,paths=read_binding(case,binding);raw=raw_from_binding(case,binding)
    updated=deepcopy(record);notes=deepcopy(raw.get('background_notes',[]));changes=[]
    expected={}
    for note in notes:
        for ev in note.get('source',{}).get('evidence',[]):
            path,digest=ev['path'],ev['sha256']
            if path in expected and expected[path]!=digest:
                raise ValueError('One original evidence path has conflicting hashes')
            expected[path]=digest
            matches=sorted(key for key,row in record['previous'].items()
                           if key.startswith('background_') and row['sha256']==digest)
            if not matches:raise ValueError('No intact bound original evidence for index repair')
            current=record['background_sources'].get(path)
            selected=current if current in matches else matches[0]
            updated['background_sources'][path]=selected
            if current!=selected:changes.append({'original_path':path,'before':current,'after':selected,'sha256':digest})
            ev.update(record['previous'][selected])
    if not changes:raise ValueError('No verified index change')
    background.validate(notes,nl0.packet(data,scope.split(':',1)[1]),case)
    updated['index_repair']={'original':deepcopy(binding),'kind':'RESTORED_ORIGINAL_EVIDENCE_ASSOCIATION',
                             'changes':changes,'mathematical_content_changed':False}
    return updated,changes


def repair_evidence_index(case,binding,data,scope):
    """Publish a new checked index while retaining the original failed binding."""
    updated,changes=checked_reindex(case,binding,data,scope)
    case=Path(case).resolve();path=case/'review-evidence/reuse'/(hashed(updated)+'.json')
    atomic(path,updated);new={'path':str(path.relative_to(case)),'sha256':sha(path)}
    validate(case,new,data,scope)
    return new,{'scope':scope,'original':deepcopy(binding),'repaired':new,'changes':changes,
        'new_model_calls':0,'new_native_checks':0,'mathematical_content_changed':False}


def match_judgment(entry,raw):
    if entry['verdict']!=raw['verdict']:raise ValueError('Inherited verdict differs from actual review')
    notes=raw['notes']
    permitted=[notes,notes+' Actual locations: '+json.dumps(raw.get('locations',[]),ensure_ascii=False)]
    if entry['notes'] not in permitted:raise ValueError('Inherited judgment notes changed')
    if 'locations' in entry and entry['locations']!=list(dict.fromkeys(raw.get('locations',[]))):
        raise ValueError('Inherited judgment locations changed')
    for group in ['checks','citation_checks','external_applications']:
        if group in raw:
            if set(entry[group])!=set(raw[group]):raise ValueError('Inherited child review coverage changed')
            for key,row in raw[group].items():match_judgment(entry[group][key],row)
    for name in ['bindings_review','conclusion_review']:
        if name in raw:match_judgment(entry[name],raw[name])
    if 'hypothesis_reviews' in raw:
        if len(entry['hypothesis_reviews'])!=len(raw['hypothesis_reviews']):raise ValueError('Inherited hypothesis coverage changed')
        for left,right in zip(entry['hypothesis_reviews'],raw['hypothesis_reviews']):match_judgment(left,right)
        if entry['input']!=raw['input'] or entry['bridges']!=raw['bridges']:raise ValueError('Inherited application mapping changed')
