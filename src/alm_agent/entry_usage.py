"""Bind reviewed shell positions to declared parameters and immediate static date flow."""

from collections import Counter, defaultdict
from datetime import datetime
from hashlib import sha256
from zipfile import ZipFile

from .full import read
from .refine import source_bytes
from .systematic import lex


def signature(tokens, name):
    p = tokens.index("PROCEDURE")
    start = tokens.index("(", p)
    if tokens[start - 1] != name:
        raise ValueError("signature name mismatch")
    args = " ".join(tokens[start + 1 : tokens.index(")", start)]).split(" , ")
    if len(args) < 1 or args[0].split()[1:] != ["IN", "VARCHAR2"]:
        raise ValueError("unknown input date type")
    return args


def interface(text, name):
    w, lines, v = lex(text)
    args = signature(w, name)
    if len(args) != 3 or any(x.split()[1:] != ["OUT", "VARCHAR2"] for x in args[1:]):
        raise ValueError("review return parameters")
    param = args[0].split()[0]
    log = [
        lines[i]
        for i, t in enumerate(w)
        if t == "JOB_BASE_DT" and w[i + 1 : i + 5] == [":", "=", param, ";"]
    ]
    if len(log) != 1:
        raise ValueError("review logged date source")
    # Recognize only the observed declaration expressions. Reject later reassignment.
    end = f"LAST_DAY ( TO_DATE ( {param} , 'YYYYMMDD' ) )"
    paths = {param: dict(mode="input", lines=[lines[w.index(param)]])}
    dates = {}
    for i, t in enumerate(w):
        if t != ":" or w[i + 1 : i + 2] != ["="]:
            continue
        if w[i - 1] in paths or w[i - 1] in dates:
            raise ValueError("review date reassignment")
        if w[i - 1] == "DATE" and " ".join(v[i + 2 : w.index(";", i)]) == end:
            dates[w[i - 2]] = lines[i]
        if w[i - 4 : i] != ["VARCHAR2", "(", "8", ")"]:
            continue
        expr = " ".join(v[i + 2 : w.index(";", i)])
        for arg, origin in [(end, [])] + [(k, [n]) for k, n in dates.items()]:
            if expr == f"TO_CHAR ( {arg} , 'YYYYMMDD' )":
                paths[w[i - 5]] = dict(mode="month-end", lines=origin + [lines[i]])
    return dict(signature=args, log_line=log[0], dates=paths), w, lines


def build(directory, root, base, records, m, requests):
    review = m["review"]["image"]
    if sha256(source_bytes(root, m, "shell")).hexdigest() != review["hash"]:
        raise ValueError("reviewed frame changed")
    date = review["date"]
    datetime.strptime(date, "%Y%m%d")
    e = m["execution"]
    entries = e["shell"]
    if (
        not e["sequence_confirmed"]
        or [x["program"].split(".")[-1] for x in entries] != review["calls"]
    ):
        raise ValueError("review visible order")
    manifest = {f["member"]: f for f in read(directory / "monthly-phase1-v1.json")["files"]}
    programs = {p["procedure_id"]: p for p in base["procedures"]}
    adapters = {}
    routes = {}
    by_program = defaultdict(list)
    modes = Counter()
    exceptions = []
    events = {
        n: (source, d) for source, job in e["jobs"].items() for _, _, n, d, _ in job["events"]
    }
    observed = m["stage_usage"]["observations"]

    def confirm(n, source):
        if events[n] != (source, date) or str(n) not in observed:
            raise ValueError("wrong date or missing step")

    with ZipFile(directory.parent / "legacy/monthly_sp/monthly_sp.zip") as archive:

        def original(source):
            p = programs[source]
            raw = archive.read(p["file"])
            f = manifest[p["file"]]
            if sha256(raw).hexdigest() != p["sha256"] or p["sha256"] != f["sha256"]:
                raise ValueError("changed source")
            return raw.decode(f["encoding"])

        for j, item in enumerate(entries, 1):
            source = item["program"]
            if item["line"] != j or len(item["starts"]) != 1:
                raise ValueError("ambiguous shell start")
            start = item["starts"][0][1]
            confirm(start, source)
            adapter, w, lines = interface(original(source), source.split(".")[-1])
            adapters[source] = dict(adapter, position=j, start=start)
            by_program[source].append([source, None, "input"])
            for i, c in enumerate(e["calls"]):
                if c["parent"] != source or not c["actions"]:
                    continue
                child = c["child"]
                if len(c["static"]) != 1 or child not in programs:
                    exceptions.append(i)
                    continue
                call = base["explicit_calls"][c["static"][0]]
                name = child.split(".")[-1]
                index = [
                    k
                    for k, t in enumerate(w)
                    if t == name and lines[k] == call["line"] and w[k + 1] == "("
                ]
                if len(index) != 1 or (call["origin"], call["to"]) != (source, child):
                    raise ValueError("ambiguous call")
                k = index[0]
                args = w[k + 2 : w.index(")", k)]
                if args[1] != "," or args[0] not in adapter["dates"]:
                    raise ValueError("review date expression")
                # Child signature only. Do not extend the route transitively.
                child_text = original(child)
                sig = signature(lex(child_text[: child_text.index(")") + 1])[0], name)
                if len(sig) != args.count(",") + 1:
                    raise ValueError("arity mismatch")
                ambiguous = []
                for action, starts in c["actions"]:
                    confirm(action, source)
                    for n in starts:
                        confirm(n, child)
                    if len(starts) != 1:
                        ambiguous.append(action)
                mode = adapter["dates"][args[0]]["mode"]
                modes[mode] += 1
                routes[str(i)] = dict(
                    line=call["line"],
                    arguments=args,
                    child_date=sig[0],
                    ambiguous=ambiguous,
                    mode=mode,
                )
                by_program[child].append([source, i, mode])

    facets = {}
    for rid, link in m["links"].items():
        origins = {p: by_program[p] for p in link["programs"] if p in by_program}
        if origins:
            facets[rid] = dict(
                origins=origins,
                contract="Preserve supplied YYYYMMDD separately from the argument at the call site",
                limit="Entry context only. No branch, actual bind or shell exit policy inferred.",
            )
    scope = defaultdict(dict)
    for g, i, row in requests:
        subject = row["subject"]
        if (
            row["category"] == "Runtime-dependent"
            and isinstance(subject, str)
            and subject in by_program
        ):
            scope[g][i] = by_program[subject]
    stats = dict(
        entries=len(adapters),
        routes=len(routes),
        dates=dict(modes),
        exceptions=len(exceptions),
        ambiguous_actions=sum(len(x["ambiguous"]) for x in routes.values()),
        rules=len(facets),
        direct_rules=sum(bool(v["origins"].keys() & adapters.keys()) for v in facets.values()),
    )
    return (
        dict(
            source=review["hash"],
            date=date,
            entries=adapters,
            routes=routes,
            exceptions=exceptions,
            impacts=dict(scope),
            remaining="Run identity, actual binds, branch history, launcher settings and restart/commit policy",
            stats=stats,
        ),
        facets,
        stats,
    )
