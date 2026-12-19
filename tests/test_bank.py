from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from alm_agent.bank.model import example, allocate
from alm_agent.bank.storage import (materialize, restore, switch, validate, identity, GRAINS,
                                    records, RECON, canonical, capabilities)
from alm_agent.bank.report import answers, report
from alm_agent.bank.validation import fixtures, choose, grouped, screen
from alm_agent.bank.benchmark import bench


class BankTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base=Path(self.tmp.name).resolve()
        self.config=example()

    def make(self,n=100):
        root=materialize(self.config,n,self.base)
        db,m=restore(root)
        self.addCleanup(db.close)
        return root,db,m

    def test_counts_and_queries(self):
        root,db,m=self.make()
        self.assertEqual(m["files"]["account"]["rows"],100)
        self.assertEqual(switch(db,self.config),100)
        q=list(answers(db).values())
        self.assertEqual(list(q[0][0].values()),[900000000,800000000,100000000])
        self.assertEqual(sum(r["잔액"] for r in q[2]),700000000)
        self.assertEqual(len(q[5]),12)
        report(db,m,self.base/"test.html")
        self.assertIn("가상은행",(self.base/"test.html").read_text())

    def test_many_accounts(self):
        self.config.update(customers=10,accounts_per_contract=3)
        root,db,m=self.make(199)
        self.assertEqual(m["files"]["clients"]["rows"],10)
        self.assertLess(m["files"]["agreements"]["rows"],100)
        self.assertFalse(any(x["after_delta"] for x in records(db,RECON)))

    def test_restart_and_replay(self):
        with self.assertRaises(InterruptedError):
            materialize(self.config,100,self.base,"account")
        root=self.base/identity(self.config,100)
        stamp=(root/"account.parquet").stat().st_mtime_ns
        with self.assertRaises(ValueError):
            restore(root)
        _,db,m=self.make()
        self.assertEqual(root,materialize(self.config,100,self.base))
        self.assertEqual((root/"account.parquet").stat().st_mtime_ns,stamp)
        other=materialize(self.config,100,self.base/"independent")
        db.read_parquet(str(other/"account.parquet")).create_view("replay")
        self.assertEqual(db.sql("select * from replay except all select * from account").fetchall(),[])
        self.config["seed"]+=1
        other=materialize(self.config,100,self.base)
        db.read_parquet(str(other/"account.parquet")).create_view("different")
        self.assertTrue(db.sql("select * from different except all select * from account").fetchall())

    def test_corrupt(self):
        root,db,_=self.make()
        db.close()
        with (root/"clients.parquet").open("ab") as f:
            f.write(b"broken")
        with self.assertRaisesRegex(ValueError,"checksum"):
            restore(root)

    def test_guards(self):
        for field,value in [("target",5000),("cycles",[0]),("terms",[]),("floating",120),
                            ("ledger","business"),("modes",["bad"]),("currency","X")]:
            c=example()
            c["pools"][0][field]=value
            with self.assertRaises((ValueError,KeyError),msg=field):
                list(allocate(c,100))
        self.config["market"]["USD"]["loaded"]="2030-01-01"
        with self.assertRaises(ValueError):
            list(allocate(self.config,100))

    def test_grain(self):
        _,db,m=self.make()
        for grain in GRAINS:
            self.assertEqual(m["quality"]["capabilities"][grain]["weighted"]["state"],
                             "Exact With Required Statistics")
        self.assertEqual(capabilities("aggregate",[])["schedule"]["state"],"Unsupported")
        self.assertEqual(capabilities("account",[])["cap"]["state"],"Insufficient Evidence")
        rows=records(db,"select currency,side,sum(balance_sum) b,sum(rate_times_balance_sum) n from aggregate group by all")
        binding=dict(currency="currency",side="side",balance_sum="b",rate_times_balance_sum="n")
        totals,caps=grouped(rows,binding,"aggregate","mock","declared anonymized")
        self.assertEqual(totals[("USD","asset","balance_sum")],110000000)
        with self.assertRaises(ValueError):
            grouped(rows+rows,binding,"aggregate","mock","synthetic")

    def test_mutations(self):
        _,db,m=self.make()
        db.sql("create temp table original as select * from account")
        db.execute("""create or replace view account as select * replace
               (0::bigint as amount,as_of as maturity,'x' as customer_id) from original""")
        self.assertTrue({"contracts","target","join","aggregate"}<=set(validate(db,100)["issues"]))

    def test_binding(self):
        row=dict(period="20240131",account_id="X",principal="1.10",side="asset",currency="USD")
        d=date(2024,1,31)
        fields={k:k for k in row}
        self.assertEqual(screen([row],fields,d,d,d,"test","synthetic"),"Valid")
        self.assertEqual(screen([dict(row,principal="0")],fields,d,d,d,"test","synthetic"),"Warning")
        with self.assertRaises(ValueError):
            canonical([row,row],d,"one")

    def test_conditions(self):
        self.assertGreaterEqual(len(fixtures()),18)
        answer=choose({1:"a"},["x","y"],{"x":[([(1,"a")],"001A")],"y":[([],"002B")]})
        self.assertEqual((answer["minimum"],answer["maximum"]),("001A","y"))

    def test_benchmark(self):
        root,_,_=self.make()
        a,b=bench(root,self.base/"bench.json")["results"]
        self.assertEqual(a["digest"],b["digest"])

    def test_supplement(self):
        from alm_agent.bank.supplement import assumptions, publish
        _,db,m=self.make()
        p=assumptions()
        dest=publish(db,m,p,self.base)
        self.assertEqual(dest,publish(db,m,p,self.base))
        p["branches"]=0
        with self.assertRaises(ValueError):
            publish(db,m,p,self.base)

    def test_schema_and_missing_reset(self):
        _,db,m=self.make()
        db.sql("create temp table original as select * from account")
        db.execute("create or replace view account as select * exclude(maturity) from original")
        self.assertIn("schema",validate(db,100)["issues"])
        db.execute("create or replace view account as select * replace(null::date as next_reset) from original")
        self.assertIn("dates_and_codes",validate(db,100)["issues"])
