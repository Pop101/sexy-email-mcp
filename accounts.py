"""Account configuration shared by the gateway and credential setup."""
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, EmailStr, Field, model_validator


class Provider(StrEnum):
    RUNBOX = "runbox"
    HYDROXIDE = "hydroxide"


class ConnectionSecurity(StrEnum):
    TLS = "tls"
    STARTTLS = "starttls"
    PLAIN = "plain"


class MailEndpoint(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    host: str = Field(min_length=1, pattern=r"^[^\s\p{Cc}]+$")
    port: int = Field(ge=1, le=65535, strict=True)
    security: ConnectionSecurity


PROVIDER_PRESETS: dict[Provider, dict[str, MailEndpoint]] = {
    Provider.RUNBOX: {
        "imap": MailEndpoint(host="mail.runbox.com", port=993, security=ConnectionSecurity.TLS),
        "smtp": MailEndpoint(host="mail.runbox.com", port=465, security=ConnectionSecurity.TLS),
    },
    Provider.HYDROXIDE: {
        "imap": MailEndpoint(host="127.0.0.1", port=1143, security=ConnectionSecurity.PLAIN),
        "smtp": MailEndpoint(host="127.0.0.1", port=1025, security=ConnectionSecurity.PLAIN),
    },
}


class AccountRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    name: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,31}$")
    provider: Provider = Provider.RUNBOX
    address: EmailStr
    username: str | None = Field(default=None, min_length=1, pattern=r"^[^\r\n\x00]+$")
    password: str = Field(min_length=1, repr=False)
    send_as: list[EmailStr] = Field(default_factory=list)
    imap: MailEndpoint
    smtp: MailEndpoint

    @model_validator(mode="before")
    @classmethod
    def apply_provider_defaults(cls, value):
        if not isinstance(value, dict):
            return value
        try:
            provider = Provider(value.get("provider", Provider.RUNBOX))
        except (TypeError, ValueError):
            return value
        return {**PROVIDER_PRESETS[provider], **value}

    @property
    def login(self) -> str:
        return self.username or self.address

    @property
    def delivery_identity(self) -> tuple[Provider, str, str, MailEndpoint, MailEndpoint]:
        return self.provider, self.address, self.login, self.imap, self.smtp


class AccountConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    accounts: list[AccountRecord] = Field(max_length=2)

    @model_validator(mode="after")
    def unique_names(self):
        names = [account.name for account in self.accounts]
        if len(names) != len(set(names)):
            raise ValueError("Account labels must be unique")
        return self
