"""Source-independent contracts for point-in-time balance snapshots."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum
from typing import Protocol, Tuple


class Granularity(Enum):
    ACCOUNT = "account"
    CUSTOMER = "customer"
    CONTRACT = "contract"
    COHORT = "cohort"
    AGGREGATE = "aggregate"


class DataKind(Enum):
    ACTUAL = "actual"
    ESTIMATED = "estimated"
    FORECAST = "forecast"
    SCENARIO = "scenario"
    SYNTHETIC = "synthetic"


class BalanceSide(Enum):
    ASSET = "asset"
    LIABILITY = "liability"


@dataclass(frozen=True)
class Balance:
    currency: str
    side: BalanceSide
    amount: Decimal

    def __post_init__(self) -> None:
        if len(self.currency) != 3 or not (
            self.currency.isascii() and self.currency.isalpha() and self.currency.isupper()
        ):
            raise ValueError("currency must be a three-letter uppercase ASCII code")
        if not isinstance(self.side, BalanceSide):
            raise ValueError("side must be a BalanceSide")
        if not isinstance(self.amount, Decimal) or not self.amount.is_finite() or self.amount < 0:
            raise ValueError("amount must be a finite, nonnegative Decimal")


@dataclass(frozen=True)
class BalanceSnapshot:
    as_of_date: date
    granularity: Granularity
    data_kind: DataKind
    source_version: str
    balances: Tuple[Balance, ...]


class BalanceAdapter(Protocol):
    def load_snapshot(self, as_of_date: date) -> BalanceSnapshot:
        """Load a complete in-scope snapshot for exactly the requested date.

        Missing dates must raise LookupError. An empty snapshot means the
        source explicitly provided zero rows for that date.
        """
