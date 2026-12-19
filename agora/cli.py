"""Local command-line interface for Project Agora."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from agora.app import AgoraApp, create_app
from agora.dashboard import dashboard_snapshot, render_dashboard_html
from agora.errors import AgoraError

LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _default_db() -> str:
    runtime = Path(os.environ.get("AGORA_RUNTIME_DIR", ".runtime"))
    runtime.mkdir(parents=True, exist_ok=True)
    return str(runtime / "agora.db")


def _open(args) -> AgoraApp:
    db_path = args.db or _default_db()
    key_path = None
    if db_path != ":memory:":
        key_path = str(Path(db_path).resolve().parent / "oracle_ed25519.pem")
    return create_app(config_path=args.config, db_path=db_path, oracle_key_path=key_path)


def cmd_version(_args) -> int:
    from agora import __version__

    print(__version__)
    return 0


def cmd_token_issue(args) -> int:
    app = _open(args)
    try:
        token = app.issue_token(args.actor)
        print(token)
        print(
            f"# bearer token for {args.actor}; store in a local secret store and do not commit it",
            file=sys.stderr,
        )
        return 0
    finally:
        app.close()


def cmd_serve(args) -> int:
    if args.host not in LOOPBACK_HOSTS and not args.allow_non_loopback:
        print(
            "Refusing to bind a non-loopback address without --allow-non-loopback. "
            "This PoC has no production IAM or TLS boundary.",
            file=sys.stderr,
        )
        return 2
    import uvicorn

    from agora.api import create_api

    app = _open(args)
    try:
        uvicorn.run(create_api(app), host=args.host, port=args.port, log_level="info")
    finally:
        app.close()
    return 0


def cmd_reconcile(args) -> int:
    app = _open(args)
    try:
        result = app.reconciliation.run_full(args.actor)
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0 if result["status"] == "MATCHED" else 1
    finally:
        app.close()


def cmd_dashboard(args) -> int:
    app = _open(args)
    try:
        snapshot = dashboard_snapshot(app)
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(render_dashboard_html(snapshot))
        print(f"wrote {output}")
        return 0
    finally:
        app.close()


def cmd_actors(args) -> int:
    app = _open(args)
    try:
        for participant in app.store.list_participants():
            print(f"participant {participant.id}: {participant.name} ({participant.type.value})")
        for actor in app.config.actors:
            print(f"actor {actor.id}: participant={actor.participant_id} roles={','.join(actor.roles)}")
        return 0
    finally:
        app.close()


def cmd_demo(args) -> int:
    # The demo is deliberately forced onto the simulated/low-friction adapters. Real
    # chain execution is exercised by scripts/verify/real-*.py and integration tests.
    previous = {
        "AGORA_TOKEN_ADAPTER": os.environ.get("AGORA_TOKEN_ADAPTER"),
        "AGORA_EVIDENCE_BACKEND": os.environ.get("AGORA_EVIDENCE_BACKEND"),
    }
    os.environ["AGORA_TOKEN_ADAPTER"] = "simulated"
    os.environ["AGORA_EVIDENCE_BACKEND"] = "local"
    app = create_app(db_path=":memory:")
    try:
        from decimal import Decimal

        from agora.models import PaymentInstruction

        def issue(actor, issuer, account, amount, ref):
            return app.deposits.issue(
                actor_id=actor,
                issuer_id=issuer,
                account_id=account,
                amount_minor=amount,
                reference=ref,
            )

        issue("ACT-EUR-OPS", "LE-EUR-BC", "ACC-CORP-A-EUR", 500_000_00, "demo A funding")
        issue("ACT-USD-OPS", "LE-USD-BC", "ACC-CORP-B-USD", 500_000_00, "demo B funding")
        issue("ACT-CHF-OPS", "LE-CHF-BC", "ACC-CORP-C-CHF", 500_000_00, "demo C funding")
        issue("ACT-USD-OPS", "LE-USD-BC", "ACC-FX-LP-USD", 500_000_00, "demo LP USD")
        payment = app.payments.submit(
            PaymentInstruction(
                transaction_id="DEMO-SAME-CCY-1",
                originating_corporate="CORP-A",
                originating_legal_entity="LE-CORP-A",
                source_currency="EUR",
                source_amount=Decimal("100000.00"),
                beneficiary_corporate="CORP-D",
                beneficiary_legal_entity="LE-CORP-D",
                delivery_currency="EUR",
                conversion_preference="ORIGINAL_CURRENCY",
                payment_reference="DEMO INVOICE 1",
            ),
            "ACT-CORP-A",
        )
        fx = app.payments.submit(
            PaymentInstruction(
                transaction_id="DEMO-FX-1",
                originating_corporate="CORP-A",
                originating_legal_entity="LE-CORP-A",
                source_currency="EUR",
                source_amount=Decimal("50000.00"),
                beneficiary_corporate="CORP-B",
                beneficiary_legal_entity="LE-CORP-B",
                delivery_currency="USD",
                conversion_preference="CONVERT",
                payment_reference="DEMO FX 1",
            ),
            "ACT-CORP-A",
        )
        accepted = app.payments.accept_quote(fx.payment.id, fx.quote.id, "ACT-CORP-A")
        recon = app.reconciliation.run_full("ACT-AUDITOR")
        print(
            json.dumps(
                {
                    "environment": "local-simulated",
                    "same_currency_payment": payment.payment.state.value,
                    "fx_payment": accepted.payment.state.value,
                    "fx_delivery_amount_minor": accepted.payment.delivery_amount_minor,
                    "reconciliation": recon["status"],
                    "note": "SIMULATED token adapter and local simulated evidence. Not Paladin or EAS.",
                },
                indent=2,
            )
        )
        return 0 if recon["status"] == "MATCHED" else 1
    finally:
        app.close()
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agora", description="Project Agora local control plane")
    parser.add_argument("--config", default=None, help="path to config JSON")
    parser.add_argument("--db", default=None, help="SQLite DB path (default .runtime/agora.db)")
    sub = parser.add_subparsers(dest="command", required=True)

    version = sub.add_parser("version")
    version.set_defaults(func=cmd_version)

    token = sub.add_parser("token", help="issue a local API bearer token")
    token_sub = token.add_subparsers(dest="token_command", required=True)
    token_issue = token_sub.add_parser("issue")
    token_issue.add_argument("actor")
    token_issue.set_defaults(func=cmd_token_issue)

    serve = sub.add_parser("serve", help="run the localhost API")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument(
        "--allow-non-loopback",
        action="store_true",
        help="explicitly allow binding outside loopback (container/private-network use only)",
    )
    serve.set_defaults(func=cmd_serve)

    reconcile = sub.add_parser("reconcile", help="run a full reconciliation")
    reconcile.add_argument("--actor", default="ACT-AUDITOR")
    reconcile.set_defaults(func=cmd_reconcile)

    dashboard = sub.add_parser("dashboard", help="write a static operational dashboard snapshot")
    dashboard.add_argument("--output", default="out/dashboard.html")
    dashboard.set_defaults(func=cmd_dashboard)

    actors = sub.add_parser("actors", help="list configured actors")
    actors.set_defaults(func=cmd_actors)

    demo = sub.add_parser("demo", help="run the in-memory simulated demonstration")
    demo.set_defaults(func=cmd_demo)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except AgoraError as exc:
        print(json.dumps({"error": exc.as_dict()}, indent=2), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
