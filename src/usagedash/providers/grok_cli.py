"""A Grok login read with ``grok usage --json``.

The unified CLI (grok 2.0) prints one usage report and exits. No session is opened and no model is
called. The command reads the plan limit from a background service that this read starts for itself,
in a private directory, not in the account home. It does not refresh the xAI credential while a
Cursor hub session in the same auth file is still valid (verified grok 2.0.6 on 2026-12-02). A
standing home has no such session until it is signed in again, and the command then reports that it
is not signed in; this source does not fall back to the old agent billing call, which the same CLI
no longer implements and which starts a process that can refresh.

When that hub session is present, the account is whoever ``grok whoami --format json`` names. The
xAI member in the same file can be a different person, and the usage command answers for the whoami
account (verified grok 2.0.7 on 2026-12-02). The hub session's own user id is not that account.

The plan is the report's ``plan`` field. The CLI's log is not read.
"""

import hashlib
import json
import os
import select
import subprocess
import time
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import IO, Annotated, Literal

from pydantic import BeforeValidator, Field

from usagedash.errors import (
    ConfigError,
    CredentialUnavailableError,
    ProviderRequestError,
    ProviderSchemaError,
)
from usagedash.executables import checked_command, execution_environment
from usagedash.models import AccountIdentity, Fact, Provider, QuotaReading, QuotaWindow
from usagedash.paths import directory_identity
from usagedash.private import ensure_private_directory
from usagedash.providers.base import WEEK_SECONDS, ensure_same_login
from usagedash.providers.grok import (
    AUTH_FILE_NAME,
    AuthEntry,
    current_auth_entry,
    cursor_hub_session,
    identity_from_auth_entry,
    login_identity,
)
from usagedash.rpc import POLL_SECONDS, READ_CHUNK_BYTES, child_environment
from usagedash.validation import Instant, LenientModel, OptionalIdentifier, UsedPercent, schema_boundary

USAGE_ARGUMENTS = ("usage", "--json")
WHOAMI_ARGUMENTS = ("whoami", "--format", "json")
CLI_TIMEOUT_SECONDS = 45.0
SERVICE_NAME = "Grok CLI"
HOME_ENV = "GROK_HOME"
AUTH_PATH_ENV = "GROK_AUTH_PATH"
QUOTA_STATE_DIR_NAME = "grok-cli-state"
INHERITED_ENV_PREFIXES_TO_DROP = ("GROK_", "XAI_")
_QUOTA_CHILD_OFF = {
    "GROK_AGENT_HOST_HOSTED_MCP": "0",
    "GROK_SESSION_REGISTRY": "0",
    "GROK_CURSOR_MCPS_ENABLED": "0",
    "GROK_CLAUDE_MCPS_ENABLED": "0",
    "GROK_CODEX_MCPS_ENABLED": "0",
    "GROK_CURSOR_SESSIONS_ENABLED": "0",
    "GROK_CLAUDE_SESSIONS_ENABLED": "0",
    "GROK_CODEX_SESSIONS_ENABLED": "0",
    "GROK_CURSOR_HOOKS_ENABLED": "0",
    "GROK_CLAUDE_HOOKS_ENABLED": "0",
    "GROK_CODEX_HOOKS_ENABLED": "0",
    "GROK_MANAGED_MCPS_ENABLED": "0",
    "GROK_MANAGED_MCP_GATEWAY_TOOLS_ENABLED": "0",
}
_SIGNED_OUT_MARKERS = (b"Not signed in", b"Not logged in")
_STDOUT_CAP = 64 * 1024
"""The most stdout that is still a usage report. Anything larger is refused whole: a prefix of it can
be valid JSON while the rest of the output is not. Stderr is not kept. It is scanned for the
not-signed-in marker and never put in an error.
"""


def _stderr_sign_in_marker(tail: bytes, chunk: bytes) -> tuple[bool, bytes]:
    """Report whether ``tail + chunk`` contains the not-signed-in marker, and the unmatched suffix.

    The suffix is short enough to be the start of the marker, so a marker split across reads is seen.
    """
    window = tail + chunk
    if any(marker in window for marker in _SIGNED_OUT_MARKERS):
        return True, b""
    keep = max(len(marker) for marker in _SIGNED_OUT_MARKERS) - 1
    return False, window[-keep:]


