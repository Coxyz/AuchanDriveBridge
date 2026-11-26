"""Jeton Bearer : comparé en temps constant à CHAQUE jeton configuré."""

from __future__ import annotations

import hmac

from fastapi import HTTPException, Request


def token_matches(presented: str, tokens: tuple[str, ...]) -> bool:
    candidate = presented.encode("utf-8")
    # Pas de court-circuit : chaque jeton est comparé, quel que soit le résultat des autres.
    results = [hmac.compare_digest(candidate, token.encode("utf-8")) for token in tokens]
    return any(results)


def require_token(request: Request) -> None:
    """Dépendance FastAPI : 401 `unauthorized` (+ `WWW-Authenticate: Bearer`) sans jeton valide."""
    header = request.headers.get("authorization", "")
    scheme, _, presented = header.partition(" ")
    tokens: tuple[str, ...] = request.app.state.settings.tokens
    if scheme.lower() != "bearer" or not presented or not token_matches(presented.strip(), tokens):
        raise HTTPException(
            status_code=401, detail="jeton absent ou invalide", headers={"WWW-Authenticate": "Bearer"}
        )
