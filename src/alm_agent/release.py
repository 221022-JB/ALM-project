"""Read-only projections for the discovery gate. No registry writes or SQL execution."""
from collections import Counter, defaultdict
import re

from .closure import increment_paths, open_batches, review_queue, divergent_links
from .full import read
from .knowledge import digest, restore, readiness, validate


def evidence_groups(issues):
    """Group material requests without merging distinct scopes, versions or decisions."""
    groups = defaultdict(list)
    for key, row in issues.items():
        category, subject = row["category"], row["subject"]
        if category == "Source-resolvable":
            continue
        if category in ("External-source-dependent", "Metadata-dependent"):
            if isinstance(subject, list) and len(subject) == 2:
                subject = subject[1]
        else:
            # Scope is not a dictionary key or evidence of shared intent.
            subject = key
        groups[category + "/" + subject].append(key)
    return {k: sorted(ids) for k, ids in groups.items()}


def decision(row, kinds, calls, linked):
    role = row.get("role")
    if not role:
        return {"Reviewed": "Reviewed", "Not Applicable": "Support"}.get(row["review"], "Partial"), "pilot"
    if role == "support":
        if kinds & {"query", "CURSOR", "RETURN", "FETCH", "dynamic"}:
            return "Partial", "unexpected execution"
        return "Support", row["reason"]
    if role == "control or call":
        if any(c["state"] in ("Resolved Local", "Resolved Cross-source") for c in calls):
            return "Partial", "delegation and error propagation"
        if kinds & {"LOOP", "EXIT", "FETCH", "OPEN", "CLOSE", "FORALL", "collection_candidate"}:
            return "Partial", "iteration or collection lifetime"
        if kinds & {"branch", "RAISE"}:
            return "Partial", "conditional execution or failure"
        if any(c["state"] != "Resolved Built-in" for c in calls):
            return "Partial", "external side effects"
        return "Support", "control without business mutation"
    if linked:
        return "Partial", "scope linked, verify remaining branches"
    return "Partial", "unmapped calculation or data movement"


def sql_contract(op):
    """Keep exact token endpoints, including outer/inner query levels."""
    parts = defaultdict(list)
    for tag, a, b, depth in op["clauses"]:
        parts[tag].append([a,b,depth])
    expressions = [measures(text) for level, text in op["expressions"]]
    return dict(site=op["site"], action=op["kind"], spans=dict(parts), measures=expressions)


