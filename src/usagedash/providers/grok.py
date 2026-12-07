"""Grok Build source.

Who is signed in comes from the home's auth file, except when that file holds a Cursor hub session.
Usage comes from a reader handed to this source, which asks the Grok CLI for the signed-in account's
plan window, so every reading is the provider's own answer for the credential in the home.

The unified CLI stores a Cursor hub session in that file, newer than the xAI login it was minted
from. That session's user id is not an account. While the session is what authenticates ``grok usage``,
the account is whoever ``grok whoami`` names, which can be a different person from the xAI login left
in the file (grok 2.0.7, 2026-12-02). With no hub session, the xAI login is who a successful read is
stored under.

The CLI also writes billing to its log, and reading that would cost nothing. It is not used. A log
record does not say whose it is, and attributing one to a login by when it was written cannot be made
exact: a token refresh and a new sign-in both write a new credential, a switch to another account and
back leaves no trace between two looks, and a request begun under one login can be logged after the
next one starts.
"""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, Protocol, Self, runtime_checkable

from pydantic import BeforeValidator, Field, TypeAdapter, ValidationError, model_validator

from usagedash.credentials import read_json_object
from usagedash.errors import CredentialExpiredError, CredentialUnavailableError, ProviderSchemaError
from usagedash.models import MAX_WINDOW_SECONDS, AccountIdentity, Fact, Provider, QuotaReading, QuotaWindow
from usagedash.paths import directory_identity
from usagedash.providers.base import QuotaSource, ensure_same_login
from usagedash.timeutil import parse_iso
from usagedash.validation import (
    AccessToken,
    DecimalAmount,
    LenientModel,
    OptionalIdentifier,
    UsedPercent,
)

AUTH_FILE_NAME = "auth.json"
ACCESS_TOKEN_FIELD = "key"  # noqa: S105 - the name of the auth file's token field, not a token
ENTRY_NAME_SEPARATOR = "::"
"""What a login's name in the auth file holds, between its issuer and its id (grok 1.0.46)."""
CURSOR_HUB_ISSUER = "cursor"
"""The issuer of the hub session the unified CLI stores beside the xAI login (grok 2.0, ``cursor::session``).

That session is how the CLI reaches the plan limit. It is not a second account, and its creation time
is later than the xAI login it was minted from.
"""
TOKEN_EXPIRY_MARGIN = timedelta(minutes=5)
_ACCESS_TOKEN = TypeAdapter(AccessToken)
_NEVER_CREATED = datetime.min.replace(tzinfo=UTC)

_PERIOD_NAMES: dict[str, tuple[str, str]] = {
    "USAGE_PERIOD_TYPE_WEEKLY": ("weekly", "Weekly credits"),
    "USAGE_PERIOD_TYPE_MONTHLY": ("monthly", "Monthly credits"),
    "USAGE_PERIOD_TYPE_DAILY": ("daily", "Daily credits"),
}
_DEFAULT_PERIOD_NAME = ("credits", "Credits")
NOTHING_USED_PERCENT = 0.0
UNSTATED_USAGE_FACT = Fact("Credits used", "Not stated by Grok, which leaves the figure out at zero")


def _exact_instant(value: object) -> datetime:
    """Parse a time only when a datetime can hold it exactly.

    Digits past a microsecond are dropped by a datetime. Two credential times a hundred nanoseconds
    apart would then be one credential, and a refresh during the read would look like no change. A
    billing period one nanosecond past the cap, or one nanosecond short of a second, would look like
    a usable length, and an answer that states no usage would be read as nothing used.
    """
    if not isinstance(value, str):
        raise ValueError("must be ISO-8601 text")
    try:
        return parse_iso(value, exact=True)
    except ValueError:
        raise ValueError("must be an ISO-8601 timestamp with an offset, expressible in UTC") from None


ExactInstant = Annotated[datetime, BeforeValidator(_exact_instant)]
CredentialInstant = ExactInstant


