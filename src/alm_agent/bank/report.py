"""Reusable point-in-time queries. Book amounts are KRW, rates are percentages."""
from html import escape
import json

from .storage import BOOK, RECON, records, external_report, save

TOTALS="""sum(amount) filter(side='asset') 자산,sum(amount) filter(side='liability') 부채,
          sum(amount) filter(side='equity') 자본"""
LOANS=" from account where family='loan' "
AVG="round(sum(amount::hugeint*rate_ppm)/sum(amount)/10000,5) 가중금리"
PAIR=" from account where family in ('loan','deposit') "
MONTH="date_trunc('month',as_of)+interval 1 month"


def mix(field):
    return (f"select {field},sum(amount) 잔액, round(100*sum(amount)/sum(sum(amount)) over(),4) 비중"
            +LOANS+"group by all order by 2 desc")


QUERIES={
    "01 연결 재무상태":f"select {TOTALS} from ({BOOK})",
    "02 여수신 상품 잔액":"select family,product,count(*) 계좌,sum(amount) 잔액"+PAIR+"group by all order by 1,4 desc",
    "03 여신 통화 구성":mix("currency"),
    "04 여신 금리 구성":mix("rate_kind"),
    "05 다음 달 여신 금리변경":f"""select
       coalesce(sum(amount) filter(date_trunc('month',first_reset)={MONTH}),0) 계약첫변경,
       coalesce(sum(amount) filter(date_trunc('month',next_reset)={MONTH}),0) 차기변경"""+LOANS,
    "06 향후 12개월 단일 차기변경":"""with months as
       (select (date_trunc('month',getvariable('asof_day'))+to_months(i::int))::date d from range(1,13) a(i))
       select strftime(d,'%Y-%m') 월,coalesce(sum(amount),0) 현재잔액 from months
       left join account on family='loan' and date_trunc('month',next_reset)=d group by d order by d""",
    "07 잔존만기 분포":"""select family,case when maturity is null then '무기한'
       when maturity-as_of<=30 then '1 · ≤30일' when maturity-as_of<=90 then '2 · 31~90일'
       when maturity-as_of<=365 then '3 · 91~365일' when maturity-as_of<=1095 then '4 · 366~1095일'
       else '5 · 1095일 초과' end 구간,sum(amount) 잔액"""+PAIR+"group by all order by 1,2",
    "08 상품별 잔액가중금리":f"""select product,sum(amount) 잔액,{AVG},min(rate_ppm)/10000 최저,
       max(rate_ppm)/10000 최고 from account group by all order by 2 desc""",
    "09 여신 금리변경주기":f"select rate_kind,reset_months,count(*) 계좌,sum(amount) 잔액,{AVG}"+LOANS+"group by all order by 1,2",
    "10 회계단위와 조정":f"select unit,{TOTALS} from ({BOOK}) group by unit order by 2 desc",
    "고객 구성":"""select kind,count(distinct customer_id) 고객,count(distinct contract_id) 계약,
          count(*) 계좌,sum(amount) 잔액 from account group by all order by 4 desc""",
    "금리 분포":"select floor(rate_ppm/10000)::int 하한퍼센트,count(*) 계좌,sum(amount) 잔액 from account group by all order by 1",
    "생성 목표 대사":RECON,
    "회계 항목 별도 반영":"select * from bridge order by unit,side,ledger"}


def answers(db):
    result={key:records(db,query) for key,query in QUERIES.items()}
    rows=list(result.values())
    if (rows[4][0]["차기변경"]!=rows[5][0]["현재잔액"] or len(rows[5])!=12 or
        sum(x["잔액"] for x in rows[1])!=sum(x["잔액"] for x in rows[6]) or
        len({sum(x["잔액"] for x in rows[i]) for i in [2,3,8]})!=1):
        raise ValueError("query reconciliation")
    return result


def display(x):
    if x is None:
        return "—"
    if isinstance(x,(int,float)):
        return f"{x:,}" if isinstance(x,int) else f"{x:,.5f}".rstrip("0").rstrip(".")
    return escape(str(x))


