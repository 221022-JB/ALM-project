"""Read-only phase-one replay and append-only, externally stored evidence revisions."""
import argparse
from collections import Counter
from pathlib import Path

from .convergence import apply, evidence_requests, resume, tasks
from .discovery import external_report
from .evidence import assess, metadata
from .execution import execution
from .full import publish, read
from .knowledge import digest, restore, validate
from .release import check_contracts
from .semantic import match_logic, search, semantic_links, pilot_scopes, contract_plan
from .readiness import acquisition, evidence_versions, probes, validate_sources, exceptions


def baseline(directory):
    path = directory/'monthly-v4'
    gate = path/'gate-010.json.gz'
    base = read(directory/'monthly-deep-v2.json')
    pilot = read(directory/'monthly-pilot-v3.json')
    state = resume(path, restore(base, pilot['revision']), gate)
    if tasks(*state[:3]):
        raise ValueError('unreviewed discovery')
    return base, state, list(evidence_requests(path, state, read(gate)))


def reassess(requests, model):
    """Close individual fact gaps separately from the compound request."""
    groups = {}
    jobs = model['execution']['jobs']
    for group, issue, row in requests:
        category, target = group.split('/', 1)
        entry = groups.setdefault(group, dict(issues={}, remaining=row['trigger']))
        detail = entry['issues'][issue] = {}
        if category == 'Metadata-dependent':
            name = target.split('.')[-1]
            if name in model['metadata']['tables']:
                detail['layout'] = name
                entry['remaining'] = 'Deployed owner/DDL and effective version, key multiplicity, implicit casts'
        elif category == 'Runtime-dependent' and isinstance(row['subject'], str):
            if row['subject'] in jobs:
                detail['observed'] = row['subject']
                entry['remaining'] = 'Run ID, branch/bind values, transaction and restart policy'
        elif category == 'Reference-data-dependent':
            links = [key for key in row['refs'] if model['logic'][key]['reference']
                     or any(c[4] for c in model['logic'][key]['codes'])]
            if links:
                detail['evidence'] = sorted(links)
                entry['remaining'] = 'Effective reference snapshot, domain status policy and exclusions'
        if category == 'Metadata-dependent' and 'layout_review' in model:
            review = model['layout_review'][group]
            if detail:
                detail.update(review['impacts'][issue])
            entry['remaining'] = review['remaining']
        if category in ('Reference-data-dependent','Runtime-dependent'):
            pending = []
            for section in ('code_usage','reference_usage','stage_usage','entry_usage'):
                if section in model and group in model[section].get('impacts',{}):
                    facts = model[section]['impacts'][group].get(issue)
                    if facts:
                        detail[section] = facts
                        pending.append(model[section]['remaining'])
            if pending:
                entry['remaining'] = ' / '.join(dict.fromkeys(pending))
    for entry in groups.values():
        entry['state'] = 'Partially evidenced' if any(entry['issues'].values()) else 'Deferred'
    return groups


def proposals(records, model):
    hashes = {t:digest(r) for t,r in model['metadata']['tables'].items()}
    for rid, edge in model['links'].items():
        scope = [model['logic'][k] for k in edge['logic']]
        observed = [k for k in edge['programs'] if k in model['execution']['jobs']]
        table_version = {t:hashes[t] for t in edge['tables']}
        dependencies = {'jobs/'+k for k in observed}
        dependencies.update('domains/'+c[1] for row in scope for c in row['codes'])
        dependencies.update('reference/'+k for row in scope for k in row['reference'])
        if not (table_version or dependencies):
            if 'integration' in records[rid]:
                yield rid, dict(scope='no direct binding; retain prior history')
            continue
        yield rid, dict(physical=table_version, observed_programs=observed,
                        versions={k:model['versions'][k] for k in sorted(dependencies)},
                        mapping=digest(scope), scope='candidate; no financial sign-off')


def update(state, patches, contracts=None, refinement=None):
    changes = {k:dict(state[0][k], integration=v) for k,v in patches.items()}
    for k,contract in (contracts or {}).items():
        changes[k] = dict(changes.get(k, state[0][k]), technical_contract=contract)
    if refinement:
        field = refinement['field']
        if field not in ('code_contract','reference_contract','runtime_contract','entry_contract'):
            raise ValueError('unknown evidence scope')
        for k,content in refinement['rules'].items():
            if state[0][k]['kind']!='rule':
                raise ValueError('invalid rule target')
            changes[k] = dict(changes.get(k,state[0][k]), **{field:content})
    expected = {k:digest(state[0][k]) for k in changes}
    return apply(state, changes, {}, expected=dict(expected, head=state[3]),
                 reason=('Source utilization: '+field if refinement else 'Layout-backed input, grain and write contracts' if contracts else
                         'Scoped evidence links; retain legacy behavior'))


def verify(model, state, requests):
    records = state[0]
    validate(records)
    if set(model['links']) != {k for k,v in records.items() if v['kind']=='rule'}:
        raise ValueError('incomplete rule projection')
    expected = {(g,k) for g,k,r in requests}
    actual = {(g,k) for g,r in model['requests'].items() for k in r['issues']}
    if expected != actual:
        raise ValueError('lost impact')
    if model['requests'] != reassess(requests, model):
        raise ValueError('request scope mismatch')
    for rid, edge in model['links'].items():
        if records[rid]['concept'] != edge['concept'] or not edge['logic']:
            raise ValueError('invalid concept')
        for key in edge['logic']:
            if key not in records[rid]['refs'] or key not in model['logic']:
                raise ValueError('lost logic')
    return check_contracts(state)


