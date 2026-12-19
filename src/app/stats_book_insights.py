"""Reading insights for the Books statistics section.

A book counts as finished in a range when its status is Completed and its
end date falls in that range. Completed books without an end date only enter
the all-time totals, so they are reported apart from any range.
"""

from datetime import datetime, time, timedelta

from django.db.models import (
    Avg,
    Case,
    Count,
    DurationField,
    ExpressionWrapper,
    F,
    IntegerField,
    Q,
    Sum,
    Value,
    When,
)
from django.db.models.functions import Coalesce
from django.utils import timezone
from django.utils.translation import gettext_lazy

from app.models import Book, Status

SERIES_LIMIT = 5

FORMAT_LABELS = {
    "audiobook": gettext_lazy("Audiobook"),
    "ebook": gettext_lazy("eBook"),
    "hardcover": gettext_lazy("Hardcover"),
    "paperback": gettext_lazy("Paperback"),
    "": gettext_lazy("Unspecified"),
}


def _local_day(value):
    return timezone.localtime(value).date()


def _day_bounds(first_day, last_day):
    """Return the aware [lower, upper) instants covering whole local days."""
    zone = timezone.get_current_timezone()
    lower = timezone.make_aware(datetime.combine(first_day, time.min), zone)
    upper = timezone.make_aware(
        datetime.combine(last_day + timedelta(days=1), time.min), zone
    )
    return lower, upper


def _previous_window(first_day, last_day):
    """Return the equal-length window directly before the range, as days."""
    length = (last_day - first_day).days + 1
    previous_last = first_day - timedelta(days=1)
    previous_first = previous_last - timedelta(days=length - 1)
    return previous_first, previous_last


def _with_page_count(queryset):
    """Annotate each book's length: audiobooks count 0, others pages or progress."""
    return queryset.annotate(
        page_count=Case(
            When(item__format="audiobook", then=Value(0)),
            default=Coalesce("item__number_of_pages", "progress"),
            output_field=IntegerField(),
        ),
    )


def _finished_books(user, lower=None, upper=None):
    queryset = Book.objects.filter(user=user, status=Status.COMPLETED.value)
    if lower is not None:
        queryset = queryset.filter(end_date__gte=lower, end_date__lt=upper)
    return queryset


def _previous_totals(user, first_day, last_day):
    previous_first, previous_last = _previous_window(first_day, last_day)
    lower, upper = _day_bounds(previous_first, previous_last)
    totals = _with_page_count(_finished_books(user, lower, upper)).aggregate(
        count=Count("id"),
        pages=Sum("page_count"),
    )
    return totals["count"] or 0, totals["pages"] or 0


def _rating_section(finished):
    rated = finished.exclude(score=None)
    totals = rated.aggregate(rated=Count("id"), average=Avg("score"))
    distribution = (
        rated.order_by().values("score").annotate(books=Count("id")).order_by("score")
    )
    return {
        "rated": totals["rated"],
        "average": round(float(totals["average"]), 2)
        if totals["average"] is not None
        else None,
        "distribution": [
            {"score": float(row["score"]), "count": row["books"]}
            for row in distribution
        ],
    }


def _format_section(finished):
    rows = finished.order_by().values("item__format").annotate(books=Count("id"))
    formats = [
        {
            "key": row["item__format"],
            "label": str(
                FORMAT_LABELS.get(row["item__format"], row["item__format"].title())
            ),
            "count": row["books"],
        }
        for row in rows
    ]
    return sorted(formats, key=lambda entry: (-entry["count"], entry["key"]))


def _duration_section(finished):
    timed = finished.filter(
        start_date__isnull=False,
        end_date__gte=F("start_date"),
    ).annotate(
        span=ExpressionWrapper(
            F("end_date") - F("start_date"), output_field=DurationField()
        ),
    )
    average = timed.aggregate(average=Avg("span"))["average"]

    def extreme(ordering):
        row = timed.order_by(ordering).values("item__title", "span").first()
        if row is None:
            return None
        return {
            "title": row["item__title"],
            "days": round(row["span"].total_seconds() / 86400, 1),
        }

    return {
        "average_days": round(average.total_seconds() / 86400, 1)
        if average is not None
        else None,
        "longest": extreme("-span"),
        "shortest": extreme("span"),
    }


def _series_section(finished):
    rows = (
        finished.exclude(item__series_name__isnull=True)
        .exclude(item__series_name="")
        .order_by()
        .values("item__series_name")
        .annotate(books=Count("id"))
        .order_by("-books", "item__series_name")[:SERIES_LIMIT]
    )
    return [{"name": row["item__series_name"], "count": row["books"]} for row in rows]


def build_book_reading_insights(user, start_date, end_date):
    """Return book reading insights for ``user`` over the range, or all time when unbounded.

    Every figure is an aggregate over a fixed number of queries, whatever the
    library size.
    """
    ranged = bool(start_date and end_date)
    if ranged:
        first_day = _local_day(start_date)
        last_day = _local_day(end_date)
        lower, upper = _day_bounds(first_day, last_day)
        finished = _finished_books(user, lower, upper)
        previous_count, previous_pages = _previous_totals(user, first_day, last_day)
        undated_completed = _finished_books(user).filter(end_date__isnull=True).count()
    else:
        finished = _finished_books(user)
        previous_count = previous_pages = None
        undated_completed = 0

    counted = _with_page_count(finished)
    in_length = Q(page_count__gt=0)
    totals = counted.aggregate(
        count=Count("id"),
        pages=Sum("page_count"),
        under_300=Count("id", filter=in_length & Q(page_count__lt=300)),
        between_300_499=Count(
            "id", filter=in_length & Q(page_count__gte=300, page_count__lt=500)
        ),
        from_500=Count("id", filter=in_length & Q(page_count__gte=500)),
        average=Avg("page_count", filter=in_length),
    )
    currently_reading = Book.objects.filter(
        user=user,
        status=Status.IN_PROGRESS.value,
    ).count()

    finished_count = totals["count"] or 0
    return {
        "has_data": finished_count > 0 or currently_reading > 0,
        "finished": {
            "count": finished_count,
            "previous": previous_count,
            "pages": totals["pages"] or 0,
            "previous_pages": previous_pages,
            "count_change": None
            if previous_count is None
            else finished_count - previous_count,
            "pages_change": None
            if previous_pages is None
            else (totals["pages"] or 0) - previous_pages,
        },
        "undated_completed": undated_completed,
        "page_buckets": {
            "under_300": totals["under_300"],
            "300_499": totals["between_300_499"],
            "500_plus": totals["from_500"],
            "average": round(totals["average"] or 0, 1),
        },
        "rating": _rating_section(finished),
        "formats": _format_section(finished),
        "duration": _duration_section(finished),
        "currently_reading": currently_reading,
        "series": _series_section(finished),
    }
