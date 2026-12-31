"""Authentication value normalization and validation helpers."""

import base64
from typing import Any

from gen_epix.fastapp.services.auth.literal import EMAIL_PATTERN


def set_client_secret_basic_auth_header(
    headers: dict[str, str],
    client_id: str | None,
    client_secret: str | None,
) -> None:
    """Set the HTTP Basic Authorization header for client-secret authentication."""
    credentials = f"{client_id}:{client_secret}".encode()
    headers["Authorization"] = "Basic " + base64.b64encode(credentials).decode()


def get_email_from_claims(
    claims: dict[str, Any],
) -> str | None:
    """Return email from claims."""
    email = claims.get("email")
    if email is None:
        for claim in claims.values():
            if isinstance(claim, str) and EMAIL_PATTERN.match(claim.lower()):
                return claim.lower()
    else:
        return email.lower()
    return None


def get_name_from_claims(
    claims: dict[str, Any], name_claims: list[str | list[str]]
) -> str | None:
    """Get the name from the claims, checking against a list of possible name claims."""
    for name_claim in name_claims:
        if isinstance(name_claim, str):
            if name_claim in claims:
                return str(claims[name_claim])
        else:
            # Check if every subclaim exists and if so return space concatenated string
            values = [claims[x] for x in name_claim if x in claims]
            if len(values) == len(name_claim):
                return " ".join(str(x) for x in values)
    return None
