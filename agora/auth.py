"""Actor authentication and explicit permission checks.

The PoC uses opaque bearer tokens stored as SHA-256 digests. No default token exists in
source control: tokens are minted by an explicit bootstrap/CLI operation and should be
kept in a local secret store. This is a local control-plane authentication mechanism and
is not presented as a bank-grade IAM system.
"""

from __future__ import annotations

import hashlib
import secrets
from typing import Any

from agora.errors import AuthenticationError, ConflictError, NotFoundError, PermissionDenied
from agora.ids import isoformat_utc, utcnow
from agora.models import Actor
from agora.store import Store


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class AuthService:
    def __init__(self, store: Store):
        self.store = store

    def issue_token(self, actor_id: str) -> str:
        actor = self.require_actor(actor_id)
        if actor.status != "ACTIVE":
            raise ConflictError(f"actor is not active: {actor_id}")
        token = "agora_" + secrets.token_urlsafe(32)
        self.store.execute(
            "INSERT INTO api_tokens(token_hash,actor_id,created_at,revoked_at) VALUES(?,?,?,NULL)",
            (token_digest(token), actor_id, isoformat_utc(utcnow())),
        )
        self.store.add_audit(actor_id, "token.issue", actor_id, {})
        return token

    def revoke_token(self, token: str) -> None:
        self.store.execute(
            "UPDATE api_tokens SET revoked_at=? WHERE token_hash=? AND revoked_at IS NULL",
            (isoformat_utc(utcnow()), token_digest(token)),
        )

    def authenticate(self, token: str) -> Actor:
        if not token:
            raise AuthenticationError("missing bearer token")
        actor = self.store.actor_from_token_hash(token_digest(token))
        if not actor:
            raise AuthenticationError("invalid or revoked bearer token")
        return actor

    def require_actor(self, actor_id: str) -> Actor:
        actor = self.store.get_actor(actor_id)
        if not actor:
            raise NotFoundError(f"unknown actor: {actor_id}")
        return actor

    def require(self, actor: Actor | str, permission: str) -> Actor:
        resolved = self.require_actor(actor) if isinstance(actor, str) else actor
        if resolved.status != "ACTIVE":
            raise PermissionDenied(f"actor {resolved.id} is not active", details={"permission": permission})
        if permission not in resolved.roles and "*" not in resolved.roles:
            raise PermissionDenied(
                f"actor {resolved.id} lacks permission {permission}",
                details={"actor": resolved.id, "permission": permission},
            )
        return resolved

    def require_participant_actor(self, actor_id: str, participant_id: str) -> Actor:
        actor = self.require_actor(actor_id)
        if actor.participant_id != participant_id:
            raise PermissionDenied(
                f"actor {actor.id} does not represent participant {participant_id}",
                details={"actor": actor.id, "participant": participant_id},
            )
        return actor

    def has(self, actor: Actor, permission: str) -> bool:
        return permission in actor.roles or "*" in actor.roles

    def permissions(self, actor_id: str) -> dict[str, Any]:
        actor = self.require_actor(actor_id)
        return {"actor": actor.id, "participant": actor.participant_id, "roles": actor.roles}
