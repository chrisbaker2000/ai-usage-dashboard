"""A stand-in for a vendor CLI's headless protocol mode, driven by environment variables.

``FAKE_PROTOCOL`` selects the dialect (``claude``, ``codex``, ``grok``, ``gemini``). The ``gemini`` dialect
is agy's one-shot print mode: it reads its input to the end, prints one answer, and only then writes the
sign-in record to the ``--log-file`` it was given, as the real CLI writes its log when it exits.
``FAKE_SCENARIO`` selects the behavior. ``FAKE_RECORD`` names a file where every received message and the
relevant environment are appended, so a test can assert what the dashboard actually sent.
``FAKE_WORKSPACE`` is the ChatGPT workspace id the Codex dialect reports as logged in, sent exactly as given,
blank values included. ``FAKE_WORKSPACE_ABSENT`` makes it report no workspace id at all. In the
``usage_answer_from_env`` scenario the Claude dialect answers ``get_usage`` with the JSON object in
``FAKE_USAGE_ANSWER``.
"""

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

PROTOCOL = os.environ.get("FAKE_PROTOCOL", "")
SCENARIO = os.environ.get("FAKE_SCENARIO", "ok")
RECORD = os.environ.get("FAKE_RECORD")
WORKSPACE = None if os.environ.get("FAKE_WORKSPACE_ABSENT") else os.environ.get("FAKE_WORKSPACE", "workspace-b")

CLAUDE_RATE_LIMITS = {
    "five_hour": {"utilization": 6, "resets_at": "2026-10-03T18:20:00+00:00"},
    "limits": [
        {"kind": "session", "percent": 6, "resets_at": "2026-10-03T18:20:00+00:00", "scope": None},
        {"kind": "weekly_all", "percent": 54, "resets_at": "2026-10-06T15:00:00+00:00", "scope": None},
    ],
}
CODEX_SNAPSHOT = {
    "limitId": "codex",
    "limitName": None,
    "primary": {"usedPercent": 40, "windowDurationMins": 10080, "resetsAt": 1791580444},
    "secondary": {"usedPercent": 15, "windowDurationMins": 300, "resetsAt": 1791060000},
    "credits": {"hasCredits": True, "unlimited": False, "balance": "500.5"},
    "planType": "team",
    "rateLimitReachedType": None,
}
GROK_CONFIG = {
    "creditUsagePercent": 31.0,
    "currentPeriod": {
        "type": "USAGE_PERIOD_TYPE_WEEKLY",
        "start": "2026-09-27T16:00:00+00:00",
        "end": "2026-10-04T16:00:00+00:00",
    },
    "onDemandCap": {"val": 0},
    "onDemandUsed": {"val": 0},
    "prepaidBalance": {"val": 0},
}
# The answer for an account that has used nothing this period, in the shape seen live on 2026-10-03.
GROK_RESULT_WITH_NOTHING_USED = {
    "config": {
        "currentPeriod": {
            "type": "USAGE_PERIOD_TYPE_WEEKLY",
            "start": "2026-10-01T14:49:41.842876+00:00",
            "end": "2026-10-08T14:49:41.842876+00:00",
        },
        "onDemandCap": {"val": 0},
        "onDemandUsed": {"val": 0},
        "prepaidBalance": {"val": 11970},
        "isUnifiedBillingUser": True,
        "billingPeriodStart": "2026-10-01T14:49:41.842876+00:00",
        "billingPeriodEnd": "2026-10-08T14:49:41.842876+00:00",
    },
    "subscription_tier": "SuperGrok Heavy",
}