_PERIOD_WINDOWS: dict[str, tuple[str, str, int | None]] = {
    "weekly": ("weekly", "Weekly credits", WEEK_SECONDS),
    "monthly": ("monthly", "Monthly credits", None),
}
_WITHOUT_A_PLAN_WINDOW = {
    "managedByTeam": Fact("Usage limits", "Managed by your team"),
    "apiKey": Fact("Account", "An API key, which has no plan window"),
    "modelEndpoint": Fact("Account", "A model endpoint, which has no plan window"),
    "selfMetered": Fact("Account", "Self-metered, which has no plan window"),
    "noBillingData": Fact("Billing", "No billing data available"),
}
_PARTIAL_USAGE = Fact("Usage", "Some of it could not be loaded")
_MAX_PLAN_LENGTH = 80


def _plan_name(value: object) -> str | None:
    """Return a plan name that can be shown, or None when the field cannot be used.

    The plan is display-only. A missing or unusable one leaves the plan unknown and does not fail
    the reading. Nothing returned here is echoed into an error.
    """
    if not isinstance(value, str):
        return None
    text = value.strip()
    if text == "" or len(text) > _MAX_PLAN_LENGTH:
        return None
    if not all(" " <= character <= "~" for character in text):
        return None
    return text


def _stated_partial_failure(value: object) -> bool:
    """Report whether the CLI said part of the usage could not be loaded, without keeping its text."""
    if value is None or value is False:
        return False
    if value is True:
        return True
    if isinstance(value, str):
        return value.strip() != ""
    if isinstance(value, dict | list):
        return len(value) > 0
    raise ValueError("must be a flag")


class _WhoAmIUser(LenientModel):
    """The person ``grok whoami --format json`` names. Tokens in the same object are ignored."""

    email: OptionalIdentifier = None
    user_id: int | None = Field(default=None, alias="userId", gt=0)


class _WhoAmI(LenientModel):
    """The account ``grok whoami`` prints (grok 2.0.7). ``status`` ``authenticated`` names a person."""

    status: str
    user_info: _WhoAmIUser | None = Field(default=None, alias="userInfo")


class _PayAsYouGo(LenientModel):
    mode: str
    used_cents: int | None = Field(default=None, alias="usedCents", ge=0)
    limit_cents: int | None = Field(default=None, alias="limitCents", ge=0)


class _UsageReport(LenientModel):
    """The one JSON object ``grok usage --json`` prints (grok 2.0.6).

    ``status`` ``ok`` carries the plan window in the same object. The other statuses are accounts
    that have no personal plan window. ``usedPercent`` is stated, including at zero; a plan window
    that leaves it out is not read as zero.
    """

    status: str
    plan: Annotated[str | None, BeforeValidator(_plan_name)] = None
    period: Literal["weekly", "monthly"] | None = None
    used_percent: UsedPercent | None = Field(default=None, alias="usedPercent")
    resets_at: Instant | None = Field(default=None, alias="resetsAt")
    pay_as_you_go: _PayAsYouGo | None = Field(default=None, alias="payAsYouGo")
    partial_failure: Annotated[bool, BeforeValidator(_stated_partial_failure)] = Field(
        default=False, alias="partialFailure"
    )


def _dollars(cents: int) -> str:
    whole, part = divmod(cents, 100)
    return f"${whole:,}.{part:02d}"


def _on_demand(overage: _PayAsYouGo) -> Fact:
    """Describe pay-as-you-go in this package's words. An unrecognised mode is not quoted."""
    if overage.mode == "unlimited":
        return Fact("On-demand usage", "Unlimited")
    if overage.mode == "noPersonalLimit":
        return Fact("On-demand usage", "No personal limit")
    if overage.mode == "limited" and overage.used_cents is not None and overage.limit_cents is not None:
        return Fact("On-demand usage", f"{_dollars(overage.used_cents)} of {_dollars(overage.limit_cents)} cap")
    return Fact("On-demand usage", "Not stated")


def usage_windows_and_facts(report: _UsageReport) -> tuple[tuple[QuotaWindow, ...], tuple[Fact, ...], str | None]:
    """Turn one usage report into the account's window, the facts beside it, and its plan name.

    Raises:
        ProviderSchemaError: if ``status`` is not one this package knows, or a plan window states
            no percentage. The message names the field, not the payload.
    """
    facts: list[Fact] = []
    if report.pay_as_you_go is not None:
        facts.append(_on_demand(report.pay_as_you_go))
    if report.partial_failure:
        facts.append(_PARTIAL_USAGE)
    if report.status != "ok":
        fact = _WITHOUT_A_PLAN_WINDOW.get(report.status)
        if fact is None:
            raise ProviderSchemaError(f"{SERVICE_NAME} usage has an unexpected shape: status")
        facts.append(fact)
        return (), tuple(facts), report.plan
    if report.used_percent is None:
        raise ProviderSchemaError(
            f"{SERVICE_NAME} usage has an unexpected shape: states no usage percentage for its plan window"
        )
    if report.period is None:
        raise ProviderSchemaError(f"{SERVICE_NAME} usage has an unexpected shape: period")
    key, label, seconds = _PERIOD_WINDOWS[report.period]
    window = QuotaWindow(
        key=key,
        label=label,
        used_percent=report.used_percent,
        resets_at=report.resets_at,
        window_seconds=seconds,
    )
    return (window,), tuple(facts), report.plan


