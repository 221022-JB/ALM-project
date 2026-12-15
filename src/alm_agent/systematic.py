"""Static, version-bound source and call discovery. No database connection."""
from bisect import bisect_right
from collections import Counter, defaultdict
import re

from .knowledge import digest, link
from .plsql import LEX, QQUOTE, name_at, tokenize
from .structure import inventory

BUILTINS = set("""ABS ADD_MONTHS AVG CEIL CHR COUNT DECODE DENSE_RANK EXP FLOOR
GREATEST INSTR LAG LAST_DAY LEAD LEAST LENGTH LN LOWER LPAD MAX MIN MOD
MONTHS_BETWEEN NVL NVL2 POWER RANK RATIO_TO_REPORT REGEXP_REPLACE REPLACE
ROUND ROW_NUMBER RTRIM SQRT STDDEV SUBSTR SUM TO_CHAR TO_DATE TO_NUMBER
TRIM TRUNC UPPER""".split())
NON_CALL = {"EXISTS", "WHERE", "INSERT", "KEEP", "ROLLUP", "VARCHAR", "CASE", "GOTO"}
DML = {"INSERT", "UPDATE", "DELETE", "MERGE", "SELECT", "CURSOR", "dynamic"}
SIGNALS = {
    "calendar": {"ADD_MONTHS", "LAST_DAY", "MONTHS_BETWEEN", "TO_DATE"},
    "precision": {"TRUNC", "ROUND", "FLOOR", "CEIL"},
    "limit": {"LEAST", "GREATEST"},
    "aggregation": {"SUM", "AVG", "MIN", "MAX", "COUNT", "RATIO_TO_REPORT"},
    "sequence": {"LAG", "LEAD", "ROW_NUMBER", "DENSE_RANK", "RANK"},
    "mapping": {"DECODE", "CASE", "NVL", "NVL2"},
    "nonlinear": {"POWER", "EXP", "LN", "SQRT"},
}
STEP = re.compile(r"^\s*--+\s*\[([0-9]+(?:[.-]\w+)*)\]\s*(.*)$")


def lex(source):
    """Keep literals in fingerprints and expressions, unlike structural tokens."""
    source = source.replace("\r\n", "\n").replace("\r", "\n")
    w, lines, _ = tokenize(source)
    values = list(w)
    pos = 0
    for i, word in enumerate(w):
        while True:
            pos = re.compile(r"\s*").match(source, pos).end()
            quoted = QQUOTE.match(source, pos)
            if quoted:
                mark = quoted[1]
                stop = source.find(dict(zip("[{(<", "]})>")).get(mark, mark)+"'", quoted.end())
                if stop < 0:
                    raise ValueError("unterminated literal")
                values[i] = source[pos:stop+2]
                pos = stop+2
                break
            match = LEX.match(source, pos)
            pos = match.end()
            if match[0].startswith(("--", "/*")):
                continue
            if word == "'literal'":
                values[i] = match[0]
            break
    return w, lines, values


def arity(words, start, end):
    if start >= end or words[start] != "(" or start+1 == end:
        return 0
    depth, count = 0, 1
    for token in words[start+1:end]:
        if token == "," and depth == 0:
            count += 1
        depth += (token == "(") - (token == ")")
    return count


def symbols(index):
    result = {}
    for key, u in index["units"].items():
        signature = u["signature"].split()
        args = 0
        if "(" in signature:
            start = signature.index("(")
            stop = len(signature)-1-signature[::-1].index(")")
            args = arity(signature, start, stop)
        result[key] = dict(source=index["source"], lines=u["lines"], signature=u["signature"],
                           arity=args, optional="DEFAULT" in signature or ":" in signature)
    return result


