"""What a tree on the map looks like: its size, shape and shade of green.

Real trees come from NYC Parks' Forestry Tree Points (trunk diameter and
species); filler trees in park woods from nyc_pulse/city/canopy.py. The map
draws them as our own rounded, glossy trees (static/map/trees.js).
"""

from nyc_pulse.city.canopy import cell_hash

# Sizes 0-3 by trunk diameter at chest height, in inches.
SIZE_LIMITS = [6, 12, 24]

# Shapes: 0 round crown, 1 tall and narrow, 2 conifer cone, 3 small flowering tree.
ROUND, TALL, CONE, SMALL = 0, 1, 2, 3
CONIFERS = ("pinus", "picea", "abies", "tsuga", "juniperus", "taxus", "thuja", "cedrus",
            "chamaecyparis", "cryptomeria", "metasequoia", "taxodium", "larix", "pseudotsuga")
NARROW = ("ginkgo", "carpinus", "liquidambar", "populus", "nyssa", "zelkova", "quercus palustris")
FLOWERING = ("prunus", "malus", "pyrus", "cercis", "cornus", "magnolia", "amelanchier",
             "crataegus", "syringa", "koelreuteria", "lagerstroemia", "styrax")


def size_of(dbh_inches: float | None) -> int:
    if not dbh_inches or dbh_inches <= 0:
        return 1
    return sum(dbh_inches >= limit for limit in SIZE_LIMITS)


def kind_of(species: str | None) -> int:
    name = (species or "").lower()
    if name.startswith(CONIFERS):
        return CONE
    if name.startswith(FLOWERING):
        return SMALL
    if name.startswith(NARROW):
        return TALL
    return ROUND


def green_of(lon: float, lat: float) -> int:
    """One of three greens, fixed per place (so a tree keeps its color)."""
    return cell_hash(int(lon * 1e5), int(lat * 1e5)) % 3


def filler_look(seed: int) -> tuple[int, int, int]:
    """(size, shape, green) of a filler tree from its cell's seed: park woods are
    mostly grown trees with round crowns and some conifers."""
    size = 1 + seed % 3                     # 1, 2 or 3
    kind = CONE if (seed >> 2) % 7 == 0 else ROUND
    green = (seed >> 5) % 3
    return size, kind, green
