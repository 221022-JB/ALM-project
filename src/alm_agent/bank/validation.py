"""Strict source bindings, information loss, hierarchy probes and independent fixtures."""
from datetime import date
from decimal import Decimal, InvalidOperation
from .storage import capabilities

VALID="Valid"
INVALID="Invalid"
INSUFFICIENT="Insufficient Information"
UNSUPPORTED="Unsupported Calculation"
WARNING="Warning"


def choose(attributes, accounts, index):
    """Candidates include caller-supplied ancestors. Preserve independent extrema."""
    hits=sorted((priority,account) for account in set(accounts)
                for conditions,priority in index.get(account,())
                if all(attributes.get(k)==v for k,v in conditions))
    return dict(status=INSUFFICIENT if not hits else WARNING if len(hits)>1 else VALID,
                minimum=hits[0][0] if hits else None, maximum=max((h[1] for h in hits),default=None),
                count=len(hits))


def screen(rows, fields, as_of, valid_from, valid_until, origin, privacy, grain="account"):
    """Physical-to-logical binding for a position slice, no implicit imputation."""
    if not origin or not privacy or not valid_from<=as_of<=valid_until:
        return INSUFFICIENT
    needed={"account_id","principal","currency","side","period"}
    if grain!="account":
        return UNSUPPORTED
    if not needed<=fields.keys():
        return INSUFFICIENT
    if len(set(fields.values()))!=len(fields):
        return INVALID
    seen=set()
    warning=False
    for row in rows:
        if any(fields[k] not in row for k in needed):
            return INSUFFICIENT
        x={k:row.get(v) for k,v in fields.items()}
        key=x["account_id"]
        if not isinstance(key,str) or not key.strip() or key in seen:
            return INVALID
        seen.add(key)
        if (x["period"]!=as_of.strftime("%Y%m%d") or x["side"] not in ("asset","liability")
                or x["currency"] not in ("KRW","USD")):
            return INVALID
        try:
            if not isinstance(x["principal"],(str,Decimal)):
                return INVALID
            amount=Decimal(x["principal"])
            if (not amount.is_finite() or not 0<=amount<10**18
                    or amount!=amount.quantize(Decimal("1" if x["currency"]=="KRW" else ".01"))):
                return INVALID
        except (InvalidOperation,TypeError,ValueError):
            return INVALID
        warning |= amount==0
    return (WARNING if warning else VALID) if seen else INSUFFICIENT


def event_status(x):
    if not x.get("product") or not str(x["product"]).strip():
        return INVALID
    required=["start","end","cycle","variable","first_pay","first_interest","rate","amount"]
    if any(x.get(k) is None for k in required):
        return INSUFFICIENT
    try:
        start,end,pay,interest=[date.fromisoformat(x[k]) for k in ("start","end","first_pay","first_interest")]
        reset=date.fromisoformat(x["reset"]) if x.get("reset") else None
        if not (start<pay<=end and start<=interest<=end):
            return INVALID
        if x["variable"]:
            if x["cycle"]<=0 or not reset or not start<reset<=end:
                return INVALID
        elif x["cycle"] or reset:
            return INVALID
        if x["rate"]<0 and not x.get("negative_allowed"):
            return INVALID
        if x["amount"]<0 or x.get("last",0)>x["amount"]:
            return INVALID
    except (TypeError,ValueError):
        return INVALID
    return VALID


def fixtures():
    sample=dict(start="2024-01-31",end="2024-02-29",first_pay="2024-02-29",
                first_interest="2024-02-29",reset="2024-02-29",cycle=1,variable=True,
                product="example",rate=0,amount=100,last=100)
    cases=[]
    for tag,expected,changes in [
        ("leap_coincident_zero",VALID,{}),
        ("long",VALID,dict(end="2050-04-30",rate=-50,negative_allowed=True)),
        ("common_feb",VALID,dict(start="2023-02-28",end="2024-04-30")),
        ("fixed",VALID,dict(variable=False,cycle=0,reset=None)),
        ("negative",INVALID,dict(rate=-1)),("zero_cycle",INVALID,dict(cycle=0)),
        ("null",INSUFFICIENT,dict(amount=None)),("blank",INVALID,dict(product=" ")),
        ("invalid_day",INVALID,dict(start="2023-02-29")),
        ("last_balance",INVALID,dict(last=101)),("late_reset",INVALID,dict(reset="2024-03-01"))]:
        x=dict(sample,**changes)
        cases.append(dict(tag=tag,input=x,expected=expected,result=event_status(x)))
    for name,expected,accounts in [("missing_map",INSUFFICIENT,["z"]),
                                    ("multi",WARNING,["a","b"])]:
        idx={"a":[([],1)],"b":[([],2)]}
        cases.append(dict(tag=name,input=accounts,expected=expected,result=choose({},accounts,idx)["status"]))
    fields={"period":"D","currency":"C","side":"S","account_id":"K","principal":"V"}
    row=dict(D="20240229",C="USD",S="asset",K="A",V="12.34")
    for tag,expected,rows in [("fx",VALID,[row]),("duplicate",INVALID,[row,row]),
                              ("unmapped",INVALID,[dict(row,C="???")]),("precision",INVALID,[dict(row,V="1.005")])]:
        d=date(2024,2,29)
        cases.append(dict(tag=tag,input=rows,expected=expected,
                          result=screen(rows,fields,d,d,d,"synthetic","synthetic")))
    cases.append(dict(tag="loss",input=["amount"],expected="Unsupported",
                      result=capabilities("aggregate",["amount"])["schedule"]["state"]))
    if any(x["expected"]!=x["result"] for x in cases):
        raise ValueError("boundary regression")
    return cases


def grouped(rows, mapping, grain, origin, privacy):
    """Read grouped integer sufficient statistics. Privacy is declared, never certified."""
    if grain not in {"customer","contract","cohort","aggregate"} or not origin or not privacy:
        raise ValueError(INSUFFICIENT)
    if len(set(mapping.values()))!=len(mapping):
        raise ValueError(INVALID)
    fields=set(mapping)
    if not {"currency","side","balance_sum"}<=fields:
        raise ValueError(INSUFFICIENT)
    totals={}
    seen=set()
    for row in rows:
        values={k:row[v] for k,v in mapping.items()}
        if any(v is None or not str(v).strip() for v in values.values()):
            raise ValueError(INSUFFICIENT)
        key=tuple(values[k] for k in sorted(fields-{"balance_sum","rate_times_balance_sum"}))
        if key in seen or values["side"] not in ("asset","liability") or values["currency"] not in ("USD","KRW"):
            raise ValueError(INVALID)
        seen.add(key)
        for stat in fields & {"balance_sum","rate_times_balance_sum"}:
            number=Decimal(str(values[stat]))
            if not number.is_finite() or number!=int(number) or (stat=="balance_sum" and number<0):
                raise ValueError(INVALID)
            idx=(values["currency"],values["side"],stat)
            totals[idx]=totals.get(idx,0)+int(number)
    if not totals:
        raise ValueError(INSUFFICIENT)
    return totals,capabilities(grain,fields)
