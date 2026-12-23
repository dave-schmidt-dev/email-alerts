"""SMTP privacy (INV-3) and progress (INV-4) through the real CLI with a fake transport.

No test here reads `config/.env` or opens a socket.
"""

from __future__ import annotations

import json
import os
import smtplib
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from unittest import mock

import pytest

from email_alert import cli
from email_alert.state import state_lock

PASSWORD = "app-password-sentinel"
BODY = "first private line\nsecond private line é\n"
PRIVATE_FRAGMENTS = (PASSWORD, "first private line", "second private line")


class _FakeSMTP:
    """Stands in for smtplib.SMTP and SMTP_SSL; set `error`/`gate` to shape the send."""

    error: Exception | None = None
    gate: threading.Event | None = None
    sent: list[str] = []

    def __init__(self, *_args: object, **_kwargs: object) -> None:
        if self.gate is not None:
            assert self.gate.wait(timeout=10), "test never released the fake connection"

    def __enter__(self) -> _FakeSMTP:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def ehlo(self) -> None: ...

    def starttls(self, **_kwargs: object) -> None: ...

    def login(self, _user: str, password: str) -> None:
        assert password == PASSWORD
        if isinstance(self.error, smtplib.SMTPAuthenticationError):
            raise self.error

    def send_message(self, email: object) -> None:
        if self.error is not None:
            raise self.error
        self.sent.append(str(email))


@pytest.fixture
def smtp(tmp_path: Path) -> Iterator[type[_FakeSMTP]]:
    (tmp_path / "empty.env").write_text("", encoding="utf-8")
    env = {
        "EMAIL_ALERT_ENV_FILE": str(tmp_path / "empty.env"),
        "EMAIL_ALERT_STATE_DIR": str(tmp_path),
        "EMAIL_ALERT_TO": "to@example.com",
        "EMAIL_ALERT_ON_FAIL": "queue_fail",
        "EMAIL_ALERT_LOG_LEVEL": "DEBUG",
        "GMAIL_USER": "sender@example.com",
        "GMAIL_APP_PASSWORD": PASSWORD,
    }
    fake = type("FakeSMTP", (_FakeSMTP,), {"sent": []})
    with (
        mock.patch.dict(os.environ, env, clear=True),
        mock.patch("email_alert.smtp_gmail.smtplib.SMTP", fake),
        mock.patch("email_alert.smtp_gmail.smtplib.SMTP_SSL", fake),
    ):
        yield fake


def _wait_for_log(log_file: Path, text: str) -> None:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        content = log_file.read_text(encoding="utf-8") if log_file.exists() else ""
        if text in content:
            return
        time.sleep(0.01)
    raise AssertionError(f"{text!r} was not logged within 5s")


def _assert_private(*outputs: str) -> None:
    for output in outputs:
        for fragment in PRIVATE_FRAGMENTS:
            assert fragment not in output


def test_success_logs_no_credentials_or_body(
    smtp: type[_FakeSMTP], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["--subject", "subj", "--body", BODY]) == 0

    assert len(smtp.sent) == 1
    captured = capsys.readouterr()
    assert "smtp: sent" in captured.err
    _assert_private(
        captured.out, captured.err, (tmp_path / "email-alert.log").read_text(encoding="utf-8")
    )
    assert not (tmp_path / "queue.jsonl").exists()


_ECHO = f"5.7.1 rejected {PASSWORD} {BODY}".encode()


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (smtplib.SMTPDataError(550, _ECHO), "550 5.7.1"),
        (smtplib.SMTPSenderRefused(553, _ECHO, "sender@example.com"), "553 5.7.1"),
        (smtplib.SMTPRecipientsRefused({"to@example.com": (550, _ECHO)}), "550 5.7.1"),
        (smtplib.SMTPDataError(554, BODY.encode()), "554"),
        (smtplib.SMTPConnectError(421, _ECHO), "421 5.7.1"),
        (smtplib.SMTPAuthenticationError(535, _ECHO), "SMTP auth failed"),
        (smtplib.SMTPServerDisconnected("Connection unexpectedly closed"), "unexpectedly closed"),
        (TimeoutError("timed out"), "timed out"),
    ],
    ids=["data", "sender", "recipients", "no-status", "connect", "auth", "disconnect", "timeout"],
)
def test_failure_reports_redacted_terminal_error(
    smtp: type[_FakeSMTP],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    error: Exception,
    expected: str,
) -> None:
    smtp.error = error

    assert cli.main(["--subject", "subj", "--body", BODY]) == 1

    captured = capsys.readouterr()
    terminal = captured.err.splitlines()[-1]
    assert "ERROR send failed" in terminal
    assert expected in terminal
    assert len(terminal) < 300

    queued = json.loads((tmp_path / "queue.jsonl").read_text(encoding="utf-8"))
    assert queued["body"] == BODY
    assert expected in queued["last_error"]
    _assert_private(
        captured.out,
        captured.err,
        (tmp_path / "email-alert.log").read_text(encoding="utf-8"),
        queued["last_error"],
    )


def test_connecting_is_visible_while_smtp_is_delayed(
    smtp: type[_FakeSMTP], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    smtp.gate = threading.Event()
    codes: list[int] = []
    sender = threading.Thread(
        target=lambda: codes.append(cli.main(["--subject", "subj", "--body", BODY])), daemon=True
    )
    sender.start()
    try:
        _wait_for_log(tmp_path / "email-alert.log", "smtp: connecting")
        progress = capsys.readouterr().err
        assert "smtp: connecting" in progress
        assert "smtp: sent" not in progress
        assert sender.is_alive()
    finally:
        smtp.gate.set()
        sender.join(timeout=10)
    assert codes == [0]


def test_waiting_for_another_process_is_visible(
    smtp: type[_FakeSMTP], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    codes: list[int] = []
    sender = threading.Thread(
        target=lambda: codes.append(cli.main(["--subject", "subj", "--body", BODY])), daemon=True
    )
    try:
        with state_lock(tmp_path):
            sender.start()
            _wait_for_log(tmp_path / "email-alert.log", "state: waiting")
            assert "state: waiting" in capsys.readouterr().err
            assert smtp.sent == []
    finally:
        sender.join(timeout=10)
    assert codes == [0]
