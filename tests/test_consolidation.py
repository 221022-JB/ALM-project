import unittest
from copy import deepcopy
from datetime import date
from decimal import Decimal

from alm_agent.canonical import CashFlow, MaturityBasis
from alm_agent.consolidation import Workbench, project, resolve, search, vocabulary
from alm_agent.finance_terms import TERMS


class FinanceTerms(unittest.TestCase):
    def setUp(self):
        self.terms = vocabulary({k: {} for term in TERMS.values() for k in term[-1].split()})

    def test_concepts_and_methods(self):
        for text in ["금리 만기 갭", "Repricing-Gap", "금리재조정갭"]:
            self.assertEqual(resolve(text, self.terms), ["rate_gap"])
        self.assertEqual(resolve("유동성 갭", self.terms), ["liquidity_gap"])
        self.assertEqual(resolve("postpaid repricing", self.terms), ["postpaid"])
        self.assertEqual(resolve("modified duration", self.terms), ["modified_duration"])
        self.assertEqual(self.terms["modified_duration"]["parent"], "duration")
        self.assertEqual(resolve("ΔEVE", self.terms), ["delta_eve"])
        self.assertEqual(self.terms["delta_eve"]["related"], ["eve"])
        self.assertFalse(self.terms["nmd"]["anchors"])

    def test_composition_and_boundaries(self):
        for query, expected in [
            ("USD FX conversion", ["fx"]), ("level", []),
            ("순이자이익 대비 순이자마진", ["nii", "nim"]),
            ("Mortgage prepayment / net interest margin", ["nim", "prepayment"]),
            ("만기구간별 미사용한도 변동", ["buckets","commitment"]),
            ("연결 고유동성자산 이전한도", ["transfer"]),
            ("信用", []), ("ＥＶＥ", ["eve"]),
            ("net stable funding ratio", ["nsfr"]),
        ]:
            self.assertEqual(resolve(query, self.terms), expected)

    def test_invalid_links_cycles_collisions(self):
        with self.assertRaises(ValueError):
            vocabulary({}, TERMS)
        for parent, alias in [("x", "other"), ("", "Test")]:
            with self.assertRaises(ValueError):
                vocabulary({}, {"x": (parent, "family", "", alias, ""),
                                "y": ("", "indicator", "", "test", "")}, {})

    def test_separate_dates_no_implicit_substitution(self):
        event = date(2024, 2, 29)
        flow = CashFlow("A", event, event, "KRW", "principal", Decimal("-12"), "test")
        dates = MaturityBasis(flow, rate_date=date(2024, 3, 31))
        self.assertIsNone(dates.liquidity_date)
        self.assertEqual(dates.flow.payment_date, event)
        with self.assertRaises(ValueError):
            MaturityBasis(flow, "20240331")


class Projection(unittest.TestCase):
    def setUp(self):
        self.base = {"procedures": [{"procedure_id":"P", "business_function":"재고 평가"}]}
        self.terms = {"stock": ("", "concept", "재고 평가", "재고|inventory", "a")}
        self.records = {}
        self.model = dict(links={}, statement_contracts={}, requests={},
                          metadata={"tables":{}}, reference_usage={"sites":{}}, logic={})
        for rid, kind, fields, written in [
            ("a", "INSERT", [], "T.X"), ("b","SELECT",["T.X"],None),
            ("c","SELECT",["T.Y"],None), ("d","assignment",[], "T.X")]:
            concept, key = "concept:" + rid, "logic:" + rid
            self.records[rid] = dict(kind="rule", refs=[key], concept=concept,
                                     technical_contract={"statements":[rid]})
            self.records[concept] = dict(kind="concept", inferred=rid, aliases=[])
            self.model["links"][rid] = dict(concept=concept, logic=[key], domains=["example"],
                                             programs=["P"], tables=[])
            self.model["logic"][key] = dict(columns={}, reference=[])
            self.model["statement_contracts"][key] = [
                dict(site=rid, kind=kind, inputs=fields, writes=[[0,1,written]] if written else [])]
        self.records["c"]["dependencies"] = ["b"]

    def build(self):
        return project(self.base, self.records, self.model, [], self.terms, {})

    def test_version_rebuild_and_correction(self):
        prior = deepcopy(self.records)
        self.model["finance"] = self.build()
        self.assertEqual(self.build(), self.model["finance"])
        self.assertEqual(search("inventory", self.records, self.model)["results"]["a"][0],
                         "interpretation:stock")
        self.terms["stock"] = ("", "concept", "재고 평가", "재고|inventory", "b")
        revised = self.build()
        self.assertNotEqual(self.model["finance"], revised)
        self.assertEqual(revised["terms"]["stock"]["anchors"], ["b"])
        self.assertEqual(self.records, prior)
        self.records["c"]["dependencies"] = ["unknown"]
        with self.assertRaises(ValueError):
            self.build()

    def test_dependencies_and_column_candidates(self):
        self.model["finance"] = self.build()
        work = Workbench(self.base, self.records, self.model, [])
        self.assertEqual(work.impact("a")["column_candidates"], {"b":["T.X"]})
        self.assertEqual(work.impact("b", False)["column_candidates"], {"a":["T.X"]})
        self.assertEqual(work.impact("b")["declared"], ["c"])
        self.assertFalse(work.impact("d")["column_candidates"])

    def test_concept_does_not_prove_method_equivalence(self):
        from unittest.mock import patch
        self.model["finance"] = self.build()
        work = Workbench(self.base, self.records, self.model, [])
        def method(rid):
            keys = ("grain", "inputs", "outputs", "eligibility", "observed", "branches",
                    "nulls", "boundary", "exceptions", "tests")
            definition = dict.fromkeys(keys, "shared")
            definition["eligibility"] = rid
            return dict(interpretation={"stock": {}}, legacy={"concept": rid}, scope={},
                        specification=definition, sources={}, missing_direct_contracts=[], contracts={})
        with patch.object(work, "detail", side_effect=method):
            result = work.compare(["a", "b"])
            self.assertEqual(result["common_topics"], ["stock"])
            self.assertEqual(result["differing_fields"], ["eligibility"])
            with self.assertRaises(ValueError):
                work.compare(["a", "a"])

    def test_new_rule_and_request_must_be_linked(self):
        query = [("group","issue",{"rules":["a"]})]
        self.model["requests"] = {"group":{"issues":{"issue":{}}}}
        projection = project(self.base, self.records, self.model, query, self.terms, {})
        self.assertEqual(projection["rules"]["a"]["requests"], ["issue"])
        self.assertEqual(projection["rules"]["b"]["requests"], [])
        self.records["new"] = dict(self.records["a"])
        with self.assertRaisesRegex(ValueError, "incomplete"):
            self.build()
        self.model["links"]["new"] = dict(self.model["links"]["a"])
        self.assertIn("new", self.build()["rules"])
