"""Scoped projections over discovery IDs. Candidate links are not SQL name resolution."""
from collections import defaultdict
import re

from .evidence import active
from .release import _columns


LITERAL = r"'(?:''|[^'])*'"
PREDICATE = re.compile(
    rf"\b(\w+)\s*(?:=|!\s*=|<\s*>|(?:NOT\s+)?IN\s*\()\s*"
    rf"({LITERAL}(?:\s*,\s*{LITERAL})*)")
WORD = re.compile(r'\b[A-Z][A-Z0-9_$#]*\b')


def conditions(text):
    for match in PREDICATE.finditer(text):
        for value in re.findall(LITERAL, match[2]):
            yield match[1], value[1:-1].replace("''", "'")


def projections(row, tables):
    """Use only explicit INSERT columns and SELECT lists with matching arity."""
    for i, op in enumerate(row.get('operations', [])):
        if op['kind'] != 'INSERT' or len(op['targets']) != 1:
            continue
        target = op['targets'][0]
        match = re.match(r'INTO (?:\w+ \. )?(\w+) \( (.*?) \)', target)
        if not match or match[1] not in tables:
            continue
        names = _columns(match[2])
        for j, (depth, sql) in enumerate(op['expressions']):
            if depth or not sql.startswith('SELECT '):
                continue
            try:
                parts = _columns(sql[7:])
            except ValueError:
                continue
            if len(parts) != len(names):
                continue
            for n, (name, part) in enumerate(zip(names, parts), 1):
                tokens = WORD.findall(re.sub(LITERAL, '', re.sub(r' AS \w+$', '', part)))
                yield [i, j, n, match[1], name, sorted(set(tokens))]


def match_logic(records, meta, exports, review, pilot):
    tables = meta['tables']
    code_rows = defaultdict(list)
    for i, r in enumerate(exports['codes'], 2):
        if r['STND_CD_DMN_NO'] in meta['domains']:
            code_rows[r['STND_CD_DMN_NO'], r['STND_CD_VAL']].append((i, r))
    basis = review['image']['date']
    annotations = {}
    by_logic = defaultdict(list)
    for k, r in records.items():
        if r['kind']=='rule':
            by_logic[r['logic']].append(r['observed'])
    for key, row in records.items():
        if row['kind'] != 'logic':
            continue
        io = {mode: sorted(set(names)) for mode,names in row.get('io', {}).items()}
        physical = {x.split('.')[-1] for names in io.values() for x in names}
        physical.update(x.split(':',1)[1].split('.')[-1] for x in row['refs']
                        if x.startswith('table:'))
        texts = [pilot.get(key, ''), *row.get('assignments', []), *by_logic[key]]
        texts.extend(b[-1] for b in row.get('branches', []))
        for op in row.get('operations', []):
            for field in ('expressions','conditions'):
                texts.extend(t[-1] for t in op[field])
        text = ' \n '.join(texts)
        words = set(WORD.findall(re.sub(LITERAL, '', text)))
        if key in pilot:
            physical.update(words & tables.keys())
        scoped = sorted(physical & tables.keys())
        columns = defaultdict(list)
        for t in scoped:
            for name in sorted(words & tables[t]['columns'].keys()):
                columns[name].append(t)
        evidence, classes = [], set()
        for field, value in sorted(set(conditions(text))):
            if field == 'COM_INFO_CLSS_ID':
                classes.add(value)
            ids = {tables[t]['columns'][field]['codes'] for t in columns.get(field, [])
                   if 'codes' in tables[t]['columns'][field]}
            for domain in sorted(ids):
                rows = code_rows[domain, value]
                dates = active(rows, basis)
                status = ('absent' if not rows else 'out_of_period' if not dates else
                          'multiple' if len(dates)>1 else 'date_candidate')
                evidence.append([field, domain, value, status, dates])
        reference_filters = list(scoped_filters(row.get('operations', []), meta,
                                                exports['reference']))
        slots, missing = [], []
        for i,j,n,t,name,tokens in projections(row, tables):
            if name not in tables[t]['columns']:
                missing.append([i,j,n,t,name])
                continue
            inputs = [[s,w] for w in tokens for s in columns.get(w, [])
                      if any(v.split('.')[-1]==s for v in io.get('read', []))]
            slots.append([i,j,n,t,name,inputs])
        annotations[key] = dict(tables=scoped, columns=dict(columns), codes=evidence,
                                reference=sorted(classes & meta['reference'].keys()),
                                absent_class=sorted(classes-meta['reference'].keys()),
                                reference_filters=reference_filters, slots=slots, unmatched_targets=missing)
    return annotations


def semantic_links(records, base, graph):
    procedures = {p['procedure_id']:p for p in base['procedures']}
    links = {}
    for rid, rule in records.items():
        if rule['kind'] != 'rule':
            continue
        logic = [k for k in rule['refs'] if records[k]['kind']=='logic']
        sources = sorted({records[k]['source'] for k in logic})
        links[rid] = dict(concept=rule['concept'], logic=logic,
                          domains=sorted({procedures[k]['domain'] for k in sources}),
                          programs=sources, tables=sorted({t for k in logic for t in graph[k]['tables']}))
    return links


