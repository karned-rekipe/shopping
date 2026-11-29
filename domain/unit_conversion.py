from dataclasses import dataclass
import re


@dataclass(frozen=True)
class CanonicalQuantity:
    quantity: float
    unit: str
    dimension: str | None


@dataclass(frozen=True)
class UnitDefinition:
    dimension: str
    factor_to_canonical: float
    canonical_unit: str


def _aliases(
    dimension: str,
    factor_to_canonical: float,
    canonical_unit: str,
    *names: str,
) -> dict[str, UnitDefinition]:
    definition = UnitDefinition(
        dimension=dimension,
        factor_to_canonical=factor_to_canonical,
        canonical_unit=canonical_unit,
    )
    return {name: definition for name in names}


UNIT_DEFINITIONS: dict[str, UnitDefinition] = {
    **_aliases("mass", 0.000001, "g", "µg", "μg", "ug", "microgramme", "microgrammes"),
    **_aliases("mass", 0.001, "g", "mg", "milligramme", "milligrammes"),
    **_aliases("mass", 1.0, "g", "g", "gr", "gramme", "grammes"),
    **_aliases("mass", 1000.0, "g", "kg", "kilogramme", "kilogrammes"),
    **_aliases("volume", 1.0, "ml", "ml", "millilitre", "millilitres", "cc"),
    **_aliases("volume", 10.0, "ml", "cl", "centilitre", "centilitres"),
    **_aliases("volume", 100.0, "ml", "dl", "décilitre", "décilitres", "decilitre", "decilitres"),
    **_aliases("volume", 1000.0, "ml", "l", "litre", "litres"),
    **_aliases(
        "volume",
        5.0,
        "ml",
        "c. à café",
        "c à café",
        "c. a cafe",
        "c a cafe",
        "càc",
        "cac",
        "cuillère à café",
        "cuillere a cafe",
    ),
    **_aliases(
        "volume",
        15.0,
        "ml",
        "c. à soupe",
        "c à soupe",
        "c. a soupe",
        "c a soupe",
        "càs",
        "cas",
        "cuillère à soupe",
        "cuillere a soupe",
    ),
    **_aliases("count:piece", 1.0, "pièce", "pièce", "pièces", "piece", "pieces", "unité", "unités", "unite", "unites"),
    **_aliases("count:pinch", 1.0, "pincée", "pincée", "pincées", "pincee", "pincees"),
    **_aliases("count:turn", 1.0, "tour", "tour", "tours"),
    **_aliases("count:bunch", 1.0, "bouquet", "bouquet", "bouquets"),
    **_aliases("count:slice", 1.0, "tranche", "tranche", "tranches"),
    **_aliases("count:pot", 1.0, "pot", "pot", "pots"),
    **_aliases("count:packet", 1.0, "sachet", "sachet", "sachets"),
    **_aliases("count:box", 1.0, "boîte", "boîte", "boîtes", "boite", "boites"),
}


def normalize_unit(unit: str) -> str:
    normalized = unit.strip().casefold().replace("’", "'")
    return re.sub(r"\s+", " ", normalized)


def canonicalize_quantity(quantity: float, unit: str) -> CanonicalQuantity:
    stripped_unit = unit.strip()
    definition = UNIT_DEFINITIONS.get(normalize_unit(stripped_unit))
    if definition is None:
        return CanonicalQuantity(quantity=quantity, unit=stripped_unit, dimension=None)
    return CanonicalQuantity(
        quantity=round(quantity * definition.factor_to_canonical, 9),
        unit=definition.canonical_unit,
        dimension=definition.dimension,
    )
