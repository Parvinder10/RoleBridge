from dataclasses import dataclass
from typing import Protocol


@dataclass
class ExternalIssuerCheckResult:
    provider_name: str
    available: bool
    status: str  # "PROVIDER_UNAVAILABLE" | "MATCH_CONFIRMED" | "NO_RECORD" | "EXPIRED"
    detail: str


class CredentialVerificationProvider(Protocol):
    provider_name: str

    def is_available(self) -> bool: ...

    def verify_credential(
        self,
        *,
        credential_type: str,
        title: str,
        issuer: str | None,
        credential_identifier: str | None,
    ) -> ExternalIssuerCheckResult: ...


class UnconfiguredExternalRegistryProvider:
    """Explicit placeholder when no external issuer verification API is configured."""

    provider_name = "external_issuer_registry"

    def is_available(self) -> bool:
        return False

    def verify_credential(
        self,
        *,
        credential_type: str,
        title: str,
        issuer: str | None,
        credential_identifier: str | None,
    ) -> ExternalIssuerCheckResult:
        return ExternalIssuerCheckResult(
            provider_name=self.provider_name,
            available=False,
            status="PROVIDER_UNAVAILABLE",
            detail=(
                "No external issuer verification registry API is configured in this "
                "environment; manual document inspection and human review are required."
            ),
        )


def get_credential_verification_provider() -> CredentialVerificationProvider:
    return UnconfiguredExternalRegistryProvider()
