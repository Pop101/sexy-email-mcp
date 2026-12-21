"""Provider routing shared by the gateway and private credential setup."""
import imaplib
import smtplib
import ssl

PROVIDERS = ("runbox", "hydroxide")


def connect_imap(credentials, timeout):
    provider = credentials.get("provider", "runbox")
    if provider == "runbox":
        return imaplib.IMAP4_SSL("mail.runbox.com", 993,
                                 ssl_context=ssl.create_default_context(), timeout=timeout)
    if provider == "hydroxide":
        # Hydroxide's default listeners are unencrypted and local to this host.
        return imaplib.IMAP4("127.0.0.1", 1143, timeout=timeout)
    raise ValueError("Unknown mail provider")


def connect_smtp(credentials, timeout):
    provider = credentials.get("provider", "runbox")
    if provider == "runbox":
        return smtplib.SMTP_SSL("mail.runbox.com", 465,
                                context=ssl.create_default_context(), timeout=timeout)
    if provider == "hydroxide":
        return smtplib.SMTP("127.0.0.1", 1025, timeout=timeout)
    raise ValueError("Unknown mail provider")
