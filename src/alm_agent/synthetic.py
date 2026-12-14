"""Deterministic fixture adapter for the research example."""

from datetime import date
from decimal import Decimal

from .contracts import Balance, BalanceSide, BalanceSnapshot, DataKind, Granularity


class SyntheticBalanceAdapter:
    def load_snapshot(self, as_of_date: date) -> BalanceSnapshot:
        balances_by_date = {
            date(2025, 1, 30): (
                Balance("KRW", BalanceSide.ASSET, Decimal("1100")),
                Balance("KRW", BalanceSide.LIABILITY, Decimal("800")),
            ),
            date(2025, 1, 31): (
                Balance("KRW", BalanceSide.ASSET, Decimal("1200")),
                Balance("KRW", BalanceSide.LIABILITY, Decimal("900")),
                Balance("USD", BalanceSide.ASSET, Decimal("10.25")),
            ),
        }
        return BalanceSnapshot(
            as_of_date=as_of_date,
            granularity=Granularity.COHORT,
            data_kind=DataKind.SYNTHETIC,
            source_version="synthetic-balances-v1",
            balances=balances_by_date[as_of_date],
        )
