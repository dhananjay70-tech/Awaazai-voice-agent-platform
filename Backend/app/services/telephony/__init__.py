"""Modular telephony providers for AwaazAI."""

from app.services.telephony.base import (
    AvailableProviderNumber,
    InboundWebhookEvent,
    OwnedProviderNumber,
    ProviderDescriptor,
    ProviderError,
    RoutingResult,
    TelephonyProvider,
    VerifiedAccount,
    normalize_e164,
)
from app.services.telephony.exotel import ExotelProvider
from app.services.telephony.plivo import PlivoClient, PlivoError, PlivoProvider
from app.services.telephony.registry import TelephonyRegistry
from app.services.telephony.sip import SipProvider
from app.services.telephony.twilio import TwilioClient, TwilioError, TwilioProvider

__all__ = [
    "AvailableProviderNumber",
    "ExotelProvider",
    "InboundWebhookEvent",
    "OwnedProviderNumber",
    "PlivoClient",
    "PlivoError",
    "PlivoProvider",
    "ProviderDescriptor",
    "ProviderError",
    "RoutingResult",
    "SipProvider",
    "TelephonyProvider",
    "TelephonyRegistry",
    "TwilioClient",
    "TwilioError",
    "TwilioProvider",
    "VerifiedAccount",
    "normalize_e164",
]
