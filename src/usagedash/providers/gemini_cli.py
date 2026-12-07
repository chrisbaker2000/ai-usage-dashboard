"""A standing Gemini login, read through Google's Antigravity CLI (``agy``).

``agy -p /usage --output-format json`` answers a read-only slash command without starting a conversation
or calling a model (``num_turns`` 0, no tokens; verified on agy 1.4.10, 2026-10-29). The CLI authenticates
with the login in its home and refreshes that login itself.

The home is the child's ``HOME``: agy has no variable of its own that names one. Its login is a keychain
item with a fixed name, found through ``HOME``, so the home carries its own keychain
(``home_keychain``), unlocked before every read.

The answer does not say whose quota it is. The CLI logs that as it signs in, so every read sends the
CLI's log to a file of its own in the home, emptied first, and takes the identity from what that one run
wrote. A record from another run cannot be read as this one's.
"""

import logging
import os
import re
import time
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path

from pydantic import Field, ValidationError

from usagedash.errors import (
    ConfigError,
    CredentialExpiredError,
    CredentialUnavailableError,
    ProviderRequestError,
    ProviderSchemaError,
)
from usagedash.home_keychain import holds_item, unlock_home_keychain
from usagedash.models import (
    FULL_PERCENT,
    MAX_WINDOW_SECONDS,
    AccountIdentity,
    Fact,
    Provider,
    QuotaReading,
    QuotaWindow,
)
from usagedash.paths import directory_identity
from usagedash.private import open_private_file, read_file_only_owner_can_change
from usagedash.providers.base import (
    DAY_SECONDS,
    WEEK_SECONDS,
    duration_key_and_label,
    ensure_same_login,
    slugify,
    with_unique_keys,
)
from usagedash.providers.codex import unreadable_limits_fact
from usagedash.rpc import JsonLineProcess, Message, child_environment
from usagedash.validation import Identifier, Instant, LenientModel, schema_boundary

logger = logging.getLogger(__name__)

CLI_TIMEOUT_SECONDS = 45.0
PRINT_TIMEOUT = "40s"
"""agy's own limit on the run, inside ``CLI_TIMEOUT_SECONDS`` so the CLI gives up first and says so."""
SERVICE_NAME = "Antigravity CLI"
HOME_ENV = "HOME"
INHERITED_ENV_PREFIXES_TO_DROP = ("AGY_", "ANTIGRAVITY_", "CLOUDSDK_", "GCLOUD_", "GEMINI_", "GOOGLE_", "JETSKI_")
USAGE_COMMAND = "usage"
CLI_ARGUMENTS = ("-p", f"/{USAGE_COMMAND}", "--output-format", "json", "--print-timeout", PRINT_TIMEOUT)
READ_LOG_FILE_NAME = "usagedash-read.log"
SUCCESS_STATUS = "SUCCESS"
SIGN_IN_REFUSED_ERROR = "authentication failed or timed out"
"""What agy answers when it could not sign in, with no login or with one that failed (agy 1.4.10)."""
LOGIN_KEYCHAIN_SERVICE = "gemini"
LOGIN_KEYCHAIN_ACCOUNT = "antigravity"
"""The keychain item agy keeps its login in (agy 1.4.10). Only its presence is ever checked."""
BLOCKING_BUCKET_PREFIX = "gemini-"
"""Buckets of the Gemini pool, whose ids start with this. Only that pool marks the account out of quota."""
SIGNED_IN_LOG_PATTERN = re.compile(
    rb"^I\d{4} \d{2}:\d{2}:\d{2}\.\d{6} +\d+ server_oauth\.go:\d+\] applyAuthResult: (?P<fields>[^\n]*?)\r?$",
    re.MULTILINE,
)
"""A sign-in record agy logs once it has authenticated (``server_oauth.go``, agy 1.4.10), by its header.

A record is found by its glog header at the start of a line, so the same words quoted inside another
record, such as a plugin's message, are not a sign-in. What follows the header must then be
``SIGNED_IN_FIELDS`` exactly, or the run is refused: a record that is there but cannot be read is never
skipped, because the records left would name the account.
"""
SIGNED_IN_FIELDS = re.compile(
    rb"email=(?P<email>[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+), "
    rb"authMethod=(?P<method>[A-Za-z_]+)(?:, [^\r\n]*)?"
)
"""The fields of a sign-in record. The email becomes the account key, so it must be one: ASCII letters,
digits and ``._%+-`` before one ``@``, and a domain of at least two labels. A placeholder such as
``unknown`` would otherwise be one account for every login that logged it.
"""

