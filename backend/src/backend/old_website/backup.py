"""Reads a backup of the old website without writing its content to disk."""

import io
import re
import tarfile
from collections.abc import Mapping
from datetime import UTC
from datetime import datetime
from pathlib import Path
from pathlib import PurePosixPath
from typing import Final
from typing import NamedTuple
from typing import final

import zstandard

_MANIFEST_NAME = "manifest.txt"
_DATABASE_NAME = "db_test_conf.sql"
_IMAGES_NAME = "uploads.tar"

# The parts of a dump that `mariadb-dump` writes. A large table has several `INSERT` statements.
_CREATE_TABLE = re.compile(r"^CREATE TABLE `(?P<table>\w+)` \((?P<body>.*?)^\)", re.MULTILINE | re.DOTALL)
_COLUMN = re.compile(r"^  `(\w+)`", re.MULTILINE)
_ANY_INSERT = re.compile(r"^INSERT\b", re.MULTILINE)
_INSERT = re.compile(r"INSERT INTO `(?P<table>\w+)` VALUES\s*")
_VALUE = re.compile(r"'(?P<text>(?:[^'\\]|\\.|'')*)'|(?P<null>NULL)|(?P<number>-?[0-9.]+)", re.DOTALL)
_ESCAPED_CHARACTER = re.compile(r"\\(?P<character>.)|''", re.DOTALL)
_SPECIAL_CHARACTERS: Mapping[str, str] = {"0": "\0", "Z": "\x1a", "b": "\b", "n": "\n", "r": "\r", "t": "\t"}

type Row = dict[str, str | None]


@final
class InvalidBackupError(Exception):
    """The backup lacks a file, or its database dump has an unknown format."""


@final
class Backup(NamedTuple):
    created_at: datetime
    # The rows of all tables, also of those that are empty.
    tables: Mapping[str, list[Row]]
    # The uploaded images by file name.
    images: Mapping[str, bytes]


def read_backup(path: Path) -> Backup:
    """Reads a backup, which is a tar archive that is compressed with Zstandard."""
    with (
        path.open("rb") as file,
        zstandard.ZstdDecompressor().stream_reader(file) as stream,
        tarfile.open(fileobj=stream, mode="r|") as archive,
    ):
        files: Final = _read_files(archive)
    missing: Final = {_MANIFEST_NAME, _DATABASE_NAME, _IMAGES_NAME} - files.keys()
    if missing:
        message: Final = f"The backup lacks the files {sorted(missing)}."
        raise InvalidBackupError(message)
    with tarfile.open(fileobj=io.BytesIO(files[_IMAGES_NAME])) as images:
        return Backup(
            created_at=_creation_time(files[_MANIFEST_NAME].decode()),
            tables=_parse_tables(files[_DATABASE_NAME].decode()),
            images=_read_files(images),
        )


def _read_files(archive: tarfile.TarFile) -> dict[str, bytes]:
    """The content of all files by their name without directories. Raises `InvalidBackupError` if two files have the
    same name, because one of them would silently replace the other one.
    """
    files: Final[dict[str, bytes]] = {}
    for member in archive:
        file = archive.extractfile(member)
        if file is not None:
            name = PurePosixPath(member.name).name
            if name in files:
                message = f"The backup contains several files with the name {name}."
                raise InvalidBackupError(message)
            files[name] = file.read()
    return files


def _creation_time(manifest: str) -> datetime:
    match: Final = re.search(r"^timestamp_utc: (\d{8}T\d{6})Z$", manifest, re.MULTILINE)
    if match is None:
        raise InvalidBackupError("The manifest lacks the time of the backup.")
    return datetime.strptime(match[1], "%Y%m%dT%H%M%S").replace(tzinfo=UTC)


def _parse_tables(dump: str) -> dict[str, list[Row]]:
    columns: Final = {match["table"]: _COLUMN.findall(match["body"]) for match in _CREATE_TABLE.finditer(dump)}
    tables: Final[dict[str, list[Row]]] = {table: [] for table in columns}
    # Text in the database could look like a statement, so the search continues only after the end of the last one.
    position = 0
    while (start := _ANY_INSERT.search(dump, position)) is not None:
        match = _INSERT.match(dump, start.start())
        if match is None:
            message = f"The `INSERT` statement at position {start.start()} of the database dump is unknown."
            raise InvalidBackupError(message)
        rows, position = _parse_rows(dump, match.end())
        table = match["table"]
        try:
            tables[table].extend(dict(zip(columns[table], row, strict=True)) for row in rows)
        except (KeyError, ValueError) as error:
            message = f"The rows of the table {table} don't fit its columns."
            raise InvalidBackupError(message) from error
    return tables


def _parse_rows(dump: str, position: int) -> tuple[list[list[str | None]], int]:
    """Parses rows such as `(1,'text',NULL),(2,'text',NULL);` and returns the position after them."""

    def next_character(expected: str) -> str:
        nonlocal position
        while dump[position : position + 1].isspace():
            position += 1
        character: Final = dump[position : position + 1]
        if not character or character not in expected:
            message: Final = f"Expected one of `{expected}` at position {position} of the database dump."
            raise InvalidBackupError(message)
        position += 1
        return character

    rows: Final[list[list[str | None]]] = []
    while True:
        _ = next_character("(")
        row: list[str | None] = []
        while True:
            value = _VALUE.match(dump, position)
            if value is None:
                message = f"Expected a value at position {position} of the database dump."
                raise InvalidBackupError(message)
            position = value.end()
            row.append(_parse_value(value))
            if next_character(",)") == ")":
                break
        rows.append(row)
        if next_character(",;") == ";":
            return rows, position


def _parse_value(value: re.Match[str]) -> str | None:
    if value["null"] is not None:
        return None
    if value["number"] is not None:
        return value["number"]
    return _ESCAPED_CHARACTER.sub(_unescape, value["text"])


def _unescape(match: re.Match[str]) -> str:
    character: Final[str | None] = match["character"]
    return "'" if character is None else _SPECIAL_CHARACTERS.get(character, character)
