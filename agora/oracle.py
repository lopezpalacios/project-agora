"""Signed synthetic market data and FX reference-rate observations.

All values in this PoC are synthetic. No public market-data feed is scraped or
redistributed, and no value here is an executable price. Ed25519 signatures make the
provenance of each observation verifiable inside this deployment.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from agora.config import AgoraConfig
from agora.errors import NotFoundError, ValidationError
from agora.ids import canonical_json, isoformat_utc, new_id, parse_utc, utcnow
from agora.models import MarketObservation
from agora.store import Store

FX_DATASET = "fx_reference"
MARKET_DATASET = "market_data"
NAV_DATASET = "fund_nav"


class OracleService:
    def __init__(
        self,
        store: Store,
        config: AgoraConfig,
        *,
        private_key: Ed25519PrivateKey | None = None,
        key_path: str | Path | None = None,
        clock: Callable[[], datetime] = utcnow,
    ):
        self.store = store
        self.config = config
        self.clock = clock
        self._key = private_key or self._load_or_create_key(key_path)
        self._public_key = self._key.public_key()
        self.max_age_seconds = config.oracle.max_age_seconds
        self.outlier_thresholds = {
            FX_DATASET: Decimal("0.05"),
            MARKET_DATASET: Decimal("0.25"),
            NAV_DATASET: Decimal("0.02"),
        }
        self._seed_initial_observations(force_refresh=False)

    @staticmethod
    def _load_or_create_key(key_path: str | Path | None) -> Ed25519PrivateKey:
        if key_path is None:
            return Ed25519PrivateKey.generate()
        path = Path(key_path)
        if path.exists():
            key = serialization.load_pem_private_key(path.read_bytes(), password=None)
            if not isinstance(key, Ed25519PrivateKey):
                raise ValidationError("oracle signing key is not Ed25519")
            return key
        key = Ed25519PrivateKey.generate()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
        path.chmod(0o600)
        return key

    @property
    def public_key_hex(self) -> str:
        return self._public_key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()

    def _sign(self, payload: dict[str, Any]) -> str:
        return self._key.sign(canonical_json(payload).encode("utf-8")).hex()

    @staticmethod
    def _signing_payload(observation: MarketObservation) -> dict[str, Any]:
        payload = observation.model_dump(mode="json", exclude={"signature"})
        return payload

    def verify_signature(self, observation: MarketObservation) -> bool:
        if not observation.signature:
            return False
        try:
            self._public_key.verify(
                bytes.fromhex(observation.signature),
                canonical_json(self._signing_payload(observation)).encode("utf-8"),
            )
            return True
        except (InvalidSignature, ValueError):
            return False

    def _previous(self, dataset: str, instrument: str) -> MarketObservation | None:
        row = self.store.query_one(
            "SELECT payload_json FROM oracle_observations WHERE dataset=? AND instrument=? "
            "ORDER BY observed_at DESC, id DESC LIMIT 1",
            (dataset, instrument),
        )
        return MarketObservation.model_validate_json(row["payload_json"]) if row else None

    def _store(self, observation: MarketObservation) -> None:
        self.store.execute(
            "INSERT INTO oracle_observations(id,dataset,instrument,observed_at,payload_json) VALUES(?,?,?,?,?)",
            (
                new_id("OBS"),
                observation.dataset,
                observation.instrument,
                isoformat_utc(observation.observed_at),
                observation.model_dump_json(),
            ),
        )

    def publish(
        self,
        *,
        dataset: str,
        instrument: str,
        value: str | Decimal,
        unit: str,
        source: str,
        provenance: str,
        kind: str,
        observed_at: datetime | None = None,
        bid: str | Decimal | None = None,
        ask: str | Decimal | None = None,
        allow_outlier: bool = False,
    ) -> MarketObservation:
        observed = observed_at or self.clock()
        try:
            decimal_value = Decimal(str(value))
        except Exception as exc:
            raise ValidationError(f"invalid observation value for {instrument}") from exc
        if decimal_value <= 0:
            raise ValidationError("observation value must be positive")
        if observed.tzinfo is None:
            raise ValidationError("observed_at must be timezone-aware")
        if observed > self.clock() + timedelta(seconds=5):
            raise ValidationError("observation timestamp is in the future")
        previous = self._previous(dataset, instrument)
        if previous and not allow_outlier:
            threshold = self.outlier_thresholds.get(dataset, Decimal("0.2"))
            change = abs(decimal_value - previous.value) / previous.value
            if change > threshold:
                raise ValidationError(
                    "observation rejected by outlier policy",
                    details={
                        "instrument": instrument,
                        "previous": str(previous.value),
                        "candidate": str(decimal_value),
                        "change": str(change),
                        "threshold": str(threshold),
                    },
                )
        observation = MarketObservation(
            dataset=dataset,
            instrument=instrument,
            value=decimal_value,
            unit=unit,
            source=source,
            provenance=provenance,
            kind=kind,
            observed_at=observed,
            received_at=self.clock(),
            bid=Decimal(str(bid)) if bid is not None else None,
            ask=Decimal(str(ask)) if ask is not None else None,
        )
        observation = observation.model_copy(
            update={"signature": self._sign(self._signing_payload(observation))}
        )
        self._store(observation)
        return observation

    def _seed_initial_observations(self, *, force_refresh: bool) -> None:
        now = self.clock()
        for pair, rate in self.config.oracle.reference_rates.items():
            if not force_refresh and self._previous(FX_DATASET, pair):
                continue
            self.publish(
                dataset=FX_DATASET,
                instrument=pair,
                value=rate,
                unit="quote_per_base",
                source="synthetic-config",
                provenance="config/local.json#oracle.reference_rates; synthetic reference, not executable",
                kind="FX_REFERENCE",
                observed_at=now,
            )
        for instrument, value in self.config.oracle.market_data.items():
            if not force_refresh and self._previous(MARKET_DATASET, instrument):
                continue
            self.publish(
                dataset=MARKET_DATASET,
                instrument=instrument,
                value=value,
                unit="index_points" if instrument in {"SPX", "NDX"} else "USD_per_unit",
                source="synthetic-config",
                provenance="config/local.json#oracle.market_data; synthetic, not an executable venue",
                kind="MARKET_REFERENCE_NOT_EXECUTABLE",
                observed_at=now,
            )
        if not force_refresh and self._previous(NAV_DATASET, self.config.fund.id):
            return
        if self.config.fund.valuation_timestamp:
            nav_ts = parse_utc(self.config.fund.valuation_timestamp)
            # Keep the declared valuation timestamp; the fund service reports its age.
            self.publish(
                dataset=NAV_DATASET,
                instrument=self.config.fund.id,
                value=self.config.fund.nav,
                unit="fund_ccy_per_unit",
                source="synthetic-config",
                provenance="config/local.json#fund.nav; synthetic fund NAV",
                kind="FUND_NAV",
                observed_at=nav_ts,
            )

    def refresh_reference_rates(self, *, observed_at: datetime | None = None) -> list[MarketObservation]:
        now = observed_at or self.clock()
        refreshed: list[MarketObservation] = []
        for pair, rate in self.config.oracle.reference_rates.items():
            refreshed.append(
                self.publish(
                    dataset=FX_DATASET,
                    instrument=pair,
                    value=rate,
                    unit="quote_per_base",
                    source="synthetic-config",
                    provenance="config/local.json#oracle.reference_rates; synthetic reference, not executable",
                    kind="FX_REFERENCE",
                    observed_at=now,
                )
            )
        return refreshed

    def latest(self, dataset: str, instrument: str) -> tuple[MarketObservation, float] | None:
        previous = self._previous(dataset, instrument)
        if not previous:
            return None
        age = max(0.0, (self.clock() - previous.observed_at).total_seconds())
        return previous, age

    def get_reference_rate(self, base: str, quote: str, *, allow_stale: bool = False) -> dict[str, Any]:
        if base == quote:
            raise ValidationError("reference rate requires two different currencies")
        direct = self.latest(FX_DATASET, f"{base}/{quote}")
        derived = False
        if not direct:
            reverse = self.latest(FX_DATASET, f"{quote}/{base}")
            if reverse:
                obs, age = reverse
                rate = Decimal("1") / obs.value
                derived = True
            else:
                raise NotFoundError(f"no reference rate for {base}/{quote}")
        else:
            obs, age = direct
            rate = obs.value
        stale = age > self.max_age_seconds
        if stale and not allow_stale:
            raise ValidationError(
                f"reference rate is stale for {base}/{quote}",
                details={"age_seconds": age, "max_age_seconds": self.max_age_seconds},
            )
        if not self.verify_signature(obs):
            raise ValidationError("reference rate signature is invalid")
        return {
            "pair": f"{base}/{quote}",
            "rate": rate,
            "source_observation": obs.instrument,
            "observed_at": obs.observed_at,
            "age_seconds": age,
            "stale": stale,
            "derived_inverse": derived,
            "source": obs.source,
            "provenance": obs.provenance,
        }

    def ensure_fresh_reference_rates(self) -> dict[str, Any]:
        latest = None
        for pair in self.config.oracle.reference_rates:
            found = self.latest(FX_DATASET, pair)
            if found:
                obs, age = found
                if age <= self.max_age_seconds:
                    continue
                latest = obs
        self.refresh_reference_rates()
        return {
            "refreshed": True,
            "source": "synthetic-config",
            "previous": latest.instrument if latest else None,
        }

    def observation_age(self, observation: MarketObservation) -> float:
        return max(0.0, (self.clock() - observation.observed_at).total_seconds())

    def dataset(self, dataset: str) -> list[MarketObservation]:
        rows = self.store.query_all(
            "SELECT payload_json FROM oracle_observations WHERE dataset=? ORDER BY observed_at", (dataset,)
        )
        return [MarketObservation.model_validate_json(r["payload_json"]) for r in rows]
