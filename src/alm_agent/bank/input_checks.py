"""Checks for producer contracts and input-only integration probes."""
from datetime import datetime
from decimal import Decimal
from graphlib import TopologicalSorter
from typing import Mapping


def sequence(graph: Mapping, sources):
    """Require grounded, acyclic producers with explicit keys and typed outputs."""
    dependencies = {}
    for name, stage in graph.items():
        refs = set(stage["requires"])
        if (not refs or not refs <= set(graph) | set(sources) or name in sources
                or not stage["owner"] or not stage["check"] or not stage["outputs"]
                or not stage["key"] or not set(stage["key"]) <= stage["outputs"].keys()):
            raise ValueError("incomplete stage " + name)
        dependencies[name] = sorted(refs)
    order = list(TopologicalSorter(dependencies).static_order())
    for name in graph:
        if not any(src in sources for src in closure(graph, name)):
            raise ValueError("missing input root")
    return order


def closure(graph, name):
    reached, todo = set(), [name]
    while todo:
        node = todo.pop()
        if node not in reached:
            reached.add(node)
            if node in graph:
                todo.extend(graph[node]["requires"])
    return reached


def physical(value, field, optional=False):
    """Round-trip representation without coercion or silent rounding."""
    if value is None:
        if not optional:
            raise ValueError("required")
        return
    kind = field["type"]
    if kind == "NUMBER":
        if not isinstance(value, (Decimal, int)) or isinstance(value, bool):
            raise ValueError("numeric")
        x = Decimal(value)
        scale, width = int(field["scale"]), int(field["length"])
        if (not x.is_finite() or abs(x) >= Decimal(10)**(width-scale)
                or x.scaleb(scale) != x.scaleb(scale).to_integral_value()):
            raise ValueError("precision")
    elif kind == "VARCHAR":
        if not isinstance(value, str) or not value.strip() or len(value.encode()) > int(field["length"]):
            raise ValueError("code")
    elif kind != "TIMESTAMP" or not isinstance(value, datetime):
        raise ValueError("type")


def boundary_cases():
    """Separate oracle-independent predicates from deliberately invalid inputs."""
    from .individual import terms, inspect
    from datetime import date
    cases = []
    for day in (date(2023,2,28),date(2024,2,29),date(2025,4,30),date(2026,1,31)):
        for i in (1, 3, 4, 6, 9, 10, 13, 14, 15, 16):
            x=terms(i,day,3202)
            inspect(x)
            cases.append(dict(id=f"{day}-{x['product']}",kind="boundary",input=x))
    for i,field,value in [(1,"native_minor",1),(1,"installments",0),(1,"next_reset",None),
            (2,"reset_months",0),(2,"day_basis",0),(3,"first_payment",None),
            (4,"scale",1),(4,"book_krw",0),(4,"rate_ppm",0),
            (5,"maturity",date(2027,1,31)),(6,"interest_months",0),
            (6,"account_id"," "),(7,"customer_id",None),(10,"fx",0),
            (13,"representative_count",2),(15,"timing","arrears")]:
        x=terms(i,date(2026,11,30),3202)
        x[field]=value
        try:
            inspect(x)
        except ValueError as err:
            cases.append(dict(id=f"{i}-{field}",kind="invalid",input=x,reason=str(err)))
        else:
            raise AssertionError(field)
    return cases
