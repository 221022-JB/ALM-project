"""Versioned optional research assumptions. Never backfill a bank feed."""
from pathlib import Path

from .model import integer
from .storage import checksum, digest, external_report, records, save


def assumptions():
    return dict(version="assumed-1",branches=30,relationship_pct=55,insured_pct=40,
                encumbered_pct=20,unused_pct=15,prepayment_option_pct=70,
                initial_rate_range=2000,group="baseline",history="constant within month")


def attach(db, manifest, policy):
    if policy["history"]!="constant within month" or not policy["group"] or not policy["version"]:
        raise ValueError("invalid supplemental assumptions")
    for k in ("relationship_pct","insured_pct","encumbered_pct","unused_pct","prepayment_option_pct"):
        integer(policy[k],0,100)
    integer(policy["branches"],1,1000000)
    integer(policy["initial_rate_range"],0,100000)
    db.execute("set variable policy = ?",[policy])
    db.execute("""create or replace temp view research as
    with src as (select *,getvariable('policy') opts,getvariable('seed') z from account)
    select account_id,contract_id,customer_id,as_of,
        opts."group" scenario_group, 'B-'||(1+hash(z,customer_id,1)%opts.branches) branch,
        hash(z,customer_id,2)%100<opts.relationship_pct ongoing_relationship,
        case when family='deposit' then retail and hash(z,customer_id,3)%100<opts.insured_pct end insured_product,
        case when family='security' then hash(z,contract_id,4)%100<opts.encumbered_pct end encumbered,
        case when family='loan' then hash(z,contract_id,5)%100<opts.prepayment_option_pct end prepay_option,
        case when family='loan' then (amount::hugeint*opts.unused_pct//100)::bigint end unused_limit,
        case when secured then family||'-secured' end collateral_type,
        case when rate_kind='fixed' or first_reset is null or first_reset>as_of then rate_ppm
         else rate_ppm+(hash(z,contract_id,6)%(opts.initial_rate_range+1))::int-opts.initial_rate_range//2 end original_ppm,
        case when rate_kind='floating' then (effective+to_months(
           (date_diff('month',effective,as_of)//reset_months*reset_months)::int))::date end applied_since,
        (amount::hugeint*(1+(as_of-greatest(effective,date_trunc('month',as_of)::date)))
         //day(as_of))::bigint mtd_avg,
        case when repayment='savings' then (native_minor//(date_diff('month',effective,as_of)+1))::bigint end installment_minor,
        case when family='security' then effective end issued,
        case when family='security' then interest_months end coupon_interval
    from src""")
    summary=records(db,"""select count(*) n,count(distinct account_id) keys_n,
        count(insured_product) deposits,count(prepay_option) loans,count(encumbered) securities,
        count(*) filter (where applied_since>as_of or mtd_avg<0 or unused_limit<0 or
        (issued is not null and coupon_interval is null)) invalid_rows from research""")[0]
    if summary["invalid_rows"] or summary["n"]!=manifest["count"] or summary["keys_n"]!=summary["n"]:
        raise ValueError("invalid synthetic extension")
    return summary


def publish(db,manifest,policy,folder: Path):
    import json
    info=attach(db,manifest,policy)
    key=digest([manifest["id"],"research-1",policy])
    dest=external_report(folder/("research-"+key+".parquet"))
    meta=dest.with_suffix(".json")
    if meta.exists():
        if checksum(dest)!=json.loads(meta.read_text())["checksum"]:
            raise ValueError("extension checksum")
        return dest
    temp=dest.with_suffix(".building")
    db.sql("select * from research order by account_id").write_parquet(str(temp),compression="zstd",overwrite=True)
    temp.replace(dest)
    save(meta,dict(dataset=manifest["id"],provenance="Assumed",policy=policy,
                   validation=info,checksum=checksum(dest)))
    return dest
