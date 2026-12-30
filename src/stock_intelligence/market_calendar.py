"""Regular NYSE sessions. Unscheduled closures are not known in advance."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
from pandas.tseries.holiday import (
    AbstractHolidayCalendar,
    GoodFriday,
    Holiday,
    USLaborDay,
    USMartinLutherKingJr,
    USMemorialDay,
    USPresidentsDay,
    USThanksgivingDay,
    nearest_workday,
    sunday_to_monday,
)

NEW_YORK = ZoneInfo("America/New_York")
# The price job runs at 6:10 PM Chicago time, which is 7:10 PM in New York.
PRICES_EXPECTED = time(19, 10)


class _Exchange(AbstractHolidayCalendar):
    rules = [
        # The exchange does not move a Saturday New Year's Day to Friday.
        Holiday("New Year", month=1, day=1, observance=sunday_to_monday),
        USMartinLutherKingJr,
        USPresidentsDay,
        GoodFriday,
        USMemorialDay,
        Holiday("Juneteenth", month=6, day=19, observance=nearest_workday),
        Holiday("Independence Day", month=7, day=4, observance=nearest_workday),
        USLaborDay,
        USThanksgivingDay,
        Holiday("Christmas", month=12, day=25, observance=nearest_workday),
    ]


def is_session(day: date) -> bool:
    if day.weekday() > 4:
        return False
    stamp = pd.Timestamp(day)
    return bool(_Exchange().holidays(stamp, stamp).empty)


def expected_price_date(moment: datetime) -> date:
    """Latest session whose closing price should have been stored by this moment."""
    local = moment.astimezone(NEW_YORK)
    day = local.date()
    if local.time() < PRICES_EXPECTED:
        day -= timedelta(days=1)
    while not is_session(day):
        day -= timedelta(days=1)
    return day


def next_session(day: date) -> date:
    day += timedelta(days=1)
    while not is_session(day):
        day += timedelta(days=1)
    return day


def session_open(day: date) -> datetime:
    return datetime.combine(day, time(9, 30), NEW_YORK)


def session_close(day: date) -> datetime:
    """Regular close. On half days this is simply later than necessary."""
    return datetime.combine(day, time(16), NEW_YORK)
