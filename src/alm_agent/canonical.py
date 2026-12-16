"""Research contracts. Grain describes rows, DataKind describes provenance."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import FrozenSet, Optional, Tuple

from .contracts import Balance, BalanceSide, BalanceSnapshot, DataKind, Granularity


@dataclass(frozen=True)
class Context:
    as_of: date
    version: str
    grain: Granularity
    kind: DataKind
    processing: Optional[date] = None
    accounting: Optional[date] = None
    valuation: Optional[date] = None
    scenario: Optional[str] = None
    scenario_date: Optional[date] = None
    reporting_period: Optional[str] = None

    def __post_init__(self):
        if not self.version or not isinstance(self.as_of, date):
            raise ValueError("missing snapshot identity")
        if not isinstance(self.kind, DataKind) or not isinstance(self.grain, Granularity):
            raise ValueError("unknown provenance or grain")
        if self.kind == DataKind.SCENARIO and not self.scenario:
            raise ValueError("scenario ID required")
        if self.kind == DataKind.ACTUAL and (self.scenario or self.scenario_date):
            raise ValueError("actual snapshot cannot carry scenario assumptions")


@dataclass(frozen=True)
class Contract:
    key: str
    product: str
    effective: date
    maturity: Optional[date]
    rate_type: Optional[str]


@dataclass(frozen=True)
class Position:
    key: str
    balance: Balance
    next_repricing: Optional[date] = None
    contract_key: Optional[str] = None


@dataclass(frozen=True)
class CashFlow:
    position_key: str
    event_date: date
    payment_date: date
    currency: str
    component: str
    signed_amount: Decimal  # positive inflow, negative outflow, currency units
    basis: str

    def __post_init__(self):
        if not isinstance(self.signed_amount, Decimal) or not self.signed_amount.is_finite():
            raise ValueError("finite decimal required")
        Balance(self.currency, BalanceSide.ASSET, self.signed_amount.copy_abs())
        if self.component not in {"principal", "interest"} or not self.basis:
            raise ValueError("component and methodology required")


@dataclass(frozen=True)
class Portfolio:
    context: Context
    positions: Tuple[Position, ...]

    def snapshot(self) -> BalanceSnapshot:
        keys = {p.key for p in self.positions}
        if "" in keys or len(keys) != len(self.positions):
            raise ValueError("position key must be unique in this scope")
        c = self.context
        return BalanceSnapshot(c.as_of, c.grain, c.kind, c.version,
                               tuple(p.balance for p in self.positions))


@dataclass(frozen=True)
class Requirement:
    grains: FrozenSet[Granularity]
    fields: FrozenSet[str]

    def check(self, grain: Granularity, available: FrozenSet[str]) -> None:
        if grain not in self.grains or self.fields - available:
            raise ValueError("insufficient grain or preserved fields")


# Necessary inputs only. No claim of statistical sufficiency across portfolios.
REQUIREMENTS = {
    "balance": Requirement(frozenset(Granularity), frozenset({"currency", "side", "amount"})),
    "cash_flow_schedule": Requirement(
        frozenset({Granularity.CONTRACT, Granularity.ACCOUNT}),
        frozenset({"schedule", "principal", "maturity", "rate_terms", "calendar"})),
    "customer_cap": Requirement(frozenset({Granularity.CUSTOMER}),
                                frozenset({"eligible_total", "customer_key", "limit"})),
    "weighted_rate": Requirement(frozenset(Granularity),
                                 frozenset({"rate_times_balance_sum", "balance_sum",
                                            "currency", "rate_basis"})),
}


@dataclass(frozen=True)
class PositionMapping:
    """Approved field binding scoped to one source, grain, period and unit convention."""
    table: str
    keys: Tuple[str, ...]
    currency: str
    amount: str
    side: str
    side_codes: Tuple[Tuple[str, BalanceSide], ...]
    period: str
    version: str
    grain: Granularity

    def adapt(self, context: Context, rows) -> Portfolio:
        import json
        if context.version != self.version or context.grain != self.grain or not self.keys:
            raise ValueError("wrong contract scope")
        sides = dict(self.side_codes)
        if len(sides) != len(self.side_codes):
            raise ValueError("ambiguous side")
        positions = []
        for row in rows:
            if row[self.period] != context.as_of.strftime('%Y%m%d'):
                raise ValueError("as-of mismatch, require explicit daily date")
            key = [row[k] for k in self.keys]
            if not all(isinstance(s, str) and s for s in key):
                raise ValueError("incomplete position key")
            raw = row[self.amount]
            if not isinstance(raw, (Decimal, str)) or row[self.side] not in sides:
                raise ValueError("amount or side requires review")
            balance = Balance(row[self.currency], sides[row[self.side]], Decimal(raw))
            positions.append(Position(json.dumps(key), balance))
        result = Portfolio(context, tuple(positions))
        result.snapshot()
        return result


def balance_binding(table: str, metadata: dict, exports: dict, version: str, as_of: date):
    """Research probe for declared daily-date account layouts. Never infer sign from amount."""
    from .evidence import active
    cols = metadata['tables'][table]['columns']
    keys = sorted((int(v['pk']),k) for k,v in cols.items() if v['pk'])
    fields = {}
    for concept in ('Context.as_of', 'Balance.side', 'Balance.amount', 'Balance.currency'):
        fields[concept], = [k for k,v in cols.items() if v['candidate']==concept]
    domain = cols[fields['Balance.side']]['codes']
    labels = {'자산':BalanceSide.ASSET, '부채':BalanceSide.LIABILITY}
    source = exports['codes']
    ids = metadata['domains'][domain]['rows']
    valid = active([(i,source[i-2]) for i in ids], as_of.strftime('%Y%m%d'))
    sides = tuple((source[i-2]['STND_CD_VAL'], labels[source[i-2]['STND_CD_VAL_DESC']])
                  for i in valid if source[i-2]['STND_CD_VAL_DESC'] in labels)
    if not keys or {v for _,v in sides} != set(BalanceSide):
        raise ValueError('incomplete research binding')
    return PositionMapping(table, tuple(k for _,k in keys), fields['Balance.currency'],
                           fields['Balance.amount'], fields['Balance.side'], sides,
                           fields['Context.as_of'], version, Granularity.ACCOUNT)


@dataclass(frozen=True)
class SourceField:
    """Layout-side validation before canonical conversion. No implicit rounding or defaults."""
    data_type: str
    length: Optional[int]
    scale: Optional[int]
    required: bool
    default_expression: Optional[str]

    @classmethod
    def from_layout(cls, column: dict) -> "SourceField":
        return cls(column['type'], int(column['length']) if column['length'] else None,
                   int(column['scale']) if column['scale'] is not None else None,
                   column['not_null']=='Y', column['default'])

    def check(self, value) -> None:
        from datetime import datetime
        if value is None or value == '':
            if self.required:
                raise ValueError('explicit NULL violates declared NOT NULL')
            return
        if self.data_type == 'VARCHAR':
            if not isinstance(value, str) or (self.length is not None and len(value)>self.length):
                raise ValueError('character type or length mismatch')
        elif self.data_type == 'NUMBER':
            if not isinstance(value, Decimal) or not value.is_finite():
                raise ValueError('finite Decimal required')
            if self.scale is None or self.length is None:
                raise ValueError('precision/scale unconfirmed')
            if value:
                digits = value.as_tuple()
                fraction = -digits.exponent - (len(digits.digits) - len(''.join(
                    map(str, digits.digits)).rstrip('0')))
                if fraction > self.scale or value.adjusted() >= self.length-self.scale:
                    raise ValueError('precision loss or overflow')
        elif self.data_type != 'TIMESTAMP' or not isinstance(value, datetime):
            raise ValueError('unknown type or timestamp mismatch')


@dataclass(frozen=True)
class MaturityBasis:
    """Independent adjusted dates for a flow. None does not imply a fallback rule."""
    flow: CashFlow
    liquidity_date: Optional[date] = None
    rate_date: Optional[date] = None

    def __post_init__(self):
        if not isinstance(self.flow, CashFlow):
            raise ValueError("flow required")
        for value in (self.liquidity_date, self.rate_date):
            if value is not None and type(value) is not date:
                raise ValueError("adjusted maturity requires a date")
