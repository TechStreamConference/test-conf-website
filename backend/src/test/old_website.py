"""Builds made-up backups of the old website."""

import io
import tarfile
from collections.abc import Mapping
from collections.abc import Sequence
from pathlib import Path
from typing import Final

import zstandard

# The columns that the export needs, and some that it must ignore.
_COLUMNS: Mapping[str, tuple[str, ...]] = {
    "Account": ("user_id", "email", "deleted_at"),
    "Event": (
        "id",
        "title",
        "subtitle",
        "start_date",
        "end_date",
        "discord_url",
        "twitch_url",
        "presskit_url",
        "youtube_channel_url",
        "trailer_url",
        "trailer_poster_url",
        "trailer_subtitles_url",
        "description_headline",
        "description",
        "call_for_papers_start",
        "call_for_papers_end",
        "publish_date",
        "frontpage_date",
        "schedule_visible_from",
        "deleted_at",
    ),
    "Guest": ("talk_id", "user_id", "deleted_at"),
    "MediaPartner": (
        "id",
        "event_id",
        "url",
        "logo",
        "logo_alternative",
        "name",
        "alt_text",
        "copyright",
        "visible_from",
        "deleted_at",
    ),
    "PossibleTalkDuration": ("id", "talk_id", "duration", "deleted_at"),
    "SocialMediaLink": (
        "id",
        "social_media_type_id",
        "user_id",
        "url",
        "approved",
        "requested_changes",
        "updated_at",
        "deleted_at",
    ),
    "SocialMediaType": ("id", "name", "deleted_at"),
    "Speaker": (
        "id",
        "user_id",
        "event_id",
        "name",
        "short_bio",
        "bio",
        "photo",
        "is_approved",
        "visible_from",
        "requested_changes",
        "deleted_at",
    ),
    "Tag": ("id", "text", "color_index", "deleted_at"),
    "Talk": (
        "id",
        "event_id",
        "user_id",
        "title",
        "description",
        "notes",
        "is_approved",
        "requested_changes",
        "time_slot_id",
        "time_slot_accepted",
        "youtube_url",
        "deleted_at",
    ),
    "TalkDurationChoice": ("duration", "deleted_at"),
    "TalkHasTag": ("id", "talk_id", "tag_id"),
    "TimeSlot": ("id", "event_id", "start_time", "duration", "is_special", "deleted_at"),
}
COLUMNS: Mapping[str, tuple[str, ...]] = {
    **_COLUMNS,
    "Sponsor": _COLUMNS["MediaPartner"],
    "TeamMember": _COLUMNS["Speaker"],
}

type Value = str | int | None
type Tables = Mapping[str, Sequence[Mapping[str, Value]]]


def _literal(value: Value) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, int):
        return str(value)
    escaped: Final = value.replace("\\", "\\\\").replace("'", "\\'").replace("\n", "\\n").replace('"', '\\"')
    return f"'{escaped}'"


def database_dump(tables: Tables) -> str:
    """A dump in the format of `mariadb-dump`. Missing values are `NULL`."""
    statements: Final[list[str]] = ["/*M!999999\\- enable the sandbox mode */"]
    for table, columns in COLUMNS.items():
        definitions = ",\n".join(f"  `{column}` text DEFAULT NULL" for column in columns)
        statements.append(f"CREATE TABLE `{table}` (\n{definitions},\n  KEY `key` (`id`)\n) ENGINE=InnoDB;")
        rows = [f"({','.join(_literal(row.get(column)) for column in columns)})" for row in tables.get(table, [])]
        if rows:
            statements.append(f"INSERT INTO `{table}` VALUES\n{',\n'.join(rows)};")
    return "\n".join(statements)


def tar(files: Mapping[str, bytes]) -> bytes:
    output: Final = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w") as archive:
        for name, content in files.items():
            member = tarfile.TarInfo(name)
            member.size = len(content)
            archive.addfile(member, io.BytesIO(content))
    return output.getvalue()


def write_archive(path: Path, files: Mapping[str, bytes]) -> None:
    _ = path.write_bytes(zstandard.compress(tar(files)))


def write_backup(path: Path, tables: Tables, images: Mapping[str, bytes]) -> None:
    """Writes a backup from January 1, 2030, 12:00 UTC."""
    write_archive(
        path,
        {
            "db_test_conf.sql": database_dump(tables).encode(),
            "uploads.tar": tar({f"./{name}": content for name, content in images.items()}),
            "manifest.txt": b"site: example.com\ntimestamp_utc: 20300101T120000Z\n",
        },
    )
