"""Gemini through Google's Antigravity CLI: the usage answer, the standing home's keychain, and the source.

The source runs against a real child process (``tests/fakes/fake_cli.py``, ``gemini`` dialect) over real
pipes. The keychain tests run the real ``/usr/bin/security`` against keychains in temporary homes, and
check that nothing they do reaches the real user's keychains.
"""

import errno
import json
import logging
import os
import plistlib
import secrets
import subprocess
import sys
import time
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx2
import pytest

from usagedash import cli, home_keychain, rpc, standing
from usagedash.api import severity_of
from usagedash.config import Settings, SourceMode, load_settings
from usagedash.errors import (
    ConfigError,
    CredentialExpiredError,
    CredentialUnavailableError,
    ProviderRequestError,
    ProviderSchemaError,
)
from usagedash.home_keychain import holds_item, keychain_path, prepare_home_keychain, unlock_home_keychain
from usagedash.models import MAX_WINDOW_SECONDS, Fact, Provider
from usagedash.providers import gemini_cli
from usagedash.providers.base import DAY_SECONDS, FIVE_HOURS_SECONDS, WEEK_SECONDS, NoQuotaDataError
from usagedash.providers.gemini_cli import (
    GeminiCliSource,
    cli_environment,
    identity_for,
    parse_usage,
    signed_in_email,
    window_seconds,
)
from usagedash.wiring import build_bundles

FAKE_CLI = [sys.executable, str(Path(__file__).parent / "fakes" / "fake_cli.py")]
PERSONA_EMAIL = "persona.a@example.test"
SECURITY = "/usr/bin/security"
NOW = datetime(2026, 10, 29, 20, 0, tzinfo=UTC)


def bucket(bucket_id: str, window: str, remaining: object, reset: str | None = "2026-11-05T19:41:42Z") -> dict:
    entry: dict[str, object] = {"id": bucket_id, "name": "Limit Remaining", "window": window}
    if remaining is not None:
        entry["remaining_fraction"] = remaining
    if reset is not None:
        entry["reset_time"] = reset
    return entry


def answer(*groups: tuple[str, Sequence[object]], status: str = "SUCCESS", **extra: object) -> dict[str, Any]:
    data = {"groups": [{"name": name, "buckets": buckets} for name, buckets in groups]}
    return {"status": status, "command": {"name": "usage", "data": data}} | extra


GEMINI_POOL = ("Gemini Models", [bucket("gemini-weekly", "weekly", 0.75), bucket("gemini-5h", "5h", 0.5)])
THIRD_PARTY_POOL = ("Claude and GPT models", [bucket("3p-weekly", "weekly", 1)])