def table(rows):
    if not rows:
        return "<p>해당 없음</p>"
    headings="".join(f"<th>{escape(k)}</th>" for k in rows[0])
    body="".join("<tr>"+"".join(f"<td>{display(x)}</td>" for x in r.values())+"</tr>" for r in rows)
    return f"<div><table><thead><tr>{headings}</tr></thead><tbody>{body}</tbody></table></div>"


def report(db,m,path):
    path=external_report(path)
    c=m["config"]
    result=answers(db)
    save(path.with_suffix(".json"),dict(dataset=m["id"],queries=QUERIES,results=result))
    cards="".join(f"<article>{key}<strong>{value:,}</strong></article>"
                  for key,value in next(iter(result.values()))[0].items() if value is not None)
    sections=[]
    for title,rows in result.items():
        body=table(rows)
        if title.startswith("06"):
            peak=max([1]+[r["현재잔액"] for r in rows])
            body="<figure>"+"".join(f"""<aside>{r['월']} <meter value="{r['현재잔액']}" max="{peak}"></meter>
                {r['현재잔액']:,}</aside>""" for r in rows)+"</figure>"
        sections.append(f"<details {'open' if len(rows)<=50 else ''}><summary>{title}</summary>{body}</details>")
    runs=[]
    for file in sorted(path.parent.glob("bench-*.json")):
        b=json.loads(file.read_text())
        for r in b["results"]:
            runs.append(dict(건수=b["count"],엔진=r["engine"],첫실행초=r["seconds"][0],
                             중앙초=r["warm"],초당행=r["rows_per_second"],RSS_MiB=r["peak_mb"]))
    text=f"""<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>ALM · 가상은행 검토</title><style>
body{{background:#f2f6fa;color:#162b41;font:16px/1.65 system-ui;margin:4% auto;width:min(94%,1080px)}}
header{{color:white;background:#11374c;padding:26px;border-radius:16px}}
section{{display:flex;flex-wrap:wrap;gap:12px}}article{{flex:1;padding:16px;background:#145866;border-radius:10px}}
strong{{display:block;font-size:clamp(15px,2vw,23px)}}details{{background:white;margin:16px 0;border-radius:12px;padding:16px}}
summary{{font-size:19px;font-weight:700;cursor:pointer}}div{{overflow:auto;max-height:65vh}}
table{{font-size:14px;border-collapse:collapse;width:100%;white-space:nowrap;font-variant-numeric:tabular-nums}}
td,th{{padding:8px;text-align:right;border-bottom:1px solid #dde6ed}}th{{position:sticky;top:0;background:#e3eff3}}
td:first-child,th:first-child{{text-align:left}}meter{{width:50%;margin:0 2%}}small{{overflow-wrap:anywhere}}
</style><header>ALM　/　연구용 합성 데이터　·　외부 공유 금지<h1>가상은행 재무구조　{display(c['as_of'])}</h1>
<section>{cards}</section><p>단위 원 · 금리와 비중 % · 합성 계좌 {m['count']:,}개 · 품질 {display(m['quality']['state'])}</p></header>
<p>근거 {display(c['source'])} · 시드 {c['seed']} · 버전 {display(c['version'])}</p>
<p>연결 총계에는 회계 조정을 포함합니다. 상품 분석은 조정 전 대표계좌 장부 배분액 기준입니다.
원금과 장부의 일치는 합성 가정이며 고객별 한도와 개별 절사는 재현하지 않습니다.
외화의 통화 선택과 금리 가산폭, 계약조건, 고객 구성은 연구 가정입니다. 이 자료는 독립 검증 기준으로 쓸 수 없습니다.</p>
<p>05의 첫 변경은 계약 후 최초, 차기 변경은 기준일 다음 1회입니다. 06은 각 계약의 현재 잔액만 한 번 집계합니다.
07은 연구용 일수 구간이고 09의 주기 0은 고정금리입니다. 금리 분포는 하한 이상 1%p 폭입니다.</p>
{''.join(sections)}<h2>로컬 성능 측정</h2>동일 CSV 복합 작업 · 첫 실행 후 3회 중앙값
{table(sorted(runs,key=lambda x:x['건수']))}<p>대표계좌 환산 잔차는 장부와 구분합니다. 목표 대사는 보정 전후 차이를 원 단위로 표시합니다.</p>
<small>{m['id']} · {display(c['provenance'])}</small></html>"""
    path.write_text(text,encoding="utf8")
