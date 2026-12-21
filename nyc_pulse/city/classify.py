"""Which look a building gets: its era and type, from NYC's own records.

Inputs come from two city datasets joined by tax lot (BBL):
  - Building Footprints: roof height (feet above the ground), year
    construction finished, and a feature code (building, garage, ...).
  - PLUTO (City Planning): building class (the lot's main use), land use,
    floors, year built (accurate to the decade) and historic district.

The result is one of the STYLES below. The map paints each style in our own
colors (static/map/city.js); these are not photographs or textures.
"""

from dataclasses import dataclass

# The order is the number stored in the tiles: only ever add at the end.
STYLES = [
    "home",        # low-rise houses: much of Queens, Staten Island, south Brooklyn
    "brownstone",  # 19th-century row houses: Park Slope, Harlem, the West Village
    "brick",       # pre-war brick apartments and walk-ups
    "castiron",    # 19th-century cast-iron and loft buildings: SoHo, Tribeca, NoHo
    "deco",        # pre-war skyscrapers in stone: the Empire State, the Chrysler
    "glass",       # modern towers: Midtown, Hudson Yards, the Financial District
    "modern",      # post-war mid-rise, newer apartment blocks
    "industrial",  # warehouses, factories, depots, the working waterfront
    "civic",       # schools, hospitals, churches, theaters, government buildings
    "small",       # garages, sheds, canopies and other small structures
    "plain",       # across the river (New Jersey, from OpenStreetMap): one quiet look
]
STYLE = {name: number for number, name in enumerate(STYLES)}

FEET = 0.3048
GARAGE, BUILDING_UNDER_CONSTRUCTION = 5110, 5100
SMALL_STRUCTURES = {1000, 1001, 1002, 1003, 1004, 1005, GARAGE}  # parking, canopies, tanks, sheds...

# Historic districts that are mostly cast-iron and loft buildings.
LOFT_DISTRICTS = ("cast iron", "soho", "tribeca", "noho", "ladies' mile", "madison square north")

# PLUTO building class letters (the first letter of BldgClass).
HOUSES = set("AB")             # one- and two-family homes
APARTMENTS = set("CDRS")       # walk-ups, elevator buildings, condos, mixed residential
CIVIC = set("IJMNPQWY")        # health, theaters, religious, asylums, assembly, recreation, education, government
INDUSTRIAL = set("EFGTUZ")     # warehouses, factories, garages, transport, utilities, misc.
OFFICES = set("O")


@dataclass
class Building:
    height_ft: float | None = None
    year: int | None = None          # footprint's construction year
    feature_code: int | None = None
    bldgclass: str | None = None     # from PLUTO
    landuse: int | None = None
    floors: float | None = None
    yearbuilt: int | None = None
    histdist: str | None = None


def height_m(building: Building) -> float:
    """Roof height in meters; a guess from the floors when it's missing."""
    if building.height_ft and building.height_ft > 0:
        return building.height_ft * FEET
    if building.floors and building.floors > 0:
        return building.floors * 3.2
    return 4.0 if building.feature_code in SMALL_STRUCTURES else 8.0


def best_year(building: Building) -> int | None:
    """PLUTO's year when it has one, else the footprint's (both are rough before 2002)."""
    for year in (building.yearbuilt, building.year):
        if year and 1600 < year < 2100:
            return year
    return None


def style_of(building: Building) -> str:
    height = height_m(building)
    year = best_year(building)
    letter = (building.bldgclass or " ")[0].upper()
    district = (building.histdist or "").lower()

    if building.feature_code in SMALL_STRUCTURES and height < 15:
        return "small"
    # Tall buildings first: a skyline reads by era more than by use.
    if height >= 60:
        return "deco" if year is not None and year < 1955 else "glass"
    if letter in OFFICES and height >= 35 and (year is None or year >= 1965):
        return "glass"
    if year is not None and year >= 1995 and height >= 30:
        return "glass"
    if letter in CIVIC or building.landuse == 8:
        return "civic"
    if letter in INDUSTRIAL or building.landuse in (6, 7, 10):
        return "industrial"
    if year is not None and year < 1925 and any(name in district for name in LOFT_DISTRICTS):
        return "castiron"
    if letter in HOUSES and (year is None or year >= 1915):
        return "home"
    if year is not None and year < 1915 and height <= 22 and letter in HOUSES | APARTMENTS:
        return "brownstone"
    if year is not None and year < 1946:
        return "brick"
    if letter in HOUSES or (height < 11 and building.landuse in (1, 2)):
        return "home"
    return "modern"