def cli_environment(base: Mapping[str, str], home: Path) -> dict[str, str]:
    """Build the child environment for an interactive Grok run in ``home``.

    Grok takes a credential, an API key, and a config path from ``GROK_*`` variables ahead of the files
    in its home. ``usagedash login grok`` has to sign in to that home, so this is the environment it
    gets. A quota read uses ``quota_environment`` instead: ``grok usage`` starts a background service,
    and that service must not use the home an interactive Grok already has open.
    """
    return child_environment(base, INHERITED_ENV_PREFIXES_TO_DROP, {HOME_ENV: str(home)})


def quota_state_directory(account_home: Path, helper_directory: Path | None) -> Path:
    """Return the private directory a quota read gives ``grok`` as its home.

    The background service ``grok usage`` starts stores sessions and MCP state under ``GROK_HOME``.
    When that variable is the account home, the service seeds every session stored there and, on
    exit, closes the local sessions. The interactive Grok and its connector logins live in that
    home. The quota service gets a directory of its own, under the dashboard data directory when
    one was passed, and otherwise beside the account home rather than inside it.
    """
    parent = account_home.parent if helper_directory is None else helper_directory
    digest = hashlib.sha256(os.fsencode(account_home)).hexdigest()
    return parent / QUOTA_STATE_DIR_NAME / digest


def quota_environment(base: Mapping[str, str], account_home: Path, state_home: Path) -> dict[str, str]:
    """Build the child environment for ``grok usage`` and ``grok whoami`` during a quota read.

    ``GROK_HOME`` is the private directory, so the background service's session store, socket, and
    MCP files are created there. ``GROK_AUTH_PATH`` is the account home's auth file, which is read
    in place and not copied. The remaining settings turn off hosted MCP, the cross-process session
    registry, and the scans that load another tool's MCP servers, sessions, and hooks. Verified on
    grok 2.0.7 (2026-12-04): the private service seeds no sessions, reports hosted MCP as off
    because of the environment, and leaves the account home's auth file, MCP auth store, and
    session registry unchanged.
    """
    settings = {
        HOME_ENV: str(state_home),
        AUTH_PATH_ENV: str(account_home / AUTH_FILE_NAME),
        **_QUOTA_CHILD_OFF,
    }
    return child_environment(base, INHERITED_ENV_PREFIXES_TO_DROP, settings)


