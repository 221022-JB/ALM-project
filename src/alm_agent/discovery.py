"""Offline lexical discovery of selected loose files and ZIP archives."""

import argparse
import codecs
import hashlib
import json
import os
import stat
import tempfile
import zipfile
import zlib
from collections import Counter
from pathlib import Path, PureWindowsPath

from .plsql import analyze
from .source_inventory import inventory_sources

EXTENSIONS = {".prc", ".sql", ".pls", ".plb", ".fnc", ".pks", ".pkb", ".trg", ".txt"}
MAX_FILE = 2 * 1024 * 1024
MAX_TOTAL = 32 * 1024 * 1024
MAX_ARCHIVE = 64 * 1024 * 1024
VERSION = 2


def decode_source(raw):
    if raw.startswith(codecs.BOM_UTF8):
        return raw.decode("utf-8-sig"), "utf-8-sig", ["utf-8-sig"]
    candidates = []
    for encoding in ("utf-8", "euc_kr", "cp949"):
        try:
            value = raw.decode(encoding)
        except UnicodeDecodeError:
            continue
        candidates.append((encoding, value))
    if not candidates or b"\x00" in raw:
        raise ValueError("unsupported encoding or binary content")
    return candidates[0][1], candidates[0][0], [encoding for encoding, _ in candidates]


def safe_member(info):
    name = info.filename
    return (
        not PureWindowsPath(name).drive and not name.startswith("/")
        and "\\" not in name and ".." not in name.split("/")
        and "\x00" not in info.orig_filename
        and not stat.S_ISLNK(info.external_attr >> 16)
    )


def manifest_changes(before, after):
    """Compare selected manifests, retaining duplicate ZIP names by occurrence."""
    def indexed(rows):
        occurrences = Counter()
        result = {}
        for row in rows:
            key = (row["source"], row["member"])
            occurrences[key] += 1
            result[(*key, occurrences[key])] = row.get("sha256")
        return result

    old, new = indexed(before), indexed(after)
    changes = []
    for key in sorted(old.keys() | new.keys(), key=lambda k: (k[0], k[1] or "", k[2])):
        if key not in old:
            status = "Added to selection"
        elif key not in new:
            status = "Absent from selection"
        elif old[key] is None or new[key] is None:
            status = "Unresolved"
        elif old[key] != new[key]:
            status = "Modified"
        else:
            continue
        changes.append({"source": key[0], "member": key[1], "occurrence": key[2], "change": status})
    return changes


