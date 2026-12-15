"""Evidence-driven review cycles over the existing append-only discovery chain."""
from collections import Counter
from .knowledge import digest, revision, readiness, validate
from .full import read


def tasks(records, reviews, checks):
    work = {}
    for key, row in reviews.items():
        category = {"Unreviewed":"Discovery", "Partial":"Review", "Reopened":"Review"}.get(row["status"])
        if category:
            work[key] = category
    for key, row in records.items():
        if row["kind"] in ("baseline","rule") and not row.get("successors"):
            if row.get("status") != "Specified":
                work[key] = "Specification"
            elif not row.get("source_check") and key not in checks:
                work[key] = "Validation"
    for key, item in checks.items():
        if item["status"] in {"Open","Reopened"}:
            work[key] = item["category"]
    return work


def initial_checks(gate):
    result = {}
    for row in gate["annotations"]["pending_conflicts"] + gate["divergences"]:
        result["conflict:"+digest(row)] = dict(category="Conflict", status="Open", scope=row)
    for key, row in gate["differences"].items():
        result["reuse:"+key] = dict(category="Dependency", status="Open", scope=[key,*row])
    for sample in gate["annotations"]["samples"]:
        result[sample["rule"]] = dict(category="Validation", status="Reviewed", scope=sample)
    return result


def transition(old, new):
    allowed = {"Unreviewed":{"Partial","Reviewed","Support","Deferred"},
               "Partial":{"Partial","Reviewed","Deferred","Support"},
               "Reviewed":{"Reopened"}, "Support":{"Reopened"}, "Deferred":{"Reopened"},
               "Reopened":{"Partial","Reviewed","Deferred","Support"},
               "Open":{"Reviewed","Deferred"}}
    if new["status"] not in allowed[old["status"]]:
        raise ValueError("invalid transition")
    if not new.get("reason") or not new.get("evidence") or new["evidence"] == old.get("evidence"):
        raise ValueError("no fresh evidence")
    if new["status"] == "Deferred":
        required = ("unknown","material","impact","trigger","blocks","source_review")
        if not all(new.get(k) for k in required) or new.get("source_resolvable") is not False:
            raise ValueError("unqualified deferral")
    if "category" in old and (new.get("category") != old["category"] or new.get("scope") != old["scope"]):
        raise ValueError("changed work identity")


def apply(state, proposals, findings, *, expected, reason, resolutions=None, _legacy=False):
    """Pure compare-and-set. Unchanged input produces no new checkpoint."""
    records, reviews, checks, head = state
    resolutions = resolutions or {}
    changes = {k:t for k,t in proposals.items() if records.get(k)!=t}
    findings = {k:t for k,t in findings.items() if reviews.get(k)!=t}
    for k, row in findings.items():
        versions = reviews.get(k, {}).get("evidence_versions", [])
        if versions:
            findings[k] = dict(row, evidence_versions=list(dict.fromkeys(
                [*versions, *row.get("evidence_versions", [])])))
    resolutions = {k:t for k,t in resolutions.items() if checks.get(k)!=t}
    if not changes and not findings and not resolutions:
        return state, None
    if not reason.strip() or expected.get("head") != head:
        raise ValueError("stale head or missing reason")
    delta = revision(records, changes, head, reason, expected=expected)
    if not _legacy:
        for key, decision in delta["decisions"].items():
            if decision == "Confirmed" and key in records and (
                    records[key].get("confirmation") == changes[key].get("confirmation")):
                delta["decisions"][key] = "Updated"
    fields = {}
    for k,t in changes.items():
        old = records.get(k,{})
        if t["kind"] not in {"rule","concept","binding"}:
            raise ValueError("unsupported change")
        if old:
            if not _legacy and old.get("source_check") and any(
                    proof not in t.get("source_check", []) for proof in old["source_check"]):
                raise ValueError("lost source checks")
            if (not old.keys() <= t.keys() and old["kind"] != "baseline"
                    or not set(old["refs"]) <= set(t["refs"])):
                raise ValueError("lost prior evidence")
            for field in ("identity","logic","concept","question","previous_rule","evidence","legacy_evidence"):
                if field in old and old[field] != t.get(field):
                    raise ValueError("changed identity or evidence")
            if old.get("observed") != t.get("observed") and old.get("observed") and (
                    not t.get("correction_evidence") or not _legacy and
                    t["correction_evidence"] == old.get("correction_evidence")):
                raise ValueError("unsupported behavior change")
        if t["kind"]=="rule":
            if t.get("status")=="Specified" and (readiness(t) or not t.get("source_check")
                    or not t.get("semantic_review")):
                raise ValueError("incomplete specification or review")
            if t.get("successors") and (k in t["successors"] or not t.get("replacement_reason")):
                raise ValueError("missing replacement evidence")
            if any((changes.get(s) or records.get(s, {})).get("kind") != "rule"
                   for s in t.get("successors", ())):
                raise ValueError("invalid rule replacement")
        fields[k] = sorted(f for f in t if old.get(f)!=t[f])
    current = records | changes
    before = tasks(records,reviews,checks)
    previous = {}
    for table,updates in ((reviews,findings),(checks,resolutions)):
        for k,t in updates.items():
            if k not in table or digest(table[k]) != expected.get(k):
                raise ValueError("stale review")
            transition(table[k],t)
            previous[k] = digest(table[k])
            if table is reviews:
                if not set(table[k].get("rules",[])) <= set(t["rules"]):
                    raise ValueError("lost rule links")
                if any(current.get(r,{}).get("kind") not in {"rule","baseline"} for r in t["rules"]):
                    raise ValueError("broken review")
    decisions = reviews | findings
    checked = checks | resolutions
    after = tasks(current,decisions,checked)
    stats = dict(before=Counter(before.values()), after=Counter(after.values()),
                 removed=len(before.keys()-after.keys()), added=len(after.keys()-before.keys()),
                 completed=sum(k not in after and (decisions.get(k) or checked.get(k) or {}).get("status")!="Deferred" for k in before),
                 promotions=sum(k in records and records[k].get("status")!="Specified" and
                                r.get("status")=="Specified" for k,r in changes.items()),
                 rules=Counter(delta["decisions"][k] for k,r in changes.items() if r["kind"]=="rule"),
                 deferred=sum(r["status"]=="Deferred" for r in [*findings.values(),*resolutions.values()]))
    value = dict(revision=delta, reviews=findings, review_digest=digest(findings),
                 resolutions=resolutions, prior_reviews=previous, fields=fields, metrics=stats,
                 remaining_count=stats["after"]["Discovery"], mode="review")
    if not _legacy:
        value["format"] = 2
    return (current,decisions,checked,digest(value)), value


