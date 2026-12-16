from importlib.util import find_spec
from unittest import TestCase

from alm_agent.code_usage import CodeBook, predicates
from alm_agent.integration import update


def code(domain, value, desc, parent=""):
    return dict(
        STND_CD_DMN_NM=domain,
        STND_CD_DMN_NO=domain,
        STND_CD_VAL=value,
        STND_CD_VAL_DESC=desc,
        BZWK_COM_STCD="v",
        APLY_STDD="20240101",
        APLY_ENDT="20240630",
        UPRN_STND_CD_DMN_NO=parent,
        UPRN_STND_CD_VAL="01" if parent else "",
    )


class EnterpriseTests(TestCase):
    def setUp(self):
        self.b = CodeBook(
            [code("D", "01", "원리금"), code("G", "01", "이자", "D"), code("G", "01 ", "기타")],
            {"D": ["상환"]},
        )

    def test_exact(self):
        self.assertEqual(
            self.b.compare(["G", "D"], "01"), {"G": [(3, "이자")], "D": [(2, "원리금")]}
        )
        self.assertEqual(list(self.b.search(value="1")), [])
        self.assertEqual(len(list(self.b.search(value="01 "))), 1)

    def test_search(self):
        self.assertEqual(len(list(self.b.search("상환"))), 1)
        self.assertEqual(len(list(self.b.search("원리금액", similar=True))), 1)
        self.assertEqual(len(list(self.b.search("원리금액"))), 0)

    def test_scope(self):
        self.assertEqual(self.b.relations(2)["children"], [3])
        self.assertEqual(self.b.relations(3)["parents"], [2])
        self.assertFalse(self.b.meanings("D", "01", "20240701")[0]["date_candidate"])
        self.assertTrue(self.b.meanings("D", "01", "20240630")[0]["date_candidate"])

    def test_condition_scope(self):
        if not find_spec("sqlglot"):
            self.skipTest("layout extra")
        from alm_agent.layout_sql import parse_sql

        query = parse_sql(
            "SELECT CASE WHEN G.C='a' THEN 1 END FROM T G WHERE G.C NOT IN ('01','02')"
        )
        self.assertEqual(
            {(v.this, role) for f, op, v, role in predicates(query)},
            {("a", "case"), ("01", "where"), ("02", "where")},
        )

    def test_reject_bad_field(self):
        with self.assertRaises(ValueError):
            update(({}, {}, {}, "h"), {}, refinement={"field": "observed", "rules": {}})


class ReferenceTests(TestCase):
    def test_fanout(self):
        from alm_agent.reference_usage import duplicate_groups

        rows = [dict(g=x, v=y) for x, y in [("01", "X"), ("01", "Y"), ("1", "X")]]
        self.assertEqual(duplicate_groups(rows, [2, 3, 4], ["g"]), 1)
        self.assertEqual(duplicate_groups(rows, [2, 3, 4], ["g", "v"]), 0)
        self.assertIsNone(duplicate_groups(rows, [2], []))

    def test_alias_roles(self):
        if not find_spec("sqlglot"):
            self.skipTest("layout extra")
        from alm_agent.reference_usage import roles
        from alm_agent.layout_sql import parse_sql

        q = parse_sql(
            "SELECT A.REF_AMT1 * X.BAL AS TOTAL FROM R A, R B, X WHERE "
            "A.COM_INFO_CLSS_ID='M' AND B.COM_INFO_CLSS_ID='P' "
            "AND B.COM_INFO_ITEM_ID1=X.C AND B.REF_AMT1=1"
        )
        r = roles(q, "R")
        self.assertIn("mul", r["M"][0]["fields"]["REF_AMT1"])
        self.assertNotIn("mul", r["P"][0]["fields"]["REF_AMT1"])
        self.assertIn("match:C", r["P"][0]["fields"]["COM_INFO_ITEM_ID1"])

    def test_names_per_version(self):
        old = code("A", "1", "old")
        new = dict(code("A", "2", "new"), STND_CD_DMN_NM="other")
        book = CodeBook([old, new])
        self.assertEqual([i for i, _ in book.search("other")], [3])

    def test_class_impact(self):
        from alm_agent.reference_usage import affected_rules

        m = dict(
            metadata=dict(reference={"G": dict(rows=[2, 3])}),
            logic={},
            reference_usage=dict(sites={"L": [dict(group="G", uses=[dict(scope_rows=[2])])]}),
            links={"r": dict(logic=["L"])},
        )
        self.assertEqual(affected_rules(m, "G", 2), ["r"])
        self.assertFalse(affected_rules(m, "G", 3))
        with self.assertRaises(ValueError):
            affected_rules(m, "G", 4)


