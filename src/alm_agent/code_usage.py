"""Exact scoped code bindings and on-demand bank-wide terminology search."""

from collections import defaultdict, Counter
from difflib import SequenceMatcher
from .refine import rows, impacts, query_blocks


class CodeBook:
    def __init__(self, data, terms=None):
        self.rows = data
        self.terms = terms or {}
        self.by_domain = defaultdict(list)
        self.by_code = defaultdict(list)
        self.children = defaultdict(list)
        self.names = {}
        for i, r in enumerate(data, 2):
            d = r["STND_CD_DMN_NO"]
            self.names[d] = r["STND_CD_DMN_NM"]
            self.by_domain[d].append(i)
            self.by_code[d, r["STND_CD_VAL"]].append(i)
            if r["UPRN_STND_CD_DMN_NO"]:
                self.children[r["UPRN_STND_CD_DMN_NO"], r["UPRN_STND_CD_VAL"]].append(i)

    @classmethod
    def open(cls, root, model):
        return cls(rows(root, model, "codes"), layout_terms(model))

    def search(self, text="", *, value=None, domain=None, similar=False):
        """Substring or lexical candidates. Physical values always use exact equality."""
        q = text.casefold()
        for d in [domain] if domain else self.by_domain:
            labels = self.terms.get(d, ())
            match = any(q in s.casefold() for s in labels)
            for i in self.by_domain.get(d, ()):
                r = self.rows[i - 2]
                if value is not None and r["STND_CD_VAL"] != value:
                    continue
                desc = r["STND_CD_VAL_DESC"].casefold()
                physical = r["STND_CD_DMN_NM"].casefold()
                if (
                    match
                    or q in physical
                    or q in desc
                    or (
                        similar
                        and any(
                            SequenceMatcher(None, q, s.casefold()).ratio() >= 0.7
                            for s in [*labels, physical, desc]
                        )
                    )
                ):
                    yield i, r

    def relations(self, i):
        if not 2 <= i <= len(self.rows) + 1:
            raise IndexError(i)
        r = self.rows[i - 2]
        parent = (r["UPRN_STND_CD_DMN_NO"], r["UPRN_STND_CD_VAL"])
        key = (r["STND_CD_DMN_NO"], r["STND_CD_VAL"])
        return dict(
            parent=list(parent),
            parents=self.by_code.get(parent, []) if all(parent) else [],
            children=self.children.get(key, []),
        )

    def compare(self, domains, value):
        return {
            d: [(i, self.rows[i - 2]["STND_CD_VAL_DESC"]) for i in self.by_code.get((d, value), ())]
            for d in domains
        }

    def meanings(self, d, value, date):
        return [
            dict(
                row=i,
                description=r["STND_CD_VAL_DESC"],
                status=r["BZWK_COM_STCD"],
                period=[r["APLY_STDD"], r["APLY_ENDT"]],
                date_candidate=r["APLY_STDD"] <= date <= r["APLY_ENDT"],
                parent=[r["UPRN_STND_CD_DMN_NO"], r["UPRN_STND_CD_VAL"]],
            )
            for i in self.by_code.get((d, value), ())
            for r in [self.rows[i - 2]]
        ]


def layout_terms(m):
    terms = defaultdict(set)
    for t, table in m["metadata"]["tables"].items():
        for c, col in table["columns"].items():
            if "codes" in col:
                extra = m["layout_fields"][t]["columns"][c]
                terms[col["codes"]].update(
                    s for s in [col["label"], extra["term_label"], extra["domain_label"]] if s
                )
    return {d: sorted(v) for d, v in terms.items()}


