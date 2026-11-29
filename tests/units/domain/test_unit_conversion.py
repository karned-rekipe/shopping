from domain.unit_conversion import canonicalize_quantity


def test_converts_mass_and_volume_to_canonical_units():
    assert canonicalize_quantity(1.5, "kg").quantity == 1500
    assert canonicalize_quantity(2, "cl").quantity == 20
    assert canonicalize_quantity(1, "c. à soupe").quantity == 15
    assert canonicalize_quantity(1, "c. à café").quantity == 5


def test_normalizes_equivalent_count_labels_without_inventing_cross_dimension_conversion():
    pieces = canonicalize_quantity(2, "pièces")
    pinch = canonicalize_quantity(1, "pincée")
    grams = canonicalize_quantity(1, "g")

    assert (pieces.quantity, pieces.unit, pieces.dimension) == (2, "pièce", "count:piece")
    assert pinch.dimension != grams.dimension


def test_keeps_unknown_units_explicit():
    result = canonicalize_quantity(3, "  botte  ")

    assert (result.quantity, result.unit, result.dimension) == (3, "botte", None)
