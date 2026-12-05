"""Common telephony provider interface and normalized types.

Every telephony provider (Plivo, Twilio, Exotel, SIP, etc.) implements `TelephonyProvider` so the rest of AwaazAI
works against one consistent contract: credential validation, number import/search/buy, routing configuration,
webhook verification, and XML stream generation.
"""

from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass, field
import re
from typing import Literal


def normalize_e164(value: str | None) -> str | None:
    """'+91 80 4123 4567' / '918041234567' -> '+918041234567'; None if it is not 8-15 digits."""
    digits = re.sub(r"\D", "", value or "")
    return f"+{digits}" if 8 <= len(digits) <= 15 else None


class ProviderError(Exception):
    """A safe, user-presentable provider failure (never carries raw provider messages or credentials)."""

    def __init__(self, code: str, message: str, status: int = 0) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


@dataclass(frozen=True)
class ProviderDescriptor:
    id: str
    name: str
    tagline: str
    description: str
    supported: bool
    coming_soon: bool = False
    coming_soon_reason: str | None = None
    supports_number_search: bool = False
    supports_number_buy: bool = False
    supports_call_forwarding: bool = False
    account_id_label: str = "Account ID"
    account_id_hint: str = ""
    secret_label: str = "Auth Token"
    credentials_help: str = ""
    error_messages: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class VerifiedAccount:
    account_id: str
    account_name: str | None
    account_type: str | None = None


@dataclass(frozen=True)
class OwnedProviderNumber:
    e164: str
    country: str | None = None
    number_type: str | None = None
    provider_number_id: str | None = None


@dataclass(frozen=True)
class AvailableProviderNumber:
    number: str
    number_type: str | None = None
    region: str | None = None
    monthly_rental_rate: str | None = None


@dataclass(frozen=True)
class RoutingResult:
    provider_app_id: str | None = None
    provider_number_id: str | None = None
    routing_applied: bool = False


@dataclass(frozen=True)
class InboundWebhookEvent:
    kind: Literal["answer", "hangup", "stream_status"]
    call_id: str
    from_number: str | None = None
    to_number: str | None = None
    forwarded_from: str | None = None
    stream_event: Literal["started", "stopped", "failed"] | None = None
    hangup_cause: str | None = None
    duration_seconds: int | None = None


