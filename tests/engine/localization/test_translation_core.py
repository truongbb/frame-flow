import pytest
from frameflow.domain.localization import ProviderConfig
from frameflow.domain.preset import TranslationProfile
from frameflow.domain.segment import Segment, segment_content_hash
from frameflow.domain.types import new_id
from frameflow.errors import ConfigInvalid
from frameflow.media.localization.budget import (
    count_syllables,
    shortened_target_syllables,
    target_syllables,
)
from frameflow.media.localization.context import SegmentKey, compute_context_stale_ids
from frameflow.media.localization.translation import (
    MAX_SOURCE_CHARS_PER_REQUEST,
    SUPPORTED_PROMPT_REVISIONS,
    build_shorten_request,
    plan_translation_requests,
    relevant_glossary,
    validate_translation_response,
)
from frameflow.providers.base import TranslatedItem, TranslationItem, TranslationRequest
from frameflow.providers.errors import ProviderResponseInvalid

NOW = "2026-12-11T08:00:00.000Z"
CFG = ProviderConfig(
    provider_id="llm-test", role="translation", adapter="fake_llm", model="m1", updated_at=NOW
)
PROFILE = TranslationProfile(provider="llm-test", model="m1", prompt_revision=1, glossary={})
EXT = new_id()
SRC = new_id()


def seg(i, text, start=None, end=None, sid=None):
    start = i * 1000 if start is None else start
    end = start + 900 if end is None else end
    return Segment(
        id=sid or new_id(),
        extraction_id=EXT,
        source_video_id=SRC,
        ordinal=i,
        start_ms=start,
        end_ms=end,
        source_text=text,
        content_hash=segment_content_hash(text, None, start, end, True),
        updated_at=NOW,
    )


@pytest.fixture
def segs10():
    return [seg(i, f"句子{i}") for i in range(10)]


def ids(reqs):
    return [[i.segment_id for i in r.items] for r in reqs]


def test_count_syllables_vietnamese():
    assert count_syllables("Xin chào các bạn, hôm nay 2 người!") == 8
    assert count_syllables("  -- ") == 0


def test_target_syllables_uses_rate_and_floor():
    assert target_syllables(2000, 4.5) == 9 and target_syllables(100, 4.5) == 1


def test_shortened_target_is_strictly_smaller():
    assert shortened_target_syllables(12, raw_ms=3500, available_ms=2850, max_speed=1.2) == 11
    assert shortened_target_syllables(12, raw_ms=9000, available_ms=2000, max_speed=1.2) == 3
    assert shortened_target_syllables(1, raw_ms=9000, available_ms=2000, max_speed=1.2) == 1


def test_chunks_cover_runs_with_two_context_lines_each_side(monkeypatch, segs10):
    # Segment ids must be UUIDs for TranslationItem; map the readable ids through.
    real = [seg(i, s.source_text) for i, s in enumerate(segs10)]
    names = {s.id: f"s{i}" for i, s in enumerate(real)}
    targets = {real[2].id, real[3].id, real[7].id}
    reqs = plan_translation_requests(real, targets, config=CFG, profile=PROFILE, max_segments=30)
    assert [[names[i] for i in r] for r in ids(reqs)] == [["s2", "s3"], ["s7"]]
    assert [c.source_text for c in reqs[0].context_before] == [
        real[0].source_text,
        real[1].source_text,
    ]
    assert [c.source_text for c in reqs[0].context_after] == [
        real[4].source_text,
        real[5].source_text,
    ]
    assert [c.source_text for c in reqs[1].context_after] == [
        real[8].source_text,
        real[9].source_text,
    ]
    assert reqs[0].items[0].target_syllables == target_syllables(900, 4.5)
    assert reqs[0].mode == "translate" and reqs[0].model == "m1" and reqs[0].prompt_revision == 1


