"""Bound, same-node helper declarations. Every exported body is compiled again."""
from __future__ import annotations

import hashlib
import json
import re

SCHEMA = 'yui-local-proof-1'
NAME = re.compile(r'\byui_aux_[0-9]{4,}\b')


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def context(cpath, plan, step):
    import ir
    return digest(ir.local_packet(cpath, plan, step))


def references(text, available):
    import ir
    found = set(NAME.findall(text))
    ir.need(found <= set(available), 'Missing, forward, cyclic or foreign-node helper reference')
    return sorted(found)


def required(rows, text):
    """Minimal transitive helper context in original declaration order."""
    needed = set(references(text, [r['name'] for r in rows]))
    for row in reversed(rows):
        if row['name'] in needed:
            needed.update(row['dependencies'])
    return [row for row in rows if row['name'] in needed]


def _verify_source(cpath, plan, step, options, prefix, row):
    """Check the receipt against the declarations visible at this position."""
    import helper_modules, ir
    check = row['check']
    if 'module_check' in check:
        helper_modules.validate(options, prefix, row)
        return
    if 'checked_helpers' in check:
        prefix = required(prefix, row['statement'] + '\n' + row['proof'])
        ir.need(check['checked_helpers'] == [r['name'] for r in prefix],
                'Local helper receipt differs from its required dependencies')
    expected = ir.render_auxiliary(cpath, plan, step, row['statement'], row['proof'],
                                   helpers=prefix, validated=True)
    ir.need(check.get('lean_sha256') == hashlib.sha256(expected.encode()).hexdigest(),
            'Local helper native receipt differs from its exact source')


def validate(cpath, plan, step, rows):
    import ir
    ir.need(isinstance(rows, list), 'Local helpers must be an ordered list')
    available = []
    expected_context = context(cpath,plan,step) if rows else None
    import helper_modules
    options = helper_modules.context(cpath,plan,step) if any(isinstance(r,dict) and isinstance(r.get('check'),dict) and 'module_check' in r['check'] for r in rows) else None
    for row in rows:
        ir.need(isinstance(row, dict) and set(row) == {
            'name', 'statement', 'proof', 'dependencies', 'context_sha256', 'sha256', 'check'},
            'Invalid local helper record')
        name = row['name']
        ir.need(isinstance(name, str) and NAME.fullmatch(name) and name not in available,
                'Invalid or duplicate local helper name')
        ir.need(row['context_sha256'] == expected_context, 'Stale or foreign helper context')
        ir.type_text(row['statement'])
        ir.proof_text(row['proof'])
        deps = references(row['statement']+'\n'+row['proof'], available)
        ir.need(row['dependencies'] == deps, 'Changed local helper dependencies')
        payload = {k: row[k] for k in ('name', 'statement', 'proof', 'dependencies', 'context_sha256')}
        ir.need(row['sha256'] == digest(payload), 'Changed local helper source')
        check = row['check']
        ir.need(isinstance(check, dict) and check.get('exit_code') == 0
                and check.get('auxiliary_valid') is True
                and not set(check.get('axioms', [])) - {'propext', 'Classical.choice', 'Quot.sound'},
                'Local helper has no successful native check')
        _verify_source(cpath, plan, step, options, rows[:len(available)], row)
        available.append(name)
    return rows


def append(cpath, plan, step, rows, statement, proof, check):
    import ir
    validate(cpath, plan, step, rows)
    ir.need(check.get('exit_code') == 0 and check.get('auxiliary_valid') is True,
            'Only a successfully checked helper can be registered')
    name = f'yui_aux_{len(rows)+1:04d}'
    payload = {'name': name, 'statement': statement, 'proof': proof,
               'dependencies': references(statement+'\n'+proof, [r['name'] for r in rows]),
               'context_sha256': context(cpath, plan, step)}
    row = {**payload, 'sha256': digest(payload), 'check': dict(check)}
    validate(cpath, plan, step, [*rows, row])
    return row


def callable_helper(stage, helper):
    import ir
    arguments=[p['name'] for p in ir.contract(stage.cpath)['parameters']]
    arguments.extend(p['binder'] for p in ir.local_packet(stage.cpath,stage.plan,stage.step)['inputs'])
    return {'name':helper['name'],'statement':helper['statement'],
            'application':' '.join(['@'+helper['name'],*arguments]),
            'scope':'Checked same-node theorem; available in later checks and the final body.'}


