"""Resolve stored Oracle statement spans against the supplied layout, offline."""

from collections import defaultdict
from hashlib import sha256
import re
from zipfile import ZipFile

from sqlglot import exp, parse_one
from sqlglot.errors import ParseError
from sqlglot.optimizer.scope import traverse_scope

from .full import read
from .knowledge import digest
from .systematic import lex


def statements(directory, base, records):
    """Use existing event IDs, token bounds and logic partitions, including pilot scopes."""
    index = {k: r["index"] for k, r in records.items() if r["kind"] == "source" and "index" in r}
    v4 = directory / "monthly-v4"
    for ref in read(v4 / "catalog.json.gz")["batches"]:
        batch = read(v4 / ref["file"])
        if digest(batch) != ref["digest"]:
            raise ValueError("changed statement index")
        index.update(batch["sources"])
    files = {f["member"]: f for f in read(directory / "monthly-phase1-v1.json")["files"]}
    spans = defaultdict(dict)
    for k, r in records.items():
        if r["kind"] == "logic":
            for lo, hi in r["ranges"]:
                spans[r["source"]].update(dict.fromkeys(range(lo, hi + 1), k))
    with ZipFile(directory.parent / "legacy/monthly_sp/monthly_sp.zip") as archive:
        for p in base["procedures"]:
            source, member = p["procedure_id"], p["file"]
            raw = archive.read(member)
            if sha256(raw).hexdigest() != p["sha256"] or files[member]["sha256"] != p["sha256"]:
                raise ValueError("source changed")
            words, lines, values = lex(raw.decode(files[member]["encoding"]))
            covered = set()
            symbols = {key for u in index[source]["units"].values() for key in u["symbols"]}
            events = index[source]["structures"]
            for event in events:
                kind = event["kind"]
                if kind not in {
                    "INSERT",
                    "SELECT",
                    "MERGE",
                    "UPDATE",
                    "DELETE",
                    "CURSOR",
                    "dynamic",
                    "OPEN",
                }:
                    continue
                i, j = event["tokens"]
                if kind in {"CURSOR", "OPEN"}:
                    i = next((k for k in range(i, j) if words[k] in ("SELECT", "WITH")), j)
                    if i == j:
                        continue
                sql = " ".join(values[i:j])
                if lines[i] < event["lines"][0] or lines[j] != event["lines"][1]:
                    raise ValueError("span mismatch")
                covered.update(range(i, j + 1))
                yield event, spans[source][event["lines"][0]], sql, symbols
            # Implicit FOR cursors and EXISTS predicates have no standalone DML event.
            for i, w in enumerate(words):
                if w != "SELECT" or i in covered:
                    continue
                if words[i - 1] != "(":
                    raise ValueError("unknown embedded query boundary")
                depth = 1
                for j in range(i, len(words)):
                    depth += (words[j] == "(") - (words[j] == ")")
                    if depth == 0:
                        break
                if depth:
                    raise ValueError("unclosed embedded query")
                event = dict(
                    id=f"{source}:embedded:{i}", kind="embedded", lines=[lines[i], lines[j]]
                )
                yield event, spans[source][lines[i]], " ".join(values[i:j]), symbols
                covered.update(range(i, j))
            # Record declarations and collection writes are a different contract from SELECT.
            yield None, source, (words, lines, events, spans[source]), symbols


def parse_sql(sql):
    # Rejoin operators split by the phase-one PL/SQL lexer outside quoted strings.
    def join(m):
        return m[0] if m[0][0] in ("'", '"') else m[0].replace(" ", "")

    sql = re.sub(r"""'(?:''|[^'])*'|"(?:""|[^"])*"|[<>!] =|< >|\| \||\d+ \. \d+""", join, sql)
    return parse_one(sql, read="oracle")


