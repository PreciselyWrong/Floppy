"""Tests for the Calibre-Web / Calibre-Web-Automated bidirectional sync."""

from datetime import timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from django_celery_beat.models import PeriodicTask

from app.custom_metadata import build_custom_overlay_metadata
from app.models import (
    Book,
    CollectionEntry,
    Item,
    MediaTypes,
    MetadataProviderPreference,
    Sources,
    Status,
)
from integrations.imports import calibreweb, helpers
from integrations.imports.helpers import ConnectionAuthError
from integrations.models import CalibreWebAccount, CalibreWebBookLink

FRENCH_SYNOPSIS = "Un roman de science-fiction."


def _cwa_row(
    book_id,
    *,
    title=None,
    authors="Frank Herbert",
    read_status=False,
    ratings="",
    isbn="",
    identifiers="",
    publishers="Chilton Books",
    comments="<p>Desert planet.</p>",
    **overrides,
):
    row = {
        "id": book_id,
        "title": title or f"Book {book_id}",
        "authors": authors,
        "read_status": read_status,
        "ratings": ratings,
        "isbn": isbn,
        "identifiers": identifiers,
        "publishers": publishers,
        "comments": comments,
        "has_cover": 1,
    }
    row.update(overrides)
    return row


def _response(payload=None, *, status_code=200, text="", url="https://cwa.local/"):
    response = MagicMock()
    response.status_code = status_code
    response.text = text
    response.url = url
    if payload is not None:
        response.json.return_value = payload
    else:
        response.json.side_effect = ValueError("No JSON")
    return response


