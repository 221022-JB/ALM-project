"""Integrity, reuse and evidence queues over immutable system discovery batches."""
from collections import Counter, defaultdict

from .full import read
from .knowledge import digest, validate
from .systematic import locate_issue

POLICY = {
    "Metadata-dependent": ("DDL, keys, precision, nullability and defaults", ["Transformation"]),
    "Runtime-dependent": ("Scheduler logs, bound parameters and runtime SQL", ["Transformation"]),
    "Reference-data-dependent": ("Effective domain, valid values and mapping rows", ["Transformation"]),
    "External-source-dependent": ("Approved object body, signature, package version and grants", ["Transformation"]),
    "Financial-data-dependent": ("Matched inputs, stage balances, output, tolerance and version", ["Financial Reconciliation"]),
    "Business-dependent": ("Compare intent with observed behavior after affected evidence arrives", ["Production Validation"]),
    "Source-resolvable": ("Review remaining source ranges, call context and static paths", ["Phase 1 Discovery"]),
    "Design-decision-required": ("Compare effective arguments, state, side effects and precision before reuse", ["Transformation"]),
}


def open_batches(directory, catalog, pilot):
    if catalog["parent"] != digest(pilot):
        raise ValueError("stale catalog")
    seen = set()
    for batch in catalog["batches"]:
        part = read(directory / batch["file"])
        if digest(part) != batch["digest"] or part["parent"] != catalog["parent"]:
            raise ValueError("batch evidence mismatch")
        if seen.intersection(part["domains"]):
            raise ValueError("duplicate source")
        seen.update(part["domains"])
        yield part
    if seen != {p["source"] for p in catalog["programs"].values()}:
        raise ValueError("missing source")


def implications(catalog, part, prior, rules):
    """One work item per evidence requirement and scope; sites retained separately."""
    logic = {**{k:r for k,r in prior.items() if r["kind"]=="logic" and r["source"] in part["domains"]},
             **part["logic"]}
    links = defaultdict(set)
    for k, item in {**prior, **rules}.items():
        if item["kind"] in {"rule","binding"}:
            for ref in item["refs"]:
                if ref in logic:
                    links[ref].add(item.get("rule",k))
    for key, row in logic.items():
        links[key].update(row.get("rules", []))
    issues = {}
    def record(category, subject, keys, evidence, detail, sites=()):
        trigger, stages = POLICY[category]
        key = "issue:"+digest([category, subject, sorted(keys)])[:24]
        if key in issues:
            raise ValueError("issue identity collision")
        item = locate_issue(category, subject, keys, evidence, trigger, stages)
        item.update(unknown=detail, sites=list(sites),
                    rules=sorted({r for k in keys for r in links[k]}),
                    programs=sorted({logic[k].get("unit",logic[k]["source"]) for k in keys}),
                    impact=sorted({part["domains"][logic[k]["source"]] for k in keys}))
        issues[key] = item

    by_call = defaultdict(list)
    for site in part["calls"]:
        if site["state"] in {"External Dependency","Ambiguous","Dynamic or Runtime-dependent","Unresolved"}:
            by_call[site["caller"],site["state"],site["name"]].append(site)
    for (caller,state,name), sites in by_call.items():
        category = {"External Dependency":"External-source-dependent",
                    "Dynamic or Runtime-dependent":"Runtime-dependent",
                    "Ambiguous":"External-source-dependent",
                    "Unresolved":"Source-resolvable"}[state]
        keys = sorted({k for site in sites for k in site["logic"]})
        record(category, [caller,name], keys, state, "Target contract, actual side effects or statement",
               [s["site"] for s in sites])
    for root in part["domains"]:
        rows = {k:r for k,r in logic.items() if r["source"]==root}
        tables = defaultdict(set)
        for k, r in rows.items():
            for names in r.get("io",{}).values():
                for name in names:
                    if "." in name:
                        tables[name].add(k)
            for ref in r["refs"]:
                if ref.startswith("table:"):
                    tables[ref[6:]].add(k)
        for name, keys in tables.items():
            record("Metadata-dependent", [root,name], keys, "Physical reference",
                   "Join cardinality, scale, implicit casts and allowed nulls")
        checks = [k for k,r in rows.items() if r["review"] not in {"Reviewed","Not Applicable"}
                  and (r.get("role") != "control or call" or r.get("controls"))]
        if checks:
            record("Source-resolvable", root, checks, "Only a static partition or partial review",
                   "Unreviewed branch effects and completeness of independent rules")
        mapping = [k for k,r in rows.items() if "mapping" in r.get("signals",[]) or links[k]]
        if mapping:
            record("Reference-data-dependent", root, mapping, "Code or rule candidates",
                   "Which effective mappings and exclusions apply")
        financial = [k for k,r in rows.items() if r.get("role")=="calculation candidate" or links[k]]
        if financial:
            record("Financial-data-dependent", root, financial, "No matched Oracle results",
                   "Rounding, boundary, totals and record multiplicity")
        active = [k for k,r in rows.items() if r["review"]!="Not Applicable"]
        if active:
            record("Runtime-dependent", root, active, "Only static order",
                   "Actual entry, branches, commit/restart and call sequence")
        for k, r in prior.items():
            if r.get("question") and r["logic"] in rows:
                record("Business-dependent", k, [r["logic"]], k+".observed",
                       k+".question (intent only; retain source replication)")
    site_owners = {s["site"]: s["caller"] for s in part["calls"]}
    for row in issues.values():
        if row["sites"]:
            row["programs"] = sorted({site_owners[k] for k in row["sites"]})
    return issues


