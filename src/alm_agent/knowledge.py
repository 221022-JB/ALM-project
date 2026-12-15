"""Versioned, sparse overlays on an immutable discovery baseline (standard library)."""
from collections import Counter, defaultdict
from copy import deepcopy
from hashlib import sha256
import json


def digest(value) -> str:
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                             separators=(",", ":")).encode()).hexdigest()


def link(index: dict, logic: dict) -> dict:
    """Require a disjoint partition, including unsupported and technical spans."""
    count = sum(index["coverage"].values())
    labels = [None] * (count+1)
    for key, item in logic.items():
        if item["source"] != index["source"]:
            continue
        for lo, hi in item["ranges"]:
            if not 1 <= lo <= hi <= count or any(labels[lo:hi+1]):
                raise ValueError("invalid or overlapping evidence: " + key)
            labels[lo:hi+1] = [key]*(hi-lo+1)
    cursor = 1
    totals = Counter()
    for lo, hi, label in index["line_ranges"]:
        if lo != cursor or hi < lo:
            raise ValueError("invalid source partition")
        totals[label] += hi-lo+1
        cursor = hi+1
    if dict(totals) != index["coverage"]:
        raise ValueError("invalid line totals")
    if None in labels[1:]:
        raise ValueError("unclassified source lines")
    units = index["units"]
    for key, unit in units.items():
        if unit["parent"] is None:
            if key != index["source"]:
                raise ValueError("unexpected root")
        else:
            a, b = units[unit["parent"]]["lines"]
            if not a <= unit["lines"][0] <= unit["begin"] <= unit["lines"][1] <= b:
                raise ValueError("invalid unit bounds")
    ids = set()
    for event in index["structures"]:
        lo, hi = event["lines"]
        first, last = units[event["unit"]]["lines"]
        if not first <= lo <= hi <= last or event["id"] in ids:
            raise ValueError("invalid event")
        if event["parent"] and event["parent"] not in ids:
            raise ValueError("unknown parent")
        if event.get("target", index["source"]) not in units:
            raise ValueError("unresolved local reference")
        ids.add(event["id"])
        event["logic"] = list(dict.fromkeys(labels[lo:hi+1]))
    # Count lines once. A container can span several logical units.
    return dict(Counter(logic[k]["review"] for k in labels[1:]))


def validate(data: dict) -> None:
    for key, item in data.items():
        for field in ("dependencies", "successors"):
            if not set(item.get(field, ())).issubset(item["refs"]):
                raise ValueError("missing " + field + " links: " + key)
        for target in item["refs"]:
            if target not in data:
                raise ValueError(f"{key} -> {target}")
        if item["kind"] == "rule":
            for field, kind in (("logic", "logic"), ("concept", "concept")):
                if item[field] not in item["refs"] or data[item[field]]["kind"] != kind:
                    raise ValueError(f"invalid {field} in {key}")
            if not item["observed"] or not item["tests"]:
                raise ValueError("incomplete rule: " + key)
        if item["kind"] == "logic":
            if item["source"] not in item["refs"] or data[item["source"]]["kind"] != "source":
                raise ValueError("missing evidence: " + key)


def impact(data: dict, changed) -> list:
    reverse = defaultdict(set)
    for key, item in data.items():
        for target in item["refs"]:
            reverse[target].add(key)
    reached = set(changed)
    pending = list(reached)
    while pending:
        for key in reverse[pending.pop()] - reached:
            reached.add(key)
            pending.append(key)
    return sorted(reached)


def _match_keys(row):
    """Candidate collisions require review, not automatic equivalence."""
    if row.get("identity"):
        yield ("identity", row["identity"])
    if row["kind"] == "rule":
        yield ("behavior", row["logic"], " ".join(row["observed"].split()))
    if row["kind"] == "concept":
        for label in [row.get("inferred", ""), *row.get("aliases", [])]:
            if label:
                yield ("label", "".join(label.casefold().split()))


def _compatible(old, new):
    if old["kind"] == new["kind"]:
        return True
    return (old["kind"] == "baseline" and new["kind"] == "rule"
            and new.get("previous_rule") == old["v2"])


