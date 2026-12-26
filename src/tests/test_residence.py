"""Pure date arithmetic, so no database."""
from datetime import date

import pytest

from intake.residence import absence_report, absent_days, find_gaps, years_before

TODAY = date(2026, 6, 30)


def trip(left, back=""):
    return {"from": left, "to": back}


def test_only_whole_days_away_count():
    # Out on the 1st, back on the 5th: the 2nd, 3rd and 4th.
    assert len(absent_days(trip("2026-01-01", "2026-01-05"), TODAY)) == 3
    assert absent_days(trip("2026-01-01", "2026-01-01"), TODAY) == []
    assert absent_days(trip("2026-01-01", "2026-01-02"), TODAY) == []


def test_travel_days_count_when_the_route_says_so():
    assert len(absent_days(trip("2026-01-01", "2026-01-05"), TODAY, count_travel_days=True)) == 5
    assert len(absent_days(trip("2026-01-01", "2026-01-01"), TODAY, count_travel_days=True)) == 1


def test_trip_still_under_way_counts_up_to_today():
    assert len(absent_days(trip("2026-06-20"), TODAY)) == 10


def test_backwards_or_unreadable_trips_count_nothing():
    assert absent_days(trip("2026-02-01", "2026-01-01"), TODAY) == []
    assert absent_days(trip("", "2026-01-01"), TODAY) == [] and absent_days(trip("2026-01-01", "rubbish"), TODAY) == []


def test_rolling_limit_looks_across_calendar_years():
    # 100 days either side of New Year. Neither calendar year is over 180 but one 12-month window is.
    trips = [trip("2024-09-01", "2024-12-11"), trip("2025-01-10", "2025-04-21")]
    report = absence_report(trips, TODAY, years=5, rolling_limit=180)
    assert report.total == 200 and report.worst == 200 and not report.ok


def test_trips_more_than_a_year_apart_do_not_add_up():
    trips = [trip("2023-01-01", "2023-05-12"), trip("2024-06-01", "2024-10-10")]
    report = absence_report(trips, TODAY, years=5, rolling_limit=180)
    assert (report.total, report.worst, report.ok) == (260, 130, True)


def test_exactly_180_is_allowed_and_181_is_not():
    assert absence_report([trip("2025-01-01", "2025-07-01")], TODAY, years=5, rolling_limit=180).worst == 180
    assert absence_report([trip("2025-01-01", "2025-07-01")], TODAY, years=5, rolling_limit=180).ok
    assert not absence_report([trip("2025-01-01", "2025-07-02")], TODAY, years=5, rolling_limit=180).ok


def test_overlapping_trips_are_counted_once_and_reported():
    report = absence_report([trip("2026-01-01", "2026-01-11"), trip("2026-01-05", "2026-01-15")], TODAY, years=5, rolling_limit=180)
    assert report.total == 13 and report.overlapping == [2]


def test_back_to_back_trips_do_not_overlap():
    report = absence_report([trip("2026-01-01", "2026-01-10"), trip("2026-01-10", "2026-01-20")], TODAY, years=5, rolling_limit=180)
    assert report.overlapping == [] and report.total == 17


def test_citizenship_limits_and_first_day():
    trips = [trip("2021-06-01", "2021-07-20"), trip("2025-08-01", "2025-11-01")]
    report = absence_report(trips, TODAY, years=5, total_limit=450, final_year_limit=90)
    assert report.start == date(2021, 7, 1) and not report.present_at_start
    assert report.final_year == 91 and report.total == 19 + 91
    assert [c.ok for c in report.checks] == [True, False]


def test_matches_a_slow_but_obvious_count():
    from datetime import timedelta
    trips = [trip("2022-02-10", "2022-05-01"), trip("2022-12-20", "2023-03-15"), trip("2023-04-01", "2023-06-30"), trip("2026-05-01")]
    report = absence_report(trips, TODAY, years=5, rolling_limit=180)
    away = {d for t in trips for d in absent_days(t, TODAY)}
    best, day = 0, report.start
    while years_before(day, -1) - timedelta(days=1) <= TODAY:
        end = years_before(day, -1) - timedelta(days=1)
        best = max(best, sum(1 for d in away if day <= d <= end))
        day += timedelta(days=1)
    assert report.worst == best > 0


def rows(*pairs):
    return [{"from": a, "to": b} for a, b in pairs]


START, END = date(2021, 7, 1), date(2026, 6, 30)


@pytest.mark.parametrize("history, expected", [
    (rows(("2020-01-01", "")), []),
    (rows(("2020-01-01", "2023-05-04"), ("2023-05-05", "")), []),  # moved in the next day
    (rows(("2020-01-01", "2023-05-04"), ("2023-05-04", "")), []),
    (rows(("2020-01-01", "2023-05-04"), ("2023-05-06", "")), [("2023-05-05", "2023-05-05")]),
    (rows(("2022-01-01", "")), [("2021-07-01", "2021-12-31")]),
    (rows(("2020-01-01", "2026-06-01")), [("2026-06-02", "2026-06-30")]),
    (rows(("2020-01-01", "2024-01-01"), ("2021-01-01", "2022-01-01"), ("2024-01-02", "")), []),  # one inside another
    ([], [("2021-07-01", "2026-06-30")]),
    (rows(("2010-01-01", "2012-01-01")), [("2021-07-01", "2026-06-30")]),
])
def test_address_gaps(history, expected):
    assert [(g.start.isoformat(), g.end.isoformat()) for g in find_gaps(history, START, END)] == expected


def test_leap_day():
    assert years_before(date(2024, 2, 29), 5) == date(2019, 2, 28)