class CalibreWebClientTests(TestCase):
    """Cover login, pagination, and write-back HTTP calls."""

    def test_healthcheck_logs_in_with_csrf_and_checks_listbooks(self):
        calls = []

        def fake_request(method, url, **kwargs):
            calls.append((method, url, kwargs))
            if url.endswith("/login") and method == "get":
                return _response(
                    text='<form><input type="hidden" name="csrf_token" value="tok123"></form>',
                    url="https://cwa.local/login",
                )
            if url.endswith("/login") and method == "post":
                return _response(
                    text='<meta name="csrf-token" content="tok456"><html>Home</html>',
                    url="https://cwa.local/",
                )
            if "/ajax/listbooks" in url:
                return _response({"total": 2, "rows": [_cwa_row(1)]}, url=url)
            raise AssertionError(f"Unexpected call: {method} {url}")

        with patch.object(calibreweb, "_send_session_request", side_effect=fake_request):
            client = calibreweb.CalibreWebClient("https://cwa.local", "alice", "secret")
            info = client.healthcheck()

        self.assertEqual(info["total"], 2)
        post_call = calls[1]
        self.assertEqual(post_call[0], "post")
        self.assertEqual(post_call[2]["data"]["csrf_token"], "tok123")
        self.assertEqual(post_call[2]["data"]["username"], "alice")
        self.assertEqual(post_call[2]["data"]["password"], "secret")

    def test_invalid_login_raises_connection_auth_error(self):
        def fake_request(method, url, **kwargs):
            if url.endswith("/login") and method == "get":
                return _response(text='<input name="csrf_token" value="tok">', url=url)
            if url.endswith("/login") and method == "post":
                return _response(
                    text='<form action="/login">Wrong Username or Password</form>',
                    url="https://cwa.local/login",
                )
            raise AssertionError(f"Unexpected call: {method} {url}")

        with patch.object(calibreweb, "_send_session_request", side_effect=fake_request):
            client = calibreweb.CalibreWebClient("https://cwa.local", "alice", "wrong")
            with self.assertRaises(ConnectionAuthError):
                client.healthcheck()

    def test_set_read_status_falls_back_to_toggleread_on_403(self):
        calls = []

        def fake_request(method, url, **kwargs):
            calls.append((method, url, kwargs))
            if url.endswith("/login") and method == "get":
                return _response(text='<input name="csrf_token" value="t1">', url=url)
            if url.endswith("/login") and method == "post":
                return _response(text="ok", url="https://cwa.local/")
            if url.endswith("/ajax/editbooks/read_status"):
                return _response(status_code=403, text="Forbidden", url=url)
            if url.endswith("/ajax/toggleread/42"):
                return _response(status_code=200, text="", url=url)
            raise AssertionError(f"Unexpected call: {method} {url}")

        with patch.object(calibreweb, "_send_session_request", side_effect=fake_request):
            client = calibreweb.CalibreWebClient("https://cwa.local", "alice", "secret")
            client.set_read_status(42, True, current_remote_read=False)

        self.assertTrue(any(url.endswith("/ajax/toggleread/42") for _, url, _ in calls))

    def test_set_rating_sends_half_star_scale_and_clears_when_none(self):
        payloads = []

        def fake_request(method, url, **kwargs):
            if url.endswith("/login") and method == "get":
                return _response(text='<input name="csrf_token" value="t1">', url=url)
            if url.endswith("/login") and method == "post":
                return _response(text="ok", url="https://cwa.local/")
            if url.endswith("/ajax/editbooks/rating"):
                payloads.append(kwargs.get("json"))
                return _response({"success": True}, url=url)
            raise AssertionError(f"Unexpected call: {method} {url}")

        with patch.object(calibreweb, "_send_session_request", side_effect=fake_request):
            client = calibreweb.CalibreWebClient("https://cwa.local", "alice", "secret")
            quantized = client.set_rating(42, 8.7)
            cleared = client.set_rating(42, None)

        self.assertEqual(quantized, 9)
        self.assertIsNone(cleared)
        self.assertEqual(payloads[0], {"pk": [42], "value": "4.5", "multi": "False"})
        self.assertEqual(payloads[1], {"pk": [42], "value": "", "multi": "False"})

    def test_get_kobo_progress_reads_current_bookmark(self):
        calls = []

        def fake_request(method, url, **kwargs):
            calls.append((method, url, kwargs))
            return _response(
                [{"CurrentBookmark": {"ProgressPercent": 42.6}, "StatusInfo": {"Status": "Reading"}}],
                url=url,
            )

        with patch.object(calibreweb, "_send_session_request", side_effect=fake_request):
            client = calibreweb.CalibreWebClient("https://cwa.local", "alice", "secret")
            percent, read_at = client.get_kobo_progress("tok", "uuid-1")

        self.assertEqual(percent, 43)
        self.assertIsNone(read_at)
        self.assertEqual(calls[0][1], "https://cwa.local/kobo/tok/v1/library/uuid-1/state")
        self.assertFalse(calls[0][2]["allow_redirects"])

    def test_get_kobo_progress_without_bookmark_or_with_bad_token(self):
        responses = iter([
            _response([{"CurrentBookmark": {}}]),
            _response(status_code=302),
            _response(status_code=401),
        ])
        with patch.object(calibreweb, "_send_session_request", side_effect=lambda *a, **k: next(responses)):
            client = calibreweb.CalibreWebClient("https://cwa.local", "alice", "secret")
            self.assertEqual(client.get_kobo_progress("tok", "u"), (None, None))
            self.assertEqual(client.get_kobo_progress("tok", "u"), (None, None))
            with self.assertRaises(ConnectionAuthError):
                client.get_kobo_progress("tok", "u")

    def test_kobo_token_from_input_accepts_url_or_token(self):
        self.assertEqual(
            calibreweb.kobo_token_from_input("https://cwa.local/kobo/abc123/"),
            "abc123",
        )
        self.assertEqual(calibreweb.kobo_token_from_input(" abc123 "), "abc123")
        self.assertEqual(calibreweb.kobo_token_from_input(""), "")

    def test_login_follows_302_redirect_as_get_not_post(self):
        """POST /login returning 302 Location: / must follow with GET /, not POST / (405)."""
        seen = []

        def fake_request(method, url, **kwargs):
            seen.append((method.upper(), url, kwargs.get("data")))
            if method.upper() == "GET" and url.endswith("/login"):
                resp = _response(text='<input name="csrf_token" value="t1">', url=url)
                resp.headers = {}
                return resp
            if method.upper() == "POST" and url.endswith("/login"):
                resp = _response(status_code=302, text="", url=url)
                resp.headers = {"Location": "/"}
                return resp
            if method.upper() == "POST" and url.endswith("/"):
                resp = _response(status_code=405, text="Method Not Allowed", url=url)
                resp.headers = {}
                return resp
            if method.upper() == "GET" and url.endswith("/"):
                resp = _response(status_code=200, text="<html>Home</html>", url=url)
                resp.headers = {}
                return resp
            raise AssertionError(f"Unexpected call: {method} {url}")

        client = calibreweb.CalibreWebClient("https://cwa.local", "alice", "secret")
        with (
            patch.object(calibreweb, "validate_self_hosted_url"),
            patch.object(client.session, "request", side_effect=fake_request),
            patch.object(client.session, "get", side_effect=lambda u, **kw: fake_request("GET", u, **kw)),
            patch.object(client.session, "post", side_effect=lambda u, **kw: fake_request("POST", u, **kw)),
        ):
            client.login()

        self.assertEqual([m for m, _, _ in seen], ["GET", "POST", "GET"])
        self.assertIsNone(seen[2][2])


