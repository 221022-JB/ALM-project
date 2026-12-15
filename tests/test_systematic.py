import tempfile
from pathlib import Path
import unittest

from alm_agent.full import publish
from alm_agent.structure import inventory
from alm_agent.systematic import calls, decompose, enrich, fingerprints, lex, symbols


class GlobalTests(unittest.TestCase):
    def prepare(self, src, extra=None):
        x = inventory(src, "version")
        tokens = lex(src)
        logic = decompose(x, src, tokens, [], [])
        enrich(logic, x, tokens)
        programs = symbols(x)
        if extra:
            programs.update(symbols(inventory(extra, "other")))
        return x, logic, calls(x, tokens[0], programs)

    def test_scope_and_external(self):
        x, _, (sites, _) = self.prepare("""
        create procedure demo.a is
          procedure b(n number) is begin null; end;
        begin
          b(abs(-1));
          demo.b(2);
          ext.unknown(3);
          execute immediate 'select 1 from dual';
        end;""", "create procedure demo.b(i number) is begin null; end;")
        self.assertEqual([r["state"] for r in sites], [
            "Resolved Local", "Resolved Built-in", "Resolved Cross-source",
            "External Dependency", "Dynamic or Runtime-dependent"])
        self.assertEqual(sites[0]["target"], "DEMO.A/B")
        self.assertTrue(x["unresolved"])

    def test_unresolved_is_not_bypassed(self):
        _, _, (sites, _) = self.prepare(
            "create procedure test.a is begin test.b(1,2); b(1); unknown(3); end;",
            "create procedure test.b(i number) is begin null; end;")
        self.assertEqual([x["state"] for x in sites], ["Ambiguous","Ambiguous","Unresolved"])

    def test_no_alias_calls(self):
        _, logic, (sites, rejected) = self.prepare("""
        create procedure demo.a is begin
        -- [101] example
        insert into demo.dest t (x)
        select sum(b.x) from a,b where a.k=b.k(+) and a.z='X' group by a.x;
        end;""")
        self.assertEqual([r["name"] for r in sites], ["SUM"])
        self.assertEqual(rejected, {"insert alias": 1, "outer join": 1})
        op = next(r["operations"][0] for r in logic.values() if r["operations"])
        self.assertIn("'X'", str(op["conditions"]))
        self.assertIn("GROUP", str(op["conditions"]))

    def test_constants_and_evidence(self):
        src = "create procedure p is function f return number is begin return 1; end; begin null; end;"
        def fp(s):
            return fingerprints(inventory(s, "test"), lex(s))
        self.assertEqual(fp(src), fp("--comment\n"+src))
        self.assertNotEqual(fp(src), fp(src.replace("return 1", "return 2")))

    def test_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)/"external.json.gz"
            self.assertEqual(publish(dest, {"key": 1}, True), "New")
            self.assertEqual(publish(dest, {"key": 1}, True), "Unchanged")
            with self.assertRaises(ValueError):
                publish(dest, {"key": 2}, True)

    def test_package_member_and_signature(self):
        _, _, (sites, _) = self.prepare("""create procedure demo.test is
            x number := pkg.value;
            begin pkg.use_value(x); end;""")
        self.assertEqual({(r["name"], r["state"]) for r in sites},
                         {("PKG.VALUE","Ambiguous"), ("PKG.USE_VALUE","External Dependency")})

    def test_issue_scope_and_recheck(self):
        from alm_agent.closure import affected, implications, audit_batch
        x, logic, (sites, _) = self.prepare("""create procedure demo.a is begin
            ext.check_amount(1);
            select sum(x) into y from demo.src;
            end;""")
        part = dict(logic=logic, domains={"DEMO.A":"example"}, sources={"DEMO.A":x}, calls=sites)
        catalog = dict(programs=symbols(x))
        audit_batch(part,catalog,{})
        issues = implications(catalog,part,{}, {})
        keys = affected(issues, "External-source-dependent","EXT.CHECK_AMOUNT")
        self.assertEqual(len(keys),1)
        self.assertEqual(issues[keys[0]]["state"], "Deferred")
        self.assertEqual(issues[keys[0]]["programs"], ["DEMO.A"])
        self.assertEqual(affected(issues,"Metadata-dependent","EXT.CHECK_AMOUNT"),[])
        sites[0]["caller"] = "OTHER"
        with self.assertRaises(ValueError):
            audit_batch(part,catalog,{})

    def test_callback_data_not_executed(self):
        src = """create procedure demo.a is begin
            execute immediate 'begin demo.fake(); end;';
            end;"""
        _, _, (sites, _) = self.prepare(src)
        self.assertEqual([r["state"] for r in sites], ["Dynamic or Runtime-dependent"])

    def test_review_sequence(self):
        from alm_agent.closure import increment_paths
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = root / "increment-001.json.gz"
            second = root / "increment-002.json.gz"
            second.touch()
            with self.assertRaises(ValueError):
                increment_paths(root)
            first.touch()
            self.assertEqual(increment_paths(root), [first, second])

    def test_candidate_anchors(self):
        from alm_agent.closure import check_anchors
        current = {key: dict(token_digest="same") for key in ("old", "new")}
        row = dict(anchors=["old"], rules=["rule"], status="Partial")
        check_anchors(current, {"old": ["rule"]}, "new", row)
        with self.assertRaises(ValueError):
            check_anchors(current, {"old": ["other"]}, "new", row)
        current["new"]["token_digest"] = "different"
        with self.assertRaises(ValueError):
            check_anchors(current, {"old": ["rule"]}, "new", row)