GEMINI_USAGE = {
    "description": "Within each group, models share a weekly limit and a 5-hour limit.",
    "groups": [
        {
            "name": "Gemini Models",
            "description": "Models within this group: Gemini Flash, Gemini Pro",
            "buckets": [
                {
                    "id": "gemini-weekly",
                    "name": "Weekly Limit Remaining",
                    "window": "weekly",
                    "remaining_fraction": 0.75,
                    "reset_time": "2026-11-05T19:41:42Z",
                },
                {
                    "id": "gemini-5h",
                    "name": "Five Hour Limit Remaining",
                    "window": "5h",
                    "remaining_fraction": 0.5,
                    "reset_time": "2026-10-30T00:41:42Z",
                },
            ],
        },
        {
            "name": "Claude and GPT models",
            "buckets": [
                {
                    "id": "3p-weekly",
                    "name": "Weekly Limit Remaining",
                    "window": "weekly",
                    "remaining_fraction": 1,
                    "reset_time": "2026-11-05T20:16:36Z",
                },
            ],
        },
    ],
}
GEMINI_NO_TOKENS = {"input_tokens": 0, "output_tokens": 0, "thinking_tokens": 0, "cache_read_tokens": 0}


def gemini_answer() -> dict:
    if SCENARIO == "signed_out":
        return {"conversation_id": "", "status": "ERROR", "error": "authentication failed or timed out"}
    if SCENARIO == "failed":
        return {"conversation_id": "", "status": "ERROR", "error": "quota service unavailable for user-a@x.test"}
    answer_from_env = os.environ.get("FAKE_GEMINI_ANSWER")
    data = GEMINI_USAGE if answer_from_env is None else json.loads(answer_from_env)
    return {
        "conversation_id": "",
        "status": "SUCCESS",
        "num_turns": 0,
        "usage": GEMINI_NO_TOKENS,
        "command": {"name": "usage", "data": data},
    }


def gemini_sign_in_log() -> str:
    if SCENARIO in ("signed_out", "no_sign_in_logged"):
        return "I1029 16:33:28.908302 1 auth.go:157] ChainedAuth: nothing\n"
    emails = [os.environ.get("FAKE_GEMINI_EMAIL", "persona.a@example.test")]
    if SCENARIO == "two_accounts":
        emails.append("persona.b@example.test")
    return "".join(
        f"I1029 16:33:28.908319 1 server_oauth.go:224] applyAuthResult: email={email}, authMethod=consumer, "
        "quotaProject=\n"
        for email in emails
    )


def run_gemini() -> None:
    arguments = sys.argv[1:]
    log_file = arguments[arguments.index("--log-file") + 1]
    record({"stdin": sys.stdin.read(), "cwd": os.getcwd()})
    sys.stdout.write(json.dumps(gemini_answer()) + "\n")
    sys.stdout.flush()
    if SCENARIO == "never_exits":
        time.sleep(30)
    if SCENARIO == "closes_output_and_lingers":
        os.close(sys.stdout.fileno())
        time.sleep(30)
    if SCENARIO == "chatty_after_answer":
        sys.stdout.write("x" * (256 * 1024) + "\n")
        sys.stdout.flush()
    time.sleep(float(os.environ.get("FAKE_GEMINI_EXIT_DELAY", "0.2")))
    if SCENARIO == "log_removed":
        os.unlink(log_file)
        return
    if SCENARIO == "log_replaced_by_link":
        os.unlink(log_file)
        os.symlink(os.environ["FAKE_GEMINI_LINK_TARGET"], log_file)
        return
    with open(log_file, "a", encoding="utf-8") as handle:
        handle.write(gemini_sign_in_log())
    if SCENARIO == "leaves_a_process_holding_its_output":
        subprocess.Popen(["/bin/sleep", "30"], start_new_session=True)
    sys.exit(int(os.environ.get("FAKE_GEMINI_EXIT_STATUS", "0")))


def stamped_with_this_process(logged: str) -> str:
    """Give each JSON record that names no process this one's id, as the real CLI writes on its own records."""
    lines = []
    for line in logged.splitlines(keepends=True):
        try:
            record = json.loads(line)
        except ValueError:
            lines.append(line)
            continue
        if isinstance(record, dict) and "pid" not in record:
            record["pid"] = os.getpid()
            line = json.dumps(record) + ("\n" if line.endswith("\n") else "")
        lines.append(line)
    return "".join(lines)


