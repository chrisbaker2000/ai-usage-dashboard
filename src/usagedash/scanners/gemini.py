"""Scan Google Antigravity CLI (``agy``) conversation transcripts for Gemini token usage.

Antigravity writes a conversation's steps as JSON Lines at
``<home>/.gemini/antigravity-cli/brain/<conversation>/.system_generated/logs/transcript.jsonl``.
``USER_INPUT`` steps record the active model in ``<USER_SETTINGS_CHANGE>`` blocks, and
``PLANNER_RESPONSE`` steps carry the per-turn ``input_tokens``, ``cache_read_tokens``,
``cache_write_tokens``, ``output_tokens``, and ``thinking_tokens`` counters.

Because the dashboard never runs ``agy`` in the working home ``~/.gemini``, the scanner attributes
transcript usage in a home through the sign-in records ``agy`` itself wrote to
``<home>/.gemini/antigravity-cli/log/cli-*.log``, falling back to the source's observed login
timeline when no sign-in log is present in that home.
"""

import bisect
import hashlib
import json
import logging
import os
import re
import sqlite3
from collections.abc import Mapping, Sequence
from datetime import datetime
from fnmatch import fnmatch
from functools import partial
from pathlib import Path

from usagedash import db
from usagedash.db import Database, FileCursor
from usagedash.errors import UsageDashError
from usagedash.models import UNATTRIBUTED_ACCOUNT_ID, Provider, TokenCounts, UsageKey
from usagedash.paths import directory_identity, same_directory
from usagedash.private import read_file_only_owner_can_change
from usagedash.providers.gemini_cli import SIGNED_IN_LOG_PATTERN, identity_for, signed_in_email
from usagedash.scanners.base import (
    ANCHOR_DIGEST_BYTES,
    NANOSECONDS_PER_SECOND,
    UNKNOWN_MODEL,
    AccountResolver,
    OpenSessionFile,
    ScanReport,
    isolated,
    needs_scan,
    open_session_file,
    parse_json_line,
    session_files,
    stable_backfill_floor_ns,
    token_count,
)
from usagedash.timeutil import from_epoch_seconds, hour_bucket, parse_iso

logger = logging.getLogger(__name__)

GEMINI_DIR_NAME = ".gemini"
ANTIGRAVITY_DIR_NAME = "antigravity-cli"
BRAIN_DIR_NAME = "brain"
SYSTEM_GENERATED_DIR_NAME = ".system_generated"
LOGS_DIR_NAME = "logs"
TRANSCRIPT_FILE_NAME = "transcript.jsonl"
CLI_LOG_DIR_NAME = "log"
CLI_LOG_GLOB = "cli-*.log"
TRANSCRIPT_MAX_DEPTH = 3
_IDENTITY_KEYS = {"device", "inode", "changed_ns"}
PARSER_VERSION = 1

_HEX_ANCHOR = re.compile(rf"[0-9a-f]{{{ANCHOR_DIGEST_BYTES * 2}}}")
_HEX_PREFIX = re.compile(r"[0-9a-f]{64}")
_SETTINGS_BLOCK = re.compile(r"<USER_SETTINGS_CHANGE>(.*?)</USER_SETTINGS_CHANGE>", re.DOTALL)
_MODEL_SELECTION = re.compile(
    r"^The user changed setting `Model Selection` from [^\r\n]+? to (?P<model>[^\r\n]+?)\.(?=\s|$)",
    re.MULTILINE,
)
_TRAILING_PARENS = re.compile(r"(?:\s*\([^()\r\n]*\))+\s*\Z")
_NON_SLUG = re.compile(r"[^a-z0-9.]+")
_AUTH_RECORD_HEADER = re.compile(rb"^[^\]\r\n]*\bserver_oauth\.go[^\]\r\n]*(?:\][^A-Za-z0-9\r\n]*)?applyAuthResult\b")


