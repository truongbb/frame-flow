import pytest
from frameflow.domain.types import new_id

BV = "https://www.bilibili.com/video/BV1GJ411x7h7"


@pytest.fixture
def make_voice_for_batch(app_db, app_data_dir):
    from frameflow.db.repositories.voices import insert_voice
    from frameflow.domain.hashing import sha256_bytes
    from frameflow.domain.voice import Voice

    def make():
        vid = new_id()
        rel = f"voices/{vid}.wav"
        (app_data_dir / "voices").mkdir(parents=True, exist_ok=True)
        (app_data_dir / rel).write_bytes(b"voice-bytes")
        with app_db.transaction() as tx:
            return insert_voice(
                tx,
                Voice(
                    id=vid,
                    name="v",
                    rel_path=rel,
                    sha256=sha256_bytes(b"voice-bytes"),
                    size_bytes=11,
                    transcript="xin chào",
                    created_at=tx.now_iso,
                    updated_at=tx.now_iso,
                ),
            )

    return make


def post_batch(api_client, project, headers, inputs, preset_id=None, **extra):
    body = {"inputs": [{"kind": "url", "value": v} for v in inputs], **extra}
    if preset_id:
        body["preset_id"] = preset_id
    return api_client.post(f"/projects/{project.id}/batches", json=body, headers=headers)


def test_post_batch_returns_201_with_items(api_client, project, project_headers):
    r = post_batch(api_client, project, project_headers, [BV, "nope"])
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["batch"]["input_count"] == 1 and body["batch"]["revision"] == 1
    assert [i["outcome"] for i in body["items"]] == ["created", "rejected"]
    assert body["items"][1]["error_code"] == "SOURCE_REFERENCE_INVALID"


def test_post_batch_with_preset_freezes_it(api_client, project, project_headers, make_preset):
    p = make_preset(name="Frozen")
    r = post_batch(api_client, project, project_headers, [BV], preset_id=p.id)
    assert r.status_code == 201 and r.json()["batch"]["applied_preset"]["name"] == "Frozen"


def test_post_batch_path_project_must_match_header(
    api_client, project, make_project, project_headers
):
    other = make_project()
    r = post_batch(api_client, other, project_headers, [BV])
    assert r.status_code == 404 and r.json()["code"] == "NOT_FOUND"


def test_post_batch_requires_project_header(api_client, project):
    r = api_client.post(
        f"/projects/{project.id}/batches", json={"inputs": [{"kind": "url", "value": BV}]}
    )
    assert r.status_code == 422


def test_post_batch_unknown_preset_404(api_client, project, project_headers):
    r = post_batch(api_client, project, project_headers, [BV], preset_id=new_id())
    assert r.status_code == 404


def test_post_batch_all_rejected_422(api_client, project, project_headers):
    r = post_batch(api_client, project, project_headers, ["nope", "https://evil.com/x"])
    assert r.status_code == 422 and r.json()["code"] == "VALIDATION_FAILED"
    assert len(r.json()["details"]["items"]) == 2


def test_post_batch_rejects_more_than_500_inputs(api_client, project, project_headers):
    r = post_batch(api_client, project, project_headers, [BV] * 501)
    assert r.status_code == 422


def test_get_batch_returns_counts_sources_and_review_states(
    api_client, app_db, project, project_headers, make_job
):
    created = post_batch(
        api_client, project, project_headers, [BV, "https://www.bilibili.com/video/BV1Q541167Qg"]
    ).json()
    first, second = (i["source_id"] for i in created["items"])
    job = make_job(kind="download", source_video_id=first, project_id=project.id, state="running")
    r = api_client.get(f"/batches/{created['batch']['id']}", headers=project_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["batch"]["revision"] >= 1
    states = {s["source"]["id"]: s["review"] for s in body["sources"]}
    assert states[first]["state"] == "processing" and states[first]["job_revision"] == job.revision
    assert states[second]["state"] == "pending" and states[second]["job_id"] is None


def test_get_batch_other_project_404(api_client, make_project, make_batch, project_headers):
    other = make_project()
    b = make_batch(project_id=other.id)
    assert api_client.get(f"/batches/{b.id}", headers=project_headers).status_code == 404


def test_mixed_batch_with_odd_inputs_keeps_valid_items(api_client, project, project_headers):
    """Review r1: one malformed item must not abort the batch with a 500."""
    body = {
        "inputs": [
            {"kind": "url", "value": "https://www.bilibili.com/video/BV1GJ411x7h7?p=²"},
            {"kind": "file", "value": "/tmp/a\u0000b.mp4"},
            {"kind": "url", "value": "https://www.bilibili.com/video/BV1Q541167Qg"},
        ]
    }
    r = api_client.post(f"/projects/{project.id}/batches", json=body, headers=project_headers)
    assert r.status_code == 201, r.text
    assert [i["outcome"] for i in r.json()["items"]] == ["created", "rejected", "created"]


def test_post_batch_voice_override_without_preset_422(api_client, project, project_headers):
    r = post_batch(api_client, project, project_headers, [BV], voice_override={"voice_id": None})
    assert r.status_code == 422


def test_post_batch_voice_override_none_clears_the_preset_voice(
    api_client, project, project_headers, make_preset, make_voice_for_batch
):
    from frameflow.domain.preset import VoiceSettings

    voice = make_voice_for_batch()
    p = make_preset(voice=VoiceSettings(reference_asset_id=voice.id))
    kept = post_batch(api_client, project, project_headers, [BV], preset_id=p.id)
    assert kept.json()["batch"]["applied_preset"]["voice"]["reference_text"] == voice.transcript
    r = post_batch(
        api_client,
        project,
        project_headers,
        ["https://www.bilibili.com/video/BV1Q541167Qg"],
        preset_id=p.id,
        voice_override={"voice_id": None},
    )
    assert r.status_code == 201, r.text
    assert r.json()["batch"]["applied_preset"]["voice"]["reference_artifact_id"] is None
