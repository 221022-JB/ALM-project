"""Refine physical contracts in the current knowledge revision. No source execution."""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path

from .canonical import SourceField
from .discovery import external_report
from .evidence import worksheet
from .full import read
from .integration import baseline, replay, save, reassess, verify
from .knowledge import digest
from .layout_sql import primary_key, resolve_all, signature


def inspect_layout(root, model):
    inventory = model["inventory"]["layout"]
    path = (root / inventory["file"]).resolve()
    if root.resolve() not in path.parents:
        raise ValueError("outside source root")
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != inventory["sha256"]:
        raise ValueError("changed layout requires prior source integration")
    tables = model["metadata"]["tables"]
    details, stats, terms = {}, Counter(), defaultdict(set)
    for i, r in worksheet(raw):
        if i == 1:
            if r != inventory["columns"]:
                raise ValueError("header mismatch")
            continue
        stats.update(k for k, v in r.items() if v is not None)
        name, field = r["M"], r["P"]
        col = tables[name]["columns"][field]
        if col["row"] != i or col["physical_id"] != r["O"] or bool(col["pk"]) != (r["X"] == "Y"):
            raise ValueError("inconsistent key or source locator")
        data = details.setdefault(name, dict(table_id=r["L"], subject=r["K"], columns={}))
        if data["table_id"] != r["L"]:
            raise ValueError("ambiguous physical name")
        data["columns"][field] = dict(
            ordinal=int(r["T"]),
            term_label=r["AK"],
            term_name=r["AL"],
            standard=r["R"],
            domain_label=r["AN"],
        )
        terms[col["term"]].add((col["label"], *signature(col), col["domain"]))
    if len({v["table_id"] for v in details.values()}) != len(tables):
        raise ValueError("duplicate or missing table")
    for t, table in tables.items():
        profile = details[t]
        keys = primary_key(table)
        if profile["columns"].keys() != table["columns"].keys():
            raise ValueError("incomplete layout")
        profile["pk"] = keys
        profile["ordinal_contiguous"] = sorted(
            v["ordinal"] for v in profile["columns"].values()
        ) == list(range(1, len(table["columns"]) + 1))
        profile["pk_sequence"] = [int(table["columns"][k]["pk"]) for k in keys] == list(
            range(1, len(keys) + 1)
        )
    model["layout_fields"] = details
    model["layout_profile"] = dict(
        nonempty={k: stats[k] for k in inventory["columns"]},
        variant_terms=sorted(k for k, v in terms.items() if len(v) > 1),
        layout=inventory["sha256"],
    )


def split_fields(model):
    return {
        t + "." + c: v
        for t, table in model["metadata"]["tables"].items()
        for c, v in table["columns"].items()
    }


def inventory_usage(model):
    """Retain rejected 004 candidates for audit without promoting lexical matches."""
    tables = model["metadata"]["tables"]
    usage = {t: dict(sql=[], record=[], fields=set(), candidate=set()) for t in tables}
    for key, old in model["logic"].items():
        for col, names in old["columns"].items():
            for name in names:
                usage[name]["candidate"].add(col)
        for slot in old["slots"]:
            usage[slot[3]]["candidate"].add(slot[4])
        for op in model["statement_contracts"].get(key, []):
            for t in op["tables"]:
                role = "record" if op["kind"] in ("record", "assignment") else "sql"
                usage[t][role].append(key)
            for f in op["inputs"] + [w[2] for w in op["writes"]]:
                t, c = f.split(".")
                usage[t]["fields"].add(c)
    for t, v in usage.items():
        v["sql"] = sorted(set(v["sql"]))
        v["record"] = sorted(set(v["record"]))
        used, old = v.pop("fields"), v.pop("candidate")
        v.update(
            fields=sorted(used),
            new=sorted(used - old),
            unconfirmed=sorted(old - used),
            status="physical SQL"
            if v["sql"]
            else "record declaration"
            if v["record"]
            else "layout only",
            not_observed=sorted(tables[t]["columns"].keys() - used),
        )
    return usage


def requests_for_layout(model, requests):
    results = {}
    for group, issue, row in requests:
        if not group.startswith("Metadata-dependent/"):
            continue
        t = group.split("/", 1)[1].split(".")[-1]
        if t not in model["layout_fields"]:
            results[group] = dict(impacts={}, remaining="Missing object layout and owner mapping")
            continue
        impact = results.setdefault(
            group,
            dict(
                impacts={},
                remaining="Actual key multiplicity, implicit conversion settings and deployment overrides only",
            ),
        )
        ops = [
            op
            for k in row["refs"]
            for op in model["statement_contracts"].get(k, [])
            if t in op["tables"]
        ]
        evidence = {
            f
            for op in ops
            for f in op["inputs"] + [w[2] for w in op["writes"]]
            if f.startswith(t + ".")
        }
        cols = model["metadata"]["tables"][t]["columns"]
        if any(v["type"] == "NUMBER" and v["scale"] is None for v in cols.values()):
            impact["remaining"] += (
                "" if "scale" in impact["remaining"] else ", unspecified numeric scale"
            )
        impact["impacts"][issue] = dict(
            evidence="SQL fields" if evidence else "statement" if ops else "layout only",
            fields=sorted(evidence),
            sites=[op["site"] for op in ops],
            key=model["layout_fields"][t]["pk"],
        )
    return results