class AuthEntry(LenientModel):
    """One login in a Grok auth file: who it is, when its credential was made and expires, and whether it has a token.

    The access token itself is never kept, only whether there is one (``has_access_token``): an entry
    can end up in an error or a log, and the token must not go with it.
    """

    user_id: OptionalIdentifier = None
    principal_id: OptionalIdentifier = None
    email: OptionalIdentifier = None
    create_time: CredentialInstant | None = None
    expires_at: CredentialInstant | None = None
    has_access_token: bool = False

    @model_validator(mode="before")
    @classmethod
    def _note_whether_there_is_an_access_token(cls, data: object) -> object:
        """Replace the token (``key``) with whether it is one: text a request could carry as it is.

        The rules are those of every stored token (``AccessToken``). A value they refuse is no token the
        CLI could send, and the CLI would replace it using the refresh token.
        """
        if not isinstance(data, dict):
            return data
        token = data.get(ACCESS_TOKEN_FIELD)
        kept = {name: value for name, value in data.items() if name not in {ACCESS_TOKEN_FIELD, "has_access_token"}}
        return kept | {"has_access_token": _is_access_token(token)}


def _is_access_token(value: object) -> bool:
    try:
        _ACCESS_TOKEN.validate_python(value, strict=True)
    except ValidationError:
        return False
    return True


class _Period(LenientModel):
    type: str | None = None
    start: ExactInstant | None = None
    end: ExactInstant | None = None


class _Amount(LenientModel):
    val: DecimalAmount | None = None


class CreditsConfig(LenientModel):
    """Grok's billing answer for the signed-in account.

    Grok leaves ``creditUsagePercent`` out when nothing has been used in the period: its billing answer
    is proto3 JSON, which omits a number that is zero. Seen live on 2026-10-03 with grok 1.0.46, for an
    account two days into its week, in an answer that was otherwise complete. An answer without the
    figure is therefore accepted, but only when it states a complete current period, which is what
    says the answer is about a metered period at all: the period names its type and has a start and an
    end that make a usable length (see ``_is_complete``). Without either it says nothing about usage,
    and zero would present an account nothing is known about as the one with the most room.
    """

    credit_usage_percent: UsedPercent | None = Field(default=None, alias="creditUsagePercent")
    current_period: _Period | None = Field(default=None, alias="currentPeriod")
    on_demand_cap: _Amount | None = Field(default=None, alias="onDemandCap")
    on_demand_used: _Amount | None = Field(default=None, alias="onDemandUsed")
    prepaid_balance: _Amount | None = Field(default=None, alias="prepaidBalance")

    @model_validator(mode="after")
    def _states_usage_or_a_complete_period(self) -> Self:
        if self.credit_usage_percent is None and not _is_complete(self.current_period):
            raise ValueError("states neither a usage percentage nor a complete current period")
        return self


def windows_and_facts(config: CreditsConfig) -> tuple[tuple[QuotaWindow, ...], tuple[Fact, ...]]:
    """Convert a Grok billing config into its single credit window and any display facts.

    A config that leaves the usage figure out is read as nothing used (see ``CreditsConfig``), and a
    fact beside the window says the figure was not stated.
    """
    period = config.current_period
    key, label = _PERIOD_NAMES.get(period.type or "", _DEFAULT_PERIOD_NAME) if period else _DEFAULT_PERIOD_NAME
    window_seconds = _period_seconds(period)
    stated = config.credit_usage_percent
    window = QuotaWindow(
        key=key,
        label=label,
        used_percent=NOTHING_USED_PERCENT if stated is None else stated,
        resets_at=period.end if period else None,
        window_seconds=window_seconds,
    )
    facts = [UNSTATED_USAGE_FACT] if stated is None else []
    on_demand_cap = _amount(config.on_demand_cap)
    if on_demand_cap > 0:
        facts.append(Fact("On-demand usage", _on_demand_usage(config.on_demand_used, on_demand_cap)))
    prepaid = _amount(config.prepaid_balance)
    if prepaid > 0:
        facts.append(Fact("Prepaid balance", f"{prepaid:,.0f}"))
    return (window,), tuple(facts)


def _is_complete(period: _Period | None) -> bool:
    """Report whether a period names its type and has a start and an end that make a usable length.

    A blank type names nothing, and bounds that are equal, reversed, or further apart than any real
    period are no period: an answer like that is not one this code can take a zero from.
    """
    return period is not None and bool((period.type or "").strip()) and _period_seconds(period) is not None