class CalibreWebImporterTests(TestCase):
    """Cover CWA -> Floppy import and Floppy -> CWA bidirectional push."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(username="cwa-user")
        self.account = CalibreWebAccount.objects.create(
            user=self.user,
            base_url="https://cwa.local/",
            username="alice",
            api_key=helpers.encrypt("secret"),
            sync_to_calibreweb=True,
        )

    def test_imports_all_books_with_statuses_ratings_and_collection(self):
        rows = [
            _cwa_row(1, title="Dune", authors="Frank Herbert", read_status=False, ratings=""),
            _cwa_row(2, title="Hyperion", authors="Dan Simmons", read_status=True, ratings="8"),
            _cwa_row(3, title="Neuromancer", authors="William Gibson", read_status=2, ratings="9"),
        ]
        with (
            patch.object(
                calibreweb.CalibreWebClient,
                "iter_books",
                return_value=[(row, len(rows)) for row in rows],
            ),
            patch("integrations.tasks.sync_calibreweb_book.delay") as mock_push,
        ):
            counts, warnings = calibreweb.importer(None, self.user, "new")

        self.assertEqual(warnings, "")
        self.assertEqual(counts["book"], 3)
        self.assertEqual(counts["created"], 3)
        mock_push.assert_not_called()

        books = {b.item.title: b for b in Book.objects.filter(user=self.user).select_related("item")}
        self.assertEqual(books["Dune"].status, Status.PLANNING.value)
        self.assertIsNone(books["Dune"].score)
        self.assertEqual(books["Hyperion"].status, Status.COMPLETED.value)
        self.assertEqual(books["Hyperion"].score, Decimal("8.0"))
        self.assertEqual(books["Neuromancer"].status, Status.IN_PROGRESS.value)
        self.assertEqual(books["Neuromancer"].score, Decimal("9.0"))

        self.assertEqual(CollectionEntry.objects.filter(user=self.user).count(), 3)
        self.assertEqual(CalibreWebBookLink.objects.filter(user=self.user).count(), 3)

    def test_second_sync_skips_unchanged_books_and_keeps_local_edits(self):
        rows = [_cwa_row(1, title="Dune", read_status=False, ratings="")]
        with patch.object(
            calibreweb.CalibreWebClient,
            "iter_books",
            return_value=[(rows[0], 1)],
        ):
            calibreweb.importer(None, self.user, "new")

        # User edits locally (without pushing in this unit test)
        book = Book.objects.get(user=self.user)
        with patch("integrations.tasks.sync_calibreweb_book.delay"):
            book.status = Status.PAUSED.value
            book.save()

        with patch.object(
            calibreweb.CalibreWebClient,
            "iter_books",
            return_value=[(rows[0], 1)],
        ):
            counts, _ = calibreweb.importer(None, self.user, "new")

        self.assertEqual(counts.get("skipped"), 1)
        book.refresh_from_db()
        self.assertEqual(book.status, Status.PAUSED.value)

    def test_matches_provider_by_isbn_before_manual_fallback(self):
        row = _cwa_row(
            10,
            title="Dune",
            authors="Frank Herbert",
            identifiers="isbn:9780441172719",
            read_status=True,
            ratings="10",
        )
        metadata = {
            "media_id": "hc-42",
            "title": "Dune",
            "image": "https://img.example/dune.jpg",
            "details": {"isbn": ["9780441172719"], "author": ["Frank Herbert"]},
        }
        importer = calibreweb.CalibreWebImporter(self.user)
        importer.enable_provider_enrichment = True

        with (
            patch.object(importer.client, "iter_books", return_value=[(row, 1)]),
            patch.object(
                importer,
                "_provider_edition",
                return_value=(Sources.HARDCOVER.value, "hc-42", metadata),
            ),
        ):
            counts, _ = importer.import_data()

        self.assertEqual(counts["created"], 1)
        item = Item.objects.get(source=Sources.HARDCOVER.value, media_id="hc-42")
        self.assertEqual(item.title, "Dune")

    def _sync_hardcover_dune(self, row):
        importer = calibreweb.CalibreWebImporter(self.user)
        importer.enable_provider_enrichment = True
        metadata = {
            "media_id": "hc-42",
            "title": "Dune",
            "image": "https://img.example/dune.jpg",
            "details": {"isbn": ["9780441172719"], "author": ["Frank Herbert"]},
        }
        with (
            patch.object(importer.client, "iter_books", return_value=[(row, 1)]),
            patch.object(
                importer,
                "_provider_edition",
                return_value=(Sources.HARDCOVER.value, "hc-42", metadata),
            ),
        ):
            return importer.import_data()

    def _dune_row(self, comments):
        return _cwa_row(
            10,
            title="Dune",
            authors="Frank Herbert",
            identifiers="isbn:9780441172719",
            comments=comments,
            read_status=True,
            ratings="10",
        )

    def test_cwa_french_description_becomes_manual_synopsis(self):
        self._sync_hardcover_dune(self._dune_row(f"<p>{FRENCH_SYNOPSIS}</p>"))

        item = Item.objects.get(source=Sources.HARDCOVER.value, media_id="hc-42")
        preference = MetadataProviderPreference.objects.get(user=self.user, item=item)
        self.assertEqual(preference.provider, Sources.MANUAL.value)
        self.assertEqual(item.manual_metadata["synopsis"], FRENCH_SYNOPSIS)

        overlay = build_custom_overlay_metadata(
            {"synopsis": "English", "title": "Provider title"}, item
        )
        self.assertEqual(overlay["synopsis"], FRENCH_SYNOPSIS)
        self.assertEqual(overlay["title"], "Dune")

    def test_existing_non_manual_preference_is_left_untouched(self):
        self._sync_hardcover_dune(self._dune_row(""))
        item = Item.objects.get(source=Sources.HARDCOVER.value, media_id="hc-42")
        MetadataProviderPreference.objects.create(
            user=self.user, item=item, provider=Sources.HARDCOVER.value
        )

        self._sync_hardcover_dune(self._dune_row(f"<p>{FRENCH_SYNOPSIS}</p>"))

        preference = MetadataProviderPreference.objects.get(user=self.user, item=item)
        self.assertEqual(preference.provider, Sources.HARDCOVER.value)
        item.refresh_from_db()
        self.assertNotIn("synopsis", item.manual_metadata)

    def test_existing_manual_preference_fills_only_an_empty_synopsis(self):
        self._sync_hardcover_dune(self._dune_row(""))
        item = Item.objects.get(source=Sources.HARDCOVER.value, media_id="hc-42")
        MetadataProviderPreference.objects.create(
            user=self.user, item=item, provider=Sources.MANUAL.value
        )

        self._sync_hardcover_dune(self._dune_row(f"<p>{FRENCH_SYNOPSIS}</p>"))

        item.refresh_from_db()
        self.assertEqual(item.manual_metadata["synopsis"], FRENCH_SYNOPSIS)

        self._sync_hardcover_dune(self._dune_row("<p>Autre texte.</p>"))

        item.refresh_from_db()
        self.assertEqual(item.manual_metadata["synopsis"], FRENCH_SYNOPSIS)

    def test_empty_cwa_description_creates_no_preference(self):
        self._sync_hardcover_dune(self._dune_row(""))

        item = Item.objects.get(source=Sources.HARDCOVER.value, media_id="hc-42")
        self.assertFalse(MetadataProviderPreference.objects.filter(item=item).exists())
        self.assertEqual(item.manual_metadata, {})

    def test_resync_of_already_linked_book_applies_the_synopsis_fix(self):
        self._sync_hardcover_dune(self._dune_row(""))
        item = Item.objects.get(source=Sources.HARDCOVER.value, media_id="hc-42")
        self.assertFalse(MetadataProviderPreference.objects.filter(item=item).exists())

        counts, _ = self._sync_hardcover_dune(
            self._dune_row(f"<p>{FRENCH_SYNOPSIS}</p>")
        )

        self.assertEqual(counts["skipped"], 1)
        preference = MetadataProviderPreference.objects.get(user=self.user, item=item)
        self.assertEqual(preference.provider, Sources.MANUAL.value)
        item.refresh_from_db()
        self.assertEqual(item.manual_metadata["synopsis"], FRENCH_SYNOPSIS)

    def test_saving_linked_book_enqueues_and_pushes_status_and_rating_without_rounding_loop(self):
        row = _cwa_row(7, title="Hyperion", read_status=False, ratings="")
        with patch.object(
            calibreweb.CalibreWebClient,
            "iter_books",
            return_value=[(row, 1)],
        ):
            calibreweb.importer(None, self.user, "new")

        book = Book.objects.get(user=self.user)
        with patch("integrations.tasks.sync_calibreweb_book.delay") as mock_delay:
            with self.captureOnCommitCallbacks(execute=True):
                book.status = Status.COMPLETED.value
                book.score = 8.7
                book.save()

        mock_delay.assert_called_once_with(book_id=book.pk, clear_score=False)

        with (
            patch.object(calibreweb.CalibreWebClient, "set_read_status") as mock_status,
            patch.object(
                calibreweb.CalibreWebClient, "set_rating", return_value=9
            ) as mock_rating,
        ):
            calibreweb.push_book_to_calibreweb(book.pk, clear_score=False)

        mock_status.assert_called_once_with(7, True, current_remote_read=False)
        mock_rating.assert_called_once_with(7, Decimal("8.7"))

        # Next inbound sync sees quantized rating "9" from CWA and must NOT overwrite 8.7
        updated_row = _cwa_row(7, title="Hyperion", read_status=True, ratings="9")
        with patch.object(
            calibreweb.CalibreWebClient,
            "iter_books",
            return_value=[(updated_row, 1)],
        ):
            counts, _ = calibreweb.importer(None, self.user, "new")

        self.assertEqual(counts.get("skipped"), 1)
        book.refresh_from_db()
        self.assertEqual(book.score, Decimal("8.7"))

    def test_matches_existing_library_book_with_accents_last_first_author_and_isbn10_13(self):
        existing_item = Item.objects.create(
            media_id="hc-100",
            source=Sources.HARDCOVER.value,
            media_type=MediaTypes.BOOK.value,
            library_media_type=MediaTypes.BOOK.value,
            title="L'Etranger",
            authors=["Albert Camus"],
            isbn=["2070360024"],  # ISBN-10
        )
        Book.objects.create(
            user=self.user,
            item=existing_item,
            status=Status.COMPLETED.value,
        )
        # CWA has accented title, "Last, First" author, and ISBN-13 matching the ISBN-10
        row = _cwa_row(
            99,
            title="L'Étranger",
            authors="Camus, Albert",
            identifiers="isbn:9782070360024",
            read_status=True,
            ratings="9",
        )
        with patch.object(
            calibreweb.CalibreWebClient,
            "iter_books",
            return_value=[(row, 1)],
        ):
            calibreweb.importer(None, self.user, "new")

        # Must link to existing item and NOT create a duplicate Book
        self.assertEqual(Book.objects.filter(user=self.user).count(), 1)
        link = CalibreWebBookLink.objects.get(user=self.user, remote_book_id=99)
        self.assertEqual(link.item_id, existing_item.id)

    def test_does_not_falsely_merge_sequel_sharing_prefix(self):
        dune = Item.objects.create(
            media_id="hc-dune",
            source=Sources.HARDCOVER.value,
            media_type=MediaTypes.BOOK.value,
            library_media_type=MediaTypes.BOOK.value,
            title="Dune",
            authors=["Frank Herbert"],
        )
        Book.objects.create(user=self.user, item=dune, status=Status.COMPLETED.value)

        row = _cwa_row(
            101,
            title="Dune Messiah",
            authors="Herbert, Frank",
            read_status=False,
        )
        with patch.object(
            calibreweb.CalibreWebClient,
            "iter_books",
            return_value=[(row, 1)],
        ):
            calibreweb.importer(None, self.user, "new")

        self.assertEqual(Book.objects.filter(user=self.user).count(), 2)
        link = CalibreWebBookLink.objects.get(user=self.user, remote_book_id=101)
        self.assertNotEqual(link.item_id, dune.id)

    def test_matches_existing_book_when_author_is_last_comma_first_without_isbn(self):
        existing_item = Item.objects.create(
            media_id="hc-200",
            source=Sources.HARDCOVER.value,
            media_type=MediaTypes.BOOK.value,
            library_media_type=MediaTypes.BOOK.value,
            title="Les Misérables",
            authors=["Victor Hugo"],
        )
        Book.objects.create(
            user=self.user,
            item=existing_item,
            status=Status.COMPLETED.value,
        )
        row = _cwa_row(
            102,
            title="Les Miserables",
            authors="Hugo, Victor",
            read_status=True,
        )
        with patch.object(
            calibreweb.CalibreWebClient,
            "iter_books",
            return_value=[(row, 1)],
        ):
            calibreweb.importer(None, self.user, "new")

        self.assertEqual(Book.objects.filter(user=self.user).count(), 1)
        link = CalibreWebBookLink.objects.get(user=self.user, remote_book_id=102)
        self.assertEqual(link.item_id, existing_item.id)

    def _sync(self, rows):
        with (
            patch.object(
                calibreweb.CalibreWebClient,
                "iter_books",
                return_value=[(row, len(rows)) for row in rows],
            ),
            patch("integrations.tasks.sync_calibreweb_book.delay"),
        ):
            return calibreweb.importer(None, self.user, "new")

    def _library_book(self, title, *, status, authors=("James S. A. Corey",), **item_fields):
        item = Item.objects.create(
            media_id=f"manual-{title}",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.BOOK.value,
            library_media_type=MediaTypes.BOOK.value,
            title=title,
            authors=list(authors),
            **item_fields,
        )
        book = Book.objects.create(user=self.user, item=item, status=status)
        return item, book

    def test_book_read_on_first_sync_gets_no_invented_finish_date(self):
        self._sync([_cwa_row(1, title="Pandora's Star", authors="Peter F. Hamilton", read_status=True)])

        book = Book.objects.get(user=self.user)
        self.assertEqual(book.status, Status.COMPLETED.value)
        self.assertIsNone(book.end_date)

    def test_linked_book_marked_read_later_gets_finish_date(self):
        row = _cwa_row(1, title="Dune", read_status=False)
        self._sync([row])

        self._sync([{**row, "read_status": True}])

        book = Book.objects.get(user=self.user)
        self.assertEqual(book.status, Status.COMPLETED.value)
        self.assertIsNotNone(book.end_date)

    def test_unread_in_calibreweb_keeps_local_in_progress_book(self):
        item, book = self._library_book("Apex", status=Status.IN_PROGRESS.value, authors=("Ramez Naam",))
        book.progress = 150
        book.save()

        self._sync([_cwa_row(5, title="Apex", authors="Ramez Naam", read_status=False)])

        book.refresh_from_db()
        self.assertEqual(book.status, Status.IN_PROGRESS.value)
        self.assertEqual(book.progress, 150)
        self.assertEqual(CalibreWebBookLink.objects.get(user=self.user).item_id, item.id)

    def test_sync_updates_newest_read_and_keeps_earlier_reread(self):
        item, first_read = self._library_book("Dune", status=Status.COMPLETED.value, authors=("Frank Herbert",))
        first_read.end_date = timezone.now() - timedelta(days=400)
        first_read.save()
        reread = Book.objects.create(user=self.user, item=item, status=Status.IN_PROGRESS.value)

        self._sync([_cwa_row(1, title="Dune", read_status=False, ratings="8")])

        first_read.refresh_from_db()
        reread.refresh_from_db()
        self.assertEqual(Book.objects.filter(user=self.user).count(), 2)
        self.assertEqual(reread.status, Status.IN_PROGRESS.value)
        self.assertEqual(reread.score, Decimal("8.0"))
        self.assertEqual(first_read.status, Status.COMPLETED.value)
        self.assertIsNone(first_read.score)

    def test_translated_edition_reuses_book_tracked_under_provider_title(self):
        item, _ = self._library_book("Leviathan Wakes", status=Status.COMPLETED.value)
        importer = calibreweb.CalibreWebImporter(self.user)
        importer.enable_provider_enrichment = True
        row = _cwa_row(3, title="L'Éveil du Léviathan", authors="James S. A. Corey", read_status=True)
        metadata = {"title": "Leviathan Wakes", "details": {"author": ["James S. A. Corey"]}}

        with (
            patch.object(importer.client, "iter_books", return_value=[(row, 1)]),
            patch.object(
                importer,
                "_resolve_provider_item",
                return_value=(Sources.HARDCOVER.value, "hc-1", metadata),
            ),
            patch("integrations.tasks.sync_calibreweb_book.delay"),
        ):
            importer.import_data()

        self.assertEqual(Book.objects.filter(user=self.user).count(), 1)
        self.assertEqual(CalibreWebBookLink.objects.get(user=self.user).item_id, item.id)
        self.assertFalse(Item.objects.filter(media_id="hc-1").exists())

    def test_translated_edition_reuses_book_by_series_position(self):
        item, _ = self._library_book(
            "The Expanse t2",
            status=Status.COMPLETED.value,
            series_name="The Expanse",
            series_position=2,
        )
        importer = calibreweb.CalibreWebImporter(self.user)
        importer.enable_provider_enrichment = True
        row = _cwa_row(4, title="La Guerre de Caliban", authors="James S. A. Corey", read_status=True)
        metadata = {
            "title": "Caliban's War",
            "series_name": "The Expanse",
            "series_position": 2,
            "details": {"author": ["James S. A. Corey"]},
        }

        with (
            patch.object(importer.client, "iter_books", return_value=[(row, 1)]),
            patch.object(
                importer,
                "_resolve_provider_item",
                return_value=(Sources.HARDCOVER.value, "hc-2", metadata),
            ),
            patch("integrations.tasks.sync_calibreweb_book.delay"),
        ):
            importer.import_data()

        self.assertEqual(Book.objects.filter(user=self.user).count(), 1)
        self.assertEqual(CalibreWebBookLink.objects.get(user=self.user).item_id, item.id)

    def _sync_with_kobo(self, rows, progress):
        self.account.kobo_token = helpers.encrypt("kobotok")
        self.account.save()
        with (
            patch.object(
                calibreweb.CalibreWebClient,
                "iter_books",
                return_value=[(row, len(rows)) for row in rows],
            ),
            patch.object(
                calibreweb.CalibreWebClient,
                "get_kobo_progress",
                side_effect=lambda token, uuid: (
                    progress[uuid]
                    if isinstance(progress[uuid], tuple)
                    else (progress[uuid], None)
                ),
            ) as mock_progress,
            patch("integrations.tasks.sync_calibreweb_book.delay"),
        ):
            calibreweb.importer(None, self.user, "new")
        return mock_progress

    def test_kobo_progress_sets_pages_of_book_in_progress(self):
        item, book = self._library_book("Apex", status=Status.IN_PROGRESS.value, authors=("Ramez Naam",))
        item.number_of_pages = 400
        item.save()
        row = _cwa_row(5, title="Apex", authors="Ramez Naam", read_status=2, uuid="u-apex")

        mock_progress = self._sync_with_kobo([row], {"u-apex": 37})

        mock_progress.assert_called_once_with("kobotok", "u-apex")
        book.refresh_from_db()
        self.assertEqual(book.status, Status.IN_PROGRESS.value)
        self.assertEqual(book.progress, 148)

    def test_kobo_progress_change_alone_triggers_update(self):
        row = _cwa_row(5, title="Apex", authors="Ramez Naam", read_status=2, uuid="u-apex")
        self._sync_with_kobo([row], {"u-apex": 10})
        self._sync_with_kobo([row], {"u-apex": 55})

        book = Book.objects.get(user=self.user)
        self.assertEqual(book.progress, 55)  # no page count: progress is the percent

    def test_kobo_progress_is_not_fetched_for_finished_books(self):
        rows = [_cwa_row(2, title="Hyperion", read_status=True, uuid="u-2")]
        mock_progress = self._sync_with_kobo(rows, {})

        mock_progress.assert_not_called()

    def test_book_started_on_kobo_becomes_in_progress_although_listbooks_says_unread(self):
        rows = [
            _cwa_row(1, title="Abaddon's Gate", read_status=False, uuid="u-1"),
            _cwa_row(2, title="Dune", read_status=False, uuid="u-2"),
        ]
        self._sync_with_kobo(rows, {"u-1": 22, "u-2": None})

        books = {b.item.title: b for b in Book.objects.filter(user=self.user).select_related("item")}
        self.assertEqual(books["Abaddon's Gate"].status, Status.IN_PROGRESS.value)
        self.assertEqual(books["Abaddon's Gate"].progress, 22)
        self.assertEqual(books["Dune"].status, Status.PLANNING.value)
        link = CalibreWebBookLink.objects.get(user=self.user, remote_book_id=2)
        self.assertEqual(link.remote_state, f'["{Status.PLANNING.value}",null]')

    def test_parse_progress_percent_reading_states(self):
        parse = calibreweb._parse_progress_percent
        self.assertEqual(parse([{"StatusInfo": {"Status": "Reading"}, "CurrentBookmark": {}}]), 0)
        self.assertEqual(parse([{"StatusInfo": {"Status": "ReadyToRead"}, "CurrentBookmark": {"ProgressPercent": 40}}]), 40)
        self.assertIsNone(parse([{"StatusInfo": {"Status": "ReadyToRead"}, "CurrentBookmark": {}}]))
        self.assertIsNone(parse([{"StatusInfo": {"Status": "Finished"}, "CurrentBookmark": {"ProgressPercent": 100}}]))

    def test_without_kobo_token_status_sync_is_unchanged(self):
        row = _cwa_row(5, title="Apex", read_status=2, uuid="u-apex")
        with (
            patch.object(calibreweb.CalibreWebClient, "iter_books", return_value=[(row, 1)]),
            patch.object(calibreweb.CalibreWebClient, "get_kobo_progress") as mock_progress,
        ):
            calibreweb.importer(None, self.user, "new")

        mock_progress.assert_not_called()
        link = CalibreWebBookLink.objects.get(user=self.user)
        self.assertEqual(link.remote_state, '["in_progress",null]'.replace("in_progress", Status.IN_PROGRESS.value))

    def test_rejected_kobo_token_warns_once_and_keeps_syncing(self):
        rows = [
            _cwa_row(1, title="Apex", read_status=2, uuid="u-1"),
            _cwa_row(2, title="Nexus", read_status=2, uuid="u-2"),
        ]
        self.account.kobo_token = helpers.encrypt("bad")
        self.account.save()
        with (
            patch.object(calibreweb.CalibreWebClient, "iter_books", return_value=[(r, 2) for r in rows]),
            patch.object(
                calibreweb.CalibreWebClient,
                "get_kobo_progress",
                side_effect=ConnectionAuthError("nope"),
            ) as mock_progress,
        ):
            counts, warnings = calibreweb.importer(None, self.user, "new")

        self.assertEqual(mock_progress.call_count, 1)
        self.assertIn("Kobo sync token", warnings)
        self.assertEqual(counts["book"], 2)

    def test_kobo_last_read_time_dates_progress_for_home_shelves(self):
        item, book = self._library_book("Abaddon's Gate", status=Status.IN_PROGRESS.value)
        item.number_of_pages = 576
        item.save()
        read_at = timezone.now() - timedelta(hours=20)
        row = _cwa_row(465, title="Abaddon's Gate", authors="James S. A. Corey", read_status=False, uuid="u-465")

        self._sync_with_kobo([row], {"u-465": (22, read_at)})

        book.refresh_from_db()
        self.assertEqual(book.progress, 127)
        self.assertEqual(book.progressed_at, read_at)

    def test_same_progress_with_newer_read_time_updates_progressed_at(self):
        row = _cwa_row(5, title="Apex", read_status=False, uuid="u-apex")
        first = timezone.now() - timedelta(days=40)
        self._sync_with_kobo([row], {"u-apex": (30, first)})
        CalibreWebBookLink.objects.filter(user=self.user).update(remote_state="")
        later = timezone.now() - timedelta(days=1)

        self._sync_with_kobo([row], {"u-apex": (30, later)})

        self.assertEqual(Book.objects.get(user=self.user).progressed_at, later)

    def test_parse_kobo_read_at(self):
        value = calibreweb._parse_kobo_read_at(
            [{"CurrentBookmark": {"LastModified": "2026-12-14T22:10:11.123Z"}}]
        )
        self.assertEqual(value.isoformat(), "2026-12-14T22:10:11.123000+00:00")
        self.assertIsNone(calibreweb._parse_kobo_read_at([{"CurrentBookmark": {}}]))

    def test_new_book_is_dated_by_its_calibre_library_addition(self):
        self._sync([_cwa_row(1, title="Dune", timestamp="2024-03-02 10:11:12+00:00")])

        book = Book.objects.get(user=self.user)
        self.assertEqual(book.created_at.isoformat(), "2024-03-02T10:11:12+00:00")
        self.assertEqual(
            book.history.get(history_type="+").history_date.isoformat(),
            "2024-03-02T10:11:12+00:00",
        )

    def test_new_book_without_calibre_timestamp_keeps_sync_time(self):
        before = timezone.now()
        self._sync([_cwa_row(1, title="Dune")])

        self.assertGreaterEqual(Book.objects.get(user=self.user).created_at, before)

    def test_sync_to_calibreweb_disabled_does_not_enqueue_push(self):
        self.account.sync_to_calibreweb = False
        self.account.save(update_fields=["sync_to_calibreweb"])

        row = _cwa_row(8, title="Foundation", read_status=False, ratings="")
        with patch.object(
            calibreweb.CalibreWebClient,
            "iter_books",
            return_value=[(row, 1)],
        ):
            calibreweb.importer(None, self.user, "new")

        book = Book.objects.get(user=self.user)
        with patch("integrations.tasks.sync_calibreweb_book.delay") as mock_delay:
            with self.captureOnCommitCallbacks(execute=True):
                book.status = Status.COMPLETED.value
                book.save()

        mock_delay.assert_not_called()


class CalibreWebViewTests(TestCase):
    """Cover connect, disconnect, and manual sync views."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="cwa-view-user", password="password123"
        )
        self.client.force_login(self.user)

    def test_connect_and_disconnect_manage_account_and_periodic_task(self):
        with (
            patch.object(
                calibreweb.CalibreWebClient,
                "healthcheck",
                return_value={"total": 5, "rows": []},
            ),
            patch("integrations.tasks.import_calibreweb.delay") as mock_import,
        ):
            response = self.client.post(
                reverse("calibreweb_connect"),
                {
                    "base_url": "https://cwa.local",
                    "username": "alice",
                    "password": "secret",
                    "sync_interval_minutes": "30",
                    "sync_to_calibreweb": "on",
                    "kobo_token": "https://cwa.local/kobo/kobo42",
                },
            )

        self.assertEqual(response.status_code, 302)
        account = CalibreWebAccount.objects.get(user=self.user)
        self.assertEqual(account.username, "alice")
        self.assertEqual(helpers.decrypt(account.api_key), "secret")
        self.assertEqual(account.sync_interval_minutes, 30)
        self.assertTrue(account.sync_to_calibreweb)
        self.assertEqual(helpers.decrypt(account.kobo_token), "kobo42")
        mock_import.assert_called_once_with(user_id=self.user.id, mode="new")
        self.assertTrue(
            PeriodicTask.objects.filter(
                task="Import from Calibre-Web (Recurring)"
            ).exists()
        )

        response = self.client.post(reverse("calibreweb_disconnect"))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(CalibreWebAccount.objects.filter(user=self.user).exists())
        self.assertFalse(
            PeriodicTask.objects.filter(
                task="Import from Calibre-Web (Recurring)"
            ).exists()
        )

    def test_provider_detail_renders_all_tabs(self):
        for tab in ("overview", "connection", "import"):
            with self.subTest(tab=tab):
                response = self.client.get(
                    reverse("provider_detail", args=["calibreweb"]),
                    {"tab": tab},
                )
                self.assertEqual(response.status_code, 200)