def parse_statement(sql):
    """Normalize only the Oracle forms unsupported by this parser. Never emit executable SQL."""
    if sql.startswith("INSERT "):
        sql = re.sub(r"^(INSERT INTO (?:\w+ \. )?\w+) \w+ \(", r"\1 (", sql)
    try:
        return parse_sql(sql)
    except ParseError:
        if not sql.startswith("MERGE "):
            raise
        # A trailing Oracle UPDATE WHERE restricts this arm only, never the ON key.
        from sqlglot import Tokenizer

        tokens = Tokenizer().tokenize(sql)
        depth = 0
        arm = where = None
        for token in tokens:
            depth += (token.token_type.name == "L_PAREN") - (token.token_type.name == "R_PAREN")
            if (
                depth == 0
                and sql[token.start :].startswith("WHEN MATCHED THEN UPDATE")
                and arm is None
            ):
                arm = token.start
            if depth == 0 and token.text == "WHERE" and arm is not None:
                where = token.start
                break
        if where is None or not sql[arm:].startswith("WHEN MATCHED THEN UPDATE"):
            raise
        tail = sql.find(" WHEN NOT MATCHED ", where)
        tail = len(sql) if tail < 0 else tail
        return parse_sql(
            sql[:arm]
            + "WHEN MATCHED AND ("
            + sql[where + 5 : tail]
            + ") "
            + sql[arm + len("WHEN MATCHED ") : where]
            + sql[tail:]
        )


def primary_key(table):
    return [c for i, c in sorted((int(v["pk"]), c) for c, v in table["columns"].items() if v["pk"])]


def name(node):
    return node.name if node and node.args.get("quoted") else node.name.upper()


def block(node):
    return node.find_ancestor(exp.Select, exp.SetOperation)


def operators(expression):
    return sorted(
        {
            x.key
            for x in expression.walk()
            if isinstance(x, (exp.AggFunc, exp.Binary, exp.Func, exp.Window))
        }
    )