class GrokCliSource:
    """One Grok home, asked with ``grok usage --json``."""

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

    @property
    def source_id(self) -> str:
        return f"grok:{self._home}"

    @property
    def home(self) -> Path:
        """The directory this source reads, identified once when the source was built."""
        return self._home

    @property
    def provider(self) -> Provider:
        return Provider.GROK

    def current_identity(self) -> AccountIdentity | None:
        try:
            hub = cursor_hub_session(self._home)
        except CredentialUnavailableError:
            return None
        if hub is None:
            return None
        return self.identity_named_by_the_cli()

    def identity_named_by_the_cli(self) -> AccountIdentity | None:
        """Return the account ``grok whoami`` names, or None when that command is not signed in.

        Raises:
            ProviderRequestError: if the command cannot be started or does not exit in time.
            ProviderSchemaError: if its answer is not an account this package can read.
        """
        try:
            return self._named_account(self._environment())
        except CredentialUnavailableError:
            return None

    def _signed_in_login(self) -> AuthEntry:
        """Return the login in the home's auth file as it is at this moment.

        Raises:
            CredentialUnavailableError: if nobody is signed in.
        """
        auth = current_auth_entry(self._home)
        if auth is None:
            raise CredentialUnavailableError("no Grok login here yet; run `usagedash login grok`")
        return auth

    def read_quota(self, now: datetime) -> QuotaReading:
        auth = self._signed_in_login()
        environment = self._environment()
        # Why whoami and not the xAI member: with a hub session, grok usage answers for the account
        # whoami names. The xAI member left in the file can be someone else (grok 2.0.7, 2026-12-02).
        hub = cursor_hub_session(self._home)
        named = self._named_account(environment) if hub is not None else None
        code, stdout, not_signed_in = self._run_usage(environment)
        if code != 0:
            if not_signed_in:
                raise CredentialUnavailableError("Grok CLI is not signed in; run `usagedash login grok`")
            raise ProviderRequestError(f"{SERVICE_NAME} usage failed (exit {code})")
        # Why the login is read again: the identity comes from the auth file and the usage from the
        # CLI, which answers for whoever is signed in when it runs. A login that changed in between
        # would have its usage recorded under the earlier identity.
        # Why whose login it is and not which credential: nobody else uses a standing home, so this
        # very run is what refreshes its token, and a refresh writes a new credential. The usage is
        # that account's whichever credential fetched it.
        ensure_same_login(login_identity(auth), login_identity(self._signed_in_login()), "Grok")
        # Why presence and not the hub credential: a refresh keeps a hub and writes a new token.
        # Absence has to be confirmed again, or a hub that appears during the read is stored as the
        # xAI member. A lookup that fails here is not absence.
        ensure_same_login(hub is not None, cursor_hub_session(self._home) is not None, "Grok")
        if named is not None:
            later = self._named_account(environment)
            ensure_same_login((named.external_id, named.email), (later.external_id, later.email), "Grok")
        windows, facts, plan = _report_from(stdout)
        identity = identity_from_auth_entry(auth, plan=plan) if named is None else replace(named, plan=plan)
        return QuotaReading(
            identity=identity,
            windows=windows,
            observed_at=now,
            source="api",
            facts=facts,
        )

    def _named_account(self, environment: Mapping[str, str]) -> AccountIdentity:
        """Return the account ``grok whoami`` names.

        Raises:
            CredentialUnavailableError: if the CLI is not signed in.
            ProviderRequestError: if the command cannot be started or does not exit in time.
            ProviderSchemaError: if its answer is not an account this package can read.
        """
        code, stdout, not_signed_in = self._run(WHOAMI_ARGUMENTS, environment, output_name="whoami output")
        if code != 0:
            if not_signed_in:
                raise CredentialUnavailableError("Grok CLI is not signed in; run `usagedash login grok`")
            raise ProviderRequestError(f"{SERVICE_NAME} whoami failed (exit {code})")
        return _account_from_whoami(stdout)

    def _environment(self) -> dict[str, str]:
        """Return the environment for one quota command against this account."""
        base = os.environ if self._base_environment is None else self._base_environment
        return quota_environment(base, self._home, self._state_directory())

    def _state_directory(self) -> Path:
        """Return the private home this account's quota commands run in."""
        return quota_state_directory(self._home, self._helper_directory)

    def _run_usage(self, environment: Mapping[str, str]) -> tuple[int, bytes, bool]:
        """Run ``grok usage --json`` and return its exit code, stdout, and whether it is not signed in."""
        return self._run(USAGE_ARGUMENTS, environment, output_name="usage output")

    def _run(
        self, arguments: Sequence[str], environment: Mapping[str, str], *, output_name: str
    ) -> tuple[int, bytes, bool]:
        """Run one Grok command and return its exit code, stdout, and whether it is not signed in.

        The sign-in flag is taken from the whole stderr stream. Stderr text is not part of what is raised.

        Raises:
            ProviderRequestError: if the command cannot be started, or does not exit in time.
            ProviderSchemaError: if stdout grows past the cap. The bytes are not included.
        """
        deadline = time.monotonic() + CLI_TIMEOUT_SECONDS
        state_home = self._state_directory()
        try:
            ensure_private_directory(state_home)
            child_env = execution_environment(environment, state_home, helper_directory=self._helper_directory)
            process = subprocess.Popen(
                checked_command(
                    [*self._command, *arguments],
                    child_env,
                    state_home,
                    fallback_name=self.provider.value,
                ),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=child_env,
                cwd=state_home,
            )
        except ConfigError as error:
            raise ProviderRequestError(f"cannot start {SERVICE_NAME}: {error}") from error
        except OSError as error:
            raise ProviderRequestError(f"could not start {SERVICE_NAME}: {type(error).__name__}") from error
        return _collect_output(process, deadline, output_name)