def audit_batch(part, catalog, prior):
    valid = set(catalog["programs"])
    known = set(prior) | set(part["logic"]) | set(part["sources"])
    sites = {}
    for root in part["domains"]:
        x = part["sources"][root] if root in part["sources"] else prior[root]["index"]
        for event in x["structures"]:
            if event["id"] in sites or not set(event["logic"]) <= known:
                raise ValueError("invalid event evidence")
            sites[event["id"]] = event
    for site in part["calls"]:
        if site["caller"] not in valid or sites[site["site"]]["unit"] != site["caller"]:
            raise ValueError("missing caller")
        if site["state"] in {"Resolved Local","Resolved Cross-source"} and site["target"] not in valid:
            raise ValueError("invalid target")
    for record in part["logic"].values():
        if not set(record["refs"]) <= known:
            raise ValueError("missing logic reference")
        for site in record["controls"]+record["enclosing"]+[o["site"] for o in record["operations"]]:
            if site not in sites:
                raise ValueError("unknown control")
    return set(sites)


def affected(issues, category, subject):
    """Explicit subject matches only; user approval for any new evidence is separate."""
    return sorted(k for k,v in issues.items() if v["category"] == category and
                  subject in (v["subject"] if isinstance(v["subject"],list) else [v["subject"]]))


def draft_map(part, catalog, rules):
    """Scope partial transformation contracts without promoting every SQL statement."""
    calls = defaultdict(list)
    for c in part["calls"]:
        for k in c["logic"]:
            calls[k].append(c)
    related = defaultdict(list)
    for key, r in rules.items():
        if r["kind"] in {"rule","binding"}:
            for ref in r["refs"]:
                related[ref].append(r.get("rule",key))
    results = {}
    for key, row in part["logic"].items():
        ops = row["operations"]
        tags = {op["kind"] for op in ops}
        sites = calls[key]
        checks = []
        if row["review"] == "Not Applicable":
            continue
        if row["state"]:
            checks.append("state precision, initialization and update order")
        if row["enclosing"] or row["branches"]:
            checks.append("boundary equality, NULL, negative and fall-through paths")
        if any(tag in tags for tag in ("INSERT","MERGE","UPDATE","SELECT","CURSOR")):
            checks.append("join multiplicity, keys and missing rows")
        if any(s=="aggregation" for s in row["signals"]):
            checks.append("empty and all-null groups, totals and denominator")
        if "sequence" in row["signals"]:
            checks.append("ordering ties, partition keys and frames")
        if "dynamic" in tags:
            checks.append("runtime SQL and binds")
        local = sorted({t["target"] for t in sites if t["state"] in
                        {"Resolved Cross-source","Resolved Local"}})
        refs = sorted(set(row["rules"]+related[key]))
        group = [op["site"] for op in ops if any(t[0] in {"GROUP","PARTITION"} for t in op["conditions"])]
        reason = None
        if row["role"] == "control or call":
            reason = ("delegate via linked calls; verify arguments and failure propagation"
                      if local else "control or administration; check side effects in source")
        results[key] = dict(reason=reason, domain=part["domains"][row["source"]], rules=refs,
            disposition="linked" if refs else row["role"], tests=checks,
            calls=local, external=sorted({t["name"] for t in sites if not t["state"].startswith("Resolved")}),
            group_sites=group, proposed_module_signals=row["signals"],
            unresolved="semantic review; contracts and external effects" if not refs else "check remaining paths",
            evidence=key, kind="static outline")
    return results