def field_checks(cols, fields):
    """Group columns by enforceable design constraints, retaining actual values at layout rows."""
    shapes = defaultdict(list)
    for f in sorted(fields):
        c = cols[f]
        physical = SourceField.from_layout(c)
        shape = (
            physical.data_type,
            physical.length,
            physical.scale,
            physical.required,
            physical.default_expression,
        )
        shapes[shape].append(c["row"])
    return [[*key, sorted(v)] for key, v in shapes.items()]


def segment_context(model, records):
    """A pilot logic span can be inside an INSERT owned by a preceding span."""
    by_source = defaultdict(list)
    for k, ops in model["statement_contracts"].items():
        by_source[records[k]["source"]].extend((k, o) for o in ops if o.get("target"))
    contexts = {}
    for key, old in model["logic"].items():
        r = records[key]
        for owner, op in by_source[r["source"]]:
            start, end = op["lines"]
            if owner == key or not any(start < a <= end for a, b in r["ranges"]):
                continue
            names = {
                table + "." + field for field, tables in old["columns"].items() for table in tables
            }
            contexts.setdefault(key, []).append(
                dict(
                    owner=owner,
                    site=op["site"],
                    target=op["target"],
                    scoped_candidates=sorted(names.intersection(op["inputs"])),
                )
            )
    return contexts


def omission_checks(op, cols):
    if op["kind"] != "INSERT" or not op.get("writes"):
        return None
    t = op["target"]
    written = {w[2] for w in op["writes"]}
    omitted = [v for f, v in cols.items() if f.startswith(t + ".") and f not in written]
    if omitted:
        return dict(
            defaults=sorted(v["row"] for v in omitted if v["default"] is not None),
            required_without_default=sorted(
                v["row"] for v in omitted if v["default"] is None and v["not_null"] == "Y"
            ),
        )


def contracts(model):
    cols = split_fields(model)
    variants = set(model["layout_profile"]["variant_terms"])
    omissions = {
        op["site"]: check
        for ops in model["statement_contracts"].values()
        for op in ops
        if (check := omission_checks(op, cols))
    }
    for rid, edge in model["links"].items():
        ops = [
            op
            for k in edge["logic"]
            for op in model["statement_contracts"].get(k, [])
            if op["kind"] != "record" and op["tables"]
        ]
        context = [v for k in edge["logic"] for v in model["layout_segments"].get(k, [])]
        if not ops and not context:
            continue
        reads = {f for op in ops for f in op["inputs"]}
        writes = {w[2] for op in ops for w in op["writes"]}
        copies = {op["record_copy"] for op in ops if op.get("record_copy")}
        tables = sorted({t for op in ops for t in op["tables"]} | {v["target"] for v in context})
        covered = reads | writes
        keys = {t: model["layout_fields"][t]["pk"] for t in tables}
        constraints = {f: cols[f] for f in sorted(covered)}
        groupings = [g for op in ops for g in op.get("groups", [])]
        joins = [j for op in ops for j in op.get("joins", [])]
        yield (
            rid,
            dict(
                basis="layout and static statement scope; not runtime paths",
                statements=[op["site"] for op in ops],
                physical_keys=keys,
                enclosing=context,
                omissions={
                    op["site"]: omissions[op["site"]] for op in ops if op["site"] in omissions
                },
                contextual_terms=sorted(
                    [v["row"], v["term"], v["label"]]
                    for v in constraints.values()
                    if v["term"] in variants
                ),
                described_fields=sorted(v["row"] for v in constraints.values() if v["description"]),
                canonical_shapes={
                    f: signature(v) for f, v in constraints.items() if v["candidate"]
                },
                inputs=field_checks(cols, reads),
                outputs=field_checks(cols, writes),
                whole_records=sorted(copies),
                grain_by_site={op["site"]: op["groups"] for op in ops if op.get("groups")},
                join_checks=dict(
                    pairs=len(joins), incomplete=sum(any(j["pk_not_in_pairs"]) for j in joins)
                ),
                conversions=sorted(
                    {w[2] for op in ops for w in op["writes"] if "compare-shape" in w[-1]}
                ),
                variants=sorted({v["term"] for v in constraints.values() if v["term"] in variants}),
                canonical={f: v["candidate"] for f, v in constraints.items() if v["candidate"]},
                declared_fk=sorted(f for f, v in constraints.items() if v["fk"] == "Y"),
                checks=[
                    "preserve source units and signs",
                    "reject implicit rounding",
                    "separate NULL from omission",
                ]
                + (["reconcile before and after aggregation"] if groupings else [])
                + (["check join fanout and outer NULLs"] if joins else []),
                definition_hash=digest(constraints),
            ),
        )