def predicates(tree):
    """Report comparisons in their local context, never infer inclusion from an atom."""
    from sqlglot import exp

    for node in tree.walk():
        if isinstance(node, (exp.EQ, exp.NEQ, exp.In, exp.Like)):
            field = node.this
            args = node.expressions if isinstance(node, exp.In) else [node.expression]
            if isinstance(field, exp.Literal) and isinstance(node, (exp.EQ, exp.NEQ)):
                field, args = node.expression, [field]
            if not isinstance(field, exp.Column):
                continue
            if isinstance(node.parent, exp.Update) and node.arg_key == "expressions":
                continue
            context = node.find_ancestor(
                exp.Case, exp.Where, exp.Having, exp.Join, exp.Select, exp.Merge
            )
            role = context.key if context else "expression"
            operator = ("not " if isinstance(node.parent, exp.Not) else "") + node.key
            for v in args:
                if isinstance(v, exp.Literal):
                    yield field, operator, v, role
        elif isinstance(node, exp.Case) and isinstance(node.this, exp.Column):
            for branch in node.args["ifs"]:
                if isinstance(branch.this, exp.Literal):
                    yield node.this, "case", branch.this, "classification"
        elif (
            node.key == "decodecase"
            and node.expressions
            and isinstance(node.expressions[0], exp.Column)
        ):
            for v in node.expressions[1:-1:2]:
                if isinstance(v, exp.Literal):
                    yield node.expressions[0], "decode", v, "classification"


def identity_scope(tree, tables, owner):
    """Allow direct projection and renaming only, across every set-operation arm."""
    from .layout_sql import Statement, exp

    class Direct(Statement):
        def inputs(self, expr, seen=frozenset()):
            value = expr.unalias()
            if isinstance(value, exp.Column) and not value.is_star:
                return self.resolve(value, seen) or {"<unknown>"}
            return {"<derived>"}

    return Direct(tree, tables, owner)