def _period_seconds(period: _Period | None) -> int | None:
    """Return how long a billing period lasts, or None when its ends are missing or make no usable length.

    The cap is applied to the whole duration. Truncating to seconds first would accept a period up to
    one second past ``MAX_WINDOW_SECONDS``.
    """
    if period is None or period.start is None or period.end is None:
        return None
    duration = period.end - period.start
    if not timedelta(seconds=1) <= duration <= timedelta(seconds=MAX_WINDOW_SECONDS):
        return None
    return int(duration.total_seconds())


def _on_demand_usage(used: _Amount | None, cap: float) -> str:
    """Say how much of the on-demand cap is used, or that the answer does not say.

    Why an unstated amount is not read as zero: every billing answer the Grok CLI logged on this Mac
    (179 on 2026-10-04) states each amount's ``val``, zero included, so a missing one is not proto3
    leaving out a zero, and shown as 0 it would claim a figure the provider never gave.
    """
    if used is None or used.val is None:
        return f"not stated, of {cap:,.0f} cap"
    return f"{used.val:,.0f} of {cap:,.0f} cap"


def _amount(amount: _Amount | None) -> float:
    return amount.val if amount is not None and amount.val is not None else 0.0


class _NotAsked:
    """The reader was not asked who the CLI is signed in as."""


_NOT_ASKED = _NotAsked()


@runtime_checkable
class CliNamedAccount(Protocol):
    """A reader that can ask the Grok CLI which account it is signed in to."""

    def identity_named_by_the_cli(self) -> AccountIdentity | None:
        """Return that account, or None when the CLI is not signed in."""
        ...


class GrokSource:
    """The working Grok login: a home directory whose ``auth.json`` says who is signed in.

    ``reader`` reads the usage. It runs the Grok CLI in this home, and is asked only while the
    credential that CLI would refresh is comfortably unexpired (see ``_token_is_valid``), so the run
    has nothing to refresh. When the file holds a Cursor hub session, that session's token is the one
    the unified CLI refreshes, and the xAI access token may already have expired: ``grok usage`` does
    not refresh it while the hub token is valid (grok 2.0.6, 2026-12-02). With no hub session, the xAI
    token is the one that must still be valid, because that is the credential an older CLI refreshes.
    Once the token the CLI would refresh has expired there is no reading until Grok is next used. The
    reader is not asked either for a credential that cannot be told from another of the same account
    (see ``credential_key``).
    """

    def __init__(self, home: Path, reader: QuotaSource):
        self._home = directory_identity(home)
        self._reader = reader

    @property
    def source_id(self) -> str:
        return f"grok:{self._home}"

    @property
    def provider(self) -> Provider:
        return Provider.GROK

    def current_identity(self) -> AccountIdentity | None:
        named = self._account_the_reader_names()
        if not isinstance(named, _NotAsked):
            return named
        entry = current_auth_entry(self._home)
        return None if entry is None else identity_from_auth_entry(entry, plan=None)

    def _account_the_reader_names(self) -> AccountIdentity | _NotAsked | None:
        """Ask the CLI who is signed in when its hub session is the credential it would use.

        A reader that cannot ask is left to the xAI login, and so is a file that has no hub session.
        A hub this call cannot read, and a hub token the CLI would refresh, name nobody. The xAI
        member can be a different person, and starting the CLI would rotate a token an open session holds.
        """
        reader = self._reader
        if not isinstance(reader, CliNamedAccount):
            return _NOT_ASKED
        try:
            hub = cursor_hub_session(self._home)
        except (CredentialUnavailableError, ProviderSchemaError):
            return None
        if hub is None:
            return _NOT_ASKED
        try:
            self._refuse_a_run_that_would_refresh(hub, datetime.now(UTC))
        except (CredentialExpiredError, CredentialUnavailableError):
            return None
        return reader.identity_named_by_the_cli()

    def read_quota(self, now: datetime) -> QuotaReading:
        auth = self._signed_in_login()
        hub = cursor_hub_session(self._home)
        self._refuse_a_run_that_would_refresh(hub if hub is not None else auth, now)
        credential = credential_key(auth)
        hub_key = credential_key(hub) if hub is not None else None
        reading = self._reader.read_quota(now)
        # Why the login is read again: the reader was asked because this credential's token was valid,
        # and it answers for whoever is signed in when it runs. A reading is returned only when the
        # same xAI credential is in place afterwards, and the hub session is the same one that was
        # there before, including one that appeared or disappeared during the read.
        ensure_same_login(credential, credential_key(self._signed_in_login()), "Grok")
        later = cursor_hub_session(self._home)
        ensure_same_login(hub_key, None if later is None else credential_key(later), "Grok")
        return reading

    def _refuse_a_run_that_would_refresh(self, held: AuthEntry, now: datetime) -> None:
        """Refuse to start the CLI when ``held`` is the credential that run would refresh.

        Why the reader is not asked: the CLI would get a token with the refresh token, which rotates,
        and that would change the credential an open Grok session holds.
        """
        if not held.has_access_token:
            raise CredentialUnavailableError(
                "Grok login has no usable access token; signing in to Grok again replaces it"
            )
        if not _token_is_valid(held, now):
            raise CredentialExpiredError("Grok access token has expired; the Grok CLI refreshes it on its next run")

    def _signed_in_login(self) -> AuthEntry:
        """Return the login in the home's auth file as it is at this moment.

        Raises:
            CredentialUnavailableError: if nobody is signed in.
        """
        auth = current_auth_entry(self._home)
        if auth is None:
            raise CredentialUnavailableError("Grok is not signed in")
        return auth