class Statement:
    """One namespace per query block. Keep unknown or competing sources unresolved."""

    def __init__(self, tree, tables, owner):
        self.tree, self.tables, self.owner = tree, tables, owner
        self.cache = {}
        self.unresolved, self.external, self.used = set(), set(), set()
        self.bindings, self.reads = set(), set()
        self.target = None
        self.blocks = list(tree.find_all(exp.Select))
        self.environments = {None: {}}
        for scope in traverse_scope(tree):
            query = scope.expression
            if isinstance(query, exp.Select):
                env = self.environments[id(query)] = {}
                for alias, (_, obj) in scope.selected_sources.items():
                    env[alias.upper()] = self.source(obj)
        if isinstance(tree, (exp.Insert, exp.Update, exp.Delete, exp.Merge)):
            target = tree.this
            if isinstance(target, exp.Schema):
                target = target.this
            self.target = self.source(target)
            if not isinstance(tree, exp.Insert):
                self.environments[None][target.alias_or_name.upper()] = self.target
        if isinstance(tree, exp.Merge):
            using = tree.args["using"]
            self.environments[None][using.alias_or_name.upper()] = self.source(using)

    def source(self, obj):
        if isinstance(obj, exp.Table):
            t = name(obj)
            if t == "DUAL":
                return ""
            if (obj.db and obj.db.upper() != self.owner) or t not in self.tables:
                self.external.add(".".join(filter(None, [obj.db, t])))
                return None
            self.used.add(t)
            return t
        return obj.this if isinstance(obj, exp.Subquery) else obj.expression

    def physical(self, src, field, seen):
        if src is None:
            return None
        if isinstance(src, str):
            if not src or field not in self.tables[src]["columns"]:
                return False
            return {src + "." + field}
        if id(src) in seen:
            return None
        positions = [i for i, v in enumerate(src.selects) if v.alias_or_name.upper() == field]
        stars = [v for v in src.selects if v.is_star]
        if stars and isinstance(src, exp.SetOperation):
            # The ordinal expansion of '*' agrees only for the same physical source
            # in every arm, with identical surrounding projection names.
            patterns = []
            refs = set()
            for branch in leaves(src):
                env = self.environments.get(id(branch), {})
                pattern = []
                for item in branch.selects:
                    if item.is_star:
                        alias = getattr(item, "table", "").upper()
                        table = (
                            env.get(alias)
                            if alias
                            else (next(iter(env.values())) if len(env) == 1 else None)
                        )
                        if not isinstance(table, str) or not table:
                            return None
                        pattern.append(("*", table))
                    else:
                        pattern.append(("name", item.alias_or_name.upper()))
                patterns.append(pattern)
                sources = self.physical(branch, field, seen | {id(src)})
                if not isinstance(sources, set):
                    return None
                refs.update(sources)
            return refs if all(x == patterns[0] for x in patterns) else None
        if stars and isinstance(src, exp.Select):
            projected = [
                self.resolve_field(src, getattr(x, "table", "").upper(), field, seen | {id(src)})
                for x in stars
            ]
            if None in projected:
                return None
            hits = [v for v in projected if isinstance(v, set)]
            if len(hits) + len(positions) > 1:
                return None
            if hits:
                return hits[0]
            if positions:
                return self.inputs(src.selects[positions[0]], seen | {id(src)})
            return False
        if len(positions) != 1:
            return None if positions or stars else False
        n = positions[0]
        refs = set()
        for branch in leaves(src):
            if n >= len(branch.selects) or any(x.is_star for x in branch.selects[: n + 1]):
                return None
            refs.update(self.inputs(branch.selects[n], seen | {id(src)}))
        return refs

    def resolve_field(self, query, alias, field, seen):
        env = self.environments.get(id(query) if query is not None else None, {})
        if alias:
            if alias in env:
                return self.physical(env[alias], field, seen)
            if query is not None:
                parent = block(query)
                while isinstance(parent, exp.SetOperation):
                    parent = block(parent)
                return self.resolve_field(parent, alias, field, seen)
            return None
        matches = [self.physical(t, field, seen) for t in env.values()]
        known = [v for v in matches if isinstance(v, set)]
        if len(known) == 1 and None not in matches:
            return known[0]
        if not known and matches and all(v is False for v in matches):
            return False
        return None

    def resolve(self, col, seen=frozenset()):
        if id(col) in self.cache:
            return self.cache[id(col)]
        field, alias = name(col), col.table.upper()
        query = block(col)
        refs = self.resolve_field(query, alias, field, seen)
        if not isinstance(refs, set):
            env = self.environments.get(id(query) if query is not None else None, {})
            if refs is False and alias:
                reason = "absent"
            elif not alias:
                reason = "unqualified-or-variable"
            elif alias not in env:
                reason = "outer-or-record"
            elif env[alias] is None:
                reason = "external-layout"
            else:
                reason = "derived-or-ambiguous"
            self.unresolved.add((alias, field, reason))
            refs = set()
        if refs:
            self.reads.update(refs)
            self.bindings.add((self.position(query), alias, field, tuple(sorted(refs))))
        self.cache[id(col)] = refs
        return refs

    def position(self, query):
        return next((i for i, v in enumerate(self.blocks) if v is query), -1)

    def inputs(self, expr, seen=frozenset()):
        return {
            r
            for c in expr.find_all(exp.Column)
            if not c.is_star and not c.find_ancestor(exp.Into)
            for r in self.resolve(c, seen)
        }

    def analyse(self):
        writes = []
        excluded = set()
        for branch, n, field, expr in outputs(self.tree, self.tables.get(self.target)):
            if isinstance(field, exp.Column):
                excluded.add(id(field))
            col = name(field) if isinstance(field, exp.Expression) else field
            if not self.target or col not in self.tables[self.target]["columns"]:
                self.unresolved.add((self.target or "", col, "target"))
                continue
            sources = sorted(self.inputs(expr))
            dest = self.target + "." + col
            flags = []
            direct = expr.unalias()
            if isinstance(direct, exp.Column) and len(sources) == 1:
                st, sc = sources[0].split(".")
                src = self.tables[st]["columns"][sc]
                tgt = self.tables[self.target]["columns"][col]
                if src["term"] == tgt["term"]:
                    flags.append("shared-term")
                    if src["label"] != tgt["label"] or src["domain"] != tgt["domain"]:
                        flags.append("context-difference")
                if signature(src) != signature(tgt):
                    flags.append("compare-shape")
            elif isinstance(direct, exp.Null):
                flags.append("explicit-null")
            writes.append([branch, n, dest, sources, operators(expr), flags])
        for c in self.tree.find_all(exp.Column):
            if id(c) not in excluded and not c.is_star and not c.find_ancestor(exp.Into):
                self.resolve(c)
        groups = []
        for i, q in enumerate(self.blocks):
            group = q.args.get("group")
            if group:
                groups.append(
                    [i, [[sorted(self.inputs(x)), operators(x)] for x in group.expressions]]
                )
        joins = self.joins()
        return dict(
            tables=sorted(self.used),
            external=sorted(self.external),
            bindings=[[i, a, c, list(r)] for i, a, c, r in sorted(self.bindings)],
            unresolved=[list(v) for v in sorted(self.unresolved)],
            inputs=sorted(self.reads),
            writes=writes,
            groups=groups,
            joins=joins,
        )

    def joins(self):
        pairs = defaultdict(list)
        predicates = list(self.tree.find_all(exp.Where, exp.Join))
        if isinstance(self.tree, exp.Merge):
            predicates.append(self.tree.args["on"])
        for pred in predicates:
            if isinstance(pred, exp.Join):
                pred = pred.args.get("on")
                if pred is None:
                    continue
            q = block(pred)
            for eq in pred.find_all(exp.EQ):
                if block(eq) is not q:
                    continue
                x, y = eq.this, eq.expression
                if not isinstance(x, exp.Column) or not isinstance(y, exp.Column):
                    continue
                if not x.table or not y.table or x.table.upper() == y.table.upper():
                    continue
                if len(self.resolve(x)) != 1 or len(self.resolve(y)) != 1:
                    continue
                left, right = sorted((x, y), key=lambda c: c.table.upper())
                u, v = next(iter(self.resolve(left))), next(iter(self.resolve(right)))
                a, b = u.split(".")[0], v.split(".")[0]
                env = self.environments.get(id(q) if q is not None else None, {})
                direct = env.get(left.table.upper()) == a and env.get(right.table.upper()) == b
                keys = (self.position(q), left.table.upper(), right.table.upper(), a, b, direct)
                pairs[keys].append(
                    [
                        u,
                        v,
                        bool(x.args.get("join_mark") or y.args.get("join_mark")),
                        bool(eq.find_ancestor(exp.Or, exp.Not)),
                    ]
                )
        results = []
        for (i, x, y, a, b, direct), keys in pairs.items():
            missing = []
            for n, t in enumerate([a, b]):
                cols = {k[n].split(".")[1] for k in keys if not k[3] and direct}
                missing.append(sorted(set(primary_key(self.tables[t])) - cols))
            results.append(
                dict(
                    block=i, aliases=[x, y], equalities=keys, direct=direct, pk_not_in_pairs=missing
                )
            )
        return results