def validate_layout(model, state, patches):
    cols = split_fields(model)
    seen = set()
    for key, ops in model["statement_contracts"].items():
        record = state[0][key]
        for op in ops:
            if op["site"] in seen or not any(a <= op["lines"][0] <= b for a, b in record["ranges"]):
                raise ValueError("non-unique or misplaced statement")
            seen.add(op["site"])
            if not set(op["tables"]) <= model["layout_fields"].keys():
                raise ValueError("missing table")
            if not set(op["inputs"]) <= cols.keys():
                raise ValueError("missing input")
            for _, _, dest, sources, _, _ in op["writes"]:
                if dest not in cols or not set(sources) <= set(op["inputs"]):
                    raise ValueError("invalid column lineage")
    for k, items in model["layout_segments"].items():
        for item in items:
            if state[0][k]["source"] != state[0][item["owner"]]["source"] or not any(
                op["site"] == item["site"] and op["target"] == item["target"]
                for op in model["statement_contracts"][item["owner"]]
            ):
                raise ValueError("invalid enclosing statement")
    for rid, patch in patches.items():
        allowed = {
            o["site"]
            for k in model["links"][rid]["logic"]
            for o in model["statement_contracts"].get(k, [])
        }
        if not set(patch["statements"]) <= allowed:
            raise ValueError("rule scope mismatch")
    return len(seen)


def metrics(model, patches):
    usage = model["layout_usage"]
    ops = [o for group in model["statement_contracts"].values() for o in group]
    writes = [w for o in ops for w in o["writes"]]
    joins = [j for o in ops for j in o.get("joins", [])]
    return dict(
        tables=Counter(v["status"] for v in usage.values()),
        columns={
            k: sum(len(v[k]) for v in usage.values())
            for k in ("fields", "new", "unconfirmed", "not_observed")
        },
        operations=Counter(o["kind"] for o in ops),
        records=sum("record_copy" in o for o in ops),
        unresolved=Counter(r[2] for o in ops for r in o.get("unresolved", [])),
        write_positions=len(writes),
        linked=sum(bool(w[3]) for w in writes),
        shape_checks=sum("compare-shape" in w[-1] for w in writes),
        joins=len(joins),
        direct=sum(j["direct"] for j in joins),
        grouping=sum(len(o.get("groups", [])) for o in ops),
        rules=len(patches),
        rule_fields={
            k: sum(bool(p[k]) for p in patches.values())
            for k in ("inputs", "outputs", "grain_by_site", "canonical", "variants", "conversions")
        },
        evidence=Counter(
            i["evidence"] for g in model["layout_review"].values() for i in g["impacts"].values()
        ),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("sources", type=Path)
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    d = external_report(args.directory)
    out = d / "phase2"
    base, initial, requests = baseline(d)
    m, state, parent, n = replay(out, initial)
    if n == 4 and parent != read(out / "gate-00004.json.gz")["parent"]:
        raise ValueError("wrong starting point")
    if m["base"] != {"head": initial[3], "discovery": digest(base)}:
        raise ValueError("wrong source baseline")
    if not args.verify:
        root = external_report(args.sources)
        if "layout_profile" not in m:
            inspect_layout(root, m)
        else:
            src = m["inventory"]["layout"]
            path = (root / src["file"]).resolve()
            if (
                root not in path.parents
                or sha256(path.read_bytes()).hexdigest() != m["layout_profile"]["layout"]
            ):
                raise ValueError("layout version mismatch")
        if m["layout_profile"].get("resolver") != "scope-2":
            m["statement_contracts"] = resolve_all(
                d, base, state[0], m["metadata"]["tables"], m.get("statement_contracts")
            )
            m["layout_profile"]["resolver"] = "scope-2"
        m["layout_segments"] = segment_context(m, state[0])
        m["layout_usage"] = inventory_usage(m)
        m["layout_review"] = requests_for_layout(m, requests)
        m["requests"] = reassess(requests, m)
        from .readiness import acquisition

        m["acquisition"]["bundles"] = acquisition(d, m, requests)["bundles"]
    changes = dict(contracts(m))
    print("sites", validate_layout(m, state, changes), metrics(m, changes), flush=True)
    print(verify(m, state, requests), flush=True)
    if args.verify:
        if not changes or any(
            state[0][k].get("technical_contract") != v for k, v in changes.items()
        ):
            raise ValueError("incomplete contract replay")
        print("restored", n, parent)
    if args.write:
        print(save(out, initial, m, requests, contracts=changes, expected_parent=parent))


if __name__ == "__main__":
    main()
