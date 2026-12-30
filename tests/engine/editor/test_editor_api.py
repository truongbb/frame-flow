from uuid import UUID


def test_draft_ass_places_subtitles_inside_source_box(api_client, project_headers, make_active_set):
    source = make_active_set(texts=("one",)).source
    state = api_client.get(f"/sources/{source.id}/editor", headers=project_headers).json()
    response = api_client.post(
        f"/sources/{source.id}/preview/ass",
        headers=project_headers,
        json={
            "segments": [
                {
                    "id": "draft:sample",
                    "start_ms": 0,
                    "end_ms": 1000,
                    "source_text": "字幕",
                    "translated_text": "Phụ đề tiếng Việt mẫu",
                }
            ],
            "subtitle_style": state["render_spec"]["subtitle_style"],
            "transform": state["render_spec"]["transform"],
            "subtitle_box": {"x": 0.1, "y": 0.1, "width": 0.8, "height": 0.15},
        },
    )
    assert response.status_code == 200, response.text
    assert "{\\an5\\pos(" in response.json()["ass"]


def _editor_url(source_id: str) -> str:
    return f"/sources/{source_id}/editor"


def _split_command(segment: dict[str, object]) -> dict[str, object]:
    return {
        "op": "split",
        "id": segment["id"],
        "at_ms": (int(segment["start_ms"]) + int(segment["end_ms"])) // 2,
        "left": {"draft_id": "draft:left", "source_text": "left", "translated_text": "trái"},
        "right": {"draft_id": "draft:right", "source_text": "right", "translated_text": "phải"},
    }


def test_editor_api_get_put_preview_and_draft_ass_round_trip(
    api_client, project_headers, make_active_set
):
    active = make_active_set(texts=("one", "two"))
    source_id = active.source.id
    editor = api_client.get(_editor_url(source_id), headers=project_headers)
    assert editor.status_code == 200, editor.text
    state = editor.json()
    assert state["source_id"] == source_id and len(state["segments"]) == 2

    saved = api_client.put(
        _editor_url(source_id),
        json={
            "expected_editor_revision": state["editor_revision"],
            "expected_active_extraction_id": state["active_extraction_id"],
            "commands": [_split_command(state["segments"][0])],
            "render_spec": state["render_spec"],
        },
        headers=project_headers,
    )
    assert saved.status_code == 200, saved.text
    saved_state = saved.json()["state"]
    id_map = saved.json()["id_map"]
    assert {"draft:left", "draft:right"} == set(id_map)
    assert all(UUID(value).version == 4 for value in id_map.values())
    assert saved_state["editor_revision"] == state["editor_revision"] + 1

    persisted = api_client.get(_editor_url(source_id), headers=project_headers)
    assert persisted.status_code == 200
    persisted_state = persisted.json()
    assert len(persisted_state["segments"]) == 3
    assert all(not segment["id"].startswith("draft:") for segment in persisted_state["segments"])

    manifest = api_client.get(f"/sources/{source_id}/preview", headers=project_headers)
    assert manifest.status_code == 200, manifest.text
    preview = manifest.json()
    assert preview["editor_revision"] == persisted_state["editor_revision"]
    assert preview["subtitle_ass"]

    draft_segments = [
        {
            "id": "draft:left",
            "start_ms": 0,
            "end_ms": 500,
            "source_text": "left",
            "translated_text": "trái",
        },
        {
            "id": "draft:right",
            "start_ms": 500,
            "end_ms": 1000,
            "source_text": "right",
            "translated_text": "phải",
        },
    ]
    ass_body = {
        "segments": draft_segments,
        "subtitle_style": preview["render_spec"]["subtitle_style"],
        "transform": preview["render_spec"]["transform"],
    }
    ass1 = api_client.post(
        f"/sources/{source_id}/preview/ass", json=ass_body, headers=project_headers
    )
    ass2 = api_client.post(
        f"/sources/{source_id}/preview/ass", json=ass_body, headers=project_headers
    )
    assert ass1.status_code == 200 and ass2.status_code == 200
    assert ass1.json()["ass"] == ass2.json()["ass"]
    assert ass1.json()["geometry"] == ass2.json()["geometry"]


def test_editor_api_invalid_save_rolls_back_revision_and_invalid_ass_is_422(
    api_client, app_db, project_headers, make_active_set
):
    active = make_active_set(texts=("one",))
    source_id = active.source.id
    state = api_client.get(_editor_url(source_id), headers=project_headers).json()
    invalid = api_client.put(
        _editor_url(source_id),
        json={
            "expected_editor_revision": state["editor_revision"],
            "expected_active_extraction_id": state["active_extraction_id"],
            "commands": [{"op": "patch", "id": state["segments"][0]["id"], "end_ms": 999999}],
            "render_spec": state["render_spec"],
        },
        headers=project_headers,
    )
    assert invalid.status_code == 422
    after = api_client.get(_editor_url(source_id), headers=project_headers).json()
    assert after["editor_revision"] == state["editor_revision"]
    bad_ass = {
        "segments": [
            {
                "id": "same",
                "start_ms": 0,
                "end_ms": 500,
                "source_text": "a",
                "translated_text": "a",
            },
            {
                "id": "same",
                "start_ms": 500,
                "end_ms": 1000,
                "source_text": "b",
                "translated_text": "b",
            },
        ],
        "subtitle_style": state["render_spec"]["subtitle_style"],
        "transform": state["render_spec"]["transform"],
    }
    assert (
        api_client.post(
            f"/sources/{source_id}/preview/ass", json=bad_ass, headers=project_headers
        ).status_code
        == 422
    )
    assert app_db.connection().in_transaction is False


