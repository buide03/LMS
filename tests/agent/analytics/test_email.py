import smtplib
from email import policy
from email.parser import BytesParser
from unittest.mock import MagicMock

import pytest

from lms.agent.notify import email
from lms.core.config import Settings

KEY = "a" * 64
PAYLOAD = {
    "to": "teacher@example.invalid",
    "subject": "Báo cáo học tập",
    "text": "Xem trên Moodle",
    "html": '<html lang="vi"><p>Xem trên Moodle</p></html>',
}


def test_file_backend_is_default_and_replays_safely(tmp_path):
    settings = Settings(_env_file=None, analytics_email_dir=tmp_path)
    channel = email.email_channel(settings)
    channel.send(KEY, PAYLOAD)
    channel.send(KEY, {**PAYLOAD, "subject": "Trùng"})
    [file] = tmp_path.glob("*.eml")
    assert file.name == f"{KEY}.eml"
    mail = BytesParser(policy=policy.default).parsebytes(file.read_bytes())
    assert str(mail["Subject"]) == "Báo cáo học tập"
    assert str(mail["Message-ID"]) == f"<{KEY}@example.invalid>"
    assert (
        mail.get_body(preferencelist=("plain",)).get_content().strip()
        == "Xem trên Moodle"
    )
    assert '<html lang="vi">' in mail.get_body(preferencelist=("html",)).get_content()


def test_file_error_and_invalid_recipient(tmp_path, monkeypatch):
    channel = email.FileEmail(tmp_path, "sender@example.invalid")
    with pytest.raises(email.DeliveryError, match="mail_address_or_key"):
        channel.send(KEY, {**PAYLOAD, "to": "bad\r\nBcc: other@example.invalid"})
    monkeypatch.setattr(email.os, "replace", MagicMock(side_effect=OSError))
    with pytest.raises(email.DeliveryError, match="mail_file_write"):
        channel.send(KEY, PAYLOAD)
    assert not list(tmp_path.iterdir())


@pytest.fixture
def smtp(monkeypatch):
    client = MagicMock()
    connect = MagicMock(return_value=client)
    monkeypatch.setattr(email.smtplib, "SMTP", connect)
    return connect, client


def test_smtp_starts_tls_authenticates_and_sends_multipart(smtp):
    connect, client = smtp
    settings = Settings(
        _env_file=None,
        smtp_host="smtp.example.invalid",
        smtp_port=2525,
        smtp_username="demo",
        smtp_password="fake-password",
        smtp_from="sender@example.invalid",
    )
    channel = email.email_channel(settings)
    channel.send(KEY, PAYLOAD)
    connect.assert_called_once_with(settings.smtp_host, settings.smtp_port, timeout=15)
    assert [call[0] for call in client.mock_calls] == [
        "starttls",
        "login",
        "send_message",
        "close",
    ]
    client.login.assert_called_once_with("demo", "fake-password")
    args, kwargs = client.send_message.call_args
    assert args[0].get_content_type() == "multipart/alternative"
    assert kwargs == {"from_addr": settings.smtp_from, "to_addrs": [PAYLOAD["to"]]}


@pytest.mark.parametrize(
    "stage,error,kind,code",
    [
        ("connect", OSError, email.DeliveryError, "smtp_connection"),
        (
            "send",
            smtplib.SMTPDataError(451, b"rejected"),
            email.DeliveryError,
            "smtp_rejected",
        ),
        (
            "send",
            smtplib.SMTPServerDisconnected,
            email.UncertainDelivery,
            "smtp_acceptance_unknown",
        ),
    ],
)
def test_smtp_classifies_delivery_outcomes(smtp, stage, error, kind, code):
    connect, client = smtp
    target = connect if stage == "connect" else client.send_message
    target.side_effect = error
    settings = Settings(
        _env_file=None, smtp_host="smtp.example.invalid", smtp_starttls=False
    )
    with pytest.raises(kind, match=code):
        email.SMTPEmail(settings).send(KEY, PAYLOAD)
    client.starttls.assert_not_called()
    client.login.assert_not_called()


def test_smtp_rejects_missing_password(smtp):
    _, client = smtp
    settings = Settings(
        _env_file=None, smtp_host="smtp.example.invalid", smtp_username="demo"
    )
    with pytest.raises(email.DeliveryError, match="smtp_password_missing"):
        email.SMTPEmail(settings).send(KEY, PAYLOAD)
    client.send_message.assert_not_called()
    client.close.assert_called_once()
