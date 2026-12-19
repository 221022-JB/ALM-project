"""Unweighted research contracts. No forecast payments or interest results."""
import calendar
import csv
from tempfile import TemporaryDirectory
from datetime import date
import json
from pathlib import Path
from random import Random

import duckdb

from .storage import checksum, digest, external_report, save, records, canonical

# Amounts are per contract in native major units. Month offsets use an anchored
# contractual day, with an explicit choice of end-of-month convention.
# name, family, repayment, currency, principal, term, age, grace, reset, pay interest, annual ppm
CASES = [
    ("fixed", "loan", "bullet", "KRW", 50000000, 24, 9, 0, 0, 1, 47000),
    ("equal", "loan", "principal", "KRW", 120000000, 60, 12, 0, 6, 3, 49500),
    ("mortgage", "loan", "annuity", "KRW", 200000000, 240, 0, 0, 12, 1, 41200),
    ("grace", "loan", "principal", "KRW", 60000000, 36, 3, 6, 3, 1, 49200),
    ("trade", "loan", "bullet", "USD", 100000, 12, 5, 0, 3, 3, 59200),
    ("current", "deposit", "open", "KRW", 3500000, None, 30, 0, 0, 1, 0),
    ("term", "deposit", "bullet", "KRW", 30000000, 12, 6, 0, 0, 3, 31000),
    ("save", "deposit", "savings", "KRW", 12000000, 24, 7, 0, 0, 1, 34000),
    ("coupon", "security", "coupon", "KRW", 100000000, 60, 22, 0, 0, 6, 36000),
    ("discount", "security", "discount", "USD", 10000, 6, 1, 0, 0, 0, 32500),
    ("borrow", "funding", "bullet", "USD", 250000, 12, 10, 0, 3, 3, 47900),
    ("issued", "funding", "coupon", "KRW", 500000000, 60, 11, 0, 6, 6, 37000),
    ("repo", "repo", "bullet", "KRW", 300000000, 1, 0, 0, 0, 1, 32000),
    ("card", "loan", "principal", "KRW", 1800000, 6, 5, 0, 0, 1, 0),
    ("placement", "deposit_asset", "bullet", "USD", 100000, 3, 2, 0, 0, 3, -500),
    ("advance", "loan", "bullet", "KRW", 40000000, 12, 1, 0, 0, 3, 52000),
    ("reset_inside", "loan", "bullet", "USD", 85000, 24, 1, 0, 3, 6, 53400),
    ("trust", "deposit", "bullet", "KRW", 80000000, 36, 8, 0, 0, 3, 27000),
    ("limit", "commitment", "undrawn", "KRW", 25000000, 12, 5, 0, 0, 0, 0),
]

SCHEMA = """case_id varchar,account_id varchar,contract_id varchar,customer_id varchar,
product varchar,family varchar,kind varchar,unit varchar,as_of date,effective date,
first_draw date,maturity date,repayment varchar,pay_months integer,grace_months integer,
first_payment date,previous_payment date,next_payment date,installments integer,
currency varchar,scale integer,fx bigint,original_minor bigint,native_minor bigint,
book_krw bigint,representative_count integer,accrued_minor bigint,
rate_kind varchar,reference_index varchar,base_ppm integer,spread_ppm integer,rate_ppm integer,
reset_months integer,first_reset date,previous_reset date,next_reset date,
timing varchar,interest_method varchar,compound_months integer,interest_months integer,
day_basis integer,last_interest date,next_interest date,behavior_group varchar,
core_candidate boolean,secured boolean,limit_minor bigint,anchor_day integer,
end_of_month boolean,installment_minor bigint,reset_at_maturity boolean"""

NAMES = [entry.strip().split()[0] for entry in SCHEMA.split(",")]


def month(d: date, offset: int, anchor: int, eom: bool) -> date:
    year, m = divmod(d.year * 12 + d.month - 1 + offset, 12)
    last = calendar.monthrange(year, m + 1)[1]
    return date(year, m + 1, last if eom else min(anchor, last))


