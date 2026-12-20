"""PDC rules, checked against the worked examples in Attachment L of the 2026 Star Ratings Technical Notes.

Each example uses a 15-day treatment period. The fills and stays are laid out so that the PDC before and after
the inpatient-stay adjustment equals the figures published by CMS.
"""

from datetime import date

import pytest

from rxsentinel.claims.pdc import Fill, Stay, proportion_of_days_covered

START, END = date(2024, 1, 1), date(2024, 1, 15)


def d(day: int) -> date:
    return date(2024, 1, day)


def fill(day: int, supply: int, *ingredients: str) -> Fill:
    return Fill(d(day), supply, frozenset(ingredients or ("lisinopril",)))


def stay(a: int, b: int) -> Stay:
    return Stay(d(a), d(b))


def pdc(fills, stays=()):
    r = proportion_of_days_covered(START, END, fills, stays)
    return (r.covered_days, r.period_days)


@pytest.mark.parametrize(
    "name, fills, stays, before, after",
    [
        # Example 1, gap after the stay: supply held during days 5-6 moves into the gap (80% -> 92%)
        ("gap after stay", [fill(1, 8), fill(12, 4)], [stay(5, 6)], (12, 15), (12, 13)),
        # Example 2, gap before the stay, none after: nothing can shift (73% -> 69%)
        ("gap before stay", [fill(1, 3), fill(8, 8)], [stay(8, 9)], (11, 15), (9, 13)),
        # Example 3, gaps before and after (73% -> 82%)
        ("gaps both sides", [fill(1, 3), fill(6, 8)], [stay(6, 9)], (11, 15), (9, 11)),
        # Example 4, the shifted supply overlaps a later fill, which shifts too (60% -> 75%)
        ("overlap with later fill", [fill(1, 4), fill(6, 5)], [stay(2, 4)], (9, 15), (9, 12)),
    ],
)
def test_cms_worked_examples(name, fills, stays, before, after):
    assert pdc(fills) == before, name
    assert pdc(fills, stays) == after, name


def test_same_ingredient_overlap_is_shifted():
    # day 1 x10 then day 5 x10 of the same drug: the second fill starts on day 11 and covers to day 15
    assert pdc([fill(1, 10), fill(5, 10)]) == (15, 15)


def test_different_ingredients_are_not_shifted():
    # lisinopril days 1-10 and losartan days 5-14 overlap; overlap is not carried forward
    assert pdc([fill(1, 10, "lisinopril"), fill(5, 10, "losartan")]) == (14, 15)


def test_combination_product_shifts_its_target_ingredient():
    # lisinopril/hydrochlorothiazide holds lisinopril, so it is shifted behind the earlier lisinopril supply
    assert pdc([fill(1, 7, "lisinopril"), fill(5, 7, "lisinopril", "hydrochlorothiazide")]) == (14, 15)


def test_supply_past_the_period_end_is_ignored():
    assert pdc([fill(10, 90)]) == (6, 15)


def test_stay_covering_the_whole_period_leaves_no_denominator():
    r = proportion_of_days_covered(START, END, [fill(1, 30)], [Stay(d(1), d(15))])
    assert r.period_days == 0 and r.value is None
