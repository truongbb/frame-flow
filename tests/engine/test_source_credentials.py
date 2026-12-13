import os
import stat
import threading

import pytest
from frameflow.db.repositories.source_credentials import get_source_credential
from frameflow.domain.enums import Platform
from frameflow.errors import CredentialInvalid, CredentialUnreadable, ErrorCode
from frameflow.logging.redaction import redact
from frameflow.media.sources.credentials import (
    KEY_NAME,
    MAX_COOKIE_FILE_BYTES,
    CredentialStore,
    parse_cookies_txt,
    redact_values,
    scrub_credential_tmp,
)

COOKIES = (
    "# Netscape HTTP Cookie File\n"
    ".bilibili.com\tTRUE\t/\tTRUE\t1893456000\tSESSDATA\tsess-value-abc123\n"
    "#HttpOnly_.bilibili.com\tTRUE\t/\tTRUE\t1893456000\tbili_jct\tjct-value-def456\n"
    ".example.com\tTRUE\t/\tFALSE\t1893456000\tother\tother-value-zzz999\n"
)
DOUYIN = (
    ".douyin.com\tTRUE\t/\tTRUE\t1893456000\tsessionid\tdy-session-777888\n"
    ".douyin.com\tTRUE\t/\tTRUE\t1893456000\tflag\t1\n"
)
REDNOTE = ".xiaohongshu.com\tTRUE\t/\tTRUE\t1893456000\tweb_session\trn-session-555666\n"


@pytest.fixture
def store(app_db, app_data_dir, keystore):
    return CredentialStore(app_db, app_data_dir, keystore)


def test_parse_cookies_txt_keeps_only_platform_domains():
    jar = parse_cookies_txt(Platform.bilibili, COOKIES.encode())
    assert jar.cookie_count == 2 and "other-value-zzz999" not in jar.text
    assert set(jar.values) == {"sess-value-abc123", "jct-value-def456"}
    assert "#HttpOnly_.bilibili.com" in jar.text


def test_parse_rednote_and_bom():
    jar = parse_cookies_txt(Platform.rednote, b"\xef\xbb\xbf" + REDNOTE.encode())
    assert jar.cookie_count == 1 and jar.values == ("rn-session-555666",)


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"\x89PNG\r\n\x1a\n",
        b"hello world\n",
        COOKIES.replace("bilibili", "youtube").encode(),
        b"#" * (MAX_COOKIE_FILE_BYTES + 1),
        b".bilibili.com\tTRUE\t/\n",
        b".bilibili.com\tMAYBE\t/\tTRUE\t1\tn\tv\n",
        b".bilibili.com\tTRUE\t/\tTRUE\tsoon\tn\tv\n",
        b"\xff\xfe\x00b",
    ],
)
def test_parse_cookies_txt_rejections(data):
    with pytest.raises(CredentialInvalid) as e:
        parse_cookies_txt(Platform.bilibili, data)
    assert e.value.code == ErrorCode.CREDENTIAL_INVALID and "file" in e.value.field_errors


def test_malformed_line_reports_number_not_content():
    with pytest.raises(CredentialInvalid) as e:
        parse_cookies_txt(Platform.bilibili, b"# c\n.bilibili.com\tsecret-ish-token\n")
    assert "Line 2" in e.value.message and "secret-ish-token" not in e.value.message


def test_local_platform_rejected():
    with pytest.raises(CredentialInvalid):
        parse_cookies_txt(Platform.local, COOKIES.encode())


def test_import_encrypts_file_and_never_stores_plaintext(store, app_data_dir):
    cred = store.import_cookies(Platform.bilibili, COOKIES.encode())
    blob = (app_data_dir / cred.encrypted_path).read_bytes()
    assert blob.startswith(b"FFCK1") and b"sess-value-abc123" not in blob
    assert cred.status == "unverified" and cred.encrypted_path == "credentials/bilibili.cookies.enc"
    assert b"sess-value-abc123" not in (app_data_dir / "frameflow.db").read_bytes()
    if os.name == "posix":
        assert stat.S_IMODE((app_data_dir / cred.encrypted_path).stat().st_mode) == 0o600


def test_temporary_cookie_file_is_owner_only_and_deleted_after_use(store, app_data_dir):
    store.import_cookies(Platform.bilibili, COOKIES.encode())
    with store.temporary_cookie_file(Platform.bilibili) as tmp:
        p = tmp.path
        assert p.parent == app_data_dir / "tmp" / "credentials"
        assert "sess-value-abc123" in p.read_text()
        if os.name == "posix":
            assert stat.S_IMODE(p.stat().st_mode) == 0o600
    assert not p.exists()
    with pytest.raises(RuntimeError), store.temporary_cookie_file(Platform.bilibili) as tmp2:
        raise RuntimeError
    assert not tmp2.path.exists()


def test_temporary_cookie_file_registers_values_for_redaction(store):
    store.import_cookies(Platform.bilibili, COOKIES.encode())
    with store.temporary_cookie_file(Platform.bilibili):
        pass
    assert "sess-value-abc123" not in redact("x sess-value-abc123 y")


def test_cookie_values_of_lengths_one_to_five_are_redacted_from_invocation_output(store):
    store.import_cookies(Platform.douyin, DOUYIN.encode())
    with store.temporary_cookie_file(Platform.douyin) as tmp:
        echoed = "debug cookie flag value 1\nERROR: HTTP Error 412 dy-session-777888"
        scrubbed = tmp.redact(echoed)
    assert " 1\n" not in scrubbed and "dy-session-777888" not in scrubbed
    # Short values never poison process-wide redaction of unrelated text.
    assert (
        redact("HTTP Error 412 at 2026-12-11T10:01:00Z") == "HTTP Error 412 at 2026-12-11T10:01:00Z"
    )
    assert "412" in scrubbed