def resume(directory, prior, gate_path, stop=None):
    from .closure import increment_paths
    gate = read(gate_path)
    report = read(directory/"closure.json.gz")
    if gate["parent"]!=digest(report):
        raise ValueError("gate mismatch")
    records = dict(prior)
    # Gate already binds the approved pilot through catalog and structural batch hashes.
    catalog = read(directory/"catalog.json.gz")
    if digest(catalog)!=report["catalog"]:
        raise ValueError("catalog mismatch")
    for ref in catalog["batches"]:
        part = read(directory/ref["file"])
        if digest(part)!=ref["digest"]:
            raise ValueError("batch mismatch")
        records.update(part["logic"])
        records.update({k:dict(kind="source",refs=[]) for k in part["sources"]})
    rules = read(directory/"rules.json.gz")
    if digest(rules)!=report["parent"]:
        raise ValueError("rule chain mismatch")
    records.update(rules["changes"])
    paths = increment_paths(directory)[:stop]
    n = len(gate["increments"])
    if len(paths)<n:
        raise ValueError("gate is ahead of chain")
    for path,signature in zip(paths,gate["increments"]):
        delta = read(path)
        if digest(delta)!=signature:
            raise ValueError("gate history mismatch")
        records.update(delta["revision"]["changes"])
    validate(records)
    state = records, gate["review"], initial_checks(gate), digest(gate)
    for path in paths[n:]:
        delta = read(path)
        rev = delta["revision"]
        state, replay = apply(state,rev["changes"],delta["reviews"],
                              expected=dict(rev["previous"] | delta["prior_reviews"],head=rev["parent"]),
                              reason=rev["reason"], resolutions=delta["resolutions"],
                              _legacy="format" not in delta)
        if replay is None or delta["gate"]!=gate_path.name:
            raise ValueError("wrong review base")
        replay["gate"] = gate_path.name
        state = (*state[:3],digest(replay))
        if digest(replay)!=digest(delta):
            raise ValueError("revision replay mismatch")
    return state


def cycle(directory, state, choose, write=False):
    """Run supplied evidence handlers until exhausted or no handler can make progress."""
    from .closure import advance, increment_paths
    seen = set()
    while True:
        work = tasks(*state[:3])
        if not work:
            return state, "empty"
        plan = choose(state,work)
        if not plan:
            return state, "no evidence handler for remaining tasks"
        # A fresh checkpoint or reworded reason does not constitute new evidence.
        fingerprint = digest({
            name: {k: {field: value for field, value in row.items() if field != "reason"}
                   for k, row in (plan.get(name) or {}).items()}
            for name in ("proposals", "findings", "resolutions")
        })
        if fingerprint in seen:
            return state, "repeated proposal"
        seen.add(fingerprint)
        if "_legacy" in plan:
            raise ValueError("legacy format is replay-only")
        state, delta = advance(directory,None,None,write=write,number=len(increment_paths(directory))+1,
                               state=state,**plan)
        if not delta:
            return state, "unchanged evidence"
        if not write:
            return state, "preview"