def projection(directory, baseline, pilot, annotations, stop=None):
    report = read(directory / "closure.json.gz")
    catalog = read(directory / "catalog.json.gz")
    prior = restore(baseline, pilot["revision"])
    parts = list(open_batches(directory, catalog, pilot))
    logic = {k:v for k,v in prior.items() if v["kind"] == "logic"}
    sources = {k:v["index"] for k,v in prior.items() if v["kind"] == "source"}
    sites, events, domains = defaultdict(list), defaultdict(list), {}
    issues = dict(report["decisions"])
    data = prior.copy()
    for p, ref in zip(parts, report["reviews"]):
        sources.update(p["sources"])
        domains.update(p["domains"])
        logic.update(p["logic"])
        data.update(p["logic"])
        data.update({k:dict(kind="source",refs=[]) for k in p["sources"]})
        issues.update(read(directory/ref["file"])["issues"])
        for call in p["calls"]:
            for key in call["logic"]:
                sites[key].append(call)
    for x in sources.values():
        for e in x["structures"]:
            events[e["logic"][0]].append(e)
    data.update(read(directory/"rules.json.gz")["changes"])
    chain = []
    dispositions = {}
    for path in increment_paths(directory)[:stop]:
        value = read(path)
        chain.append(digest(value))
        data.update(value["revision"]["changes"])
        dispositions.update(value["reviews"])
    validate(data)
    pending, partial = review_queue(directory, stop)
    direct = defaultdict(set)
    contracts = {}
    for key, row in data.items():
        if row["kind"] not in {"baseline", "rule"}:
            continue
        links = {k for k in row["refs"] if k in logic}
        if row["kind"] == "baseline":
            links.update(k for k,t in logic.items() if key in t.get("rules", []))
            original = next(t for t in baseline["rules"] if t["id"] == key)
            links.update(k for k,t in logic.items() if t["source"] == original["procedure"]
                         and any(a<=j and i<=b for a,b in t["ranges"] for i,j in original["source_ranges"]))
        if not links:
            raise ValueError("orphan rule: "+key)
        if row.get("locator"):
            for ref, positions in row["evidence"].items():
                if ref not in links:
                    raise ValueError("unlinked expression")
                for i,j,a,b,name in positions:
                    expr = logic[ref]["operations"][i]["expressions"][j][1]
                    if not 0 <= a < b <= len(expr) or not expr[a:b].endswith(" AS "+name):
                        raise ValueError("invalid expression binding")
        if row["kind"] == "baseline":
            row = dict(row, inputs=original["inputs"], outputs=original["outputs"],
                       observed=original["observed_logic"])
        contracts[key] = dict(scope=sorted(links), missing=readiness(row),
                              status=row.get("status","v2 partial"))
        for k in links:
            direct[k].add(key)
    for overlap in annotations.get("pending_conflicts", []):
        if not set(overlap["logic"]) <= logic.keys() or not set(overlap["existing"]) <= contracts.keys():
            raise ValueError("unresolved overlap reference")
    for sample in annotations.get("samples", []):
        if sample["rule"] not in contracts or sample["source"] not in sources:
            raise ValueError("bad sample")
        if sample["version"] != sources[sample["source"]]["version"]:
            raise ValueError("stale sample")
        if not any(logic[k]["source"] == sample["source"] for k in contracts[sample["rule"]]["scope"]):
            raise ValueError("sample scope mismatch")
    if not set(annotations.get("review", {})) <= logic.keys():
        raise ValueError("unknown review")
    rows, by_source = {}, defaultdict(list)
    for k, t in logic.items():
        by_source[t["source"]].append(k)
        calls = sites[k]
        kinds = {e["kind"] for e in events[k]}
        refs = sorted(direct[k])
        status, reason = decision(t, kinds, calls, refs)
        disposition = dispositions.get(k, {})
        if disposition.get("status") == "Support":
            status, reason = "Support", disposition["reason"]
        review = annotations.get("review", {}).get(k)
        if review:
            if not review["reason"] or review["status"] not in {"Reviewed","Support","Partial"}:
                raise ValueError("missing rationale")
            status, reason = review["status"], review["reason"]
        risk = sorted(kinds & {"CASE","DECODE","LOOP","RETURN","dynamic","FORALL","branch",
                               "FETCH","handler_section","ROLLBACK","COMMIT","RAISE","EXIT","MERGE"})
        sql = [sql_contract(o) for o in t.get("operations", [])]
        state = [site for _,site in t.get("state", [])]
        # Rule references and proposed reuse are separate; never promote token matches.
        related = sorted(set(disposition.get("rules", [])) - set(refs))
        if related and not refs:
            reason = "candidate only, compare caller and state"
        if not set(related) <= contracts.keys():
            raise ValueError("broken candidate reference")
        if k in pending and not review:
            status = "Unreviewed"
        rows[k] = dict(status=status, reason=reason, rules=refs, candidates=related,
                       sites=[c["site"] for c in calls], risks=risk, sql=sql, state=state,
                       context=t.get("enclosing",[]), scope=t.get("unit",t["source"]))
    for keys in by_source.values():
        keys.sort(key=lambda k: logic[k]["ranges"][0][0])
        for i,k in enumerate(keys):
            rows[k]["adjacent"] = keys[max(i-1,0):i]+keys[i+1:i+2]
    for key, c in contracts.items():
        c["calls"] = sorted({a for k in c["scope"] for a in rows[k]["sites"]})
        c["handlers"] = sorted({e["id"] for k in c["scope"]
                                for e in sources[logic[k]["source"]]["structures"]
                                if e["kind"]=="handler_section" and
                                (rows[k]["scope"] == e["unit"] or rows[k]["scope"].startswith(e["unit"]+"/"))})
    impacts = {}
    for key, issue in issues.items():
        affected = set(issue["refs"]) & logic.keys()
        if issue["category"] == "Design-decision-required":
            affected.update(k for k,row in rows.items() if row["scope"] in issue["refs"])
        impacts[key] = sorted({r for k in affected for r in rows[k]["rules"]})
    groups = evidence_groups(issues)
    queue = sorted((k for k in pending if rows[k]["status"] in {"Partial","Unreviewed"}),
                   key=lambda k:(-len(logic[k]["branches"]),-len(logic[k]["state"]),k))
    comparisons = {}
    for key, item in partial.items():
        if not item.get("anchors"):
            continue
        def context(k):
            t = logic[k]
            return dict(io=t["io"], unit=t["unit"], domain=domains[t["source"]],
                        path=t["enclosing"], state=[x[0] for x in t["state"]],
                        adjacent=[logic[n].get("token_digest") for n in rows[k]["adjacent"]],
                        calls=[a["target"] or a["name"] for a in sites[k]],
                        handlers=[e["id"] for e in sources[t["source"]]["structures"]
                                  if e["kind"]=="handler_section"])
        target = context(key)
        comparisons[key] = {a:sorted(f for f,v in context(a).items() if v!=target[f])
                            for a in item["anchors"]}
    incomplete_sql = [k for k,r in rows.items() if any(
        item is None for op in r["sql"] for item in op["measures"])]
    observed = [k for k in queue if any(
        item for op in rows[k]["sql"] for item in op["measures"])]
    program_work = defaultdict(set)
    for k,t in rows.items():
        program_work[t["scope"]].add(k)
        for e in events[k]:
            program_work[e["unit"]].add(k)
    if program_work.keys()!=catalog["programs"].keys():
        raise ValueError("missing program coverage")
    program_status = {k:dict(Counter(rows[x]["status"] for x in refs))
                      for k,refs in program_work.items()}
    if annotations.get("gate") == "PASS" and any(
            r["status"] in {"Partial","Unreviewed"} for r in rows.values()):
        raise ValueError("open review at release")
    summary = dict(open_sql_candidates=len(observed), uncertain_sql=len(incomplete_sql),
                   status=Counter(r["status"] for r in rows.values()),
                   specifications=Counter(c["status"] for c in contracts.values()),
                   requests=Counter(k.split("/")[0] for k in groups),
                   pending=len(queue), reuse=len(comparisons), sources=len(sources),
                   programs=len(catalog["programs"]))
    return dict(program_status=program_status, uncertain_sql=incomplete_sql, open_sql_candidates=observed, parent=digest(report), increments=chain, summary=summary, review=rows, queue=queue,
                contracts=contracts, requests=groups, issue_rules=impacts,
                differences=comparisons, divergences=divergent_links(directory, stop),
                annotations=annotations)


