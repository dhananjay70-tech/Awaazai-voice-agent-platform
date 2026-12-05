"""Registry of telephony provider modules."""

from app.services.telephony.base import ProviderDescriptor, TelephonyProvider


class TelephonyRegistry:
    """Holds all registered TelephonyProvider modules keyed by provider id."""

    def __init__(self, providers: list[TelephonyProvider]) -> None:
        self._providers: dict[str, TelephonyProvider] = {p.descriptor.id: p for p in providers}

    def get(self, provider_id: str) -> TelephonyProvider | None:
        return self._providers.get(provider_id)

    def list_descriptors(self) -> list[ProviderDescriptor]:
        return [p.descriptor for p in self._providers.values()]

    def supported_ids(self) -> tuple[str, ...]:
        return tuple(p.descriptor.id for p in self._providers.values() if p.descriptor.supported)

    def all_ids(self) -> tuple[str, ...]:
        return tuple(self._providers.keys())