_WINDOW_LENGTHS = {"weekly": WEEK_SECONDS, "daily": DAY_SECONDS}
_HOURS_OR_DAYS = re.compile(r"(?P<count>[1-9][0-9]{0,3})(?P<unit>[hd])")
_SECONDS_PER_UNIT = {"h": 3600, "d": DAY_SECONDS}


class _Bucket(LenientModel):
    id: Identifier
    window: str | None = None
    remaining_fraction: float = Field(ge=0, le=1)
    reset_time: Instant | None = None


class _Group(LenientModel):
    name: Identifier
    buckets: list[object] = Field(default_factory=list)
    """Each bucket is validated by itself (``parse_usage``): one of another pool that cannot be read costs
    only itself; a Gemini-pool bucket, or one whose pool cannot be told, fails the reading."""


class _UsageData(LenientModel):
    groups: list[_Group]


class _Command(LenientModel):
    name: str
    data: _UsageData


class _Answer(LenientModel):
    status: str
    error: str | None = None
    command: _Command | None = None


def cli_environment(base: Mapping[str, str], home: Path) -> dict[str, str]:
    """Build the child environment for an agy run against ``home`` (see ``rpc.child_environment``).

    ``HOME`` is the home. agy also signs in from ``GEMINI_API_KEY``, ``AGY_ADC_AUTH``, and Google's
    application default credentials ahead of the login in its keychain, and this package records what it
    answers as that login's, so those variables are dropped.
    """
    return child_environment(base, INHERITED_ENV_PREFIXES_TO_DROP, {HOME_ENV: str(home)})


def window_seconds(window: str | None) -> int | None:
    """Turn agy's name for a window (``weekly``, ``5h``) into its length, or None for a name not known.

    A length past ``MAX_WINDOW_SECONDS`` is not one a window can have, so it is not known either.
    """
    if window is None:
        return None
    known = _WINDOW_LENGTHS.get(window)
    if known is not None:
        return known
    match = _HOURS_OR_DAYS.fullmatch(window)
    if match is None:
        return None
    seconds = int(match["count"]) * _SECONDS_PER_UNIT[match["unit"]]
    return seconds if seconds <= MAX_WINDOW_SECONDS else None


def _bucket_window(group: _Group, bucket: _Bucket) -> QuotaWindow:
    seconds = window_seconds(bucket.window)
    _length_key, label = duration_key_and_label(seconds)
    return QuotaWindow(
        key=slugify(bucket.id),
        label=f"{group.name}: {label}",
        used_percent=max(0.0, (1 - bucket.remaining_fraction) * FULL_PERCENT),
        resets_at=bucket.reset_time,
        window_seconds=seconds,
        blocking=bucket.id.startswith(BLOCKING_BUCKET_PREFIX),
    )