def calls(index, w, programs):
    """Resolve unique definitions only. An unqualified non-local is a candidate."""
    root = index["source"]
    schema = root.rpartition(".")[0]
    found = {}
    rejected = Counter()
    for e in index["structures"]:
        kind = e["kind"]
        if kind not in {"local_call", "function_candidate", "invoke_candidate", "dynamic", "DECODE"}:
            continue
        i, end = e["tokens"]
        name, after = name_at(w, i)
        if kind == "invoke_candidate" and i in found:
            continue
        if kind == "invoke_candidate" and after < end and w[after] == "(":
            # A nested function_candidate or local_call handles this invocation.
            continue
        if kind == "dynamic":
            state, target = "Dynamic or Runtime-dependent", None
        elif kind == "function_candidate" and any(
                w[j] == "INTO" and name_at(w, j+1)[1] == i and w[j-1] == "INSERT"
                for j in range(max(1, i-5), i)):
            rejected["insert alias"] += 1
            continue
        elif name in NON_CALL or w[after:after+3] == ["(", "+", ")"]:
            rejected[name if name in NON_CALL else "outer join"] += 1
            continue
        elif kind == "invoke_candidate" and name.endswith(".DELETE"):
            rejected["collection mutation"] += 1
            continue
        else:
            target = e.get("target")
            args = arity(w, after, end)
            if target:
                state = "Resolved Local"
            elif name.endswith((".NEXT", ".PRIOR", ".EXISTS")) and any(
                    name.split(".")[0] in index["units"][k]["symbols"]
                    for k in index["units"] if e["unit"] == k or e["unit"].startswith(k+"/")):
                state, target = "Resolved Built-in", "oracle:collection."+name.split(".")[-1]
            elif name in BUILTINS:
                state, target = "Resolved Built-in", "oracle:"+name
            elif name in programs and "." in name:
                state, target = "Resolved Cross-source", name
            elif "." not in name and schema+"."+name in programs:
                state = "Ambiguous"
            elif "." in name:
                state = "External Dependency"
            else:
                state = "Unresolved"
            if target in programs:
                p = programs[target]
                if args != p["arity"] and not (p["optional"] and args < p["arity"]):
                    state = "Ambiguous"
            if kind == "function_candidate" and w[end+1:end+2] == ["AS"] and state == "Unresolved":
                rejected["query alias"] += 1
                continue
        row = dict(caller=e["unit"], site=e["id"], lines=e["lines"], name=name,
                   state=state, target=target, logic=e["logic"])
        if state == "Ambiguous":
            row["candidate"] = target or schema+"."+name
            row["target"] = None
        if kind != "dynamic":
            row["arity"] = args
        found[i] = row
    packages = {r["name"].split(".")[0] for r in found.values() if r["state"] == "External Dependency"}
    for e in index["structures"]:
        if e["kind"] not in {"variable", "assignment", "RETURN"}:
            continue
        a, b = e["tokens"]
        if b-a >= 3 and w[b-2] == "." and w[b-4:b-3] in (["="], ["RETURN"]):
            name = ".".join((w[b-3], w[b-1]))
            if w[b-3] not in packages:
                continue
            found[b-3] = dict(caller=e["unit"], site=e["id"], lines=e["lines"],
                              name=name, state="Ambiguous", target=None, logic=e["logic"],
                              reason="package member without parentheses; function or value")
    return list(found.values()), dict(rejected)


def boundaries(index, source):
    """Source partitions at routine and processing-step boundaries, never inside DML."""
    root = index["source"]
    rows = source.splitlines()
    starts = {1: ("header", "")}
    protected = set()
    for e in index["structures"]:
        if e["kind"] in DML | {"assignment", "query"}:
            lo, hi = e["lines"]
            protected.update(range(lo+1, hi+1))
    for key, u in index["units"].items():
        lo, hi = u["lines"]
        if key != root:
            starts[lo] = ("routine", "")
            if hi < len(rows):
                starts.setdefault(hi+1, ("between", ""))
        else:
            starts[u["begin"]] = ("main", "")
    substeps = re.compile(r"^\s*--+\s*(\d{3})\.\s*(.*)$")
    for n, text in enumerate(rows, 1):
        m = substeps.match(text)
        if m and n not in protected and any(
                u["kind"] == "PROCEDURE" and u["begin"] < n < u["lines"][1]
                for u in index["units"].values()):
            starts[n] = ("step-"+m[1], m[2].strip())
        m = STEP.match(text)
        if m and n > index["units"][root]["begin"] and n not in protected:
            starts[n] = ("step-"+m[1], m[2].strip())
    for e in index["structures"]:
        if e["kind"] == "handler_section" and e["unit"] == root:
            starts[e["lines"][0]] = ("exceptions", "")
    ordered = sorted(starts)
    for lo, end in zip(ordered, ordered[1:]+[len(rows)+1]):
        if lo >= end:
            continue
        units = [key for key, u in index["units"].items() if u["lines"][0] <= lo <= u["lines"][1]]
        yield lo, end-1, max(units, key=len, default=root), *starts[lo]


def clauses(w, a, b):
    """Return source offsets for relational expressions, preserving nested levels."""
    marks, depth = [], 0
    for i in range(a, b+1):
        tok = w[i]
        pair = w[i:i+2]
        if tok == "(":
            depth += 1
        elif tok == ")":
            depth -= 1
        if tok in {"SELECT", "WHERE", "FROM", "JOIN", "ON", "HAVING", "SET", "VALUES",
                   "UNION", "MINUS", "INTERSECT", "INTO", "USING"} or pair in (
                       ["GROUP", "BY"], ["ORDER", "BY"], ["PARTITION", "BY"]):
            marks.append((tok, i, depth))
    result = []
    for j, (tag, i, depth) in enumerate(marks):
        end = next((p for _, p, d in marks[j+1:] if d <= depth), b+1)
        level = depth
        for pos in range(i, end):
            level += (w[pos] == "(") - (w[pos] == ")")
            if level < depth or w[pos] == ";":
                end = pos
                break
        result.append([tag, i, end-1, depth])
    return result


