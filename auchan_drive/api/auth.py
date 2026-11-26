"""Jeton Bearer : comparé en temps constant à CHAQUE jeton configuré.

Le jeton est lu par `HTTPBearer` (sans erreur automatique) : le schéma de sécurité figure ainsi dans
`/openapi.json` et le bouton « Authorize » de `/docs` fonctionne. Le refus reste le nôtre (401 au
format commun + `WWW-Authenticate: Bearer`).
"""

from __future__ import annotations

import hmac
from typing import Annotated

from fastapi import HTTPException, Request, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

bearer_scheme = HTTPBearer(auto_error=False, description="Jeton de l'API (`AUCHAN_API_TOKENS`).")


def token_matches(presented: str, tokens: tuple[str, ...]) -> bool:
    candidate = presented.encode("utf-8")
    # Pas de court-circuit : chaque jeton est comparé, quel que soit le résultat des autres.
    results = [hmac.compare_digest(candidate, token.encode("utf-8")) for token in tokens]
    return any(results)


def require_token(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Security(bearer_scheme)],
) -> None:
    """Dépendance FastAPI : 401 `unauthorized` (+ `WWW-Authenticate: Bearer`) sans jeton valide."""
    tokens: tuple[str, ...] = request.app.state.settings.tokens
    presented = credentials.credentials.strip() if credentials is not None else ""
    if not presented or not token_matches(presented, tokens):
        raise HTTPException(
            status_code=401, detail="jeton absent ou invalide", headers={"WWW-Authenticate": "Bearer"}
        )
