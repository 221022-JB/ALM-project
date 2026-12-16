"""Explicit local-only regression on approved inputs, separate from synthetic tests."""
import argparse
from pathlib import Path

from alm_agent.code_usage import CodeBook
from alm_agent.consolidation import run, search
from alm_agent.discovery import external_report
from alm_agent.full import read
from alm_agent.knowledge import digest


def check(directory, sources):
    work, summary = run(directory)
    if summary["preview_changed"]:
        raise ValueError("stored projection requires review")
    model = work.model
    record = read(directory/"phase2"/"revision-00014.json.gz")
    assert record["parent"] == digest(read(directory/"phase2"/"revision-00013.json.gz"))
    assert record["after"] == record["before"] and not record["payload"]["patches"]
    assert {k for k,v in record["payload"]["diff"].items() if v} == {"finance"}
    assert summary["rules"] == 567 and summary["units"] == 357
    assert summary["coverage"]["topic_or_context"] == summary["rules"]
    for p in model["plan"]["programs"]:
        assert work.program(p)["name"]
    for rid in model["links"]:
        item = work.detail(rid)
        assert item["sources"] and not item["missing_spec_fields"]
        for other in item["downstream"]["declared"]:
            assert rid in work.impact(other, False)["declared"]
        for other, columns in item["downstream"]["column_candidates"].items():
            assert columns == work.impact(other, False)["column_candidates"][rid]
    for query, topic in [
        ("조기경보지표", "early_warning"), ("계절성", "seasonality"),
        ("고유동성자산 이전한도","transfer"), ("원리금균등상환", "annuity"),
        ("금리만기갭","rate_gap"), ("Repricing Gap","rate_gap"),
        ("net stable funding ratio", "nsfr"), ("회귀분석","regression"),
        ("interest rate risk in the banking book","irrbb"),
    ]:
        answer = search(query, work.records, model)
        assert topic in answer["terms"] and answer["results"], query
    assert "repricing" not in search("Repricing Gap", work.records, model)["results"]
    for group in model["metadata"]["reference"]:
        hits = list(work.settings(sources, group))
        assert len(hits) == len(model["metadata"]["reference"][group]["rows"])
    for result in work.settings(sources, "CORE_RATE_SECT_INFO"):
        liquidity = result["fields"]["COM_INFO_ITEM_ID1"] == "LQDT"
        assert ("core-allocation" in result["candidates"]) == liquidity
        assert ("rate-core-allocation" in result["candidates"]) != liquidity
    # A code lookup can succeed without a rule using the code.
    book = CodeBook.open(sources, model)
    assert len(book.rows) == model["inventory"]["codes"]["count"]
    assert next(book.search(book.rows[0]["STND_CD_DMN_NM"]), None)
    print(summary)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("sources", type=Path)
    args = parser.parse_args()
    check(external_report(args.directory), external_report(args.sources))
