"""Immutable external snapshots with verified restart at each completed relation."""
import hashlib
import json
import os
from datetime import date, datetime, timezone
from pathlib import Path

import duckdb

from ..canonical import Context, PositionMapping
from ..contracts import BalanceSide, DataKind, Granularity
from ..design import capability
from ..discovery import external_report
from .model import configure, ACCOUNTS

VERSION="bank-1"
DIMS="as_of,unit,side,family,product,currency,rate_kind,reset_months"
STATS="sum(amount)::decimal(38,0) balance_sum,sum(amount::hugeint*rate_ppm)::decimal(38,0) rate_times_balance_sum"
GRAINS={"contract":"contract_id,customer_id,ledger,effective,maturity,next_reset,repayment,rate_ppm",
        "customer":"customer_id,kind","cohort":"kind,repayment,maturity,next_reset,rate_ppm",
        "aggregate":""}
VIEWS={"account":ACCOUNTS,
       "clients":"select distinct customer_id,kind from account order by all",
       "agreements":"""select distinct contract_id, customer_id, pool, effective, maturity,
          repayment, rate_ppm, next_reset from account order by all"""}
for grain,extra in GRAINS.items():
    keys=DIMS+(","+extra if extra else "")
    VIEWS[grain]=f"select {keys},count(*) accounts,{STATS} from account group by all order by all"

BOOK="""select unit,ledger,side,sum(amount) amount from account group by all
        union all select * from bridge"""
RECON="""select p.pool,p.unit,p.ledger,p.product,p.target,count(a.account_id) accounts,
 sum(prior_amount) prior_sum,sum(prior_amount)-target before_delta,sum(amount) actual,
 sum(amount)-target after_delta,sum(fx_residual) translation_residual,
 max(amount)/target peak_share
 from pools p left join account a using(pool) group by p.pool,p.unit,p.ledger,p.product,p.target order by p.pool"""


def digest(data):
    return hashlib.sha256(json.dumps(data,sort_keys=True,allow_nan=False).encode()).hexdigest()


def checksum(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda:f.read(2**20),b''):
            h.update(block)
    return h.hexdigest()


def save(path, data):
    path=external_report(path)
    temp=path.with_suffix(".pending")
    with temp.open("w",encoding="utf8") as f:
        json.dump(data,f,ensure_ascii=False,indent=1,default=str,allow_nan=False)
    os.replace(temp,path)


def identity(config,count):
    return digest([VERSION,duckdb.__version__,config,count])


def open_db(config,count):
    db=duckdb.connect(config={"threads":4,"memory_limit":"3GB","enable_external_access":True})
    db.execute("set preserve_insertion_order=false")
    configure(db,config,count)
    return db


def bind(db,name,path):
    db.read_parquet(str(path)).create_view(name,replace=True)


def restore(root):
    m=json.loads((root/"manifest.json").read_text())
    if m["id"]!=identity(m["config"],m["count"]) or m["state"]!="validated":
        raise ValueError("snapshot version or state")
    db=open_db(m["config"],m["count"])
    for name in VIEWS:
        path=root/(name+".parquet")
        if checksum(path)!=m["files"][name]["sha256"]:
            raise ValueError("checksum "+name)
        bind(db,name,path)
    return db,m


def materialize(config,count,base,stop_after=None):
    uid=identity(config,count)
    root=external_report(base/uid)
    root.mkdir(parents=True,exist_ok=True)
    path=root/"manifest.json"
    m=json.loads(path.read_text()) if path.exists() else dict(
        id=uid,config=config,count=count,schema=VERSION,engine=duckdb.__version__,
        created=datetime.now(timezone.utc).isoformat(),state="building",files={},
        privacy="synthetic identifiers, restricted calibration")
    if m["id"]!=uid or identity(m["config"],m["count"])!=uid:
        raise ValueError("manifest changed")
    if m["state"]=="validated":
        db,_=restore(root)
        db.close()
        return root
    db=open_db(config,count)
    try:
        save(path,m)
        for name,query in VIEWS.items():
            dest=root/(name+".parquet")
            if name in m["files"]:
                if checksum(dest)!=m["files"][name]["sha256"]:
                    raise ValueError("checkpoint corruption")
            else:
                temp=dest.with_suffix(".building")
                db.sql(query).write_parquet(str(temp),compression="zstd",overwrite=True)
                os.replace(temp,dest)
                m["files"][name]=dict(sha256=checksum(dest),bytes=dest.stat().st_size,
                                       rows=db.read_parquet(str(dest)).count("*").fetchone()[0])
                save(path,m)
            bind(db,name,dest)
            if name==stop_after:
                raise InterruptedError(name)
        m["quality"]=validate(db,count)
        if m["quality"]["state"]!="Valid":
            save(path,m)
            raise ValueError(m["quality"])
        m["state"]="validated"
        save(path,m)
        return root
    finally:
        db.close()


