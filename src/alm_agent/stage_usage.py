"""Correlate logged steps with static record assignments, never with unobserved branches."""

from collections import Counter, defaultdict
from datetime import datetime
from hashlib import sha256
import re
from zipfile import ZipFile
from .full import read
from .refine import rows
from .systematic import lex


def elapsed_ticks(start, end):
    """Integer ticks assuming the final two positions are hundredths; no timezone inference."""

    def parse(s):
        if not re.fullmatch(r"\d{16}", s):
            raise ValueError("unknown log time encoding")
        return datetime.strptime(s[:14], "%Y%m%d%H%M%S")

    return int((parse(end) - parse(start)).total_seconds()) * 100 + int(end[-2:]) - int(start[-2:])


def unpack(words):
    return (
        words[0][1:-1].replace("''", "'") if len(words) == 1 and words[0].startswith("'") else None
    )


def assignments(text):
    words, lines, values = lex(text)
    current = {}
    alternatives = defaultdict(list)
    notes = defaultdict(list)
    for i, w in enumerate(words):
        if (
            w in {"JOB_CD", "JOB_CTNT", "PROCS_CCNT"}
            and words[i - 1] == "."
            and words[i + 1 : i + 3] == [":", "="]
        ):
            v = values[i + 3 : words.index(";", i + 3)]
            obj = words[i - 2]
            if w == "JOB_CD":
                alternatives[obj].append((lines[i], v))
            if w == "JOB_CTNT":
                notes[obj].append((lines[i], v))
            fields = current.setdefault(obj, {})
            fields[w] = (lines[i], v)
        if w == "(" and words[i + 1] in current and words[i + 2 : i + 4] == [")", ";"]:
            obj = words[i + 1]
            fields = current[obj]
            if "JOB_CD" in fields and "JOB_CTNT" in fields:
                count_line, count = fields.get("PROCS_CCNT", (None, []))
                for start, code in alternatives[obj]:
                    yield dict(
                        start=start,
                        emission=lines[i],
                        logger=words[i - 1],
                        code=unpack(code),
                        dynamic=None if unpack(code) is not None else " ".join(code),
                        alternatives=len(alternatives[obj]),
                        note=list(notes[obj]),
                        note_lines=[n for n, _ in notes[obj]],
                        count="".join(count),
                        count_line=count_line,
                    )
            current[obj] = {}
            alternatives[obj].clear()
            notes[obj].clear()


def message_match(tokens, text):
    value = unpack(tokens)
    if value is not None:
        return (
            "exact"
            if text == value
            else "padding"
            if text.strip() == value.strip()
            else "different"
        )
    # Literal prefix and suffix only. Interior values are not evaluated.
    left = unpack(tokens[:1]) or ""
    right = unpack(tokens[-1:]) or ""
    return (
        "template"
        if (left or right) and text.startswith(left) and text.endswith(right)
        else "different"
    )


def static_sites(text, logic, operations):
    result = []
    for s in assignments(text):
        lo, hi = s["start"], s["emission"]
        s["logic"] = sorted(
            k for k, ranges in logic.items() if any(a <= hi and b >= lo for a, b in ranges)
        )
        dml = [
            o
            for o in operations
            if o.get("target")
            and lo <= o["lines"][0] <= hi
            and s["count_line"]
            and o["lines"][1] <= s["count_line"]
        ]
        s["writes"] = [[o["site"], o["target"], o["kind"]] for o in dml]
        result.append(s)
    return result


def match_step(sites, code, text):
    options = []
    for n, s in enumerate(sites):
        possibilities = [message_match(v, text) for line, v in s["note"] if line >= s["start"]]
        match = next(
            (v for v in ("exact", "padding", "template") if v in possibilities), "different"
        )
        if match != "different" and s["alternatives"] > 1:
            match = "shared-" + match
        if s["code"] == code:
            options.append((n, match))
        elif s["dynamic"] and match != "different":
            prefix = re.match(r"^'([^']*)'", s["dynamic"])
            if not prefix or code.startswith(prefix[1]):
                options.append((n, "dynamic-" + match))
    good = [v for v in options if v[1] != "different"]
    strongest = [v for v in good if v[1] == "exact"]
    if len(strongest) == 1:
        return strongest[0]
    if len(good) == 1:
        return good[0]
    return None, "ambiguous" if good else "code-only" if options else "no-site"


def run_windows(job):
    """Only match a unique start/end interval. Equal-timestamp rows have no observed order."""
    events = job["events"]
    groups = defaultdict(list)
    for start, end, i, date, code in events:
        groups[start].append(i)
    starts = sorted((a, d) for a, b, i, d, c in events if i in job["starts"])
    ends = sorted((b, d) for a, b, i, d, c in events if i in job["ends"])
    windows = []
    if len(starts) == len(ends) and all(a <= b and d == e for (a, d), (b, e) in zip(starts, ends)):
        windows = [(a, b, d) for (a, d), (b, e) in zip(starts, ends)]
    matches = {}
    for a, b, i, d, c in events:
        candidates = [
            n for n, (x, y, date) in enumerate(windows, 1) if d == date and x <= a <= b <= y
        ]
        matches[i] = candidates[0] if len(candidates) == 1 else None
    return matches, [v for v in groups.values() if len(v) > 1]


