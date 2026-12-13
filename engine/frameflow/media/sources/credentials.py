"""Per-platform cookies.txt credentials, encrypted at rest with a keychain-held key.

Plaintext exists only in a per-invocation temp file under <app-data>/tmp/credentials,
deleted when the invocation ends (including cancellation). Orphans left by a crash are
removed by the recovery-only scrub that runs under the worker lock (R18/R22).
"""

from __future__ import annotations

import base64
import os
import re
import secrets
import shutil
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from frameflow.db.connection import Database
from frameflow.db.repositories.source_credentials import (
    delete_source_credential,
    get_source_credential,
    record_credential_result,
    upsert_source_credential,
)
from frameflow.domain.credentials import SourceCredential
from frameflow.domain.enums import CredentialKind, CredentialStatus, Platform
from frameflow.domain.types import new_id
from frameflow.errors import CredentialInvalid, CredentialUnreadable, ErrorCode
from frameflow.logging.redaction import register_secret
from frameflow.security.keystore import KeyStore
from frameflow.tools.locks import LockTimeout, app_data_lock

COOKIE_DOMAINS: Mapping[Platform, tuple[str, ...]] = {
    Platform.bilibili: ("bilibili.com",),
    Platform.douyin: ("douyin.com", "iesdouyin.com"),
    Platform.rednote: ("xiaohongshu.com", "rednote.com", "xhslink.com"),
}
MAX_COOKIE_FILE_BYTES = 1_048_576
KEY_NAME = "source-cookies-key"
MAGIC = b"FFCK1"
# Values this long are registered for process-wide log redaction. Shorter values are
# only scrubbed from the yt-dlp output of the invocation that used them, because a
# process-wide rule for a one- or two-character value would mangle every log line.
GLOBAL_REDACTION_MIN_LEN = 6
LOCK_TIMEOUT_S = 15.0


@dataclass(frozen=True)
class CookieJar:
    text: str  # normalized Netscape file, platform cookies only
    cookie_count: int
    values: tuple[str, ...]


@dataclass(frozen=True)
class TemporaryCookies:
    path: Path
    values: tuple[str, ...]

    def redact(self, text: str) -> str:
        return redact_values(text, self.values)


def redact_values(text: str, values: Sequence[str]) -> str:
    for value in sorted({v for v in values if v}, key=len, reverse=True):
        if len(value) >= GLOBAL_REDACTION_MIN_LEN:
            text = text.replace(value, "[REDACTED]")
        else:
            pattern = r"(?<![A-Za-z0-9_%-])" + re.escape(value) + r"(?![A-Za-z0-9_%-])"
            text = re.sub(pattern, "[REDACTED]", text)
    return text


def parse_cookies_txt(platform: Platform, data: bytes) -> CookieJar:
    if platform not in COOKIE_DOMAINS:
        raise CredentialInvalid(f"Cookies cannot be imported for {platform.value}")
    if not data:
        raise CredentialInvalid("The cookies file is empty")
    if len(data) > MAX_COOKIE_FILE_BYTES:
        raise CredentialInvalid("The cookies file is larger than 1 MB")
    if b"\x00" in data:
        raise CredentialInvalid("The cookies file is not a text file")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise CredentialInvalid("The cookies file is not UTF-8 text") from None
    domains = COOKIE_DOMAINS[platform]
    kept: list[str] = []
    values: list[str] = []
    for number, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped:
            continue
        cookie = line
        if stripped.startswith("#HttpOnly_"):
            cookie = line.lstrip()
        elif stripped.startswith("#"):
            continue
        fields = cookie.rstrip("\r\n").split("\t")
        if len(fields) != 7:
            raise CredentialInvalid(f"Line {number} is not a Netscape cookie line")
        domain, flag, path, secure, expiry, name, value = fields
        if flag not in ("TRUE", "FALSE") or secure not in ("TRUE", "FALSE"):
            raise CredentialInvalid(f"Line {number} is not a Netscape cookie line")
        if not path or not name or not re.fullmatch(r"-?\d+", expiry.strip()):
            raise CredentialInvalid(f"Line {number} is not a Netscape cookie line")
        host = domain.removeprefix("#HttpOnly_").lstrip(".").lower()
        if any(host == d or host.endswith("." + d) for d in domains):
            kept.append("\t".join(fields))
            if value:
                values.append(value)
    if not kept:
        raise CredentialInvalid(f"No {platform.value} cookies found in the file")
    body = "# Netscape HTTP Cookie File\n" + "\n".join(kept) + "\n"
    return CookieJar(text=body, cookie_count=len(kept), values=tuple(values))


def _private_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:  # pragma: no cover - best effort on Windows
        pass
    return path


def credentials_dir(app_data_dir: Path) -> Path:
    return _private_dir(Path(app_data_dir) / "credentials")


def credential_tmp_dir(app_data_dir: Path) -> Path:
    return _private_dir(Path(app_data_dir) / "tmp" / "credentials")