def replay(directory, state):
    """Reapply sparse field patches. Do not duplicate existing rule bodies."""
    previous, model = None, {}
    paths = sorted(directory.glob('revision-*.json.gz'))
    for n, file in enumerate(paths, 1):
        data = read(file)
        if (data['parent'] != previous or data['number'] != n
                or data['before'] != state[3] or digest(data['payload']) != data['hash']):
            raise ValueError("revision integrity failure")
        payload = data['payload']
        for section, changes in payload['diff'].items():
            values = model.setdefault(section, {})
            for k,v in changes.items():
                if v is None:
                    del values[k]
                else:
                    values[k] = v
        state, _ = update(state, payload['patches'], payload.get('contracts'), payload.get('refinement'))
        if digest(model) != data['model'] or state[3] != data['after']:
            raise ValueError("restore mismatch")
        previous = digest(data)
    return model, state, previous, len(paths)


def save(directory, initial, model, requests, *, contracts=None, expected_parent=None):
    prior, current, parent, n = replay(directory, initial)
    if expected_parent and expected_parent != parent:
        raise ValueError('stale integration revision')
    if prior.keys() - model.keys():
        if 'layout_review' in prior and contracts is None:
            # A full pre-layout import can be repeated without regressing technical evidence.
            shared = set(model) - {'requests', 'acquisition', 'finance'}
            if (shared == set(prior) - {'layout_review', 'layout_usage', 'layout_profile',
                                       'layout_fields', 'layout_segments', 'statement_contracts',
                                       'code_usage', 'reference_usage', 'stage_usage', 'entry_usage',
                                       'requests', 'acquisition', 'finance'}
                    and all(model[k] == prior[k] for k in shared)
                    and model['requests'] == reassess(requests, model)
                    and {k:v for k,v in model['acquisition'].items() if k!='bundles'} ==
                        {k:v for k,v in prior['acquisition'].items() if k!='bundles'}):
                return n, 0, verify(prior, current, requests)
        raise ValueError('source changes require scoped layout revalidation')
    checks = verify(model, current, requests)
    diff = {}
    for section, rows in model.items():
        old = prior.get(section, {})
        diff[section] = {k:rows.get(k) for k in rows.keys() | old.keys()
                         if old.get(k) != rows.get(k)}
    # Layout revisions leave the existing code, reference and runtime overlays untouched.
    patches = {} if contracts is not None else {
        k:v for k,v in proposals(current[0], model) if current[0][k].get('integration') != v}
    changed = {k:v for k,v in (contracts or {}).items()
               if current[0][k].get('technical_contract') != v}
    if prior == model and not patches and not changed:
        return n, 0, checks
    after, _ = update(current, patches, changed)
    payload = dict(diff=diff, patches=patches)
    if changed:
        payload['contracts'] = changed
    data = dict(number=n+1, parent=parent, before=current[3], after=after[3],
                payload=payload, hash=digest(payload), model=digest(model))
    publish(directory/f'revision-{n+1:05d}.json.gz', data, True)
    restored, state, head, count = replay(directory, initial)
    if restored != model or state != after or head != digest(data):
        raise ValueError('replay mismatch')
    return count, len(patches.keys() | changed.keys()), checks


def build(directory, sources, review, base, state, requests):
    inventory, exports = assess(sources, review)
    meta = metadata(exports, review)
    logs = exports['runtime']
    inventory['runtime'].update(base_dates=sorted({r['JOB_BASE_DT'] for r in logs}),
                                period=[min(r['JOB_STRT_DTTM'] for r in logs),
                                        max(r['JOB_END_DTTM'] for r in logs)])
    inventory['codes'].update(domains=len({r['STND_CD_DMN_NO'] for r in exports['codes']}),
                              status_counts=dict(Counter(r['BZWK_COM_STCD'] for r in exports['codes'])))
    logic = match_logic(state[0], meta, exports, review, pilot_scopes(directory, base, state[0]))
    model = dict(inventory=inventory, review=review, metadata=meta,
                 execution=execution(base, logs, review['image']), logic=logic,
                 links=semantic_links(state[0], base, logic))
    model['requests'] = reassess(requests, model)
    model['versions'] = evidence_versions(model, exports)
    model['plan'] = contract_plan(base, state[0], model)
    model['acquisition'] = acquisition(directory, model, requests)
    model["exceptions"] = exceptions(model, exports)
    model['base'] = dict(head=state[3], discovery=digest(base))
    model["probes"] = probes(review, meta, exports, inventory)
    model["validation"] = validate_sources(model, exports)
    return model


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('sources', type=Path)
    parser.add_argument('--term')
    parser.add_argument('--write', action='store_true')
    args = parser.parse_args()
    out = external_report(args.directory/'phase2')
    base, state, requests = baseline(args.directory)
    if args.term:
        model, state, _, _ = replay(out, state)
        for rid, link in search(args.term, state[0], model):
            print(rid, link)
        return
    model = build(args.directory, external_report(args.sources), read(out/'review.json'), base, state, requests)
    if args.write:
        print(save(out, state, model, requests))
    else:
        print(verify(model, state, requests))
    print(digest(model), Counter(r['state'] for r in model['requests'].values()))


if __name__ == '__main__':
    main()
