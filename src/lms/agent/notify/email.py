"""Send multipart mail over SMTP or write it to a local directory."""

import os
import re
import smtplib
import ssl
from email import policy
from email.headerregistry import Address
from email.message import EmailMessage
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Protocol

from lms.core.config import Settings

_ADDRESS = re.compile(
    r"[^\s()<>,:;@\\]+@[A-Z0-9.-]+\.[A-Z0-9-]+", re.ASCII | re.IGNORECASE
)
_KEY = re.compile(r"[a-f0-9]{64}")


class DeliveryError(Exception):
    """The message was not accepted and may be retried."""


class UncertainDelivery(Exception):
    """The transport may have accepted the message."""


class Channel(Protocol):
    replay_safe: bool

    def send(self, key: str, payload: dict) -> None: ...


def valid_address(value: str) -> bool:
    if not _ADDRESS.fullmatch(value) or not value.isascii():
        return False
    try:
        return Address(addr_spec=value).addr_spec == value
    except ValueError:
        return False


def message(sender: str, key: str, payload: dict) -> EmailMessage:
    if (
        not _KEY.fullmatch(key)
        or not valid_address(sender)
        or not valid_address(payload["to"])
    ):
        raise DeliveryError("mail_address_or_key")
    mail = EmailMessage(policy=policy.SMTP)
    mail["From"] = sender
    mail["To"] = payload["to"]
    mail["Subject"] = payload["subject"]
    mail["Message-ID"] = f"<{key}@{sender.split('@')[1]}>"
    mail.set_content(payload["text"])
    mail.add_alternative(payload["html"], subtype="html")
    return mail


class FileEmail:
    replay_safe = True

    def __init__(self, directory: Path, sender: str):
        self.directory = directory
        self.sender = sender

    def send(self, key: str, payload: dict) -> None:
        mail = message(self.sender, key, payload)
        target = self.directory / f"{key}.eml"
        temporary = None
        try:
            self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            if target.exists():
                return
            with NamedTemporaryFile(dir=self.directory, delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(mail.as_bytes())
            os.replace(temporary, target)
        except OSError as exc:
            raise DeliveryError("mail_file_write") from exc
        finally:
            if temporary is not None and temporary.exists():
                temporary.unlink(missing_ok=True)


class SMTPEmail:
    replay_safe = False

    def __init__(self, settings: Settings):
        self.settings = settings

    def send(self, key: str, payload: dict) -> None:
        config = self.settings
        mail = message(config.smtp_from, key, payload)
        client = None
        transmitting = False
        try:
            client = smtplib.SMTP(config.smtp_host, config.smtp_port, timeout=15)
            if config.smtp_starttls:
                client.starttls(context=ssl.create_default_context())
            if config.smtp_username:
                password = config.smtp_password
                if password is None:
                    raise DeliveryError("smtp_password_missing")
                client.login(config.smtp_username, password.get_secret_value())
            transmitting = True
            client.send_message(
                mail, from_addr=config.smtp_from, to_addrs=[payload["to"]]
            )
        except (smtplib.SMTPResponseException, smtplib.SMTPRecipientsRefused) as exc:
            raise DeliveryError("smtp_rejected") from exc
        except OSError as exc:
            if transmitting:
                raise UncertainDelivery("smtp_acceptance_unknown") from exc
            raise DeliveryError("smtp_connection") from exc
        finally:
            if client is not None:
                client.close()


def email_channel(settings: Settings) -> Channel:
    if settings.smtp_host:
        return SMTPEmail(settings)
    return FileEmail(settings.analytics_email_dir, settings.smtp_from)
