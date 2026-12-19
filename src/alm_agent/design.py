"""Static evidence checks for transformation design. No expression execution."""
from collections import deque
from datetime import date, timedelta
from calendar import monthrange
from decimal import Decimal
from graphlib import TopologicalSorter, CycleError
import re
from xml.etree import ElementTree

from .knowledge import digest


def expression(xml: str) -> dict:
    """Preserve ordered branches and inherited attributes; reject active markup."""
    if len(xml) > 1000000 or '<!' in xml or '<?' in xml:
        raise ValueError("unsupported markup")
    root = ElementTree.fromstring(xml)
    refs, errors, operations = [], [], []
    for node in root.iter():
        tag = node.tag
        operations.append(tag)
        allowed = {'item': {'acng', 'curn', 'row', 'col'}, 'param': {'name'},
                   'if': {'test'}}.get(tag, set())
        if set(node.attrib) - allowed:
            errors.append(tag + ':attribute')
        if tag in ('add', 'sub', 'mul', 'div'):
            valid = len(node) == 2
        elif tag in ('min', 'max', 'sum'):
            valid = len(node) > 0
        elif tag == 'if':
            valid = len(node) == 4 and node.get('test') in ('eq', 'gt')
        else:
            valid = len(node) == 0
            if tag == 'item':
                refs.append(node.attrib)
            elif tag == 'param':
                valid &= node.get('name') in ('acng', 'curn', 'row', 'col')
            elif tag == 'number':
                valid &= bool(re.fullmatch(r'[+-]?(?:\d+\.?\d*|\.\d+)', (node.text or '').strip()))
            elif tag != 'text':
                valid = False
        if not valid:
            errors.append(tag)
    return dict(ops=operations, refs=refs, unsupported=errors)


def dependencies(edges: dict) -> dict:
    """Separate actual cycles from nodes waiting on them. Keep missing inputs visible."""
    missing = {k: sorted(set(v) - edges.keys()) for k, v in edges.items() if set(v) - edges.keys()}
    graph = {k: sorted(set(v) & edges.keys()) for k, v in edges.items()}
    sorter = TopologicalSorter(graph)
    try:
        sorter.prepare()
        cycle = []
    except CycleError as exc:
        cycle = exc.args[1]
    layers = []
    while sorter.is_active():
        ready = sorted(sorter.get_ready())
        layers.append(ready)
        sorter.done(*ready)
    return dict(missing=missing, cycle=cycle, layers=layers,
                blocked=sorted(edges.keys() - {x for layer in layers for x in layer}))


def month_end(year: int, month: int, offset: int) -> date:
    year, zero = divmod(year * 12 + month - 1 + offset, 12)
    return date(year, zero + 1, monthrange(year, zero + 1)[1])


def boundary(anchor: date, unit: str, value: str, op: str, start: bool) -> str:
    """Audit month-end generated rows only. The first-rank override belongs to the caller."""
    if not unit:
        return ''
    if anchor.day != monthrange(anchor.year, anchor.month)[1]:
        raise ValueError("expected month end")
    n = Decimal(value)
    if n != int(n) or unit not in ('D', 'M', 'Y'):
        raise ValueError("unsupported interval")
    if not start and unit == 'Y' and n == 999:
        return '99991231'
    d = (anchor + timedelta(days=int(n)) if unit == 'D' else
         month_end(anchor.year, anchor.month, int(n) * (12 if unit == 'Y' else 1)))
    shift = int(op != 'GE') if start else -int(op != 'LE')
    return (d + timedelta(days=shift)).strftime('%Y%m%d')


def overlay(old: dict, additions: dict) -> dict:
    """Sparse, parent-bound changes. The caller chooses stable object IDs."""
    return {key: dict(before=digest(old.get(key)), after=digest(value), value=value)
            for key, value in additions.items() if key not in old or old[key] != value}


def restore_overlay(old: dict, changes: dict) -> dict:
    result = old.copy()
    for key, entry in changes.items():
        if digest(old.get(key)) != entry['before'] or digest(entry['value']) != entry['after']:
            raise ValueError('conflict: ' + key)
        result[key] = entry['value']
    return result


def changed_scope(changed, consumers: dict) -> list:
    seen = set(changed)
    pending = deque(seen)
    while pending:
        for key in consumers.get(pending.popleft(), ()):
            if key not in seen:
                pending.append(key)
                seen.add(key)
    return sorted(seen)


def capability(fields, required, losses, grain, allowed) -> dict:
    missing = sorted(set(required) - set(fields) | (set(losses) & set(required)))
    return dict(eligible=not missing and grain in allowed, missing=missing,
                unsupported_grain=grain not in allowed)