def normalize_model(raw: str) -> str | None:
    """Turn an Antigravity model setting or identifier into a lowercase slug.

    A trailing parenthetical effort is dropped. A hyphenated decoration already in the id, such as
    ``gemini-4-carbon-medium`` or ``gemini-4-hydrogen-tiered-high``, stays. Pricing maps that
    decoration; this function does not.
    """
    base = _TRAILING_PARENS.sub("", raw).strip()
    slug = _NON_SLUG.sub("-", base.lower()).strip("-.")
    if not slug or slug == "none":
        return None
    return slug


def _model_from_user_input(record: Mapping[str, object]) -> str | None:
    content = record.get("content")
    if not isinstance(content, str):
        return None
    _, request_end, settings = content.rpartition("</USER_REQUEST>")
    if not request_end:
        return None
    selected: str | None = None
    for block in _SETTINGS_BLOCK.finditer(settings):
        for match in _MODEL_SELECTION.finditer(block.group(1)):
            raw_model = match.group("model")
            normalized = normalize_model(raw_model)
            if _TRAILING_PARENS.sub("", raw_model).strip().lower() == "none":
                selected = UNKNOWN_MODEL
            elif normalized is not None:
                selected = normalized
    return selected


def _parse_planner_response(
    record: Mapping[str, object], current_model: str
) -> tuple[datetime, str, TokenCounts] | None:
    timestamp = record.get("created_at")
    if not isinstance(timestamp, str):
        raise ValueError("PLANNER_RESPONSE record has no created_at")
    occurred_at = parse_iso(timestamp)
    input_tokens = token_count(record, "input_tokens")
    cache_read = token_count(record, "cache_read_tokens")
    cache_write = token_count(record, "cache_write_tokens")
    output_tokens = token_count(record, "output_tokens")
    thinking = token_count(record, "thinking_tokens")
    reasoning = token_count(record, "reasoning_tokens")
    reasoning_tokens = thinking if thinking > 0 else reasoning
    counts = TokenCounts(
        input_tokens=input_tokens,
        cache_read_tokens=cache_read,
        cache_write_tokens=cache_write,
        output_tokens=output_tokens,
        reasoning_tokens=reasoning_tokens,
        requests=1,
    )
    if counts.total_tokens == 0 and counts.reasoning_tokens == 0:
        return None
    raw_model = record.get("model")
    if raw_model is not None and not isinstance(raw_model, str):
        raise ValueError("PLANNER_RESPONSE model is not a string")
    normalized = normalize_model(raw_model) if isinstance(raw_model, str) else None
    model = normalized if normalized is not None else current_model
    return occurred_at, model, counts


def _saved_state(cursor: FileCursor | None) -> tuple[str, str, str, str] | None:
    """Read the saved anchor, model, attribution, and prefix digests when all are valid."""
    if cursor is None or not isinstance(cursor.state, dict):
        return None
    state = cursor.state
    if state.keys() != _IDENTITY_KEYS | {"anchor", "model", "attribution", "prefix", "parser_version"}:
        return None
    if type(state["parser_version"]) is not int or state["parser_version"] != PARSER_VERSION:
        return None
    if not all(type(state[key]) is int for key in _IDENTITY_KEYS):
        return None
    anchor = state["anchor"]
    model = state["model"]
    if not isinstance(anchor, str) or _HEX_ANCHOR.fullmatch(anchor) is None:
        return None
    if not isinstance(model, str) or normalize_model(model) != model:
        return None
    attribution = state["attribution"]
    if not isinstance(attribution, str) or _HEX_ANCHOR.fullmatch(attribution) is None:
        return None
    prefix = state["prefix"]
    if not isinstance(prefix, str) or _HEX_PREFIX.fullmatch(prefix) is None:
        return None
    return anchor, model, attribution, prefix


def _is_system_transcript(path: Path) -> bool:
    return path.parent.name == LOGS_DIR_NAME and path.parent.parent.name == SYSTEM_GENERATED_DIR_NAME


def _conversation_label(path: Path) -> str:
    return hashlib.blake2b(path.parents[2].name.encode(), digest_size=6).hexdigest()