def parse_usage(answer: Message) -> tuple[tuple[QuotaWindow, ...], tuple[Fact, ...]]:
    """Convert agy's ``/usage`` answer into quota windows and display facts.

    A bucket of the Gemini pool that cannot be read fails the reading: that pool decides whether the
    account is out of quota. One of another pool is left out and counted on the card.

    Raises:
        CredentialExpiredError: if agy could not sign in with the home's login. agy says the same when
            there is no login and when signing in failed or timed out (an outage, a revoked refresh
            token), so this does not say there is no login; ``GeminiCliSource`` finds that out.
        ProviderRequestError: if agy reports any other failure. Its own text is not kept.
        ProviderSchemaError: if the answer has an unexpected shape, or no readable Gemini bucket.
    """
    with schema_boundary(f"{SERVICE_NAME} usage"):
        parsed = _Answer.model_validate(answer)
    if parsed.status != SUCCESS_STATUS:
        if parsed.error == SIGN_IN_REFUSED_ERROR:
            raise CredentialExpiredError(
                f"{SERVICE_NAME} could not sign in with this home's login (failed or timed out); "
                "if it persists, run `usagedash login gemini`"
            )
        raise ProviderRequestError(f"{SERVICE_NAME} reported an error")
    if parsed.command is None or parsed.command.name != USAGE_COMMAND:
        raise ProviderSchemaError(f"{SERVICE_NAME} answered something other than its usage")
    windows: list[QuotaWindow] = []
    unreadable = 0
    with schema_boundary(f"{SERVICE_NAME} usage"):
        for group_position, group in enumerate(parsed.command.data.groups):
            for bucket_position, raw in enumerate(group.buckets):
                try:
                    windows.append(_bucket_window(group, _Bucket.model_validate(raw)))
                except ValidationError:
                    if _names_a_blocking_bucket(raw):
                        raise
                    # Why positions: the card says the log tells which, and the ids are the CLI's text.
                    logger.warning(
                        "Leaving out Antigravity usage bucket %d of group %d that failed validation",
                        bucket_position,
                        group_position,
                    )
                    unreadable += 1
    if not any(window.blocking for window in windows):
        raise ProviderSchemaError(f"{SERVICE_NAME} reported no window of the Gemini pool")
    facts = (unreadable_limits_fact(unreadable),) if unreadable else ()
    return with_unique_keys(windows), facts


def _names_a_blocking_bucket(raw: object) -> bool:
    """Report whether an unreadable bucket says it belongs to the Gemini pool, or says nothing that tells.

    The id is read as a readable bucket's is (``Identifier`` strips it), so a padded Gemini id is a
    Gemini bucket either way, and a blank one tells nothing.
    """
    if not isinstance(raw, dict):
        return True
    bucket_id = raw.get("id")
    if not isinstance(bucket_id, str) or bucket_id.strip() == "":
        return True
    return bucket_id.strip().startswith(BLOCKING_BUCKET_PREFIX)


def signed_in_email(log: bytes) -> str:
    """Return the account one agy run logged as signing in.

    Every sign-in record of the run must be readable (``SIGNED_IN_FIELDS``) and name the same account.
    The account is the key ``identity_for`` stores, so letter case alone is the same account. A run that
    signed in twice as different accounts read its quota for one of them, and nothing says which.

    Raises:
        ProviderSchemaError: if the run logged no sign-in, or a sign-in record that cannot be read.
        NoQuotaDataError: if it logged sign-ins as different accounts.
    """
    emails: set[str] = set()
    for record in SIGNED_IN_LOG_PATTERN.finditer(log):
        fields = SIGNED_IN_FIELDS.fullmatch(record["fields"])
        if fields is None:
            raise ProviderSchemaError(f"{SERVICE_NAME} logged a sign-in record that cannot be read")
        emails.add(fields["email"].decode("ascii"))
    if not emails:
        raise ProviderSchemaError(f"{SERVICE_NAME} did not log who is signed in")
    first, *others = sorted(emails)
    for other in others:
        ensure_same_login(identity_for(first).external_id, identity_for(other).external_id, "Gemini")
    return first


def identity_for(email: str) -> AccountIdentity:
    """The identity of a Gemini login. Google's email is the only name agy gives an account, so it is the key."""
    return AccountIdentity(provider=Provider.GEMINI, external_id=email.lower(), default_label=email, email=email)


