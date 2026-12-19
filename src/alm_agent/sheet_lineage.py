"""Conservative A1 dependency audit on cached formula records, without Excel."""
import re
from collections import defaultdict
from bisect import bisect_left, bisect_right
from functools import lru_cache

REF = re.compile(
    r"(?<![\w.])(?:(?:'((?:[^']|'')+)'|([\w.]+))!)?"
    r"(?:([A-Z]{1,3})([0-9]+)(?::([A-Z]{1,3})([0-9]+))?|"
    r"([A-Z]{1,3}):([A-Z]{1,3})|(\d+):(\d+))(?![\w(])")
DYNAMIC = re.compile(r'\b(?:INDIRECT|OFFSET)\(|\[|#REF!', re.I)


@lru_cache(None)
def column(name):
    n = 0
    for letter in name:
        n = n * 26 + ord(letter) - 64
    return n


def point(addr):
    m = re.fullmatch(r'([A-Z]+)(\d+)', addr)
    return column(m[1]), int(m[2])


def ranges(text, sheet):
    clean = re.sub(r'"(?:[^"]|"")*"', '', text.replace('$', ''))
    for q, plain, x, y, xx, yy, c, cc, r, rr in REF.findall(clean):
        left, right = column(x or c or 'A'), column(xx or x or cc or 'XFD')
        top, bottom = int(y or r or 1), int(yy or y or rr or 1048576)
        yield ((q or plain or sheet).replace("''", "'"), min(left, right),
               max(left, right), min(top, bottom), max(top, bottom))


def audit_book(book: list) -> dict:
    """Seed cached errors. Follow lexical references including ranges and all branches.

    A potential path is not proof of error propagation (filters, IF, lookups).
    Shared references are shifted relative to their anchor.
    """
    direct, rectangles, paths, unresolved = defaultdict(list), defaultdict(list), {}, []
    names = {s['name'] for s in book}
    for s in book:
        name = s['name']
        for addr, code in s['errors']:
            paths[(name, *point(addr))] = dict(error=code, addr=addr)
        anchors = {point(k): f for k, f, _ in s['formulas']} if any(
            isinstance(f, list) for _, f, _ in s['formulas']) else {}
        for addr, f, _ in s['formulas']:
            dst = (name, *point(addr))
            if isinstance(f, list):
                row, col = f
                dx, dy = dst[1]-col-1, dst[2]-row-1
                f = anchors.get((col+1, row+1))
                if isinstance(f, str):
                    def shift(m):
                        a, x, b, y = m.groups()
                        n, r = column(x) + (0 if a else dx), int(y) + (0 if b else dy)
                        if n < 1 or r < 1:
                            return '#REF!'
                        letters = ''
                        while n:
                            n, i = divmod(n-1, 26)
                            letters = chr(65+i) + letters
                        return letters + str(r)
                    f = re.sub(r'(?<![\w.])(\$?)([A-Z]{1,3})(\$?)(\d+)(?![\w!(])', shift, f)
            if not isinstance(f, str) or DYNAMIC.search(f):
                unresolved.append([name, addr])
                if not isinstance(f, str):
                    continue
            for source, x, xx, y, yy in ranges(f, name):
                if source not in names:
                    unresolved.append([name, addr])
                elif x == xx and y == yy:
                    direct[source, x, y].append(dst)
                else:
                    rectangles[source].append((x, xx, y, yy, dst))
    frontier = list(paths)
    while frontier:
        next_wave = {}
        for src in frontier:
            for dst in direct.get(src, ()):
                if dst not in paths:
                    next_wave[dst] = src
        by_sheet = defaultdict(lambda: defaultdict(list))
        for name, x, y in frontier:
            by_sheet[name][x].append(y)
        for name, columns in by_sheet.items():
            xs = sorted(columns)
            for ys in columns.values():
                ys.sort()
            for x, xx, y, yy, dst in rectangles[name]:
                if dst in paths or dst in next_wave:
                    continue
                for col in xs[bisect_left(xs, x):bisect_right(xs, xx)]:
                    ys = columns[col]
                    pos = bisect_left(ys, y)
                    if pos < len(ys) and ys[pos] <= yy:
                        next_wave[dst] = (name, col, ys[pos])
                        break
        paths.update(next_wave)
        frontier = list(next_wave)
    return dict(paths=[[list(k), v] for k, v in paths.items()], uncertain=unresolved)
