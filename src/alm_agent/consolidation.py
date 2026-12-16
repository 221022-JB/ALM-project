"""Versioned interpretation over the existing record set. No legacy source parsing."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import unicodedata

from .discovery import external_report
from .full import read
from .finance_terms import RELATED, TERMS
from .integration import baseline, replay, save, verify
from .knowledge import digest, readiness
from .refine import FIELDS, rows
from .reference_usage import affected_rules

CONTRACTS = ("technical_contract",) + FIELDS
DATES = {"금리조정후만기일자": "MaturityBasis.rate_date",
         "유동성조정후만기일자": "MaturityBasis.liquidity_date"}


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold().replace("δ", "delta")
    return re.sub(r"[^a-z0-9가-힣]", "", text)


def vocabulary(links, terms=TERMS, related=RELATED):
    result, names = {}, {}
    for key, (parent, role, purpose, expressions, rules) in terms.items():
        result[key] = dict(parent=parent, role=role, purpose=purpose,
                           expressions=expressions.split("|"), anchors=rules.split())
    for key, (expressions, targets) in related.items():
        if key in result or not set(targets.split()) <= terms.keys():
            raise ValueError("ambiguous related term")
        result[key] = dict(role="related", expressions=expressions.split("|"),
                           related=targets.split(), anchors=[], parent="")
    for key, term in result.items():
        if not set(term["anchors"]) <= links.keys():
            raise ValueError("missing rule for " + key)
        for name in term["expressions"]:
            label = normalize(name)
            if not label or names.setdefault(label, key) != key:
                raise ValueError("ambiguous expression " + name)
        node, seen = term["parent"], {key}
        while node:
            if node in seen or node not in terms:
                raise ValueError("invalid parent for " + key)
            seen.add(node)
            node = result[node]["parent"]
    return result


def resolve(text: str, terms: dict) -> list:
    """Prefer specific spans. Unknown compound phrases remain contextual hypotheses."""
    original = unicodedata.normalize("NFKC", text).casefold().replace("δ", "delta")
    offsets = [m.start() for m in re.finditer("[a-z0-9가-힣]", original)]
    query = normalize(original)
    matches = []
    for key, term in terms.items():
        for name in term["expressions"]:
            token = normalize(name)
            for match in re.finditer(re.escape(token), query):
                start, end = match.span()
                # Bound acronyms against original tokens, before folding separators.
                left, right = offsets[start], offsets[end-1]+1
                if token.isascii() and len(token) <= 5 and (
                        (left and original[left-1].isascii() and original[left-1].isalpha())
                        or (right < len(original) and original[right].isascii() and original[right].isalpha())):
                    continue
                matches.append((start, end, key))
    return sorted({key for start, end, key in matches
                   if not any(a <= start and end <= b and b-a > end-start for a,b,_ in matches)})


def scope_fields(rule, edge, model):
    """Only contract-bound sites. Record assignments are not persisted writes."""
    selected = set(rule.get("technical_contract", {}).get("statements", []))
    for logic in edge["logic"]:
        for stmt in model["statement_contracts"].get(logic, []):
            if stmt["site"] in selected:
                yield stmt


def project(base, records, model, requests, terms=TERMS, related=RELATED):
    links = model["links"]
    topics = vocabulary(links, terms, related)
    functions = {p["procedure_id"]: p["business_function"] for p in base["procedures"]}
    issues = defaultdict(set)
    for group, iid, request in requests:
        if iid not in model["requests"][group]["issues"]:
            raise ValueError("missing request " + iid)
        if not set(request["rules"]) <= links.keys():
            raise ValueError("dangling request rule " + iid)
        for ref in request["rules"]:
            issues[ref].add(iid)
    rules = {}
    for rid, edge in links.items():
        rule = records[rid]
        if not set(rule.get("dependencies", [])) <= links.keys():
            raise ValueError("unknown predecessor " + rid)
        if not edge["domains"] or not edge["programs"]:
            raise ValueError("missing business context " + rid)
        # Preserve distinction between a rule and other work in its program.
        if rule["concept"] != edge["concept"] or not set(edge["logic"]) <= set(rule["refs"]):
            raise ValueError("stale rule link " + rid)
        names = [functions[p] for p in edge["programs"]]
        titles = [records[edge["concept"]]["inferred"]]
        info = {}
        for source, labels in (("concept", titles), ("program", names)):
            info[source] = sorted({t for label in labels for t in resolve(label, topics)})
        info["requests"] = sorted(issues[rid])
        rules[rid] = info
    if set(rules) != {k for k,v in records.items() if v["kind"] == "rule"}:
        raise ValueError("incomplete finance projection")
    return dict(terms=topics, rules=rules, functions=functions, dates=DATES,
                basis="research interpretation; not official equivalence",
                source=digest({k:v for k,v in model.items() if k != "finance"}),
                records=digest({k:records[k] for k in links}))


def search(text, records, model):
    view = model["finance"]
    terms = view["terms"]
    query = normalize(text)
    if not query:
        raise ValueError("empty search")
    matched = resolve(text, terms)
    targets = {t for t in matched if terms[t]["role"] != "related"}
    nearby = {v for t in matched for v in terms[t].get("related", [])}
    for _ in range(len(terms)):
        children = {t for t,v in terms.items() if v["parent"] in targets} - targets
        if not children:
            break
        targets.update(children)
    hits = defaultdict(set)
    for t in sorted(targets | nearby):
        for key in terms[t]["anchors"]:
            hits[key].add(("related:" if t in nearby else "interpretation:") + t)
    short = query.isascii() and len(query) <= 5 and query.isalpha()
    def contains(value):
        if short:
            return re.search(r"(?<![a-z])" + query + r"(?![a-z])", str(value).casefold())
        return query in normalize(str(value))
    tables = model["metadata"]["tables"]
    for key, edge in model["links"].items():
        info = view["rules"][key]
        for field in ("concept", "program"):
            for t in targets.intersection(info[field]):
                hits[key].add(field + "_candidate:" + t)
        rule = records[key]
        concept = records[edge["concept"]]
        for kind, values in (
            ("identity", [key, edge["concept"], *edge["programs"]]),
            ("label", [concept["inferred"], *concept["aliases"]]),
            ("context", [*edge["domains"], *(view["functions"][p] for p in edge["programs"])]),
            ("layout", [s for tab in edge["tables"] for s in (tab, tables[tab]["label"])]),
            ("rule_text", [rule.get(k, "") for k in ("observed", "inputs", "outputs", "eligibility",
                                                     "grain", "boundary", "nulls", "exceptions")]),
            ("code_context", [rule.get("code_contract", {}).get("comparisons", [])]),
            ("reference", [rule.get("reference_contract", {}).get("class_roles", {})]),
        ):
            if any(contains(value) for value in values):
                hits[key].add(kind)
    # Keep the legacy search available, including layout terms and domain descriptions.
    from .semantic import search as legacy_search
    for rid,_ in legacy_search(text, records, model):
        if not short or rid in hits:
            hits[rid].add("legacy_candidate")
    def ranking(k):
        return (0 if any(x.startswith("interpretation:") for x in hits[k]) else
                1 if "identity" in hits[k] or "label" in hits[k] else
                2 if any(x.startswith(("related:", "concept_candidate:")) for x in hits[k]) else 3, k)
    exact = [k for k in matched if any(normalize(x) == query for x in terms[k]["expressions"])]
    programs = {p:name for p,name in view["functions"].items() if contains(p) or contains(name)}
    return dict(basis=view["basis"], exact_expressions=exact, program_matches=programs,
                contextual_only=not bool(exact), terms={k:terms[k] for k in matched},
                results={k:sorted(hits[k]) for k in sorted(hits, key=ranking)})


class Workbench:
    """Ephemeral joins on IDs. Only the reviewed interpretation goes into revisions."""

    def __init__(self, base, records, model, requests):
        self.base, self.records, self.model = base, records, model
        self.view = model["finance"]
        self.links = model["links"]
        self.requests = {i:(g,req) for g,i,req in requests}
        self.consumers = defaultdict(set)
        self.readers = defaultdict(set)
        self.writers = defaultdict(set)
        self.io = {}
        self.siblings = defaultdict(set)
        self.sites = defaultdict(list)
        for rid, edge in self.links.items():
            for dep in records[rid].get("dependencies", []):
                self.consumers[dep].add(rid)
            for key in edge["logic"]:
                self.siblings[key].add(rid)
                self.sites[rid].extend(model["reference_usage"]["sites"].get(key, []))
            statements = list(scope_fields(records[rid], edge, model))
            inputs = {x for stmt in statements for x in stmt["inputs"] if "." in x}
            writes = {w[2] for stmt in statements if stmt["kind"] in ("INSERT", "MERGE", "UPDATE")
                      for w in stmt["writes"] if "." in w[2]}
            self.io[rid] = inputs, writes
            for col in inputs:
                self.readers[col].add(rid)
            for col in writes:
                self.writers[col].add(rid)

    def impact(self, rid, downstream=True):
        """One hop, retaining the shared field. A potential reader is not a realized impact."""
        inputs, outputs = self.io[rid]
        by_field = self.readers if downstream else self.writers
        peers = defaultdict(list)
        for col in sorted(outputs if downstream else inputs):
            for other in sorted(by_field[col] - {rid}):
                peers[other].append(col)
        declared = self.consumers[rid] if downstream else self.records[rid].get("dependencies", [])
        return dict(declared=sorted(declared), column_candidates=dict(peers))

    def settings(self, root, group, row=None):
        data = rows(root, self.model, "reference")
        ids = self.model["metadata"]["reference"][group]["rows"]
        if row is not None and row not in ids:
            raise ValueError("record not in requested group")
        allowed = ("REG_SEQNO", "UZ_YN", "MRK_SER", "REF_AMT", "COM_INFO_")
        for i in ids if row is None else [row]:
            item = data[i-2]
            if item["COM_INFO_CLSS_ID"] != group:
                raise ValueError("class mismatch")
            rules = affected_rules(self.model, group, i)
            yield dict(record=i, fields={k:v for k,v in item.items() if k.startswith(allowed)},
                       candidates=rules, sites={rid:[
                           [site["site"],use["restrictions"]] for site in self.sites[rid]
                           if site["group"] == group for use in site["uses"] if i in use["scope_rows"]]
                           for rid in rules})

    def program(self, program):
        """Keep entry points discoverable even when they have no rule of their own."""
        execution = self.model["execution"]
        plan = self.model["plan"]["programs"][program]
        return dict(name=self.view["functions"][program], rules=plan["rules"],
                    priority=plan["priority"], job=execution["jobs"].get(program),
                    entries=[s for s in execution["shell"] if s["program"] == program],
                    calls=[v for v in execution["calls"] if program in (v["parent"],v["child"])],
                    candidates=[self.base["dependency_review"][i] for i in plan["data_edges"]])

    def compare(self, ids):
        """Compare specific contracts without treating matching text as equivalence."""
        ids = list(dict.fromkeys(ids))
        if len(ids) < 2:
            raise ValueError("choose distinct rules")
        items = {rid:self.detail(rid) for rid in ids}
        checks = ("grain", "inputs", "outputs", "eligibility", "observed", "branches",
                  "nulls", "boundary", "exceptions", "tests")
        same = [key for key in checks if all(
            row["specification"][key] == items[ids[0]]["specification"][key]
            for row in items.values())]
        return dict(identical_spec_fields=same, differing_fields=[k for k in checks if k not in same],
                    common_topics=sorted(set.intersection(*(set(row["interpretation"])
                                                           for row in items.values()))),
                    methods={k:dict(concept=v["legacy"]["concept"], programs=v["scope"],
                                    specification={f:v["specification"][f] for f in checks},
                                    sources=v["sources"], missing=v["missing_direct_contracts"],
                                    references=sorted(v["contracts"].get("reference_contract", {})
                                                      .get("class_roles", {})))
                             for k,v in items.items()},
                    limitation="Text comparison only. Check units, scope, precision and reference outputs.")

    def detail(self, rid):
        entry = self.links[rid]
        rule = self.records[rid]
        info = self.view["rules"][rid]
        fields = ("inputs", "outputs", "grain", "observed", "eligibility", "excluded",
                  "branches", "iteration", "state", "boundary", "nulls", "exceptions",
                  "external", "tests", "validation", "basis", "status", "evidence")
        requirements = defaultdict(list)
        for iid in info["requests"]:
            group, req = self.requests[iid]
            request = self.model["requests"][group]
            for stage in req["blocks"]:
                requirements[stage].append(dict(issue=iid, group=group, trigger=req["trigger"],
                    subject=req["subject"], unresolved=req["unknown"],
                    group_state=request["state"], support=request["issues"][iid]))
        execution = self.model["execution"]
        programs = entry["programs"]
        indices = {i for p in programs for i in self.model["plan"]["programs"][p]["data_edges"]}
        physical = rule.get("technical_contract", {})
        sources, destinations = self.io[rid]
        dates = {}
        for field in sorted(sources | destinations):
            table, col = field.split(".", 1)
            label = self.model["metadata"]["tables"].get(table, {}).get(
                "columns", {}).get(col, {}).get("label")
            if label in self.view["dates"]:
                dates[field] = self.view["dates"][label]
        reuse = {k:[x for x in v["anchors"] if x != rid] for k,v in self.view["terms"].items()
                 if rid in v["anchors"] and len(v["anchors"]) > 1}
        return dict(rule=rid, legacy=entry, concept=self.records[entry["concept"]],
            compare_before_reuse=reuse, missing_spec_fields=readiness(rule),
            scope={p:self.view["functions"][p] for p in programs},
            interpretation={k:v for k,v in self.view["terms"].items() if rid in v["anchors"]},
            context_candidates=info,
            specification={k:rule[k] for k in fields if k in rule},
            sources={k:{f:self.records[k].get(f) for f in ("source","ranges","token_digest")}
                     for k in entry["logic"]},
            contracts={k:rule[k] for k in CONTRACTS if k in rule},
            reference_sites=self.sites[rid], input_columns=sorted(sources),
            written_columns=sorted(destinations), canonical_candidates=physical.get("canonical", {}),
            adjusted_date_candidates=dates,
            missing_direct_contracts=[k for k in CONTRACTS if k not in rule],
            checks=self.model["plan"]["contracts"][rid], review_by_stage=dict(requirements),
            shared_logic=sorted(set().union(*(self.siblings[k] for k in entry["logic"])) - {rid}),
            upstream=self.impact(rid, False), downstream=self.impact(rid),
            program_candidates=[self.base["dependency_review"][i] for i in sorted(indices)],
            calls=[v for v in execution["calls"] if {v["parent"],v["child"]}.intersection(programs)],
            observed_jobs=[p for p in programs if p in execution["jobs"]],
            limitation="Static scope. No proof of bind, row survival, numeric equivalence or execution order.")

    def audit(self):
        counts = Counter()
        for rid, edge in self.links.items():
            report = self.detail(rid)
            if report["missing_spec_fields"]:
                raise ValueError("missing fields " + rid + str(report["missing_spec_fields"]))
            for k in report["contracts"]:
                counts[k] += 1
            for k in ("input_columns","written_columns","canonical_candidates","adjusted_date_candidates",
                      "interpretation","shared_logic"):
                counts[k] += bool(report[k])
            counts["any_contract"] += bool(report["contracts"])
            counts["missing_physical_io"] += not (report["input_columns"] and report["written_columns"])
            for name in report["review_by_stage"]:
                counts[name] += 1
            counts["column_successor"] += bool(report["downstream"]["column_candidates"])
            counts["declared_successor"] += bool(report["downstream"]["declared"])
            counts["topic_or_context"] += bool(report["interpretation"] or
                any(report["context_candidates"][k] for k in ("concept","program")))
        plans = self.model["plan"]["programs"]
        for p, plan in plans.items():
            if set(plan["rules"]) != {k for k,v in self.links.items() if p in v["programs"]}:
                raise ValueError("inconsistent program " + p)
        return dict(rules=len(self.links), programs_without_rules=sum(not v["rules"] for v in plans.values()),
                    logic=sum(v["kind"] == "logic" for v in self.records.values()), programs=len(self.view["functions"]),
                    domains=len(self.model["plan"]["modules"]), coverage=dict(counts))


def run(directory, write=False):
    base, initial, requests = baseline(directory)
    path = external_report(directory / "phase2")
    model, state, parent, number = replay(path, initial)
    if number < 13 or model["base"] != {"head": initial[3], "discovery": digest(base)}:
        raise ValueError("incompatible baseline")
    verify(model, state, requests)
    if number == 13 and (not parent.startswith("81d30424d95f3da1")
                         or not state[3].startswith("280ae5b073496184")):
        raise ValueError("unexpected revision 013")
    projected = project(base, state[0], model, requests)
    changed = projected != model.get("finance")
    candidate = dict(model, finance=projected)
    work = Workbench(base, state[0], candidate, requests)
    summary = work.audit()
    catalog = read(directory / "monthly-v4" / "catalog.json.gz")
    summary["units"] = len(catalog["programs"])
    if write and changed:
        # A model-only delta. Suppress unrelated integration proposals.
        save(path, initial, candidate, requests, contracts={}, expected_parent=parent)
        restored, after, parent, number = replay(path, initial)
        if restored != candidate or after != state or project(base, after[0], restored, requests) != projected:
            raise ValueError("non-reproducible interpretation")
        changed = False
    summary.update(revision=number, head=parent, state=state[3], preview_changed=changed)
    return work, summary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--term")
    mode.add_argument("--rule")
    mode.add_argument("--program")
    mode.add_argument("--compare", nargs="+")
    mode.add_argument("--group")
    parser.add_argument("--sources", type=Path)
    parser.add_argument("--row", type=int)
    args = parser.parse_args()
    if (args.sources or args.row is not None) and not args.group:
        parser.error("--sources and --row require --group")
    if args.group and not args.sources:
        parser.error("--group requires --sources")
    work, summary = run(args.directory, args.write)
    if args.term:
        summary["query"] = search(args.term, work.records, work.model)
    if args.rule:
        summary["detail"] = work.detail(args.rule)
    if args.program:
        summary["program"] = work.program(args.program)
    if args.compare:
        summary["comparison"] = work.compare(args.compare)
    if args.group:
        summary["settings"] = list(work.settings(external_report(args.sources), args.group, args.row))
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