def measures(text):
    """Offsets in saved expression text. Never split inside strings or function arguments."""
    from .plsql import LEX
    if re.search(r"(?i)(?:^|\s)N?Q'", text):
        return None
    tokens = list(LEX.finditer(text))
    if not tokens:
        return None
    depth, start, spans = 0, 1, []
    for i, match in enumerate(tokens):
        word = match[0]
        if word == "(":
            depth += 1
        elif word == ")":
            depth -= 1
        elif word == "," and depth == 0:
            spans.append((start,i))
            start = i+1
        if depth < 0:
            return None
    if depth:
        return None
    spans.append((start,len(tokens)))
    result = []
    for a,b in spans:
        if a >= b:
            return None
        words = [m[0].upper() for m in tokens[a:b]]
        features = set(words) & set("CASE DECODE NVL NVL2 SUM AVG MIN MAX COUNT OVER LEAST GREATEST ROUND TRUNC CEIL FLOOR POWER EXP LN ADD_MONTHS LAST_DAY MONTHS_BETWEEN RATIO_TO_REPORT * / + -".split())
        if features:
            alias = words[-1] if len(words)>1 and words[-2]=="AS" else None
            result.append([tokens[a].start(), tokens[b-1].end(), alias, sorted(features)])
    return result


def check_samples(samples, archive, manifest):
    """Re-read only sampled source members. Compare full member and selected line digests."""
    from hashlib import sha256
    import zipfile

    files = {f["member"]:f for f in manifest["files"]}
    with zipfile.ZipFile(archive) as z:
        for sample in samples:
            f = files[sample["member"]]
            raw = z.read(f["member"])
            if sha256(raw).hexdigest() != sample["version"] or f["sha256"] != sample["version"]:
                raise ValueError("different sample member")
            start, end = sample["lines"]
            lines = raw.decode(f["encoding"]).splitlines()
            if not 1 <= start <= end <= len(lines):
                raise ValueError("invalid sample bounds")
            body = "\n".join(lines[start-1:end])
            if digest(body) != sample["sha256"] or not all(
                    m in " ".join(body.split()) for m in sample["markers"]):
                raise ValueError("sample evidence mismatch")


def _columns(text):
    """Split the normalized, explicit projections stored by the discovery toolkit."""
    from .plsql import LEX
    parts, depth = [[]], 0
    for match in LEX.finditer(text):
        word = match[0]
        depth += (word == "(") - (word == ")")
        if depth < 0:
            raise ValueError("invalid projection depth")
        if depth == 0 and word == ",":
            parts.append([])
        else:
            parts[-1].append(word)
    if depth or not all(parts):
        raise ValueError("incomplete projection")
    return [" ".join(part) for part in parts]