def scrub_credential_tmp(app_data_dir: Path) -> int:
    """Delete every entry in the private temp directory; returns how many were removed."""
    directory = credential_tmp_dir(app_data_dir)
    removed = 0
    for entry in list(directory.iterdir()):
        # A live invocation is owned by a running download; leave it for that process.
        if entry.name.startswith("live-invocation"):
            continue
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry, ignore_errors=True)
        else:
            entry.unlink(missing_ok=True)
        removed += 1
    credential_tmp_dir(app_data_dir)
    return removed


def _stage_private(path: Path, data: bytes) -> Path:
    """O_CREAT|O_EXCL owner-only write of a sibling temp file; the caller publishes it."""
    tmp = path.with_name(f".{path.name}.{new_id()}.tmp")
    fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return tmp


class CredentialStore:
    def __init__(self, db: Database, app_data_dir: Path, keystore: KeyStore) -> None:
        self.db = db
        self.app_data_dir = Path(app_data_dir)
        self.keystore = keystore

    @contextmanager
    def _lock(self) -> Iterator[None]:
        try:
            with app_data_lock(
                credentials_dir(self.app_data_dir) / ".store.lock", timeout_s=LOCK_TIMEOUT_S
            ):
                yield
        except LockTimeout:
            raise CredentialUnreadable("Cookies are busy; try again") from None

    def _rel(self, platform: Platform) -> str:
        return f"credentials/{platform.value}.cookies.enc"

    def _aad(self, platform: Platform) -> bytes:
        return b"frameflow-cookies:" + platform.value.encode()

    def _key(self, *, create: bool) -> bytes | None:
        stored = self.keystore.get(KEY_NAME)
        if stored is None:
            if not create:
                return None
            stored = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii")
            self.keystore.set(KEY_NAME, stored)
        try:
            key = base64.urlsafe_b64decode(stored.encode("ascii"))
        except (ValueError, UnicodeError):
            return None
        return key if len(key) == 32 else None

    def import_cookies(self, platform: Platform, data: bytes) -> SourceCredential:
        platform = Platform(platform)
        jar = parse_cookies_txt(platform, data)
        rel = self._rel(platform)
        with self._lock():
            key = self._key(create=True)
            if key is None:
                raise CredentialUnreadable("The stored encryption key is damaged")
            nonce = secrets.token_bytes(12)
            blob = (
                MAGIC + nonce + AESGCM(key).encrypt(nonce, jar.text.encode(), self._aad(platform))
            )
            target = self.app_data_dir / rel
            staged = _stage_private(target, blob)
            try:
                with self.db.transaction() as tx:
                    credential = upsert_source_credential(
                        tx,
                        SourceCredential(
                            platform=platform,
                            kind=CredentialKind.cookies_txt,
                            encrypted_path=rel,
                            imported_at=tx.now_iso,
                            status=CredentialStatus.unverified,
                        ),
                    )
                    # Publish the blob only once the metadata write succeeded, as the
                    # transaction's last step: a failed import keeps the previous file.
                    os.replace(staged, target)
            finally:
                staged.unlink(missing_ok=True)
            return credential

    def delete(self, platform: Platform) -> bool:
        platform = Platform(platform)
        with self._lock():
            with self.db.transaction() as tx:
                removed = delete_source_credential(tx, platform)
            (self.app_data_dir / self._rel(platform)).unlink(missing_ok=True)
        return removed is not None

    def _decrypt(self, platform: Platform, credential: SourceCredential) -> CookieJar:
        with self._lock():
            key = self._key(create=False)
            path = self.app_data_dir.joinpath(*credential.encrypted_path.split("/"))
            try:
                blob = path.read_bytes()
            except OSError:
                blob = b""
        try:
            if key is None or not blob.startswith(MAGIC) or len(blob) < len(MAGIC) + 12 + 16:
                raise InvalidTag()
            nonce = blob[len(MAGIC) : len(MAGIC) + 12]
            plain = AESGCM(key).decrypt(nonce, blob[len(MAGIC) + 12 :], self._aad(platform))
            return parse_cookies_txt(platform, plain)
        except (InvalidTag, CredentialInvalid):
            raise CredentialUnreadable() from None

    @contextmanager
    def temporary_cookie_file(self, platform: Platform) -> Iterator[TemporaryCookies | None]:
        platform = Platform(platform)
        credential = get_source_credential(self.db.connection(), platform)
        if credential is None:
            yield None
            return
        try:
            jar = self._decrypt(platform, credential)
        except CredentialUnreadable:
            self.record_result(
                platform, success=False, failure_code=ErrorCode.CREDENTIAL_UNREADABLE
            )
            raise
        for value in jar.values:
            if len(value) >= GLOBAL_REDACTION_MIN_LEN:
                register_secret(value)
        path = credential_tmp_dir(self.app_data_dir) / f"{new_id()}.txt"
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as out:
                out.write(jar.text)
            yield TemporaryCookies(path, jar.values)
        finally:
            path.unlink(missing_ok=True)

    def record_result(
        self, platform: Platform, *, success: bool, failure_code: ErrorCode | None = None
    ) -> None:
        with self.db.transaction() as tx:
            if get_source_credential(tx.conn, Platform(platform)) is None:
                return
            record_credential_result(
                tx, Platform(platform), success=success, failure_code=failure_code
            )