def signature(col):
    return [col[k] for k in ("type", "length", "scale")]


def leaves(query):
    if isinstance(query, exp.SetOperation):
        yield from leaves(query.left)
        yield from leaves(query.right)
    elif isinstance(query, exp.Subquery):
        yield from leaves(query.this)
    else:
        yield query


def outputs(tree, target):
    if isinstance(tree, exp.Insert):
        if isinstance(tree.this, exp.Schema):
            fields = tree.this.expressions
        elif target and sorted(c.get("ordinal", 0) for c in target["columns"].values()) == list(
            range(1, len(target["columns"]) + 1)
        ):
            fields = sorted(target["columns"], key=lambda c: target["columns"][c]["ordinal"])
        else:
            return
        for branch, select in enumerate(leaves(tree.expression)):
            if isinstance(select, exp.Values):
                rows = [x.expressions for x in select.expressions]
            else:
                rows = [select.selects]
            for row in rows:
                if len(fields) != len(row) or any(x.is_star for x in row):
                    continue
                for i, (field, expr) in enumerate(zip(fields, row), 1):
                    yield branch, i, field, expr
    elif isinstance(tree, exp.Update):
        for i, assignment in enumerate(tree.expressions, 1):
            yield 0, i, assignment.this, assignment.expression
    elif isinstance(tree, exp.Merge):
        for branch, when in enumerate(tree.args["whens"].expressions):
            action = when.args["then"]
            if isinstance(action, exp.Update):
                for _, i, field, expr in outputs(action, target):
                    yield branch, i, field, expr
            elif isinstance(action, exp.Insert) and action.this and action.expression:
                if len(action.this.expressions) == len(action.expression.expressions):
                    for i, (field, expr) in enumerate(
                        zip(action.this.expressions, action.expression.expressions), 1
                    ):
                        yield branch, i, field, expr


