"""Resolve recorded and inferred durations for a single tracking entry."""

from collections import defaultdict
from datetime import UTC, timedelta

RUNTIME_UNKNOWN_AIRED = 999998

# Wall-clock time between a start and an end date is only play time when it
# plausibly is one sitting. A longer span is when the user kept the item, not
# how long they spent on it: a book started Jan 1 and finished Jan 20 is not
# 480 hours of reading.
MAX_INFERRED_SESSION_HOURS = 12


def _inferred_session(start, end):
    """Return the UTC interval when it can be one session, else None."""
    if not start or not end:
        return None
    start = start.astimezone(UTC)
    end = end.astimezone(UTC)
    if end < start or end - start > timedelta(hours=MAX_INFERRED_SESSION_HOURS):
        return None
    return start, end


def has_dated_span(start, end):
    """Whether a tracked span exists, even one too long to count as play time.

    Presence gates use this instead of a minutes check: a long span still
    tracks the item on each day it covers.
    """
    return bool(start and end and end > start)


def elapsed_minutes(start, end, *, range_start=None, range_end=None):
    """Return session minutes, optionally clipped to a half-open time range.

    Convert to UTC before subtraction: subtraction in a shared local timezone
    otherwise measures wall-clock time across daylight-saving transitions.
    The session limit applies before clipping, so a long span never yields a
    day's worth of minutes.
    """
    session = _inferred_session(start, end)
    if session is None:
        return 0
    start, end = session
    if range_start is not None:
        start = max(start, range_start.astimezone(UTC))
    if range_end is not None:
        end = min(end, range_end.astimezone(UTC))
    return max(0, (end - start).total_seconds() / 60)


def play_minutes(start, end, recorded_minutes=0):
    """Prefer recorded activity to the elapsed interval."""
    if recorded_minutes and recorded_minutes > 0:
        return recorded_minutes
    return elapsed_minutes(start, end)


def elapsed_minutes_by_hour(start, end, range_start, range_end, tz):
    """Split a session by local clock hour, including offset transitions."""
    minutes = defaultdict(float)
    session = _inferred_session(start, end)
    if session is None:
        return minutes
    cursor = max(session[0], range_start.astimezone(UTC))
    end = min(session[1], range_end.astimezone(UTC))
    while cursor < end:
        local = cursor.astimezone(tz)
        remaining = timedelta(hours=1) - timedelta(
            minutes=local.minute, seconds=local.second, microseconds=local.microsecond
        )
        boundary = min(end, cursor + remaining)
        # An offset can change before the next clock-hour boundary. Locate it
        # on the UTC timeline so skipped and repeated hours receive real time.
        if (boundary - timedelta(microseconds=1)).astimezone(tz).utcoffset() != local.utcoffset():
            lo, hi = cursor, boundary
            while hi - lo > timedelta(microseconds=1):
                mid = lo + (hi - lo) / 2
                if mid.astimezone(tz).utcoffset() == local.utcoffset():
                    lo = mid
                else:
                    hi = mid
            boundary = hi
        minutes[local.hour] += (boundary - cursor).total_seconds() / 60
        cursor = boundary
    return minutes


def boardgame_recorded_minutes(runtime_minutes, plays):
    """Return a board game's known per-play runtime, excluding sentinels."""
    if runtime_minutes and 0 < runtime_minutes < RUNTIME_UNKNOWN_AIRED and plays:
        return runtime_minutes * plays
    return 0