def record(entry: dict) -> None:
    if RECORD:
        with open(RECORD, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry) + "\n")


def reply(message: dict) -> None:
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def change_the_login() -> None:
    """Replace or remove a file while a request is being answered, as a login changing mid-read does."""
    target = os.environ.get("FAKE_CHANGE_FILE")
    if target is None:
        return
    content = os.environ.get("FAKE_CHANGE_CONTENT")
    if content is None:
        Path(target).unlink()
    else:
        Path(target).write_text(content)


def handle_claude(message: dict) -> None:
    request = message.get("request", {})
    request_id = message.get("request_id")
    subtype = request.get("subtype")

    def respond(body: dict | None, outcome: str = "success", error: str | None = None) -> None:
        reply(
            {
                "type": "control_response",
                "response": {"subtype": outcome, "request_id": request_id, "response": body, "error": error},
            }
        )

    if subtype == "initialize":
        reply({"type": "system", "subtype": "hook_started"})
        respond({"account": {"organization": "Synthetic Org", "subscriptionType": "Claude Max"}})
    elif subtype == "get_usage":
        change_the_login()
        if SCENARIO == "usage_rejected":
            respond(None, outcome="error", error="not signed in")
        elif SCENARIO == "usage_without_body":
            respond(None)
        elif SCENARIO == "no_limits":
            respond({"subscription_type": None, "rate_limits_available": False, "rate_limits": None})
        elif SCENARIO == "usage_answer_from_env":
            respond(json.loads(os.environ["FAKE_USAGE_ANSWER"]))
        else:
            respond({"subscription_type": "max", "rate_limits_available": True, "rate_limits": CLAUDE_RATE_LIMITS})


def handle_codex(message: dict, state: dict) -> None:
    method = message.get("method")
    request_id = message.get("id")
    if request_id is None:
        return
    if method == "initialize":
        reply({"id": request_id, "result": {"codexHome": os.environ.get("CODEX_HOME")}})
    elif method == "account/read":
        reply({"method": "account/updated", "params": {}})
        if SCENARIO == "logged_out":
            reply({"id": request_id, "result": {"account": None, "requiresOpenaiAuth": True}})
            return
        refreshing = bool(message.get("params", {}).get("refreshToken"))
        if SCENARIO == "reshaped_account" or (SCENARIO == "reshaped_account_on_refresh" and refreshing):
            reply({"id": request_id, "result": {"account": {"type": 5}}})
            return
        if SCENARIO == "account_without_result":
            reply({"id": request_id, "result": None})
            return
        if SCENARIO == "account_error":
            reply({"id": request_id, "error": {"code": -32000, "message": "account service unavailable"}})
            return
        if refreshing:
            state["refreshed"] = True
        reply(
            {
                "id": request_id,
                "result": {
                    "account": {"type": "chatgpt", "email": "user-b@example.test", "planType": "team"},
                    "workspaceRouting": None if WORKSPACE is None else {"chatgptAccountId": WORKSPACE},
                },
            }
        )
    elif method == "account/rateLimits/read":
        if SCENARIO in ("stale_token", "reshaped_account_on_refresh") and not state.get("refreshed"):
            reply({"id": request_id, "error": {"code": -32000, "message": "token expired"}})
            return
        if SCENARIO == "always_failing":
            reply({"id": request_id, "error": {"code": -32000, "message": "backend unavailable"}})
            return
        snapshot = dict(CODEX_SNAPSHOT)
        if SCENARIO == "limit_reached":
            snapshot["rateLimitReachedType"] = "rate_limit_reached"
        reply(
            {
                "id": request_id,
                "result": {
                    "accountId": WORKSPACE,
                    "rateLimits": snapshot,
                    "rateLimitsByLimitId": {"codex": snapshot},
                },
            }
        )