def terms(index: int, as_of: date, seed: int) -> dict:
    name, family, method, ccy, nominal, term, age, grace, reset, interest, rate = CASES[index % len(CASES)]
    rng = Random((seed << 32) + index)
    if index >= len(CASES):
        nominal = nominal * rng.randint(5, 20) // 10
        if term and method != "annuity":
            age = rng.randrange(term)
        if rate > 0:
            rate += rng.randrange(-10, 11) * 100
    eom = as_of.day == calendar.monthrange(as_of.year, as_of.month)[1]
    day = as_of.day
    start = month(as_of, -age, day, eom)

    def at(n):
        return month(start, n, day, eom)

    end = at(term) if term else None
    open_ended = method == "open"
    unused = method == "undrawn"
    periodic = method in ("principal", "annuity", "savings")
    first = at(grace + 1) if periodic else (None if unused else end)
    prev = at(age) if periodic and age > grace else None
    following = at(max(age, grace) + 1) if periodic else first
    left = term - max(age, grace) if periodic else int(bool(end) and not unused)
    scale = 100 if ccy == "USD" else 1
    fx = 130000000 if scale == 100 else 100000
    original = nominal * scale + (37 if scale == 100 else 0)
    installment = None
    if method in ("principal", "savings"):
        installment = original // (term - grace)
        original = installment * (term - grace)
    balance = original
    if method == "principal":
        balance = installment * left
    if method == "savings":
        balance = installment * age
    if unused:
        balance = 0
    amount = (balance * fx + 50000 * scale) // (100000 * scale)
    floating = reset > 0
    ref = (38000 if scale == 100 else 30000) if floating else None
    first_reset = at(reset) if floating else None
    prior_reset = at(age // reset * reset) if floating and age >= reset else None
    following_reset = at((age // reset + 1) * reset) if floating else None
    timing = "advance" if name in ("advance", "discount") else "arrears"
    compound = 1 if name == "term" else 0
    previous = upcoming = None
    if interest:
        previous = at(age // interest * interest)
        upcoming = at((age // interest + 1) * interest)
        if end:
            upcoming = min(upcoming, end)
    # An explicit state supplied by the synthetic ledger, never an interest calculation.
    accrued = 12345 if name == "coupon" and previous < as_of else 0
    kind = ("institution" if family in ("repo", "funding", "security", "deposit_asset") else
            "company" if name in ("trade", "advance", "limit", "reset_inside") else "person")
    contract = f"IC{index:07d}"
    row = (f"CASE-{index:07d}", f"IA{index:07d}", contract,
           f"IP{kind[0]}{index // 5:06d}", name, family, kind, "trust" if name == "trust" else "bank",
           as_of, start, None if unused else start, end, method, int(periodic), grace,
           first, prev, following, left, ccy, scale, fx, None if unused or open_ended else original,
           balance, amount, 1, accrued if not unused else None,
           None if unused else ("floating" if floating else "fixed"),
           ccy + "-proxy" if floating else None, ref, rate - ref if floating else None,
           None if unused else rate, reset, first_reset, prior_reset, following_reset,
           None if unused else timing, None if unused else ("compound" if compound else "simple"),
           compound, interest, None if unused else (360 if scale == 100 else 365),
           previous, upcoming, name if family in ("deposit","loan") else None,
           open_ended if family == "deposit" else None,
           name in ("mortgage","grace","repo"), original if unused else None, day, eom,
           installment, following_reset == end if floating else None)
    if len(row) != len(NAMES):
        raise ValueError("schema drift")
    return dict(zip(NAMES, row))


def inspect(x):
    """Reject a contradictory source contract before any downstream calculation."""
    name = x["product"]
    profile = next((p for p in CASES if p[0] == name), None)
    if not profile or (x["family"],x["repayment"],x["currency"]) != (profile[1],profile[2],profile[3]):
        raise ValueError("product")
    for field in ("account_id","customer_id","contract_id","unit","case_id"):
        if not x[field] or not x[field].strip():
            raise ValueError("key")
    start, d, end = x["effective"], x["as_of"], x["maturity"]
    method = x["repayment"]
    if not start <= d or (end is None) != (method=="open") or (end and end<=d):
        raise ValueError("dates")
    if x["representative_count"] != 1 or x["scale"] != (100 if x["currency"]=="USD" else 1):
        raise ValueError("weight or precision")
    b, units, fx = x["native_minor"], x["scale"] * 100000, x["fx"]
    if fx<=0 or x["book_krw"] != (b*fx+units//2)//units or b<0:
        raise ValueError("translation")
    if method == "undrawn":
        if b or not x["limit_minor"] or x["first_draw"] or x["next_payment"] or x["rate_ppm"] is not None:
            raise ValueError("commitment")
        return
    if not start<=x["first_draw"]<=d or x["day_basis"] not in (360,365) or x["accrued_minor"]<0:
        raise ValueError("opening state")
    if x["rate_ppm"] is None or (x["rate_ppm"]<0 and name!="placement"):
        raise ValueError("rate")
    if x["timing"] != ("advance" if name in ("advance","discount") else "arrears"):
        raise ValueError("timing")
    if x["interest_method"] not in ("simple","compound") or (x["interest_method"]=="compound") != (x["compound_months"]>0):
        raise ValueError("compounding")
    if x["core_candidate"] != ((method=="open") if x["family"]=="deposit" else None):
        raise ValueError("core scope")
    age = (d.year-start.year)*12 + d.month-start.month
    def at(n):
        return month(start, n, x["anchor_day"], x["end_of_month"])
    if at(age)!=d or (end and at(profile[5])!=end):
        raise ValueError("calendar")
    p, grace, left = x["pay_months"], x["grace_months"], x["installments"]
    orig = x["original_minor"]
    if (p,grace)!=(int(method in ("principal","annuity","savings")),profile[7]):
        raise ValueError("repayment type")
    if p:
        if (left!=profile[5]-max(grace,age) or x["first_payment"]!=at(grace+1)
                or x["next_payment"]!=at(max(age,grace)+1)
                or x["previous_payment"]!=(at(age) if age>grace else None)):
            raise ValueError("payment grid")
        if method in ("principal","savings"):
            step=x["installment_minor"]
            if not step or orig!=step*(profile[5]-grace) or b!=step*(left if method=="principal" else age):
                raise ValueError("historical principal")
        elif age or orig!=b:
            raise ValueError("annuity restricted to origination")
    elif (x["next_payment"]!=end or x["first_payment"]!=end or left!=int(bool(end))
          or (end and orig!=b) or (not end and orig is not None)):
        raise ValueError("bullet")
    r, i = x["reset_months"], x["interest_months"]
    if (r,i)!=(profile[8],profile[9]) or x["rate_kind"]!=("floating" if r else "fixed"):
        raise ValueError("cycle")
    if r:
        if (not x["reference_index"] or x["base_ppm"]+x["spread_ppm"]!=x["rate_ppm"]
            or (x["first_reset"],x["previous_reset"],x["next_reset"])!=
            (at(r),at(age//r*r) if age>=r else None,at((age//r+1)*r))
            or not d<x["next_reset"]<=end or x["reset_at_maturity"]!=(x["next_reset"]==end)):
            raise ValueError("reset grid")
    elif any(x[k] is not None for k in ("first_reset","previous_reset","next_reset","reference_index","base_ppm","spread_ppm")):
        raise ValueError("fixed reset")
    if i:
        if (x["last_interest"]!=at(age//i*i) or x["next_interest"]!=at((age//i+1)*i)
                or not start<=x["last_interest"]<=d<x["next_interest"]
                or (end and x["next_interest"]>end)):
            raise ValueError("interest grid")
    elif method!="discount" or x["next_interest"] or x["last_interest"]:
        raise ValueError("interest cycle")


def check_file(db, path, n):
    db.read_parquet(str(path)).create_view("individual", replace=True)
    actual = db.execute("describe individual").fetchall()
    db.execute("create or replace temp table expected_schema ("+SCHEMA+")")
    if actual != db.execute("describe expected_schema").fetchall():
        raise ValueError("invalid physical contract")
    population = db.sql("""select count(*),count(distinct account_id),
        count(distinct contract_id),count(distinct case_id),count(distinct customer_id)
        from individual""").fetchone()
    if population[:4] != (n,)*4 or db.sql("""select customer_id from individual
      group by customer_id having count(distinct kind)>1""").fetchall():
        raise ValueError("invalid cardinality")
    rows = records(db, "select * from individual order by account_id")
    for x in rows:
        inspect(x)
    for i in range(0,n,1000):
        batch = rows[i:i+1000]
        day = batch[0]["as_of"]
        native, physical = [], []
        for x in batch:
            if x["family"]=="commitment":
                continue
            side = "liability" if x["family"] in ("deposit","funding") else "asset"
            a, scale = x["native_minor"], x["scale"]
            value = str(a) if scale==1 else f"{a//100}.{a%100:02d}"
            period = x["as_of"].strftime("%Y%m%d")
            native.append(dict(period=period,account_id=x["account_id"],principal=value,
                               side=side,currency=x["currency"]))
            physical.append(dict(DAY=period,ID=x["account_id"],VALUE=value,
                                 DIRECTION=side[0].upper(),CCY=x["currency"]))
        if canonical(native,day,"unit") != canonical(physical,day,"unit",physical=True):
            raise ValueError("binding")
    return population[-1]


def individual(base: Path, count: int, day: date, seed: int) -> Path:
    if not 1 <= count <= 100000 or seed < 0:
        raise ValueError("individual test profile")
    spec = dict(version="individual-1",day=day.isoformat(),seed=seed,count=count,
                product_spec=digest(CASES),schema=digest(SCHEMA),engine=duckdb.__version__)
    root = external_report(base/digest(spec))
    root.mkdir(parents=True,exist_ok=True)
    data, meta = root/"contracts.parquet", root/"manifest.json"
    with duckdb.connect(config={"threads":2}) as db:
        if meta.exists():
            info=json.loads(meta.read_text())
            if info["spec"]!=spec or info["checksum"]!=checksum(data):
                raise ValueError("corrupt individual snapshot")
            check_file(db,data,count)
            return root
        db.execute("create table generated ("+SCHEMA+")")
        # The schema fixes the type even for a batch with all-null optional fields.
        with TemporaryDirectory(dir=root) as directory:
            spool = Path(directory)/"input.csv"
            with spool.open("w",newline="",encoding="utf8") as f:
                writer=csv.DictWriter(f,fieldnames=NAMES)
                writer.writeheader()
                writer.writerows(terms(i,day,seed) for i in range(count))
            db.read_csv(str(spool),header=True,all_varchar=True).insert_into("generated")
        temp = data.with_suffix(".building")
        db.sql("select * from generated order by account_id").write_parquet(
            str(temp),compression="zstd",overwrite=True)
        customers=check_file(db,temp,count)
        temp.replace(data)
        save(meta,dict(spec=spec,customers=customers,checksum=checksum(data),
                       state="Valid",source="Assumed",scope="independent contract tests"))
    return root
