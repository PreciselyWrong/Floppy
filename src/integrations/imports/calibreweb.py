"""Calibre-Web / Calibre-Web-Automated bidirectional book sync.

Imports books, reading status, ratings, and collection membership from a
Calibre-Web (or Calibre-Web-Automated) instance using its authenticated web
session endpoints:

- ``GET/POST /login``                 session login (CSRF-aware)
- ``GET /ajax/listbooks``             paginated library inventory + status + rating
- ``POST /ajax/editbooks/read_status`` idempotent read status update
- ``POST /ajax/toggleread/<id>``      fallback toggle when user lacks edit rights
- ``POST /ajax/editbooks/rating``     book rating update (0-5 half-star scale)

Every book in Calibre-Web enters Floppy's library (unread -> Plan to read,
in progress -> In progress, read -> Completed) and Collection. Provider lookup
tries Hardcover and Open Library first (by ISBN then title/author) and falls
back to a local manual Book item populated with Calibre-Web metadata.
"""

import contextlib
import contextvars
import json
import logging
import re
import unicodedata
from datetime import UTC
from http import HTTPStatus
from urllib.parse import urlsplit

import requests
from django.utils import timezone
from django.utils.dateparse import parse_datetime

import app
from app.models import (
    CollectionEntry,
    MediaTypes,
    MetadataProviderPreference,
    Sources,
    Status,
)
from app.providers import services
from app.services.synced_status import keep_held_status
from integrations import connection_health, import_progress
from integrations.imports.helpers import (
    SELF_HOSTED_SYNC_TIMEOUT,
    ConnectionAuthError,
    MediaImportError,
    decrypt_or_raise,
    retry_on_lock,
)
from integrations.imports.reading_server import (
    ReadingServerImporter,
    clean_isbn,
)
from integrations.imports.storygraph import BookResolver
from integrations.models import CalibreWebAccount, CalibreWebBookLink
from integrations.safe_fetch import (
    MAX_REDIRECTS,
    REASON_CROSS_HOST_REDIRECT,
    REASON_TOO_MANY_REDIRECTS,
    SELF_HOSTED_POST_TO_GET,
    SELF_HOSTED_REDIRECT_STATUSES,
    SELF_HOSTED_SEE_OTHER,
    SelfHostedUrlError,
    validate_self_hosted_url,
)

logger = logging.getLogger(__name__)

ENTRY_SOURCE = "calibreweb"
PAGE_SIZE = 200
ISBN10_LENGTH = 10
ISBN13_LENGTH = 13
CALIBRE_STATUS_FINISHED = 1
CALIBRE_STATUS_IN_PROGRESS = 2
REMOTE_STATE_PARTS = 2
REMOTE_STATE_PARTS_WITH_PROGRESS = 3
KOBO_STATUS_READING = "Reading"
_KOBO_TOKEN_RE = re.compile(r"/kobo/([^/?#]+)")
SUBTITLE_DELIMITERS = (":", " - ", " \u2013 ", " \u2014 ", " (", " [")
STRICT_TITLE_MATCH_THRESHOLD = 0.85

_CSRF_INPUT_RE = re.compile(
    r"""<input[^>]+name=["']csrf_token["'][^>]+value=["']([^"']+)["']"""
    r"""|<input[^>]+value=["']([^"']+)["'][^>]+name=["']csrf_token["']""",
    re.IGNORECASE,
)
_CSRF_META_RE = re.compile(
    r"""<meta[^>]+name=["']csrf-token["'][^>]+content=["']([^"']+)["']"""
    r"""|<meta[^>]+content=["']([^"']+)["'][^>]+name=["']csrf-token["']""",
    re.IGNORECASE,
)
_ISBN_TOKEN_RE = re.compile(r"(?:isbn(?:13|10)?\s*[:=]\s*)?([0-9][0-9\- ]{8,16}[0-9Xx])", re.IGNORECASE)

_suppress_push_var: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "calibreweb_suppress_push", default=False
)