def test_redact_values_whole_token_for_short_values():
    assert redact_values("a=ab x ab1", ["ab"]) == "a=[REDACTED] x ab1"


def test_temporary_cookie_file_none_without_credential(store):
    with store.temporary_cookie_file(Platform.douyin) as tmp:
        assert tmp is None


def test_concurrent_first_imports_share_one_encryption_key(store, keystore):
    errors = []

    def run(platform, text):
        try:
            store.import_cookies(platform, text.encode())
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [
        threading.Thread(target=run, args=(Platform.bilibili, COOKIES)),
        threading.Thread(target=run, args=(Platform.douyin, DOUYIN)),
        threading.Thread(target=run, args=(Platform.rednote, REDNOTE)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == [] and keystore.get(KEY_NAME)
    for platform in (Platform.bilibili, Platform.douyin, Platform.rednote):
        with store.temporary_cookie_file(platform) as tmp:
            assert tmp is not None and tmp.path.read_text().startswith("# Netscape")


def test_recovery_scrub_removes_orphaned_cookie_files(app_data_dir):
    d = app_data_dir / "tmp" / "credentials"
    d.mkdir(parents=True, exist_ok=True)
    (d / "left.txt").write_text("SESSDATA=x")
    (d / "sub").mkdir()
    assert scrub_credential_tmp(app_data_dir) == 2 and list(d.iterdir()) == []


@pytest.mark.parametrize("damage", ["missing_key", "tampered", "missing_file", "bad_magic"])
def test_unreadable_credential_raises_and_marks_failing(
    store, keystore, app_db, app_data_dir, damage
):
    cred = store.import_cookies(Platform.bilibili, COOKIES.encode())
    path = app_data_dir / cred.encrypted_path
    if damage == "missing_key":
        keystore.delete(KEY_NAME)
    elif damage == "tampered":
        data = bytearray(path.read_bytes())
        data[-1] ^= 0x01
        path.write_bytes(bytes(data))
    elif damage == "missing_file":
        path.unlink()
    else:
        path.write_bytes(b"XXXXX" + path.read_bytes()[5:])
    with pytest.raises(CredentialUnreadable), store.temporary_cookie_file(Platform.bilibili):
        pass
    c = get_source_credential(app_db.connection(), Platform.bilibili)
    assert c.status == "failing" and c.last_failure_code == "CREDENTIAL_UNREADABLE"
    tmp_dir = app_data_dir / "tmp" / "credentials"
    assert not tmp_dir.exists() or list(tmp_dir.iterdir()) == []


def test_reimport_replaces_file_and_resets_status(store, app_db):
    store.import_cookies(Platform.bilibili, COOKIES.encode())
    store.record_result(
        Platform.bilibili, success=False, failure_code=ErrorCode.SOURCE_AUTH_REQUIRED
    )
    cred = store.import_cookies(Platform.bilibili, COOKIES.encode())
    assert cred.status == "unverified" and cred.last_failure_code is None


def test_record_result_updates_status(store, app_db):
    store.import_cookies(Platform.bilibili, COOKIES.encode())
    store.record_result(Platform.bilibili, success=True)
    c = get_source_credential(app_db.connection(), Platform.bilibili)
    assert c.status == "working" and c.last_success_at is not None
    store.record_result(
        Platform.bilibili, success=False, failure_code=ErrorCode.SOURCE_AUTH_REQUIRED
    )
    c = get_source_credential(app_db.connection(), Platform.bilibili)
    assert c.status == "failing" and c.last_failure_code == "SOURCE_AUTH_REQUIRED"
    store.record_result(Platform.douyin, success=True)  # no credential: ignored


def test_delete_removes_file_and_row(store, app_data_dir):
    cred = store.import_cookies(Platform.bilibili, COOKIES.encode())
    assert store.delete(Platform.bilibili) is True
    assert not (app_data_dir / cred.encrypted_path).exists()
    assert store.delete(Platform.bilibili) is False


def _failing_upsert(monkeypatch):
    from frameflow.media.sources import credentials as module

    def boom(*args, **kwargs):
        raise RuntimeError("metadata write failed")

    monkeypatch.setattr(module, "upsert_source_credential", boom)


def test_failed_first_import_leaves_no_encrypted_file(store, app_data_dir, monkeypatch, app_db):
    _failing_upsert(monkeypatch)
    with pytest.raises(RuntimeError):
        store.import_cookies(Platform.bilibili, COOKIES.encode())
    assert get_source_credential(app_db.connection(), Platform.bilibili) is None
    assert not (app_data_dir / "credentials" / "bilibili.cookies.enc").exists()
    leftovers = [p.name for p in (app_data_dir / "credentials").iterdir() if p.suffix == ".tmp"]
    assert leftovers == []


def test_failed_replacement_import_keeps_previous_cookies(store, app_data_dir, monkeypatch, app_db):
    store.import_cookies(Platform.bilibili, COOKIES.encode())
    path = app_data_dir / "credentials" / "bilibili.cookies.enc"
    before = path.read_bytes()
    replacement = ".bilibili.com\tTRUE\t/\tTRUE\t1893456000\tSESSDATA\tnew-value-999000\n"
    _failing_upsert(monkeypatch)
    with pytest.raises(RuntimeError):
        store.import_cookies(Platform.bilibili, replacement.encode())
    assert path.read_bytes() == before
    with store.temporary_cookie_file(Platform.bilibili) as tmp:
        assert "sess-value-abc123" in tmp.path.read_text()
