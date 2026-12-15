import unittest

from alm_agent.release import decision, evidence_groups, measures, sql_contract


class ReleaseTests(unittest.TestCase):
    def test_group_material_keep_impacts(self):
        def issue(category, name):
            return dict(category=category, subject=[name, "schema.shared"])
        issues = {"one": issue("Metadata-dependent", "a"),
                  "two": issue("Metadata-dependent", "b"),
                  "call": issue("External-source-dependent", "a"),
                  "data": issue("Reference-data-dependent", "a"),
                  "other": issue("Reference-data-dependent", "b"),
                  "open": issue("Source-resolvable", "a")}
        requests = evidence_groups(issues)
        self.assertEqual(requests["Metadata-dependent/schema.shared"], ["one", "two"])
        self.assertEqual(len(requests), 4)
        self.assertEqual(sum(map(len, requests.values())), 5)

    def test_formula_offsets(self):
        text = "SELECT ROUND ( A / NVL ( B , 1 ) , 2 ) AS RATE , 'x,y' AS NOTE , SUM ( C ) AS TOTAL"
        result = measures(text)
        self.assertEqual([row[2] for row in result], ["RATE", "TOTAL"])
        self.assertEqual(text[result[1][0]:result[1][1]], "SUM ( C ) AS TOTAL")
        self.assertIn("/", result[0][3])
        self.assertIsNone(measures("SELECT SUM ( A"))
        self.assertIsNone(measures("SELECT q'[a,b]'"))

    def test_preserve_levels(self):
        op = dict(kind="INSERT", site="test", expressions=[[0, "SELECT A + B AS C"]],
                  clauses=[["WHERE", 3, 7, 0], ["WHERE", 10, 20, 1]])
        self.assertEqual(sql_contract(op)["spans"]["WHERE"], [[3, 7, 0], [10, 20, 1]])

    def test_support_does_not_hide_query(self):
        row = dict(role="support", reason="header")
        self.assertEqual(decision(row, {"query"}, [], [])[0], "Partial")
        self.assertEqual(decision(row, set(), [], []), ("Support", "header"))

    def test_no_promotion_from_link_or_call(self):
        self.assertEqual(decision({"role":"calculation candidate"}, set(), [], ["candidate"])[0],
                         "Partial")
        self.assertEqual(decision({"role":"control or call"}, set(),
                                  [dict(state="Resolved Local")], [])[0], "Partial")

    def test_sample_replay(self):
        from hashlib import sha256
        from pathlib import Path
        import tempfile
        import zipfile
        from alm_agent.knowledge import digest
        from alm_agent.release import check_samples

        raw = b"header\nselect  7\n"
        version = sha256(raw).hexdigest()
        member = dict(member="example", encoding="utf8", sha256=version)
        sample = dict(member="example", version=version, lines=[2,2],
                      sha256=digest("select  7"), markers=["select 7"])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "example.zip"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("example", raw)
            check_samples([sample], path, dict(files=[member]))
            for change in (dict(lines=[0,2]), dict(version="bad"), dict(markers=["8"])):
                with self.assertRaises(ValueError):
                    check_samples([{**sample, **change}], path, dict(files=[member]))
