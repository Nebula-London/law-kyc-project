"""Address gaps and days outside the UK.

These figures help a solicitor. They are not legal advice and do not replace
reading the current Immigration Rules. Every limit and period comes from the
route's settings, because the Home Office changes them.
"""
from dataclasses import dataclass, field
from datetime import date, timedelta

from .values import parse_date

ONE_DAY = timedelta(days=1)


def years_before(day, years):
    try:
        return day.replace(year=day.year - years)
    except ValueError:  # 29 February
        return day.replace(year=day.year - years, day=28)


@dataclass
class Gap:
    start: date
    end: date

    @property
    def days(self):
        return (self.end - self.start).days + 1


def find_gaps(rows, window_start, window_end):
    """Days in the window that no row covers. Moving out one day and in the next is continuous."""
    spans = []
    for row in rows or []:
        start = parse_date(row.get("from"))
        end = parse_date(row.get("to")) or (window_end if not row.get("to") else None)
        if start and end and end >= start:
            spans.append((start, end))
    gaps, covered_to = [], window_start - ONE_DAY
    for start, end in sorted(spans):
        if end < window_start or start > window_end:
            continue
        if start > covered_to + ONE_DAY:
            gaps.append(Gap(covered_to + ONE_DAY, start - ONE_DAY))
        covered_to = max(covered_to, end)
    if covered_to < window_end:
        gaps.append(Gap(covered_to + ONE_DAY, window_end))
    return gaps


def absent_days(row, today, count_travel_days=False):
    """The dates counted as outside the UK for one trip."""
    left = parse_date(row.get("from"))
    back = parse_date(row.get("to"))
    if not left or (row.get("to") and not back):
        return []
    still_away = back is None
    last = back or today
    first = left if count_travel_days else left + ONE_DAY
    if not count_travel_days and not still_away:
        last -= ONE_DAY
    return [first + timedelta(days=i) for i in range((last - first).days + 1)] if last >= first else []


@dataclass
class Check:
    label: str
    value: int
    limit: int

    @property
    def ok(self):
        return self.value <= self.limit


@dataclass
class AbsenceReport:
    start: date
    end: date
    total: int = 0
    worst: int = 0
    worst_start: date | None = None
    worst_end: date | None = None
    final_year: int = 0
    present_at_start: bool = True
    overlapping: list = field(default_factory=list)
    checks: list = field(default_factory=list)

    @property
    def ok(self):
        return all(c.ok for c in self.checks)


def absence_report(trips, today, *, years, rolling_limit=None, total_limit=None, final_year_limit=None,
                   count_travel_days=False):
    start = years_before(today, years) + ONE_DAY
    report = AbsenceReport(start, today)
    seen = set()
    for index, trip in enumerate(trips or [], 1):
        days = set(absent_days(trip, today, count_travel_days))
        if days & seen:
            report.overlapping.append(index)
        seen |= days
    length = (today - start).days + 1
    away = [1 if start + timedelta(days=i) in seen else 0 for i in range(length)]
    running = [0]
    for flag in away:
        running.append(running[-1] + flag)
    report.total = running[-1]
    report.present_at_start = start not in seen

    # Every 12-month window that ends on or before today.
    first_end = years_before(start, -1) - ONE_DAY
    for offset in range(max(0, (today - first_end).days) + 1):
        begin = start + timedelta(days=offset)
        finish = min(years_before(begin, -1) - ONE_DAY, today)
        count = running[(finish - start).days + 1] - running[offset]
        if count > report.worst:
            report.worst, report.worst_start, report.worst_end = count, begin, finish
    final_start = max(years_before(today, 1) + ONE_DAY, start)
    report.final_year = running[-1] - running[(final_start - start).days]

    if rolling_limit is not None:
        report.checks.append(Check("Most days away in any 12 months", report.worst, rolling_limit))
    if total_limit is not None:
        report.checks.append(Check(f"Days away in the last {years} years", report.total, total_limit))
    if final_year_limit is not None:
        report.checks.append(Check("Days away in the last 12 months", report.final_year, final_year_limit))
    return report