def handle_grok(message: dict) -> None:
    method = message.get("method")
    request_id = message.get("id")
    if method == "initialize":
        reply({"jsonrpc": "2.0", "id": request_id, "result": {"protocolVersion": 1}})
        reply({"jsonrpc": "2.0", "method": "_x.ai/models/update", "params": {}})
    elif method == "_x.ai/billing":
        change_the_login()
        logged = os.environ.get("FAKE_GROK_LOG")
        if logged is not None:
            log = Path(os.environ["GROK_HOME"]) / "logs" / "unified.jsonl"
            log.parent.mkdir(parents=True, exist_ok=True)
            with log.open("ab") as handle:
                handle.write(stamped_with_this_process(logged).encode())
        if SCENARIO == "billing_error":
            error = json.loads(os.environ.get("FAKE_BILLING_ERROR", "null"))
            reply(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "error": error or {"code": -32603, "message": "billing unavailable"},
                }
            )
        elif SCENARIO == "error_without_message":
            reply({"jsonrpc": "2.0", "id": request_id, "error": "nope"})
        elif SCENARIO == "null_result":
            reply({"jsonrpc": "2.0", "id": request_id, "result": None})
        elif SCENARIO == "reshaped":
            reply({"jsonrpc": "2.0", "id": request_id, "result": {"config": {"unexpected": True}}})
        elif SCENARIO == "nothing_used":
            reply({"jsonrpc": "2.0", "id": request_id, "result": GROK_RESULT_WITH_NOTHING_USED})
        else:
            reply({"jsonrpc": "2.0", "id": request_id, "result": {"config": GROK_CONFIG}})


def _usage_report() -> dict:
    """The shape ``grok usage --json`` prints for a plan window (grok 2.0)."""
    return {
        "status": "ok",
        "plan": "Ultra",
        "period": "weekly",
        "usedPercent": 31,
        "resetsAt": "2026-12-08T12:52:42Z",
        "payAsYouGo": {"mode": "unlimited", "usedCents": 0},
        "partialFailure": None,
    }


def _whoami_user_id() -> int:
    """The Cursor user id ``grok whoami`` reports. ``whoami_switches`` changes it on the second call."""
    if SCENARIO != "whoami_switches":
        return int(os.environ.get("FAKE_GROK_USER_ID", "4242"))
    counter = Path(str(RECORD) + ".whoami-count")
    count = int(counter.read_text()) if counter.exists() else 0
    counter.write_text(str(count + 1))
    return 4242 if count == 0 else 4343


def run_grok_whoami() -> None:
    """Answer ``grok whoami --format json`` and exit. The body carries no token."""
    if SCENARIO == "not_logged_in":
        sys.stderr.write("Not logged in: synthetic-secret\n")
        raise SystemExit(1)
    if SCENARIO == "whoami_not_json":
        sys.stdout.write("not-json synthetic-secret\n")
        return
    if SCENARIO == "whoami_unauthenticated":
        sys.stdout.write(json.dumps({"status": "unauthenticated", "note": "synthetic-secret"}) + "\n")
        return
    if SCENARIO == "whoami_no_user":
        sys.stdout.write(json.dumps({"status": "authenticated"}) + "\n")
        return
    if SCENARIO == "whoami_bool_id":
        sys.stdout.write(json.dumps({"status": "authenticated", "userInfo": {"userId": True}}) + "\n")
        return
    body = {
        "status": "authenticated",
        "isAuthenticated": True,
        "hasAccessToken": True,
        "accessToken": "synthetic-whoami-secret",
        "userInfo": {
            "email": os.environ.get("FAKE_GROK_EMAIL", "signed-in@example.test"),
            "userId": _whoami_user_id(),
            "createdAt": "2026-09-20T16:12:07.900Z",
        },
    }
    sys.stdout.write(json.dumps(body) + "\n")