def _account_from_whoami(stdout: bytes) -> AccountIdentity:
    """Read the one JSON object on ``stdout`` as the signed-in account.

    Raises:
        CredentialUnavailableError: if the CLI is not signed in.
        ProviderSchemaError: if it is not that object, or not an account. The bytes are not included.
    """
    try:
        parsed = json.loads(stdout)
    except (ValueError, RecursionError):
        raise ProviderSchemaError(f"{SERVICE_NAME} whoami could not be interpreted") from None
    if not isinstance(parsed, dict):
        raise ProviderSchemaError(f"{SERVICE_NAME} whoami could not be interpreted")
    with schema_boundary(f"{SERVICE_NAME} whoami"):
        report = _WhoAmI.model_validate(parsed)
    if report.status != "authenticated":
        raise CredentialUnavailableError("Grok CLI is not signed in; run `usagedash login grok`")
    user = report.user_info
    if user is None or (user.user_id is None and user.email is None):
        raise ProviderSchemaError(f"{SERVICE_NAME} whoami has an unexpected shape: userInfo")
    external_id = str(user.user_id) if user.user_id is not None else user.email
    if external_id is None:
        raise ProviderSchemaError(f"{SERVICE_NAME} whoami has an unexpected shape: userInfo")
    return AccountIdentity(
        provider=Provider.GROK,
        external_id=external_id,
        default_label=user.email or "Grok account",
        email=user.email,
    )


def _report_from(stdout: bytes) -> tuple[tuple[QuotaWindow, ...], tuple[Fact, ...], str | None]:
    """Read the one JSON object on ``stdout``.

    Raises:
        ProviderSchemaError: if it is not that object, or not a usage report. The bytes are not
            included: they are the CLI's own text.
    """
    try:
        parsed = json.loads(stdout)
    except (ValueError, RecursionError):
        raise ProviderSchemaError(f"{SERVICE_NAME} usage could not be interpreted") from None
    if not isinstance(parsed, dict):
        raise ProviderSchemaError(f"{SERVICE_NAME} usage could not be interpreted")
    with schema_boundary(f"{SERVICE_NAME} usage"):
        report = _UsageReport.model_validate(parsed)
    return usage_windows_and_facts(report)


def _collect_output(process: subprocess.Popen[bytes], deadline: float, output_name: str) -> tuple[int, bytes, bool]:
    """Read both streams until ``process`` exits, and return its code, stdout, and the sign-in flag.

    Once the process has exited, bytes already in the pipes are drained and the read stops. A helper
    that inherited a pipe and is still running does not keep this waiting for end of file.

    Raises:
        ProviderRequestError: if it has not exited at ``deadline``. It is then killed.
        ProviderSchemaError: if stdout grows past the cap. The bytes are not included.
    """
    stdout_pipe = process.stdout
    stderr_pipe = process.stderr
    if stdout_pipe is None or stderr_pipe is None:
        process.kill()
        process.wait()
        raise ProviderRequestError(f"{SERVICE_NAME} started without its output streams")
    stdout = bytearray()
    stderr_tail = b""
    not_signed_in = False
    open_streams: list[IO[bytes]] = [stdout_pipe, stderr_pipe]
    code: int | None = None
    try:
        while open_streams:
            exited = process.poll() is not None
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ProviderRequestError(f"{SERVICE_NAME} did not answer in time")
            wait = 0 if exited else min(POLL_SECONDS, remaining)
            ready, _, _ = select.select(open_streams, [], [], wait)
            if not ready:
                if exited:
                    break
                continue
            for stream in ready:
                chunk = os.read(stream.fileno(), READ_CHUNK_BYTES)
                if chunk == b"":
                    open_streams.remove(stream)
                    continue
                if stream is stdout_pipe:
                    if len(stdout) + len(chunk) > _STDOUT_CAP:
                        raise ProviderSchemaError(f"{SERVICE_NAME} {output_name} is too large")
                    stdout.extend(chunk)
                    continue
                if not not_signed_in:
                    not_signed_in, stderr_tail = _stderr_sign_in_marker(stderr_tail, chunk)
        code = process.poll()
        if code is None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ProviderRequestError(f"{SERVICE_NAME} did not answer in time")
            code = process.wait(timeout=remaining)
    except subprocess.TimeoutExpired:
        raise ProviderRequestError(f"{SERVICE_NAME} did not answer in time") from None
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        stdout_pipe.close()
        stderr_pipe.close()
    if code is None:
        raise ProviderRequestError(f"{SERVICE_NAME} did not answer in time")
    return code, bytes(stdout), not_signed_in