class GeminiCliSource:
    """One home holding a Gemini login that only this dashboard uses.

    The login's identity is only known from the CLI's runs, so it is remembered between reads, dropped as
    each read starts, and set again only from a run that logged who signed in.
    """

    def __init__(
        self,
        home: Path,
        command: Sequence[str],
        base_environment: Mapping[str, str] | None = None,
        *,
        helper_directory: Path | None = None,
    ):
        self._home = directory_identity(home)
        self._command = tuple(command)
        self._base_environment = base_environment
        self._helper_directory = helper_directory
        self._last_identity: AccountIdentity | None = None

    @property
    def source_id(self) -> str:
        return f"gemini:{self._home}"

    @property
    def home(self) -> Path:
        """The directory this source reads, identified once when the source was built."""
        return self._home

    @property
    def provider(self) -> Provider:
        return Provider.GEMINI

    def current_identity(self) -> AccountIdentity | None:
        """Return who the CLI last said is signed in; this source never opens the keychain item."""
        return self._last_identity

    def read_quota(self, now: datetime) -> QuotaReading:
        self._last_identity = None
        unlock_home_keychain(self._home)
        log_path = self._home / READ_LOG_FILE_NAME
        self._start_an_empty_log(log_path)
        environment = cli_environment(
            os.environ if self._base_environment is None else self._base_environment, self._home
        )
        deadline = time.monotonic() + CLI_TIMEOUT_SECONDS
        with JsonLineProcess(
            [*self._command, *CLI_ARGUMENTS, "--log-file", str(log_path)],
            env=environment,
            cwd=self._home,
            service=SERVICE_NAME,
            helper_directory=self._helper_directory,
            fallback_name=self.provider.command_name,
        ) as process:
            # Why: without a login agy prints a sign-in link and waits for a pasted code. End of input
            # makes it give up at once.
            process.close_input()
            answer = process.receive(lambda message: "status" in message, deadline)
            # Why wait: agy writes its log as it exits, and stopping it would lose the sign-in record.
            exit_status = process.wait_for_exit(deadline)
        try:
            windows, facts = parse_usage(answer)
        except CredentialExpiredError:
            if holds_item(self._home, LOGIN_KEYCHAIN_SERVICE, LOGIN_KEYCHAIN_ACCOUNT) is False:
                raise CredentialUnavailableError(
                    "no Gemini login in this home yet; run `usagedash login gemini`"
                ) from None
            raise
        # Why after parsing: a refused sign-in also exits with a failure, and it must still be reported as that.
        if exit_status != 0:
            raise ProviderRequestError(f"{SERVICE_NAME} exited with status {exit_status}")
        identity = identity_for(signed_in_email(self._read_log(log_path)))
        self._last_identity = identity
        return QuotaReading(identity=identity, windows=windows, observed_at=now, source="api", facts=facts)

    def _start_an_empty_log(self, log_path: Path) -> None:
        """Leave an empty owner-only file at ``log_path``, so what is read afterwards is only this run's.

        Raises:
            ProviderRequestError: if it cannot be replaced or created.
        """
        try:
            log_path.unlink(missing_ok=True)
            os.close(open_private_file(log_path))
        except (OSError, ConfigError) as error:
            raise ProviderRequestError(f"cannot prepare the {SERVICE_NAME} log: {type(error).__name__}") from None

    def _read_log(self, log_path: Path) -> bytes:
        """Read what this run logged, refusing a file another account could have changed.

        Raises:
            ProviderSchemaError: if there is no log. The CLI was given its path and exited.
            ProviderRequestError: if it is not a file only this account can change, or cannot be read.
        """
        try:
            return read_file_only_owner_can_change(log_path)
        except FileNotFoundError:
            raise ProviderSchemaError(f"{SERVICE_NAME} wrote no log") from None
        except ConfigError as error:
            raise ProviderRequestError(f"cannot read the {SERVICE_NAME} log: {type(error).__name__}") from None
