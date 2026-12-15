import unittest
from alm_agent.knowledge import digest, readiness
from alm_agent.convergence import apply, tasks, transition, cycle
from alm_agent.closure import advance


class ConvergenceTests(unittest.TestCase):
    def setUp(self):
        self.r = dict(kind="rule",status="Draft",logic="l",concept="c",refs=["l","c"],
                      observed="x + 1",tests=["zero"],evidence=[1])
        records = dict(r=self.r,l=dict(kind="logic",source="s",refs=["s"]),
                       s=dict(kind="source",refs=[]),c=dict(kind="concept",refs=[]))
        self.old = dict(status="Partial",rules=["r"])
        self.state = records,dict(l=self.old),{},"v1"
        self.expected = dict(head="v1",l=digest(self.old),r=digest(self.r))
        self.spec = dict(self.r, **{k:"synthetic" for k in readiness(self.r)},
                         status="Specified",source_check=[1],semantic_review="boundary reviewed")
        self.review = dict(status="Reviewed",rules=["r"],evidence=[1],reason="comparison")

    def change(self, **opts):
        args = dict(state=self.state, proposals=dict(r=self.spec),findings=dict(l=self.review),
                    expected=self.expected, reason="review")
        return advance(None,None,None,**(args|opts))

    def test_update_and_idempotency(self):
        state, delta = self.change()
        self.assertEqual(delta["revision"]["decisions"]["r"],"Updated")
        self.assertEqual(delta["metrics"]["promotions"],1)
        self.assertEqual(delta["revision"]["previous"]["r"],digest(self.r))
        self.assertEqual(self.r["status"],"Draft")
        self.assertFalse(tasks(*state[:3]))
        self.assertIsNone(self.change(state=state)[1])

    def test_conflict_stale_evidence(self):
        for opts in (dict(expected=dict(self.expected,r="bad")),dict(expected=dict(self.expected,l="bad")),
                     dict(expected=dict(self.expected,head="bad")),
                     dict(proposals=dict(r=dict(self.spec,observed="other"))),
                     dict(proposals=dict(r=dict(self.spec,evidence=[2]))),
                     dict(proposals=dict(r=dict(self.spec,semantic_review="")))):
            with self.assertRaises(ValueError):
                self.change(**opts)

    def test_reopen_and_defer(self):
        deferred = dict(self.review,status="Deferred")
        with self.assertRaises(ValueError):
            self.change(findings=dict(l=deferred))
        deferred.update(unknown="precision",material="DDL",trigger="new schema",blocks=["build"],
                        source_review=[1],impact=["r"],source_resolvable=False)
        state,_ = self.change(findings=dict(l=deferred))
        self.assertFalse(tasks(*state[:3]))
        again = dict(self.review,status="Reopened",evidence=["schema-v2"])
        reopened,_ = apply(state,{},dict(l=again),expected=dict(head=state[3],l=digest(deferred)),
                           reason="new evidence")
        self.assertEqual(tasks(*reopened[:3]),{"l":"Review"})

    def test_partial_progress(self):
        transition({"status":"Unreviewed"},dict(self.review,status="Partial"))
        transition(dict(self.old,evidence=[2]),dict(self.review,status="Partial"))
        with self.assertRaises(ValueError):
            transition(dict(self.old,evidence=[1]),dict(self.review,status="Partial"))
        transition(self.review,dict(self.review,status="Reopened",evidence=[2]))

    def test_decisions(self):
        for kind,fields in [("Confirmed",dict(confirmation="verified")),
                            ("Superseded",dict(successors=["next"],refs=["l","c","next"],
                                               replacement_reason="split"))]:
            proposals=dict(r=dict(self.spec,**fields))
            if kind=="Superseded":
                proposals["next"]=dict(self.spec,observed="second",identity="second")
            _,delta=self.change(proposals=proposals)
            self.assertEqual(delta["revision"]["decisions"]["r"],kind)

    def test_no_handler_is_not_completion(self):
        self.assertIn("no evidence",cycle(None,self.state,lambda *_:None)[1])

    def test_reactivation_deduplicates_affected_locations(self):
        from alm_agent.convergence import reactivation
        current, _ = self.change()
        requests = [("schema","a",dict(refs=["l"])),("schema","b",dict(refs=["l"]))]
        proposal = reactivation(current, requests, ["schema"], ["ddl-v2"], "precision")
        opened, change = apply(current, **proposal)
        self.assertEqual(change["metrics"]["added"],1)
        self.assertEqual(tasks(*opened[:3]), {"l":"Review"})
        reviewed,_ = apply(opened,{},dict(l=dict(self.review,evidence=[2])),
                           expected=dict(head=opened[3],l=digest(opened[1]["l"])),reason="checked")
        self.assertFalse(reactivation(reviewed,requests,["schema"],["ddl-v2"],"again")["findings"])
        with self.assertRaises(ValueError):
            reactivation(current,requests,["other"],["ddl-v2"],"unknown")

    def test_update_after_confirmation_is_not_another_confirmation(self):
        confirmed = dict(self.spec, confirmation="static")
        current,_ = self.change(proposals=dict(r=confirmed))
        args = dict(state=current,findings={},expected=dict(head=current[3],r=digest(confirmed)),
                    reason="bound")
        _,delta = apply(proposals=dict(r=dict(confirmed,tests=["null"])), **args)
        self.assertEqual(delta["revision"]["decisions"]["r"], "Updated")
        with self.assertRaises(ValueError):
            apply(proposals=dict(r=dict(confirmed,source_check=[2])), **args)

    def test_wrong_replacement_type(self):
        with self.assertRaises(ValueError):
            self.change(proposals=dict(r=dict(self.spec,successors=["l"],replacement_reason="split")))

    def test_cycle_with_real_checkpoints_and_stagnation(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from alm_agent.full import publish, read
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            gate = {"initial": True}
            publish(directory/"gate-001.json.gz",gate,True)
            publish(directory/"increment-001.json.gz",{},True)
            state = (*self.state[:3],digest(gate))
            def choose(current, work):
                updated = dict(r=self.spec) if "r" in work else {}
                findings = {} if updated else dict(l=self.review)
                return dict(proposals=updated, findings=findings,
                            expected=dict(self.expected,head=current[3]),reason="review")
            final, why = cycle(directory,state,choose,True)
            self.assertEqual(why,"empty")
            self.assertEqual(final[3],digest(read(directory/"increment-003.json.gz")))
            self.assertEqual(cycle(directory,state,lambda *_: dict(
                proposals={},findings={},expected={},reason="noop"),True)[1],"unchanged evidence")

    def test_checkpoint_projection_tamper(self):
        from alm_agent.release import check_contracts
        record = dict(self.spec, projection_map={"l":[{
            "op":0, "projection":0, "position":1, "target":"Y",
            "expression_digest":digest("NVL ( X , 0 )")}]})
        operation = dict(targets=["INTO T ( Y , Z )"],
                         expressions=[[0,"SELECT NVL ( X , 0 ) , 'a,b'"]])
        rows = dict(self.state[0],r=record,l=dict(self.state[0]["l"],operations=[operation]))
        candidate = rows, self.state[1], {}, "v2"
        self.assertEqual(check_contracts(candidate)["selected_slots"],1)
        operation["targets"][0] = "INTO T ( Z , Y )"
        with self.assertRaises(ValueError):
            check_contracts(candidate)

    def test_repeat_guard_ignores_changing_reason(self):
        from unittest.mock import patch
        import tempfile
        from pathlib import Path
        def choose(current, work):
            return dict(proposals={},findings={"l":dict(self.review,status="Partial",
                        reason=current[3])},reason=current[3],expected={"head":current[3]})
        changed = (*self.state[:3],"v2")
        with tempfile.TemporaryDirectory() as tmp, patch(
                "alm_agent.closure.advance", return_value=(changed, {"ok":True})) as store:
            _,why = cycle(Path(tmp),self.state,choose,True)
            self.assertEqual(why,"repeated proposal")
            self.assertEqual(store.call_count,1)
