"""SQLite persistence for the Agora control plane.

The database is a single-writer demonstration store. In production each legal entity's
booking system and ledger would be independently operated; this PoC makes that boundary
explicit in the data model and policy layer, not by pretending SQLite is a bank core.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from agora.config import AgoraConfig
from agora.ids import isoformat_utc
from agora.models import (
    Account,
    AccountStatus,
    Actor,
    BookingConfirmation,
    FXQuote,
    LegalIssuer,
    Participant,
    PaymentRecord,
    PaymentState,
    QuoteStatus,
)

SCHEMA_VERSION = "1"

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS participants (
    id TEXT PRIMARY KEY,
    type TEXT NOT NULL,
    legal_entity_id TEXT NOT NULL,
    primary_booking_centre TEXT,
    status TEXT NOT NULL,
    payload_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS legal_issuers (
    id TEXT PRIMARY KEY,
    currency TEXT NOT NULL,
    booking_centre_id TEXT NOT NULL,
    status TEXT NOT NULL,
    payload_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS accounts (
    account_id TEXT PRIMARY KEY,
    participant_id TEXT NOT NULL,
    legal_issuer_id TEXT NOT NULL,
    currency TEXT NOT NULL,
    status TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    UNIQUE(participant_id, legal_issuer_id, currency)
);

CREATE TABLE IF NOT EXISTS actors (
    id TEXT PRIMARY KEY,
    participant_id TEXT NOT NULL,
    status TEXT NOT NULL,
    payload_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS api_tokens (
    token_hash TEXT PRIMARY KEY,
    actor_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    revoked_at TEXT
);

CREATE TABLE IF NOT EXISTS idempotency (
    scope TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    status_code INTEGER NOT NULL,
    response_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (scope, idempotency_key)
);

CREATE TABLE IF NOT EXISTS payments (
    id TEXT PRIMARY KEY,
    transaction_id TEXT NOT NULL UNIQUE,
    correlation_id TEXT NOT NULL,
    state TEXT NOT NULL,
    flow TEXT NOT NULL,
    idempotency_key TEXT,
    instruction_json TEXT NOT NULL,
    record_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_payments_state ON payments(state);
CREATE INDEX IF NOT EXISTS idx_payments_txid ON payments(transaction_id);

CREATE TABLE IF NOT EXISTS payment_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    payment_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    state TEXT NOT NULL,
    details_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_payment_events_payment ON payment_events(payment_id);

CREATE TABLE IF NOT EXISTS token_balances (
    account_id TEXT PRIMARY KEY,
    legal_issuer_id TEXT NOT NULL,
    balance_minor INTEGER NOT NULL CHECK(balance_minor >= 0),
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS token_supplies (
    legal_issuer_id TEXT PRIMARY KEY,
    supply_minor INTEGER NOT NULL CHECK(supply_minor >= 0),
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS token_operations (
    id TEXT PRIMARY KEY,
    correlation_id TEXT NOT NULL,
    legal_issuer_id TEXT NOT NULL,
    operation TEXT NOT NULL,
    source_account_id TEXT,
    destination_account_id TEXT,
    amount_minor INTEGER NOT NULL,
    adapter TEXT NOT NULL,
    external_ref TEXT,
    status TEXT NOT NULL,
    metadata_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_token_ops_correlation ON token_operations(correlation_id);

CREATE TABLE IF NOT EXISTS token_locks (
    lock_id TEXT PRIMARY KEY,
    transaction_id TEXT NOT NULL,
    adapter TEXT NOT NULL,
    state TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS bank_journals (
    id TEXT PRIMARY KEY,
    correlation_id TEXT NOT NULL,
    payment_id TEXT,
    legal_issuer_id TEXT NOT NULL,
    booking_centre_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    currency TEXT NOT NULL,
    amount_minor INTEGER NOT NULL,
    debit_account TEXT NOT NULL,
    credit_account TEXT NOT NULL,
    reference TEXT NOT NULL,
    external_ref TEXT,
    entry_hash TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_bank_journals_payment ON bank_journals(payment_id);

CREATE TABLE IF NOT EXISTS booking_confirmations (
    id TEXT PRIMARY KEY,
    payment_id TEXT,
    journal_id TEXT NOT NULL,
    leg_id TEXT NOT NULL UNIQUE,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_confirmations_payment ON booking_confirmations(payment_id);

CREATE TABLE IF NOT EXISTS fx_quotes (
    id TEXT PRIMARY KEY,
    transaction_id TEXT,
    status TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS attestations (
    uid TEXT PRIMARY KEY,
    schema_name TEXT NOT NULL,
    transaction_id TEXT,
    revoked_at TEXT,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_attestations_tx ON attestations(transaction_id);

CREATE TABLE IF NOT EXISTS schemas (
    name TEXT PRIMARY KEY,
    uid TEXT,
    payload_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS compliance_overrides (
    subject_type TEXT NOT NULL,
    subject_id TEXT NOT NULL,
    blocked INTEGER NOT NULL,
    reason TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (subject_type, subject_id)
);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    actor_id TEXT,
    action TEXT NOT NULL,
    subject TEXT NOT NULL,
    details_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS fund_positions (
    fund_id TEXT NOT NULL,
    participant_id TEXT NOT NULL,
    units TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (fund_id, participant_id)
);

CREATE TABLE IF NOT EXISTS fund_events (
    id TEXT PRIMARY KEY,
    fund_id TEXT NOT NULL,
    participant_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    cash_account_id TEXT NOT NULL,
    cash_amount_minor INTEGER NOT NULL,
    units TEXT NOT NULL,
    nav TEXT NOT NULL,
    state TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS oracle_observations (
    id TEXT PRIMARY KEY,
    dataset TEXT NOT NULL,
    instrument TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    payload_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS iso_messages (
    id TEXT PRIMARY KEY,
    transaction_id TEXT,
    msg_id TEXT,
    msg_type TEXT NOT NULL,
    direction TEXT NOT NULL,
    status TEXT NOT NULL,
    payload_xml TEXT NOT NULL,
    validation_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reconciliation_runs (
    id TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reconciliation_findings (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    transaction_id TEXT,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS treasury_forecasts (
    id TEXT PRIMARY KEY,
    participant_id TEXT NOT NULL,
    direction TEXT NOT NULL,
    currency TEXT NOT NULL,
    amount_minor INTEGER NOT NULL,
    due_date TEXT NOT NULL,
    description TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'OPEN',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS treasury_policies (
    participant_id TEXT NOT NULL,
    currency TEXT NOT NULL,
    min_reserve_minor INTEGER NOT NULL DEFAULT 0,
    max_fund_investment_minor INTEGER NOT NULL DEFAULT 0,
    fund_redemption_days INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (participant_id, currency)
);
"""