def build(directory, root, base, records, m, requests):
    logs = rows(root, m, "runtime")
    manifest = {f["member"]: f for f in read(directory / "monthly-phase1-v1.json")["files"]}
    jobs = m["execution"]["jobs"]
    groups = defaultdict(dict)
    for k, r in records.items():
        if r["kind"] == "logic":
            groups[r["source"]][k] = r["ranges"]
    sites, observations, runs = {}, {}, {}
    by_logic = defaultdict(set)
    status = Counter()
    controls = Counter()
    with ZipFile(directory.parent / "legacy/monthly_sp/monthly_sp.zip") as archive:
        for p in base["procedures"]:
            source = p["procedure_id"]
            if source not in jobs:
                continue
            raw = archive.read(p["file"])
            f = manifest[p["file"]]
            if sha256(raw).hexdigest() != p["sha256"] or p["sha256"] != f["sha256"]:
                raise ValueError("changed program")
            ops = [o for k in groups[source] for o in m["statement_contracts"].get(k, [])]
            local = static_sites(raw.decode(f["encoding"]), groups[source], ops)
            sites[source] = local
            windows, ties = run_windows(jobs[source])
            series = []
            for start, end, i, date, code in jobs[source]["events"]:
                row = logs[i - 2]
                if (
                    row["PROG_ID"] != source.split(".")[-1]
                    or row["JOB_BASE_DT"] != date
                    or row["JOB_CD"] != code
                    or row["JOB_STRT_DTTM"] != start
                    or row["JOB_END_DTTM"] != end
                ):
                    raise ValueError("stale log locator")

                ix, confidence = match_step(local, code, row["JOB_CTNT"])
                status[confidence] += 1
                observation = dict(
                    site=ix,
                    match=confidence,
                    sequence=windows[i],
                    duration_ticks=elapsed_ticks(start, end),
                    processed=row["PROCS_CCNT"],
                    result=row["PROCS_RSLT_CTNT"],
                    row=i,
                    code=code,
                )
                if ix is not None:
                    site = local[ix]
                    count = site["count"]
                    role = (
                        "dml-count-candidate"
                        if count == "SQL%ROWCOUNT"
                        and len(site["writes"]) == 1
                        and site["alternatives"] == 1
                        else "cursor-state"
                        if count == "SQL%ROWCOUNT"
                        else "constant"
                        if count == "0"
                        else "counter"
                        if count
                        else "not-assigned-in-step"
                    )
                    observation["control"] = role
                    controls[role] += 1
                    # A shared logger may follow many mutually exclusive assignments.
                    if site["alternatives"] == 1:
                        for k in site["logic"]:
                            by_logic[k].add(i)
                    else:
                        for k in site["logic"]:
                            if any(a <= site["start"] <= b for a, b in groups[source][k]):
                                by_logic[k].add(i)
                observations[str(i)] = observation
                series.append(i)
            runs[source] = dict(
                sequence=series,
                tied_starts=ties,
                starts=len(jobs[source]["starts"]),
                ends=len(jobs[source]["ends"]),
            )
    facets = {}
    for rid, edge in m["links"].items():
        refs = sorted({i for k in edge["logic"] for i in by_logic.get(k, ())})
        if not refs:
            continue
        facts = [observations[str(i)] for i in refs]
        facets[rid] = dict(
            rows=refs,
            steps=sorted({v["code"] for v in facts}),
            controls=[v["row"] for v in facts if v["control"] == "dml-count-candidate"],
            use="Compare statement counts by date, run candidate and stage; never sum repeated executions",
            limit="Stage overlap only; no branch, retry, commit or amount confirmation",
        )
    scope = defaultdict(dict)
    for g, i, row in requests:
        if (
            row["category"] == "Runtime-dependent"
            and isinstance(row["subject"], str)
            and row["subject"] in runs
        ):
            source = row["subject"]
            scope[g][i] = dict(
                program=source,
                matched=sum(
                    observations[str(x)]["site"] is not None for x in runs[source]["sequence"]
                ),
            )
    expected = {e[2] for j in jobs.values() if j["matched_source"] for e in j["events"]}
    if set(map(int, observations)) != expected or any(
        v["duration_ticks"] < 0 for v in observations.values()
    ):
        raise ValueError("invalid time or event coverage")
    # Store structural templates, not variable values or raw messages.
    for group in sites.values():
        for s in group:
            del s["note"]
    stats = dict(
        programs=len(runs),
        events=len(expected),
        matches=dict(status),
        controls=dict(controls),
        repeated_programs=sum(r["starts"] > 1 for r in runs.values()),
        logic=len(by_logic),
        rules=len(facets),
        count_rules=sum(bool(v["controls"]) for v in facets.values()),
        tied_programs=sum(bool(r["tied_starts"]) for r in runs.values()),
        unpaired=sum(v["sequence"] is None for v in observations.values()),
        unobserved=len(m["execution"]["unobserved"]),
    )
    return (
        dict(
            sites=sites,
            observations=observations,
            runs=runs,
            source=m["inventory"]["runtime"]["sha256"],
            impacts=dict(scope),
            remaining="Run identity, binds, branch history and restart/commit policy",
            stats=stats,
        ),
        facets,
        stats,
    )