class StageTests(TestCase):
    def test_duration(self):
        from alm_agent.stage_usage import elapsed_ticks

        self.assertEqual(elapsed_ticks("2026013123595999", "2026020100000000"), 1)
        with self.assertRaises(ValueError):
            elapsed_ticks("20260131", "20260201")

    def test_branches(self):
        from alm_agent.stage_usage import assignments, match_step

        sites = list(
            assignments("BEGIN R.JOB_CD:='010'; R.JOB_CD:='020'; R.JOB_CTNT:='A '; LOG(R); END;")
        )
        self.assertEqual(match_step(sites, "010", "A"), (0, "shared-padding"))
        self.assertEqual(match_step(sites, "030", "A"), (None, "no-site"))
        self.assertEqual(match_step(sites, "020", "Z"), (None, "code-only"))

    def test_control(self):
        from alm_agent.stage_usage import static_sites

        s = "BEGIN R.JOB_CD:='010'; R.JOB_CTNT:='A'; R.PROCS_CCNT:=SQL%ROWCOUNT; LOG(R); END;"
        obs = static_sites(
            s, {"k": [[1, 1]]}, [dict(target="T", kind="INSERT", lines=[1, 1], site="i")]
        )
        self.assertEqual(obs[0]["count"], "SQL%ROWCOUNT")
        self.assertEqual(obs[0]["writes"], [["i", "T", "INSERT"]])

    def test_template_is_not_exact(self):
        from alm_agent.stage_usage import message_match

        self.assertEqual(
            message_match(["'['", "|", "|", "VAR", "|", "|", "']'"], "[T]"), "template"
        )
        self.assertEqual(message_match(["VAR"], "abc"), "different")

    def test_time_ties(self):
        from alm_agent.stage_usage import run_windows

        job = dict(
            events=[
                ["a", "a", 3, "d", "010"],
                ["a", "a", 2, "d", "000"],
                ["b", "b", 4, "d", "999"],
            ],
            starts=[2],
            ends=[4],
        )
        matches, ties = run_windows(job)
        self.assertEqual(matches[3], 1)
        self.assertEqual(ties, [[3, 2]])
        job["ends"] = []
        self.assertIsNone(run_windows(job)[0][2])


class EntryTest(TestCase):
    header = "PROCEDURE P(D IN VARCHAR2, C OUT VARCHAR2, M OUT VARCHAR2) IS "
    body = " BEGIN R.JOB_BASE_DT := D; END;"

    def test_date_contract(self):
        from alm_agent.entry_usage import interface

        local = "A DATE := LAST_DAY(TO_DATE(D,'YYYYMMDD')); B VARCHAR2(8) := TO_CHAR(A,'YYYYMMDD');"
        a, _, _ = interface(self.header + local + self.body, "P")
        self.assertEqual(a["dates"]["B"]["mode"], "month-end")
        self.assertEqual(a["dates"]["D"]["mode"], "input")
        with self.assertRaises(ValueError):
            interface(self.header + local + self.body.replace("BEGIN", "BEGIN B:=D;"), "P")

    def test_entry_input(self):
        from alm_agent.entry_usage import interface

        with self.assertRaises(ValueError):
            interface(self.header + self.body.replace(":= D", ":= X"), "P")
        with self.assertRaises(ValueError):
            interface(self.header.replace("D IN", "D OUT") + self.body, "P")


class RequestTest(TestCase):
    def test_combined_conditions(self):
        from alm_agent.integration import reassess

        category = "Reference-data-dependent"
        key = category + "/A"
        req = [(key, "i", dict(category=category, trigger="old", refs=[]))]
        m = dict(execution=dict(jobs={}))
        for k in ("code_usage", "reference_usage"):
            m[k] = dict(impacts={key: {"i": ["L"]}}, remaining=k)
        group = reassess(req, m)[key]
        self.assertEqual(group["remaining"], "code_usage / reference_usage")
        self.assertEqual(group["state"], "Partially evidenced")


class DerivedTest(TestCase):
    def test_lineage_is_not_identity(self):
        if not find_spec("sqlglot"):
            self.skipTest("layout dependency")
        from alm_agent.code_usage import identity_scope
        from alm_agent.layout_sql import parse_sql

        for projection, identity in (
            ("C AS K", True),
            ("CASE WHEN C='A' THEN 'Y' END AS K", False),
            ("C AS K FROM X UNION ALL SELECT 'X' AS K", False),
        ):
            tree = parse_sql(f"SELECT * FROM (SELECT {projection} FROM X) A WHERE A.K='Y'")
            field = next(predicates(tree))[0]
            scope = identity_scope(tree, {"X": {"columns": {"C": {}}}}, "T")
            self.assertEqual(scope.resolve(field) == {"X.C"}, identity)
