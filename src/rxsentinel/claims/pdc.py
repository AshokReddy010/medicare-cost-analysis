"""Proportion of days covered (PDC), as specified for the Part D Star Ratings adherence measures.

Rules implemented (2026 Star Ratings Technical Notes, measures D08-D10 and Attachment L):

- The treatment period runs from the first fill of a target drug in the year to the earliest of the end of the
  year, the end of Part D enrollment, or death.
- A day counts as covered if any target drug covers it. Fills of the same ingredient that overlap are shifted:
  the later fill starts the day after the earlier supply runs out. Overlaps between different ingredients are not
  adjusted (the days are simply covered once). A combination product counts for each target ingredient it holds.
- Inpatient and skilled nursing stays (admission through discharge date, inclusive) are removed from both the
  numerator and the denominator, and supply on hand during a stay is shifted to the days after it.
- Supply that runs past the end of the treatment period is ignored.

The day-by-day layout is sequential by nature (each fill's start depends on where the previous one ended), which
is why it lives in Python rather than SQL; everything around it (populations, exclusions, enrollment) is SQL.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta


@dataclass(frozen=True)
class Fill:
    fill_date: date
    days_supply: int
    ingredients: frozenset[str]


@dataclass(frozen=True)
class Stay:
    start: date
    end: date  # discharge date, included in the adjustment


@dataclass(frozen=True)
class Pdc:
    period_days: int  # treatment period days after removing stay days
    covered_days: int

    @property
    def value(self) -> float | None:
        return None if self.period_days == 0 else self.covered_days / self.period_days


def _days(a: date, b: date) -> Iterable[date]:
    d = a
    while d <= b:
        yield d
        d += timedelta(days=1)


def proportion_of_days_covered(start: date, end: date, fills: Iterable[Fill], stays: Iterable[Stay] = ()) -> Pdc:
    stay_days = {d for s in stays for d in _days(max(s.start, start), min(s.end, end))}
    covered: set[date] = set()
    next_free: dict[str, date] = {}

    for f in sorted(fills, key=lambda x: (x.fill_date, x.days_supply)):
        for ingredient in sorted(f.ingredients):
            day = max(f.fill_date, next_free.get(ingredient, f.fill_date))
            left = f.days_supply
            while left > 0 and day <= end:
                if day in stay_days:
                    day += timedelta(days=1)  # supply is not used up during a stay; it carries past it
                    continue
                if day >= start:
                    covered.add(day)
                left -= 1
                day += timedelta(days=1)
            # an unfinished supply at the period end still blocks later fills of the same ingredient
            next_free[ingredient] = day + timedelta(days=left)

    period = (end - start).days + 1 - len(stay_days)
    return Pdc(period_days=period, covered_days=len(covered - stay_days))
