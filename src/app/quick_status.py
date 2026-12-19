"""Rules for the one-tap status control shared by media cards and detail pages."""

from app.models import MediaTypes, Status

# These types use the generic consumption API. Episodes, videos and music
# entities have different write semantics and must keep their own actions.
QUICK_STATUS_MEDIA_TYPES = frozenset(
    {
        MediaTypes.MOVIE.value,
        MediaTypes.TV.value,
        MediaTypes.SEASON.value,
        MediaTypes.ANIME.value,
        MediaTypes.MANGA.value,
        MediaTypes.BOOK.value,
        MediaTypes.COMIC.value,
        MediaTypes.COMIC_ISSUE.value,
        MediaTypes.GAME.value,
        MediaTypes.BOARDGAME.value,
    },
)

QUICK_STATUS_OPTIONS = (
    Status.PLANNING.value,
    Status.IN_PROGRESS.value,
    Status.PAUSED.value,
    Status.COMPLETED.value,
    Status.DROPPED.value,
)


def quick_status_identity(
    media_type,
    source,
    media_id,
    season_number,
    instance,
):
    """Return the identity the status control writes to, or None when it must not offer one.

    `instance` is the viewer's tracked entry for the item, or None. A manual
    item is only changed through the tracking dialog until it is tracked.
    """
    if media_type not in QUICK_STATUS_MEDIA_TYPES or not source or not media_id:
        return None
    if source == "manual" and instance is None:
        return None
    return {
        "identity": {
            "mediaType": media_type,
            "source": source,
            "mediaId": str(media_id),
            "seasonNumber": season_number,
            "instanceId": getattr(instance, "id", None),
        },
        "tracked": instance is not None,
        "status": (
            getattr(instance, "aggregated_status", None)
            or getattr(instance, "status", None)
            or ""
        ),
    }
