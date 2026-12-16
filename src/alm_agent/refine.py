"""Single-source checkpoints on the existing sparse integration chain."""

import argparse
from collections import defaultdict
from hashlib import sha256
from pathlib import Path
from .convergence import tasks
from .discovery import external_report
from .evidence import csv_rows
from .full import read, publish
from .integration import baseline, replay, update, reassess, verify
from .knowledge import digest
from .readiness import acquisition

STAGES = ("code", "reference", "stage", "entry")
FIELDS = ("code_contract", "reference_contract", "runtime_contract", "entry_contract")


def source_bytes(root, model, kind):
    ref = model["inventory"][kind]
    path = (root / ref["file"]).resolve()
    if root.resolve() not in path.parents:
        raise ValueError("source outside root")
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != ref["sha256"]:
        raise ValueError("changed input requires reassessment")
    return raw


def rows(root, model, kind):
    codec, data = csv_rows(source_bytes(root, model, kind))
    meta = model["inventory"][kind]
    if len(data) != meta["count"] or codec != meta["encoding"] or list(data[0]) != meta["columns"]:
        raise ValueError("source contract mismatch")
    return data


def impacts(requests, keys, category):
    output = defaultdict(dict)
    for group, issue, row in requests:
        if row["category"] == category:
            hits = sorted(set(row["refs"]) & keys)
            if hits:
                output[group][issue] = hits
    return dict(output)


def query_blocks(directory, base, records, model, wanted):
    from .layout_sql import statements, parse_statement
    from sqlglot import exp

    sites = {
        op["site"]: op
        for k in wanted
        for op in model["statement_contracts"].get(k, [])
        if "bindings" in op
    }
    for e, k, sql, _ in statements(directory, base, records):
        if e and e["id"] in sites:
            op = sites.pop(e["id"])
            if k not in wanted or op["lines"] != e["lines"]:
                raise ValueError("statement moved")
            tree = parse_statement(sql)
            scopes = {id(q): i for i, q in enumerate(tree.find_all(exp.Select))}
            bindings = {(i, a, c): fields for i, a, c, fields in op["bindings"]}

            def resolve(c):
                q = c.find_ancestor(exp.Select, exp.SetOperation)
                return bindings.get((scopes.get(id(q), -1), c.table.upper(), c.name.upper()), [])

            yield k, op, tree, resolve
    if sites:
        raise ValueError("unprocessed statements")


def proposal(directory, model, state, requests, stage, result):
    """Only scope-local facets change, with prior rule IDs and old facts retained."""
    section = stage + "_usage"
    field = FIELDS[STAGES.index(stage)]
    usage, facets, stats = result
    if not set(facets) <= model["links"].keys():
        raise ValueError("unbound rule")
    for rid, link in model["links"].items():
        if field in state[0][rid] and rid not in facets:
            raise ValueError("lost prior rule coverage")
    new = dict(model, **{section: usage})
    new["requests"] = reassess(requests, new)
    bundles = acquisition(directory, new, requests)["bundles"]
    new["acquisition"] = dict(model["acquisition"], bundles=bundles)
    diff = {}
    for key in (section, "requests", "acquisition"):
        old = model.get(key, {})
        if old.keys() - new[key].keys():
            raise ValueError("lost scope evidence")
        diff[key] = {k: v for k, v in new[key].items() if old.get(k) != v}
    changes = {k: v for k, v in facets.items() if state[0][k].get(field) != v}
    return new, dict(diff=diff, patches={}, refinement=dict(field=field, rules=changes))


def run(directory, root, stage, builder, write):
    out = external_report(directory / "phase2")
    base, initial, req = baseline(directory)
    model, state, parent, n = replay(out, initial)
    anchor = read(out / "layout-check-00006.json.gz")
    if n < 6 or digest(read(out / "revision-00006.json.gz")) != anchor["head"]:
        raise ValueError("wrong layout checkpoint")
    index = STAGES.index(stage)
    if index and STAGES[index - 1] + "_usage" not in model:
        raise ValueError("previous stage missing")
    if model["base"] != {"head": initial[3], "discovery": digest(base)}:
        raise ValueError("changed discovery")
    result = builder(directory, root, base, state[0], model, req)
    new, payload = proposal(directory, model, state, req, stage, result)
    change = payload["refinement"]
    after, _ = update(state, {}, refinement=change)
    if after[0].keys() != state[0].keys() or tasks(*after[:3]):
        raise ValueError("changed identity or open tasks")
    for rid in change["rules"]:
        for key, value in state[0][rid].items():
            if key != change["field"] and after[0][rid][key] != value:
                raise ValueError("unrelated field changed")
    checks = verify(new, after, req)
    _, repeat = proposal(directory, new, after, req, stage, result)
    if any(repeat["diff"].values()) or repeat["refinement"]["rules"]:
        raise ValueError("non-idempotent delta")
    print(stage, result[2], "updated", len(change["rules"]), flush=True)
    if not write or (model == new and not change["rules"]):
        print("unchanged or preview", n, parent)
        return
    data = dict(
        number=n + 1,
        parent=parent,
        before=state[3],
        after=after[3],
        payload=payload,
        hash=digest(payload),
        model=digest(new),
    )
    publish(out / f"revision-{n + 1:05d}.json.gz", data, True)
    restored, current, head, count = replay(out, initial)
    if restored != new or current != after or head != digest(data) or count != n + 1:
        raise ValueError("restore failed")
    publish(
        out / f"{stage}-check-{count:05d}.json.gz",
        dict(
            head=head,
            revision=count,
            stats=result[2],
            prior=parent,
            checks=checks,
            updated=len(change["rules"]),
            replay=True,
            reapply_changes=0,
        ),
        True,
    )
    print("saved", count, head)


if __name__ == "__main__":
    from importlib import import_module

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("sources", type=Path)
    parser.add_argument("stage", choices=STAGES)
    parser.add_argument("--write", action="store_true")
    a = parser.parse_args()
    module = import_module("." + a.stage + "_usage", __package__)
    run(external_report(a.directory), external_report(a.sources), a.stage, module.build, a.write)
