"""The release must produce signed updater packages that installed apps accept."""

import base64
import json
import re
from pathlib import Path

import pytest
from check_updater_key import check_signature

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")


def box(key_id: bytes, tail: bytes) -> str:
    """A minisign file as Tauri stores it: base64 around the text, base64 inside it."""
    line = base64.b64encode(b"ED" + key_id + tail).decode()
    return base64.b64encode(f"untrusted comment: test\n{line}\n".encode()).decode()


@pytest.fixture
def config(tmp_path: Path) -> Path:
    path = tmp_path / "tauri.conf.json"
    pubkey = box(b"KEY-ID-1", b"p" * 32)
    path.write_text(json.dumps({"plugins": {"updater": {"pubkey": pubkey}}}), encoding="utf-8")
    return path


def test_signature_from_the_shipped_key_is_accepted(tmp_path: Path, config: Path):
    signature = tmp_path / "probe.sig"
    signature.write_text(box(b"KEY-ID-1", b"s" * 64), encoding="utf-8")
    check_signature(signature, config)


def test_signature_from_another_key_is_refused(tmp_path: Path, config: Path):
    signature = tmp_path / "probe.sig"
    signature.write_text(box(b"KEY-ID-2", b"s" * 64), encoding="utf-8")
    with pytest.raises(ValueError, match="does not match"):
        check_signature(signature, config)


def test_macos_build_includes_the_app_target():
    # Tauri packs FrameFlow.app.tar.gz only when "app" itself is requested; "dmg" alone does not.
    bundles = re.search(r"--bundles (\S+) --target aarch64-apple-darwin", WORKFLOW)
    assert bundles is not None
    assert set(bundles.group(1).split(",")) == {"app", "dmg"}


def test_signing_keys_always_have_a_password():
    # Tauri CLI 2.9.6 creates keys with an empty password but cannot sign with them.
    assert "--password ''" not in WORKFLOW
    assert "secrets.TAURI_SIGNING_PRIVATE_KEY_PASSWORD" in WORKFLOW
    assert WORKFLOW.count('echo "TAURI_SIGNING_PRIVATE_KEY_PASSWORD=') == 2
