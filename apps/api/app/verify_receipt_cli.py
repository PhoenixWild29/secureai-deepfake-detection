"""CLI to verify a SecureAI Verify compliance evidence receipt signature.

Usage (from repository root, with the API venv active):

    PYTHONPATH=apps/api python -m app.verify_receipt_cli \\
      --payload-file evidence.json --signature "$SIG" --key-id v1 \\
      --public-key-file attestation.pub.pem

Or pass the signed payload string via --payload. Never claims insurer acceptance.
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import load_pem_public_key

from secureai_shared.verify_evidence import EVIDENCE_TYPE, parse_evidence_payload


def _load_text(path: str | None, inline: str | None, *, label: str) -> str:
    if inline and path:
        raise SystemExit(f"Pass only one of --{label} or --{label}-file")
    if path:
        return Path(path).read_text(encoding="utf-8").strip()
    if inline is not None:
        return inline.strip()
    raise SystemExit(f"--{label} or --{label}-file is required")


def verify_with_public_pem(*, payload: str, signature_b64: str, public_pem: str) -> bool:
    try:
        parse_evidence_payload(payload)
    except (ValueError, json.JSONDecodeError) as exc:
        print(f"invalid evidence payload: {exc}", file=sys.stderr)
        return False
    try:
        public = load_pem_public_key(public_pem.encode("utf-8"))
    except Exception as exc:
        print(f"invalid public key: {exc}", file=sys.stderr)
        return False
    if not isinstance(public, Ed25519PublicKey):
        print("public key must be Ed25519", file=sys.stderr)
        return False
    try:
        raw = base64.b64decode(signature_b64, validate=True)
        public.verify(raw, payload.encode("utf-8"))
    except (InvalidSignature, ValueError):
        return False
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify a SecureAI Verify evidence receipt signature")
    parser.add_argument("--payload", help="Exact signed payload string")
    parser.add_argument("--payload-file", help="File containing the exact signed payload")
    parser.add_argument("--signature", help="Standard base64 Ed25519 signature")
    parser.add_argument("--signature-file", help="File containing the signature")
    parser.add_argument("--public-key", help="PEM public key")
    parser.add_argument("--public-key-file", help="File containing the PEM public key")
    parser.add_argument("--key-id", default=None, help="Optional key id (informational only for this CLI)")
    args = parser.parse_args(argv)

    payload = _load_text(args.payload_file, args.payload, label="payload")
    signature = _load_text(args.signature_file, args.signature, label="signature")
    public_pem = _load_text(args.public_key_file, args.public_key, label="public-key")
    ok = verify_with_public_pem(payload=payload, signature_b64=signature, public_pem=public_pem)
    body = {
        "valid": ok,
        "type": EVIDENCE_TYPE,
        "key_id": args.key_id,
    }
    print(json.dumps(body, separators=(",", ":")))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