class TestTheUsageAnswer:
    def test_each_bucket_becomes_a_window_keyed_by_its_id_with_used_percent_from_what_remains(self) -> None:
        windows, facts = parse_usage(answer(GEMINI_POOL, THIRD_PARTY_POOL))

        assert [(w.key, w.label, w.used_percent, w.window_seconds, w.blocking) for w in windows] == [
            ("gemini_weekly", "Gemini Models: Weekly", 25.0, WEEK_SECONDS, True),
            ("gemini_5h", "Gemini Models: 5-hour", 50.0, FIVE_HOURS_SECONDS, True),
            ("3p_weekly", "Claude and GPT models: Weekly", 0.0, WEEK_SECONDS, False),
        ]
        assert windows[0].resets_at == datetime(2026, 11, 5, 19, 41, 42, tzinfo=UTC)
        assert facts == ()

    @pytest.mark.parametrize(("remaining", "used"), [(0, 100.0), (0.0, 100.0), (1, 0.0), (1.0, 0.0), (0.25, 75.0)])
    def test_the_ends_of_what_can_remain_are_full_and_empty(self, remaining: float, used: float) -> None:
        windows, _facts = parse_usage(answer(("Gemini Models", [bucket("gemini-weekly", "weekly", remaining)])))

        assert windows[0].used_percent == used

    @pytest.mark.parametrize("remaining", [-0.01, 1.01, "0.5", True, None])
    def test_a_gemini_bucket_whose_remaining_share_is_not_a_fraction_fails_the_reading(self, remaining: object) -> None:
        raw = bucket("gemini-weekly", "weekly", remaining)
        if remaining is None:
            raw["remaining_fraction"] = None

        with pytest.raises(ProviderSchemaError):
            parse_usage(answer(("Gemini Models", [raw])))

    def test_a_gemini_bucket_that_leaves_out_what_remains_is_not_read_as_nothing_left(self) -> None:
        with pytest.raises(ProviderSchemaError):
            parse_usage(answer(("Gemini Models", [bucket("gemini-weekly", "weekly", None)])))

    def test_an_unreadable_bucket_of_another_pool_is_left_out_counted_on_the_card_and_logged_by_position(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        other = ("Claude and GPT models", [bucket("3p-weekly", "weekly", "lots"), bucket("3p-5h", "5h", 0.5)])

        with caplog.at_level(logging.WARNING, logger=gemini_cli.__name__):
            windows, facts = parse_usage(answer(GEMINI_POOL, other))

        assert [window.key for window in windows] == ["gemini_weekly", "gemini_5h", "3p_5h"]
        assert facts == (Fact("Limits not shown", "1 extra limit with an unexpected shape; the log says which"),)
        assert [record.getMessage() for record in caplog.records] == [
            "Leaving out Antigravity usage bucket 0 of group 1 that failed validation"
        ]
        assert "3p-weekly" not in caplog.text

    @pytest.mark.parametrize(
        "raw",
        [
            {"window": "weekly", "remaining_fraction": 0.5},
            "not a bucket",
            7,
            {"id": "", "window": "5h", "remaining_fraction": "none"},
            {"id": "   ", "window": "5h", "remaining_fraction": "none"},
            {"id": 5, "window": "5h", "remaining_fraction": "none"},
            {"id": " gemini-5h", "window": "5h", "remaining_fraction": "none"},
        ],
    )
    def test_a_bucket_that_does_not_say_which_pool_it_is_in_counts_as_a_gemini_one(self, raw: object) -> None:
        with pytest.raises(ProviderSchemaError):
            parse_usage(answer(GEMINI_POOL, ("Mystery", [raw])))

    def test_a_padded_gemini_id_blocks_whether_or_not_the_bucket_can_be_read(self) -> None:
        windows, _facts = parse_usage(answer(("Gemini Models", [bucket(" gemini-5h ", "5h", 0)])))

        assert [(window.key, window.blocking) for window in windows] == [("gemini_5h", True)]

    def test_a_window_too_long_to_hold_costs_only_its_length_and_not_the_reading(self) -> None:
        other = ("Claude and GPT models", [bucket("3p-long", "3651d", 0.5)])

        windows, _facts = parse_usage(answer(GEMINI_POOL, other))

        assert [(window.key, window.window_seconds) for window in windows][-1] == ("3p_long", None)

    def test_an_answer_with_no_gemini_bucket_is_refused_whatever_else_it_holds(self) -> None:
        with pytest.raises(ProviderSchemaError, match="no window of the Gemini pool"):
            parse_usage(answer(THIRD_PARTY_POOL))

    def test_two_buckets_with_one_id_are_both_kept(self) -> None:
        pool = ("Gemini Models", [bucket("gemini-weekly", "weekly", 0.5), bucket("gemini-weekly", "weekly", 0.25)])

        windows, _facts = parse_usage(answer(pool))

        assert [(window.key, window.used_percent) for window in windows] == [
            ("gemini_weekly", 50.0),
            ("gemini_weekly#2", 75.0),
        ]

    def test_a_window_of_unknown_length_is_kept_without_a_length(self) -> None:
        windows, _facts = parse_usage(answer(("Gemini Models", [bucket("gemini-month", "monthly", 0.5)])))

        assert (windows[0].window_seconds, windows[0].label) == (None, "Gemini Models: Limit")

    def test_a_refused_sign_in_is_reported_as_agy_said_it_and_not_as_no_login(self) -> None:
        with pytest.raises(CredentialExpiredError) as raised:
            parse_usage({"status": "ERROR", "error": gemini_cli.SIGN_IN_REFUSED_ERROR})

        assert str(raised.value) == (
            "Antigravity CLI could not sign in with this home's login (failed or timed out); "
            "if it persists, run `usagedash login gemini`"
        )

    def test_any_other_failure_is_reported_without_the_text_the_cli_gave(self) -> None:
        with pytest.raises(ProviderRequestError) as raised:
            parse_usage({"status": "ERROR", "error": "quota service unavailable for user-a@x.test"})

        assert "user-a@x.test" not in str(raised.value)

    @pytest.mark.parametrize(
        "reshaped",
        [
            {"status": "SUCCESS"},
            {"status": "SUCCESS", "command": {"name": "credits", "data": {"groups": []}}},
            {"status": "SUCCESS", "command": {"name": "usage", "data": {"groups": "everything"}}},
            {"status": 1},
            {"command": {"name": "usage", "data": {"groups": []}}},
        ],
    )
    def test_an_answer_of_another_shape_is_a_schema_error(self, reshaped: dict[str, Any]) -> None:
        with pytest.raises(ProviderSchemaError):
            parse_usage(reshaped)

    def test_a_schema_error_does_not_quote_the_answer(self) -> None:
        with pytest.raises(ProviderSchemaError) as raised:
            parse_usage(answer(("Gemini Models", [bucket("gemini-weekly", "weekly", "persona.a@example.test")])))

        assert "persona.a" not in str(raised.value)
        assert raised.value.__cause__ is None


class TestWindowLengths:
    @pytest.mark.parametrize(
        ("window", "seconds"),
        [
            ("weekly", WEEK_SECONDS),
            ("daily", DAY_SECONDS),
            ("5h", FIVE_HOURS_SECONDS),
            ("1h", 3600),
            ("2d", 2 * DAY_SECONDS),
            ("9999h", 9999 * 3600),
            ("3650d", MAX_WINDOW_SECONDS),
        ],
    )
    def test_named_and_counted_windows_have_their_length(self, window: str, seconds: int) -> None:
        assert window_seconds(window) == seconds

    @pytest.mark.parametrize(
        "window", [None, "", "0h", "05h", "10000h", "3651d", "9999d", "5m", "5 h", "h", "monthly", "Weekly"]
    )
    def test_a_name_that_is_not_known_has_no_length(self, window: str | None) -> None:
        assert window_seconds(window) is None


SIGN_IN_HEADER = "I1029 15:52:48.172702       1 server_oauth.go:224] "
"""A glog header as agy 1.4.10 writes it, the thread id padded to its column."""


def sign_in_line(email: str, method: str = "consumer") -> bytes:
    return f"{SIGN_IN_HEADER}applyAuthResult: email={email}, authMethod={method}, quotaProject=\n".encode()


class TestWhoSignedIn:
    def test_the_run_names_the_account_it_signed_in_as(self) -> None:
        assert signed_in_email(b"I1029 starting\n" + sign_in_line(PERSONA_EMAIL)) == PERSONA_EMAIL

    def test_the_same_account_logged_twice_is_that_account(self) -> None:
        assert signed_in_email(sign_in_line(PERSONA_EMAIL) * 2) == PERSONA_EMAIL

    def test_a_run_that_signed_in_as_two_accounts_is_no_reading(self) -> None:
        with pytest.raises(NoQuotaDataError):
            signed_in_email(sign_in_line(PERSONA_EMAIL) + sign_in_line("persona.b@example.test"))

    def test_letter_case_is_the_same_account_and_a_different_mailbox_is_still_refused(self) -> None:
        spelled = "Persona.A@Example.Test"

        assert signed_in_email(sign_in_line(spelled) + sign_in_line(spelled.lower())) == spelled
        assert identity_for(spelled).external_id == identity_for(spelled.lower()).external_id
        with pytest.raises(NoQuotaDataError):
            signed_in_email(sign_in_line(spelled) + sign_in_line("persona.b@example.test"))

    @pytest.mark.parametrize(
        "log",
        [b"", b"applyAuthResult: email=, authMethod=consumer\n", b"OAuth: authenticated successfully as someone\n"],
    )
    def test_a_run_that_logged_no_sign_in_is_a_schema_error(self, log: bytes) -> None:
        with pytest.raises(ProviderSchemaError, match="did not log who is signed in"):
            signed_in_email(log)

    @pytest.mark.parametrize(
        "log",
        [
            pytest.param(
                b'I1029 15:52:49.000001       1 plugin.go:12] quoted="'
                + sign_in_line("wrong@example.test").rstrip(b"\n")
                + b'"\n',
                id="quoted-inside-another-record",
            ),
            pytest.param(b"prefix " + sign_in_line("wrong@example.test"), id="not-at-line-start"),
            pytest.param(sign_in_line("wrong@example.test").replace(b"I1029", b"W1029"), id="not-info-severity"),
            pytest.param(
                sign_in_line("wrong@example.test").replace(b"server_oauth.go", b"plugin.go"), id="another-source-file"
            ),
        ],
    )
    def test_sign_in_words_outside_a_whole_sign_in_record_name_no_account(self, log: bytes) -> None:
        with pytest.raises(ProviderSchemaError, match="did not log who is signed in"):
            signed_in_email(log)

    @pytest.mark.parametrize(
        "record",
        [
            pytest.param(sign_in_line("unknown"), id="not-an-email"),
            pytest.param(sign_in_line("@example.test"), id="no-local-part"),
            pytest.param(sign_in_line("persona@"), id="no-domain"),
            pytest.param(sign_in_line("persona@localhost"), id="one-label-domain"),
            pytest.param(sign_in_line("persona@@example.test"), id="two-at-signs-together"),
            pytest.param(sign_in_line("a@b@example.test"), id="two-at-signs"),
            pytest.param(sign_in_line("a@b.c;wrong"), id="a-character-no-email-holds"),
            pytest.param(sign_in_line('wrong@example.test"'), id="email-carrying-a-quote"),
            pytest.param(sign_in_line("persöna@example.test"), id="valid-utf8-but-not-ascii"),
            pytest.param(sign_in_line("wrong@example.test", "consumer;x"), id="method-not-ending-its-field"),
            pytest.param(sign_in_line("").replace(b"email=, ", b""), id="no-email-field"),
            pytest.param(
                sign_in_line("wrong@example.test").replace(b"consumer,", b"consumer\r,"),
                id="a-carriage-return-mid-line",
            ),
            pytest.param(
                sign_in_line(PERSONA_EMAIL) + sign_in_line("wrong@example.test").replace(b"consumer,", b"consumer\r,"),
                id="a-carriage-return-mid-line-beside-a-readable-record",
            ),
        ],
    )
    def test_a_sign_in_record_that_cannot_be_read_refuses_the_run(self, record: bytes) -> None:
        with pytest.raises(ProviderSchemaError, match=r"^Antigravity CLI logged a sign-in record that cannot be read$"):
            signed_in_email(record)

    @pytest.mark.parametrize("bad", [b"\xff", b"\xfe", b"\xc3"], ids=["byte-ff", "byte-fe", "a-lone-utf8-lead-byte"])
    def test_an_email_that_is_not_ascii_is_refused_not_repaired(self, bad: bytes) -> None:
        record = sign_in_line("persona").replace(b"email=persona", b"email=persona" + bad + b"@example.test")

        with pytest.raises(ProviderSchemaError, match="cannot be read"):
            signed_in_email(record)

    @pytest.mark.parametrize("order", ["readable-first", "unreadable-first"])
    def test_an_unreadable_record_beside_a_readable_one_refuses_the_run_rather_than_being_skipped(
        self, order: str
    ) -> None:
        readable, unreadable = sign_in_line(PERSONA_EMAIL), sign_in_line("unknown")
        log = readable + unreadable if order == "readable-first" else unreadable + readable

        with pytest.raises(ProviderSchemaError, match="cannot be read"):
            signed_in_email(log)

    def test_a_forged_record_on_its_own_line_beside_the_real_one_is_no_reading(self) -> None:
        """A message logged with an embedded newline can put a glog-shaped line in the log (accepted residual)."""
        forged = b'I1029 15:52:49.000001       1 plugin.go:12] msg="first line\n' + sign_in_line("wrong@example.test")

        with pytest.raises(NoQuotaDataError):
            signed_in_email(forged + sign_in_line(PERSONA_EMAIL))

    def test_a_quoted_sign_in_beside_the_real_one_does_not_change_the_account(self) -> None:
        quoted = b'I1029 15:52:49.000001       1 plugin.go:12] msg="' + sign_in_line("wrong@example.test").rstrip(b"\n")
        assert signed_in_email(quoted + b'"\n' + sign_in_line(PERSONA_EMAIL)) == PERSONA_EMAIL

    def test_a_record_with_a_carriage_return_line_ending_is_read(self) -> None:
        assert signed_in_email(sign_in_line(PERSONA_EMAIL).replace(b"quotaProject=\n", b"quotaProject=\r\n")) == (
            PERSONA_EMAIL
        )

    @pytest.mark.parametrize("ending", [b"\n", b"\r\n", b""], ids=["lf", "crlf", "end-of-log"])
    def test_a_record_that_ends_at_its_method_is_read(self, ending: bytes) -> None:
        record = f"{SIGN_IN_HEADER}applyAuthResult: email={PERSONA_EMAIL}, authMethod=consumer".encode() + ending

        assert signed_in_email(record) == PERSONA_EMAIL

    @pytest.mark.parametrize("email", ["persona.a@example.test", "a+b@sub.example.co", "x@y.z", "A_1%-x@ex-ample.test"])
    def test_an_email_with_a_dotted_domain_is_a_sign_in(self, email: str) -> None:
        assert signed_in_email(sign_in_line(email)) == email

    def test_the_account_key_ignores_letter_case_and_the_label_keeps_it(self) -> None:
        identity = identity_for("Persona.A@Example.Test")

        assert (identity.provider, identity.external_id, identity.default_label, identity.email) == (
            Provider.GEMINI,
            "persona.a@example.test",
            "Persona.A@Example.Test",
            "Persona.A@Example.Test",
        )


class TestTheChildEnvironment:
    def test_home_is_the_standing_home_and_every_google_credential_variable_is_dropped(self, tmp_path: Path) -> None:
        inherited = {
            "PATH": "/usr/bin",
            "HOME": "/Users/someone",
            "GEMINI_API_KEY": "key",
            "GOOGLE_APPLICATION_CREDENTIALS": "/Users/someone/adc.json",
            "GOOGLE_CLOUD_PROJECT": "project",
            "AGY_ADC_AUTH": "1",
            "ANTIGRAVITY_PROJECT_ID": "project",
            "JETSKI_PROXY_SOCKET": "/Users/someone/proxy.sock",
            "CLOUDSDK_CONFIG": "/Users/someone/.config/gcloud",
            "GCLOUD_PROJECT": "project",
            "UNRELATED": "kept",
        }

        assert cli_environment(inherited, tmp_path) == {"PATH": "/usr/bin", "HOME": str(tmp_path), "UNRELATED": "kept"}


def fake_source(home: Path, record: Path, scenario: str = "ok", **extra: str) -> GeminiCliSource:
    environment = {
        "FAKE_PROTOCOL": "gemini",
        "FAKE_SCENARIO": scenario,
        "FAKE_RECORD": str(record),
        "PATH": "/usr/bin:/bin",
    } | extra
    return GeminiCliSource(home, FAKE_CLI, environment)


def recorded(record: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in record.read_text().splitlines()]


@pytest.fixture
def unlocked(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """Every home whose keychain a read asked to unlock; the keychain itself is tested separately below."""
    calls: list[Path] = []
    monkeypatch.setattr(gemini_cli, "unlock_home_keychain", calls.append)
    return calls


@pytest.fixture
def home(tmp_path: Path, unlocked: list[Path]) -> Path:
    """A standing home whose keychain counts as unlocked."""
    standing_home = tmp_path / "gemini-work"
    standing_home.mkdir(mode=0o700)
    return standing_home


class TestTheSource:
    def test_a_reading_is_the_usage_for_the_account_that_run_signed_in_as(
        self, home: Path, tmp_path: Path, unlocked: list[Path]
    ) -> None:
        source = fake_source(home, tmp_path / "record")

        reading = source.read_quota(NOW)

        assert unlocked == [home.resolve()]
        assert reading.identity == identity_for(PERSONA_EMAIL)
        assert [(window.key, window.used_percent) for window in reading.windows] == [
            ("gemini_weekly", 25.0),
            ("gemini_5h", 50.0),
            ("3p_weekly", 0.0),
        ]
        assert (reading.observed_at, reading.source) == (NOW, "api")
        assert source.current_identity() == identity_for(PERSONA_EMAIL)
        assert source.source_id == f"gemini:{home.resolve()}"

    def test_the_cli_runs_in_the_home_as_its_home_without_inherited_google_credentials(
        self, home: Path, tmp_path: Path
    ) -> None:
        record = tmp_path / "record"
        source = fake_source(home, record, GEMINI_API_KEY="key", AGY_ADC_AUTH="1", GOOGLE_CLOUD_PROJECT="p")

        source.read_quota(NOW)

        started, ran = recorded(record)[:2]
        assert started["env"] == {}
        assert started["home"] == str(home.resolve())
        assert ran["cwd"] == str(home.resolve())
        assert started["argv"] == [
            *gemini_cli.CLI_ARGUMENTS,
            "--log-file",
            str(home.resolve() / gemini_cli.READ_LOG_FILE_NAME),
        ]

    def test_the_cli_reads_end_of_input_so_a_sign_in_prompt_cannot_wait_for_an_answer(
        self, home: Path, tmp_path: Path
    ) -> None:
        record = tmp_path / "record"

        fake_source(home, record).read_quota(NOW)

        assert recorded(record)[1]["stdin"] == ""

    def test_the_sign_in_record_written_as_the_cli_exits_is_waited_for(self, home: Path, tmp_path: Path) -> None:
        source = fake_source(home, tmp_path / "record", FAKE_GEMINI_EXIT_DELAY="1.0")

        assert source.read_quota(NOW).identity.email == PERSONA_EMAIL

    def test_only_this_runs_log_is_read_never_an_earlier_one(self, home: Path, tmp_path: Path) -> None:
        (home / gemini_cli.READ_LOG_FILE_NAME).write_bytes(sign_in_line("persona.b@example.test"))

        reading = fake_source(home, tmp_path / "record").read_quota(NOW)

        assert reading.identity.email == PERSONA_EMAIL

    def test_a_link_left_at_the_log_path_is_removed_and_its_target_left_alone(self, home: Path, tmp_path: Path) -> None:
        elsewhere = tmp_path / "elsewhere.log"
        elsewhere.write_bytes(b"kept")
        (home / gemini_cli.READ_LOG_FILE_NAME).symlink_to(elsewhere)

        fake_source(home, tmp_path / "record").read_quota(NOW)

        assert elsewhere.read_bytes() == b"kept"
        assert not (home / gemini_cli.READ_LOG_FILE_NAME).is_symlink()
        assert (home / gemini_cli.READ_LOG_FILE_NAME).stat().st_mode & 0o777 == 0o600

    @pytest.mark.parametrize(
        ("stored", "error", "message"),
        [
            (False, CredentialUnavailableError, "no Gemini login in this home yet"),
            (True, CredentialExpiredError, "could not sign in with this home's login"),
            (None, CredentialExpiredError, "could not sign in with this home's login"),
        ],
    )
    def test_a_refused_sign_in_is_a_missing_login_only_when_the_keychain_holds_none(
        self,
        home: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        stored: bool | None,
        error: type[Exception],
        message: str,
    ) -> None:
        asked: list[tuple[Path, str, str]] = []

        def holds(home_asked: Path, service: str, account: str) -> bool | None:
            asked.append((home_asked, service, account))
            return stored

        monkeypatch.setattr(gemini_cli, "holds_item", holds)
        source = fake_source(home, tmp_path / "record")
        source.read_quota(NOW)
        signed_out = fake_source(home, tmp_path / "record", "signed_out")
        signed_out._last_identity = source.current_identity()

        with pytest.raises(error, match=message):
            signed_out.read_quota(NOW)

        assert asked == [(home.resolve(), "gemini", "antigravity")]
        assert signed_out.current_identity() is None

    @pytest.mark.parametrize(
        ("scenario", "error"),
        [
            ("failed", ProviderRequestError),
            ("no_sign_in_logged", ProviderSchemaError),
            ("two_accounts", NoQuotaDataError),
        ],
    )
    def test_a_run_that_cannot_be_trusted_gives_no_reading_and_forgets_the_identity(
        self, home: Path, tmp_path: Path, scenario: str, error: type[Exception]
    ) -> None:
        source = fake_source(home, tmp_path / "record")
        source.read_quota(NOW)
        failing = fake_source(home, tmp_path / "record", scenario)
        failing._last_identity = source.current_identity()

        with pytest.raises(error):
            failing.read_quota(NOW)

        assert failing.current_identity() is None

    @pytest.mark.parametrize("status", ["1", "3", "255"])
    def test_a_run_that_answered_and_then_exited_with_a_failure_gives_no_reading(
        self, home: Path, tmp_path: Path, status: str
    ) -> None:
        source = fake_source(home, tmp_path / "record")
        source.read_quota(NOW)
        failing = fake_source(home, tmp_path / "record", FAKE_GEMINI_EXIT_STATUS=status)
        failing._last_identity = source.current_identity()

        with pytest.raises(ProviderRequestError, match=f"^Antigravity CLI exited with status {status}$"):
            failing.read_quota(NOW)

        assert failing.current_identity() is None

    def test_a_refused_sign_in_that_exits_with_a_failure_is_still_reported_as_the_refusal(
        self, home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(gemini_cli, "holds_item", lambda *_: True)
        signed_out = fake_source(home, tmp_path / "record", "signed_out", FAKE_GEMINI_EXIT_STATUS="1")

        with pytest.raises(CredentialExpiredError):
            signed_out.read_quota(NOW)

    def test_a_run_that_exited_cleanly_after_answering_is_a_reading(self, home: Path, tmp_path: Path) -> None:
        reading = fake_source(home, tmp_path / "record", FAKE_GEMINI_EXIT_STATUS="0").read_quota(NOW)

        assert reading.identity.email == PERSONA_EMAIL

    def test_a_cli_that_does_not_exit_is_stopped_and_reported(
        self, home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(gemini_cli, "CLI_TIMEOUT_SECONDS", 1.0)

        with pytest.raises(ProviderRequestError, match="did not exit in time"):
            fake_source(home, tmp_path / "record", "never_exits").read_quota(NOW)

    def test_a_cli_that_closes_its_output_but_does_not_exit_is_stopped_and_reported(
        self, home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(gemini_cli, "CLI_TIMEOUT_SECONDS", 1.0)
        ends_read: list[int] = []
        read = rpc.os.read

        def counting_read(descriptor: int, size: int) -> bytes:
            chunk = read(descriptor, size)
            if chunk == b"":
                ends_read.append(descriptor)
            return chunk

        monkeypatch.setattr(rpc.os, "read", counting_read)

        with pytest.raises(ProviderRequestError, match=r"^Antigravity CLI did not exit in time$"):
            fake_source(home, tmp_path / "record", "closes_output_and_lingers").read_quota(NOW)

        assert ends_read
        assert len(ends_read) == len(set(ends_read)), "an output already at its end was read again"

    def test_a_cli_that_exits_while_a_process_it_started_holds_its_output_is_read_at_once(
        self, home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """agy starts a background updater on every run; one that keeps the pipe open must not stall the read."""
        monkeypatch.setattr(gemini_cli, "CLI_TIMEOUT_SECONDS", 10.0)
        started = time.monotonic()

        reading = fake_source(home, tmp_path / "record", "leaves_a_process_holding_its_output").read_quota(NOW)

        assert reading.identity.email == PERSONA_EMAIL
        assert time.monotonic() - started < 5.0

    def test_a_cli_that_writes_more_than_a_pipe_holds_after_answering_still_exits_and_is_read(
        self, home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(gemini_cli, "CLI_TIMEOUT_SECONDS", 5.0)

        reading = fake_source(home, tmp_path / "record", "chatty_after_answer").read_quota(NOW)

        assert reading.identity.email == PERSONA_EMAIL

    def test_the_source_reads_the_home_it_identified_when_it_was_built(self, home: Path, tmp_path: Path) -> None:
        assert fake_source(home, tmp_path / "record").home == home.resolve()

    def test_a_log_path_that_cannot_be_prepared_starts_no_cli(self, home: Path, tmp_path: Path) -> None:
        (home / gemini_cli.READ_LOG_FILE_NAME).mkdir()
        record = tmp_path / "record"

        with pytest.raises(ProviderRequestError, match="cannot prepare the Antigravity CLI log"):
            fake_source(home, record).read_quota(NOW)

        assert not record.exists()

    def test_a_run_that_leaves_no_log_is_a_schema_error(self, home: Path, tmp_path: Path) -> None:
        with pytest.raises(ProviderSchemaError, match="wrote no log"):
            fake_source(home, tmp_path / "record", "log_removed").read_quota(NOW)

    def test_a_log_replaced_by_a_link_is_not_followed(self, home: Path, tmp_path: Path) -> None:
        elsewhere = tmp_path / "elsewhere.log"
        elsewhere.write_bytes(sign_in_line("persona.b@example.test"))
        source = fake_source(home, tmp_path / "record", "log_replaced_by_link", FAKE_GEMINI_LINK_TARGET=str(elsewhere))

        with pytest.raises(ProviderRequestError, match="cannot read the Antigravity CLI log"):
            source.read_quota(NOW)

        assert source.current_identity() is None

    def test_a_keychain_that_will_not_unlock_starts_no_cli(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        home = tmp_path / "gemini-work"
        home.mkdir(mode=0o700)
        record = tmp_path / "record"

        def refuse(_home: Path) -> None:
            raise CredentialUnavailableError("locked")

        monkeypatch.setattr(gemini_cli, "unlock_home_keychain", refuse)

        with pytest.raises(CredentialUnavailableError, match="locked"):
            fake_source(home, record).read_quota(NOW)

        assert not record.exists()


def security_for(home: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [SECURITY, *arguments],
        env={"HOME": str(home), "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.fixture
def keychain_home(tmp_path: Path) -> Iterator[Path]:
    """A private home with its own keychain, deleted afterwards so securityd forgets it."""
    home = tmp_path / "gemini-work"
    home.mkdir(mode=0o700)
    yield home
    if keychain_path(home).exists():
        security_for(home, "delete-keychain", str(keychain_path(home)))


class TestTheHomeKeychain:
    def test_the_home_gets_an_owner_only_keychain_that_is_its_default_and_only_one(self, keychain_home: Path) -> None:
        prepare_home_keychain(keychain_home)

        keychain = keychain_path(keychain_home)
        assert keychain.stat().st_mode & 0o777 == 0o600
        assert security_for(keychain_home, "default-keychain").stdout.strip() == f'"{keychain}"'
        assert security_for(keychain_home, "list-keychains", "-d", "user").stdout.strip() == f'"{keychain}"'
        assert "no-timeout" in security_for(keychain_home, "show-keychain-info", str(keychain)).stderr

    def test_an_item_stored_for_the_home_stays_out_of_the_real_users_keychains(self, keychain_home: Path) -> None:
        prepare_home_keychain(keychain_home)
        service = f"usagedash-test-{secrets.token_hex(8)}"

        assert (
            security_for(keychain_home, "add-generic-password", "-s", service, "-a", "probe", "-w", "x").returncode == 0
        )

        assert security_for(keychain_home, "find-generic-password", "-s", service).returncode == 0
        real = subprocess.run([SECURITY, "find-generic-password", "-s", service], capture_output=True, check=False)
        assert real.returncode == 44

    def test_preparing_again_keeps_the_login_already_stored(self, keychain_home: Path) -> None:
        prepare_home_keychain(keychain_home)
        security_for(keychain_home, "add-generic-password", "-s", "gemini", "-a", "antigravity", "-w", "stored")

        prepare_home_keychain(keychain_home)

        found = security_for(keychain_home, "find-generic-password", "-s", "gemini", "-a", "antigravity", "-w")
        assert found.stdout.strip() == "stored"

    def test_a_locked_keychain_is_unlocked_without_asking(self, keychain_home: Path) -> None:
        prepare_home_keychain(keychain_home)
        keychain = str(keychain_path(keychain_home))
        assert security_for(keychain_home, "lock-keychain", keychain).returncode == 0

        unlock_home_keychain(keychain_home)

        assert "no-timeout" in security_for(keychain_home, "show-keychain-info", keychain).stderr

    @pytest.mark.parametrize(
        ("level", "mode", "label"),
        [
            ("home", 0o755, "the standing home"),
            ("library", 0o750, "its Library directory"),
            ("keychains", 0o701, "its keychain directory"),
            ("preferences", 0o750, "its preferences directory"),
            ("keychain", 0o640, "its keychain"),
        ],
    )
    def test_a_level_others_have_permissions_on_is_refused_before_security_runs(
        self, keychain_home: Path, monkeypatch: pytest.MonkeyPatch, level: str, mode: int, label: str
    ) -> None:
        prepare_home_keychain(keychain_home)
        keychain = keychain_path(keychain_home)
        paths = {"home": keychain_home, "library": keychain.parent.parent, "keychains": keychain.parent}
        paths["preferences"] = keychain_home / "Library" / "Preferences"
        paths["keychain"] = keychain
        paths[level].chmod(mode)
        monkeypatch.setattr(home_keychain, "SECURITY_BINARY", "/nonexistent/security")

        with pytest.raises(ConfigError) as raised:
            unlock_home_keychain(keychain_home)

        assert str(raised.value) == (
            f"{label} is not private to this account: its group or other accounts have permissions on it; "
            "run `usagedash login` for it again"
        )
        paths[level].chmod(0o600 if level == "keychain" else 0o700)

    def test_keychain_preferences_readable_by_all_as_macos_writes_them_are_accepted(self, keychain_home: Path) -> None:
        prepare_home_keychain(keychain_home)
        preferences = home_keychain.keychain_preferences_path(keychain_home)
        assert preferences.is_file()
        preferences.chmod(0o644)

        unlock_home_keychain(keychain_home)

    def test_a_home_whose_keychain_preferences_are_missing_is_told_to_sign_in_again(
        self, keychain_home: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Without the file a new security process searches no keychain, and agy would not find the login."""
        prepare_home_keychain(keychain_home)
        home_keychain.keychain_preferences_path(keychain_home).unlink()
        monkeypatch.setattr(home_keychain, "SECURITY_BINARY", "/nonexistent/security")

        with pytest.raises(ConfigError) as raised:
            unlock_home_keychain(keychain_home)

        assert str(raised.value) == "its keychain preferences are missing; run `usagedash login` for it again"

    def test_a_home_whose_preferences_directory_is_missing_is_told_to_sign_in_again_not_to_remove_it(
        self, keychain_home: Path
    ) -> None:
        prepare_home_keychain(keychain_home)
        preferences = home_keychain.keychain_preferences_path(keychain_home)
        preferences.unlink()
        preferences.parent.rmdir()

        with pytest.raises(ConfigError) as raised:
            unlock_home_keychain(keychain_home)

        assert str(raised.value) == "its preferences directory is missing; run `usagedash login` for it again"
        prepare_home_keychain(keychain_home)
        unlock_home_keychain(keychain_home)

    def test_a_keychain_with_another_hard_link_is_refused_by_every_use(
        self, keychain_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The same file under another name, such as another home's keychain, would share one login item."""
        prepare_home_keychain(keychain_home)
        (tmp_path / "other-home-keychain").hardlink_to(keychain_path(keychain_home))
        calls: list[tuple[str, ...]] = []

        def record(_home: Path, *arguments: str) -> subprocess.CompletedProcess[bytes]:
            calls.append(arguments)
            return subprocess.CompletedProcess(args=[], returncode=0)

        monkeypatch.setattr(home_keychain, "_security", record)

        with pytest.raises(ConfigError, match=r": it has another hard link; remove it and sign in again$"):
            unlock_home_keychain(keychain_home)
        with pytest.raises(ConfigError, match=r": it has another hard link; remove it and sign in again$"):
            prepare_home_keychain(keychain_home)
        assert holds_item(keychain_home, "gemini", "antigravity") is None

        assert calls == []

    def test_a_home_another_account_could_replace_from_above_is_refused(
        self, keychain_home: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        prepare_home_keychain(keychain_home)
        walked: list[Path] = []

        def refuse(path: Path, **_: bool) -> None:
            walked.append(path)
            raise ConfigError("an ancestor lets another account replace it")

        monkeypatch.setattr(home_keychain, "ensure_no_ancestor_lets_another_account_replace", refuse)
        monkeypatch.setattr(home_keychain, "SECURITY_BINARY", "/nonexistent/security")

        with pytest.raises(ConfigError, match=r"^an ancestor lets another account replace it$"):
            unlock_home_keychain(keychain_home)

        assert walked == [keychain_home]

    @pytest.mark.parametrize(
        "settings",
        [
            pytest.param({"DLDBSearchList": [{"DbName": "~/Library/Keychains/login.keychain"}]}, id="another-keychain"),
            pytest.param(
                {
                    "DLDBSearchList": [{"DbName": "~/Library/Keychains/usagedash.keychain"}],
                    "DefaultKeychain": [{"DbName": "/Users/someone/Library/Keychains/login.keychain-db"}],
                },
                id="another-default",
            ),
            pytest.param(
                {
                    "DLDBSearchList": [
                        {"DbName": "~/Library/Keychains/usagedash.keychain"},
                        {"DbName": "/Library/Keychains/System.keychain"},
                    ]
                },
                id="another-keychain-also-searched",
            ),
            pytest.param({"DLDBSearchList": []}, id="nothing-searched"),
            pytest.param({"DLDBSearchList": [{"DbName": "~/Library/Keychains/usagedash.keychain"}]}, id="no-default"),
            pytest.param(
                {"DLDBSearchList": [{"DbName": "~/Library/Keychains/usagedash.keychain"}], "DefaultKeychain": []},
                id="empty-default",
            ),
            pytest.param({}, id="no-search-list"),
            pytest.param({"DLDBSearchList": "~/Library/Keychains/usagedash.keychain"}, id="search-list-not-a-list"),
            pytest.param(
                {"DLDBSearchList": [{"DbName": "~/Library/Keychains/usagedash.keychain"}], "DefaultKeychain": {}},
                id="default-not-a-list",
            ),
            pytest.param(
                {
                    "DLDBSearchList": ["~/Library/Keychains/usagedash.keychain"],
                    "DefaultKeychain": [{"DbName": "~/Library/Keychains/usagedash.keychain"}],
                },
                id="entry-not-a-dictionary",
            ),
            pytest.param(["not", "a", "dictionary"], id="not-a-dictionary"),
        ],
    )
    def test_keychain_preferences_that_select_any_other_keychain_are_refused(
        self, keychain_home: Path, settings: dict[str, object] | list[str]
    ) -> None:
        prepare_home_keychain(keychain_home)
        preferences = home_keychain.keychain_preferences_path(keychain_home)
        preferences.write_bytes(plistlib.dumps(settings))

        with pytest.raises(ConfigError) as raised:
            unlock_home_keychain(keychain_home)

        assert str(raised.value) == (
            "its keychain preferences select a keychain other than its own; run `usagedash login` for it again"
        )

    def test_a_keychain_directory_that_is_a_link_is_refused_and_not_taken_for_a_signed_out_home(
        self, keychain_home: Path, tmp_path: Path
    ) -> None:
        empty = tmp_path / "empty-keychains"
        empty.mkdir(mode=0o700)
        library = keychain_home / "Library"
        library.mkdir(mode=0o700)
        (library / "Keychains").symlink_to(empty)

        with pytest.raises(
            ConfigError, match=r"^its keychain directory is not private to this account: it is a symbolic"
        ):
            unlock_home_keychain(keychain_home)

    @pytest.mark.parametrize("missing", ["Library", "Library/Keychains"])
    def test_a_home_with_no_way_to_a_keychain_yet_is_signed_out(self, keychain_home: Path, missing: str) -> None:
        if missing == "Library/Keychains":
            (keychain_home / "Library").mkdir(mode=0o700)

        with pytest.raises(CredentialUnavailableError, match="no keychain yet"):
            unlock_home_keychain(keychain_home)

    def test_a_listed_home_that_does_not_exist_is_signed_out(self, tmp_path: Path) -> None:
        with pytest.raises(CredentialUnavailableError, match="no keychain yet"):
            unlock_home_keychain(tmp_path / "never-made")

    @pytest.mark.parametrize(
        "content",
        [
            pytest.param(b'<?xml version="1.0"?><plist version="1.0"><dict><key>DLDB', id="truncated-xml"),
            pytest.param(plistlib.dumps([[]], fmt=plistlib.FMT_BINARY), id="binary-but-not-a-dictionary"),
            pytest.param(
                plistlib.dumps(
                    {
                        "DLDBSearchList": [{"DbName": ["~/Library/Keychains/usagedash.keychain"]}],
                        "DefaultKeychain": [{"DbName": {"name": "~/Library/Keychains/usagedash.keychain"}}],
                    }
                ),
                id="a-name-that-is-not-text",
            ),
        ],
    )
    def test_keychain_preferences_that_cannot_be_read_as_this_homes_are_refused_with_a_remedy(
        self, keychain_home: Path, content: bytes
    ) -> None:
        prepare_home_keychain(keychain_home)
        home_keychain.keychain_preferences_path(keychain_home).write_bytes(content)

        with pytest.raises(ConfigError) as raised:
            unlock_home_keychain(keychain_home)

        assert str(raised.value) == (
            "its keychain preferences select a keychain other than its own; run `usagedash login` for it again"
        )

    def test_keychain_preferences_nested_too_deeply_to_parse_are_refused(
        self, keychain_home: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        prepare_home_keychain(keychain_home)

        def too_deep(_handle: object) -> object:
            raise RecursionError

        monkeypatch.setattr(home_keychain.plistlib, "load", too_deep)

        with pytest.raises(ConfigError, match="select a keychain other than its own"):
            unlock_home_keychain(keychain_home)

    def test_keychain_preferences_that_cannot_be_examined_say_to_remove_the_home(
        self, keychain_home: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        prepare_home_keychain(keychain_home)
        preferences = home_keychain.keychain_preferences_path(keychain_home)
        lstat = os.lstat

        def refusing_lstat(path: str | os.PathLike[str]) -> os.stat_result:
            if Path(path) == preferences:
                raise PermissionError("not shown")
            return lstat(path)

        monkeypatch.setattr(home_keychain.os, "lstat", refusing_lstat)

        with pytest.raises(ConfigError) as raised:
            unlock_home_keychain(keychain_home)

        assert str(raised.value) == (
            "its keychain preferences cannot be examined (PermissionError); "
            "remove the standing home and run `usagedash login` for it again"
        )

    def test_keychain_preferences_that_are_not_a_property_list_are_refused(self, keychain_home: Path) -> None:
        prepare_home_keychain(keychain_home)
        home_keychain.keychain_preferences_path(keychain_home).write_bytes(b"not a property list")

        with pytest.raises(ConfigError, match="select a keychain other than its own"):
            unlock_home_keychain(keychain_home)

    @pytest.mark.parametrize(
        "name",
        [
            "~/Library/Keychains/usagedash.keychain",
            "~/Library/Keychains/usagedash.keychain-db",
            "ABSOLUTE",
            "ABSOLUTE-WITHOUT-DB",
        ],
    )
    def test_keychain_preferences_naming_this_homes_keychain_in_any_spelling_are_accepted(
        self, keychain_home: Path, name: str
    ) -> None:
        prepare_home_keychain(keychain_home)
        keychain = str(keychain_path(keychain_home))
        spelled = {"ABSOLUTE": keychain, "ABSOLUTE-WITHOUT-DB": keychain.removesuffix("-db")}.get(name, name)
        entry = {"DbName": spelled, "GUID": "{87191ca3-0fc9-11d4-849a-000502b52122}", "SubserviceType": 6}
        preferences = home_keychain.keychain_preferences_path(keychain_home)
        preferences.write_bytes(plistlib.dumps({"DLDBSearchList": [entry], "DefaultKeychain": [entry]}))

        unlock_home_keychain(keychain_home)

    def test_keychain_preferences_another_account_could_rewrite_are_refused(self, keychain_home: Path) -> None:
        prepare_home_keychain(keychain_home)
        preferences = home_keychain.keychain_preferences_path(keychain_home)
        preferences.chmod(0o664)

        with pytest.raises(ConfigError, match=r"^its keychain preferences could be changed by another account: "):
            unlock_home_keychain(keychain_home)

    def test_keychain_preferences_that_are_a_link_are_refused_and_not_followed(
        self, keychain_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        prepare_home_keychain(keychain_home)
        preferences = home_keychain.keychain_preferences_path(keychain_home)
        elsewhere = tmp_path / "working-home-preferences.plist"
        elsewhere.write_bytes(preferences.read_bytes())
        preferences.unlink()
        preferences.symlink_to(elsewhere)
        monkeypatch.setattr(home_keychain, "SECURITY_BINARY", "/nonexistent/security")

        with pytest.raises(ConfigError) as raised:
            unlock_home_keychain(keychain_home)

        assert str(raised.value) == (
            "its keychain preferences could be changed by another account: it is not a regular file; "
            "remove the standing home and run `usagedash login` for it again"
        )

    def test_keychain_preferences_that_are_a_directory_are_refused(self, keychain_home: Path) -> None:
        prepare_home_keychain(keychain_home)
        preferences = home_keychain.keychain_preferences_path(keychain_home)
        preferences.unlink()
        preferences.mkdir(mode=0o700)

        with pytest.raises(ConfigError, match="it is not a regular file; remove the standing home"):
            unlock_home_keychain(keychain_home)

    @pytest.mark.parametrize(
        ("level", "mode", "label"),
        [
            ("home", 0o770, "the standing home"),
            ("keychains", 0o720, "its keychain directory"),
            ("keychain", 0o620, "its keychain"),
        ],
    )
    def test_a_level_another_account_could_change_says_to_remove_the_home_first(
        self, keychain_home: Path, level: str, mode: int, label: str
    ) -> None:
        """Signing in again refuses a home another account could have changed, so that advice would not work."""
        prepare_home_keychain(keychain_home)
        keychain = keychain_path(keychain_home)
        path = {"home": keychain_home, "keychains": keychain.parent, "keychain": keychain}[level]
        path.chmod(mode)
        try:
            with pytest.raises(ConfigError) as raised:
                unlock_home_keychain(keychain_home)
        finally:
            path.chmod(0o600 if level == "keychain" else 0o700)

        assert str(raised.value) == (
            f"{label} is not private to this account: its group or other accounts have permissions on it; "
            "remove the standing home and run `usagedash login` for it again"
        )

    def test_a_level_that_cannot_be_examined_for_change_says_to_remove_the_home_first(
        self, keychain_home: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        prepare_home_keychain(keychain_home)
        keychain_home.chmod(0o750)

        def cannot_look(_path: Path, **_: bool) -> str | None:
            raise ConfigError("not shown")

        monkeypatch.setattr(home_keychain, "what_lets_another_account_change", cannot_look)
        try:
            with pytest.raises(ConfigError, match="; remove the standing home and run `usagedash login`"):
                unlock_home_keychain(keychain_home)
        finally:
            keychain_home.chmod(0o700)

    def test_a_keychain_whose_access_list_lets_everyone_read_is_refused(self, keychain_home: Path) -> None:
        prepare_home_keychain(keychain_home)
        keychain = keychain_path(keychain_home)
        subprocess.run(["/bin/chmod", "+a", "everyone allow read", str(keychain)], check=True)

        with pytest.raises(ConfigError, match=r"^its keychain is not private to this account: its access"):
            unlock_home_keychain(keychain_home)

    def test_a_level_that_cannot_be_examined_is_refused_by_error_type(
        self, keychain_home: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        prepare_home_keychain(keychain_home)

        def cannot_look(_path: Path) -> str | None:
            raise PermissionError("not shown")

        monkeypatch.setattr(home_keychain, "what_lets_another_account_access", cannot_look)

        with pytest.raises(ConfigError) as raised:
            unlock_home_keychain(keychain_home)

        assert str(raised.value) == (
            "the standing home is not private to this account: it cannot be examined (PermissionError); "
            "run `usagedash login` for it again"
        )

    def test_a_home_with_no_keychain_is_a_missing_login(self, keychain_home: Path) -> None:
        with pytest.raises(CredentialUnavailableError, match="usagedash login"):
            unlock_home_keychain(keychain_home)

    def test_a_security_failure_names_the_step_and_its_status_only(
        self, keychain_home: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(home_keychain, "SECURITY_BINARY", "/usr/bin/false")

        with pytest.raises(ConfigError, match=r"cannot create the keychain for .*: security exited 1$"):
            prepare_home_keychain(keychain_home)

    def test_a_keychain_that_will_not_unlock_is_a_failure_to_report_not_a_missing_login(
        self, keychain_home: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        prepare_home_keychain(keychain_home)
        monkeypatch.setattr(home_keychain, "SECURITY_BINARY", "/usr/bin/false")

        with pytest.raises(ConfigError, match="would not unlock") as raised:
            unlock_home_keychain(keychain_home)

        assert severity_of(type(raised.value).__name__) == "error"

    @pytest.mark.parametrize("failure", [OSError(2, "absent"), subprocess.TimeoutExpired("security", 10)])
    def test_security_that_cannot_run_or_finish_is_a_failure_to_report(
        self, keychain_home: Path, monkeypatch: pytest.MonkeyPatch, failure: Exception
    ) -> None:
        prepare_home_keychain(keychain_home)

        def fails(*_: object) -> subprocess.CompletedProcess[bytes]:
            raise failure

        monkeypatch.setattr(home_keychain, "_security", fails)

        with pytest.raises(ConfigError) as raised:
            unlock_home_keychain(keychain_home)

        assert str(raised.value) == f"cannot unlock this standing home's keychain: {type(failure).__name__}"
        assert severity_of(type(raised.value).__name__) == "error"

    def test_a_security_tool_that_cannot_run_is_reported_by_the_kind_of_failure(
        self, keychain_home: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        prepare_home_keychain(keychain_home)
        monkeypatch.setattr(home_keychain, "SECURITY_BINARY", str(keychain_home / "no-such-tool"))

        with pytest.raises(ConfigError, match=r"cannot unlock the keychain .*: FileNotFoundError$"):
            prepare_home_keychain(keychain_home)
        with pytest.raises(ConfigError, match=r"cannot unlock .*: FileNotFoundError$"):
            unlock_home_keychain(keychain_home)

    def test_a_refused_home_is_reported_as_an_error_and_a_signed_out_one_as_information(
        self, keychain_home: Path
    ) -> None:
        with pytest.raises(CredentialUnavailableError) as signed_out:
            unlock_home_keychain(keychain_home)
        prepare_home_keychain(keychain_home)
        keychain_home.chmod(0o755)
        try:
            with pytest.raises(ConfigError) as refused:
                unlock_home_keychain(keychain_home)
        finally:
            keychain_home.chmod(0o700)

        assert severity_of(type(signed_out.value).__name__) == "info"
        assert severity_of(type(refused.value).__name__) == "error"

    def test_a_keychain_path_that_cannot_be_examined_is_a_failure_when_reading(self, keychain_home: Path) -> None:
        library = keychain_home / "Library"
        library.mkdir(mode=0o700)
        (library / "Keychains").mkdir(mode=0o700)
        (library / "Keychains").chmod(0)
        try:
            with pytest.raises(ConfigError, match="PermissionError"):
                unlock_home_keychain(keychain_home)
        finally:
            (library / "Keychains").chmod(0o700)

    def test_a_link_at_the_keychain_path_is_refused_and_its_target_left_alone(
        self, keychain_home: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        target = tmp_path / "elsewhere"
        target.write_bytes(b"")
        target.chmod(0o644)
        keychain = keychain_path(keychain_home)
        keychain.parent.mkdir(parents=True, mode=0o700)
        keychain.symlink_to(target)
        calls: list[tuple[str, ...]] = []

        def record(_home: Path, *arguments: str) -> subprocess.CompletedProcess[bytes]:
            calls.append(arguments)
            return subprocess.CompletedProcess(args=[], returncode=0)

        monkeypatch.setattr(home_keychain, "_security", record)

        with pytest.raises(ConfigError, match="it is not a regular file; remove it and sign in again"):
            prepare_home_keychain(keychain_home)
        with pytest.raises(ConfigError, match="not a regular file"):
            unlock_home_keychain(keychain_home)

        assert calls == []
        assert target.stat().st_mode & 0o777 == 0o644

    def test_an_item_is_found_present_or_absent_without_reading_its_secret(self, keychain_home: Path) -> None:
        prepare_home_keychain(keychain_home)
        security_for(keychain_home, "add-generic-password", "-s", "gemini", "-a", "antigravity", "-w", "stored")

        assert holds_item(keychain_home, "gemini", "antigravity") is True
        assert holds_item(keychain_home, "gemini", "someone-else") is False

    def test_a_home_with_no_keychain_cannot_say_an_item_is_absent(self, keychain_home: Path) -> None:
        assert holds_item(keychain_home, "gemini", "antigravity") is None

    @pytest.mark.parametrize("security", ["/usr/bin/false", "/no/such/security"])
    def test_a_lookup_that_fails_for_another_reason_cannot_say_an_item_is_absent(
        self, keychain_home: Path, monkeypatch: pytest.MonkeyPatch, security: str
    ) -> None:
        prepare_home_keychain(keychain_home)
        monkeypatch.setattr(home_keychain, "SECURITY_BINARY", security)

        assert holds_item(keychain_home, "gemini", "antigravity") is None

    def test_a_lookup_that_does_not_finish_cannot_say_an_item_is_absent(
        self, keychain_home: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        prepare_home_keychain(keychain_home)

        def times_out(*_: object) -> subprocess.CompletedProcess[bytes]:
            raise subprocess.TimeoutExpired("security", 10)

        monkeypatch.setattr(home_keychain, "_security", times_out)

        assert holds_item(keychain_home, "gemini", "antigravity") is None

    def test_a_link_at_the_keychain_path_cannot_say_an_item_is_absent(
        self, keychain_home: Path, tmp_path: Path
    ) -> None:
        keychain = keychain_path(keychain_home)
        keychain.parent.mkdir(parents=True, mode=0o700)
        keychain.symlink_to(tmp_path / "elsewhere")

        assert holds_item(keychain_home, "gemini", "antigravity") is None

    def test_signing_in_again_unlocks_a_keychain_macos_locked_and_keeps_its_login(self, keychain_home: Path) -> None:
        prepare_home_keychain(keychain_home)
        keychain = str(keychain_path(keychain_home))
        security_for(keychain_home, "add-generic-password", "-s", "gemini", "-a", "antigravity", "-w", "stored")
        assert security_for(keychain_home, "lock-keychain", keychain).returncode == 0

        prepare_home_keychain(keychain_home)

        found = security_for(keychain_home, "find-generic-password", "-s", "gemini", "-a", "antigravity", "-w")
        assert found.stdout.strip() == "stored"

    def test_a_keychain_that_will_not_unlock_stops_the_sign_in_and_says_to_remove_it(self, keychain_home: Path) -> None:
        keychain = keychain_path(keychain_home)
        keychain.parent.mkdir(parents=True, mode=0o700)
        assert security_for(keychain_home, "create-keychain", "-p", "another-password", str(keychain)).returncode == 0
        assert security_for(keychain_home, "lock-keychain", str(keychain)).returncode == 0

        with pytest.raises(ConfigError, match=rf"cannot unlock the keychain .*; remove {keychain} and sign in again$"):
            prepare_home_keychain(keychain_home)

    def test_an_access_control_entry_on_the_keychain_file_is_removed(self, keychain_home: Path) -> None:
        prepare_home_keychain(keychain_home)
        keychain = keychain_path(keychain_home)
        subprocess.run(["/bin/chmod", "+a", "everyone allow read", str(keychain)], check=True)
        assert (
            "everyone allow read"
            in subprocess.run(["/bin/ls", "-le", str(keychain)], capture_output=True, text=True, check=True).stdout
        )

        prepare_home_keychain(keychain_home)

        listing = subprocess.run(["/bin/ls", "-le", str(keychain)], capture_output=True, text=True, check=True)
        assert "allow" not in listing.stdout
        assert keychain.stat().st_mode & 0o777 == 0o600

    def test_an_existing_keychain_is_made_owner_only_before_it_is_unlocked(
        self, keychain_home: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        prepare_home_keychain(keychain_home)
        steps: list[str] = []
        restrict = home_keychain._restrict_keychain_file
        configure = home_keychain._configure

        def recording_restrict(keychain: Path) -> None:
            steps.append("restrict")
            restrict(keychain)

        def recording_configure(home: Path, step: str, *arguments: str, remedy: str = "") -> None:
            steps.append(step)
            configure(home, step, *arguments, remedy=remedy)

        monkeypatch.setattr(home_keychain, "_restrict_keychain_file", recording_restrict)
        monkeypatch.setattr(home_keychain, "_configure", recording_configure)

        prepare_home_keychain(keychain_home)

        assert steps[:2] == ["restrict", "unlock the keychain"]

    def test_a_keychain_swapped_for_a_link_after_the_check_is_still_not_followed(
        self, keychain_home: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        prepare_home_keychain(keychain_home)
        keychain = keychain_path(keychain_home)
        real_open = os.open

        def open_as_if_now_a_link(path: str | os.PathLike[str], flags: int, mode: int = 0o777) -> int:
            if Path(path) == keychain and flags & os.O_NOFOLLOW:
                raise OSError(errno.ELOOP, "Too many levels of symbolic links")
            return real_open(path, flags, mode)

        monkeypatch.setattr(home_keychain.os, "open", open_as_if_now_a_link)

        with pytest.raises(ConfigError, match=rf"cannot use {keychain}: OSError$"):
            prepare_home_keychain(keychain_home)

    def test_a_keychain_file_that_cannot_be_made_owner_only_is_refused(
        self, keychain_home: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        prepare_home_keychain(keychain_home)
        real_fchmod = os.fchmod

        def refuse_files_only(descriptor: int, mode: int) -> None:
            if mode == 0o600:
                raise PermissionError
            real_fchmod(descriptor, mode)

        monkeypatch.setattr(home_keychain.os, "fchmod", refuse_files_only)

        with pytest.raises(ConfigError, match=rf"cannot use {keychain_path(keychain_home)}: PermissionError$"):
            prepare_home_keychain(keychain_home)


class TestConfiguration:
    def test_no_gemini_login_is_tracked_until_one_is_listed(self, tmp_path: Path) -> None:
        settings = load_settings(env={"USAGEDASH_DATA_DIR": str(tmp_path / "data")}, home=tmp_path)

        assert settings.gemini_sources == ()

    def test_a_listed_home_is_read_in_cli_mode(self, tmp_path: Path) -> None:
        data = tmp_path / "data"
        data.mkdir()
        (data / "config.toml").write_text(f'[[gemini]]\nhome = "{tmp_path / "gemini-work"}"\n')

        settings = load_settings(env={"USAGEDASH_DATA_DIR": str(data)}, home=tmp_path)

        assert [(source.home, source.mode) for source in settings.gemini_sources] == [
            (tmp_path / "gemini-work", SourceMode.CLI)
        ]

    @pytest.mark.parametrize(
        ("table", "message"),
        [
            ('[[gemini]]\nhome = "/x"\nmode = "direct"\n', 'supports only mode = "cli"'),
            ('[[gemini]]\nmode = "cli"\n', "requires home"),
            ('[[gemini]]\nhome = "/x"\n[[gemini]]\nhome = "/x"\n', "more than once"),
        ],
    )
    def test_a_listing_that_cannot_be_read_is_refused(self, tmp_path: Path, table: str, message: str) -> None:
        data = tmp_path / "data"
        data.mkdir()
        (data / "config.toml").write_text(table)

        with pytest.raises(ConfigError, match=message):
            load_settings(env={"USAGEDASH_DATA_DIR": str(data)}, home=tmp_path)

    def test_the_cli_is_found_where_its_installer_puts_it(self, tmp_path: Path) -> None:
        installed = tmp_path / ".local" / "bin" / "agy"
        installed.parent.mkdir(parents=True)
        installed.touch()

        settings = load_settings(env={"USAGEDASH_DATA_DIR": str(tmp_path / "data"), "PATH": ""}, home=tmp_path)

        assert settings.binaries.gemini == str(installed)

    def test_the_cli_is_looked_up_on_path_by_its_command_and_not_by_the_providers_name(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        bindir = tmp_path / "bin"
        bindir.mkdir()
        for name in ("agy", "gemini"):
            (bindir / name).write_text("#!/bin/sh\n")
            (bindir / name).chmod(0o755)
        monkeypatch.setenv("PATH", str(bindir))

        settings = load_settings(env={"USAGEDASH_DATA_DIR": str(tmp_path / "data")}, home=tmp_path)

        assert settings.binaries.gemini == str(bindir / "agy")

    def test_a_cli_pinned_as_missing_stays_a_path_lookup_of_its_command(self, tmp_path: Path) -> None:
        installed = tmp_path / ".local" / "bin" / "agy"
        installed.parent.mkdir(parents=True)
        installed.touch()

        settings = load_settings(
            env={"USAGEDASH_DATA_DIR": str(tmp_path / "data"), "USAGEDASH_GEMINI_BINARY": "agy"}, home=tmp_path
        )

        assert settings.binaries.gemini == "agy"

    def test_a_cli_found_nowhere_is_its_command_and_its_pin_loads_again(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """agent install pins a missing CLI as its command; ``gemini`` there would stop the agent loading."""
        empty = tmp_path / "empty"
        empty.mkdir()
        monkeypatch.setenv("PATH", str(empty))
        data = {"USAGEDASH_DATA_DIR": str(tmp_path / "data")}

        settings = load_settings(env=data, home=tmp_path)
        pinned = cli._pinned_executables({"gemini": settings.binaries.gemini})
        reloaded = load_settings(env=data | pinned, home=tmp_path)

        assert settings.binaries.gemini == "agy"
        assert pinned == {"USAGEDASH_GEMINI_BINARY": "agy"}
        assert reloaded.binaries.gemini == "agy"

    def test_each_listed_home_is_one_source_with_a_gemini_token_scan(self, tmp_path: Path) -> None:
        data = tmp_path / "data"
        data.mkdir()
        (data / "config.toml").write_text(f'[[gemini]]\nhome = "{tmp_path}"\n')
        settings = load_settings(env={"USAGEDASH_DATA_DIR": str(data)}, home=tmp_path)

        with httpx2.Client() as client:
            bundles = [
                bundle for bundle in build_bundles(settings, client) if bundle.source.provider is Provider.GEMINI
            ]

        assert [(bundle.source.source_id, bundle.position) for bundle in bundles] == [
            (f"gemini:{tmp_path.resolve()}", 1)
        ]
        assert bundles[0].scanner is not None
        assert bundles[0].scanner.provider is Provider.GEMINI


class TestSigningIn:
    @pytest.fixture
    def settings(self, tmp_path: Path) -> Settings:
        return load_settings(env={"USAGEDASH_DATA_DIR": str(tmp_path / "data")}, home=tmp_path)

    def test_signing_in_prepares_the_keychain_then_runs_the_cli_in_the_home_as_its_home(
        self, settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        record = tmp_path / "record"
        bindir = tmp_path / "bin"
        bindir.mkdir()
        agy = bindir / "agy"
        agy.write_text(
            f'#!/bin/sh\nprintf \'%s\\n%s\\n%s\\n%s\\n\' "$HOME" "$PWD" "$#" "${{GEMINI_API_KEY-unset}}"'
            f" > '{record}'\n"
        )
        agy.chmod(0o755)
        monkeypatch.setenv("PATH", str(bindir))
        monkeypatch.setenv("GEMINI_API_KEY", "must-not-reach-the-cli")
        settings = load_settings(env={"USAGEDASH_DATA_DIR": str(settings.data_dir)}, home=tmp_path)
        home = standing.standing_home(settings, Provider.GEMINI, "work")
        standing.prepare_home(settings, home)
        prepared: list[tuple[Path, bool]] = []
        monkeypatch.setattr(standing, "prepare_home_keychain", lambda home: prepared.append((home, record.exists())))
        monkeypatch.setattr(standing, "holds_item", lambda *_: True)

        assert standing.run_login(settings, Provider.GEMINI, home) == 0

        assert prepared == [(home, False)]
        assert record.read_text().splitlines() == [str(home), str(home.resolve()), "0", "unset"]

    def test_a_login_whose_pinned_cli_is_gone_starts_agy_from_the_checked_path(
        self, settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        record = tmp_path / "record"
        bindir = tmp_path / "bin"
        bindir.mkdir()
        agy = bindir / "agy"
        agy.write_text(f"#!/bin/sh\nprintf 'ran' > '{record}'\n")
        agy.chmod(0o755)
        monkeypatch.setenv("PATH", str(bindir))
        pinned = tmp_path / "downloads" / "agy-1.4.10-darwin-arm64"
        settings = load_settings(
            env={"USAGEDASH_DATA_DIR": str(settings.data_dir), "USAGEDASH_GEMINI_BINARY": str(pinned)}, home=tmp_path
        )
        home = standing.standing_home(settings, Provider.GEMINI, "work")
        standing.prepare_home(settings, home)
        monkeypatch.setattr(standing, "prepare_home_keychain", lambda _home: None)
        monkeypatch.setattr(standing, "holds_item", lambda *_: True)

        assert standing.run_login(settings, Provider.GEMINI, home) == 0

        assert record.read_text() == "ran"

    @pytest.fixture
    def quitting_agy(
        self, settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> Iterator[tuple[Settings, Path]]:
        """Settings whose agy is a fake that exits 0 storing nothing, and a prepared home for it.

        The settings are loaded again after PATH names the fake, so the real agy is never the one found.
        """
        bindir = tmp_path / "bin"
        bindir.mkdir()
        agy = bindir / "agy"
        agy.write_text("#!/bin/sh\nexit 0\n")
        agy.chmod(0o755)
        monkeypatch.setenv("PATH", str(bindir))
        settings = load_settings(env={"USAGEDASH_DATA_DIR": str(settings.data_dir)}, home=tmp_path)
        assert settings.binaries.gemini == str(agy)
        home = standing.standing_home(settings, Provider.GEMINI, "work")
        standing.prepare_home(settings, home)
        monkeypatch.setattr(standing, "prepare_home_keychain", lambda _home: None)
        yield settings, home

    @pytest.mark.parametrize(
        ("stored", "message"),
        [
            (False, r"^agy ended without storing a Gemini login in this home; run the command again and finish "),
            (None, r"^could not tell whether agy stored a Gemini login in this home: the keychain lookup failed; "),
        ],
        ids=["absent", "cannot-tell"],
    )
    def test_a_session_that_did_not_store_a_login_is_no_sign_in_and_says_why(
        self, quitting_agy: tuple[Settings, Path], monkeypatch: pytest.MonkeyPatch, stored: bool | None, message: str
    ) -> None:
        settings, home = quitting_agy
        asked: list[tuple[Path, str, str]] = []

        def holds(asked_home: Path, service: str, account: str) -> bool | None:
            asked.append((asked_home, service, account))
            return stored

        monkeypatch.setattr(standing, "holds_item", holds)

        with pytest.raises(ConfigError, match=message):
            standing.run_login(settings, Provider.GEMINI, home)

        assert asked == [(home, "gemini", "antigravity")]

    def test_a_session_that_stored_a_login_is_a_sign_in(
        self, quitting_agy: tuple[Settings, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        settings, home = quitting_agy
        monkeypatch.setattr(standing, "holds_item", lambda *_: True)

        assert standing.run_login(settings, Provider.GEMINI, home) == 0

    def test_a_session_that_failed_returns_its_status_without_looking_for_a_login(
        self, quitting_agy: tuple[Settings, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        settings, home = quitting_agy
        asked: list[object] = []
        monkeypatch.setattr(standing, "holds_item", lambda *arguments: asked.append(arguments))
        Path(settings.binaries.gemini).write_text("#!/bin/sh\nexit 2\n")

        assert standing.run_login(settings, Provider.GEMINI, home) == 2
        assert asked == []

    def test_the_login_command_is_the_cli_with_no_arguments(self, settings: Settings) -> None:
        assert standing.login_command(settings, Provider.GEMINI) == [settings.binaries.gemini]

    def test_the_cli_log_link_into_its_own_log_directory_does_not_stop_a_new_sign_in(self, settings: Settings) -> None:
        home = standing.standing_home(settings, Provider.GEMINI, "work")
        standing.prepare_home(settings, home)
        logs = home / ".gemini" / "antigravity-cli" / "log"
        logs.mkdir(parents=True)
        (logs / "cli-20261029_163218.log").write_text("")
        (logs.parent / "cli.log").symlink_to(Path("log") / "cli-20261029_163218.log")

        standing.prepare_home(settings, home)

    def test_a_cli_log_link_that_leaves_its_log_directory_is_refused(self, settings: Settings, tmp_path: Path) -> None:
        home = standing.standing_home(settings, Provider.GEMINI, "work")
        standing.prepare_home(settings, home)
        cli_directory = home / ".gemini" / "antigravity-cli"
        cli_directory.mkdir(parents=True)
        (cli_directory / "settings.json").write_text("{}")
        (cli_directory / "cli.log").symlink_to(cli_directory / "settings.json")

        with pytest.raises(ConfigError, match="leaves its log directory"):
            standing.prepare_home(settings, home)

    def test_a_listed_home_is_found_as_already_registered(self, settings: Settings) -> None:
        home = standing.standing_home(settings, Provider.GEMINI, "work")
        standing.prepare_home(settings, home)
        settings.config_path.write_text(f'[[gemini]]\nhome = "{home}"\n')
        loaded = load_settings(env={"USAGEDASH_DATA_DIR": str(settings.data_dir)}, home=settings.data_dir.parent)

        assert standing.is_registered(loaded, Provider.GEMINI, home) is True
