"""Statistics are rebuilt in a Celery worker, whose URL configuration is empty."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from app.models import Item, MediaTypes, Movie, Sources, Status
from app.statistics_aggregator import _aggregate_statistics_from_days
from app.statistics_refresh import _get_predefined_range_dates, _resolve_day_list


class WorkerUrlconfTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(username="worker-urls")
        now = timezone.now()
        item = Item.objects.create(
            media_id="worker-movie",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.MOVIE.value,
            library_media_type=MediaTypes.MOVIE.value,
            title="Worker Movie",
            runtime_minutes=100,
            image="https://image.tmdb.org/t/p/w500/poster.jpg",
            genres=["Drama"],
        )
        Movie.objects.create(
            user=cls.user,
            item=item,
            status=Status.COMPLETED.value,
            start_date=now - timedelta(days=2, hours=2),
            end_date=now - timedelta(days=2),
        )

    def setUp(self):
        cache.clear()

    @override_settings(ROOT_URLCONF="config.celery_urls")
    def test_highlight_links_resolve_under_the_worker_urlconf(self):
        start_date, end_date = _get_predefined_range_dates("All Time")
        data = _aggregate_statistics_from_days(
            self.user,
            _resolve_day_list(self.user, start_date, end_date),
            start_date,
            end_date,
            build_missing=True,
        )

        hrefs = {
            cover["href"] for cover in data["highlight_artwork"][MediaTypes.MOVIE.value].values()
        }
        self.assertIn("/details/manual/movie/worker-movie/worker-movie", hrefs)
