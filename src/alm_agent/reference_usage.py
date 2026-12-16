"""Class and alias scoped configuration dependencies; no customer payload replication."""

from collections import Counter, defaultdict
from .full import read
from .knowledge import digest
from .refine import rows, impacts, query_blocks
from .semantic import satisfies


def duplicate_groups(data, ids, keys):
    """Candidate fanout before remaining predicates, not actual joined counts."""
    if not keys:
        return None
    counts = Counter(tuple(data[i - 2][k] for k in keys) for i in ids)
    return sum(n > 1 for n in counts.values())


def roles(tree, table):
    from sqlglot import exp

    result = defaultdict(list)
    for q in list(tree.find_all(exp.Select)) + ([tree] if isinstance(tree, exp.Update) else []):
        sources = [
            t
            for t in q.find_all(exp.Table)
            if t.name.upper() == table and t.find_ancestor(exp.Select, exp.Update) is q
        ]
        for source in sources:
            alias = source.alias_or_name.upper()
            cols = [
                c
                for c in q.find_all(exp.Column)
                if c.find_ancestor(exp.Select, exp.Update) is q
                and (c.table.upper() == alias or (not c.table and len(sources) == 1))
            ]
            groups = set()
            uses = defaultdict(set)
            for col in cols:
                field = col.name.upper()
                if not field.startswith(("COM_INFO", "REF_AMT", "UZ_YN", "MRK_SER")):
                    continue
                p = col.parent
                if field == "COM_INFO_CLSS_ID" and isinstance(p, exp.EQ):
                    if isinstance(p.expression, exp.Literal):
                        groups.add(p.expression.this)
                if isinstance(p, exp.EQ) and isinstance(p.parent, exp.Update) and p.this is col:
                    uses[field].add("state-write")
                elif isinstance(p, exp.EQ) and all(
                    isinstance(x, exp.Column) for x in (p.this, p.expression)
                ):
                    other = p.expression if p.this is col else p.this
                    if other.name.upper().startswith(("V_", "IN_")):
                        uses[field].add("parameter-filter")
                    else:
                        uses[field].add("match:" + other.name.upper())
                elif col.find_ancestor(exp.Where, exp.Join, exp.Having):
                    uses[field].add("filter")
                else:
                    uses[field].add("project")
                node = col
                while node is not q and node is not None:
                    if isinstance(node, exp.Alias):
                        uses[field].add("as:" + node.alias)
                    if isinstance(
                        node, (exp.Mul, exp.Div, exp.Sum, exp.Case, exp.Coalesce, exp.Order)
                    ):
                        uses[field].add(node.key)
                    node = node.parent
            for key in groups:
                where = q.args.get("where")
                restrictions = defaultdict(set)
                if where and not where.find(exp.Or, exp.Not):
                    for eq in where.find_all(exp.EQ):
                        if (
                            isinstance(eq.this, exp.Column)
                            and eq.this in cols
                            and isinstance(eq.expression, exp.Literal)
                            and eq.this.name.upper() in {"COM_INFO_ITEM_ID1", "UZ_YN"}
                        ):
                            restrictions[eq.this.name.upper()].add(eq.expression.this)
                result[key].append(
                    dict(
                        alias=alias,
                        restrictions={k: sorted(v) for k, v in restrictions.items()},
                        fields={k: sorted(v) for k, v in uses.items()},
                    )
                )
    return result


