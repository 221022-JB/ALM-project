"""Derived acquisition plan. IDs point back to the original impact records."""
from collections import defaultdict
import csv
from .knowledge import digest
from .semantic import satisfies


def acquisition(directory, model, requests):
    priorities = {}
    with next((directory/'phase2-evidence-request-031').glob('01_*.csv')).open(
            encoding='utf-8-sig', newline='') as stream:
        for row in csv.DictReader(stream):
            priorities[row['요청그룹ID']] = row['요청차수']
    if priorities.keys() != model['requests'].keys():
        raise ValueError('refresh acquisition priorities')
    targets = defaultdict(set)
    for g, _, r in requests:
        if g.startswith(('External-source-', 'Metadata-')):
            targets[g].add(g.split('/', 1)[1])
        else:
            targets[g].update(r['programs'])
    bundles = {}
    for group, detail in model['requests'].items():
        key = group.split('/')[0] + '/' + priorities[group] + '/' + detail['remaining']
        bundles.setdefault(key, {})[group] = sorted(targets[group])
    runtime = model['execution']
    missing = {k:j['frequency_candidate'] for k,j in runtime['jobs'].items()
               if not j['matched_source']}
    gaps = defaultdict(list)
    filters = []
    for logic, row in model['logic'].items():
        for field,domain,value,status,dates in row['codes']:
            if status != 'date_candidate':
                gaps[domain].append([logic,field,value,status])
        for item in row['reference_filters']:
            if not item[-1]:
                filters.append([logic,*item[:-1]])
    divergent = [i for i,c in enumerate(runtime['calls'])
                 if c['parent'] in runtime['jobs'] and runtime['jobs'][c['parent']]['matched_source']
                 and c['actions'] and not c['static']]
    return dict(bundles=bundles, missing_programs=missing, domain_checks=dict(gaps),
                reference_checks=filters, deployment_checks=divergent)


def evidence_versions(model, exports):
    """Only changed domain, class and program contents should invalidate their consumers."""
    versions = {}
    for section, kind in [('domains','codes'), ('reference','reference')]:
        for key, group in model['metadata'][section].items():
            versions[section+'/'+key] = digest([{k:v for k,v in exports[kind][i-2].items()
                                                 if 'EMPNO' not in k} for i in group['rows']])
    for name,job in model['execution']['jobs'].items():
        versions['jobs/'+name] = digest([exports['runtime'][event[2]-2] for event in job['events']])
    return versions


def probes(review, meta, exports, inventory):
    from datetime import datetime
    from decimal import Decimal
    from .canonical import Context, balance_binding
    from .contracts import BalanceSide, DataKind, Granularity
    from .engine import summarize_balances
    as_of = datetime.strptime(review['image']['date'], '%Y%m%d').date()
    version = digest([inventory[k]['sha256'] for k in ('layout','codes')])
    ctx = Context(as_of, version, Granularity.ACCOUNT, DataKind.SYNTHETIC)
    report = {}
    for table in review['account_probes']:
        b = balance_binding(table, meta, exports, version, as_of)
        rows = []
        for code,side in b.side_codes:
            row = {k:str(len(rows)+1) for k in b.keys}
            row.update({b.amount:'10.25' if side==BalanceSide.ASSET else '3.50',
                        b.side:code,b.period:review['image']['date'],b.currency:'USD'})
            rows.append(row)
        portfolio = b.adapt(ctx,rows)
        if summarize_balances(portfolio.snapshot()).totals[0].net != Decimal('6.75'):
            raise ValueError('synthetic contract mismatch')
        report[table] = dict(keys=list(b.keys), date=b.period, amount=b.amount, currency=b.currency,
                             side=b.side, version=version, kind='synthetic',
                             side_codes={code:side.value for code,side in b.side_codes})
    return report


def validate_sources(model, exports):
    """Check external locators, exact domain values, row partitions and operation scopes."""
    meta, runtime = model['metadata'], model['execution']
    def partition(indices, kind):
        if sorted(indices) != list(range(2, len(exports[kind])+2)):
            raise ValueError('lost or duplicate source records: '+kind)
    partition([v['row'] for t in meta['tables'].values() for v in t['columns'].values()], 'layout')
    partition([i for r in meta['reference'].values() for i in r['rows']], 'reference')
    partition([r[2] for job in runtime['jobs'].values() for r in job['events']], 'runtime')
    for key, group in meta['domains'].items():
        for i in group['rows']:
            if exports['codes'][i-2]['STND_CD_DMN_NO'] != key:
                raise ValueError('domain scope mismatch')
    for row in model['logic'].values():
        for _,domain,value,_,indices in row['codes']:
            for i in indices:
                r = exports['codes'][i-2]
                if (r['STND_CD_DMN_NO'],r['STND_CD_VAL']) != (domain,value):
                    raise ValueError('wrong literal binding')
        for _,_,_,group,fields,hits in row['reference_filters']:
            for i in hits:
                r = exports['reference'][i-2]
                if r['COM_INFO_CLSS_ID'] != group or not satisfies(r, fields):
                    raise ValueError('wrong reference binding')
    if len(runtime['shell']) != len(exports['shell']):
        raise ValueError('incomplete visual transcription')
    return dict(source_partition=True, row_bindings=True,
                unmatched_calls=len(runtime['unmatched_actions']),
                unresolved_columns=sum(len(v['unmatched_targets']) for v in model['logic'].values()))


def exceptions(model, exports):
    """A local match is separate evidence, never a replacement for a standard definition."""
    review = model['review']
    local = review['local_domain']
    rows = model['metadata']['reference'][local['group']]['rows']
    result = {}
    for domain, items in model['acquisition']['domain_checks'].items():
        for logic, field, value, status in items:
            identity = digest([domain,field,value])
            hits = [i for i in rows if exports['reference'][i-2][local['name']]==field
                    and exports['reference'][i-2][local['value']]==value]
            info = result.setdefault(identity, dict(domain=domain, field=field, literal=value,
                status=status, local_candidates=hits, interpretation=review['literal_review'].get(value),
                trigger='Effective code history or confirmed local classification', logic=[]))
            info['logic'].append(logic)
    return result