def records(db,query):
    cur=db.execute(query)
    cols=[d[0] for d in cur.description]
    return [dict(zip(cols,r)) for r in cur.fetchall()]


def canonical(rows,as_of,version,physical=False,kind=DataKind.SYNTHETIC):
    fields=("ID","CCY","VALUE","DIRECTION","DAY") if physical else (
        "account_id","currency","principal","side","period")
    key,currency,amount,side,period=fields
    codes=("A","L") if physical else ("asset","liability")
    mapping=PositionMapping("source" if physical else "canonical",(key,),currency,amount,
        side,tuple(zip(codes,BalanceSide)),period,version,Granularity.ACCOUNT)
    return mapping.adapt(Context(as_of,version,Granularity.ACCOUNT,kind),rows)


def switch(db,config):
    rows=records(db,"""select account_id,currency,side,strftime(as_of,'%Y%m%d') period,
        (native_minor::decimal(24,2) * case when scale=100 then 0.01 else 1.00 end) principal
        from account order by account_id limit 1000""")
    physical=[dict(ID=r["account_id"],CCY=r["currency"],VALUE=str(r["principal"]),
                   DIRECTION=r["side"][0].upper(),DAY=r["period"]) for r in rows]
    params=(date.fromisoformat(config["as_of"]),config["version"])
    if canonical(rows,*params)!=canonical(physical,*params,physical=True):
        raise ValueError("adapter discrepancy")
    return len(rows)


def capabilities(grain, fields):
    specs={"balance":"currency side balance_sum","weighted":"balance_sum rate_times_balance_sum",
           "reset":"next_reset balance_sum","bands":"rate_ppm balance_sum",
           "schedule":"contract_id maturity effective first_payment pay_months grace_months repayment",
           "rounding":"account_id native_minor representative_count",
           "cap":"customer_id limit eligible_total","timing":"timing first_interest",
           "regulatory":"issuer_bucket secured regulatory_policy",
           "core":"behavior_group core_policy","prepay":"repayment prepay_policy"}
    result={}
    for name,names in specs.items():
        allowed={"account"} if name=="rounding" else {"account","contract"} if name=="schedule" else {"account",*GRAINS}
        req=set(names.split())
        if grain=="account":
            req.discard("balance_sum")
            req.discard("rate_times_balance_sum")
            req.add("amount")
            if name=="weighted":
                req.add("rate_ppm")
        test=capability(fields,req,[],grain,allowed)
        if test["unsupported_grain"]:
            state="Unsupported"
        elif test["missing"]:
            state="Insufficient Evidence" if any(x.endswith("policy") or x=="limit" for x in test["missing"]) else "Unsupported"
        elif name=="rounding":
            state="Approximate"
        elif name=="weighted" and grain!="account":
            state="Exact With Required Statistics"
        else:
            state="Exact"
        result[name]=dict(state=state,**test)
    return result


