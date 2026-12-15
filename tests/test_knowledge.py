"""Synthetic examples only. No source archives or external services."""
from copy import deepcopy
import unittest

from alm_agent.knowledge import digest, impact, link, readiness, reconcile, revision, validate
from alm_agent.structure import inventory

SAMPLE = """create or replace procedure demo(i in number) is
    n number := 0;
    procedure nested;
    function double_it(x number) return number is
    begin return x*2; end;
    procedure nested is
        n number;
    begin
        if i > 0 then n := double_it(i);
        elsif i = 0 then n := 0;
        else n := null; end if;
    end;
begin
    -- procedure phantom is begin end;
    nested;
    for k in 1..3 loop n := n+k; end loop;
    insert into dst (v)
    select case when v is null then 0 else decode(v,1,2,v) end
    from (select v from src);
    commit;
exception when others then rollback; raise;
end;
"""


class StructureTests(unittest.TestCase):
    def setUp(self):
        self.index = inventory(SAMPLE, "test")
        self.events = self.index["structures"]

    def test_unit_scope_and_forward(self):
        self.assertEqual(set(self.index["units"]), {"DEMO", "DEMO/NESTED", "DEMO/DOUBLE_IT"})
        self.assertEqual([(e["target"], e["lines"]) for e in self.events if e["kind"] == "local_call"],
                         [("DEMO/DOUBLE_IT", [9, 9]), ("DEMO/NESTED", [15, 15])])
        self.assertEqual(sum(e["kind"] == "forward" for e in self.events), 1)
        self.assertEqual(self.index["units"]["DEMO/DOUBLE_IT"]["symbols"]["X"]["type"], "NUMBER")

    def test_shadowed_names(self):
        src = """create procedure a is
        procedure p is begin null; end;
        procedure b is procedure p is begin null; end;
        begin p; end;
        begin p; b; end;"""
        events = inventory(src, "v")["structures"]
        self.assertEqual([e["target"] for e in events if e["kind"] == "local_call"],
                         ["A/B/P", "A/P", "A/B"])

    def test_no_keyword_counts(self):
        self.assertEqual([e["lines"] for e in self.events if e["kind"] == "INSERT"], [[17, 19]])
        self.assertEqual(sum(e["kind"] == "query" for e in self.events), 2)
        self.assertEqual(sum(e["kind"] == "branch" for e in self.events), 6)
        self.assertEqual(sum(e["kind"] == "LOOP" for e in self.events), 1)
        self.assertEqual(self.index["coverage"]["comment"], 1)
        self.assertEqual(sum(self.index["coverage"].values()), len(SAMPLE.splitlines()))
        self.assertEqual(len(next(e["args"] for e in self.events if e["kind"] == "DECODE")), 4)

    def test_gaps_and_overload(self):
        code = "create procedure p is begin execute immediate 'select 1 from x'; end;"
        self.assertTrue(inventory(code, "v")["unresolved"])
        with self.assertRaises(ValueError):
            inventory(SAMPLE.replace("    procedure nested;", "    procedure nested is begin null; end;"), "v")

    def test_line_shift_and_no_candidate_limit(self):
        many = inventory("\n"+SAMPLE.replace("    nested;", "    nested;"*20), "v2")
        self.assertEqual(set(many["units"]), set(self.index["units"]))
        self.assertEqual(sum(e["kind"] == "local_call" for e in many["structures"]), 21)

    def test_line_partition(self):
        part = dict(source="DEMO", ranges=[[1, 12]], review="Reviewed")
        rest = dict(source="DEMO", ranges=[[13, 22]], review="Unresolved")
        self.assertEqual(link(self.index, {"one": part, "two": rest}),
                         {"Reviewed": 12, "Unresolved": 10})
        with self.assertRaises(ValueError):
            link(self.index, {"one": part})
        with self.assertRaises(ValueError):
            link(self.index, {"one": part, "two": rest, "three": part})