def _series_position_key(value):
    """Return a comparable series position, or None when it is missing."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def is_push_suppressed() -> bool:
    """Return True while an inbound Calibre-Web sync is writing to Floppy."""
    return _suppress_push_var.get()


@contextlib.contextmanager
def suppress_calibreweb_push():
    """Temporarily disable outbound Calibre-Web pushes during inbound sync."""
    token = _suppress_push_var.set(True)
    try:
        yield
    finally:
        _suppress_push_var.reset(token)


def _extract_csrf_token(html: str) -> str:
    """Extract a Flask-WTF CSRF token from a Calibre-Web HTML page, if present."""
    if not html:
        return ""
    for pattern in (_CSRF_INPUT_RE, _CSRF_META_RE):
        match = pattern.search(html)
        if match:
            return match.group(1) or match.group(2) or ""
    return ""


def _send_session_request(method: str, url: str, *, session=None, **kwargs):
    """Send an HTTP request through the self-hosted URL guard using ``session``.

    Follows same-host redirects manually and converts POST to GET on 301/302/303
    so Flask/Calibre-Web login redirects (POST /login -> 302 /) do not fail with 405.
    """
    current_method = method.upper()
    current_url = url
    request_kwargs = dict(kwargs)
    request_kwargs["timeout"] = request_kwargs.pop("timeout", SELF_HOSTED_SYNC_TIMEOUT)
    request_kwargs["allow_redirects"] = False
    requester = session.request if session is not None else requests.request

    for _hop in range(MAX_REDIRECTS + 1):
        validate_self_hosted_url(current_url)
        response = requester(current_method, current_url, **request_kwargs)
        if response.status_code not in SELF_HOSTED_REDIRECT_STATUSES:
            return response

        location = response.headers.get("Location")
        if not location:
            return response
        target = requests.compat.urljoin(current_url, location)
        current_parts = urlsplit(current_url)
        target_parts = urlsplit(target)
        if target_parts.hostname != current_parts.hostname or (
            current_parts.scheme.lower() == "https"
            and target_parts.scheme.lower() != "https"
        ):
            response.close()
            msg = (
                "The server redirected to a different host or an insecure connection. "
                "Enter the address it redirects to instead."
            )
            raise SelfHostedUrlError(REASON_CROSS_HOST_REDIRECT, msg)
        response.close()

        if (
            response.status_code == SELF_HOSTED_SEE_OTHER and current_method != "HEAD"
        ) or (
            response.status_code in SELF_HOSTED_POST_TO_GET
            and current_method == "POST"
        ):
            current_method = "GET"
            for key in ("data", "json", "files"):
                request_kwargs.pop(key, None)
        request_kwargs.pop("params", None)
        current_url = target

    msg = "The server redirected too many times."
    raise SelfHostedUrlError(REASON_TOO_MANY_REDIRECTS, msg)


def _quantize_rating_x2(score) -> int | None:
    """Convert Floppy's 0-10 score to Calibre's integer 1-10 rating (or None)."""
    if score is None:
        return None
    try:
        numeric = float(score)
    except (TypeError, ValueError):
        return None
    if numeric <= 0:
        return None
    return max(1, min(10, round(numeric)))


def _parse_rating(row: dict) -> float | None:
    """Return Floppy's 0-10 score from a Calibre-Web ``/ajax/listbooks`` row."""
    raw = row.get("ratings")
    if raw in (None, "", []):
        raw = row.get("rating")
    if raw in (None, "", []):
        return None
    if isinstance(raw, list):
        raw = raw[0] if raw else None
    text = str(raw).strip()
    if not text:
        return None
    if "," in text:
        text = text.split(",", 1)[0].strip()
    try:
        value = float(text)
    except ValueError:
        return None
    if value <= 0:
        return None
    # Calibre db.Ratings.rating is 0..10; clamp safely to Floppy's 0.5..10 scale.
    return round(min(10.0, value), 1)


def _parse_rating_x2(row: dict) -> int | None:
    """Return the integer 1..10 Calibre rating for remote-state comparison."""
    return _quantize_rating_x2(_parse_rating(row))


def _parse_read_status(row: dict) -> str:
    """Map Calibre-Web read status to Floppy's Book status."""
    raw = row.get("read_status")
    if isinstance(raw, bool):
        return Status.COMPLETED.value if raw else Status.PLANNING.value
    if isinstance(raw, (int, float)):
        if int(raw) == CALIBRE_STATUS_FINISHED:
            return Status.COMPLETED.value
        if int(raw) == CALIBRE_STATUS_IN_PROGRESS:
            return Status.IN_PROGRESS.value
        return Status.PLANNING.value
    normalized = str(raw or "").strip().lower()
    if normalized in {"1", "true", "finished", "read"}:
        return Status.COMPLETED.value
    if normalized in {"2", "in_progress", "in progress", "reading"}:
        return Status.IN_PROGRESS.value
    return Status.PLANNING.value


def _isbn_keys(value: str) -> set[str]:
    """Return canonical ISBN match keys (exact + 9-digit core for ISBN-10/13)."""
    cleaned = clean_isbn(value)
    if not cleaned:
        return set()
    keys = {cleaned}
    if len(cleaned) == ISBN13_LENGTH and cleaned.startswith("978"):
        keys.add(cleaned[3:12])
    elif len(cleaned) == ISBN10_LENGTH:
        keys.add(cleaned[:9])
    return keys


def _flip_last_first(name: str) -> str:
    """Convert Calibre's ``Last, First`` author format to ``First Last``."""
    if "," in name:
        parts = [p.strip() for p in name.split(",", 1)]
        if parts[0] and parts[1]:
            return f"{parts[1]} {parts[0]}"
    return name


def _parse_authors(row: dict) -> list[str]:
    """Return a clean list of author names from a Calibre-Web row."""
    raw = row.get("authors")
    if not raw:
        return []
    raw_list = (
        [str(a).strip() for a in raw if str(a).strip()]
        if isinstance(raw, list)
        else [part.strip() for part in str(raw).split(" & ") if part.strip()]
    )
    return [_flip_last_first(author) for author in raw_list]


def _parse_isbn(row: dict) -> str:
    """Extract the best ISBN-13 or ISBN-10 from a Calibre-Web row."""
    candidates = []
    for field in ("isbn", "identifiers"):
        raw = row.get(field)
        if not raw:
            continue
        text = " ".join(str(x) for x in raw) if isinstance(raw, list) else str(raw)
        for match in _ISBN_TOKEN_RE.findall(text):
            cleaned = clean_isbn(match)
            if len(cleaned) in (ISBN10_LENGTH, ISBN13_LENGTH):
                candidates.append(cleaned)
    for candidate in candidates:
        if len(candidate) == ISBN13_LENGTH:
            return candidate
    return candidates[0] if candidates else ""


