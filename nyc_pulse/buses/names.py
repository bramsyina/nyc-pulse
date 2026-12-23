"""Bus route names. MTA writes "B44+" for the Select Bus Service and "Q06" for the Q6."""

import re

EXPRESS = re.compile(r"^(BXM|BM|QM|SIM|X)\d")  # coaches with their own fare and few stops


def route_key(route_id: str) -> str:
    """One spelling per route, so the live feed, the timetable and the speed data agree."""
    route = route_id.strip().upper()
    return re.sub(r"^([A-Z]+)0+(?=\d)", r"\1", route)


def route_label(route: str) -> str:
    """What a rider reads on the bus: "BX12+" -> "Bx12 SBS"."""
    label = route.replace("BX", "Bx")
    return f"{label[:-1]} SBS" if label.endswith("+") else label


def is_express(route: str) -> bool:
    return bool(EXPRESS.match(route))