class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        self.data = dict(src=dict(kind="source", refs=[]),
                         unit=dict(kind="logic", source="src", refs=["src"]),
                         idea=dict(kind="concept", refs=[]),
                         fee=dict(kind="rule", logic="unit", concept="idea",
                                  refs=["unit", "idea"], observed="x+y", tests=["zero"],
                                  identity="scope/operation"))

    def test_delta_replay_and_stale_write(self):
        first = revision({}, self.data, "start", "initial")
        again = revision(first["changes"], deepcopy(self.data), "next", "same")
        self.assertEqual(again["changes"], {})
        revised = dict(self.data["fee"], observed="x-y")
        stale, result = reconcile(self.data, {"fee": revised})
        self.assertEqual(result["fee"], "Conflict")
        self.assertEqual(stale, self.data)
        update = revision(self.data, {"fee": revised}, "next", "source change",
                          expected={"fee": first["versions"]["fee"]})
        self.assertEqual(update["decisions"]["fee"], "Updated")
        self.assertNotEqual(update["versions"]["fee"], update["previous"]["fee"])

    def test_duplicate_impact_and_missing_reference(self):
        _, result = reconcile(self.data, {"other": self.data["fee"]})
        self.assertEqual(result["other"], "Conflict")
        self.assertEqual(impact(self.data, ["src"]), ["fee", "src", "unit"])
        self.assertIn("inputs", readiness(self.data["fee"]))
        with self.assertRaises(ValueError):
            validate(dict(self.data, fee=dict(self.data["fee"], refs=["absent"])))

    def test_confirm_and_removed_candidate(self):
        old = self.data["fee"]
        merged, result = reconcile(self.data, {"fee": dict(old, confirmation="signed")},
                                   expected={"fee": digest(old)}, scope=["idea"])
        self.assertEqual(result, {"fee": "Confirmed", "idea": "Removed Candidate"})
        self.assertIn("idea", merged)

    def test_alias_and_renamed_rule_are_candidates(self):
        data = dict(self.data, idea=dict(self.data["idea"], aliases=["Daily cost"]))
        other = dict(kind="concept", refs=[], inferred="daily COST")
        _, result = reconcile(data, {"new": other, "copy": dict(data["fee"], identity="renamed")})
        self.assertEqual(result, {"new": "Conflict", "copy": "Conflict"})

    def test_supersession_requires_valid_target(self):
        old = self.data["fee"]
        expected = {"fee": digest(old)}
        successor = dict(old, identity="new", observed="x+y+z")
        update = dict(old, refs=old["refs"]+["new"], successors=["new"])
        with self.assertRaises(ValueError):
            reconcile(self.data, {"fee": update}, expected=expected)
        _, result = reconcile(self.data, {"fee": update, "new": successor}, expected=expected)
        self.assertEqual(result["fee"], "Superseded")

    def test_restore_checks_previous_revision_and_payload(self):
        from alm_agent.knowledge import restore
        baseline = {"rules": [{"id": "fee", "description": "previous"}]}
        old = {"fee": dict(kind="baseline", refs=[], v2=digest(baseline["rules"][0]))}
        data = deepcopy(self.data)
        data["fee"]["previous_rule"] = old["fee"]["v2"]
        index = inventory("create procedure src is begin null; end;", "v")
        data["SRC"] = data.pop("src")
        data["unit"].update(source="SRC", refs=["SRC"], ranges=[[1, 1]], review="Reviewed")
        index["line_review"] = link(index, {"unit": data["unit"]})
        data["SRC"]["index"] = index
        delta = revision(old, data, digest(baseline), "extension", expected={"fee": digest(old["fee"])})
        self.assertEqual(restore(baseline, delta), data)
        with self.assertRaises(ValueError):
            restore({"rules": []}, delta)
        delta["changes"]["fee"]["observed"] = "changed without revision"
        with self.assertRaises(ValueError):
            restore(baseline, delta)