def test_editor_api_revision_scope_auth_and_origin_guards(
    api_client, unauthenticated_client, project_headers, make_project, make_active_set
):
    active = make_active_set()
    source_id = active.source.id
    body = api_client.get(_editor_url(source_id), headers=project_headers).json()
    stale = api_client.put(
        _editor_url(source_id),
        json={
            "expected_editor_revision": body["editor_revision"] + 1,
            "expected_active_extraction_id": body["active_extraction_id"],
            "commands": [],
            "render_spec": body["render_spec"],
        },
        headers=project_headers,
    )
    assert stale.status_code == 409 and stale.json()["code"] == "REVISION_CONFLICT"
    assert (
        unauthenticated_client.get(_editor_url(source_id), headers=project_headers).status_code
        == 401
    )
    assert (
        api_client.get(
            _editor_url(source_id), headers={**project_headers, "Origin": "https://evil.example"}
        ).status_code
        == 403
    )
    other = make_project()
    other_headers = {"X-FrameFlow-Project": other.id}
    for path in (
        _editor_url(source_id),
        f"/sources/{source_id}/preview",
    ):
        assert api_client.get(path, headers=other_headers).status_code == 404
    ass_body = {
        "segments": [],
        "subtitle_style": body["render_spec"]["subtitle_style"],
        "transform": body["render_spec"]["transform"],
    }
    assert (
        api_client.post(
            f"/sources/{source_id}/preview/ass", json=ass_body, headers=other_headers
        ).status_code
        == 404
    )


def test_editor_save_keeps_the_subtitle_box_mask(api_client, project_headers, make_active_set):
    """Plan B: deleting the subtitle box's linked mask in the editor does not uncover the original."""
    source = make_active_set(texts=("one",)).source
    state = api_client.get(_editor_url(source.id), headers=project_headers).json()
    box = {"x": 0.1, "y": 0.8, "width": 0.8, "height": 0.12}
    spec = {**state["render_spec"], "subtitle_box": box, "masks": []}
    r = api_client.put(
        _editor_url(source.id),
        headers=project_headers,
        json={
            "expected_editor_revision": state["editor_revision"],
            "expected_active_extraction_id": state["active_extraction_id"],
            "commands": [],
            "render_spec": spec,
            "localization_settings": state["localization_settings"],
        },
    )
    assert r.status_code == 200, r.text
    saved = r.json()["state"]["render_spec"]
    assert saved["subtitle_box_mask_id"]
    assert saved["masks"] == [
        {**saved["masks"][0], "id": saved["subtitle_box_mask_id"], "rect": box, "mode": "blur"}
    ]


def _store_keyframes(app_db, extraction_id, keyframes):
    import json

    with app_db.transaction() as tx:
        tx.conn.execute(
            "UPDATE extractions SET confidence_summary_json=? WHERE id=?",
            (json.dumps({"subtitle_keyframes": keyframes}), extraction_id),
        )


def test_subtitle_region_recomputes_the_main_caption_area(
    api_client, project_headers, make_active_set, app_db
):
    source = make_active_set(texts=("one",)).source

    def kf(start, end, y):
        return {
            "start_ms": start,
            "end_ms": end,
            "rect": {"x": 0.3, "y": y, "width": 0.4, "height": 0.04},
        }

    _store_keyframes(
        app_db,
        source.active_extraction_id,
        [kf(0, 3000, 0.71), kf(3000, 3500, 0.49), kf(4000, 9000, 0.712)],
    )
    response = api_client.get(f"/sources/{source.id}/subtitle-region", headers=project_headers)
    assert response.status_code == 200, response.text
    body = response.json()
    box = body["subtitle_box"]
    assert box["y"] < 0.71 and box["y"] + box["height"] > 0.752 and box["width"] >= 0.9
    # The placement box is broad, but older detections still retain the source caption bounds.
    assert [(k["start_ms"], k["end_ms"]) for k in body["keyframes"]] == [(0, 3000), (4000, 9000)]
    assert [k["rect"] for k in body["keyframes"]] == [kf(0, 3000, 0.71)["rect"], kf(4000, 9000, 0.712)["rect"]]


def test_subtitle_region_without_detected_captions_is_not_found(
    api_client, project_headers, make_active_set
):
    source = make_active_set(texts=("one",)).source
    response = api_client.get(f"/sources/{source.id}/subtitle-region", headers=project_headers)
    assert response.status_code == 404
    assert "caption" in response.json()["message"].lower()


def test_detect_subtitle_region_returns_geometry_without_replacing_subtitles(
    api_client, project_headers, make_active_set, monkeypatch
):
    from frameflow.api.schemas.editor import SubtitleRegionResponse
    from frameflow.services.editor import caption_detection

    source = make_active_set(texts=("one", "two")).source
    before = api_client.get(_editor_url(source.id), headers=project_headers).json()
    def detect(_ctx, project, source_id):
        assert source_id == source.id
        assert project.id == source.project_id
        return SubtitleRegionResponse(
            subtitle_box={"x": 0.05, "y": 0.65, "width": 0.9, "height": 0.1},
            keyframes=[],
        )
    monkeypatch.setattr(caption_detection, "detect_caption_region", detect)
    result = api_client.post(f"/sources/{source.id}/subtitle-region/detect", headers=project_headers)
    assert result.status_code == 200, result.text
    assert result.json()["subtitle_box"]["y"] == 0.65
    assert api_client.get(_editor_url(source.id), headers=project_headers).json() == before