def global_reuse(catalog, parts):
    by_name = defaultdict(list)
    for unit in catalog["programs"]:
        if "/" in unit:
            by_name[unit.rsplit("/",1)[1]].append(unit)
    calls = defaultdict(Counter)
    for p in parts:
        for site in p["calls"]:
            if site["target"]:
                calls[site["target"]][site["caller"]] += 1
    return dict(names={k:sorted(g) for k,g in by_name.items() if len(g)>1},
                repeated={k:dict(v) for k,v in calls.items() if sum(v.values())>1},
                not_called=sorted(k for k,v in catalog["programs"].items() if not v["incoming"]),
                policy="Compare signatures, literals, input grain, dates, currency, state and errors before sharing.")


def closure(directory, pilot, prior, proposals, write=False):
    from .full import publish
    from .knowledge import revision, link, readiness
    catalog = read(directory/"catalog.json.gz")
    parts = list(open_batches(directory, catalog, pilot))
    current = dict(prior)
    for p in parts:
        audit_batch(p, catalog, prior)
        for root, index in p["sources"].items():
            if root in current or link(index,p["logic"]) != index["line_review"]:
                raise ValueError("non-disjoint index")
            current[root] = dict(kind="source", refs=[], index=index)
        if set(current).intersection(p["logic"]):
            raise ValueError("duplicate logic key")
        current.update(p["logic"])
    validate(current)
    for k, r in proposals.items():
        if r.get("status") == "Specified" and readiness(r):
            raise ValueError("missing specification fields "+k)
    delta = revision(current, proposals, digest(catalog), "Static source review and common calculation links")
    current.update(delta["changes"])
    if revision(current, proposals, digest(delta), "replay")["changes"]:
        raise ValueError("non-idempotent")
    parent = digest(delta)
    publish(directory/"rules.json.gz", delta, write)
    issue_counts, states, signals, coverage = Counter(), Counter(), Counter(), Counter()
    links, batches, q = set(), [], set()
    for num, p in enumerate(parts,1):
        issues = implications(catalog,p,prior,proposals)
        outlines = draft_map(p,catalog,proposals)
        for k,r in outlines.items():
            signals.update(r["proposed_module_signals"])
            states[r["disposition"]]+=1
            links.update(r["rules"])
        for k, issue in issues.items():
            if k in q or not set(issue["rules"]) <= set(current):
                raise ValueError("invalid issue reference")
            q.add(k)
            issue_counts[issue["category"]]+=1
        rules_here = [k for k,r in proposals.items() if r["kind"]=="rule"
                      and any(ref in p["logic"] for ref in r["refs"])]
        payload = dict(parent=parent, pending_financial_validation=rules_here, modified_rules=[],
                       completed_static_sources=list(p["domains"]),
                       completed_static_programs=[k for k,v in catalog["programs"].items() if v["source"] in p["domains"]],
                       completed_static_logic=list(p["logic"]),
                       deferred=[k for k,v in issues.items() if v["state"]=="Deferred"], batch=catalog["batches"][num-1]["digest"], issues=issues,
                       outlines=outlines, rule_links=rules_here,
                       next_review=[k for k,t in outlines.items() if t["disposition"]=="calculation candidate"],
                       source_review=[k for k,v in issues.items() if v["state"]=="Open"])
        filename = f"review-{num:03d}.json.gz"
        publish(directory/filename,payload,write)
        batches.append(dict(file=filename,digest=digest(payload)))
    for k,r in current.items():
        if r["kind"] in {"baseline","rule"}:
            coverage[r.get("status","v2 partial")]+=1
    if not {k for k,r in current.items() if r["kind"]=="baseline"} <= links:
        raise ValueError("unmapped prior evidence")
    shared = global_reuse(catalog,parts)
    decisions = {}
    for group in catalog["shared_bodies"]:
        key = "reuse:"+digest(sorted(group))[:24]
        decisions[key] = locate_issue("Design-decision-required",group,group,"Equal token sequence",
                                      POLICY["Design-decision-required"][0],["shared implementation only"])
    issue_counts["Design-decision-required"] = len(decisions)
    summary = dict(parent=parent, catalog=digest(catalog),
                   semantics="Exact tokens and source span take precedence. Oracle TRUE only, NULL propagates in arithmetic, empty string as NULL, SUM ignores NULL, no implicit zero. Check scale, NLS, calendar, DECODE NULL equivalence, duplicate joins and ties.",
                   gate="Blocker lists identify affected stages, not all development. Deferred mapping, intent or reconciliation does not block static discovery.",
                   next_step="Resolve remaining source candidates per batch using outlines, incoming call paths and exact scope. No user answer required to continue.", reviews=batches, reuse=shared, decisions=decisions,
                   issue_counts=issue_counts, coverage=coverage, outlines=states, signals=signals,
                   policy=POLICY, pending_validation="No runtime execution or financial reconciliation",
                   evidence="Source-bound lexical views; restore SQL from original ranges. No inferred name is official.")
    publish(directory/"closure.json.gz",summary,write)
    return dict(issues=issue_counts, coverage=coverage, outlines=states, rules=Counter(delta["decisions"].values()),
                totals=sum(issue_counts.values()), incoming_groups=len(shared["repeated"]))