def replace_bodies(cpath, plan, step, rows, replacements, check):
    """Edit a validated registry in declaration order. Publish only a complete result."""
    import helper_modules, ir
    names = [row['name'] for row in rows]
    ir.need(replacements and set(replacements) <= set(names), 'Select an existing same-node helper')
    for name, body in replacements.items():
        ir.proof_text(body)
        references(body, names[:names.index(name)])
    start = next(i for i, name in enumerate(names) if name in replacements)
    prefix = rows[:start]
    options = (helper_modules.context(cpath, plan, step)
               if any('module_check' in r['check'] for r in rows[start+1:]) else None)
    first = None
    for row in rows[start:]:
        name = row['name']
        if name not in replacements:
            try:
                _verify_source(cpath, plan, step, options, prefix, row)
            except ir.Invalid:
                pass  # Renew this receipt against the changed prefix.
            else:
                prefix.append(row)
                continue
        body = replacements.get(name, row['proof'])
        result = check(name, row['statement'], body, prefix)
        if not ir.native_succeeded(result) or not result.get('auxiliary_valid') or not result.get('lean_sha256'):
            return {**result, 'failed_helper': name}, None
        helper = append(cpath, plan, step, prefix, row['statement'], body, result)
        ir.need(helper['name'] == name, 'Helper replacement changed declaration order')
        prefix.append(helper)
        if first is None:
            first = result
    return first, prefix


def check_edit(stage, args, number):
    """Publish a helper edit only after all receipts still bind the resulting registry."""
    import ir
    rows = stage.local_helpers
    replace = args.get('replace')
    out = stage.logs/'auxiliary-checks'/f'{number:04d}'

    def check(name, statement, proof, prefix):
        import lean_timeout_policy
        destination = out if name == replace else out/'rechecked'/name
        with lean_timeout_policy.stage_scope(stage):
            result = ir.check_auxiliary(stage.cpath, stage.plan, stage.step, statement, proof,
                                        out=destination, timeout=stage.lean_timeout(), helpers=prefix,
                                        cache=stage.work/'output/compiled-helpers')
        stage.lean_calls += result.get('native_calls', 1)
        return result

    if replace is None:
        result = check(None, args['statement'], args['proof'], rows)
        if not result.get('auxiliary_valid') or not result.get('lean_sha256'):
            return result, None
        helper = append(stage.cpath, stage.plan, stage.step, rows, args['statement'], args['proof'], result)
        prefix = [*rows, helper]
    else:
        names = [row['name'] for row in rows]
        ir.need(replace in names, 'Select an existing same-node helper')
        index = names.index(replace)
        ir.need(args['statement'] == rows[index]['statement'], 'A body repair preserves the helper statement')
        result, prefix = replace_bodies(stage.cpath, stage.plan, stage.step, rows, {replace: args['proof']}, check)
        if prefix is None:
            if result['failed_helper'] == replace:
                del result['failed_helper']
            return result, None
        helper = prefix[index]
    from controller_common import write
    write(stage.logs/'local-helpers.json', prefix)
    stage.local_helpers = prefix
    return result, helper


def package(cpath, plan, step, body, rows):
    import ir
    ir.proof_text(body)
    validate(cpath, plan, step, rows)
    references(body, [r['name'] for r in rows])
    if not rows:
        return body
    return {'schema': SCHEMA, 'step': step, 'context_sha256': context(cpath, plan, step),
            'helpers': json.loads(json.dumps(rows)), 'body': body}


def unpack(cpath, plan, step, value):
    import ir
    if isinstance(value, str):
        ir.proof_text(value)
        return [], value
    ir.need(isinstance(value, dict) and set(value) == {'schema','step','context_sha256','helpers','body'}
            and value['schema'] == SCHEMA and value['step'] == step,
            'Invalid same-node proof package')
    ir.need(value['context_sha256'] == context(cpath, plan, step), 'Proof package context changed')
    rows = validate(cpath, plan, step, value['helpers'])
    ir.proof_text(value['body'])
    references(value['body'], [r['name'] for r in rows])
    return rows, value['body']


def declarations(rows, binders):
    import ir
    return ''.join(f"theorem {r['name']} {binders} : yui_aux_type% {json.dumps(r['statement'],ensure_ascii=False)} := by\n{ir.proof_text(r['proof'])}\n\n"
                   for r in rows)


def as_tactic(value, obligation):
    """Close an exact shared-proof alias without importing another node's module."""
    import ir
    if isinstance(value, str):return value
    binders = ' '.join([ir.parameter_text(p) for p in obligation['parameters']]+
                      [f"({p['binder']} : {p['type']})" for p in obligation['inputs']])
    return ''.join(f"have {r['name']} {binders} : ({r['statement']}) := by\n{ir.proof_text(r['proof'])}\n"
                   for r in value['helpers'])+value['body']
