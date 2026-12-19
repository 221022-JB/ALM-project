"""Configuration and deterministic account allocation in integer book units."""
from datetime import date
from decimal import Decimal
import math

SIZES = dict(micro=100, small=10000, medium=100000, large=1000000)
FAMILIES = {"loan": "asset", "security": "asset", "deposit": "liability",
            "funding": "liability", "repo": "asset"}
MODES = ("bullet", "principal", "annuity", "open", "savings", "discount", "coupon")


def product(family, name, customer, modes, terms, margin, floating, cap, cycles=(3,6,12)):
    return dict(family=family, product=name, customer=customer, modes=modes,
                terms=terms, spread=margin, floating=floating, cap=cap,
                cycles=list(cycles), grace=[0,0,3], interest=3 if family=="security" else 1,
                secured_pct=50 if family=="loan" else 100 if family=="repo" else 0,
                variability=9000, dispersion=9, basis="ACT/365", basis_source="Assumed")


def example():
    pools = []
    for name, family, customer, modes, target, currency, spread in [
        ("home","loan","person",["annuity","principal"],400,"KRW",18000),
        ("business","loan","company",["bullet","principal"],190,"KRW",29000),
        ("trade","loan","company",["bullet"],110,"USD",16000),
        ("government","security","institution",["discount","coupon"],150,"KRW",1000),
        ("reverse_repo","repo","institution",["bullet"],50,"KRW",1000),
        ("current","deposit","person",["open"],200,"KRW",-23000),
        ("term","deposit","company",["bullet"],400,"KRW",-5000),
        ("installment","deposit","person",["savings"],100,"USD",-4000),
        ("issued","funding","institution",["coupon"],100,"KRW",5000)]:
        p = product(family,name,customer,modes,[1,3] if family=="repo" else [12,24,60],
                    spread,0 if "discount" in modes or "open" in modes else 55,100000000)
        pools.append(dict(p,unit="demo",ledger=name,currency=currency,target=target*1000000))
    return dict(version="demo-1",scenario="base",as_of="2026-11-30",seed=42,
                source="Assumed",pools=pools,accounts_per_contract=1,
                market={"KRW":dict(fx="1",ppm=30000),"USD":dict(fx="1300",ppm=40000)},
                bridge=[dict(unit="demo",ledger="capital",side="equity",amount=100000000)],
                provenance=dict(terms="Assumed",amount="Calibrated",seed="Scenario"))


def integer(value, low, high=10**17):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"integer outside [{low}, {high}]")
    return value