def _login_timeline(home: Path) -> list[tuple[datetime, str]]:
    """Read the sign-in records in ``<home>/.gemini/antigravity-cli/log/cli-*.log`` in session order."""
    log_dir = home / GEMINI_DIR_NAME / ANTIGRAVITY_DIR_NAME / CLI_LOG_DIR_NAME
    try:
        entries = list(os.scandir(log_dir))
    except FileNotFoundError:
        return []
    records: list[tuple[int, str, datetime, str]] = []
    for entry in sorted(entries, key=lambda item: item.name):
        if not fnmatch(entry.name, CLI_LOG_GLOB):
            continue
        if not entry.is_file(follow_symlinks=False):
            raise ValueError("sign-in log is not a regular file")
        stat = entry.stat(follow_symlinks=False)
        raw = read_file_only_owner_can_change(Path(entry.path))
        for line in raw.splitlines():
            if _AUTH_RECORD_HEADER.match(line) is not None and SIGNED_IN_LOG_PATTERN.fullmatch(line) is None:
                raise ValueError("sign-in log contains an unrecognized authentication record")
        if SIGNED_IN_LOG_PATTERN.search(raw) is None:
            continue
        email = signed_in_email(raw)
        ended_at = from_epoch_seconds(stat.st_mtime_ns / NANOSECONDS_PER_SECOND)
        records.append((stat.st_mtime_ns, entry.name, ended_at, email))
    records.sort(key=lambda item: (item[0], item[1]))
    return [(ended_at, email) for _mtime_ns, _name, ended_at, email in records]


def _email_at(timeline: Sequence[tuple[datetime, str]], occurred_at: datetime) -> str | None:
    if not timeline:
        return None
    index = bisect.bisect_left(timeline, occurred_at, key=lambda entry: entry[0])
    return timeline[min(index, len(timeline) - 1)][1]


def _account_id(conn: sqlite3.Connection, email: str, now: datetime) -> int:
    existing = db.find_account_id(conn, Provider.GEMINI, email.lower())
    if existing is not None:
        return existing
    return db.upsert_account(conn, identity_for(email), now)


def _unattributed(_moment: datetime) -> int:
    return UNATTRIBUTED_ACCOUNT_ID


def _read_lines(
    opened: OpenSessionFile, initial_model: str
) -> tuple[list[tuple[datetime, str, TokenCounts]], str, int]:
    model = initial_model
    records: list[tuple[datetime, str, TokenCounts]] = []
    malformed = 0
    for raw_line in opened.lines():
        if not raw_line.strip():
            continue
        try:
            parsed = parse_json_line(raw_line)
            if not isinstance(parsed, dict):
                raise ValueError("transcript line is not a JSON object")
            step_type = parsed.get("type")
            if step_type == "USER_INPUT":
                selected = _model_from_user_input(parsed)
                if selected is not None:
                    model = selected
            elif step_type == "PLANNER_RESPONSE":
                response = _parse_planner_response(parsed, model)
                if response is not None:
                    records.append(response)
        except ValueError:
            malformed += 1
    return records, model, malformed


def _aggregate_usage(
    conn: sqlite3.Connection,
    records: Sequence[tuple[datetime, str, TokenCounts]],
    log_timeline: Sequence[tuple[datetime, str]],
    fallback_resolver: AccountResolver,
    now: datetime,
) -> dict[UsageKey, TokenCounts]:
    usage: dict[UsageKey, TokenCounts] = {}
    account_cache: dict[str, int] = {}
    for occurred_at, model, counts in records:
        email = _email_at(log_timeline, occurred_at)
        if email is None:
            account_id = fallback_resolver(occurred_at)
        else:
            normalized_email = email.lower()
            cached = account_cache.get(normalized_email)
            if cached is None:
                cached = _account_id(conn, email, now)
                account_cache[normalized_email] = cached
            account_id = cached
        key = UsageKey(account_id=account_id, bucket_hour=hour_bucket(occurred_at), model=model)
        usage[key] = usage.get(key, TokenCounts()).plus(counts)
    return usage