def _strip_html(value: str) -> str:
    if not value:
        return ""
    # Imported here: bs4 is too heavy to load in every web and worker process.
    from bs4 import BeautifulSoup

    return BeautifulSoup(str(value), "html.parser").get_text(" ", strip=True)


def _encode_remote_state(
    status_value: str,
    rating_x2: int | None,
    progress_percent: int | None = None,
) -> str:
    """Serialize remote status, rating and Kobo progress for change detection.

    Progress is left out when unknown so links saved before it existed keep
    the same state and are not re-imported.
    """
    parts = [status_value, rating_x2]
    if progress_percent is not None:
        parts.append(progress_percent)
    return json.dumps(parts, separators=(",", ":"))


def kobo_token_from_input(value: str) -> str:
    """Return the Kobo sync token from a pasted token or Kobo sync URL."""
    text = str(value or "").strip()
    match = _KOBO_TOKEN_RE.search(text)
    return match.group(1) if match else text.strip("/")


def _parse_progress_percent(state) -> int | None:
    """Return the Kobo percentage of a book being read, else None.

    A book counts as being read when the Kobo reports it Reading, or when its
    bookmark sits strictly between 0 and 100 %. Unopened and finished books
    return None.
    """
    if isinstance(state, list):
        state = state[0] if state else None
    if not isinstance(state, dict):
        return None
    reading = (state.get("StatusInfo") or {}).get("Status") == KOBO_STATUS_READING
    bookmark = state.get("CurrentBookmark") or {}
    try:
        percent = max(0, min(100, round(float(bookmark.get("ProgressPercent")))))
    except (TypeError, ValueError):
        percent = None
    if reading:
        return percent or 0
    if percent is not None and 0 < percent < 100:  # noqa: PLR2004
        return percent
    return None


def _parse_kobo_read_at(state):
    """Return when the Kobo last moved its bookmark, or None."""
    if isinstance(state, list):
        state = state[0] if state else None
    if not isinstance(state, dict):
        return None
    raw = (state.get("CurrentBookmark") or {}).get("LastModified")
    if not raw:
        return None
    value = parse_datetime(str(raw))
    if value is not None and timezone.is_naive(value):
        value = timezone.make_aware(value, UTC)
    return value


def _progress_from_percent(item, percent: int) -> int:
    """Turn a Kobo percentage into Floppy progress (pages, else percent)."""
    pages = item.number_of_pages
    if pages:
        return max(1, round(percent * pages / 100)) if percent else 0
    return percent


def _decode_remote_state(state: str) -> tuple[str | None, int | None]:
    """Deserialize ``link.remote_state`` into ``(status_value, rating_x2)``."""
    if not state:
        return None, None
    try:
        parsed = json.loads(state)
    except ValueError:
        return None, None
    if isinstance(parsed, list) and len(parsed) in (
        REMOTE_STATE_PARTS,
        REMOTE_STATE_PARTS_WITH_PROGRESS,
    ):
        return parsed[0], parsed[1]
    return None, None