def verify(directory, baseline, pilot):
    """Read-only: re-derive and compare every checkpoint against its stored digest."""
    from .knowledge import restore
    prior = restore(baseline, pilot["revision"])
    catalog = read(directory/"catalog.json.gz")
    rules = read(directory/"rules.json.gz")
    report = read(directory/"closure.json.gz")
    if (digest(catalog) != report["catalog"] or digest(rules) != report["parent"]
            or rules["parent"] != report["catalog"]):
        raise ValueError("invalid ancestry")
    if len(report["reviews"]) != len(catalog["batches"]):
        raise ValueError("missing review")
    for batch, ref in zip(catalog["batches"], report["reviews"]):
        item = read(directory/ref["file"])
        if digest(item) != ref["digest"] or item["batch"] != batch["digest"]:
            raise ValueError("review hash mismatch")
    result = closure(directory, pilot, prior, rules["changes"])
    effective = dict(prior)
    effective.update(rules["changes"])
    for number, path in enumerate(increment_paths(directory), 1):
        increment = read(path)
        changes = increment["revision"]["changes"]
        if increment.get("mode") == "review":
            from .convergence import resume, tasks
            base = directory / increment["gate"]
            state = resume(directory, prior, base)
            result["work"] = Counter(tasks(*state[:3]).values())
            effective = state[0]
            break
        restored = advance(directory, pilot, prior, changes, increment["reviews"], number=number)
        effective.update(changes)
        result[path.name] = dict(objects=Counter(t["kind"] for t in changes.values()),
                                 review=Counter(t["status"] for t in restored["reviews"].values()),
                                 remaining=restored["remaining_count"])
    pending, partial = review_queue(directory)
    result["effective_rules"] = Counter(
        row.get("status", "v2 partial") for row in effective.values()
        if row["kind"] in {"rule", "baseline"})
    result["pending_by_batch"] = Counter(pending.values())
    result["incremental_partial"] = len(partial)
    result["different_anchor_sets"] = len(divergent_links(directory))
    return result


def divergent_links(directory, stop=None):
    """Expose identical bodies with distinct contexts, without deciding equivalence."""
    linked = {}
    for ref in read(directory / "closure.json.gz")["reviews"]:
        for key, row in read(directory / ref["file"])["outlines"].items():
            if row["rules"]:
                linked[key] = row["rules"]
    pending, partial = review_queue(directory, stop)
    linked.update({key: row["rules"] for key, row in partial.items()})
    divergences = []
    for group in read(directory / "catalog.json.gz")["duplicate_candidates"]:
        anchors = {k: linked[k] for k in group if k in linked}
        if len({frozenset(ids) for ids in anchors.values()}) > 1:
            divergences.append(dict(anchors=anchors, pending=[k for k in group if k in pending]))
    return divergences


def main():
    import argparse
    from pathlib import Path
    from .discovery import external_report

    cli = argparse.ArgumentParser(description=__doc__)
    for key in ("directory","baseline","pilot"):
        cli.add_argument(key, type=Path)
    args = cli.parse_args()
    print(verify(external_report(args.directory), read(external_report(args.baseline)),
                 read(external_report(args.pilot))))


def check_anchors(current, linked, key, finding):
    """A reuse candidate must retain the exact evidence and original rule references."""
    for anchor in finding.get("anchors", []):
        if (finding["status"] != "Partial" or linked.get(anchor) != finding["rules"]
                or current[key]["token_digest"] != current[anchor]["token_digest"]):
            raise ValueError("invalid reuse evidence")


def review_queue(directory, stop=None):
    """Project immutable review files into outstanding work, retaining partial decisions."""
    initial = read(directory / "closure.json.gz")
    pending = {key: ref["file"] for ref in initial["reviews"]
               for key in read(directory / ref["file"])["next_review"]}
    partial = {}
    seeded = False
    for path in increment_paths(directory)[:stop]:
        value = read(path)
        if value.get("mode")=="review" and not seeded:
            base = read(directory/value["gate"])
            partial = {k:v for k,v in base["review"].items() if v["status"]=="Partial"}
            seeded = True
        for key, row in value["reviews"].items():
            pending.pop(key,None)
            partial.pop(key,None)
            if row["status"] in {"Partial","Reopened"}:
                partial[key] = row
    return pending, partial