def search(term, records, model):
    """Navigate inferred concepts and scoped layout terms to existing specifications."""
    query = term.casefold()
    tables = model['metadata']['tables']
    for rid, edge in model['links'].items():
        concept = records[edge['concept']]
        labels = [concept['inferred'], *concept['aliases'], *edge['domains']]
        for k in edge['logic']:
            g = model['logic'][k]
            for col, names in g['columns'].items():
                labels.extend(tables[t]['columns'][col]['label'] for t in names)
            for ref in g['reference']:
                labels.extend(model['metadata']['reference'][ref]['labels'])
        if any(query in (s or '').casefold() for s in labels):
            yield rid, edge


def pilot_scopes(directory, base, records):
    """Only the older pilot lacks structured operations. Read its approved spans."""
    from hashlib import sha256
    from zipfile import ZipFile
    from .full import read
    from .systematic import lex
    targets = defaultdict(list)
    for k,r in records.items():
        if r['kind']=='logic' and 'operations' not in r:
            targets[r['source']].append((k,r))
    files = {f['member']:f for f in read(directory/'monthly-phase1-v1.json')['files']}
    procedures = {p['procedure_id']:p for p in base['procedures']}
    scopes = {}
    with ZipFile(directory.parent/'legacy/monthly_sp/monthly_sp.zip') as z:
        for source, spans in targets.items():
            p = procedures[source]
            f = files[p['file']]
            raw = z.read(p['file'])
            if sha256(raw).hexdigest()!=p['sha256'] or f['sha256']!=p['sha256']:
                raise ValueError("pilot version mismatch")
            _, lines, tokens = lex(raw.decode(f['encoding']))
            for k,r in spans:
                scopes[k] = ' '.join(token for line,token in zip(lines,tokens)
                                     if any(a<=line<=b for a,b in r['ranges']))
    return scopes


def contract_plan(base, records, model):
    """Program schedule is a migration order. Static dependency indices are not runtime edges."""
    plan, modules = {}, defaultdict(list)
    by_program = defaultdict(list)
    for rid, link in model['links'].items():
        for p in link['programs']:
            by_program[p].append(rid)
    for p in base['procedures']:
        key = p['procedure_id']
        modules[p['domain']].append(key)
        plan[key] = dict(priority=p['transformation_priority'], rules=sorted(by_program[key]),
                         data_edges=[n for n,r in enumerate(base['dependency_review'])
                                     if key in (r['from'],r['to'])])
    metrics = {}
    for rid, edge in model['links'].items():
        r = records[rid]
        if not all(r.get(f) for f in ('inputs','outputs','state','grain','tests')):
            raise ValueError('incomplete contract')
        metrics[rid] = dict(checks=['inputs','outputs','grain','state','tests','boundary','nulls'],
                            has_runtime=any(p in model['execution']['jobs'] for p in edge['programs']),
                            physical_scope=bool(edge['tables']))
    return dict(modules=dict(modules), programs=plan, contracts=metrics)


def scoped_filters(operations, meta, rows):
    """Conjunctive equality and exclusion candidates within one clause and one alias. Retain clause locators."""
    for oi, op in enumerate(operations):
        for ci, (_, _, sql) in enumerate(op['conditions']):
            if 'COM_INFO_CLSS_ID' not in sql or re.search(r'\b(?:OR|SELECT)\b|\bNOT\b(?!\s+IN\b)', sql):
                continue
            aliases = defaultdict(lambda: defaultdict(set))
            for m in PREDICATE.finditer(sql):
                if not re.fullmatch('COM_INFO_(CLSS_ID|ITEM_ID[1-5])|UZ_YN', m[1]):
                    continue
                operator = m[0].split("'")[0]
                exclude = any(op in operator for op in ('!', '<', 'NOT'))
                prefix = re.search(r'(\w+)\s*\.\s*$', sql[:m.start()])
                alias = prefix[1] if prefix else ''
                aliases[alias][('!' if exclude else '')+m[1]].update(v for _,v in conditions(m[0]))
            for alias, fields in aliases.items():
                for group in sorted(fields['COM_INFO_CLSS_ID'] & meta['reference'].keys()):
                    hits = [i for i in meta['reference'][group]['rows']
                            if satisfies(rows[i-2], fields)]
                    yield [oi, ci, alias, group, {k:sorted(v) for k,v in fields.items()}, hits]


def satisfies(row, fields):
    # An empty export field is not evidence that an Oracle NOT IN evaluated true.
    for expression, values in fields.items():
        value = row[expression.lstrip('!')]
        if value == '' or (value in values) == expression.startswith('!'):
            return False
    return True