def reactivation(state, requests, groups, evidence, reason):
    """Build a scoped proposal after an approved evidence version arrives."""
    if not evidence or not reason.strip():
        raise ValueError("missing new evidence")
    selected = set(groups)
    keys = set()
    found = set()
    for group, _, row in requests:
        if group in selected:
            found.add(group)
            keys.update(row["refs"])
    if not selected or found != selected:
        raise ValueError("unknown material request")
    reviews = state[1]
    findings, expected = {}, {"head": state[3]}
    for key in sorted(keys):
        old = reviews[key]
        if old["status"] not in ("Deferred","Support","Reviewed"):
            continue
        signature = digest(evidence)
        if signature in old.get("evidence_versions", ()):
            continue
        findings[key] = dict(status="Reopened", reason=reason, rules=old.get("rules",[]),
                             evidence=evidence,
                             evidence_versions=[*old.get("evidence_versions",()),signature])
        expected[key] = digest(old)
    return dict(proposals={}, findings=findings, expected=expected, reason=reason)


def evidence_requests(directory, state, gate):
    """Project existing material requests through current rule links, without copying history."""
    from collections import defaultdict
    from .closure import POLICY
    records, reviews, _, _ = state
    closure = read(directory/"closure.json.gz")
    if digest(closure) != gate["parent"]:
        raise ValueError("request base mismatch")
    issues = {}
    for ref in closure["reviews"]:
        batch = read(directory/ref["file"])
        if digest(batch) != ref["digest"]:
            raise ValueError("request history mismatch")
        issues.update(batch["issues"])
    links = defaultdict(set)
    for k, item in records.items():
        if item["kind"] in {"rule","binding"}:
            for key in item["refs"]:
                if key in reviews:
                    links[key].add(item.get("rule", k))
    for k, item in reviews.items():
        links[k].update(item.get("rules", ()))
    for group, ids in gate["requests"].items():
        category = group.split("/",1)[0]
        if category == "Design-decision-required":
            # Shared implementation is optional. Keep distinct scopes in discovery.
            continue
        if category == "Source-resolvable":
            raise ValueError("actionable request")
        for key in ids:
            item = issues[key]
            scope = item["refs"]
            if (category != item["category"] or not scope or not item.get("unknown")
                    or not item["trigger"] or not item["blocks"] or not item["observed"]):
                raise ValueError("insufficient evidence request")
            pending = [k for k in scope if reviews[k]["status"] not in {"Support","Reviewed","Deferred"}]
            affected = sorted(set(item["rules"]).union(*(links[k] for k in scope)))
            if any(r not in records for r in affected):
                raise ValueError("missing rule impact")
            yield group, key, dict(item, material=POLICY[category][0], rules=affected,
                                   state="Open" if pending else "Deferred", pending=pending,
                                   source_review={k:records[k]["ranges"] for k in scope})


def report(directory, state):
    """Derived summary only. Never persist a parallel task registry."""
    from .closure import increment_paths
    records, reviews, checks, head = state
    changes = Counter()
    updated, new, promoted, confirmed = set(), set(), set(), set()
    paths = increment_paths(directory)
    for path in paths:
        delta = read(path)
        if delta.get("mode") != "review":
            continue
        for key, row in delta["revision"]["changes"].items():
            if row["kind"] != "rule":
                continue
            fields = delta["fields"][key]
            if key not in delta["revision"]["previous"]:
                new.add(key)
            elif "confirmation" in fields:
                confirmed.add(key)
            else:
                updated.add(key)
            if "status" in fields and row.get("status") == "Specified" and key not in new:
                promoted.add(key)
        for name in ("completed", "added", "deferred"):
            changes[name] += delta["metrics"][name]
    if paths and digest(read(paths[-1])) != head:
        raise ValueError("report requires latest checkpoint")
    touched = (updated | confirmed) - new
    return dict(increment=len(paths), head=head, totals=dict(changes),
                new=len(new), updated=len(updated-new), promoted=len(promoted),
                confirmed=len(confirmed), existing_touched=len(touched),
                confirmation_only=len(touched-updated),
                work=dict(Counter(tasks(records,reviews,checks).values())),
                reviews=dict(Counter(t["status"] for t in reviews.values())),
                rules=dict(Counter(t.get("status","partial") for t in records.values()
                                   if t["kind"] in {"rule","baseline"} and not t.get("successors"))))


if __name__ == "__main__":
    import argparse
    from pathlib import Path
    from .knowledge import restore
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("directory", "baseline", "pilot", "gate"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--queue", action="store_true", help="print restricted task IDs locally")
    args = parser.parse_args()
    prior = restore(read(args.baseline), read(args.pilot)["revision"])
    current = resume(args.directory, prior, args.gate)
    summary = report(args.directory, current)
    requests = evidence_requests(args.directory, current, read(args.gate))
    groups = {}
    for group, _, item in requests:
        if group not in groups or item["pending"]:
            groups[group] = item["state"]
    summary["evidence_groups"] = dict(Counter(groups.values()))
    print(summary)
    if args.queue:
        for key, category in sorted(tasks(*current[:3]).items()):
            print(category, key)