def build(directory, root, base, records, m, requests):
    data = rows(root, m, "reference")
    review = read(directory / "phase2/reference-review-006.json")
    table = m["review"]["reference_table"]
    candidates = m["metadata"]["reference"]
    targets = {
        k for k, ops in m["statement_contracts"].items() if any(table in o["tables"] for o in ops)
    }
    relations = defaultdict(list)
    for k, op, tree, resolve in query_blocks(directory, base, records, m, targets):
        if table not in op["tables"]:
            continue
        groups = roles(tree, table)
        for group, uses in groups.items():
            if group not in candidates:
                continue
            for use in uses:
                use["scope_rows"] = [
                    i
                    for i in candidates[group]["rows"]
                    if satisfies(data[i - 2], use["restrictions"])
                ]
            derived = [w[2] for w in op["writes"] if any(x.startswith(table + ".") for x in w[3])]
            joins = [
                pair
                for j in op["joins"]
                for pair in j["equalities"]
                if any(x.startswith(table + ".") for x in pair[:2])
            ]
            relations[k].append(
                dict(
                    site=op["site"],
                    group=group,
                    uses=uses,
                    statement_outputs=sorted(set(derived)),
                    join_candidates=joins,
                )
            )
    used = set()
    rules_by_class = defaultdict(set)
    filters = {}
    for key, old in m["logic"].items():
        if not old["reference"]:
            continue
        ops = records[key].get("operations", [])
        for oi, ci, alias, g, fields, hits in old["reference_filters"]:
            selected = [i for i in candidates[g]["rows"] if satisfies(data[i - 2], fields)]
            if selected != hits:
                raise ValueError("lost reference condition")
            used.update(hits)
            site = ops[oi]["site"]
            relevant = [r for r in relations[key] if r["site"] == site and r["group"] == g]
            keys = sorted(
                {
                    f
                    for r in relevant
                    for u in r["uses"]
                    if not alias or u["alias"] == alias
                    for f, roleset in u["fields"].items()
                    if any(v.startswith("match:") for v in roleset)
                }
            )
            filters.setdefault(key, []).append(
                dict(
                    site=site,
                    clause=ci,
                    alias=alias,
                    group=g,
                    key_candidates=keys,
                    duplicates=duplicate_groups(data, hits, keys),
                    rows=len(hits),
                    usage_required="UZ_YN" in fields,
                )
            )
    facets = {}
    for rid, edge in m["links"].items():
        keys = [k for k in edge["logic"] if m["logic"][k]["reference"] or relations.get(k)]
        if not keys:
            continue
        groups = sorted(
            {g for k in keys for g in m["logic"][k]["reference"]}
            | {r["group"] for k in keys for r in relations.get(k, [])}
        )
        for g in groups:
            rules_by_class[g].add(rid)
        facets[rid] = dict(
            scope=keys,
            class_roles={g: review[g] for g in groups},
            code_context=sorted(records[rid].get("code_contract", {}).get("domains", {})),
            output_candidates=sorted(
                {f for k in keys for r in relations.get(k, []) for f in r["statement_outputs"]}
            ),
            controls=[
                "retain literal restrictions separately from reference inputs",
                "check missing matches and cardinality before aggregation",
                "do not infer priority from display order",
            ],
            scope_note="Class roles are observed examples. Apply only clause and site specific bindings.",
        )
    groups = {g for v in m["logic"].values() for g in v["reference"]}
    groups.update(r["group"] for site in relations.values() for r in site)
    if groups != review.keys():
        raise ValueError("incomplete business review")
    profiles = {}
    for g in sorted(groups):
        ids = candidates[g]["rows"]
        selected = {
            i
            for entries in relations.values()
            for item in entries
            if item["group"] == g
            for use in item["uses"]
            for i in use["scope_rows"]
        }
        profiles[g] = dict(
            meaning=review[g],
            rules=sorted(rules_by_class[g]),
            scope_candidates=len(selected),
            source_version=m["versions"]["reference/" + g],
            candidate_rows=len(set(ids) & used),
            status=dict(Counter(data[i - 2]["UZ_YN"] for i in ids)),
            amount_cardinality=[len({data[i - 2][f"REF_AMT{j}"] for i in ids}) for j in (1, 2, 3)],
        )
    stats = dict(
        groups=len(groups),
        unlinked=len(candidates) - len(groups),
        rules=len(facets),
        class_with_rule=len(rules_by_class),
        clauses=sum(map(len, filters.values())),
        rows=len(used),
        statement_class_pairs=sum(map(len, relations.values())),
        scope_groups=len({x["group"] for r in relations.values() for x in r}),
        key_tests=sum(bool(x["key_candidates"]) for r in filters.values() for x in r),
        fanout_candidates=sum(bool(x["duplicates"]) for r in filters.values() for x in r),
        usage_filters=sum(x["usage_required"] for r in filters.values() for x in r),
    )
    return (
        dict(
            profile=profiles,
            review=digest(review),
            sites=dict(relations),
            filters=filters,
            impacts=impacts(
                requests,
                set(filters) | {k for k, v in relations.items() if v},
                "Reference-data-dependent",
            ),
            remaining="Effective change history, status policy and actual join multiplicity",
            stats=stats,
        ),
        facets,
        stats,
    )


def affected_rules(model, group, row):
    """Conservative change impact. A candidate hit is not proof of realized join membership."""
    if row not in model["metadata"]["reference"][group]["rows"]:
        raise ValueError("wrong class or record")
    usage = model["reference_usage"]
    keys = {
        k
        for k, entries in usage["sites"].items()
        for item in entries
        if item["group"] == group and any(row in use["scope_rows"] for use in item["uses"])
    }
    keys.update(
        k
        for k, g in model["logic"].items()
        if any(entry[3] == group and row in entry[-1] for entry in g["reference_filters"])
    )
    return sorted(rid for rid, link in model["links"].items() if keys.intersection(link["logic"]))
