"""Local data foundation. No DB credentials or network access required."""
import argparse
from datetime import date
import json
import os
from pathlib import Path
import platform
import shutil
import sys

import duckdb

from .benchmark import bench
from .model import allocate, example, SIZES
from .report import answers, report
from .storage import (materialize, restore, validate, records, RECON, GRAINS, save, switch,
                      canonical, external_report)
from .validation import fixtures, screen, VALID, WARNING


def run(args):
    root=args.path
    action=args.action
    if action=="individual":
        from .individual import individual
        day=date.fromisoformat(args.date or "2026-11-30")
        return individual(root,SIZES[args.size] if args.count is None else args.count,
                          day,42 if args.seed is None else args.seed)
    if action=="env":
        return dict(python=sys.version,engine=duckdb.__version__,machine=platform.machine(),
                    cpu=os.cpu_count(),free=shutil.disk_usage(root).free)
    if action in ("template","policy"):
        from .supplement import assumptions
        if root.exists():
            raise FileExistsError(root)
        save(root,example() if action=="template" else assumptions())
        return root
    if action=="fixtures":
        cases=fixtures()
        save(root,cases)
        return len(cases)
    if action=="load":
        import csv
        rows=list(csv.DictReader(root.open(encoding="utf8")))
        spec=json.loads(args.config.read_text())
        day=date.fromisoformat(spec["as_of"])
        fields=spec["fields"]
        result=screen(rows,fields,day,date.fromisoformat(spec["from"]),date.fromisoformat(spec["until"]),
                      spec["origin"],spec["privacy"])
        if result not in (VALID,WARNING):
            raise ValueError(result)
        from ..contracts import DataKind
        portfolio=canonical([{k:r[v] for k,v in fields.items()} for r in rows],day,spec["version"],
                            kind=DataKind(spec["kind"]))
        return dict(state=result,rows=len(portfolio.positions),origin=spec["origin"],privacy=spec["privacy"])
    if action in ("generate","resume","config"):
        c=json.loads(args.config.read_text()) if args.config else example()
        if args.seed is not None:
            c["seed"]=args.seed
        if args.date:
            c["as_of"]=args.date
        n=SIZES[args.size] if args.count is None else args.count
        if action=="config":
            return dict(pools=len(list(allocate(c,n))),accounts=n)
        return materialize(c,n,root)
    if action=="benchmark":
        return bench(root,args.out)
    db,m=restore(external_report(root))
    try:
        if action=="supplement":
            from .supplement import publish, assumptions
            policy=json.loads(args.config.read_text()) if args.config else assumptions()
            return publish(db,m,policy,root.parent)
        if action=="restore":
            return dict(id=m["id"],files=m["files"],adapter=switch(db,m["config"]))
        if action=="quality":
            return validate(db,m["count"])
        if action=="reconcile":
            return records(db,RECON)
        if action=="aggregate":
            query="select * from "+args.grain
            if args.out:
                dest=external_report(args.out)
                if dest.exists():
                    raise FileExistsError(dest)
                db.sql(query).write_parquet(str(dest),compression="zstd")
            return records(db,query+" limit 3")
        if action=="report":
            report(db,m,args.out)
            return args.out
        data=answers(db)
        if args.out:
            save(args.out,data)
        return list(data.values())[args.question-1]
    finally:
        db.close()


def main():
    os.umask(0o077)
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("action",choices="env individual template policy supplement config load generate resume restore quality reconcile aggregate query report benchmark fixtures".split())
    p.add_argument("path",type=Path,nargs="?",default=Path.cwd())
    p.add_argument("--config",type=Path)
    p.add_argument("--date")
    p.add_argument("--size",choices=SIZES,default="micro")
    p.add_argument("--seed",type=int)
    p.add_argument("--count",type=int)
    p.add_argument("--grain",choices=GRAINS,default="aggregate")
    p.add_argument("--out",type=Path)
    p.add_argument("--question",type=int,choices=range(1,11),default=1)
    args=p.parse_args()
    if args.action in ("report","benchmark") and not args.out:
        p.error("--out required")
    if args.action=="load" and not args.config:
        p.error("--config required")
    print(json.dumps(run(args),default=str,ensure_ascii=False))


if __name__=="__main__":
    main()