class CalibreWebClient:
    """Authenticated HTTP client for Calibre-Web / Calibre-Web-Automated."""

    def __init__(self, base_url: str, username: str, password: str):
        """Initialize with server URL and Calibre-Web user credentials."""
        self.base_url = base_url.rstrip("/")
        self.username = username
        self.password = password
        self.session = requests.Session()
        self.csrf_token = ""
        self._logged_in = False

    def _url(self, path: str) -> str:
        return f"{self.base_url}/{path.lstrip('/')}"

    def _call(self, method: str, path: str, **kwargs):
        url = self._url(path)
        try:
            return _send_session_request(method, url, session=self.session, **kwargs)
        except SelfHostedUrlError as error:
            msg = f"Could not reach Calibre-Web: {error}"
            raise MediaImportError(msg) from error
        except requests.RequestException as error:
            msg = f"Could not reach Calibre-Web ({type(error).__name__})"
            raise MediaImportError(msg) from error

    def login(self):
        """Authenticate against Calibre-Web's ``/login`` form."""
        login_page = self._call("get", "/login")
        if login_page.status_code >= HTTPStatus.BAD_REQUEST:
            msg = f"Calibre-Web login page failed ({login_page.status_code})"
            raise MediaImportError(msg)

        csrf = _extract_csrf_token(getattr(login_page, "text", ""))
        form_data = {
            "username": self.username,
            "password": self.password,
            "submit": "Log in",
            "next": "/",
        }
        if csrf:
            form_data["csrf_token"] = csrf

        response = self._call("post", "/login", data=form_data)
        if response.status_code in (HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN):
            msg = "Calibre-Web username or password is invalid"
            raise ConnectionAuthError(msg)
        if response.status_code >= HTTPStatus.BAD_REQUEST:
            msg = f"Calibre-Web login failed ({response.status_code})"
            raise MediaImportError(msg)

        final_path = urlsplit(getattr(response, "url", "") or "").path.rstrip("/")
        body = getattr(response, "text", "") or ""
        if final_path.endswith("/login") and (
            "Wrong Username or Password" in body
            or 'name="password"' in body
            or 'action="/login"' in body
        ):
            msg = "Calibre-Web username or password is invalid"
            raise ConnectionAuthError(msg)

        new_csrf = _extract_csrf_token(body)
        self.csrf_token = new_csrf or csrf
        self._logged_in = True

    def _ensure_logged_in(self):
        if not self._logged_in:
            self.login()

    def _ajax_headers(self) -> dict[str, str]:
        headers = {"X-Requested-With": "XMLHttpRequest"}
        if self.csrf_token:
            headers["X-CSRFToken"] = self.csrf_token
        return headers

    def _get_json(self, path: str, *, params=None):
        self._ensure_logged_in()
        response = self._call(
            "get",
            path,
            params=params,
            headers=self._ajax_headers(),
        )
        if response.status_code in (HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN):
            msg = "Calibre-Web credentials are invalid or unauthorized"
            raise ConnectionAuthError(msg)
        final_path = urlsplit(getattr(response, "url", "") or "").path.rstrip("/")
        if final_path.endswith("/login"):
            msg = "Calibre-Web session was redirected to login"
            raise ConnectionAuthError(msg)
        if response.status_code >= HTTPStatus.BAD_REQUEST:
            msg = f"Calibre-Web request failed ({response.status_code}) for {path}"
            raise MediaImportError(msg)
        try:
            return response.json()
        except ValueError as error:
            msg = f"Calibre-Web returned an unreadable response for {path}"
            raise MediaImportError(msg) from error

    def healthcheck(self) -> dict:
        """Verify server reachability and credentials."""
        self.login()
        payload = self._get_json(
            "/ajax/listbooks",
            params={"offset": 0, "limit": 1, "order": "asc"},
        )
        if not isinstance(payload, dict) or "rows" not in payload:
            msg = "Calibre-Web returned an unexpected library response"
            raise MediaImportError(msg)
        return payload

    def iter_books(self, page_size: int = PAGE_SIZE):
        """Yield ``(row, total)`` for every book in the Calibre-Web library."""
        offset = 0
        while True:
            payload = self._get_json(
                "/ajax/listbooks",
                params={"offset": offset, "limit": page_size, "order": "asc"},
            )
            rows = payload.get("rows") or []
            total = int(payload.get("total") or payload.get("totalNotFiltered") or len(rows))
            for row in rows:
                yield row, total
            offset += len(rows)
            if not rows or offset >= total:
                return

    def get_kobo_progress(self, kobo_token: str, book_uuid: str):
        """Return ``(percent, read_at)`` for a book being read on the Kobo.

        Uses Calibre-Web's Kobo sync endpoint, authenticated by the user's Kobo
        sync token. ``percent`` is None for a book not started or already
        finished; ``read_at`` is when the Kobo last moved its bookmark.
        Calibre-Web records an empty unread state the first time a book is
        asked about, as it does when a Kobo first syncs it.
        """
        response = self._call(
            "get",
            f"/kobo/{kobo_token}/v1/library/{book_uuid}/state",
            allow_redirects=False,
        )
        if response.status_code in (HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN):
            msg = "Calibre-Web rejected the Kobo sync token"
            raise ConnectionAuthError(msg)
        if response.status_code != HTTPStatus.OK:
            return None, None
        try:
            state = response.json()
        except ValueError:
            return None, None
        return _parse_progress_percent(state), _parse_kobo_read_at(state)

    def set_read_status(
        self,
        book_id: int,
        is_read: bool,
        *,
        current_remote_read: bool | None = None,
    ):
        """Push read/unread status for a Calibre-Web book."""
        self._ensure_logged_in()
        response = self._call(
            "post",
            "/ajax/editbooks/read_status",
            json={
                "pk": [int(book_id)],
                "value": "True" if is_read else "False",
                "multi": "False",
            },
            headers=self._ajax_headers(),
        )
        if response.status_code == HTTPStatus.FORBIDDEN:
            # Non-editor accounts can still toggle their own read status.
            if current_remote_read is not None and current_remote_read == is_read:
                return
            toggle = self._call(
                "post",
                f"/ajax/toggleread/{int(book_id)}",
                headers=self._ajax_headers(),
            )
            if toggle.status_code in (HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN):
                msg = "Calibre-Web rejected read status update"
                raise ConnectionAuthError(msg)
            if toggle.status_code >= HTTPStatus.BAD_REQUEST:
                msg = f"Calibre-Web toggle read failed ({toggle.status_code})"
                raise MediaImportError(msg)
            return
        if response.status_code == HTTPStatus.UNAUTHORIZED:
            msg = "Calibre-Web credentials are invalid or unauthorized"
            raise ConnectionAuthError(msg)
        if response.status_code >= HTTPStatus.BAD_REQUEST:
            msg = f"Calibre-Web read status update failed ({response.status_code})"
            raise MediaImportError(msg)

    def set_rating(self, book_id: int, score_0_to_10: float | None) -> int | None:
        """Push a 0-10 Floppy score to Calibre-Web (0-5 half-star scale).

        Returns the quantized Calibre integer rating (1-10) or None if cleared.
        """
        self._ensure_logged_in()
        rating_x2 = _quantize_rating_x2(score_0_to_10)
        value = f"{rating_x2 / 2:.1f}" if rating_x2 is not None else ""
        response = self._call(
            "post",
            "/ajax/editbooks/rating",
            json={
                "pk": [int(book_id)],
                "value": value,
                "multi": "False",
            },
            headers=self._ajax_headers(),
        )
        if response.status_code == HTTPStatus.UNAUTHORIZED:
            msg = "Calibre-Web credentials are invalid or unauthorized"
            raise ConnectionAuthError(msg)
        if response.status_code == HTTPStatus.FORBIDDEN:
            logger.warning(
                "calibreweb_rating_push_forbidden book_id=%s", book_id
            )
            return None
        if response.status_code >= HTTPStatus.BAD_REQUEST:
            msg = f"Calibre-Web rating update failed ({response.status_code})"
            raise MediaImportError(msg)
        return rating_x2


