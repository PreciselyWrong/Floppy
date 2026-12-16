"""Reading insights for books: what a range finished, how long, rated and grouped."""

from datetime import datetime, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from app import statistics_sync
from app.models import Book, Item, MediaTypes, Sources, Status
from app.stats_book_insights import build_book_reading_insights

YEAR_START = timezone.make_aware(datetime(2025, 1, 1, 0, 0))
YEAR_END = timezone.make_aware(datetime(2025, 12, 31, 23, 59))
PREVIOUS_YEAR_DAY = timezone.make_aware(datetime(2024, 6, 1, 12))
THIS_YEAR_DAY = timezone.make_aware(datetime(2025, 6, 1, 12))


class BookInsightsFixture(TestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(
            username="book-insights-user",
            password="secret123",
        )
        self.other_user = get_user_model().objects.create_user(
            username="book-insights-other",
            password="secret123",
        )

    def tearDown(self):
        cache.clear()

    def _book(
        self,
        key,
        *,
        status=Status.COMPLETED.value,
        pages=None,
        progress=0,
        fmt="ebook",
        score=None,
        end=THIS_YEAR_DAY,
        span_days=None,
        series=None,
        user=None,
    ):
        item = Item.objects.create(
            media_id=key,
            source=Sources.MANUAL.value,
            media_type=MediaTypes.BOOK.value,
            title=f"Title {key}",
            format=fmt,
            number_of_pages=pages,
            series_name=series,
        )
        start = end - timedelta(days=span_days) if (end and span_days) else None
        return Book.objects.create(
            item=item,
            user=user or self.user,
            status=status,
            progress=progress,
            score=Decimal(str(score)) if score is not None else None,
            start_date=start,
            end_date=end,
        )


class BookInsightsCountTests(BookInsightsFixture):
    def test_finished_counts_only_completed_books_dated_in_range(self):
        self._book("in-year", pages=320, progress=320)
        self._book("last-year", pages=200, progress=200, end=PREVIOUS_YEAR_DAY)
        self._book("reading", status=Status.IN_PROGRESS.value, pages=400)
        self._book("undated", end=None)
        self._book("other-user", user=self.other_user, pages=900)

        insights = build_book_reading_insights(self.user, YEAR_START, YEAR_END)

        self.assertEqual(insights["finished"]["count"], 1)
        self.assertEqual(insights["finished"]["pages"], 320)

    def test_previous_period_is_the_same_length_window_before_the_range(self):
        self._book("in-year", pages=320)
        self._book("last-year-a", pages=200, end=PREVIOUS_YEAR_DAY)
        self._book("last-year-b", pages=100, end=PREVIOUS_YEAR_DAY)
        self._book(
            "two-years-back",
            pages=500,
            end=timezone.make_aware(datetime(2023, 3, 1, 12)),
        )

        insights = build_book_reading_insights(self.user, YEAR_START, YEAR_END)

        self.assertEqual(insights["finished"]["previous"], 2)
        self.assertEqual(insights["finished"]["previous_pages"], 300)
        self.assertEqual(insights["finished"]["count_change"], -1)
        self.assertEqual(insights["finished"]["pages_change"], 20)

    def test_undated_completions_count_only_in_all_time_totals(self):
        self._book("undated", end=None, pages=250)
        self._book("dated", pages=320)

        ranged = build_book_reading_insights(self.user, YEAR_START, YEAR_END)
        all_time = build_book_reading_insights(self.user, None, None)

        self.assertEqual(ranged["undated_completed"], 1)
        self.assertEqual(ranged["finished"]["previous"], 0)
        self.assertEqual(all_time["finished"]["count"], 2)
        self.assertIsNone(all_time["finished"]["previous"])

    def test_currently_reading_ignores_the_range(self):
        self._book("reading-a", status=Status.IN_PROGRESS.value, end=None)
        self._book("reading-b", status=Status.IN_PROGRESS.value, end=None)

        insights = build_book_reading_insights(self.user, YEAR_START, YEAR_END)

        self.assertEqual(insights["currently_reading"], 2)

    def test_empty_library_has_no_data(self):
        insights = build_book_reading_insights(self.user, YEAR_START, YEAR_END)

        self.assertFalse(insights["has_data"])
        self.assertEqual(insights["finished"]["count"], 0)


class BookInsightsPagesTests(BookInsightsFixture):
    def test_page_buckets_split_at_300_and_500(self):
        for index, pages in enumerate((120, 299, 300, 499, 500, 900)):
            self._book(f"len-{index}", pages=pages)

        buckets = build_book_reading_insights(self.user, YEAR_START, YEAR_END)[
            "page_buckets"
        ]

        self.assertEqual(buckets["under_300"], 2)
        self.assertEqual(buckets["300_499"], 2)
        self.assertEqual(buckets["500_plus"], 2)

    def test_average_length_uses_pages_or_progress_when_pages_are_missing(self):
        self._book("pages", pages=200)
        self._book("progress-only", pages=None, progress=400)

        insights = build_book_reading_insights(self.user, YEAR_START, YEAR_END)

        self.assertEqual(insights["page_buckets"]["average"], 300)

    def test_audiobooks_stay_out_of_page_totals(self):
        self._book("ebook", pages=300, progress=300)
        self._book("audio", pages=None, progress=600, fmt="audiobook")

        insights = build_book_reading_insights(self.user, YEAR_START, YEAR_END)

        self.assertEqual(insights["finished"]["count"], 2)
        self.assertEqual(insights["finished"]["pages"], 300)
        self.assertEqual(
            insights["page_buckets"]["under_300"] + insights["page_buckets"]["300_499"],
            1,
        )


class BookInsightsRatingAndFormatTests(BookInsightsFixture):
    def test_rating_average_and_distribution_cover_every_rated_book(self):
        self._book("a", score=8)
        self._book("b", score=8)
        self._book("c", score=4.5)
        self._book("unrated")

        rating = build_book_reading_insights(self.user, YEAR_START, YEAR_END)["rating"]

        self.assertEqual(rating["rated"], 3)
        self.assertAlmostEqual(rating["average"], round((8 + 8 + 4.5) / 3, 2))
        self.assertEqual(
            rating["distribution"],
            [{"score": 4.5, "count": 1}, {"score": 8.0, "count": 2}],
        )

    def test_format_split_groups_by_stored_format(self):
        self._book("e1", fmt="ebook")
        self._book("e2", fmt="ebook")
        self._book("p1", fmt="paperback")
        self._book("a1", fmt="audiobook")
        self._book("none", fmt="")

        formats = build_book_reading_insights(self.user, YEAR_START, YEAR_END)[
            "formats"
        ]

        counts = {entry["key"]: entry["count"] for entry in formats}
        self.assertEqual(counts, {"ebook": 2, "paperback": 1, "audiobook": 1, "": 1})
        self.assertEqual(formats[0], {"key": "ebook", "label": "eBook", "count": 2})


class BookInsightsDurationAndSeriesTests(BookInsightsFixture):
    def test_reading_duration_average_longest_and_shortest(self):
        self._book("slow", span_days=30)
        self._book("fast", span_days=2)
        self._book("middle", span_days=16)
        self._book("no-start", span_days=None)

        duration = build_book_reading_insights(self.user, YEAR_START, YEAR_END)[
            "duration"
        ]

        self.assertAlmostEqual(duration["average_days"], 16)
        self.assertEqual(duration["longest"], {"title": "Title slow", "days": 30})
        self.assertEqual(duration["shortest"], {"title": "Title fast", "days": 2})

    def test_series_ranks_series_by_books_finished_and_skips_blank_names(self):
        self._book("s1", series="Dune")
        self._book("s2", series="Dune")
        self._book("s3", series="Foundation")
        self._book("s4", series="")
        self._book("s5")

        series = build_book_reading_insights(self.user, YEAR_START, YEAR_END)["series"]

        self.assertEqual(
            series, [{"name": "Dune", "count": 2}, {"name": "Foundation", "count": 1}]
        )


class BookInsightsQueryBudgetTests(BookInsightsFixture):
    def test_query_count_does_not_grow_with_the_number_of_books(self):
        def measure():
            with CaptureQueriesContext(connection) as context:
                build_book_reading_insights(self.user, YEAR_START, YEAR_END)
            return len(context.captured_queries)

        self._book("seed", pages=300, score=7, span_days=5, series="Saga", fmt="ebook")
        few = measure()
        for index in range(15):
            self._book(
                f"many-{index}",
                pages=300 + index,
                score=6,
                span_days=index + 1,
                series=f"Saga {index % 3}",
                fmt="paperback",
            )
        many = measure()

        self.assertEqual(few, many)


class BookInsightsStatisticsWiringTests(BookInsightsFixture):
    def test_aggregated_book_consumption_carries_insights(self):
        self._book("wired", pages=320, score=9, span_days=4, series="Wired")

        data = statistics_sync._aggregate_range(self.user, "All Time", 0)

        insights = data["book_consumption"]["insights"]
        self.assertEqual(insights["finished"]["count"], 1)
        self.assertEqual(insights["rating"]["average"], 9.0)
        self.assertEqual(insights["series"], [{"name": "Wired", "count": 1}])


class BookInsightsOverviewPropsTests(BookInsightsFixture):
    def _overviews(self):
        from unittest.mock import patch

        from django.urls import reverse

        self.client.force_login(self.user)
        with patch(
            "app.statistics._get_media_metadata_for_statistics"
        ) as metadata_mock:
            metadata_mock.return_value = {"runtime": "2h"}
            response = self.client.get(
                reverse("statistics")
                + "?start-date=2025-01-01&end-date=2025-12-31"
            )
        self.assertEqual(response.status_code, 200)
        return response.context["statistics_react_props"]["sections"]["overviews"]

    def test_book_overview_props_carry_the_reading_insights(self):
        self._book("in-year-a", pages=320, progress=320, score=8, span_days=4, series="Saga")
        self._book("in-year-b", pages=200, progress=200, score=6, fmt="audiobook")
        self._book("last-year", pages=100, progress=100, end=PREVIOUS_YEAR_DAY)
        self._book("reading", status=Status.IN_PROGRESS.value, pages=400)

        book = self._overviews()["book"]

        facts = {fact["key"]: fact for fact in book["facts"]}
        self.assertEqual(facts["book-finished"]["value"], "2")
        self.assertEqual(facts["book-finished"]["copy"], "vs previous period: +1")
        self.assertEqual(facts["book-pages"]["value"], "320", "audiobooks add no pages")
        self.assertEqual(facts["book-pages"]["copy"], "vs previous period: +220")
        self.assertEqual(facts["book-rating"]["value"], "7")
        self.assertEqual(facts["book-reading"]["value"], "1")
        self.assertIn("book-duration", facts)
        panels = {panel["key"]: panel for panel in book["panels"]}
        series_items = panels["book-series"]["items"]
        self.assertEqual(series_items[0]["title"], "Saga")
        self.assertEqual(series_items[0]["subtitle"], "1 book")
        self.assertIn("book-lengths", panels)
        self.assertIn("book-formats", panels)
        self.assertIn("book-ratings", panels)
        self.assertEqual(book["note"], "")

    def test_book_summary_counts_pages_read_not_hours(self):
        self._book("paged", pages=320, progress=320, span_days=4)

        self.client.force_login(self.user)
        from django.urls import reverse

        response = self.client.get(
            reverse("statistics") + "?start-date=2025-01-01&end-date=2025-12-31"
        )
        book = response.context["statistics_react_props"]["summary"]["types"]["book"]

        self.assertEqual(book["totalHours"], 0)
        self.assertEqual(book["unitTotal"], 320)
        self.assertEqual(book["unitLabel"], "pages")

    def test_undated_completions_are_noted_on_the_book_overview(self):
        self._book("dated", pages=320, span_days=2)
        self._book("undated", end=None)

        book = self._overviews()["book"]

        self.assertIn("without an end date", book["note"])

    def test_book_overview_has_no_insights_without_book_data(self):
        self._book("previous-only", pages=200, progress=200, end=PREVIOUS_YEAR_DAY)

        self.assertNotIn("book", self._overviews())