def login_identity(auth: AuthEntry) -> tuple[str | None, str | None, str | None]:
    """Say whose login an auth entry is: everything the auth file holds about the person."""
    return (auth.user_id, auth.principal_id, auth.email)


def credential_key(
    auth: AuthEntry,
) -> tuple[str | None, str | None, str | None, datetime, datetime | None, bool]:
    """Identify one credential: whose it is, when it was created and expires, and whether it holds a usable token.

    Every sign-in and every token refresh writes a new credential with a new creation time (seen live
    on grok 1.0.46, where the creation time is the expiry less the token's six hours). Two reads with
    the same key are therefore the same credential. A different key is another account, a new sign-in,
    or a refresh, and the auth file does not say which. Whether the token is usable is part of the key:
    the reader is asked because it is, and a token removed or spoilt while it ran leaves the login with
    nothing a request could carry, though every other field is unchanged.

    Raises:
        ProviderSchemaError: if the entry does not say when it was created. Two credentials of one
            account would then have the same key, and a switch to another account and back would
            look like no change at all.
    """
    if auth.create_time is None:
        raise ProviderSchemaError("Grok login does not say when its credential was created")
    return (*login_identity(auth), auth.create_time, auth.expires_at, auth.has_access_token)


def _token_is_valid(auth: AuthEntry, now: datetime) -> bool:
    """Report whether the working login's access token is still comfortably unexpired.

    Why: the reader runs the Grok CLI in the working home. With an expired token that run would
    refresh it, and refresh tokens rotate, so the dashboard would be the one changing the credential an
    open Grok session holds. With a valid token the CLI has nothing to refresh. An unknown expiry is
    treated as expired.
    """
    return auth.expires_at is not None and auth.expires_at - now > TOKEN_EXPIRY_MARGIN


def _is_cursor_hub_name(name: object) -> bool:
    """Report whether ``name`` is a Cursor hub session (``cursor::…``), which is not a Grok login."""
    if not isinstance(name, str):
        return False
    issuer, separator, _rest = name.partition(ENTRY_NAME_SEPARATOR)
    return separator == ENTRY_NAME_SEPARATOR and issuer == CURSOR_HUB_ISSUER


def _auth_document(home: Path) -> dict[str, Any] | None:
    """Return the auth file's object, or None when the file is not there."""
    try:
        return read_json_object(home / AUTH_FILE_NAME)
    except CredentialUnavailableError:
        return None


def _validated_auth_entry(value: object) -> AuthEntry:
    """Read one auth-file member as a credential, discarding its token.

    Raises:
        ProviderSchemaError: if it is not an object this package can read. The validation error is
            not chained: it holds the member it was given.
    """
    try:
        return AuthEntry.model_validate(value)
    except ValidationError:
        raise ProviderSchemaError("Grok auth file has an unexpected shape") from None


