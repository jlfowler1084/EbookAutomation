"""EB-492: tools/verify_stripe_e2e.ps1 runs, and its verdict is true.

The script never ran: a backtick before a closing quote left a string open. Behind that, it started ``stripe listen``
with ``--print-secret`` (print the secret and exit), looked for delivery lines in a form the CLI does not print, and
ended with "What this verified" whatever had happened.

The real script runs here in a real pwsh, against a small local web app and a stand-in ``stripe`` first on PATH. The
stand-in prints what Stripe CLI 1.40.9 prints (pkg/cmd/listen.go, pkg/cmd/trigger.go), on the same streams. Nothing
reaches Stripe.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "tools" / "verify_stripe_e2e.ps1"
SECRET = "whsec_standin0123456789abcdef"
CLAIM = "What this verified"

needs_pwsh = pytest.mark.skipif(shutil.which("pwsh") is None, reason="needs pwsh")
needs_windows = pytest.mark.skipif(os.name != "nt", reason="the stand-in stripe is a .cmd file")

STAND_IN = r'''
import json, os, sys, time, urllib.error, urllib.request
from pathlib import Path

state, mode, secret = Path(os.environ["STANDIN_DIR"]), os.environ["STANDIN_MODE"], os.environ["STANDIN_SECRET"]
args = sys.argv[1:]
with (state / "calls.jsonl").open("a", encoding="utf-8") as log:
    log.write(json.dumps(args) + "\n")


def say(text, stream=sys.stdout):
    print(text, file=stream, flush=True)


def listen():
    if "--print-secret" in args:
        say(secret)
        return 0
    if mode == "listener-stops":
        say(f"Authorization failed for {secret}", sys.stderr)
        return 1
    (state / "listener.pid").write_text(str(os.getpid()))
    say("Getting ready...", sys.stderr)
    say(f"Ready! You are using Stripe API Version [2026-04-22.dahlia]. Your webhook signing secret is {secret} "
        "(^C to quit)", sys.stderr)
    url = args[args.index("--forward-to") + 1]
    wanted = args[args.index("--events") + 1].split(",") if "--events" in args else None
    end = time.time() + 60
    while time.time() < end and not (state / "triggered").exists():
        time.sleep(0.05)
    for number, kind in enumerate(["product.created", "checkout.session.completed"]):
        if mode == "no-event" or (wanted and kind not in wanted):
            continue
        say(f"2026-12-23 12:00:00   --> {kind} [evt_{number}]")
        request = urllib.request.Request(url, json.dumps({"type": kind}).encode(), method="POST")
        try:
            code = urllib.request.urlopen(request, timeout=10).status
        except urllib.error.HTTPError as error:
            code = error.code
        say(f"2026-12-23 12:00:00  <--  [{code}] POST {url} [evt_{number}]")
    while time.time() < end:
        time.sleep(0.05)
    return 0


def main():
    if args == ["--version"]:
        say("stripe version 1.40.9")
    elif args[:2] == ["config", "--list"]:
        if mode != "logged-out":
            say("[default]\ntest_mode_api_key = 'stand-in'")
    elif args[0] == "listen":
        return listen()
    elif args[0] == "trigger":
        if mode == "trigger-fails":
            say("Trigger failed: stand-in", sys.stderr)
            return 1
        (state / "triggered").touch()
        say("Trigger succeeded! Check dashboard for event details.")
    return 0


sys.exit(main())
'''


@pytest.fixture
def app():
    """A web app with /health, whose /stripe/webhook answers by event type."""
    answers = {"product.created": 200, "checkout.session.completed": 200}

    class Handler(BaseHTTPRequestHandler):
        def _send(self, code):
            self.send_response(code)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self):
            self._send(200 if self.path == "/health" else 404)

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self._send(answers[body["type"]] if self.path == "/stripe/webhook" else 404)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield SimpleNamespace(url=f"http://127.0.0.1:{server.server_port}", answers=answers)
    server.shutdown()
    server.server_close()


@pytest.fixture
def verify(tmp_path, app, monkeypatch):
    """Run the script with the stand-in stripe; return its exit code, output, stripe calls and what it left behind."""
    monkeypatch.delenv("STRIPE_API_KEY", raising=False)
    (tmp_path / "bin").mkdir()
    (tmp_path / "temp").mkdir()
    (tmp_path / "bin" / "stand_in.py").write_text(STAND_IN, encoding="utf-8")
    (tmp_path / "bin" / "stripe.cmd").write_text(
        f'@"{sys.executable}" "%~dp0stand_in.py" %*\n', encoding="utf-8")

    def run(mode="ok", *args):
        env = {**os.environ, "PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}",
               "TEMP": str(tmp_path / "temp"), "TMP": str(tmp_path / "temp"),
               "STANDIN_DIR": str(tmp_path), "STANDIN_MODE": mode, "STANDIN_SECRET": SECRET}
        done = subprocess.run(["pwsh", "-NoProfile", "-File", str(SCRIPT), "-AppUrl", app.url, *args],
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90, env=env)
        log = tmp_path / "calls.jsonl"
        calls = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []
        pid = tmp_path / "listener.pid"
        return SimpleNamespace(code=done.returncode, out=done.stdout + done.stderr, calls=calls,
                               started=[c[0] for c in calls],
                               listener=pid.read_text() if pid.exists() else None,
                               leftovers=[p.name for p in (tmp_path / "temp").iterdir()])

    return run


def _running(pid: str) -> bool:
    listing = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
    return pid in listing.split()


def _assert_cleaned_up(result):
    assert result.leftovers == []
    assert result.listener is None or not _running(result.listener), "stripe listen is still running"


@needs_pwsh
def test_every_tracked_powershell_file_parses():
    listed = subprocess.run(["git", "ls-files", "-z", "--", "*.ps1", "*.psm1", "*.psd1"], cwd=ROOT,
                            capture_output=True, text=True, encoding="utf-8", check=True).stdout
    files = [str(ROOT / name) for name in listed.split("\0") if name]
    assert len(files) > 20, "git listed hardly any PowerShell files, so this test checks nothing"
    parse = ("$input | ForEach-Object { $e = $null; "
             "[void][System.Management.Automation.Language.Parser]::ParseFile($_, [ref]$null, [ref]$e); "
             "if ($e) { '{0}:{1} {2}' -f $_, $e[0].Extent.StartLineNumber, $e[0].Message } }")
    done = subprocess.run(["pwsh", "-NoProfile", "-Command", parse], input="\n".join(files), capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=120)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == ""


@needs_pwsh
@needs_windows
class TestVerdict:
    def test_a_200_for_the_checkout_event_is_a_success(self, verify, app):
        result = verify("ok", "-Pack", "standard")
        assert result.code == 0, result.out
        assert CLAIM in result.out and "-> 200" in result.out
        trigger = next(c for c in result.calls if c[0] == "trigger")
        assert trigger == ["trigger", "checkout.session.completed", "--override",
                           "checkout_session:metadata.pack=standard"]
        listen = next(c for c in result.calls if c[0] == "listen")
        assert listen[listen.index("--forward-to") + 1] == f"{app.url}/stripe/webhook"
        _assert_cleaned_up(result)

    def test_an_error_from_the_app_is_a_failure_though_other_events_got_a_200(self, verify, app):
        app.answers["checkout.session.completed"] = 400
        result = verify("ok")
        assert result.code == 1, result.out
        assert "HTTP 400" in result.out and CLAIM not in result.out
        _assert_cleaned_up(result)

    def test_no_event_is_a_failure(self, verify):
        result = verify("no-event", "-TimeoutSeconds", "2")
        assert result.code == 1, result.out
        assert "No webhook delivery" in result.out and CLAIM not in result.out
        _assert_cleaned_up(result)

    def test_a_listener_that_stops_is_a_failure_and_nothing_is_triggered(self, verify):
        result = verify("listener-stops")
        assert result.code == 1, result.out
        assert "Authorization failed" in result.out and CLAIM not in result.out
        assert "trigger" not in result.started
        _assert_cleaned_up(result)

    def test_a_failed_trigger_is_a_failure(self, verify):
        result = verify("trigger-fails", "-TimeoutSeconds", "2")
        assert result.code == 1, result.out
        assert "Trigger failed: stand-in" in result.out and CLAIM not in result.out
        _assert_cleaned_up(result)

    def test_without_a_login_it_stops_before_the_listener(self, verify):
        result = verify("logged-out")
        assert result.code == 1, result.out
        assert "stripe login" in result.out
        assert "listen" not in result.started

    @pytest.mark.parametrize("mode", ["ok", "listener-stops"])
    def test_the_signing_secret_is_never_shown_whole(self, verify, mode):
        result = verify(mode)
        assert "whsec_" in result.out
        assert SECRET not in result.out
