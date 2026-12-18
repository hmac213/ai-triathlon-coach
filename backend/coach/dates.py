"""Small date helpers shared across the package."""

import datetime

WEEKDAYS: tuple[str, ...] = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def monday_of(day: datetime.date) -> datetime.date:
    """Returns the Monday of the week containing `day`."""
    return day - datetime.timedelta(days=day.weekday())


def add_days(day: datetime.date, days: int) -> datetime.date:
    """Returns `day` moved by `days` days."""
    return day + datetime.timedelta(days=days)


def daterange(start: datetime.date, end: datetime.date) -> list[datetime.date]:
    """Returns every date from `start` to `end`, inclusive."""
    count = (end - start).days + 1
    return [add_days(start, i) for i in range(max(count, 0))]


def week_dates(monday: datetime.date) -> list[datetime.date]:
    """Returns the seven dates of the week starting at `monday`."""
    return [add_days(monday, i) for i in range(7)]


def weekday_name(day: datetime.date) -> str:
    """Returns the three-letter lowercase weekday name of `day`."""
    return WEEKDAYS[day.weekday()]


def mondays_between(
    start: datetime.date, end: datetime.date
) -> list[datetime.date]:
    """Returns the Mondays of every week that overlaps [start, end]."""
    out = []
    monday = monday_of(start)
    while monday <= end:
        out.append(monday)
        monday = add_days(monday, 7)
    return out