def build(directory, root, base, records, m, requests):
    book = CodeBook.open(root, m)
    if len(book.by_domain) != m["inventory"]["codes"]["domains"]:
        raise ValueError("incomplete domain inventory")
    coded = {
        t + "." + k: c["codes"]
        for t, v in m["metadata"]["tables"].items()
        for k, c in v["columns"].items()
        if "codes" in c
    }
    scope = {}
    for k, ops in m["statement_contracts"].items():
        for op in ops:
            roles = defaultdict(set)
            for f in op["inputs"]:
                if f in coded:
                    roles[f].add("input")
            for w in op["writes"]:
                if w[2] in coded:
                    roles[w[2]].add("write")
                for f in w[3]:
                    if f in coded:
                        roles[f].add("feeds-output")
            for j in op.get("joins", []):
                for pair in j["equalities"]:
                    for f in pair[:2]:
                        if f in coded:
                            roles[f].add("join")
            if roles:
                scope.setdefault(k, {})[op["site"]] = dict(
                    roles={f: [coded[f], sorted(v)] for f, v in roles.items()}, conditions=[]
                )
    basis = m["review"]["image"]["date"]
    matches = set()
    definitions = {}
    for k, op, tree, resolve in query_blocks(directory, base, records, m, scope):
        if op["site"] not in scope[k]:
            continue
        info = scope[k][op["site"]]
        direct_scope = identity_scope(
            tree, m["metadata"]["tables"], records[k]["source"].split(".")[0]
        )
        for col, operator, v, role in predicates(tree):
            targets = resolve(col)
            if len(targets) != 1 or targets[0] not in coded:
                continue
            f = targets[0]
            domain = coded[f]
            value = v.this
            if direct_scope.resolve(col) != {f}:
                info.setdefault("derived", []).append(
                    [
                        col.table,
                        col.name,
                        operator,
                        value,
                        role,
                        f,
                        "string" if v.is_string else "numeric",
                    ]
                )
                continue
            meanings = book.meanings(domain, value, basis)
            for fact in meanings:
                definitions[str(fact["row"])] = fact
            ids = [r["row"] for r in meanings]
            info["conditions"].append(
                [f, operator, value, role, ids, "string" if v.is_string else "numeric"]
            )
            matches.add((domain, f.split(".")[1], value))
    old = {}
    for identity, r in m["exceptions"].items():
        key = r["domain"], r["field"], r["literal"]
        old[identity] = dict(
            status="confirmed-comparison" if key in matches else "not-reconfirmed",
            local=r["local_candidates"],
            marker=r["interpretation"],
        )
    facets = {}
    for rid, edge in m["links"].items():
        relevant = [k for k in edge["logic"] if k in scope]
        if not relevant:
            continue
        roles = defaultdict(set)
        keyed = set()
        for k in relevant:
            for obj in scope[k].values():
                for d, uses in obj["roles"].values():
                    roles[d].update(uses)
                for f, op, v, role, ids, kind in obj["conditions"]:
                    d = coded[f]
                    for i in ids or [None]:
                        desc = definitions[str(i)]["description"] if i else None
                        keyed.add((f, d, op, v, role, i, desc, kind))
        facets[rid] = dict(
            scope=relevant,
            domains={d: [book.names[d], sorted(v)] for d, v in roles.items()},
            comparisons=[list(x) for x in sorted(keyed, key=repr)],
            policy="Preserve literal and domain; description is contextual evidence, not an eligibility override",
        )
        derived = {
            op_id: obj["derived"]
            for k in relevant
            for op_id, obj in scope[k].items()
            if obj.get("derived")
        }
        if derived:
            facets[rid]["local_comparisons"] = derived
    if sum(len(v) for v in book.by_domain.values()) != len(book.rows):
        raise ValueError("lost source rows")
    # Exercise an actual non-layout domain, code lookup and parent-child evidence.
    outside = next(d for d in book.by_domain if d not in book.terms)
    sample = book.by_domain[outside][0]
    s = book.rows[sample - 2]
    if sample not in {
        i for i, _ in book.search(s["STND_CD_VAL_DESC"], domain=outside, value=s["STND_CD_VAL"])
    }:
        raise ValueError("enterprise lookup")
    parents = [i for ids in book.children.values() for i in ids]
    linked = [i for i in parents if book.relations(i)["parents"]]
    for i in linked:
        if any(i not in book.relations(p)["children"] for p in book.relations(i)["parents"]):
            raise ValueError("hierarchy")
    facts = [c for group in scope.values() for item in group.values() for c in item["conditions"]]
    direct = {
        k for k, g in scope.items() if any(c[4] for item in g.values() for c in item["conditions"])
    }
    stats = dict(
        domains=len(book.by_domain),
        rows=len(book.rows),
        parent_refs=len(parents),
        resolved=len(linked),
        linked_domains=len({d for p in facets.values() for d in p["domains"]}),
        all_usage_domains=len(
            {x[0] for g in scope.values() for o in g.values() for x in o["roles"].values()}
        ),
        comparison_domains=len({d for d, _, _ in matches}),
        comparisons=len(facts),
        local=sum(len(o.get("derived", [])) for group in scope.values() for o in group.values()),
        local_rules=sum("local_comparisons" in v for v in facets.values()),
        matched=sum(bool(c[4]) for c in facts),
        official=len(definitions),
        rules=len(facets),
        definitions_in_rules=sum(any(c[5] for c in p["comparisons"]) for p in facets.values()),
        old=Counter(v["status"] for v in old.values()),
    )
    usage = dict(
        scope=scope,
        definitions=definitions,
        exceptions=old,
        as_of=basis,
        source=m["inventory"]["codes"]["sha256"],
        impacts=impacts(requests, direct, "Reference-data-dependent"),
        remaining="Business status policy, effective local mappings and unmatched meanings",
        stats=stats,
    )
    return usage, facets, stats


def main():
    import argparse
    from pathlib import Path
    from .discovery import external_report

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    p.add_argument("sources", type=Path)
    p.add_argument("--term", default="")
    p.add_argument("--domain")
    p.add_argument("--value")
    p.add_argument("--similar", action="store_true")
    p.add_argument("--limit", type=int, default=20)
    a = p.parse_args()
    from .integration import baseline, replay

    out = external_report(a.directory / "phase2")
    _, initial, _ = baseline(a.directory)
    m, _, _, _ = replay(out, initial)
    book = CodeBook.open(external_report(a.sources), m)
    from itertools import islice

    for i, r in islice(
        book.search(a.term, value=a.value, domain=a.domain, similar=a.similar), a.limit
    ):
        print(
            i,
            r["STND_CD_DMN_NO"],
            r["STND_CD_DMN_NM"],
            repr(r["STND_CD_VAL"]),
            r["STND_CD_VAL_DESC"],
            book.relations(i),
        )


if __name__ == "__main__":
    main()
