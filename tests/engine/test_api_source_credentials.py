COOKIES = (
    "# Netscape HTTP Cookie File\n"
    ".bilibili.com\tTRUE\t/\tTRUE\t1893456000\tSESSDATA\tsess-value-abc123\n"
)


def test_list_shows_all_platforms_absent(api_client):
    r = api_client.get("/settings/source-credentials")
    assert [(c["platform"], c["present"]) for c in r.json()] == [
        ("bilibili", False),
        ("douyin", False),
        ("rednote", False),
        ("tiktok", False),
        ("facebook", False),
        ("youtube", False),
    ]


def test_put_cookies_returns_status_without_values(api_client):
    r = api_client.put(
        "/settings/source-credentials/bilibili",
        files={"file": ("cookies.txt", COOKIES.encode(), "text/plain")},
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "unverified" and r.json()["present"] is True
    assert "sess-value-abc123" not in r.text
    assert "sess-value-abc123" not in api_client.get("/settings/source-credentials").text


def test_put_invalid_cookies_422(api_client):
    r = api_client.put(
        "/settings/source-credentials/douyin",
        files={"file": ("cookies.txt", COOKIES.encode(), "text/plain")},
    )
    assert r.status_code == 422 and r.json()["code"] == "CREDENTIAL_INVALID"
    assert "file" in r.json()["field_errors"]


def test_put_cookies_for_local_or_unknown_platform_422(api_client):
    for platform in ("local", "vimeo"):
        r = api_client.put(
            f"/settings/source-credentials/{platform}",
            files={"file": ("cookies.txt", COOKIES.encode(), "text/plain")},
        )
        assert r.status_code == 422 and r.json()["code"] == "VALIDATION_FAILED"


def test_put_oversized_cookie_file_422(api_client):
    big = ("#" * 1024 + "\n") * 1100
    r = api_client.put(
        "/settings/source-credentials/bilibili",
        files={"file": ("cookies.txt", big.encode(), "text/plain")},
    )
    assert r.status_code == 422 and r.json()["code"] == "CREDENTIAL_INVALID"


def test_delete_credential_removes_file_and_is_idempotent(api_client, app_data_dir):
    api_client.put(
        "/settings/source-credentials/bilibili",
        files={"file": ("cookies.txt", COOKIES.encode(), "text/plain")},
    )
    assert (app_data_dir / "credentials" / "bilibili.cookies.enc").exists()
    assert api_client.delete("/settings/source-credentials/bilibili").status_code == 204
    assert not (app_data_dir / "credentials" / "bilibili.cookies.enc").exists()
    assert api_client.delete("/settings/source-credentials/bilibili").status_code == 204
    assert api_client.get("/settings/source-credentials").json()[0]["present"] is False
