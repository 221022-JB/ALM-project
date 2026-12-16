"""Read-only evidence adapters for the assessed exports. No workbook execution."""
import csv
from hashlib import sha256
import io
import re
import xml.etree.ElementTree as ET
from zipfile import ZipFile


def worksheet(raw):
    """Single-sheet layout, preserving empty cells and original row numbers."""
    with ZipFile(io.BytesIO(raw)) as book:
        sheets = [n for n in book.namelist() if re.fullmatch(r'xl/worksheets/sheet\d+\.xml', n)]
        if len(sheets) != 1:
            raise ValueError("review sheet coverage")
        strings = [''.join(t.text or '' for t in s.iterfind('.//{*}t'))
                   for s in ET.fromstring(book.read('xl/sharedStrings.xml'))]
        with book.open(sheets[0]) as stream:
            for _, row in ET.iterparse(stream):
                if not row.tag.endswith('}row'):
                    continue
                values = {}
                for cell in row.findall('{*}c'):
                    key = re.match('[A-Z]+', cell.get('r'))[0]
                    value = cell.findtext('{*}v')
                    if key != 'A' and cell.find('{*}f') is not None:
                        raise ValueError("formula needs review")
                    if cell.get('t') == 's':
                        value = strings[int(value)]
                    elif cell.get('t') == 'inlineStr':
                        value = ''.join(cell.find('{*}is').itertext())
                    values[key] = value
                yield int(row.get('r')), values
                row.clear()


def csv_rows(raw):
    for codec in ('utf-8-sig', 'cp949'):
        try:
            data = raw.decode(codec)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ValueError("unrecognized encoding")
    reader = csv.DictReader(io.StringIO(data, newline=''), strict=True)
    if len(reader.fieldnames) != len(set(reader.fieldnames)):
        raise ValueError("duplicate header")
    rows = list(reader)
    if not rows or any(None in r or None in r.values() for r in rows):
        raise ValueError("empty or ragged export")
    return codec, rows


def assess(root, review):
    inventory, exports, seen = {}, {}, {}
    for path in sorted(root.rglob('*')):
        if path.is_symlink():
            raise ValueError("unapproved link")
        if not path.is_file():
            continue
        name = str(path.relative_to(root))
        raw = path.read_bytes()
        signature = sha256(raw).hexdigest()
        if signature in seen:
            inventory[seen[signature]]['duplicates'].append(name)
            continue
        if raw.startswith(b'PK'):
            kind, fmt, codec = 'layout', 'xlsx', 'xml'
            rows = dict(worksheet(raw))
            header = rows.pop(1)
            if [header.get(k) for k in ('M', 'P', 'AM')] != [
                    '테이블물리명', '컬럼물리명', '도메인ID']:
                raise ValueError("layout changed")
        elif raw.startswith(b'\xff\xd8'):
            kind, fmt, codec = 'shell', 'jpeg', None
            if signature != review['image']['hash']:
                raise ValueError("new visual review required")
            rows = review['image']['calls']
            header = []
        else:
            fmt = 'csv'
            codec, rows = csv_rows(raw)
            header = list(rows[0])
            kind, = [k for k, field in [('runtime', 'PROG_ID'), ('codes', 'STND_CD_DMN_NO'),
                                        ('reference', 'COM_INFO_CLSS_ID')] if field in header]
        if kind in exports:
            raise ValueError("multiple versions require explicit selection")
        seen[signature] = kind
        inventory[kind] = dict(file=name, format=fmt, encoding=codec, sha256=signature,
                               columns=header, count=len(rows), duplicates=[], status='read',
                               effective=None)
        exports[kind] = rows
    if exports.keys() != {'layout', 'shell', 'runtime', 'codes', 'reference'}:
        raise ValueError("incomplete source set")
    return inventory, exports


def active(rows, as_of):
    """Inclusive date candidate only. Status policy remains separate."""
    return [i for i, r in rows if r['APLY_STDD'] <= as_of <= r['APLY_ENDT']]


def reference_role(label, row):
    if any(s in label for s in ('매핑', '맵핑')):
        return 'mapping'
    if any(s in label for s in ('비율', '개월', '계산', '구간', '시나리오', '기준일')) or any(
            row['REF_AMT' + str(i)] not in ('', '0', '0.00') for i in range(1, 4)):
        return 'parameter_candidate'
    return 'classification_candidate'


def metadata(exports, review):
    from collections import defaultdict, Counter
    domains, names, refs = defaultdict(list), defaultdict(set), defaultdict(list)
    for i, r in enumerate(exports['codes'], 2):
        domains[r['STND_CD_DMN_NO']].append((i, r))
        names[r['STND_CD_DMN_NO']].add(r['STND_CD_DMN_NM'])
    for i, r in enumerate(exports['reference'], 2):
        refs[r['COM_INFO_CLSS_ID']].append((i, r))
    tables, conflicts = {}, {}
    for i, r in exports['layout'].items():
        table = tables.setdefault(r['M'], dict(label=r['N'], columns={}))
        cols = table['columns']
        if r['P'] in cols or table['label'] != r['N']:
            raise ValueError("ambiguous table identity")
        col = cols[r['P']] = dict(row=i, label=r['Q'], physical_id=r['O'],
            type=r['U'], length=r['V'], scale=r['W'], pk=r['Y'], fk=r['Z'],
            not_null=r['AA'], default=r['AB'], version=r['AI'], term=r['AJ'],
            domain=r['AM'], description=r['AH'], candidate=review['canonical'].get(r['Q']))
        if r['AM'] in names:
            if names[r['AM']] == {r['AO']}:
                col['codes'] = r['AM']
            else:
                conflicts[str(i)] = 'domain name mismatch'
    mapped = {c['codes'] for t in tables.values() for c in t['columns'].values() if 'codes' in c}
    # Store record locators, never employee columns or original reference payloads.
    index = {}
    for key in sorted(mapped):
        rows = domains[key]
        index[key] = dict(name=rows[0][1]['STND_CD_DMN_NM'], rows=[i for i, _ in rows],
                          repeated_values=sum(n-1 for n in Counter(
                              r['STND_CD_VAL'] for _, r in rows).values()))
    classes = {}
    for key, rows in refs.items():
        classes[key] = dict(rows=[i for i, _ in rows],
                            labels=sorted({r['COM_INFO_CLSS_ID_NM'] for _, r in rows}),
                            roles=sorted({reference_role(r['COM_INFO_CLSS_ID_NM'], r)
                                          for _, r in rows}),
                            usage=dict(Counter(r['UZ_YN'] for _, r in rows)))
    return dict(tables=tables, domains=index, reference=classes, conflicts=conflicts)


def lookup(exports, kind, rows, **filters):
    """CSV record numbers include the header. Reassess and check source hashes first."""
    for i in rows:
        row = exports[kind][i-2]
        if all(row[k] == value for k, value in filters.items()):
            yield i, {k: v for k, v in row.items() if 'EMPNO' not in k}


def bound_lookup(root, model, kind, key, **filters):
    """Resolve a scoped class/domain lazily against the exact original version."""
    source = model['inventory'][kind]
    path = (root/source['file']).resolve()
    if root.resolve() not in path.parents:
        raise ValueError('outside source root')
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != source['sha256']:
        raise ValueError("reopen affected bindings before querying a different version")
    _, rows = csv_rows(raw)
    scope = {'reference':'reference', 'codes':'domains'}[kind]
    return lookup({kind:rows}, kind, model['metadata'][scope][key]['rows'], **filters)
