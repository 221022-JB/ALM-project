from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import duckdb

from alm_agent.bank.individual import CASES, individual, terms, inspect, check_file
from alm_agent.bank.input_checks import boundary_cases, sequence, physical


class IndividualTests(unittest.TestCase):
    def setUp(self):
        self.day = date(2024, 2, 29)

    def test_storage(self):
        with TemporaryDirectory() as tmp:
            root = individual(Path(tmp), 100, self.day, 44)
            file = root/"contracts.parquet"
            stamp = file.stat().st_mtime_ns
            self.assertEqual(root,individual(Path(tmp),100,self.day,44))
            self.assertEqual(file.stat().st_mtime_ns,stamp)
            with duckdb.connect() as db:
                self.assertLess(check_file(db,file,100),100)
                self.assertEqual(db.sql("select count(distinct product) from individual").fetchone()[0],len(CASES))
            with file.open("ab") as f:
                f.write(b"!")
            with self.assertRaises(ValueError):
                individual(Path(tmp),100,self.day,44)

    def test_cases(self):
        cases = boundary_cases()
        self.assertEqual(len({c['id'] for c in cases}),56)
        for i in range(len(CASES)):
            row=terms(i,self.day,44)
            inspect(row)
            self.assertEqual(row["representative_count"],1)

    def test_replay(self):
        a=[terms(i,self.day,44) for i in range(300)]
        self.assertEqual(a,[terms(i,self.day,44) for i in range(300)])
        self.assertNotEqual(a,[terms(i,self.day,99) for i in range(300)])
        for x in a:
            inspect(x)

    def test_calendar(self):
        row=terms(10,self.day,42)
        self.assertEqual(row["next_reset"],date(2024,4,30))
        self.assertEqual(row["next_reset"],row["maturity"])
        inside=terms(16,self.day,42)
        self.assertLess(inside["last_interest"],inside["next_reset"])
        self.assertLess(inside["next_reset"],inside["next_interest"])
        self.assertEqual(terms(13,self.day,42)["installments"],1)

    def test_precision(self):
        col=dict(type="NUMBER",length=5,scale=2)
        physical(Decimal("999.99"),col)
        for value in [Decimal("1.001"),1000,0.01,None]:
            with self.assertRaises(ValueError):
                physical(value,col)
        physical(datetime.now(),dict(type="TIMESTAMP"))
        with self.assertRaises(ValueError):
            physical("  ",dict(type="VARCHAR",length=3))

    def test_producers(self):
        node=dict(requires=["input"],outputs={"key":"text"},key=["key"],owner="adapter",check="unique")
        graph=dict(a=node,b=dict(node,requires=["a"]))
        self.assertEqual(sequence(graph,{"input"}),["input","a","b"])
        for missing in ("b","unknown"):
            with self.assertRaises(ValueError):
                sequence(dict(graph,a=dict(node,requires=[missing])),{"input"})
