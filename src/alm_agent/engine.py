"""Calculate research balance totals in each original currency."""

from dataclasses import dataclass
from datetime import date
from decimal import Context, Decimal, Inexact, InvalidOperation, Overflow, localcontext
from typing import Dict, Tuple

from .contracts import BalanceSide, BalanceSnapshot, DataKind, Granularity


@dataclass(frozen=True)
class CurrencyTotals:
    currency: str
    assets: Decimal
    liabilities: Decimal
    net: Decimal


@dataclass(frozen=True)
class BalanceSummary:
    as_of_date: date
    granularity: Granularity
    data_kind: DataKind
    source_version: str
    totals: Tuple[CurrencyTotals, ...]
    methodology_version: str = "balance-summary-research-v1"


def summarize_balances(snapshot: BalanceSnapshot) -> BalanceSummary:
    totals_by_side: Dict[Tuple[str, BalanceSide], Decimal] = {}
    zero = Decimal("0")
    with localcontext(Context(prec=38, traps=[Inexact, InvalidOperation, Overflow])):
        for balance in snapshot.balances:
            key = (balance.currency, balance.side)
            totals_by_side[key] = totals_by_side.get(key, zero) + balance.amount

        totals = []
        for currency in sorted({currency for currency, _ in totals_by_side}):
            assets = totals_by_side.get((currency, BalanceSide.ASSET), zero)
            liabilities = totals_by_side.get((currency, BalanceSide.LIABILITY), zero)
            totals.append(CurrencyTotals(currency, assets, liabilities, assets - liabilities))

    return BalanceSummary(
        as_of_date=snapshot.as_of_date,
        granularity=snapshot.granularity,
        data_kind=snapshot.data_kind,
        source_version=snapshot.source_version,
        totals=tuple(totals),
    )
