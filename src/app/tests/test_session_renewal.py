"""A signed-in session slides forward with use instead of ending on a fixed date."""

from datetime import timedelta
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from users.models import SessionDurationChoices


class SessionRenewalTests(TestCase):
    """Drive real requests at chosen dates and read the stored session."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="stays-signed-in",
            password="12345",
            session_duration=SessionDurationChoices.TWO_WEEKS,
        )
        self.client.force_login(self.user)
        self.signed_in = timezone.now()

    def _visit(self, after):
        # The cached copy expires on the real clock; the stored date is under test.
        cache.clear()
        with patch("django.utils.timezone.now", return_value=self.signed_in + after):
            return self.client.get(reverse("preferences"))

    def _expiry(self):
        return Session.objects.get(session_key=self.client.session.session_key).expire_date

    def test_daily_use_keeps_the_session_alive_past_its_first_expiry(self):
        for day in range(2, 31, 2):
            self.assertEqual(self._visit(timedelta(days=day)).status_code, 200, day)

        self.assertGreater(self._expiry(), self.signed_in + timedelta(days=43))

    def test_renewal_sends_the_browser_a_cookie_with_the_full_duration(self):
        response = self._visit(timedelta(days=2))

        cookie = response.cookies[settings.SESSION_COOKIE_NAME]
        self.assertEqual(cookie["max-age"], SessionDurationChoices.TWO_WEEKS)

    def test_session_is_written_at_most_once_a_day(self):
        before = self._expiry()

        response = self._visit(timedelta(hours=20))

        self.assertNotIn(settings.SESSION_COOKIE_NAME, response.cookies)
        self.assertEqual(self._expiry(), before)

    def test_inactivity_longer_than_the_duration_still_signs_out(self):
        response = self._visit(timedelta(days=15))

        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("account_login"), response["Location"])

    def test_renewal_applies_a_duration_changed_after_sign_in(self):
        self.user.session_duration = SessionDurationChoices.THREE_MONTHS
        self.user.save(update_fields=["session_duration"])

        self._visit(timedelta(days=2))

        self.assertGreater(self._expiry(), self.signed_in + timedelta(days=91))

    def test_session_from_before_this_feature_is_renewed_on_the_next_visit(self):
        session = self.client.session
        session.pop("session_renewed_at", None)
        session.save()

        response = self._visit(timedelta(hours=1))

        self.assertIn(settings.SESSION_COOKIE_NAME, response.cookies)

    def test_anonymous_request_creates_no_session(self):
        self.client.logout()

        response = self.client.get(reverse("account_login"))

        self.assertEqual(response.status_code, 200)
        self.assertFalse(Session.objects.exists())