def run_grok_usage() -> None:
    """Answer ``grok usage --json`` and exit. The agent protocol is not spoken on this path."""
    change_the_login()
    if SCENARIO == "silent":
        time.sleep(30)
        return
    if SCENARIO == "not_signed_in":
        sys.stderr.write("Error: Not signed in. To authenticate without a browser, run: grok login --device-code\n")
        raise SystemExit(1)
    if SCENARIO == "not_signed_in_late":
        sys.stderr.buffer.write(b"x" * 8192 + b"Not signed in late-secret\n")
        raise SystemExit(1)
    if SCENARIO == "overflow":
        report = json.dumps(_usage_report()).encode()
        sys.stdout.buffer.write(report + b" " * (64 * 1024 - len(report)) + b"overflow-secret")
        sys.stdout.flush()
        return
    if SCENARIO == "held_pipes":
        held = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            stdin=subprocess.DEVNULL,
            stdout=sys.stdout,
            stderr=sys.stderr,
            start_new_session=True,
        )
        record({"held_pid": held.pid})
        sys.stdout.write(json.dumps(_usage_report()) + "\n")
        sys.stdout.flush()
        return
    if SCENARIO == "billing_error":
        sys.stderr.write(os.environ.get("FAKE_BILLING_ERROR", "usage failed") + "\n")
        raise SystemExit(1)
    if SCENARIO == "not_json":
        sys.stdout.write("not-json synthetic-secret\n")
        return
    body = _usage_report()
    if SCENARIO == "reshaped":
        body.pop("usedPercent", None)
        body["note"] = "synthetic-secret"
    elif SCENARIO == "nothing_used":
        body["usedPercent"] = 0
    elif SCENARIO == "no_plan":
        body.pop("plan", None)
    elif SCENARIO == "managed":
        body = {"status": "managedByTeam"}
    sys.stderr.write("grok ERROR export failed\nNot signed in is not an error when the command succeeds\n")
    sys.stdout.write(json.dumps(body) + "\n")


def main() -> None:
    record(
        {
            "argv": sys.argv[1:],
            "env": {
                k: v
                for k, v in os.environ.items()
                if k.startswith(
                    (
                        "CLAUDE",
                        "ANTHROPIC",
                        "CODEX_",
                        "OPENAI_",
                        "GROK_",
                        "XAI_",
                        "AGY_",
                        "ANTIGRAVITY_",
                        "GEMINI_",
                        "GOOGLE_",
                        "JETSKI_",
                    )
                )
            },
            "user": os.environ.get("USER"),
            "home": os.environ.get("HOME"),
        }
    )
    if PROTOCOL == "gemini":
        run_gemini()
        return
    if PROTOCOL == "grok" and len(sys.argv) > 1 and sys.argv[1] == "whoami":
        run_grok_whoami()
        return
    if PROTOCOL == "grok" and len(sys.argv) > 1 and sys.argv[1] == "usage":
        run_grok_usage()
        return
    if SCENARIO == "exit_immediately":
        return
    if SCENARIO == "silent":
        time.sleep(30)
        return
    if SCENARIO == "endless_line":
        chunk = "x" * 65536
        while True:
            sys.stdout.write(chunk)
            sys.stdout.flush()
    if SCENARIO == "ignores_termination":
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        sys.stdout.write('{"ready": true}\n')
        sys.stdout.flush()
        time.sleep(30)
        return
    sys.stdout.write('startup banner that is not JSON\n\n   \n[1, 2]\n"text"\n')
    sys.stdout.flush()
    state: dict = {}
    for line in sys.stdin:
        if not line.strip():
            continue
        message = json.loads(line)
        record({"received": message})
        if PROTOCOL == "claude":
            handle_claude(message)
        elif PROTOCOL == "codex":
            handle_codex(message, state)
        elif PROTOCOL == "grok":
            handle_grok(message)


main()
