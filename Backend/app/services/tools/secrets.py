"""Encryption for tool secrets and integration credentials (Fernet, key from TOOLS_ENCRYPTION_KEY).

Nothing secret is ever stored without this key: if it is missing, saving a secret is refused (503) instead of falling
back to plain text. The key lives only in the backend environment.
"""

import json
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from app.core.errors import ToolSecretsNotConfiguredError


class SecretBox:
    def __init__(self, key: str | None) -> None:
        # An invalid key raises ValueError here, at startup, rather than silently disabling secrets.
        self._fernet = Fernet(key.encode()) if key else None

    @property
    def available(self) -> bool:
        return self._fernet is not None

    def encrypt(self, value: dict[str, Any]) -> str:
        if self._fernet is None:
            raise ToolSecretsNotConfiguredError()
        return self._fernet.encrypt(json.dumps(value).encode()).decode()

    def decrypt(self, token: str) -> dict[str, Any]:
        if self._fernet is None:
            raise ToolSecretsNotConfiguredError()
        try:
            data = json.loads(self._fernet.decrypt(token.encode()))
        except (InvalidToken, ValueError):
            # Key changed or data damaged: the secret is unusable, which is reported without any detail.
            raise ToolSecretsNotConfiguredError(
                "Stored secrets could not be decrypted (TOOLS_ENCRYPTION_KEY changed?). Re-enter them."
            ) from None
        return data if isinstance(data, dict) else {}
