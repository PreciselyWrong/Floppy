"""Statistics infer reading and play time only from single sessions.

A tracker row with a start and end date but no recorded minutes spans the days
the user kept it, not the time spent on it. Those spans must contribute no
minutes and no hour buckets, while a same-day session still counts.
"""

from collections import defaultdict
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from app import statistics_day_builder
from app.models import Book, Game, Item, MediaTypes, Sources, Status

ZONE = ZoneInfo("America/New_York")
DAYS = [date(2026, 1, 1) + timedelta(days=offset) for offset in range(21)]


def _local(day, hour, minute=0):
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=ZONE)


def _item(media_type, media_id):
    return Item.objects.get_or_create(
        media_id=media_id,
        source=Sources.MANUAL.value,
        media_type=media_type,
        defaults={"title": media_id, "image": "http://example.com/x.jpg"},
    )[0]


class InferredSessionStatisticsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(
            username="inferred-sessions", password="12345",
        )

    def _totals(self, media_type):
        minutes = 0.0
        hours = defaultdict(float)
        with timezone.override(ZONE):
            for day in DAYS:
                stats = statistics_day_builder.build_stats_for_day(
                    self.user.id, day, defer_cache_write=True,
                )
                minutes += stats["totals"]["minutes_by_type"].get(media_type, 0)
                for hour, value in stats["hour_minutes"].get(media_type, {}).items():
                    if value:
                        hours[int(hour)] += value
        return minutes, dict(hours)

    def test_book_spanning_weeks_without_recorded_time_counts_nothing(self):
        Book.objects.create(
            item=_item(MediaTypes.BOOK.value, "span-book"),
            user=self.user,
            status=Status.COMPLETED.value,
            start_date=_local(date(2026, 1, 1), 9),
            end_date=_local(date(2026, 1, 20), 18),
        )

        minutes, hours = self._totals(MediaTypes.BOOK.value)

        self.assertEqual(minutes, 0)
        self.assertEqual(hours, {})

    def test_same_day_book_session_counts_in_its_hours(self):
        Book.objects.create(
            item=_item(MediaTypes.BOOK.value, "session-book"),
            user=self.user,
            status=Status.COMPLETED.value,
            start_date=_local(date(2026, 1, 5), 20),
            end_date=_local(date(2026, 1, 5), 22),
        )

        minutes, hours = self._totals(MediaTypes.BOOK.value)

        self.assertEqual(minutes, 120)
        self.assertEqual(hours, {20: 60, 21: 60})

    def test_recorded_reading_time_is_kept_across_a_long_span(self):
        Book.objects.create(
            item=_item(MediaTypes.BOOK.value, "recorded-book"),
            user=self.user,
            status=Status.COMPLETED.value,
            reading_time=90,
            start_date=_local(date(2026, 1, 1), 9),
            end_date=_local(date(2026, 1, 20), 18),
        )

        minutes, _ = self._totals(MediaTypes.BOOK.value)

        self.assertAlmostEqual(minutes, 90)

    def test_game_spanning_weeks_without_progress_counts_nothing(self):
        Game.objects.create(
            item=_item(MediaTypes.GAME.value, "span-game"),
            user=self.user,
            status=Status.COMPLETED.value,
            start_date=_local(date(2026, 1, 1), 9),
            end_date=_local(date(2026, 1, 20), 18),
        )

        minutes, hours = self._totals(MediaTypes.GAME.value)

        self.assertEqual(minutes, 0)
        self.assertEqual(hours, {})

    def test_same_day_game_session_counts_in_its_hours(self):
        Game.objects.create(
            item=_item(MediaTypes.GAME.value, "session-game"),
            user=self.user,
            status=Status.COMPLETED.value,
            start_date=_local(date(2026, 1, 5), 20),
            end_date=_local(date(2026, 1, 5), 22),
        )

        minutes, hours = self._totals(MediaTypes.GAME.value)

        self.assertEqual(minutes, 120)
        self.assertEqual(hours, {20: 60, 21: 60})
