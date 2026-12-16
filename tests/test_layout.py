from decimal import Decimal
from importlib.util import find_spec
from unittest import TestCase, skipUnless

from alm_agent.canonical import SourceField


class FieldTests(TestCase):
    def test_decimal_without_implicit_rounding(self):
        col = SourceField("NUMBER", 5, 2, True, "0")
        for x in ("999.99", "0", "-0.01000"):
            col.check(Decimal(x))
        for x in (Decimal("1000"), Decimal("0.001"), None, 2.3):
            with self.assertRaises(ValueError):
                col.check(x)

    def test_unknown_scale(self):
        with self.assertRaises(ValueError):
            SourceField("NUMBER", 12, None, True, "0").check(Decimal("1"))

    def test_empty_and_space(self):
        col = SourceField("VARCHAR", 2, None, True, "' '")
        col.check(" ")
        col.check("01")
        for v in ("", "001", 1):
            with self.assertRaises(ValueError):
                col.check(v)


@skipUnless(find_spec("sqlglot"), "install the optional layout extra")
class ScopeTests(TestCase):
    def setUp(self):
        def table(*cols):
            return dict(
                columns={
                    k: dict(
                        pk="1" if k == "K" else None,
                        type="NUMBER",
                        length="10",
                        scale="2",
                        term=k,
                        label=k,
                        domain=k,
                    )
                    for k in cols
                }
            )

        self.tables = dict(A=table("K", "AMT"), B=table("K", "AMT"), T=table("K", "TOTAL"))

    def resolve(self, sql):
        from alm_agent.layout_sql import Statement, parse_statement

        return Statement(parse_statement(sql), self.tables, "S").analyse()

    def test_ambiguity(self):
        result = self.resolve("SELECT AMT FROM S.A X, S.B Y WHERE X.K=Y.K")
        self.assertEqual(result["inputs"], ["A.K", "B.K"])
        self.assertEqual(result["joins"][0]["pk_not_in_pairs"], [[], []])
        self.assertTrue(result["unresolved"])

    def test_nested_and_group(self):
        r = self.resolve(
            "INSERT INTO S.T(K,TOTAL) SELECT Q.K,SUM(Q.V) FROM "
            "(SELECT X.K,Y.AMT V FROM S.A X JOIN S.B Y ON X.K=Y.K) Q GROUP BY Q.K"
        )
        self.assertEqual(r["writes"][1][3], ["B.AMT"])
        self.assertEqual(r["groups"][0][1][0][0], ["A.K"])
        self.assertIn("sum", r["writes"][1][4])

    def test_cross_schema(self):
        r = self.resolve("SELECT X.AMT FROM OTHER.A X")
        self.assertEqual(r["inputs"], [])
        self.assertEqual(r["external"], ["OTHER.A"])

    def test_alias_shadow(self):
        r = self.resolve("SELECT X.AMT FROM S.A X WHERE EXISTS (SELECT 1 FROM S.B X WHERE X.K=1)")
        self.assertEqual(r["inputs"], ["A.AMT", "B.K"])

    def test_union(self):
        r = self.resolve(
            "INSERT INTO S.T (K,TOTAL) SELECT K,AMT FROM S.A UNION ALL SELECT K,AMT FROM S.B"
        )
        self.assertEqual([w[3] for w in r["writes"]], [["A.K"], ["A.AMT"], ["B.K"], ["B.AMT"]])

    def test_merge_update_guard(self):
        r = self.resolve(
            "MERGE INTO S.T T USING S.A X ON (T.K=X.K) WHEN MATCHED THEN "
            "UPDATE SET T.TOTAL=X.AMT WHERE T.K>1"
        )
        self.assertEqual(r["writes"][0][2:4], ["T.TOTAL", ["A.AMT"]])
        self.assertEqual(len(r["joins"]), 1)

    def test_numeric_drift(self):
        self.tables["T"]["columns"]["TOTAL"]["scale"] = "0"
        r = self.resolve("INSERT INTO S.T(TOTAL) SELECT A.AMT FROM S.A")
        self.assertIn("compare-shape", r["writes"][0][-1])

    def test_derived_star_and_expression(self):
        r = self.resolve(
            "SELECT Q.AMT,Q.V FROM (SELECT X.*, Y.K AS V FROM S.A X JOIN S.B Y ON X.K=Y.K) Q"
        )
        self.assertIn([0, "Q", "AMT", ["A.AMT"]], r["bindings"])
        self.assertIn([0, "Q", "V", ["B.K"]], r["bindings"])

    def test_no_guess_when_shape_unknown(self):
        r = self.resolve("SELECT AMT FROM S.A A, OTHER.B B")
        self.assertFalse(r["inputs"])
        self.assertTrue(r["unresolved"])


class UpdateTests(TestCase):
    def test_contract_only_patch_and_reapply(self):
        from alm_agent.integration import update

        state = ({"c": dict(kind="concept", inferred="value", refs=[])}, {}, {}, "h")
        after, delta = update(state, {}, {"c": {"scope": "test"}})
        self.assertIn("c", delta["revision"]["previous"])
        self.assertNotIn("technical_contract", state[0]["c"])
        self.assertEqual(update(after, {}, {"c": {"scope": "test"}}), (after, None))


@skipUnless(find_spec('sqlglot'),'install the optional layout extra')
class LayoutChecks(TestCase):
    def test_overlapping_grain(self):
        from alm_agent.layout import segment_context
        records={'first':dict(source='A',ranges=[[1,12]]),
                 'second':dict(source='A',ranges=[[13,15]]),
                 'other':dict(source='B',ranges=[[13,15]])}
        model=dict(logic={k:dict(columns={'K':['S']}) for k in records},
                   statement_contracts={'first':[dict(site='a',lines=[8,14],
                                                      target='T',inputs=['S.K','S.V'])]})
        context=segment_context(model,records)
        self.assertEqual(set(context),{'second'})
        self.assertEqual(context['second'][0]['scoped_candidates'],['S.K'])

    def test_omitted_default_vs_assigned(self):
        from alm_agent.layout import omission_checks
        c=dict(default=None,not_null='Y')
        cols={'T.A':dict(c,row=2),'T.B':dict(c,row=3,default='0'),'T.C':dict(c,row=4)}
        op=dict(kind='INSERT',target='T',writes=[[0,1,'T.A']])
        self.assertEqual(omission_checks(op,cols),dict(defaults=[3],required_without_default=[4]))

    def test_union_star(self):
        from alm_agent.layout_sql import Statement, parse_statement
        tables={k:dict(columns={'K':{}}) for k in ['A','B']}
        for table,expected in [('A',['A.K']),('B',[])]:
            tree=parse_statement(f'SELECT Q.K FROM (SELECT X.*,1 V FROM S.A X UNION ALL '
                                 f'SELECT Y.*,2 V FROM S.{table} Y) Q')
            self.assertEqual(Statement(tree,tables,'S').analyse()['inputs'],expected)
