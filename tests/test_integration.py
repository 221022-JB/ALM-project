from datetime import date
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from alm_agent.canonical import Context, PositionMapping, REQUIREMENTS, CashFlow
from alm_agent.contracts import BalanceSide, DataKind, Granularity
from alm_agent.engine import summarize_balances
from alm_agent.evidence import csv_rows, active, bound_lookup
from alm_agent.execution import execution
from alm_agent.semantic import conditions, projections
from alm_agent.integration import reassess, replay, save
from alm_agent.knowledge import digest


class Contracts(unittest.TestCase):
    def setUp(self):
        self.context = Context(date(2024,2,29), 'v1', Granularity.COHORT, DataKind.SYNTHETIC)
        self.mapping = PositionMapping('sample', ('id',), 'ccy', 'amt', 'side',
                                       (('01', BalanceSide.ASSET),), 'dt', 'v1', Granularity.COHORT)
        self.row = dict(id='001', ccy='USD', amt='1.25', side='01', dt='20240229')

    def test_projection(self):
        portfolio = self.mapping.adapt(self.context, [self.row])
        self.assertEqual(summarize_balances(portfolio.snapshot()).totals[0].net, Decimal('1.25'))

    def test_scope(self):
        for patch in [dict(side='1'),dict(dt='202402'),dict(amt=1.2),dict(amt='-3')]:
            with self.assertRaises(ValueError):
                self.mapping.adapt(self.context, [dict(self.row, **patch)])
        with self.assertRaises(ValueError):
            self.mapping.adapt(self.context, [self.row]*2)

    def test_grain(self):
        for name in ('customer_cap','cash_flow_schedule','weighted_rate'):
            with self.assertRaises(ValueError):
                REQUIREMENTS[name].check(Granularity.COHORT, frozenset({'balance_sum'}))

    def test_time(self):
        with self.assertRaises(ValueError):
            Context(date.today(),'v',Granularity.CONTRACT,DataKind.SCENARIO)
        with self.assertRaises(ValueError):
            CashFlow('a', date.today(), date.today(), 'USD', 'interest', Decimal('NaN'), 'test')


class Evidence(unittest.TestCase):
    def test_preserve(self):
        _,rows = csv_rows('A,B\r\n01," a\nb "\r\n'.encode())
        self.assertEqual(rows,[dict(A='01',B=' a\nb ')])
        with self.assertRaises(ValueError):
            csv_rows(b'a,b\n1\n')

    def test_scoped_date(self):
        rows = [(2,dict(APLY_STDD='20240101',APLY_ENDT='20240131'))]
        self.assertEqual(active(rows,'20240131'),[2])
        self.assertFalse(active(rows,'20240201'))
        self.assertEqual(list(conditions("X IN ( '01' , 'A ' )")), [('X','01'),('X','A ')])

    def test_version_guard(self):
        with TemporaryDirectory() as root:
            path = Path(root)/'sample'
            path.write_bytes(b'a\nx')
            with self.assertRaises(ValueError):
                bound_lookup(path.parent, {'inventory':{'codes':dict(file='sample',sha256='stale')}},
                             'codes', 'D')

    def test_slots(self):
        op = dict(kind='INSERT',targets=['INTO S . T ( A , B )'],
                  expressions=[[0, 'SELECT Y , NVL ( X , 0 )']])
        self.assertEqual(len(list(projections(dict(operations=[op]), {'T':{}}))),2)
        op['expressions'][0][1]='SELECT Y'
        self.assertFalse(list(projections(dict(operations=[op]), {'T':{}})))

    def test_time_is_not_dependency(self):
        rows = [dict(PROG_ID=p, JOB_CTNT='Program start', JOB_STRT_DTTM=t, JOB_END_DTTM=t,
                     JOB_BASE_DT='20260101', JOB_CD='000', PROCS_RSLT_CTNT='SUCCESS')
                for p,t in [('SP_M1','2'),('SP_M2','1')]]
        model = execution(dict(procedures=[],explicit_calls=[]),rows,
                          dict(date='20260101',calls=['SP_M1','SP_M2']))
        self.assertFalse(model['sequence_confirmed'])
        self.assertFalse(model['calls'])

    def test_request_reopens(self):
        model = dict(execution={'jobs':{}},metadata={'tables':{'T':{}}})
        req = [('Metadata-dependent/X.T','one',{'trigger':'DDL'})]
        self.assertEqual(next(iter(reassess(req,model).values()))['state'],'Partially evidenced')
        model['metadata']['tables'].clear()
        self.assertEqual(next(iter(reassess(req,model).values()))['state'],'Deferred')

    def test_history(self):
        state = ({}, {}, {}, digest('base'))
        model = dict(execution={'jobs':{}},metadata={'tables':{}},links={},requests={},
                     inventory={'source':dict(version='a')})
        with TemporaryDirectory() as temp:
            out = Path(temp)
            self.assertEqual(save(out,state,model,[])[0],1)
            self.assertEqual(save(out,state,model,[])[0],1)
            model['inventory']['source']['version']='b'
            self.assertEqual(save(out,state,model,[])[0],2)
            self.assertEqual(replay(out,state)[0],model)
            with self.assertRaises(ValueError):
                replay(out,({}, {}, {}, 'changed'))

class BindingTests(unittest.TestCase):
    def test_alias_and_clause_scope(self):
        from alm_agent.semantic import scoped_filters
        sql = "WHERE A . COM_INFO_CLSS_ID = 'X' AND B . COM_INFO_ITEM_ID1 = 'Z' " \
              "AND A . COM_INFO_ITEM_ID1 IN ( '01' , '02' )"
        meta = dict(reference={'X':dict(rows=[2,3])})
        rows = [dict(COM_INFO_CLSS_ID='X',COM_INFO_ITEM_ID1=v) for v in ['01','1']]
        hits = list(scoped_filters([dict(conditions=[['WHERE',0,sql]])],meta,rows))
        self.assertEqual(hits[0][-1],[2])
        self.assertEqual(len(hits),1)

    def test_runtime_child_can_be_external(self):
        row = dict(PROG_ID='SP_M1',JOB_CTNT='SP RUN (SP_M9)',JOB_STRT_DTTM='1',
                   JOB_END_DTTM='2',JOB_BASE_DT='20260101',JOB_CD='010',PROCS_RSLT_CTNT='SUCCESS')
        model = execution(dict(procedures=[dict(procedure_id='X.SP_M1')],explicit_calls=[]),
                          [row],dict(date='20260101',calls=['SP_M1']))
        self.assertEqual(model['calls'][0]['actions'],[[2,[]]])
        self.assertFalse(model['calls'][0]['static'])

    def test_duplicate_source_approval(self):
        from alm_agent.evidence import assess
        with TemporaryDirectory() as root:
            path = Path(root)/'input'
            path.write_bytes(b'PROG_ID\na\n')
            path.with_name('second').write_bytes(b'PROG_ID\nb\n')
            with self.assertRaisesRegex(ValueError,'multiple versions'):
                assess(Path(root),{})

    def test_exclusion_with_blank(self):
        from alm_agent.semantic import scoped_filters
        sql = "WHERE COM_INFO_CLSS_ID = 'Z' AND COM_INFO_ITEM_ID1 NOT IN ( '01', '02' )"
        rows = [dict(COM_INFO_CLSS_ID='Z',COM_INFO_ITEM_ID1=v) for v in ['01','','03']]
        meta = dict(reference={'Z':dict(rows=[2,3,4])})
        result = list(scoped_filters([dict(conditions=[['WHERE',0,sql]])],meta,rows))
        self.assertEqual(result[0][-1],[4])
