from types import SimpleNamespace

from django.template.loader import render_to_string
from django.test import SimpleTestCase

from app.models import MediaTypes, Status
from app.quick_status import QUICK_STATUS_OPTIONS, quick_status_identity
from app.templatetags.app_tags import detail_status_menu


def _instance(status=Status.IN_PROGRESS.value, instance_id=7, item=None):
    return SimpleNamespace(
        id=instance_id,
        status=status,
        aggregated_status=None,
        item=item or SimpleNamespace(media_type="movie", source="tmdb", media_id="603", season_number=None),
    )


class QuickStatusIdentityTests(SimpleTestCase):
    """The card and the detail page share one rule for which items take a one-tap status."""

    def test_tracked_movie_writes_to_its_own_entry(self):
        quick = quick_status_identity(
            MediaTypes.MOVIE.value,
            "tmdb",
            603,
            None,
            _instance(),
        )

        self.assertEqual(
            quick["identity"],
            {
                "mediaType": "movie",
                "source": "tmdb",
                "mediaId": "603",
                "seasonNumber": None,
                "instanceId": 7,
            },
        )
        self.assertTrue(quick["tracked"])
        self.assertEqual(quick["status"], Status.IN_PROGRESS.value)

    def test_untracked_item_still_has_an_identity_for_the_card(self):
        quick = quick_status_identity(MediaTypes.BOOK.value, "openlibrary", "OL1", None, None)

        self.assertFalse(quick["tracked"])
        self.assertIsNone(quick["identity"]["instanceId"])
        self.assertEqual(quick["status"], "")

    def test_season_keeps_its_season_number(self):
        quick = quick_status_identity(MediaTypes.SEASON.value, "tmdb", "1", 2, _instance())

        self.assertEqual(quick["identity"]["seasonNumber"], 2)

    def test_manual_item_is_only_changed_once_tracked(self):
        self.assertIsNone(
            quick_status_identity(MediaTypes.BOOK.value, "manual", "m1", None, None),
        )
        self.assertIsNotNone(
            quick_status_identity(MediaTypes.BOOK.value, "manual", "m1", None, _instance()),
        )

    def test_types_with_their_own_write_semantics_have_no_one_tap_status(self):
        for media_type in (
            MediaTypes.EPISODE.value,
            MediaTypes.VIDEO.value,
            MediaTypes.MUSIC.value,
            MediaTypes.PODCAST.value,
        ):
            with self.subTest(media_type=media_type):
                self.assertIsNone(
                    quick_status_identity(media_type, "tmdb", "1", None, _instance()),
                )

    def test_missing_identity_has_no_one_tap_status(self):
        self.assertIsNone(quick_status_identity(MediaTypes.MOVIE.value, "", "1", None, None))
        self.assertIsNone(quick_status_identity(MediaTypes.MOVIE.value, "tmdb", "", None, None))


class DetailStatusMenuTagTests(SimpleTestCase):
    def test_untracked_detail_has_no_status_control(self):
        self.assertIsNone(detail_status_menu(None))

    def test_types_without_a_one_tap_status_render_no_control(self):
        item = SimpleNamespace(media_type="music", source="tmdb", media_id="1", season_number=None)

        self.assertIsNone(detail_status_menu(_instance(item=item)))

    def test_identity_comes_from_the_tracked_entry_item(self):
        item = SimpleNamespace(media_type="season", source="tmdb", media_id="2", season_number=3)

        props = detail_status_menu(_instance(item=item))

        self.assertEqual(props["identity"]["mediaId"], "2")
        self.assertEqual(props["identity"]["seasonNumber"], 3)

    def test_tracked_detail_lists_the_card_statuses_in_order(self):
        props = detail_status_menu(_instance())

        self.assertEqual(
            [option["value"] for option in props["options"]],
            list(QUICK_STATUS_OPTIONS),
        )
        self.assertEqual(props["currentLabel"], "In Progress")
        self.assertEqual(props["identity"]["instanceId"], 7)


class DetailStatusMenuTemplateTests(SimpleTestCase):
    def test_template_renders_a_menu_bound_to_the_props(self):
        media = SimpleNamespace(media_type="movie", media_id="603")

        html = render_to_string(
            "app/components/detail_status_menu.html",
            {
                "media": media,
                "media_type": "movie",
                "current_instance": _instance(),
            },
        )

        self.assertIn('x-data="detailStatusMenu(', html)
        self.assertIn('role="menuitem"', html)
        self.assertIn('aria-haspopup="menu"', html)
        self.assertIn("min-h-11", html)
        self.assertIn('type="application/json"', html)

    def test_template_renders_nothing_without_a_tracked_entry(self):
        media = SimpleNamespace(media_type="movie")

        html = render_to_string(
            "app/components/detail_status_menu.html",
            {"media": media, "media_type": "movie", "current_instance": None},
        )

        self.assertNotIn("detailStatusMenu", html)
