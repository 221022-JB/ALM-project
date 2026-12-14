from dataclasses import replace
from datetime import date
from decimal import Decimal, Inexact, localcontext
from unittest import TestCase

from alm_agent.contracts import Balance, BalanceSide, DataKind, Granularity
from alm_agent.engine import CurrencyTotals, summarize_balances
from alm_agent.synthetic import SyntheticBalanceAdapter


class BalanceSummaryTests(TestCase):
    def setUp(self):
        self.adapter = SyntheticBalanceAdapter()
        self.month_end = self.adapter.load_snapshot(date(2025, 1, 31))

    def test_same_engine_for_daily_and_month_end_snapshots(self):
        daily = summarize_balances(self.adapter.load_snapshot(date(2025, 1, 30)))
        monthly = summarize_balances(self.month_end)
        self.assertEqual(daily.as_of_date, date(2025, 1, 30))
        self.assertEqual(daily.totals, (CurrencyTotals("KRW", Decimal("1100"), Decimal("800"), Decimal("300")),))
        self.assertEqual(monthly.as_of_date, date(2025, 1, 31))
        self.assertEqual(monthly.totals, (
            CurrencyTotals("KRW", Decimal("1200"), Decimal("900"), Decimal("300")),
            CurrencyTotals("USD", Decimal("10.25"), Decimal("0"), Decimal("10.25")),
        ))
        self.assertIs(monthly.data_kind, DataKind.SYNTHETIC)
        self.assertIs(monthly.granularity, Granularity.COHORT)
        self.assertEqual(monthly.source_version, self.month_end.source_version)
        self.assertEqual(monthly.methodology_version, daily.methodology_version)

    def test_missing_date_is_distinct_from_empty_snapshot(self):
        with self.assertRaises(LookupError):
            self.adapter.load_snapshot(date(2025, 2, 1))
        self.assertEqual(summarize_balances(replace(self.month_end, balances=())).totals, ())

    def test_account_and_cohort_totals_reconcile_for_additive_metric(self):
        accounts = replace(
            self.month_end,
            granularity=Granularity.ACCOUNT,
            balances=(
                Balance("KRW", BalanceSide.ASSET, Decimal("200.01")),
                Balance("KRW", BalanceSide.ASSET, Decimal("999.99")),
                *self.month_end.balances[1:],
            ),
        )
        with localcontext() as context:
            context.prec = 3
            self.assertEqual(summarize_balances(accounts).totals, summarize_balances(self.month_end).totals)

    def test_liability_only_currency_has_negative_net(self):
        snapshot = replace(self.month_end, balances=(Balance("USD", BalanceSide.LIABILITY, Decimal("0.01")),))
        self.assertEqual(summarize_balances(snapshot).totals[0].net, Decimal("-0.01"))

    def test_arithmetic_rejects_inexact_results(self):
        snapshot = replace(self.month_end, balances=(
            Balance("USD", BalanceSide.ASSET, Decimal("1E38")),
            Balance("USD", BalanceSide.ASSET, Decimal("0.01")),
        ))
        with self.assertRaises(Inexact):
            summarize_balances(snapshot)

    def test_invalid_balances_are_rejected(self):
        for value in (Decimal("NaN"), Decimal("Infinity"), Decimal("-1"), 0.1):
            with self.subTest(value=value), self.assertRaises(ValueError):
                Balance("USD", BalanceSide.ASSET, value)
        with self.assertRaises(ValueError):
            Balance("usd", BalanceSide.ASSET, Decimal("1"))