def _one_newest(entries: list[AuthEntry], *, anonymous_means_signed_out: bool) -> AuthEntry | None:
    """Return the newest of ``entries``.

    A login with no creation time cannot be ordered against another. When there is more than one and
    any of them omits it, neither can be called the one in force. Two with the same creation time are
    refused too: member order would otherwise decide. One undated entry is still returned.

    Raises:
        ProviderSchemaError: if the entries cannot be ordered to one newest.
    """
    if not entries:
        return None
    if len(entries) > 1 and any(entry.create_time is None for entry in entries):
        raise ProviderSchemaError("Grok login does not say when its credential was created")
    newest_at = max(_created_at(entry) for entry in entries)
    tied = [entry for entry in entries if _created_at(entry) == newest_at]
    if len(tied) != 1:
        raise ProviderSchemaError("Grok auth file does not identify one newest login")
    newest = tied[0]
    if anonymous_means_signed_out and _external_id(newest) is None:
        return None
    return newest


def current_auth_entry(home: Path) -> AuthEntry | None:
    """Return the most recently minted login in a Grok home's auth file, or None when there is none.

    Only identity fields are kept; the token fields in the file are discarded during validation. Every
    member that is an object is read as a login, and so is every member named like one
    (``ENTRY_NAME_SEPARATOR``), which must then be an object: skipped, a file whose only login was
    damaged read as nobody signed in. Any other member, such as a format version, is not a login.
    A Cursor hub session (``CURSOR_HUB_ISSUER``) is not a login either. It is skipped before it is
    validated, damaged or not, so it cannot hide the xAI account or make this read fail.

    The newest login is the one in force, including one that names nobody. An older account is then
    not signed in: the newer credential replaced it. A login with no creation time cannot be ordered
    against another login. When the file holds more than one and any of them omits it, the file is
    refused: treating the omission as the oldest time would read a dated login while the undated one
    was the one in force. One undated login is still returned, and the credential check refuses to
    read it. Two logins with the same creation time are refused too: member order would otherwise
    decide which account is signed in.

    A creation time or expiry finer than a microsecond cannot be understood. A datetime would drop
    the rest, and two such times would then be one credential.

    Raises:
        ProviderSchemaError: if the file exists but cannot be understood, if more than one login is
            present and one of them does not say when it was created, or if more than one login
            shares the newest creation time.
    """
    raw = _auth_document(home)
    if raw is None:
        return None
    entries = []
    for name, value in raw.items():
        if _is_cursor_hub_name(name):
            continue
        if not isinstance(value, dict) and not (isinstance(name, str) and ENTRY_NAME_SEPARATOR in name):
            continue
        entry = _validated_auth_entry(value)
        if _external_id(entry) is not None or (isinstance(name, str) and ENTRY_NAME_SEPARATOR in name):
            entries.append(entry)
    return _one_newest(entries, anonymous_means_signed_out=True)


def cursor_hub_session(home: Path) -> AuthEntry | None:
    """Return the Cursor hub session in ``home``, or None when that file has none.

    The unified CLI refreshes this session. A quota read uses it to decide whether starting the CLI
    would rotate a token an open session still holds. This is asked only after the xAI login was read
    from the same file, so a file that is missing or unreadable here is not "no hub": the still-valid
    xAI token would then stand in for a hub token this read could not see, and the CLI would start.
    A member named as one that is not an object, or that cannot be read, refuses the file for the
    same reason.

    Raises:
        CredentialUnavailableError: if the auth file is missing or unreadable.
        ProviderSchemaError: if a hub member cannot be read, or the file holds more than one and they
            cannot be ordered to a single newest session.
    """
    raw = read_json_object(home / AUTH_FILE_NAME)
    entries = []
    for name, value in raw.items():
        if not _is_cursor_hub_name(name):
            continue
        if not isinstance(value, dict):
            raise ProviderSchemaError("Grok auth file has an unexpected shape")
        entries.append(_validated_auth_entry(value))
    return _one_newest(entries, anonymous_means_signed_out=False)


def _created_at(entry: AuthEntry) -> datetime:
    return entry.create_time or _NEVER_CREATED


def _external_id(entry: AuthEntry) -> str | None:
    return entry.user_id or entry.principal_id or entry.email


def identity_from_auth_entry(entry: AuthEntry, plan: str | None) -> AccountIdentity:
    """Build the account identity for a Grok login.

    Raises:
        CredentialUnavailableError: if the entry names no user.
    """
    external_id = _external_id(entry)
    if external_id is None:
        raise CredentialUnavailableError("Grok auth entry does not identify a user")
    return AccountIdentity(
        provider=Provider.GROK,
        external_id=external_id,
        default_label=entry.email or "Grok account",
        email=entry.email,
        plan=plan,
    )