def test_chunking_respects_max_segments():
    segs = [seg(i, "字") for i in range(65)]
    reqs = plan_translation_requests(
        segs, {s.id for s in segs}, config=CFG, profile=PROFILE, max_segments=30
    )
    assert [len(r.items) for r in reqs] == [30, 30, 5]
    assert [c.source_text for c in reqs[1].context_before] == ["字", "字"]
    smaller = plan_translation_requests(
        segs, {s.id for s in segs}, config=CFG, profile=PROFILE, max_segments=20
    )
    assert [len(r.items) for r in smaller] == [20, 20, 20, 5]


def test_chunking_respects_source_char_budget():
    long_text = "长" * (MAX_SOURCE_CHARS_PER_REQUEST - 10)
    segs = [
        seg(0, "短"),
        seg(1, long_text),
        seg(2, "长" * (MAX_SOURCE_CHARS_PER_REQUEST + 5)),
        seg(3, "短"),
    ]
    reqs = plan_translation_requests(
        segs, {s.id for s in segs}, config=CFG, profile=PROFILE, max_segments=30
    )
    assert [len(r.items) for r in reqs] == [2, 1, 1]


def test_context_truncated_at_edges():
    segs = [seg(i, f"t{i}") for i in range(3)]
    [req] = plan_translation_requests(
        segs, {segs[0].id}, config=CFG, profile=PROFILE, max_segments=30
    )
    assert req.context_before == [] and [c.source_text for c in req.context_after] == ["t1", "t2"]


def test_glossary_filtered_to_terms_present_and_sorted():
    g = {"王总": "Sếp Vương", "无关": "x", "李": "Lý"}
    assert [e.source for e in relevant_glossary(g, ["王总说", "李先生"])] == ["李", "王总"]
    segs = [seg(0, "前文"), seg(1, "王总你好")]
    profile = PROFILE.model_copy(update={"glossary": g})
    [req] = plan_translation_requests(
        segs, {segs[1].id}, config=CFG, profile=profile, max_segments=30
    )
    assert [(e.source, e.target) for e in req.glossary] == [("王总", "Sếp Vương")]


def test_cache_key_changes_with_neighbor_text_glossary_budget_model_and_prompt_revision():
    segs = [seg(i, f"t{i}") for i in range(5)]
    target = {segs[2].id}

    def key(segments=segs, profile=PROFILE, config=CFG):
        [r] = plan_translation_requests(
            segments, target, config=config, profile=profile, max_segments=30
        )
        return r.request_hash()

    base = key()
    neighbor = list(segs)
    neighbor[1] = seg(1, "改", sid=segs[1].id)
    assert key(segments=neighbor) != base
    assert key(profile=PROFILE.model_copy(update={"glossary": {"t2": "x"}})) != base
    assert key(profile=PROFILE.model_copy(update={"speaking_rate_sps": 6.0})) != base
    assert key(profile=PROFILE.model_copy(update={"model": "m2"})) != base
    default_profile = PROFILE.model_copy(update={"model": "default"})
    assert key(profile=default_profile, config=CFG.model_copy(update={"model": "m2"})) != key(
        profile=default_profile
    )
    longer = list(segs)
    longer[2] = seg(2, "t2", start=2000, end=4000, sid=segs[2].id)
    assert key(segments=longer) != base
    far = list(segs)
    far[4] = seg(4, "远", sid=segs[4].id)
    assert key(segments=far) != base  # within N=2 of segment 2


def test_cache_key_stable_for_identical_state(segs10):
    real = [seg(i, s.source_text, sid=new_id()) for i, s in enumerate(segs10)]
    a = plan_translation_requests(real, {real[3].id}, config=CFG, profile=PROFILE, max_segments=30)
    b = plan_translation_requests(
        list(real), {real[3].id}, config=CFG, profile=PROFILE, max_segments=30
    )
    assert [r.request_hash() for r in a] == [r.request_hash() for r in b]


def test_unsupported_prompt_revision_raises_config_invalid():
    segs = [seg(0, "t")]
    with pytest.raises(ConfigInvalid):
        plan_translation_requests(
            segs,
            {segs[0].id},
            config=CFG,
            profile=PROFILE.model_copy(update={"prompt_revision": 9}),
            max_segments=30,
        )
    assert 1 in SUPPORTED_PROMPT_REVISIONS


