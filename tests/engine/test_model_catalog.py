"""The production model catalog: every entry is pinned and loadable by its adapter."""

import re
from pathlib import Path

from frameflow.media.extraction.backends import default_backend_registry
from frameflow.media.models.catalog import MODEL_CATALOG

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
        if spec.area == "tts":  # loaded by the f5_local provider adapter, not a backend
            assert spec.backend == "f5-tts"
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