def increment_paths(directory):
    paths = sorted(directory.glob("increment-*.json.gz"))
    for number, path in enumerate(paths, 1):
        if path.name != f"increment-{number:03d}.json.gz":
            raise ValueError("non-contiguous review chain")
    return paths


def advance(directory, pilot, prior, proposals, findings, write=False, *, number=1, state=None, **options):
    """Append a review delta, retaining the static inventory and previous review."""
    from .full import publish
    from .knowledge import revision, readiness
    if state is not None:
        from .convergence import apply
        paths = increment_paths(directory) if write else []
        new_state, delta = apply(state,proposals,findings,**options)
        if delta and write:
            if number != len(paths)+1 or not paths:
                raise ValueError("stale sequence")
            previous = read(paths[-1])
            gate = previous.get("gate", f"gate-{len(paths):03d}.json.gz")
            head = previous if "gate" in previous else read(directory/gate)
            if digest(head)!=state[3]:
                raise ValueError("stale checkpoint")
            delta["gate"] = gate
            new_state = (*new_state[:3],digest(delta))
            publish(directory/f"increment-{number:03d}.json.gz",delta,True)
        return new_state, delta

    report = read(directory/"closure.json.gz")
    catalog = read(directory/"catalog.json.gz")
    parent = read(directory/"rules.json.gz")
    if digest(parent) != report["parent"] or digest(catalog) != report["catalog"]:
        raise ValueError("stale review")
    current = dict(prior)
    parts = list(open_batches(directory, catalog, pilot))
    pending = {}
    linked = {}
    for p, ref in zip(parts, report["reviews"]):
        for root, index in p["sources"].items():
            current[root] = dict(kind="source", refs=[], index=index)
        current.update(p["logic"])
        batch = read(directory/ref["file"])
        if digest(batch) != ref["digest"]:
            raise ValueError("stale review batch")
        linked.update({k:t["rules"] for k,t in batch["outlines"].items() if t["rules"]})
        for key in batch["next_review"]:
            pending[key] = ref["file"]
    current.update(parent["changes"])
    paths = increment_paths(directory)
    if not 1 <= number <= min(len(paths)+1, 999):
        raise ValueError("missing predecessor")
    ancestor = digest(report)
    for path in paths[:number-1]:
        previous = read(path)
        changes = previous["revision"]["changes"]
        decisions = previous["reviews"]
        if (previous["revision"]["parent"] != ancestor
                or changes.keys() & current.keys()
                or not decisions.keys() <= pending.keys()
                or previous["review_digest"] != digest(decisions)
                or previous["revision"]["versions"] != {k:digest(v) for k,v in changes.items()}):
            raise ValueError("invalid prior increment")
        current.update(changes)
        for key in decisions:
            pending.pop(key)
            linked[key] = decisions[key]["rules"]
        ancestor = digest(previous)
    if set(proposals).intersection(current) or not set(findings)<=set(pending):
        raise ValueError("expected non-overlapping incremental review")
    delta = revision(current,proposals,ancestor,"Incremental evidence review")
    current.update(delta["changes"])
    if revision(current,proposals,digest(delta),"replay")["changes"]:
        raise ValueError("review replay failed")
    for key,row in proposals.items():
        if row.get("status")=="Specified" and readiness(row):
            raise ValueError("missing specification fields")
        if row["kind"]=="rule" and row["logic"] not in findings:
            raise ValueError("missing review decision")
    for k,t in findings.items():
        check_anchors(current, linked, k, t)
        if not t["reason"] or (not t["rules"] and t["status"]!="Support"):
            raise ValueError("unexplained disposition")
        if any(current[r]["kind"] not in {"rule","baseline"} for r in t["rules"]):
            raise ValueError("invalid evidence linkage")
    remaining = sorted(set(pending)-set(findings))
    # Inherit issues by logic identity. A rule link alone does not close an issue.
    issue_links = {}
    for ref in report["reviews"]:
        for key,issue in read(directory/ref["file"])["issues"].items():
            linked = {rule for ref_id in issue["refs"] if ref_id in findings
                      for rule in findings[ref_id]["rules"]}
            if linked:
                issue_links[key]=sorted(linked)
    value = dict(revision=delta, reviews=findings, issue_links=issue_links,
                 remaining_by_batch=Counter(pending[k] for k in remaining),
                 remaining_count=len(remaining), review_digest=digest(findings))
    publish(directory/f"increment-{number:03d}.json.gz",value,write)
    return value


if __name__ == "__main__":
    main()
