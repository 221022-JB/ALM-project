import codecs
import json
import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from unittest import TestCase, mock

from alm_agent.discovery import decode_source, discover
from alm_agent.plsql import analyze

SQL = """-- 가상 집계
create or replace procedure demo.p as begin
 insert into dst (amt) select sum(balance) from src;
 pkg.run(last_day(sysdate));
 execute immediate q'[select * from hidden]';
 commit;
end;
/
create function "MixedName" return number wrapped
opaque
"""


class DiscoveryTests(TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        with zipfile.ZipFile(self.root / "batch.zip", "w") as archive:
            archive.writestr("folder/alias.PRC", SQL.encode("cp949"))
            archive.writestr("second.txt", SQL.encode("cp949"))
            archive.writestr("../invalid.prc", SQL)
            archive.writestr("bad.pls", b"\xff\xfe")
            archive.writestr("notes.csv", "ignored")

    def test_lexical_evidence_and_lineage(self):
        first, second = analyze(SQL)["objects"]
        self.assertEqual((first["name"], second["name"]), ("DEMO.P", '"MixedName"'))
        self.assertEqual(second["status"], "Unsupported")
        self.assertEqual(first["qualified_call_candidates"], [{"name": "PKG.RUN", "line": 4}])
        self.assertEqual([r["name"] for r in first["relation_candidates"]], ["DST", "SRC"])
        self.assertEqual(first["column_lineage"][0]["expression"], "SUM ( BALANCE )")
        self.assertEqual(first["month_functions"], ["LAST_DAY"])
        self.assertEqual([a["action"] for a in first["actions"]],
                         ["INSERT", "SELECT", "EXECUTE IMMEDIATE", "COMMIT"])
        self.assertIn("가상", analyze(SQL)["comments"][0]["text"])

    def test_encoding_preserves_text_and_reports_ambiguity(self):
        for raw in [SQL.encode(), codecs.BOM_UTF8 + SQL.encode(), SQL.encode("euc_kr")]:
            self.assertEqual(decode_source(raw)[0], SQL)
        self.assertIn("cp949", decode_source(SQL.encode("euc_kr"))[2])
        self.assertEqual(decode_source("힣".encode("cp949"))[0], "힣")

    def test_zip_partial_failures_duplicates_and_selection(self):
        result = discover(self.root, ["batch.zip"])
        self.assertEqual(result["coverage"]["files"], {"Partially Parsed": 2, "Failed": 2})
        self.assertEqual(len(result["duplicate_content"]), 1)
        selected = discover(self.root, ["batch.zip"], ["second.txt"])
        self.assertEqual(len(selected["files"]), 1)
        self.assertFalse((self.root.parent / "invalid.prc").exists())

    def test_incremental_and_bounded_reads(self):
        with mock.patch("alm_agent.discovery.MAX_FILE", 3):
            report = discover(self.root, ["batch.zip"], ["second.txt"])
            self.assertEqual(report["files"][0]["status"], "Failed")
        self.assertIn("error", report["files"][0])
        (self.root / "sample.sql").write_text(SQL)
        result = discover(self.root, ["sample.sql"])
        with mock.patch("alm_agent.discovery.analyze", side_effect=AssertionError):
            again = discover(self.root, ["sample.sql"], previous=result)
        self.assertEqual(again["files"], result["files"])

    def test_cli_private_new_report(self):
        report = self.root / "report.json"
        command = [sys.executable, "-m", "alm_agent.discovery", "--output", str(report), "batch.zip"]
        env = dict(os.environ, ALM_SOURCE_ROOT=str(self.root))
        run = subprocess.run(command, env=env, capture_output=True, check=True)
        self.assertNotIn(b"alias", run.stdout)
        self.assertEqual(json.loads(run.stdout), json.loads(report.read_text())["coverage"])
        self.assertEqual(subprocess.run(command, env=env, capture_output=True).returncode, 2)

    def test_shared_relation_cycle_and_incremental_change(self):
        first = "create procedure producer as begin insert into a select * from b; end;"
        second = "create procedure consumer as begin insert into b select * from a; end;"
        (self.root / "first.prc").write_text(first)
        (self.root / "second.prc").write_text(second)
        files = ["first.prc", "second.prc", "absent.prc"]
        before = discover(self.root, files)
        self.assertEqual(before["coverage"]["source_errors"], 1)
        self.assertEqual({(e["from"], e["to"]) for e in before["execution_candidates"]},
                         {("PRODUCER", "CONSUMER"), ("CONSUMER", "PRODUCER")})
        (self.root / "second.prc").write_text(second.replace("from a", "from c"))
        with mock.patch("alm_agent.discovery.analyze", wraps=analyze) as parser:
            after = discover(self.root, files, previous=before)
        self.assertEqual(parser.call_count, 1)
        self.assertEqual(len(after["execution_candidates"]), 1)
        self.assertEqual([c["change"] for c in after["manifest_changes"]], ["Modified"])
        limited = discover(self.root, ["first.prc"], previous=after)
        self.assertEqual(limited["manifest_changes"][0]["change"], "Absent from selection")

    def test_complex_batch_against_source(self):
        path = Path(__file__).parent / "fixtures/synthetic/complex_batch.sql"
        obj, = analyze(path.read_text())["objects"]
        reads = [(r["name"], r["line"]) for r in obj["relation_candidates"] if r["role"] == "read"]
        self.assertEqual(reads, [("DEMO.POSITIONS", 4), ("DEMO.TERMS", 5),
                                 ("DEMO.STAGING", 9), ("DEMO.STAGING", 14)])
        writes = [r["name"] for r in obj["relation_candidates"] if r["role"] == "write"]
        self.assertEqual(writes, ["DEMO.RESULT", "DEMO.AUDIT_LOG", "DEMO.EXPIRED", "DEMO.AUDIT_LOG"])
        self.assertEqual(obj["qualified_call_candidates"], [{"name": "DEMO.AUDIT_PKG.RECORD_RUN", "line": 15}])
        self.assertEqual(len(obj["column_lineage"]), 1)
        self.assertEqual(obj["column_lineage"][0]["line"], 14)
        self.assertEqual(obj["daily_assessment"], "Unknown")
        self.assertTrue({"CURSOR", "COMMIT", "EXCEPTION", "ROLLBACK", "EXECUTE IMMEDIATE"}
                        <= {a["action"] for a in obj["actions"]})

    def test_cte_scope_and_cr_lines(self):
        sql = ("create procedure p as begin\rinsert into t with a(k) as (select k from src), "
               "b as (select k from a) select k from b;\rdelete from a; end;")
        obj, = analyze(sql)["objects"]
        self.assertEqual([(r["name"], r["line"]) for r in obj["relation_candidates"]],
                         [("T", 2), ("SRC", 2), ("A", 3)])

    def test_actual_coverage_counts_on_synthetic_zip(self):
        report = discover(self.root, ["batch.zip"])
        summary = report["coverage"]
        self.assertEqual(summary["source_entries_seen"], 4)
        self.assertEqual(summary["objects_by_status"], {"Partially Parsed": 2, "Unsupported": 2})
        self.assertEqual(summary["objects_by_kind"], {"PROCEDURE": 2, "FUNCTION": 2})
        self.assertEqual(summary["repeated_declarations"], 2)
        self.assertEqual(summary["encoding_or_binary_failures"], 1)
        self.assertEqual(summary["business_reviewed"], 0)
        report["version"] = 1
        with mock.patch("alm_agent.discovery.analyze", wraps=analyze) as parser:
            discover(self.root, ["batch.zip"], previous=report)
        self.assertEqual(parser.call_count, 1)