def decompose(index, source, tokens, prior, relations):
    """Generate unapproved logic records. Never promote static observations to validation."""
    w, lines, values = tokens
    root = index["source"]
    logic, occurrences = {}, Counter()
    for lo, hi, unit, stem, title in boundaries(index, source):
        anchor = unit+":"+stem
        occurrences[anchor] += 1
        key = "logic:"+anchor+":"+str(occurrences[anchor])
        a, b = bisect_right(lines, lo-1), bisect_right(lines, hi)
        ev = [e for e in index["structures"] if lo <= e["lines"][0] <= hi]
        features = set(w[a:b])
        signals = [name for name, terms in SIGNALS.items() if features & terms]
        ops, mutations = [], []
        for e in ev:
            i, j = e["tokens"]
            if e["kind"] in DML:
                ops.append(dict(site=e["id"], clauses=clauses(w, i, j)))
            if e["kind"] == "assignment":
                lhs = "".join(w[i:next((k for k in range(i,j) if w[k]==":"), j)])
                if not re.match(r"^(V_JOBLOG\.|V_EXEC_STEP$|V_SQLERRM$|V_ERRM$|OUT_ERR)", lhs):
                    mutations.append([lhs, e["id"]])
        refs = [r["id"] for r in prior if any(x <= hi and y >= lo for x, y in r["source_ranges"])]
        io = defaultdict(set)
        for r in relations:
            if lo <= r["line"] <= hi:
                io[r["role"]].add(r["name"])
        status = "Partially Reviewed" if refs else "Discovered"
        reason = ""
        if not features:
            reason = "comment or whitespace only"
        elif stem == "exceptions" and not ops and not mutations:
            reason = "error reporting and transaction control"
        elif not (ops or mutations or refs or io or features & {"RETURN", "LOOP", "IF", "CASE"}
                  or any(e["kind"] in {"invoke_candidate","local_call"} for e in ev)):
            reason = "declaration or technical context; retain initializers"
        if reason and not refs:
            status = "Not Applicable"
        logic[key] = dict(kind="logic", source=root, unit=unit, ranges=[[lo,hi]], review=status,
                          reason=reason, title=title, signals=signals, rules=refs, refs=[root]+refs,
                          token_digest=digest(values[a:b]), io={k:sorted(t) for k,t in io.items()},
                          operations=ops, state=mutations,
                          controls=[e["id"] for e in ev if e["kind"] in {
                              "branch","LOOP","EXIT","RETURN","RAISE","handler_section",
                              "COMMIT","ROLLBACK","FORALL","FETCH","DECODE","dynamic"}])
    index["line_review"] = link(index, logic)
    return logic


def enrich(logic, index, tokens):
    """Attach structured observations. Direct source remains authoritative."""
    w, lines, values = tokens
    events = {e["id"]: e for e in index["structures"]}
    for key, item in logic.items():
        lo, hi = item["ranges"][0]
        def code(a, b):
            return " ".join(values[a:b+1])

        for op in item["operations"]:
            event = events[op["site"]]
            op["kind"] = event["kind"]
            op["conditions"] = [[tag, level, code(start, end)] for tag, start, end, level
                                in op["clauses"] if tag in {"WHERE","HAVING","ON","GROUP","ORDER","PARTITION"}]
            # Expressions stay in order. Parent query and its children have separate depths.
            op["expressions"] = [[level, code(start, end)] for tag, start, end, level
                                 in op["clauses"] if tag in {"SELECT","SET","VALUES"}]
            op["targets"] = [code(start, end) for tag, start, end, _ in op["clauses"] if tag=="INTO"]
        item["assignments"] = [code(*events[site]["tokens"]) for _, site in item["state"]]
        item["branches"] = []
        for site in item["controls"]:
            e = events[site]
            a, b = e["tokens"]
            if e["kind"] == "branch":
                stop = next((i for i in range(a,b+1) if w[i]=="THEN"), b)
                item["branches"].append([site, code(a, a if w[a]=="ELSE" else stop)])
            elif e["kind"] in {"RETURN","RAISE","EXIT","DECODE","dynamic"}:
                item["branches"].append([site, code(a,b)])
        item["enclosing"] = [e["id"] for e in events.values() if e["kind"] in
                             {"IF","LOOP","branch","CASE","FORALL"} and e["lines"][0]<lo<=e["lines"][1]]
        if item["review"] == "Not Applicable":
            item["role"] = "support"
        elif item["operations"] or item["state"] or item["rules"] or item["unit"] != index["source"]:
            item["role"] = "calculation candidate"
        else:
            item["role"] = "control or call"
        item["binding"] = "lexical; use source token ranges for exact SQL and literals"


def fingerprints(index, tokens):
    """Include constants. Equal normalized bodies are reuse candidates, not merged rules."""
    _, _, values = tokens
    return {k: digest(values[u["tokens"][0]:u["tokens"][1]+1])
            for k,u in index["units"].items() if u["parent"]}


def locate_issue(group, keys, refs, evidence, requires, stages):
    return dict(category=group, subject=keys, refs=sorted(set(refs)), observed=evidence,
                trigger=requires, blocks=stages,
                state="Open" if group=="Source-resolvable" else "Deferred")
