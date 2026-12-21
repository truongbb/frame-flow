"""The production model catalog: every entry is pinned and loadable by its adapter."""

import re
from pathlib import Path

from frameflow.media.extraction.backends import default_backend_registry
from frameflow.media.models.catalog import MODEL_CATALOG, VIENEU_MODEL_ID, VIZIP_MODEL_ID

SHA = re.compile(r"^[0-9a-f]{64}$")


def test_catalog_entries_are_pinned_https_downloads():
    assert MODEL_CATALOG
    for spec in MODEL_CATALOG:
        assert spec.files and spec.license and spec.version
        rel = [f.rel_path for f in spec.files]
        assert len(rel) == len(set(rel))
        for f in spec.files:
            assert f.url.startswith("https://") and SHA.fullmatch(f.sha256) and f.size_bytes > 0
            assert not Path(f.rel_path).is_absolute() and ".." not in Path(f.rel_path).parts


def test_one_default_per_area_and_every_backend_is_registered():
    registered = default_backend_registry()._entries
    areas = {spec.area for spec in MODEL_CATALOG}
    assert areas == {"ocr", "asr", "separation", "tts"}
    for area in areas:
        assert sum(1 for s in MODEL_CATALOG if s.area == area and s.default) == 1
    for spec in MODEL_CATALOG:
        if spec.area == "tts":  # loaded by a *_local provider adapter, not a backend
            assert spec.backend in {"f5-tts", "vizipvoice", "vieneu"}
            continue
        assert (spec.area, spec.backend) in registered
    assert len({s.model_id for s in MODEL_CATALOG}) == len(MODEL_CATALOG)


def test_rapidocr_entry_provides_the_det_rec_cls_files_the_adapter_expects():
    [ocr] = [s for s in MODEL_CATALOG if s.backend == "rapidocr"]
    assert {Path(f.rel_path).stem for f in ocr.files} == {"det", "rec", "cls"}


def test_faster_whisper_entry_has_the_ctranslate2_layout():
    [asr] = [s for s in MODEL_CATALOG if s.backend == "faster-whisper"]
    assert {f.rel_path for f in asr.files} >= {
        "model.bin",
        "config.json",
        "tokenizer.json",
        "vocabulary.json",
        "preprocessor_config.json",
    }


def _spec(model_id):
    [spec] = [s for s in MODEL_CATALOG if s.model_id == model_id]
    return spec


def test_vizip_and_vieneu_entries_are_pinned():
    vizip, vieneu = _spec(VIZIP_MODEL_ID), _spec(VIENEU_MODEL_ID)
    files = {f.rel_path: f for f in vizip.files}
    ckpt = files["checkpoint-1860000.pt"]
    assert ckpt.sha256 == "d8b78bceaecd3242caae618e37452cdc0fd0c9d5173592b2915ea9317aaf7209"
    assert ckpt.size_bytes == 245595990
    assert {
        "config.json",
        "tokens.txt",
        "vocos/pytorch_model.bin",
        "vocos/config.yaml",
        "vinorm/abbreviation_expander/v0.2/config.json",
        "vinorm/abbreviation_expander/v0.2/scorer.onnx",
        "vinorm/nsw_detector/crf.pkl",
    } <= set(files)
    assert vieneu.runtime == "vieneu" and vieneu.extra_disk_bytes == 700 * 1024**2
    assert all(
        "/resolve/" in f.url and len(f.sha256) == 64 for s in (vizip, vieneu) for f in s.files
    )
    assert (vizip.default, vieneu.default) == (True, False)


def test_f5_is_not_the_default_tts_model():
    [f5] = [s for s in MODEL_CATALOG if s.backend == "f5-tts"]
    assert f5.default is False
    assert f5.runtime is None and f5.extra_disk_bytes == 0
