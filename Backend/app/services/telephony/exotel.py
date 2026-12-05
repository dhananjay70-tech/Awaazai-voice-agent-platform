"""Exotel provider module (coming soon).

Exotel's public API does not provide cryptographic webhook signatures or programmatic number-routing APIs for App Bazaar,
so Exotel is marked as Coming Soon rather than pretending automated integration works.
"""

from app.services.telephony.base import ComingSoonProvider, ProviderDescriptor


class ExotelProvider(ComingSoonProvider):
    descriptor = ProviderDescriptor(
        id="exotel",
        name="Exotel",
        tagline="Connect account",
        description="Indian cloud telephony via Exotel. Automated account connection and signed webhook routing are coming soon.",
        supported=False,
        coming_soon=True,
        coming_soon_reason=(
            "Exotel integration is coming soon. Exotel currently lacks programmatic number-routing APIs and signed inbound "
            "webhooks; use Plivo or Twilio (or forward calls to a Plivo/Twilio number) in the meantime."
        ),
        supports_number_search=False,
        supports_number_buy=False,
        supports_call_forwarding=False,
        account_id_label="Account SID",
        secret_label="API Token",
    )