def records_in_source(source, tokens, tables, bindings):
    """Only qualified layout %ROWTYPE declarations supply a record shape."""
    words, lines, events, spans = tokens
    types, names = defaultdict(set), defaultdict(set)
    owner = source.split(".")[0]
    for i, word in enumerate(words):
        if word != "ROWTYPE" or words[i - 1] != "%" or words[i - 3] != "." or words[i - 4] != owner:
            continue
        table = words[i - 2]
        if table not in tables:
            continue
        if words[i - 7 : i - 4] == ["IS", "TABLE", "OF"]:
            types[words[i - 8]].add(table)
        else:
            names[words[i - 5]].add(table)
        yield (
            spans[lines[i]],
            dict(
                site=f"{source}:rowtype:{i}",
                lines=[lines[i], lines[i]],
                kind="record",
                tables=[table],
                inputs=[],
                writes=[],
            ),
        )
    for i, word in enumerate(words):
        if word in types and words[i + 1] == ";":
            names[words[i - 1]].update(types[word])
    records = {k: next(iter(v)) for k, v in names.items() if len(v) == 1}
    for event in events:
        if event["kind"] != "assignment":
            continue
        i, j = event["tokens"]
        lhs = words[i:j]
        if len(lhs) < 5 or lhs[0] not in records or ":" not in lhs:
            continue
        pos = lhs.index(":")
        table = records[lhs[0]]
        if lhs[pos - 2] != "." or lhs[pos - 1] not in tables[table]["columns"]:
            continue
        out = table + "." + lhs[pos - 1]
        refs = sorted(
            {
                records[words[k]] + "." + words[k + 2]
                for k in range(i + pos + 2, j - 2)
                if words[k] in records
                and words[k + 1] == "."
                and words[k + 2] in tables[records[words[k]]]["columns"]
            }
        )
        yield (
            spans[lines[i]],
            dict(
                site=event["id"],
                lines=event["lines"],
                kind="assignment",
                tables=sorted({table} | {v.split(".")[0] for v in refs}),
                inputs=refs,
                writes=[[0, 1, out, refs, [], ["record-field"]]],
            ),
        )
    bindings.update(records)


def resolve_all(directory, base, records, tables, previous=None):
    result = defaultdict(list)
    pending = []
    reusable = {
        op["site"]: op
        for group in (previous or {}).values()
        for op in group
        if not op.get("record_copy")
        and not op.get("record_unknown")
        and not any(r[2] == "derived-or-ambiguous" for r in op.get("unresolved", []))
    }
    for event, key, sql, symbols in statements(directory, base, records):
        if not event:
            bindings = {}
            for k, r in records_in_source(key, sql, tables, bindings):
                if r["kind"] == "assignment" and not any(
                    r["writes"][0][2].split(".")[0] == t for _, _, t in pending
                ):
                    continue
                result[k].append(r)
            for record, alias, target in pending:
                if bindings.get(alias) == target and target in tables:
                    record["record_copy"] = target
                else:
                    record["record_unknown"] = alias
            pending.clear()
            continue
        if event["id"] in reusable:
            result[key].append(reusable[event["id"]])
            continue
        kind = event["kind"]
        row = dict(site=event["id"], lines=event["lines"], kind=kind)
        result[key].append(row)
        if kind == "dynamic":
            row.update(tables=[], inputs=[], writes=[], runtime_sql=True)
            continue
        tree = parse_statement(sql)
        scope = Statement(tree, tables, records[key]["source"].split(".")[0])
        row.update(scope.analyse())
        if scope.target:
            row["target"] = scope.target
        if kind == "INSERT" and not row["writes"]:
            match = re.search(r" VALUES (\w+) \( \w+ \)$", sql)
            if match:
                pending.append((row, match[1], scope.target))
            else:
                row["projection_unknown"] = True
        binds = symbols | {"SYSTIMESTAMP", "SYSDATE", "LEVEL", "ROWNUM", "ROWID", "SQL", "USER"}
        row["variables"] = [r for r in row["unresolved"] if (r[0] or r[1]) in binds]
        row["unresolved"] = [r for r in row["unresolved"] if r not in row["variables"]]
    return dict(result)
