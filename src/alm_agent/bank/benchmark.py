"""Paired exact workloads. RSS includes native allocations and the interpreter."""
import csv
from datetime import date
import json
from pathlib import Path
import platform
import resource
from statistics import median
import subprocess
import sys
import tempfile
from time import perf_counter

import duckdb

from .storage import digest, external_report, restore, save

SOURCE="""select account_id,product,currency,amount,rate_ppm,pool,as_of,maturity
from account order by account_id"""
WORK="""with prepared as (
 select product,currency,amount,rate_ppm,account_id,
 case when maturity is null then 0 when maturity-as_of<=90 then 1 else 2 end bucket
 from input join allowed using(pool) where amount>=10000
), ranked as (
 select *,row_number() over(partition by product,currency,bucket
 order by amount,account_id) seq from prepared
)
select product,currency,bucket,count(*),sum(amount),sum(amount::hugeint*rate_ppm),
 sum(amount::hugeint*seq) from ranked group by all order by all"""


def python_work(path,allowed):
    groups={}
    with path.open() as f:
        for key,p,c,a,r,k,d,m in list_reader(f):
            if int(k) not in allowed or int(a)<10000:
                continue
            bucket=0 if not m else (1 if (date.fromisoformat(m)-date.fromisoformat(d)).days<=90 else 2)
            groups.setdefault((p,c,bucket),[]).append((int(a),key,int(r)))
    out=[]
    for k,rows in sorted(groups.items()):
        rows.sort()
        out.append((*k,len(rows),sum(a for a,_,_ in rows),sum(a*r for a,_,r in rows),
                    sum(a*i for i,(a,_,_) in enumerate(rows,1))))
    return out


def list_reader(f):
    reader=csv.reader(f)
    next(reader)
    return reader


def worker(engine,path,n):
    allowed=set(range(n))
    if engine=="python":
        run=lambda:python_work(path,allowed)
    else:
        con=duckdb.connect(config={"threads":4,"memory_limit":"2GB"})
        con.read_csv(str(path),dtype={"account_id":"VARCHAR","product":"VARCHAR","currency":"VARCHAR",
            "amount":"BIGINT","rate_ppm":"BIGINT","pool":"BIGINT","as_of":"DATE","maturity":"DATE"}).create_view("input")
        con.sql(f"create view allowed as select range as pool from range({n})")
        run=lambda:con.sql(WORK).fetchall()
    samples=[]
    expected=None
    for _ in range(4):
        start=perf_counter()
        rows=run()
        samples.append(perf_counter()-start)
        if expected and expected!=digest(rows):
            raise ValueError("unstable results")
        expected=digest(rows)
    rss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return dict(engine=engine,threads=1 if engine=="python" else 4,seconds=samples,
                warm=median(samples[1:]),peak_mb=rss/(1048576 if sys.platform=="darwin" else 1024),
                digest=expected,groups=len(rows))


def bench(root,out):
    out=external_report(out)
    db,m=restore(root)
    with tempfile.TemporaryDirectory(dir=out.parent) as folder:
        path=Path(folder)/"selected.csv"
        start=perf_counter()
        db.sql(SOURCE).write_csv(str(path),header=True)
        export=perf_counter()-start
        sizes=path.stat().st_size
        scan=[]
        for _ in range(4):
            start=perf_counter()
            answer=db.execute("select sum(amount::hugeint*rate_ppm) from account").fetchone()[0]
            scan.append(perf_counter()-start)
        rows=db.execute("select amount from account order by account_id limit 5000").fetchall()
        db.close()
        start=perf_counter()
        state=0
        for value, in rows:
            for k in range(12,0,-1):
                value-=value//k
                state+=value
        elapsed=perf_counter()-start
        results=[]
        for engine in ("duckdb","python"):
            result=json.loads(subprocess.check_output([sys.executable,"-B","-m",__name__,engine,
                str(path),str(len(m["config"]["pools"]))],cwd=None,text=True))
            result["rows_per_second"]=round(m["count"]/result["warm"])
            results.append(result)
        if results[0]["digest"]!=results[1]["digest"]:
            raise ValueError("workload disagreement")
        report=dict(dataset=m["id"],count=m["count"],platform=platform.platform(),
                    cpu=platform.processor(),python=platform.python_version(),duckdb=duckdb.__version__,
                    bytes_csv=sizes,parquet=m["files"]["account"]["bytes"],export=export,
                    weighted_numerator=answer,scan=scan,state_12_steps=[len(rows),elapsed,state],results=results)
        save(out,report)
        return report


if __name__=="__main__":
    print(json.dumps(worker(sys.argv[1],Path(sys.argv[2]),int(sys.argv[3]))))