def discover(root, paths, members=(), previous=None):
    paths = sorted(set(paths))
    selected = set(members)
    if selected and (len(paths) != 1 or Path(paths[0]).suffix.lower() != ".zip"):
        raise ValueError("member selection requires exactly one ZIP")
    cache = {}
    if previous is not None:
        if previous["version"] not in {1, VERSION}:
            raise ValueError("incompatible previous report")
        if previous["version"] == VERSION:
            cache = {r["sha256"]: r["analysis"] for r in previous["files"] if "analysis" in r}
    files, errors, archives = [], [], []
    total = 0

    def record(raw, row):
        digest = hashlib.sha256(raw).hexdigest()
        row["sha256"] = digest
        try:
            text, encoding, candidates = decode_source(raw)
        except ValueError:
            row["error_kind"] = "encoding_or_binary"
            raise
        row.update(encoding=encoding, possible_encodings=candidates)
        if digest not in cache:
            cache[digest] = analyze(text)
        row["analysis"] = cache[digest]
        objects = row["analysis"]["objects"]
        if not objects:
            row["status"] = "Unresolved"
        elif all(obj["status"] == "Unsupported" for obj in objects):
            row["status"] = "Unsupported"
        else:
            row["status"] = "Partially Parsed"

    for name in paths:
        path = root / name
        try:
            entry, = inventory_sources(root, [name])
            if path.suffix.lower() != ".zip":
                if path.suffix.lower() not in EXTENSIONS:
                    raise ValueError("unsupported extension")
                row = {"source": name, "member": None, "size": entry.size_bytes,
                       "mtime_ns": path.stat().st_mtime_ns, "status": "Failed"}
                files.append(row)
                if entry.size_bytes > MAX_FILE or total + entry.size_bytes > MAX_TOTAL:
                    raise ValueError("input size limit exceeded")
                total += entry.size_bytes
                record(path.read_bytes(), row)
                continue
            archives.append({"source": name, "sha256": entry.sha256, "size": entry.size_bytes,
                             "mtime_ns": path.stat().st_mtime_ns})
            if entry.size_bytes > MAX_ARCHIVE:
                raise ValueError("archive size limit exceeded")
            with zipfile.ZipFile(path) as archive:
                infos = archive.infolist()
                if len(infos) > 10000:
                    raise ValueError("archive entry limit exceeded")
                found = set()
                for index, info in enumerate(infos):
                    if selected and info.filename not in selected:
                        continue
                    if info.is_dir() or Path(info.filename).suffix.lower() not in EXTENSIONS:
                        continue
                    found.add(info.filename)
                    row = {"source": name, "member": info.filename, "entry_index": index,
                           "size": info.file_size, "zip_time": list(info.date_time), "status": "Failed"}
                    files.append(row)
                    try:
                        if not safe_member(info):
                            raise ValueError("unsafe member path or type")
                        if (info.file_size > MAX_FILE or total + info.file_size > MAX_TOTAL
                                or info.file_size > 250 * max(info.compress_size, 1)):
                            raise ValueError("decompression limit exceeded")
                        total += info.file_size
                        with archive.open(info) as stream:
                            record(stream.read(MAX_FILE + 1), row)
                    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile, zlib.error, EOFError) as exc:
                        row["error"] = str(exc)
                if selected - found:
                    raise ValueError("one or more selected source members were missing or unsupported")
        except (ValueError, OSError, zipfile.BadZipFile, EOFError) as exc:
            errors.append({"source": name, "error": str(exc)})

    status = Counter(row["status"] for row in files)
    hashes = Counter(row["sha256"] for row in files if "sha256" in row)
    objects = [(r, obj) for r in files for obj in r.get("analysis", {}).get("objects", [])]
    edges = [{"source": row["source"], "member": row["member"], "procedure": obj["name"],
              "object_line": obj["line"], **ref}
             for row, obj in objects for ref in obj["relation_candidates"]]
    relations = {}
    for edge in edges:
        users = relations.setdefault(edge["name"], {"read": set(), "write": set()})
        users[edge["role"]].add(edge["procedure"])
    table_inventory = [
        {"name": relation, "readers": sorted(users["read"]), "writers": sorted(users["write"]),
         "business_definition": "Unknown"}
        for relation, users in sorted(relations.items())
    ]
    dependencies = [
        {"from": writer, "to": reader, "via": relation["name"], "status": "Inferred"}
        for relation in table_inventory for writer in relation["writers"] for reader in relation["readers"]
        if writer != reader
    ]
    metadata = [
        {"table": col[relation], "column": col[field], "status": "Inferred",
         "business_definition": "Unknown", "canonical_concept": None, "source": row["source"],
         "member": row["member"], "sha256": row["sha256"], "line": col["line"]}
        for row, obj in objects for col in obj["column_lineage"]
        for relation, field in [("source_relation", "source_column"), ("target_relation", "target_column")]
    ]
    changes = manifest_changes(previous["files"], files) if previous is not None else None
    return {"version": VERSION, "archives": archives, "table_inventory": table_inventory,
            "column_metadata_candidates": metadata, "manifest_changes": changes,
            "execution_candidates": dependencies, "files": files, "errors": errors,
            "duplicate_content": sorted(key for key, count in hashes.items() if count > 1),
            "relation_edges": edges, "coverage": {"files": dict(status),
            "objects_by_kind": dict(Counter(obj["kind"] for _, obj in objects)),
            "archives_seen": len(archives), "source_entries_seen": len(files),
            "objects_by_status": dict(Counter(obj["status"] for _, obj in objects)),
            "repeated_declarations": sum(count - 1 for count in Counter(
                (obj["kind"], obj["name"]) for _, obj in objects).values()),
            "encoding_or_binary_failures": sum(r.get("error_kind") == "encoding_or_binary" for r in files),
            "business_reviewed": 0, "source_errors": len(errors)}}


def external_report(path):
    path = path.resolve()
    if any(os.path.lexists(parent / ".git") for parent in path.parents):
        raise ValueError("use an approved report location outside Git working trees")
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="+", help="approved files relative to ALM_SOURCE_ROOT")
    parser.add_argument("--member", action="append", default=[], help="select a member of one ZIP")
    parser.add_argument("--previous", type=Path, help="previous trusted discovery report")
    parser.add_argument("--output", required=True, type=Path, help="new report in an approved directory")
    args = parser.parse_args()
    try:
        root = Path(os.environ.get("ALM_SOURCE_ROOT", ""))
        if not root.is_absolute():
            raise ValueError("set ALM_SOURCE_ROOT to an absolute directory")
        dest = external_report(args.output)
        previous = json.loads(external_report(args.previous).read_text(encoding="utf-8")) if args.previous else None
        report = discover(root, args.paths, args.member, previous)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=dest.parent, delete=False) as stream:
            try:
                json.dump(report, stream, ensure_ascii=False)
                stream.flush()
                os.link(stream.name, dest)
            finally:
                os.unlink(stream.name)
        print(json.dumps(report["coverage"]))
    except (KeyError, ValueError, OSError) as exc:
        parser.exit(2, f"Discovery failed ({type(exc).__name__}). Check the input selection and report destination.\n")


if __name__ == "__main__":
    main()
