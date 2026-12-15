"""Bounded static index for single PL/SQL routines. Never executes SQL.

Token offsets are inclusive, zero based. Lines are inclusive, one based.
Nested evidence overlaps; only the line ledger is additive.
"""
from collections import Counter

from .plsql import identifier, name_at, tokenize


def inventory(source: str, version: str) -> dict:
    text = source.replace("\r\n", "\n").replace("\r", "\n")
    w, lines, comments = tokenize(text)
    size = len(w)
    units, events, gaps = {}, [], []
    pairs, stack, depth = {}, [], []
    for i, word in enumerate(w):
        depth.append(len(stack))
        if word == "(":
            stack.append(i)
        if word == ")":
            if not stack:
                raise ValueError("unmatched close")
            pairs[stack.pop()] = i
    if stack:
        raise ValueError("unclosed expression")

    def span(i, j):
        return [lines[i], lines[j]]

    def emit(owner, kind, i, j, **data):
        events.append(dict(unit=owner, kind=kind, tokens=[i, j],
                           lines=span(i, j), status="Discovered", **data))
        return events[-1]

    def split_args(start, stop):
        at = start + 1
        for k in range(at, stop + 1):
            if k == stop or (w[k] == "," and depth[k] == depth[start]+1):
                if k > at:
                    yield at, k-1
                at = k+1

    def program(i, parent=None):
        name, j = name_at(w, i+1)
        key = parent + "/" + name if parent else name
        args = []
        if w[j] == "(":
            args = list(split_args(j, pairs[j]))
            j = pairs[j]+1
        while w[j] not in {";", "AS", "IS"}:
            j += 1
        if w[j] == ";":
            emit(parent, "forward", i, j, target=key, signature=" ".join(w[i:j]))
            return j+1
        if key in units:
            raise ValueError("ambiguous overload: " + key)
        unit = units[key] = dict(parent=parent, kind=w[i], signature=" ".join(w[i:j]),
                                 symbols={}, status="Discovered")
        for a, b in args:
            unit["symbols"][w[a]] = dict(lines=span(a, b), type=" ".join(w[a+1:b+1]), uses=[])
        j += 1
        while w[j] != "BEGIN":
            if w[j] in {"FUNCTION", "PROCEDURE"}:
                j = program(j, key)
                continue
            end = w.index(";", j)
            kind = w[j] if w[j] in {"CURSOR", "TYPE", "SUBTYPE"} else "variable"
            pos = j + int(kind != "variable")
            symbol = w[pos]
            stop = next((k for k in range(pos+1, end) if w[k] in {":", "IS", "DEFAULT"}), end)
            unit["symbols"][symbol] = dict(lines=span(j, end), type=" ".join(w[pos+1:stop]), uses=[])
            emit(key, kind, j, end, symbol=symbol)
            j = end+1
        unit["begin"] = lines[j]
        end = body(key, j)
        unit.update(tokens=[i, end], lines=span(i, end))
        return end+1

    def body(key, start):
        frames = []
        head = start
        for i in range(start, size):
            word = w[i]
            prev = w[i-1]
            if word in {"IF", "CASE", "LOOP"} and prev == "END":
                continue
            if word in {"BEGIN", "CASE", "IF", "LOOP"}:
                at = head if word == "LOOP" and w[head] in {"FOR", "WHILE"} else i
                frames.append([word, at, None])
                if word == "CASE" and head == i:
                    head = i+1
                if word in {"IF", "BEGIN", "LOOP"}:
                    head = i+1
                if word == "IF":
                    frames[-1][2] = i
            elif word == "END":
                tag, at, branch = frames.pop()
                if branch is not None:
                    emit(key, "branch", branch, i-1, arm=w[branch])
                close = i
                if tag == "BEGIN" or w[i+1] in {"IF", "CASE", "LOOP"}:
                    close = w.index(";", i)
                emit(key, tag, at, close)
                if not frames:
                    return close
            elif word == "EXCEPTION":
                frames[-1][0] = "BEGIN"
                emit(key, "handler_section", i, i)
                head = i+1
            elif word in {"ELSIF", "ELSE", "WHEN"} and prev != "EXIT":
                tag, at, branch = frames[-1]
                if tag == "BEGIN" and word == "WHEN" and w[head] == "MERGE":
                    continue
                if branch is not None:
                    emit(key, "branch", branch, i-1, arm=w[branch])
                frames[-1][2] = i
                if word == "ELSE" and (tag != "CASE" or w[head] in {"WHEN","ELSE"}):
                    head = i+1
            elif word == "THEN" and (frames[-1][0] != "CASE" or w[head] == "WHEN") and w[head] != "MERGE":
                head = i+1
            elif word == ";":
                if head < i and w[head] != "END":
                    verb = w[head]
                    if verb in {"WHEN", "ELSE"}:
                        head = next((k+1 for k in range(head, i) if w[k] == "THEN"),
                                    head+1)
                        verb = w[head]
                    if verb == "FORALL":
                        emit(key, "FORALL", head, i)
                        head = next(k for k in range(head, i) if w[k] in {"INSERT","UPDATE","DELETE","MERGE"})
                        verb = w[head]
                    if verb in {"INSERT","DELETE","UPDATE","MERGE","SELECT","FETCH",
                                "COMMIT","ROLLBACK","OPEN","CLOSE","EXIT","RETURN","RAISE","NULL"}:
                        kind = verb
                    elif w[head:head+2] == ["EXECUTE", "IMMEDIATE"]:
                        kind = "dynamic"
                        gaps.append(dict(lines=span(head, i), reason="runtime SQL"))
                    elif ":" in w[head:i]:
                        kind = "assignment"
                    else:
                        kind = "invoke_candidate"
                    emit(key, kind, head, i)
                head = i+1
        raise ValueError("unclosed program")

    top = next(i for i, word in enumerate(w) if word in {"FUNCTION", "PROCEDURE"})
    end = program(top)
    if any(word != "/" for word in w[end:]):
        raise ValueError("expected one source object")
    root = next(iter(units))
    owners = [root]*size
    for key, u in units.items():
        a, b = u["tokens"]
        owners[a:b+1] = [key]*(b-a+1)
    excluded = {u["tokens"][0]+1 for u in units.values()}
    excluded.update(e["tokens"][0]+1 for e in events if e["kind"] == "forward")
    for e in events:
        if e["kind"] == "forward" and e["target"] not in units:
            gaps.append(dict(lines=e["lines"], reason="missing body"))
    for i, word in enumerate(w):
        key = owners[i]
        if word == "UPDATE" and w[i-1] == "THEN":
            emit(key, "merge_update", i, w.index(";", i))
        if word == "SELECT":
            stop = next((k for k in range(i+1, size) if w[k] == ";" or
                         (depth[k] == depth[i] and w[k] in {")","UNION","MINUS","INTERSECT"})), size)
            emit(key, "query", i, stop-1)
        if i in excluded or not identifier(word) or w[i-1] in {".","END"}:
            continue
        scope = key
        while scope and word not in units[scope]["symbols"]:
            scope = units[scope]["parent"]
        if scope and w[i-1] != ".":
            units[scope]["symbols"][word]["uses"].append(i)
        name, after = name_at(w, i)
        parens = after in pairs
        if not parens and w[after:after+1] != [";"]:
            continue
        scope = key
        while scope and scope+"/"+name not in units and name not in units[scope]["symbols"]:
            scope = units[scope]["parent"]
        stop = pairs[after] if parens else after
        if scope and scope+"/"+name in units:
            emit(key, "local_call", i, stop, target=scope+"/"+name)
        elif parens and word == "DECODE":
            emit(key, "DECODE", i, stop, args=[list(arg) for arg in split_args(after, stop)])
        elif parens and w[i-1] != "INTO" and word not in {"WHILE","RECORD","IN","AS","IS","AND","OR","FROM","JOIN","ON","OVER",
                                     "IF","WHEN","ELSIF","BY","NOT","FOR","USING","VALUES",
                                     "NUMBER","VARCHAR2","CHAR","RETURN","THEN","ELSE","SELECT"}:
            emit(key, "collection_candidate" if scope else "function_candidate",
                 i, stop, name=name)

    # A loop index shadows any outer variable of the same name.
    for event in events:
        a, b = event["tokens"]
        if event["kind"] in {"LOOP", "FORALL"} and w[a] in {"FOR", "FORALL"}:
            index = w[a+1]
            event["index"] = index
            event["uses"] = [k for k in range(a+2, b) if w[k] == index and w[k-1] != "."]
            owner = event["unit"]
            while owner:
                symbol = units[owner]["symbols"].get(index)
                if symbol:
                    symbol["uses"] = [k for k in symbol["uses"] if not a <= k <= b]
                owner = units[owner]["parent"]
    events.sort(key=lambda e: (e["tokens"][0], -e["tokens"][1]))
    sequence = Counter()
    active = []
    for event in events:
        a, b = event["tokens"]
        prefix = event["unit"]+":"+event["kind"]
        sequence[prefix] += 1
        event["id"] = prefix+":"+str(sequence[prefix])
        while active and (active[-1]["tokens"][1] < b or active[-1]["tokens"] == [a,b]):
            active.pop()
        event["parent"] = active[-1]["id"] if active else None
        active.append(event)
    ledger = ["blank"]*len(text.splitlines())
    for comment in comments:
        for k in range(comment["line"]-1, comment["line"]+comment["text"].count("\n")):
            ledger[k] = "comment"
    for i, line in enumerate(lines):
        ledger[line-1] = "execution" if line >= units[owners[i]]["begin"] else "declaration"
    runs = []
    for i, label in enumerate(ledger, 1):
        if runs and runs[-1][2] == label:
            runs[-1][1] = i
        else:
            runs.append([i, i, label])
    return dict(source=root, version=version, units=units, structures=events, unresolved=gaps,
                line_ranges=runs, coverage=dict(Counter(ledger)))