def test_shorten_request_carries_current_translation_and_context():
    segs = [seg(i, f"t{i}") for i in range(5)]
    req = build_shorten_request(
        segs, segs[2], current_translation="một hai ba bốn", target=3, config=CFG, profile=PROFILE
    )
    assert req.mode == "shorten" and req.items[0].current_translation == "một hai ba bốn"
    assert req.items[0].target_syllables == 3
    assert [c.source_text for c in req.context_before] == ["t0", "t1"]


A, B, C, X = (new_id() for _ in range(4))
NAMES = {"a": A, "b": B, "c": C, "x": X}


def request_with_items(names):
    return TranslationRequest(
        provider_id="p",
        adapter="fake_llm",
        model=None,
        options={},
        prompt_revision=1,
        mode="translate",
        glossary=[],
        context_before=[],
        items=[
            TranslationItem(segment_id=NAMES[n], source_text="t", target_syllables=1) for n in names
        ],
        context_after=[],
    )


@pytest.mark.parametrize(
    "names,reason",
    [
        (["a", "b"], "missing"),
        (["a", "b", "c", "c"], "duplicate"),
        (["a", "b", "x"], "unexpected"),
        (["b", "a", "c"], "reordered"),
    ],
)
def test_validate_rejects_id_mismatch(names, reason):
    req = request_with_items(["a", "b", "c"])
    with pytest.raises(ProviderResponseInvalid) as e:
        validate_translation_response(
            req, [TranslatedItem(segment_id=NAMES[n], text="t") for n in names]
        )
    assert e.value.code == "TRANSLATION_RESPONSE_INVALID" and e.value.details["reason"] == reason


def test_validate_rejects_blank_text():
    req = request_with_items(["a"])
    with pytest.raises(ProviderResponseInvalid) as e:
        validate_translation_response(req, [TranslatedItem(segment_id=A, text="  ")])
    assert e.value.details["reason"] == "empty_text"


def test_validate_returns_stripped_mapping():
    req = request_with_items(["a"])
    assert validate_translation_response(
        req, [TranslatedItem(segment_id=A, text=" Xin chào ")]
    ) == {A: "Xin chào"}


def KEYS(s):
    return [SegmentKey(c, c.upper()) for c in s]


def test_context_stale_after_text_edit():
    after = [SegmentKey(k.id, "EDITED" if k.id == "c" else k.source_text) for k in KEYS("abcdef")]
    assert compute_context_stale_ids(KEYS("abcdef"), after) == {"a", "b", "d", "e"}


def test_context_stale_after_delete():
    assert compute_context_stale_ids(KEYS("abcdef"), KEYS("abdef")) == {"a", "b", "d", "e"}


def test_context_stale_after_split():
    after = KEYS("ab") + [SegmentKey("c1", "C1"), SegmentKey("c2", "C2")] + KEYS("def")
    assert compute_context_stale_ids(KEYS("abcdef"), after) == {"a", "b", "d", "e"}


def test_context_stale_after_merge():
    after = KEYS("ab") + [SegmentKey("m", "CD")] + KEYS("ef")
    assert compute_context_stale_ids(KEYS("abcdef"), after) == {"a", "b", "e", "f"}


def test_context_stale_after_create_at_end():
    assert compute_context_stale_ids(KEYS("abc"), KEYS("abc") + [SegmentKey("z", "Z")]) == {
        "b",
        "c",
    }


def test_no_change_marks_nothing():
    assert compute_context_stale_ids(KEYS("abc"), KEYS("abc")) == set()


def test_window_parameter():
    after = [SegmentKey(k.id, "E" if k.id == "d" else k.source_text) for k in KEYS("abcdefg")]
    assert compute_context_stale_ids(KEYS("abcdefg"), after, n=1) == {"c", "e"}