def check_contracts(state):
    """Check references, positions and expression signatures, not financial equivalence."""
    records, reviews, checks, _ = state
    totals = Counter()
    linked = set()
    for key, review in reviews.items():
        for rid in review.get("rules", []):
            if key not in records[rid]["refs"]:
                raise ValueError("unlinked review")
            linked.add(rid)
            totals["links"] += 1
    for rid, rule in records.items():
        if rule["kind"] != "rule" or rule.get("successors"):
            continue
        if rid not in linked:
            raise ValueError("orphan specification")
        if rule["status"] == "Specified" and (readiness(rule) or not (
                rule.get("source_check") and rule.get("semantic_review")
                or checks.get(rid, {}).get("status") == "Reviewed")):
            raise ValueError("missing specification evidence")
        def verify_slots(key, i, j, slots, complete):
            if key not in rule["refs"] or min(i,j) < 0:
                raise ValueError("invalid operation reference")
            op = records[key]["operations"][i]
            target = op["targets"][0]
            names = _columns(target[target.index("(")+1:target.index(")")])
            expressions = _columns(op["expressions"][j][1][6:])
            if len(expressions) != len(names) or (complete and
                    sorted(slot[0] for slot in slots) != list(range(1,len(names)+1))):
                raise ValueError("projection arity")
            for pos, name, signature in slots:
                if (not 1 <= pos <= len(names) or name != names[pos-1]
                        or digest(expressions[pos-1]) != signature):
                    raise ValueError("incorrect destination or formula")
            totals["row_slots" if complete else "selected_slots"] += len(slots)
        for key, slots in rule.get("projection_map", {}).items():
            for slot in slots:
                verify_slots(key, slot["op"], slot["projection"],
                             [(slot["position"],slot["target"],slot["expression_digest"])],False)
        for key, path in rule.get("row_contract", {}).get("paths", {}).items():
            for row in path["paths"]:
                verify_slots(key,row["operation"],row["projection"],
                             [s for group in row["slots"].values() for s in group],True)
    return dict(totals)


def check_review_sources(state, archive, manifest, baseline):
    """Validate current line references against approved members without SQL execution."""
    import zipfile
    from hashlib import sha256
    files = {f["member"]: f for f in manifest["files"]}
    sources = {p["procedure_id"]: p for p in baseline["procedures"]}
    references = defaultdict(set)
    for table, field in zip(state[:2], ("source_check", "evidence")):
        for item in table.values():
            for ref in item.get(field, []):
                if not isinstance(ref, dict) or "source" not in ref:
                    continue
                start, end = ref["lines"]
                references[ref["source"]].add((start,end,ref["hash"]))
    count = 0
    with zipfile.ZipFile(archive) as z:
        for root, spans in references.items():
            source = sources[root]
            f = files[source["file"]]
            raw = z.read(f["member"])
            if sha256(raw).hexdigest() != source["sha256"] or f["sha256"] != source["sha256"]:
                raise ValueError("review member changed")
            lines = raw.decode(f["encoding"]).splitlines()
            for start, end, signature in spans:
                if not 1 <= start <= end <= len(lines) or digest(lines[start-1:end]) != signature:
                    raise ValueError("review line mismatch")
                count += 1
    return count


def verify_projection(directory, baseline, pilot, path):
    from .closure import verify
    from .discovery import external_report
    saved = read(external_report(path))
    verified = verify(directory, baseline, pilot)
    result = projection(directory, baseline, pilot, saved["annotations"],len(saved["increments"]))
    if digest(saved) != digest(result):
        raise ValueError("stale gate evidence")
    return dict(historical=result["summary"],current=verified.get("work"),rules=verified["effective_rules"])


if __name__ == "__main__":
    import argparse
    from pathlib import Path
    from .discovery import external_report
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("directory", "baseline", "pilot", "report"):
        cli.add_argument(name, type=Path)
    cli.add_argument("--samples", nargs=2, type=Path, metavar=("ARCHIVE", "MANIFEST"))
    args = cli.parse_args()
    if args.samples:
        archive, manifest = args.samples
        samples = read(external_report(args.report))["annotations"]["samples"]
        check_samples(samples, external_report(archive), read(external_report(manifest)))
        from .convergence import resume
        baseline = read(external_report(args.baseline))
        prior = restore(baseline,read(external_report(args.pilot))["revision"])
        state = resume(external_report(args.directory),prior,external_report(args.report))
        print("review ranges", check_review_sources(state,archive,read(manifest),baseline))
        if len(read(args.report)["increments"]) < len(increment_paths(args.directory)):
            print("contracts", check_contracts(state))
    print(verify_projection(external_report(args.directory), read(external_report(args.baseline)),
                            read(external_report(args.pilot)), args.report))