def allocate(config: dict, count: int):
    asof = date.fromisoformat(config["as_of"])
    integer(config["seed"],0,2**63-1)
    if not all(config[k] for k in ("scenario","version","source","provenance")):
        raise ValueError("missing provenance")
    if config.get("target_date",config["as_of"])!=config["as_of"]:
        raise ValueError("calibration date mismatch")
    pools = config["pools"]
    integer(count,len(pools) or 1,10**9)
    width = integer(config["accounts_per_contract"],1,count)
    balance, keys, weights = {}, set(), []
    def post(row,side,value):
        key=(row["unit"],row["ledger"])
        if key in keys or not all(key) or side not in ("asset","liability","equity"):
            raise ValueError("invalid or duplicate unit/ledger")
        keys.add(key)
        group=row.get("scope",row["unit"])
        balance[group]=balance.get(group,0)+(value if side=="asset" else -value)
    for b in config["bridge"]:
        post(b,b["side"],integer(b["amount"],-10**17))
    for p in pools:
        t=integer(p["target"],1)
        post(p,FAMILIES[p["family"]],t)
        m=config["market"][p["currency"]]
        fx=Decimal(m["fx"])
        if (not fx.is_finite() or not 0 < fx <= 100000 or fx.as_tuple().exponent < -5
                or len(p["currency"])!=3 or not p["currency"].isupper()
                or (p["currency"]=="KRW" and fx!=1)):
            raise ValueError("invalid currency or FX")
        for field in ("observed","loaded"):
            if field in m and date.fromisoformat(m[field])>asof:
                raise ValueError("future information")
        integer(m["ppm"],-100000,1000000)
        integer(p["spread"],-100000,1000000)
        integer(p["variability"],0,100000)
        for key in ("floating","secured_pct"):
            integer(p[key],0,100)
        integer(p["dispersion"],1,1000)
        integer(p["interest"],1,120)
        allowed={"loan":{"bullet","annuity","principal"},"security":{"coupon","discount"},
                 "deposit":{"open","savings","bullet"},"repo":{"bullet"},"funding":{"coupon","bullet","discount"}}
        if not set(p["modes"])<=allowed[p["family"]]:
            raise ValueError("repayment and family disagree")
        if not p["product"] or not p["customer"] or not p["basis"]:
            raise ValueError("empty code")
        for key in ("terms","cycles","grace","modes"):
            if not p[key]:
                raise ValueError("empty distribution")
            for item in p[key]:
                if key!="modes":
                    integer(item,0 if key=="grace" else 1,1200)
                elif item not in MODES or (item in ("discount","open") and p["floating"]):
                    raise ValueError("unsupported mode/rate")
        weights.append(Decimal(str(p.get("share",Decimal(t)/integer(p["cap"],1)))))
        if weights[-1]<=0:
            raise ValueError("nonpositive mix")
    if any(balance.values()):
        raise ValueError(f"book imbalance {balance}")
    def distribute(total, ratios):
        scale=sum(ratios)
        raw=[r*(total-len(ratios))/scale for r in ratios]
        nums=[1+int(r) for r in raw]
        for i in sorted(range(len(raw)),key=lambda i:int(raw[i])-raw[i])[:total-sum(nums)]:
            nums[i]+=1
        return nums
    counts=distribute(count,weights)
    contracts=[math.ceil(n/width) for n in counts]
    types=sorted({p["customer"] for p in pools})
    capacities=[sum(n for n,p in zip(contracts,pools) if p["customer"]==k) for k in types]
    customers=integer(config.get("customers",max(len(types),sum(contracts)*2//3)),len(types),sum(contracts))
    limits=distribute(customers,[n-1 for n in capacities]) if customers<sum(contracts) else capacities
    offset=contract_offset=0
    seen=dict.fromkeys(types,0)
    for idx,(p,n,nc) in enumerate(zip(pools,counts,contracts)):
        if p["target"] < n*p["dispersion"]:
            raise ValueError("target too small for scale and dispersion")
        kind=p["customer"]
        market=config["market"][p["currency"]]
        yield (idx,offset,n,contract_offset,width,seen[kind],limits[types.index(kind)],
               p["unit"],p["ledger"],FAMILIES[p["family"]],p["product"],p["family"],kind,
               p["target"],p["currency"],int(Decimal(market["fx"])*100000),market["ppm"],
               p["spread"],p["floating"],p["cap"],p["modes"],p["terms"],p["cycles"],
               p["grace"],p["interest"],p["variability"],p["secured_pct"],p["basis"],p["dispersion"])
        offset+=n
        contract_offset+=nc
        seen[kind]+=nc


def configure(db, config, count):
    rows=list(allocate(config,count))
    db.execute("""create table pools(pool int, start_id bigint, n bigint, start_contract bigint,
      width int, seen bigint, customers bigint, unit varchar, ledger varchar, side varchar,
      product varchar, family varchar, kind varchar, target bigint, currency varchar,
      fx bigint, base_ppm int, margin int, floating int, cap bigint, modes varchar[],
      terms int[], cycles int[], grace int[], interest int, variability int, secured_pct int,
      basis varchar, dispersion int)""")
    db.executemany("insert into pools values ("+",".join("?"*len(rows[0]))+")",rows)
    db.execute("create table bridge(unit varchar,ledger varchar,side varchar,amount bigint)")
    if config["bridge"]:
        db.executemany("insert into bridge values (?,?,?,?)",[
            tuple(b[k] for k in ("unit","ledger","side","amount")) for b in config["bridge"]])
    db.execute("set variable asof_day = ?::date",[config["as_of"]])
    db.execute("set variable seed = ?::bigint",[config["seed"]])

# One cumulative floor per account. Adjacent differences telescope to the pool target.
ACCOUNTS = """
with weights as (
 select pool,i,1+(hash(getvariable('seed'),start_id+i,0)%dispersion)::bigint w
 from pools,lateral range(n) a(i)
), running as (
 select *,sum(w) over(partition by pool order by i) cw,sum(w) over(partition by pool) sw
 from weights
), parts as (
 select *, (target*cw//sw-target*(cw-w)//sw)::bigint amount,
 (2*target::hugeint*w//(n*(dispersion+1)))::bigint prior_amount,
 start_contract+i//width k, getvariable('asof_day') as_of,getvariable('seed') z
 from running join pools using(pool)
), features as (
 select *,modes[(1+hash(z,k,1)%len(modes))::bigint] repayment,
 terms[(1+hash(z,k,2)%len(terms))::bigint] term,
 hash(z,k,3)%100<floating is_float,
 (1+(amount-1)//cap) representative_count,
 case when currency='KRW' then 1 else 100 end scale,
 margin+(hash(z,k,4)%(1+variability))::int-variability//2 spread_ppm,
 hash(z,k,5)%100<secured_pct secured
 from parts
), inputs as (
 select *, (hash(z,k,6)%term)::int age,
 case when is_float then cycles[(1+hash(z,k,7)%len(cycles))::bigint] else 0 end reset_months,
 case when repayment in ('principal','annuity') then
 least(term-1,grace[(1+hash(z,k,8)%len(grace))::bigint]) else 0 end grace_months,
 ((amount::hugeint*scale*100000+fx*representative_count//2)//(fx*representative_count))::bigint native_minor
 from features
), events as (
 select *, (as_of-to_months(age))::date effective,
 case when repayment<>'open' then (effective+to_months(term))::date end maturity,
 case when is_float then (effective+to_months(reset_months))::date end first_date,
 case when is_float then (effective+to_months((age//reset_months+1)*reset_months))::date end reset_date,
 case when repayment in ('principal','annuity','savings') then 1 else 0 end pay_months,
 case when repayment='discount' then 0 else interest end interest_months
 from inputs
)
select as_of,pool,unit,ledger,side,product,family,kind,
 'A-'||(start_id+i) account_id,'K-'||k contract_id,
 'C-'||kind||'-'||((seen+i//width)%customers) customer_id,
 currency,fx,scale,native_minor,representative_count,amount,prior_amount,
 (amount-(native_minor::hugeint*representative_count*fx+scale*50000)//(scale*100000))::bigint fx_residual,
 effective,maturity,repayment,pay_months,grace_months,interest_months,
 case when pay_months=0 then maturity else (effective+to_months(grace_months+1))::date end first_payment,
 case when maturity is not null then greatest(1,term-greatest(age,grace_months)) end remaining_months,
 case when repayment='open' then null when pay_months=0 then 1 else term-greatest(age,grace_months) end installments,
 case when interest_months>0 then least(maturity,(effective+to_months(interest_months))::date) else effective end first_interest,
 case when repayment='discount' then 'advance' else 'arrears' end timing,
 basis,case when is_float then 'floating' else 'fixed' end rate_kind,
 case when is_float then currency||'-proxy' end reference_index,
 base_ppm,spread_ppm,base_ppm+spread_ppm rate_ppm,reset_months,
 case when first_date<=maturity then first_date end first_reset,
 case when reset_date<=maturity then reset_date end next_reset,
 secured,case when family='deposit' then kind='person' end retail,
 case when family='security' then product end issuer_bucket,
 case when family='deposit' then product||'-'||kind end behavior_group
from events order by pool,i
"""