def importer(identifier, user, mode):
    """Import Calibre-Web books, statuses, and ratings for a user."""
    return CalibreWebImporter(user).import_data()


class CalibreWebImporter(ReadingServerImporter):
    """Import library books, reading status, and ratings from Calibre-Web."""

    service = "Calibre-Web"
    account_attr = "calibreweb_account"
    account_model = CalibreWebAccount
    link_model = CalibreWebBookLink
    link_field = "calibreweb_book_id"
    client_class = CalibreWebClient

    def __init__(self, user):
        """Initialize importer with decrypted Calibre-Web credentials."""
        self.user = user
        try:
            self.account = getattr(user, self.account_attr)
        except self.account_model.DoesNotExist as error:
            msg = f"Connect {self.service} before importing"
            raise MediaImportError(msg) from error

        try:
            password = decrypt_or_raise(self.account.api_key)
        except MediaImportError as error:
            connection_health.record_failure(self.account, error, auth=True)
            raise

        self.client = self.client_class(
            self.account.base_url,
            self.account.username,
            password,
        )
        self.warnings = []
        from django.conf import settings

        self.enable_provider_enrichment = not settings.TESTING
        self._kobo_token = None
        if self.account.kobo_token:
            try:
                self._kobo_token = decrypt_or_raise(self.account.kobo_token)
            except MediaImportError:
                self.warnings.append(
                    "The saved Kobo sync token is unreadable; re-enter it to sync Kobo progress."
                )

    def sync(self, cutoff, counts, links):
        """Import every Calibre-Web book whose remote state changed."""
        server = self.client.base_url.lower()
        with suppress_calibreweb_push():
            for index, (row, total) in enumerate(self.client.iter_books(), 1):
                import_progress.report(index, total, self.service)
                book_id = row.get("id")
                if book_id is None:
                    counts["skipped"] += 1
                    continue
                key = f"{server}::{book_id}"
                status_value = _parse_read_status(row)
                rating_x2 = _parse_rating_x2(row)
                # listbooks reports read_status as read / not read only, so
                # the Kobo reading state is what shows a book in progress.
                progress_percent, kobo_read_at = (
                    self._kobo_progress(row)
                    if status_value != Status.COMPLETED.value
                    else (None, None)
                )
                if progress_percent is not None:
                    status_value = Status.IN_PROGRESS.value
                state = _encode_remote_state(status_value, rating_x2, progress_percent)
                link = links.get(key)
                if link and link.remote_state == state:
                    # Unchanged rows skip the write path, so apply the synopsis here
                    # too: a re-sync must repair books imported before this rule.
                    self._apply_cwa_synopsis(link.item, row)
                    counts["skipped"] += 1
                    continue
                self._import_book(
                    row,
                    int(book_id),
                    key,
                    status_value,
                    state,
                    links,
                    counts,
                    progress_percent=progress_percent,
                    kobo_read_at=kobo_read_at,
                )

    def _kobo_progress(self, row):
        """Return ``(percent, read_at)`` from the Kobo, when available."""
        if self._kobo_token is None:
            return None, None
        book_uuid = str(row.get("uuid") or "").strip()
        if not book_uuid:
            return None, None
        try:
            return self.client.get_kobo_progress(self._kobo_token, book_uuid)
        except ConnectionAuthError:
            self.warnings.append(
                "Calibre-Web rejected the Kobo sync token; Kobo progress was skipped."
            )
            self._kobo_token = None
        except MediaImportError as error:
            logger.debug("Calibre-Web Kobo progress failed: %s", error)
        return None, None

    def _import_book(
        self,
        row,
        remote_book_id,
        key,
        status_value,
        state,
        links,
        counts,
        *,
        progress_percent=None,
        kobo_read_at=None,
    ):
        """Resolve one book, write tracking + collection, and save link state."""
        title = str(row.get("title") or f"Calibre-Web {remote_book_id}").strip()
        prev_link = links.get(key)
        prev_status, prev_rating_x2 = _decode_remote_state(
            prev_link.remote_state if prev_link else ""
        )
        written = []

        def write(item):
            result = self._write_book(
                item,
                row,
                status_value=status_value,
                prev_status=prev_status,
                prev_rating_x2=prev_rating_x2,
                progress_percent=progress_percent,
                kobo_read_at=kobo_read_at,
            )
            self._apply_cwa_synopsis(item, row)
            CollectionEntry.objects.get_or_create(user=self.user, item=item)
            written.append(item)
            return result

        # Link creation in ReadingServerImporter needs remote_book_id on the link.
        if prev_link is None:
            item = retry_on_lock(lambda: self._resolve_book(row, title))
            if item is None:
                self.warnings.append(f"Could not match {self.service} item {title}")
                counts["skipped"] += 1
                return
            links[key] = retry_on_lock(
                lambda: CalibreWebBookLink.objects.update_or_create(
                    user=self.user,
                    calibreweb_book_id=key,
                    defaults={
                        "item": item,
                        "remote_book_id": remote_book_id,
                    },
                )
            )[0]

        self.import_entry(
            links,
            key,
            title,
            counts,
            MediaTypes.BOOK,
            lambda: self._resolve_book(row, title),
            write,
        )
        if not written:
            return
        link = links[key]
        update_fields = ["remote_state"]
        link.remote_state = state
        if link.remote_book_id != remote_book_id:
            link.remote_book_id = remote_book_id
            update_fields.append("remote_book_id")
        retry_on_lock(lambda: link.save(update_fields=update_fields))

    def _build_library_index(self):
        """Index all existing Book and CollectionEntry book items for this user."""
        items_by_id = {}
        for book in app.models.Book.objects.filter(user=self.user).select_related("item"):
            items_by_id[book.item_id] = book.item
        for entry in (
            CollectionEntry.objects.filter(
                user=self.user, item__media_type=MediaTypes.BOOK.value
            )
            .select_related("item")
        ):
            items_by_id.setdefault(entry.item_id, entry.item)
        return list(items_by_id.values())

    def _normalize_name(self, value):
        """Fold accents (NFKD) before stripping punctuation so French titles match."""
        text = str(value or "").replace("œ", "oe").replace("Œ", "oe").replace("æ", "ae").replace("Æ", "ae")
        folded = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
        normalized = re.sub(r"[^a-z0-9]+", " ", folded.lower())
        return re.sub(r"\s+", " ", normalized).strip()

    def _strip_subtitle(self, value: str) -> str:
        text = str(value or "").strip()
        for delim in SUBTITLE_DELIMITERS:
            if delim in text:
                head = text.split(delim, 1)[0].strip()
                if head:
                    return head
        return text

    def _titles_match(self, left, right):
        """Match exact, subtitle-stripped, or high-similarity titles without merging sequels."""
        left_n = self._normalize_name(left)
        right_n = self._normalize_name(right)
        if not left_n or not right_n:
            return False
        if left_n == right_n:
            return True
        left_base = self._normalize_name(self._strip_subtitle(left))
        right_base = self._normalize_name(self._strip_subtitle(right))
        if left_base and right_base and left_base == right_base:
            return True
        return self._title_similarity(left, right) >= STRICT_TITLE_MATCH_THRESHOLD

    def _authors_overlap(self, target_authors, provider_authors):
        """Match authors across ``First Last`` and ``Last, First`` conventions."""
        target = {
            self._normalize_name(_flip_last_first(a)) for a in target_authors if a
        }
        provider = {
            self._normalize_name(_flip_last_first(a)) for a in provider_authors if a
        }
        target.discard("")
        provider.discard("")
        if not target or not provider:
            return False
        if target & provider:
            return True
        for left in target:
            left_tokens = set(left.split())
            for right in provider:
                right_tokens = set(right.split())
                if left in right or right in left:
                    return True
                if left_tokens and left_tokens == right_tokens:
                    return True
                if left.split()[-1] == right.split()[-1]:
                    return True
        return False

    def _find_library_item_by_isbn(self, isbn: str):
        target_keys = _isbn_keys(isbn)
        if not target_keys:
            return None
        for item in self._library_items:
            item_keys = set()
            for value in item.isbn or []:
                item_keys.update(_isbn_keys(value))
            if target_keys & item_keys:
                return item
        return None

    def _find_existing_library_item(self, title, authors):
        """Match against title, original_title, and localized_title of existing books."""
        weak = None
        for item in getattr(self, "_library_items", []):
            candidate_titles = [
                t
                for t in (
                    item.title,
                    getattr(item, "original_title", None),
                    getattr(item, "localized_title", None),
                )
                if t
            ]
            if not any(self._titles_match(title, ct) for ct in candidate_titles):
                continue
            verdict = self._classify_authors(authors, item.authors or [])
            if verdict == "match":
                return item
            if verdict == "unknown" and weak is None:
                weak = item
        return weak

    def _resolve_book(self, row, title):
        """Match existing library first, then Hardcover / Open Library, then local CWA item."""
        authors = _parse_authors(row)
        isbn = _parse_isbn(row)

        existing = self._find_library_item_by_isbn(isbn) or self._find_existing_library_item(
            title, authors
        )
        if existing:
            return existing

        try:
            if isbn and self.account.create_missing and self.enable_provider_enrichment:
                existing = self._resolve_by_isbn(title, authors, isbn)
            else:
                existing = self.resolve_book_item(title, authors, isbn)
        except services.ProviderAPIError:
            return None

        if existing or not self.account.create_missing:
            return existing

        item = self.manual_item(MediaTypes.BOOK, title)
        item.authors = authors
        item.isbn = [isbn] if isbn else []
        item.format = "ebook"
        publisher = str(row.get("publishers") or "").strip()
        if publisher and hasattr(item, "publisher"):
            item.publisher = publisher
        synopsis = _strip_html(row.get("comments") or "")
        if synopsis and hasattr(item, "synopsis"):
            item.synopsis = synopsis
        save_fields = ["authors", "isbn", "format"]
        if publisher and hasattr(item, "publisher"):
            save_fields.append("publisher")
        if synopsis and hasattr(item, "synopsis"):
            save_fields.append("synopsis")
        item.save(update_fields=save_fields)
        self._library_items.append(item)
        return item

    def _resolve_by_isbn(self, title, authors, isbn):
        """Match existing library first, then query Hardcover / Open Library by ISBN."""
        existing = self._find_library_item_by_isbn(isbn) or self._find_existing_library_item(
            title, authors
        )
        if existing:
            return existing
        resolved = self._provider_edition(isbn) or BookResolver({}).resolve(
            title,
            authors,
            isbn,
        )
        if not resolved:
            return None
        source, media_id, metadata = resolved
        return self._upsert_provider_item(source, str(media_id), title, metadata)

    def _upsert_provider_item(self, source, media_id, fallback_title, metadata):
        """Reuse a library book the provider identifies before creating a new item.

        Calibre-Web often holds a translated edition while Floppy tracks the
        original title (Leviathan Wakes vs L'Eveil du Leviathan): the provider's
        title, or its series and position, finds the book already tracked.
        """
        already = self._find_library_item_for_provider(metadata)
        if already is not None:
            return already
        return super()._upsert_provider_item(source, media_id, fallback_title, metadata)

    def _find_library_item_for_provider(self, metadata):
        """Match provider metadata to a tracked book by title, then by series slot."""
        provider_authors = self._extract_provider_authors(metadata)
        provider_title = metadata.get("title") or ""
        if provider_title:
            found = self._find_existing_library_item(provider_title, provider_authors)
            if found is not None:
                return found
        series = self._normalize_name(metadata.get("series_name") or "")
        position = _series_position_key(metadata.get("series_position"))
        if not series or position is None:
            return None
        for item in getattr(self, "_library_items", []):
            if (
                self._normalize_name(getattr(item, "series_name", None) or "") == series
                and _series_position_key(getattr(item, "series_position", None))
                == position
                and self._classify_authors(provider_authors, item.authors or [])
                == "match"
            ):
                return item
        return None

    def _provider_edition(self, isbn):
        """Return the Hardcover or Open Library record carrying this exact ISBN."""
        core = isbn[3:12] if isbn.startswith("978") else None
        for source in (Sources.HARDCOVER.value, Sources.OPENLIBRARY.value):
            try:
                results = services.search(MediaTypes.BOOK.value, isbn, 1, source)
                for result in (results.get("results") or [])[:3]:
                    found_source = result.get("source") or source
                    media_id = str(result["media_id"])
                    metadata = services.get_media_metadata(
                        MediaTypes.BOOK.value,
                        media_id,
                        found_source,
                    )
                    for value in (metadata.get("details") or {}).get("isbn") or []:
                        found = clean_isbn(value)
                        if found == isbn or (
                            len(found) == ISBN10_LENGTH and found[:9] == core
                        ):
                            return found_source, media_id, metadata
            except services.ProviderAPIError as error:
                logger.debug("Calibre-Web ISBN lookup failed: %s", error)
        return None

    def _apply_cwa_synopsis(self, item, row):
        """Show CWA's French description on a provider-matched item via a manual preference.

        The provider keeps title, cover, genres and series. A preference chosen by the
        user for another provider always wins, and a manual synopsis already set is kept.
        """
        synopsis = _strip_html(row.get("comments") or "")
        if not synopsis or item.source == Sources.MANUAL.value:
            return
        preference = MetadataProviderPreference.objects.filter(
            user=self.user, item=item
        ).first()
        if preference is not None and preference.provider != Sources.MANUAL.value:
            return
        manual_metadata = dict(item.manual_metadata or {})
        if preference is not None and manual_metadata.get("synopsis"):
            return
        if preference is None:
            retry_on_lock(
                lambda: MetadataProviderPreference.objects.create(
                    user=self.user, item=item, provider=Sources.MANUAL.value
                )
            )
        manual_metadata["synopsis"] = synopsis
        item.manual_metadata = manual_metadata
        retry_on_lock(lambda: item.save(update_fields=["manual_metadata"]))

    def _write_book(
        self,
        item,
        row,
        *,
        status_value,
        prev_status,
        prev_rating_x2,
        progress_percent=None,
        kobo_read_at=None,
    ):
        """Save one book's status and rating; return True/False/None.

        Calibre-Web only knows read / unread, never when a book was read. A
        finish date is set only when the sync sees a linked book flip to read;
        a book seen read on its first sync stays Completed without a date. The
        newest Book row is the one synced, so earlier rereads keep their dates.
        """
        existing = app.models.Book.objects.filter(user=self.user, item=item).first()
        completed = status_value == Status.COMPLETED.value
        rating = _parse_rating(row)
        rating_x2 = _parse_rating_x2(row)
        # prev_status is None on a book's first sync: its read flag can be years
        # old, so it says nothing about today.
        finished_now = completed and prev_status is not None and prev_status != status_value

        if completed:
            progress = (
                existing.progress
                if existing and existing.status == Status.COMPLETED.value
                else (item.number_of_pages or (existing.progress if existing else 0))
            )
        elif status_value == Status.PLANNING.value:
            progress = 0
        else:
            progress = existing.progress if existing else 0

        existing_end = existing.end_date if existing else None
        defaults = {
            "progress": progress,
            "status": status_value,
            "end_date": existing_end or (timezone.now() if finished_now else None),
        }
        if existing is not None and prev_status == status_value:
            # Remote status didn't change; preserve any local status edit.
            defaults["status"] = existing.status
            defaults["progress"] = existing.progress
            defaults["end_date"] = existing.end_date
        elif existing is not None and _is_downgrade_to_planning(existing, status_value):
            # Unread in Calibre-Web says nothing about a book started or
            # finished in Floppy (a reread, a paper copy): keep the local state.
            defaults["status"] = existing.status
            defaults["progress"] = existing.progress
            defaults["end_date"] = existing.end_date
        else:
            # Calibre-Web gives no activity time, so a held status stays.
            defaults = keep_held_status(existing, defaults, None)

        read_at = None
        if (
            progress_percent is not None
            and defaults["status"] == Status.IN_PROGRESS.value
        ):
            # The Kobo position is the reading position, newer than any local one.
            defaults["progress"] = _progress_from_percent(item, progress_percent)
            # Home's Resume / Stale shelves date a book by progressed_at: use
            # when the Kobo last read it, not when this sync ran.
            read_at = kobo_read_at

        if rating is not None and (
            existing is None
            or existing.score is None
            or prev_rating_x2 != rating_x2
        ):
            defaults["score"] = rating

        if (
            existing
            and all(
                getattr(existing, field) == value for field, value in defaults.items()
            )
            and (read_at is None or existing.progressed_at == read_at)
        ):
            return None

        import_run_id = import_progress.get_current_import_run_id()
        if import_run_id:
            defaults["import_run_id"] = import_run_id

        if existing is None:
            book = app.models.Book.objects.create(
                user=self.user,
                item=item,
                entry_source=ENTRY_SOURCE,
                **defaults,
            )
            created = True
            _date_book_by_library_addition(book, row)
        else:
            # Update the newest row only: update_or_create(user, item) fails
            # once a reread has added a second row for the same book.
            for field, value in defaults.items():
                setattr(existing, field, value)
            existing.save(update_fields=list(defaults))
            book, created = existing, False
        if read_at is not None:
            # progressed_at is a MonitorField that stamps "now" on save.
            app.models.Book.objects.filter(pk=book.pk).update(progressed_at=read_at)
        return created