class TelephonyProvider(ABC):
    """Abstract interface that every telephony provider module implements."""

    descriptor: ProviderDescriptor

    @abstractmethod
    def validate_account_id(self, account_id: str) -> str:
        """Validate provider-specific account identifier format; return normalized id or raise ValueError."""

    def validate_secret(self, secret: str) -> str:
        """Validate provider secret format; return normalized secret or raise ValueError."""
        cleaned = secret.strip()
        if len(cleaned) < 8 or len(cleaned) > 200:
            raise ValueError(f"{self.descriptor.secret_label} must be 8–200 characters.")
        if not cleaned.isprintable() or any(ch.isspace() for ch in cleaned):
            raise ValueError(f"The {self.descriptor.secret_label} contains characters it cannot have.")
        return cleaned

    @abstractmethod
    def verify_credentials(self, account_id: str, secret: str) -> VerifiedAccount:
        """Verify credentials against the provider's live API."""

    @abstractmethod
    def list_owned_numbers(self, account_id: str, secret: str) -> list[OwnedProviderNumber]:
        """Fetch numbers currently owned on the connected provider account."""

    @abstractmethod
    def find_owned_number(self, account_id: str, secret: str, e164: str) -> OwnedProviderNumber | None:
        """Check whether `e164` exists on the connected provider account."""

    @abstractmethod
    def search_available_numbers(
        self,
        account_id: str,
        secret: str,
        country_iso: str,
        number_type: str | None,
        pattern: str | None,
    ) -> list[AvailableProviderNumber]:
        """Fetch available phone numbers to rent from the provider."""

    @abstractmethod
    def buy_number(
        self,
        account_id: str,
        secret: str,
        e164: str,
        compliance_application_id: str | None,
    ) -> OwnedProviderNumber:
        """Purchase/rent a phone number on the provider account and confirm it exists."""

    @abstractmethod
    def configure_inbound_routing(
        self,
        account_id: str,
        secret: str,
        e164: str,
        provider_app_id: str | None,
        provider_number_id: str | None,
        urls: Mapping[str, str | None],
    ) -> RoutingResult:
        """Configure provider-side inbound routing to point at AwaazAI webhooks and verify it took effect."""

    @abstractmethod
    def check_inbound_routing(
        self,
        account_id: str,
        secret: str,
        e164: str,
        provider_app_id: str | None,
        provider_number_id: str | None,
        urls: Mapping[str, str | None],
    ) -> bool:
        """Query the provider live to verify inbound routing still points to AwaazAI."""

    @abstractmethod
    def verify_webhook_signature(
        self,
        secret: str,
        url: str,
        params: dict[str, str],
        headers: Mapping[str, str],
    ) -> tuple[bool, str | None]:
        """Verify a provider webhook signature; return (valid, optional_replay_nonce)."""

    @abstractmethod
    def parse_webhook(self, kind: Literal["answer", "hangup", "stream_status"], form: dict[str, str]) -> InboundWebhookEvent:
        """Parse provider-specific form fields into a normalized webhook event."""

    @abstractmethod
    def build_stream_response(self, ws_url: str, token: str, urls: Mapping[str, str | None]) -> str:
        """Return XML/TwiML instructing the provider to connect call audio to VoiceAgent."""

    @abstractmethod
    def build_reject_response(self, reason: str = "rejected") -> str:
        """Return XML/TwiML instructing the provider to reject/hang up the call."""

    def disconnect(self, account_id: str, secret: str, provider_app_id: str | None) -> None:
        """Hook called when disconnecting a provider in AwaazAI (default: no-op at provider)."""
        return None


class ComingSoonProvider(TelephonyProvider):
    """Base for providers not yet integrated; refuses all operations honestly without faking success."""

    def _unsupported(self) -> ProviderError:
        reason = self.descriptor.coming_soon_reason or f"{self.descriptor.name} integration is coming soon."
        return ProviderError("provider_not_supported", reason, 501)

    def validate_account_id(self, account_id: str) -> str:
        raise ValueError(self.descriptor.coming_soon_reason or f"{self.descriptor.name} is coming soon.")

    def verify_credentials(self, account_id: str, secret: str) -> VerifiedAccount:
        raise self._unsupported()

    def list_owned_numbers(self, account_id: str, secret: str) -> list[OwnedProviderNumber]:
        raise self._unsupported()

    def find_owned_number(self, account_id: str, secret: str, e164: str) -> OwnedProviderNumber | None:
        raise self._unsupported()

    def search_available_numbers(self, account_id: str, secret: str, country_iso: str, number_type: str | None, pattern: str | None) -> list[AvailableProviderNumber]:
        raise self._unsupported()

    def buy_number(self, account_id: str, secret: str, e164: str, compliance_application_id: str | None) -> OwnedProviderNumber:
        raise self._unsupported()

    def configure_inbound_routing(self, account_id: str, secret: str, e164: str, provider_app_id: str | None, provider_number_id: str | None, urls: Mapping[str, str | None]) -> RoutingResult:
        raise self._unsupported()

    def check_inbound_routing(self, account_id: str, secret: str, e164: str, provider_app_id: str | None, provider_number_id: str | None, urls: Mapping[str, str | None]) -> bool:
        raise self._unsupported()

    def verify_webhook_signature(self, secret: str, url: str, params: dict[str, str], headers: Mapping[str, str]) -> tuple[bool, str | None]:
        return False, None

    def parse_webhook(self, kind: Literal["answer", "hangup", "stream_status"], form: dict[str, str]) -> InboundWebhookEvent:
        raise self._unsupported()

    def build_stream_response(self, ws_url: str, token: str, urls: Mapping[str, str | None]) -> str:
        raise self._unsupported()

    def build_reject_response(self, reason: str = "rejected") -> str:
        raise self._unsupported()
