"""Generic SIP provider module (coming soon).

AwaazAI VoiceAgent currently accepts real-time audio over WebSocket streams (Plivo and Twilio). Direct SIP/RTP trunk
termination is not implemented yet, so generic SIP connections are marked as Coming Soon.
"""

from app.services.telephony.base import ComingSoonProvider, ProviderDescriptor


class SipProvider(ComingSoonProvider):
    descriptor = ProviderDescriptor(
        id="sip",
        name="Other SIP Provider",
        tagline="Configure SIP connection",
        description="Connect a custom SIP trunk or IP-PBX directly to AwaazAI.",
        supported=False,
        coming_soon=True,
        coming_soon_reason=(
            "Direct SIP trunk termination is coming soon. AwaazAI VoiceAgent currently streams call audio over WebSockets "
            "from Plivo or Twilio; if you already have a SIP trunk, you can terminate it via Plivo Zentrunk or Twilio "
            "Elastic SIP Trunking and connect that account."
        ),
        supports_number_search=False,
        supports_number_buy=False,
        supports_call_forwarding=False,
        account_id_label="SIP Domain / Host",
        secret_label="SIP Password",
    )