def _parse_calibre_added_at(row):
    """Return when the book was added to the Calibre library, or None."""
    raw = row.get("timestamp")
    if not raw:
        return None
    value = parse_datetime(str(raw).replace(" ", "T", 1))
    if value is None:
        return None
    if timezone.is_naive(value):
        value = timezone.make_aware(value, UTC)
    return value


def _date_book_by_library_addition(book, row):
    """Date a book created by the sync from its Calibre addition.

    A first sync creates every library book at once. Statistics date a book
    without reading dates by created_at, and activity by history_date, so a
    whole library would otherwise look added and read on the sync day.
    """
    added_at = _parse_calibre_added_at(row)
    if added_at is None or added_at >= book.created_at:
        return
    app.models.Book.objects.filter(pk=book.pk).update(created_at=added_at)
    book.history.filter(history_type="+").update(history_date=added_at)


def _is_downgrade_to_planning(existing, status_value):
    """Return True when Calibre-Web's unread would undo local reading."""
    return status_value == Status.PLANNING.value and existing.status in {
        Status.IN_PROGRESS.value,
        Status.COMPLETED.value,
    }


def push_book_to_calibreweb(book_id: int, *, clear_score: bool = False) -> bool:
    """Push a Floppy Book's status and rating back to Calibre-Web.

    Returns True if anything was pushed to Calibre-Web, False otherwise.
    """
    book = (
        app.models.Book.objects.select_related("user", "item")
        .filter(pk=book_id)
        .first()
    )
    if book is None:
        return False

    try:
        account = book.user.calibreweb_account
    except CalibreWebAccount.DoesNotExist:
        return False

    if not account.is_connected or not account.sync_to_calibreweb:
        return False

    link = (
        CalibreWebBookLink.objects.filter(user=book.user, item=book.item)
        .order_by("-linked_at")
        .first()
    )
    if link is None:
        return False

    try:
        password = decrypt_or_raise(account.api_key)
    except MediaImportError as error:
        connection_health.record_failure(account, error, auth=True)
        return False

    prev_status, prev_rating_x2 = _decode_remote_state(link.remote_state)
    prev_is_read = prev_status == Status.COMPLETED.value if prev_status else None

    target_is_read = book.status == Status.COMPLETED.value
    target_status = (
        Status.COMPLETED.value
        if target_is_read
        else (
            Status.IN_PROGRESS.value
            if book.status == Status.IN_PROGRESS.value
            else Status.PLANNING.value
        )
    )
    target_score = None if clear_score else book.score
    target_rating_x2 = _quantize_rating_x2(target_score)

    status_changed = prev_is_read is None or prev_is_read != target_is_read
    rating_changed = (
        (clear_score and prev_rating_x2 is not None)
        or (target_rating_x2 is not None and target_rating_x2 != prev_rating_x2)
    )
    if not status_changed and not rating_changed:
        return False

    client = CalibreWebClient(account.base_url, account.username, password)
    pushed_rating_x2 = prev_rating_x2
    try:
        if status_changed:
            client.set_read_status(
                link.remote_book_id,
                target_is_read,
                current_remote_read=prev_is_read,
            )
        if rating_changed:
            pushed_rating_x2 = client.set_rating(link.remote_book_id, target_score)
    except ConnectionAuthError as error:
        connection_health.record_failure(account, error, auth=True)
        return False
    except MediaImportError as error:
        connection_health.record_failure(account, error, auth=False)
        return False

    link.remote_state = _encode_remote_state(target_status, pushed_rating_x2)
    retry_on_lock(lambda: link.save(update_fields=["remote_state"]))
    return True