def reconcile(current: dict, proposed: dict, *, expected=None, scope=()) -> tuple:
    """Compare-and-set a reviewed delta. Absence alone never retires an object.

    expected maps IDs to previously reviewed record digests. Revisions live in
    append-only deltas; the caller persists only accepted changes.
    """
    expected = expected or {}
    merged = dict(current)
    decisions = {}
    matches = defaultdict(set)
    for key, row in current.items():
        for match in _match_keys(row):
            matches[match].add(key)
    for key, row in proposed.items():
        old = current.get(key)
        duplicate = any(matches[m] - {key} for m in _match_keys(row))
        if old == row:
            decisions[key] = "Unchanged"
        elif duplicate or (old and (expected.get(key) != digest(old) or not _compatible(old, row))):
            decisions[key] = "Conflict"
        else:
            decisions[key] = ("Superseded" if row.get("successors") else
                              "Confirmed" if row.get("confirmation") else
                              "Updated" if old else "New")
            for match in _match_keys(row):
                matches[match].add(key)
            merged[key] = deepcopy(row)
    for key in set(scope).intersection(current).difference(proposed):
        decisions[key] = "Removed Candidate"
    if "Conflict" in decisions.values():
        return current, decisions
    validate(merged)
    return merged, decisions


def revision(current: dict, proposed: dict, baseline: str, reason: str, **options) -> dict:
    merged, decisions = reconcile(current, proposed, **options)
    if "Conflict" in decisions.values():
        raise ValueError("unresolved identity or revision conflict")
    changes = {k: merged[k] for k in proposed if decisions[k] != "Unchanged"}
    return dict(parent=baseline, reason=reason, changes=changes,
                previous={k: digest(current[k]) for k in changes if k in current},
                versions={k: digest(v) for k, v in changes.items()}, decisions=decisions,
                affected=impact(merged, changes))


def readiness(rule: dict) -> list:
    """Contract presence only, independent of source text or calculated values."""
    return [k for k in ("inputs", "outputs", "grain", "eligibility", "excluded",
                        "observed", "branches", "iteration", "state", "boundary",
                        "nulls", "exceptions", "external", "tests") if not rule.get(k)]


def restore(baseline: dict, delta: dict) -> dict:
    """Resolve v2 rules by reference and check a first-generation overlay."""
    if digest(baseline) != delta["parent"]:
        raise ValueError("different discovery baseline")
    data = {r["id"]: dict(kind="baseline", refs=[], v2=digest(r))
            for r in baseline["rules"]}
    if len(data) != len(baseline["rules"]):
        raise ValueError("duplicate baseline ID")
    changes = delta["changes"]
    if {k: digest(v) for k, v in changes.items()} != delta["versions"]:
        raise ValueError("revision digest mismatch")
    for k in changes.keys() & data.keys():
        if changes[k].get("previous_rule") != data[k]["v2"]:
            raise ValueError("missing prior evidence")
    for key, row in changes.items():
        if row.get("lineage_v2") and not any(
                edge["id"] == row["lineage_v2"] and key in edge["rules"]
                for edge in baseline["lineage"]):
            raise ValueError("unknown lineage")
    if delta["previous"] != {k: digest(data[k]) for k in changes.keys() & data.keys()}:
        raise ValueError("stale prior revision")
    data.update(changes)
    validate(data)
    logic = {k: t for k, t in data.items() if t["kind"] == "logic"}
    for k, item in data.items():
        if item["kind"] == "source":
            index = deepcopy(item["index"])
            if k != index["source"] or link(index, logic) != index["line_review"] or index != item["index"]:
                raise ValueError("invalid structural links")
    return data


def main():
    """Check an approved overlay offline and print aggregate counts only."""
    import argparse
    from pathlib import Path
    from .discovery import external_report

    parser = argparse.ArgumentParser(description=main.__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("overlay", type=Path)
    args = parser.parse_args()
    baseline, overlay = [json.loads(external_report(p).read_text(encoding="utf-8"))
                         for p in (args.baseline, args.overlay)]
    delta = overlay["revision"]
    data = restore(baseline, delta)
    replay = revision(data, delta["changes"], digest(data), "verification")
    if replay["changes"]:
        raise ValueError("unstable revision")
    print(json.dumps({
        "overlay": Counter(t["kind"] for t in delta["changes"].values()),
        "replay": Counter(replay["decisions"].values()),
        "logic": Counter(t["review"] for t in data.values() if t["kind"] == "logic"),
        "rules": Counter(t["status"] for t in data.values() if t["kind"] == "rule"),
        "baseline_only": sum(t["kind"] == "baseline" for t in data.values()),
    }))


if __name__ == "__main__":
    main()
