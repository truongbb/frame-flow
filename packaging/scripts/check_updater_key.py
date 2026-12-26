"""Refuse a release signed by a key that installed apps do not trust.

Tauri only warns when the signing key and the public key in tauri.conf.json differ. The release
would then succeed, and every installed app would reject the update.
"""

from __future__ import annotations

import argparse
import base64
import json
from pathlib import Path


def key_id(encoded: str) -> bytes:
    """Read the key ID of a Tauri public key or signature: 2 algorithm bytes, then 8 ID bytes."""
    lines = base64.b64decode(encoded.strip(), validate=True).decode("utf-8").splitlines()
    return base64.b64decode(lines[1], validate=True)[2:10]


def check_signature(signature: Path, config: Path) -> None:
    pubkey = json.loads(config.read_text(encoding="utf-8"))["plugins"]["updater"]["pubkey"]
    if key_id(signature.read_text(encoding="utf-8")) != key_id(pubkey):
        raise ValueError("The updater signing key does not match the public key in tauri.conf.json")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--signature", type=Path, required=True)
    parser.add_argument("--config", type=Path, required=True)
    args = parser.parse_args()
    check_signature(args.signature, args.config)


if __name__ == "__main__":
    main()