class Store:
    def __init__(self, path: str | Path = ":memory:"):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._depth = 0
        self._init_schema()
        self._migrate()

    def _init_schema(self) -> None:
        # executescript() commits implicitly, so it must not run inside the
        # autocommit-managed transaction context.
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._conn.execute(
                "INSERT INTO meta(key, value) VALUES('schema_version', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (SCHEMA_VERSION,),
            )

    def _migrate(self) -> None:
        with self._lock:
            columns = {
                row["name"] for row in self._conn.execute("PRAGMA table_info(treasury_policies)").fetchall()
            }
            if columns and "fund_redemption_days" not in columns:
                self._conn.execute(
                    "ALTER TABLE treasury_policies ADD COLUMN fund_redemption_days INTEGER NOT NULL DEFAULT 0"
                )

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Re-entrant transaction with savepoints for nested service calls."""
        with self._lock:
            depth = self._depth
            savepoint = f"agora_sp_{depth}"
            if depth == 0:
                self._conn.execute("BEGIN IMMEDIATE")
            else:
                self._conn.execute(f"SAVEPOINT {savepoint}")
            self._depth += 1
            try:
                yield self._conn
            except Exception:
                self._depth -= 1
                if depth == 0:
                    self._conn.execute("ROLLBACK")
                else:
                    self._conn.execute(f"ROLLBACK TO {savepoint}")
                    self._conn.execute(f"RELEASE {savepoint}")
                raise
            else:
                self._depth -= 1
                if depth == 0:
                    self._conn.execute("COMMIT")
                else:
                    self._conn.execute(f"RELEASE {savepoint}")

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._conn.execute(sql, params)

    def query_one(self, sql: str, params: tuple[Any, ...] = ()) -> sqlite3.Row | None:
        with self._lock:
            return self._conn.execute(sql, params).fetchone()

    def query_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, params).fetchall()

    def query_scalar(self, sql: str, params: tuple[Any, ...] = ()) -> Any:
        row = self.query_one(sql, params)
        return row[0] if row else None

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ---- seeding and registry -------------------------------------------------

    def seed(self, config: AgoraConfig, *, force: bool = False) -> None:
        seeded = self.query_one("SELECT value FROM meta WHERE key='seeded'")
        if seeded and not force:
            return
        with self.transaction() as db:
            for participant in config.participants:
                db.execute(
                    "INSERT INTO participants(id,type,legal_entity_id,primary_booking_centre,status,payload_json) "
                    "VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
                    "type=excluded.type, legal_entity_id=excluded.legal_entity_id, "
                    "primary_booking_centre=excluded.primary_booking_centre, status=excluded.status, "
                    "payload_json=excluded.payload_json",
                    (
                        participant.id,
                        participant.type.value,
                        participant.legal_entity_id,
                        participant.primary_booking_centre,
                        participant.status.value,
                        participant.model_dump_json(),
                    ),
                )
            for issuer in config.legal_issuers:
                db.execute(
                    "INSERT INTO legal_issuers(id,currency,booking_centre_id,status,payload_json) "
                    "VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET currency=excluded.currency, "
                    "booking_centre_id=excluded.booking_centre_id, status=excluded.status, "
                    "payload_json=excluded.payload_json",
                    (
                        issuer.id,
                        issuer.currency.value,
                        issuer.booking_centre_id,
                        issuer.status.value,
                        issuer.model_dump_json(),
                    ),
                )
            for account in config.accounts:
                db.execute(
                    "INSERT INTO accounts(account_id,participant_id,legal_issuer_id,currency,status,payload_json) "
                    "VALUES(?,?,?,?,?,?) ON CONFLICT(account_id) DO UPDATE SET "
                    "participant_id=excluded.participant_id, legal_issuer_id=excluded.legal_issuer_id, "
                    "currency=excluded.currency, status=excluded.status, payload_json=excluded.payload_json",
                    (
                        account.account_id,
                        account.participant_id,
                        account.legal_issuer_id,
                        account.currency.value,
                        account.status.value,
                        account.model_dump_json(),
                    ),
                )
                db.execute(
                    "INSERT OR IGNORE INTO token_balances(account_id,legal_issuer_id,balance_minor,updated_at) "
                    "VALUES(?,?,0,?)",
                    (account.account_id, account.legal_issuer_id, isoformat_utc(_now())),
                )
            for issuer in config.legal_issuers:
                db.execute(
                    "INSERT OR IGNORE INTO token_supplies(legal_issuer_id,supply_minor,updated_at) VALUES(?,0,?)",
                    (issuer.id, isoformat_utc(_now())),
                )
            for actor in config.actors:
                db.execute(
                    "INSERT INTO actors(id,participant_id,status,payload_json) VALUES(?,?,?,?) "
                    "ON CONFLICT(id) DO UPDATE SET participant_id=excluded.participant_id, "
                    "status=excluded.status, payload_json=excluded.payload_json",
                    (actor.id, actor.participant_id, actor.status, actor.model_dump_json()),
                )
            db.execute(
                "INSERT INTO meta(key,value) VALUES('seeded',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (isoformat_utc(_now()),),
            )

    def get_participant(self, participant_id: str) -> Participant | None:
        row = self.query_one("SELECT payload_json FROM participants WHERE id=?", (participant_id,))
        return Participant.model_validate_json(row["payload_json"]) if row else None

    def list_participants(self) -> list[Participant]:
        rows = self.query_all("SELECT payload_json FROM participants ORDER BY id")
        return [Participant.model_validate_json(r["payload_json"]) for r in rows]

    def get_legal_issuer(self, issuer_id: str) -> LegalIssuer | None:
        row = self.query_one("SELECT payload_json FROM legal_issuers WHERE id=?", (issuer_id,))
        return LegalIssuer.model_validate_json(row["payload_json"]) if row else None

    def list_legal_issuers(self) -> list[LegalIssuer]:
        rows = self.query_all("SELECT payload_json FROM legal_issuers ORDER BY currency, id")
        return [LegalIssuer.model_validate_json(r["payload_json"]) for r in rows]

    def save_legal_issuer(self, issuer: LegalIssuer) -> None:
        self.execute(
            "UPDATE legal_issuers SET currency=?, booking_centre_id=?, status=?, payload_json=? WHERE id=?",
            (
                issuer.currency.value,
                issuer.booking_centre_id,
                issuer.status.value,
                issuer.model_dump_json(),
                issuer.id,
            ),
        )

    def list_issuers_for_booking_centre(self, booking_centre_id: str) -> list[LegalIssuer]:
        return [i for i in self.list_legal_issuers() if i.booking_centre_id == booking_centre_id]

    def get_account(self, account_id: str) -> Account | None:
        row = self.query_one("SELECT payload_json FROM accounts WHERE account_id=?", (account_id,))
        return Account.model_validate_json(row["payload_json"]) if row else None

    def list_accounts(self, participant_id: str | None = None, currency: str | None = None) -> list[Account]:
        clauses: list[str] = []
        params: list[Any] = []
        if participant_id:
            clauses.append("participant_id=?")
            params.append(participant_id)
        if currency:
            clauses.append("currency=?")
            params.append(currency)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        rows = self.query_all(f"SELECT payload_json FROM accounts{where} ORDER BY account_id", tuple(params))
        return [Account.model_validate_json(r["payload_json"]) for r in rows]

    def get_actor(self, actor_id: str) -> Actor | None:
        row = self.query_one("SELECT payload_json FROM actors WHERE id=?", (actor_id,))
        return Actor.model_validate_json(row["payload_json"]) if row else None

    # ---- payments ------------------------------------------------------------

    def save_payment(self, record: PaymentRecord) -> None:
        payload = record.model_dump_json()
        self.execute(
            "INSERT INTO payments(id,transaction_id,correlation_id,state,flow,idempotency_key,"
            "instruction_json,record_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET transaction_id=excluded.transaction_id, "
            "correlation_id=excluded.correlation_id, state=excluded.state, flow=excluded.flow, "
            "idempotency_key=excluded.idempotency_key, instruction_json=excluded.instruction_json, "
            "record_json=excluded.record_json, created_at=excluded.created_at, updated_at=excluded.updated_at",
            (
                record.id,
                record.transaction_id,
                record.correlation_id,
                record.state.value if isinstance(record.state, PaymentState) else record.state,
                record.flow.value if hasattr(record.flow, "value") else record.flow,
                record.idempotency_key,
                record.instruction.model_dump_json(),
                payload,
                isoformat_utc(record.created_at),
                isoformat_utc(record.updated_at),
            ),
        )

    def get_payment(self, payment_id: str) -> PaymentRecord | None:
        row = self.query_one("SELECT record_json FROM payments WHERE id=?", (payment_id,))
        return PaymentRecord.model_validate_json(row["record_json"]) if row else None

    def get_payment_by_transaction_id(self, transaction_id: str) -> PaymentRecord | None:
        row = self.query_one("SELECT record_json FROM payments WHERE transaction_id=?", (transaction_id,))
        return PaymentRecord.model_validate_json(row["record_json"]) if row else None

    def get_payment_by_idempotency_key(self, key: str) -> PaymentRecord | None:
        row = self.query_one("SELECT record_json FROM payments WHERE idempotency_key=?", (key,))
        return PaymentRecord.model_validate_json(row["record_json"]) if row else None

    def list_payments(self) -> list[PaymentRecord]:
        rows = self.query_all("SELECT record_json FROM payments ORDER BY created_at")
        return [PaymentRecord.model_validate_json(r["record_json"]) for r in rows]

    def add_payment_event(
        self,
        payment_id: str,
        event_type: str,
        state: PaymentState,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.execute(
            "INSERT INTO payment_events(payment_id,event_type,state,details_json,created_at) VALUES(?,?,?,?,?)",
            (
                payment_id,
                event_type,
                state.value,
                json.dumps(details or {}, sort_keys=True, default=str),
                isoformat_utc(_now()),
            ),
        )

    def payment_events(self, payment_id: str) -> list[dict[str, Any]]:
        rows = self.query_all(
            "SELECT event_type,state,details_json,created_at FROM payment_events "
            "WHERE payment_id=? ORDER BY id",
            (payment_id,),
        )
        return [
            {
                "event_type": row["event_type"],
                "state": row["state"],
                "details": json.loads(row["details_json"]),
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    # ---- booking confirmations ----------------------------------------------

    def save_confirmation(self, payment_id: str, confirmation: BookingConfirmation) -> None:
        self.execute(
            "INSERT INTO booking_confirmations(id,payment_id,journal_id,leg_id,payload_json,created_at) "
            "VALUES(?,?,?,?,?,?) ON CONFLICT(leg_id) DO UPDATE SET "
            "journal_id=excluded.journal_id,payload_json=excluded.payload_json,created_at=excluded.created_at",
            (
                confirmation.id,
                payment_id,
                confirmation.journal_id,
                confirmation.leg_id,
                confirmation.model_dump_json(),
                isoformat_utc(_now()),
            ),
        )

    def get_confirmations(self, payment_id: str | None = None) -> list[BookingConfirmation]:
        if payment_id:
            rows = self.query_all(
                "SELECT payload_json FROM booking_confirmations WHERE payment_id=? ORDER BY leg_id",
                (payment_id,),
            )
        else:
            rows = self.query_all("SELECT payload_json FROM booking_confirmations ORDER BY created_at")
        return [BookingConfirmation.model_validate_json(r["payload_json"]) for r in rows]

    # ---- idempotency ---------------------------------------------------------

    def get_idempotency(self, scope: str, key: str) -> dict[str, Any] | None:
        row = self.query_one(
            "SELECT request_hash,status_code,response_json FROM idempotency WHERE scope=? AND idempotency_key=?",
            (scope, key),
        )
        if not row:
            return None
        return {
            "request_hash": row["request_hash"],
            "status_code": row["status_code"],
            "response": json.loads(row["response_json"]),
        }

    def put_idempotency(
        self, scope: str, key: str, request_hash: str, status_code: int, response: Any
    ) -> None:
        self.execute(
            "INSERT INTO idempotency(scope,idempotency_key,request_hash,status_code,response_json,created_at) "
            "VALUES(?,?,?,?,?,?) ON CONFLICT(scope,idempotency_key) DO UPDATE SET "
            "request_hash=excluded.request_hash,status_code=excluded.status_code,"
            "response_json=excluded.response_json,created_at=excluded.created_at",
            (
                scope,
                key,
                request_hash,
                status_code,
                json.dumps(response, sort_keys=True, default=str),
                isoformat_utc(_now()),
            ),
        )

    # ---- audit ---------------------------------------------------------------

    def add_audit(self, actor_id: str | None, action: str, subject: str, details: dict[str, Any]) -> None:
        self.execute(
            "INSERT INTO audit_log(at,actor_id,action,subject,details_json) VALUES(?,?,?,?,?)",
            (
                isoformat_utc(_now()),
                actor_id,
                action,
                subject,
                json.dumps(details, sort_keys=True, default=str),
            ),
        )

    # ---- quotes --------------------------------------------------------------

    def save_quote(self, quote: FXQuote) -> None:
        payload = quote.model_dump_json()
        self.execute(
            "INSERT INTO fx_quotes(id,transaction_id,status,expires_at,payload_json,created_at) "
            "VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET status=excluded.status, "
            "transaction_id=excluded.transaction_id, expires_at=excluded.expires_at, "
            "payload_json=excluded.payload_json",
            (
                quote.id,
                quote.transaction_id,
                quote.status.value if isinstance(quote.status, QuoteStatus) else quote.status,
                isoformat_utc(quote.expires_at),
                payload,
                isoformat_utc(quote.issued_at),
            ),
        )

    def get_quote(self, quote_id: str) -> FXQuote | None:
        row = self.query_one("SELECT payload_json FROM fx_quotes WHERE id=?", (quote_id,))
        return FXQuote.model_validate_json(row["payload_json"]) if row else None

    def list_quotes(self) -> list[FXQuote]:
        rows = self.query_all("SELECT payload_json FROM fx_quotes ORDER BY created_at")
        return [FXQuote.model_validate_json(r["payload_json"]) for r in rows]

    # ---- actors / accounts / schema helpers ---------------------------------

    def actor_from_token_hash(self, token_hash: str) -> Actor | None:
        row = self.query_one(
            "SELECT a.payload_json FROM api_tokens t JOIN actors a ON a.id=t.actor_id "
            "WHERE t.token_hash=? AND t.revoked_at IS NULL AND a.status='ACTIVE'",
            (token_hash,),
        )
        return Actor.model_validate_json(row["payload_json"]) if row else None

    def mark_account_status(self, account_id: str, status: AccountStatus) -> None:
        account = self.get_account(account_id)
        if not account:
            return
        account.status = status
        self.execute(
            "UPDATE accounts SET status=?, payload_json=? WHERE account_id=?",
            (status.value, account.model_dump_json(), account_id),
        )


def _now():
    from agora.ids import utcnow

    return utcnow()