def validate(db,count):
    issues={}
    def check(key,sql):
        n=db.execute(sql).fetchone()[0]
        if n:
            issues[key]=n
    check("count",f"select abs(count(*)-{count})+count(*)-count(distinct account_id) from account")
    types={r[0]:r[1] for r in db.execute("describe account").fetchall()}
    fields=set(types)
    expected={r[0]:r[1] for r in db.execute("describe ("+ACCOUNTS+")").fetchall()}
    if expected!=types:
        return dict(state="Invalid",issues={"schema":sorted(k for k in set(expected)|fields
                    if expected.get(k)!=types.get(k))})
    required=fields-{"next_reset","first_reset","reference_index","issuer_bucket","behavior_group",
                     "retail","maturity","first_payment","remaining_months","installments"}
    check("nulls","select count(*) from account where "+" or ".join(f"{x} is null" for x in required))
    check("contracts","""select count(*) from account a left join pools p using(pool)
      where p.pool is null or a.product<>p.product or a.family<>p.family or a.kind<>p.kind
      or a.ledger<>p.ledger or a.side<>p.side or a.unit<>p.unit or a.currency<>p.currency
      or a.amount<=0 or a.native_minor<=0 or a.fx<>p.fx or representative_count<1
      or abs(fx_residual)>ceil(0.5+representative_count*a.fx/(200000*scale))
      or a.amount<>fx_residual+(native_minor::hugeint*representative_count*a.fx+scale*50000)//(scale*100000)
      or as_of<>getvariable('asof_day') or effective>as_of or maturity<=as_of
      or (maturity is null)<>(repayment='open') or not list_contains(modes,repayment)
      or (maturity is null)<>(first_payment is null) or first_payment<=effective or first_payment>maturity
      or first_interest<effective or first_interest>maturity or installments<1
      or (rate_kind='floating')<>(reset_months>0) or rate_kind not in ('fixed','floating')
      or (rate_kind='fixed')<>(reference_index is null) or reset_months<0
      or rate_ppm<>a.base_ppm+spread_ppm or a.base_ppm<>p.base_ppm
      or next_reset<=as_of or next_reset>maturity or first_reset<=effective or first_reset>maturity
      or first_reset>next_reset or (rate_kind='fixed' and (first_reset is not null or next_reset is not null))
      or (rate_kind='floating' and not list_contains(cycles,reset_months))
      or ((repayment='discount')<>(interest_months=0))
      or (pay_months>0)<>(repayment in ('annuity','principal','savings'))""")
    check("dates_and_codes","""with terms as (
       select a.*,date_diff('month',effective,as_of)::int age,
       date_diff('month',effective,maturity)::int term
       from account a)
       select count(*) from terms where
       trim(account_id)='' or trim(customer_id)='' or trim(contract_id)=''
       or rate_kind='floating' and (
           first_reset is distinct from if(reset_months<=term,
             (effective+to_months(reset_months))::date,null)
           or next_reset is distinct from if((age//reset_months+1)*reset_months<=term,
             (effective+to_months((age//reset_months+1)*reset_months))::date,null))
       or (repayment='open')<>(installments is null)
       or (repayment='open')<>(remaining_months is null)
       or (family='deposit')<>(behavior_group is not null and retail is not null)
       or (family='security')<>(issuer_bucket is not null)
       or (timing='advance')<>(repayment='discount')
       or scale<>if(currency='KRW',1,100)
       or installments is distinct from case when maturity is null then null
            when pay_months=0 then 1 else term-greatest(grace_months,age) end
       or grace_months>=term or first_payment is distinct from
           if(pay_months=0,maturity,(effective+to_months(grace_months+1))::date)""")
    for table,key in (("clients","customer_id"),("agreements","contract_id")):
        check(table,f"select count(*)-count(distinct {key}) from {table}")
    check("join","""select count(*) from account a left join clients c using(customer_id,kind)
       left join agreements g on a.contract_id=g.contract_id and a.customer_id=g.customer_id
       and a.pool=g.pool where g.contract_id is null or c.customer_id is null
       or g.rate_ppm<>a.rate_ppm or g.effective<>a.effective or g.repayment<>a.repayment
       or g.maturity is distinct from a.maturity or g.next_reset is distinct from a.next_reset""")
    check("target",f"select count(*) from ({RECON}) where actual is null or after_delta<>0")
    check("balance",f"""select count(*) from (select unit,sum(if(side='asset',amount,-amount)) diff
       from ({BOOK}) group by grouping sets ((unit),()) having diff<>0)""")
    caps={"account":capabilities("account",fields)}
    for grain in GRAINS:
        caps[grain]=capabilities(grain,[r[0] for r in db.execute("describe "+grain).fetchall()])
        left=f"select {DIMS},count(*),{STATS} from account group by all"
        right=f"select {DIMS},sum(accounts),sum(balance_sum),sum(rate_times_balance_sum) from {grain} group by all"
        check(grain,f"select count(*) from (({left} except {right}) union all ({right} except {left}))")
    return dict(state="Invalid" if issues else "Valid",issues=issues,capabilities=caps)
