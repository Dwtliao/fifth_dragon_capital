"""NYSE cash-market schedule used for SPX daily bars."""

from bisect import bisect_left, bisect_right
from datetime import date, datetime, time, timedelta

from morning_brief.event_dates import is_business_day

from .registry import MARKET_TZ, require

CALENDAR_VERSION = "nyse-2025-2028-v1"
START = date(2025, 1, 1)
END = date(2028, 12, 31)
EXTRA_CLOSURES = {date(2025, 1, 9)}
EARLY_CLOSES = {date(2025, 7, 3), date(2025, 11, 28), date(2025, 12, 24),
                date(2026, 11, 27), date(2026, 12, 24), date(2027, 11, 26),
                date(2028, 7, 3), date(2028, 11, 24)}
SESSIONS = tuple(day for offset in range((END - START).days + 1)
                 if is_business_day(day := START + timedelta(days=offset)) and day not in EXTRA_CLOSURES)
POSITIONS = {day: index for index, day in enumerate(SESSIONS)}


def check_date(day):
    require(START <= day <= END, f"{day} is outside the verified {CALENDAR_VERSION} schedule")


def on_or_after(day):
    check_date(day)
    index = bisect_left(SESSIONS, day)
    require(index < len(SESSIONS), f"No covered session on or after {day}")
    return SESSIONS[index]


def on_or_before(day):
    check_date(day)
    index = bisect_right(SESSIONS, day) - 1
    require(index >= 0, f"No covered session on or before {day}")
    return SESSIONS[index]


def shift(session, n):
    require(session in POSITIONS, f"{session} is outside the schedule or is not a session")
    index = POSITIONS[session] + n
    require(0 <= index < len(SESSIONS), f"Offset {n} from {session} leaves {CALENDAR_VERSION}")
    return SESSIONS[index]


def between(start, end):
    check_date(start)
    check_date(end)
    return SESSIONS[bisect_left(SESSIONS, start):bisect_right(SESSIONS, end)]


def completed_through(as_of, now):
    now = now.astimezone(MARKET_TZ)
    require(as_of <= now.date(), "Evaluation date cannot be in the future")
    if as_of == now.date() and as_of in POSITIONS:
        close = time(13) if as_of in EARLY_CLOSES else time(16)
        published = datetime.combine(as_of, close, MARKET_TZ) + timedelta(minutes=15)
        if now < published:
            as_of -= timedelta(days=1)
    return on_or_before(as_of)
