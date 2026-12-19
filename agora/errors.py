"""Stable, structured errors shared by the domain, API and CLI."""

from __future__ import annotations

from typing import Any


class AgoraError(Exception):
    code = "AGORA_ERROR"
    http_status = 400

    def __init__(self, message: str, *, details: dict[str, Any] | None = None, code: str | None = None):
        super().__init__(message)
        self.message = message
        self.details = details or {}
        if code:
            self.code = code

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "details": self.details}


class NotFoundError(AgoraError):
    code = "NOT_FOUND"
    http_status = 404


class ValidationError(AgoraError):
    code = "VALIDATION_ERROR"
    http_status = 422


class ConflictError(AgoraError):
    code = "CONFLICT"
    http_status = 409


class PermissionDenied(AgoraError):
    code = "PERMISSION_DENIED"
    http_status = 403


class AuthenticationError(AgoraError):
    code = "AUTHENTICATION_REQUIRED"
    http_status = 401


class InsufficientBalance(AgoraError):
    code = "INSUFFICIENT_BALANCE"
    http_status = 409


class ComplianceRejected(AgoraError):
    code = "COMPLIANCE_REJECTED"
    http_status = 422


class QuoteExpired(AgoraError):
    code = "QUOTE_EXPIRED"
    http_status = 409


class IdempotencyConflict(AgoraError):
    code = "IDEMPOTENCY_CONFLICT"
    http_status = 409


class TokenAdapterError(AgoraError):
    code = "TOKEN_ADAPTER_ERROR"
    http_status = 502


class SettlementError(AgoraError):
    code = "SETTLEMENT_ERROR"
    http_status = 500


class EvidenceError(AgoraError):
    code = "EVIDENCE_ERROR"
    http_status = 502


class ReconciliationError(AgoraError):
    code = "RECONCILIATION_ERROR"
    http_status = 500