def _scan_file(
    path: Path,
    file_key: str,
    cursor: FileCursor | None,
    database: Database,
    log_timeline: Sequence[tuple[datetime, str]],
    fallback_resolver: AccountResolver,
    now: datetime,
    floor_ns: int,
) -> ScanReport:
    saved = _saved_state(cursor)
    attribution = hashlib.blake2b(
        json.dumps([(ended.isoformat(), email.lower()) for ended, email in log_timeline]).encode(),
        digest_size=ANCHOR_DIGEST_BYTES,
    ).hexdigest()
    same_attribution = saved is not None and saved[2] == attribution
    should_scan = needs_scan(cursor, path.stat(), floor_ns)
    if not should_scan and (cursor is None or same_attribution):
        return ScanReport()
    if cursor is not None and saved is None:
        logger.warning(
            "%s: saved scan state for %s could not be read back; reading the file afresh",
            Provider.GEMINI.value,
            _conversation_label(path),
        )
    with open_session_file(path) as opened:
        resumable = same_attribution and saved is not None
        resumed = opened.resume(
            cursor if resumable else None,
            saved[0] if saved is not None else None,
            saved_prefix=saved[3] if saved is not None else "",
        )
        saved_model = saved[1] if saved is not None else UNKNOWN_MODEL
        model = saved_model if resumed else UNKNOWN_MODEL
        records, model, malformed = _read_lines(opened, model)
        position = opened.position(
            {
                "anchor": opened.anchor,
                "model": model,
                "attribution": attribution,
                "prefix": opened.prefix_digest,
                "parser_version": PARSER_VERSION,
            }
        )
    replace_file = cursor is not None and not resumed
    with database.connect() as conn:
        usage = _aggregate_usage(conn, records, log_timeline, fallback_resolver, now)
        if replace_file:
            db.replace_file_usage(conn, Provider.GEMINI, file_key, usage)
        else:
            db.add_file_usage(conn, Provider.GEMINI, file_key, usage)
        db.save_cursor(conn, Provider.GEMINI, file_key, position)
    return ScanReport(files_read=1, malformed_records=malformed)


def _scan_home(
    home: Path,
    database: Database,
    cursors: Mapping[str, FileCursor],
    fallback_resolver: AccountResolver,
    now: datetime,
    floor_ns: int,
) -> ScanReport:
    brain_dir = home / GEMINI_DIR_NAME / ANTIGRAVITY_DIR_NAME / BRAIN_DIR_NAME
    paths, report = session_files(brain_dir, TRANSCRIPT_FILE_NAME, depth=TRANSCRIPT_MAX_DEPTH)
    if report.files_failed:
        report = ScanReport(files_failed=report.files_failed, first_failure="transcript discovery failed")
    paths = [path for path in paths if _is_system_transcript(path)]
    if not paths:
        return report
    try:
        log_timeline = _login_timeline(home)
    except (OSError, UsageDashError, ValueError) as error:
        return report.merged(ScanReport(files_failed=len(paths), first_failure=f"sign-in logs: {type(error).__name__}"))
    for path in paths:
        scan_file = partial(
            _scan_file,
            path,
            str(path),
            cursors.get(str(path)),
            database,
            log_timeline,
            fallback_resolver,
            now,
            floor_ns,
        )
        report = report.merged(isolated(_conversation_label(path), scan_file))
    return report


class GeminiTranscriptScanner:
    def __init__(self, home: Path, *, working_home: Path | None = None):
        self._home = directory_identity(home)
        extra = None if working_home is None else directory_identity(working_home)
        self._working_home = None if extra is not None and same_directory(self._home, extra) else extra
        self._backfill_floor_ns: list[int] = []

    @property
    def provider(self) -> Provider:
        return Provider.GEMINI

    def scan(
        self, database: Database, resolve_account: AccountResolver, now: datetime, backfill_days: int
    ) -> ScanReport:
        floor_ns = stable_backfill_floor_ns(self._backfill_floor_ns, now, backfill_days)
        with database.read() as conn:
            cursors = db.load_cursors(conn, Provider.GEMINI)
        report = _scan_home(self._home, database, cursors, resolve_account, now, floor_ns)
        if self._working_home is not None:
            report = report.merged(_scan_home(self._working_home, database, cursors, _unattributed, now, floor_ns))
        return report
