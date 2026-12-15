"""Offline whole-distribution discovery. Requires an approved external output directory."""
import argparse
from collections import Counter, defaultdict
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
import zipfile

from .discovery import external_report
from .knowledge import digest, restore
from .structure import inventory
from .systematic import calls, decompose, enrich, fingerprints, lex, symbols


def read(path):
    if path.suffix == ".gz":
        with gzip.open(path, "rt", encoding="utf8") as stream:
            return json.load(stream)
    return json.loads(path.read_text(encoding="utf8"))


def publish(path, value, write):
    """Never replace prior evidence. Compare existing checkpoints on restart."""
    path = external_report(path)
    if path.exists():
        if digest(read(path)) != digest(value):
            raise ValueError("checkpoint conflict: " + path.name)
        return "Unchanged"
    if not write:
        return "Preview"
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        try:
            with gzip.GzipFile(filename="", fileobj=stream, mode="wb", mtime=0) as out:
                out.write(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode())
            stream.flush()
            os.link(stream.name, path)
        finally:
            os.unlink(stream.name)
    return "New"


def batches(procedures, size):
    ordered = sorted(procedures, key=lambda p: (p["importance"], p["domain"], p["procedure_id"]))
    for i in range(0, len(ordered), size):
        yield ordered[i:i+size]


def extract(archive, manifest, review, pilot, out, write=False, size=25):
    parent = restore(review, pilot["revision"])
    if manifest["archives"][0]["sha256"] != sha256(archive.read_bytes()).hexdigest():
        raise ValueError("unexpected archive")
    previous = digest(pilot)
    files = {r["member"]: r for r in manifest["files"]}
    if len(files) != len(manifest["files"]) or len(files) != len(review["procedures"]):
        raise ValueError("inconsistent file inventory")
    programs, indices, hashes = {}, {}, defaultdict(list)
    by_source = {p["procedure_id"]: p for p in review["procedures"]}
    if len(by_source) != len(files) or {p["file"] for p in by_source.values()} != set(files):
        raise ValueError("non-unique procedure identity")
    def source(p):
        f = files[p["file"]]
        raw = z.read(f["member"])
        if sha256(raw).hexdigest() != f["sha256"] or f["sha256"] != p["sha256"]:
            raise ValueError("different member version")
        return raw.decode(f["encoding"])

    with zipfile.ZipFile(archive) as z:
        for root, p in by_source.items():
            text = source(p)
            if root in parent:
                x = parent[root]["index"]
                if x["version"] != p["sha256"]:
                    raise ValueError("review is stale")
            else:
                x = inventory(text, p["sha256"])
            if x["source"] != root or set(programs).intersection(x["units"]):
                raise ValueError("conflicting source")
            programs.update(symbols(x))
            indices[root] = x
        incoming, status, ignored, summary = Counter(), Counter(), Counter(), Counter()
        external, roles, reviews, candidates = Counter(), Counter(), Counter(), defaultdict(list)
        checkpoints, edges, lines = [], set(), Counter()
        classes = Counter()
        for num, group in enumerate(batches(by_source.values(), size), 1):
            part = dict(parent=previous, sources={}, logic={}, calls=[], domains={}, resume=None)
            for p in group:
                root = p["procedure_id"]
                text = source(p)
                tokens = lex(text)
                x = indices[root]
                if root not in parent:
                    obj = files[p["file"]]["analysis"]["objects"][0]
                    logic = decompose(x, text, tokens, [r for r in review["rules"] if r["file"]==p["file"]],
                                      obj["relation_candidates"])
                    enrich(logic, x, tokens)
                    part["sources"][root] = x
                    part["logic"].update(logic)
                else:
                    logic = {k:t for k,t in parent.items() if t.get("source")==root and t["kind"]=="logic"}
                part["domains"][root] = p["domain"]
                for key, row in logic.items():
                    roles[row.get("role","pilot")] += 1
                    reviews[row["review"]] += 1
                    if row.get("role") == "calculation candidate":
                        candidates[row["token_digest"]].append(key)
                for k, fp in fingerprints(x, tokens).items():
                    hashes[fp].append(k)
                sites, rejected = calls(x, tokens[0], programs)
                ignored.update(rejected)
                part["calls"].extend(sites)
                lines.update(x["coverage"])
                summary.update(e["kind"] for e in x["structures"])
                classes.update(u["kind"] for u in x["units"].values() if u["parent"])
                for site in sites:
                    status[site["state"]] += 1
                    if site["target"] in programs:
                        incoming[site["target"]] += 1
                        edges.add((site["caller"], site["target"]))
                    elif site["state"] == "External Dependency":
                        external[site["name"]] += 1
            part["resume"] = dict(complete=list(part["domains"]), pending=[
                k for k,r in part["logic"].items() if r["review"] not in {"Reviewed","Not Applicable"}],
                open_sites=[s["site"] for s in part["calls"] if not s["state"].startswith("Resolved")],
                new_rules=[], updated_rules=[], next_batch=num+1 if num*size<len(files) else None)
            filename = f"structure-{num:03d}.json.gz"
            signature = digest(part)
            result = publish(out/filename, part, write)
            checkpoints.append(dict(file=filename, digest=signature))
            print(filename, result, flush=True)
    for key, record in programs.items():
        record["incoming"] = incoming[key]
    catalog = dict(parent=previous, archive=manifest["archives"][0]["sha256"],
                   batches=checkpoints, programs=programs,
                   calls=status, excluded=ignored, external=external, edges=sorted(edges),
                   structure=summary, lines=lines, internal=classes, roles=roles, review=reviews,
                   shared_bodies=[v for v in hashes.values() if len(v)>1],
                   duplicate_candidates=[v for v in candidates.values() if len(v)>1])
    print("catalog", publish(out/"catalog.json.gz", catalog, write))
    print({k:catalog[k] for k in ("calls","excluded","external","lines","internal","roles","review")})
    print("No static incoming", Counter("local" if "/" in k else "top" for k in programs if not incoming[k]))
    print("reuse",len(catalog["shared_bodies"]),len(catalog["duplicate_candidates"]))
    return catalog


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("archive","manifest","review","pilot","out"):
        cli.add_argument(name, type=Path)
    cli.add_argument("--write", action="store_true")
    args = cli.parse_args()
    out = external_report(args.out)
    if args.write:
        out.mkdir(mode=0o700, exist_ok=True)
    extract(args.archive, read(args.manifest), read(args.review), read(args.pilot), out, args.write)


if __name__ == "__main__":
    main()
