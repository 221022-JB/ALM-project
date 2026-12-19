import unittest
from datetime import date

from alm_agent.design import (boundary, capability, changed_scope, dependencies,
                              expression, month_end, overlay, restore_overlay)
from alm_agent.sheet_lineage import audit_book, ranges


class DesignAudit(unittest.TestCase):
    def test_ordered_expression(self):
        result = expression('<if test="gt"><item col="a"/><number>0</number>'
                            '<div><item row="b"/><item col="a"/></div><number>0</number></if>')
        self.assertEqual(result['unsupported'], [])
        self.assertEqual(result['refs'], [{'col':'a'}, {'row':'b'}, {'col':'a'}])

    def test_reject_markup(self):
        with self.assertRaises(ValueError):
            expression('<!DOCTYPE x><text>ok</text>')
        for text in ['<call/>', '<div/>', '<number>NaN</number>', '<item code="x"/>']:
            self.assertTrue(expression(text)['unsupported'])

    def test_cycle_and_missing(self):
        result = dependencies({'a':['b'], 'b':['a'], 'c':['a'], 'd':['x']})
        self.assertEqual(result['blocked'], ['a','b','c'])
        self.assertEqual(result['missing'], {'d':['x']})
        self.assertNotIn('c', result['cycle'])

    def test_month_end(self):
        d = month_end(2024, 1, 1)
        self.assertEqual(boundary(d, 'M','1','GT',True), '20240401')
        self.assertEqual(boundary(d, 'Y','1','LT',False), '20250227')
        self.assertEqual(boundary(d, 'Y','999','LE',False), '99991231')
        with self.assertRaises(ValueError):
            boundary(date(2024,1,1), 'D','1','LE',False)

    def test_sparse_idempotent(self):
        before = {'a':1, 'b':2}
        after = {'a':3, 'c':4}
        patch = overlay(before, after)
        updated = restore_overlay(before, patch)
        self.assertEqual(updated['b'], 2)
        self.assertEqual(overlay(updated, after), {})
        with self.assertRaises(ValueError):
            restore_overlay(updated, patch)
        patch['a']['value'] = 9
        with self.assertRaises(ValueError):
            restore_overlay(before, patch)

    def test_change_and_loss(self):
        self.assertEqual(changed_scope(['a'], {'a':['b'], 'b':['a']}), ['a','b'])
        self.assertFalse(capability(['rate'], ['rate'], ['rate'], 'group', ['group'])['eligible'])
        self.assertFalse(capability(['id'], ['id'], [], 'group', ['customer'])['eligible'])

    def test_sheet_ranges(self):
        self.assertEqual(list(ranges("""SUM('A B'!$C:$D)+A1+"Q9" """,'T')),
                         [('A B',3,4,1,1048576),('T',1,1,1,1)])

    def test_cached_error_reach(self):
        book = [dict(name='A', errors=[['B1',7]], formulas=[]),
                dict(name='B', errors=[], formulas=[['D1',"'A'!A1",0],['E1',[0,3],0],
                                                    ['F1','SUM(E1:E2)',0],['G1','INDIRECT(A1)',0]])]
        result = audit_book(book)
        self.assertEqual({tuple(x) for x,_ in result['paths']},
                         {('A',2,1),('B',5,1),('B',6,1)})
        self.assertEqual(result['uncertain'], [['B','G1']])

    def test_acyclic_reuse(self):
        graph = dependencies({'r':['c','b'], 'b':['c'], 'c':[]})
        self.assertEqual(graph['layers'], [['c'], ['b'], ['r']])
        self.assertFalse(graph['cycle'])

    def test_review_rejects_wrong_head(self):
        import gzip
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from alm_agent.design_review import Review
        with TemporaryDirectory() as output:
            p = Path(output) / 'design'
            p.mkdir()
            (p / 'revision-001.json.gz').write_bytes(gzip.compress(b'{}'))
            with self.assertRaisesRegex(ValueError, 'unknown design head'):
                Review(Path(output), 1, 'stale')

    def test_linked_issue_validation(self):
        from alm_agent.design_review import Review
        from alm_agent.knowledge import digest
        review = Review.__new__(Review)
        prior = dict(issues={'i': {}})
        review.head = {}
        review.base = dict(evidence={'g':prior}, titles={})
        review.index = dict(requests={'i':None})
        review.plans = dict(matrix={}, programs={}, logic={}, unit_logic={})
        review.rules = {}
        row = dict(group='g', state='open', before=digest({}), rules=[])
        review.resolution = dict(requests={'g':dict(original=digest(prior), issues=['i'],
                                                    state='open')}, impacts={'i':row})
        self.assertEqual(review.verify()['impacts'], 1)
        row['group'] = 'other'
        with self.assertRaisesRegex(ValueError, 'broken impact'):
            review.verify()
