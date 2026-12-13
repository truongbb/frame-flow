"""Pinned model catalog.

Every entry is an exact upstream download: URLs are pinned to an immutable revision and
each SHA-256 was taken from the host's LFS metadata or computed after downloading the
file (2026-12-13). Quality of each model on FrameFlow inputs is still an acceptance item.
Tests use their own fake catalog.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

ModelArea = Literal["ocr", "asr", "separation"]


@dataclass(frozen=True)
class ModelFile:
    rel_path: str
    url: str
    sha256: str
    size_bytes: int


@dataclass(frozen=True)
class ModelSpec:
    model_id: str
    area: ModelArea
    backend: str
    version: str
    files: tuple[ModelFile, ...]
    license: str
    default: bool

    @property
    def size_bytes(self) -> int:
        return sum(f.size_bytes for f in self.files)


_RAPIDOCR = "https://huggingface.co/SWHL/RapidOCR/resolve/1cfba2e90fc938db55889873735088de210cc173"
_WHISPER = (
    "https://huggingface.co/deepdml/faster-whisper-large-v3-turbo-ct2/resolve/"
    "4df90f75321148c3a29a9e2351b7ddf8f5b115a8"
)

MODEL_CATALOG: tuple[ModelSpec, ...] = (
    # PP-OCRv4 Chinese det/rec + mobile v2.0 cls as ONNX: byte-identical to the models
    # bundled in rapidocr-onnxruntime 1.4.4, which Phase 0 ran on the RedNote sample.
    ModelSpec(
        model_id="rapidocr-ppocrv4-zh",
        area="ocr",
        backend="rapidocr",
        version="ppocrv4-onnx-1",
        files=(
            ModelFile(
                "det.onnx",
                f"{_RAPIDOCR}/PP-OCRv4/ch_PP-OCRv4_det_infer.onnx",
                "d2a7720d45a54257208b1e13e36a8479894cb74155a5efe29462512d42f49da9",
                4745517,
            ),
            ModelFile(
                "rec.onnx",
                f"{_RAPIDOCR}/PP-OCRv4/ch_PP-OCRv4_rec_infer.onnx",
                "48fc40f24f6d2a207a2b1091d3437eb3cc3eb6b676dc3ef9c37384005483683b",
                10857958,
            ),
            ModelFile(
                "cls.onnx",
                f"{_RAPIDOCR}/PP-OCRv1/ch_ppocr_mobile_v2.0_cls_infer.onnx",
                "e47acedf663230f8863ff1ab0e64dd2d82b838fceb5957146dab185a89d6215c",
                585532,
            ),
        ),
        license="Apache-2.0",
        default=True,
    ),
    # Whisper large-v3-turbo in CTranslate2 format (MIT). model.bin is byte-identical to
    # the dropbox-dash (formerly mobiuslabsgmbh) conversion of the same OpenAI model.
    ModelSpec(
        model_id="faster-whisper-large-v3-turbo",
        area="asr",
        backend="faster-whisper",
        version="ct2-4df90f7",
        files=(
            ModelFile(
                "model.bin",
                f"{_WHISPER}/model.bin",
                "e76620f83d5f5b69efd3d87e3dc180c1bd21df9fbebacfd4335e5e1efcc018da",
                1617884929,
            ),
            ModelFile(
                "config.json",
                f"{_WHISPER}/config.json",
                "b0253ea6c0d3bea6b1e19e91a02acfd3b53f4467362efcb5a3e6b16c9b3a9b7e",
                2263,
            ),
            ModelFile(
                "preprocessor_config.json",
                f"{_WHISPER}/preprocessor_config.json",
                "7ccc62c6f2765af1f3b46c00c9b5894426835a05021c8b9c01eecb6dfb542711",
                340,
            ),
            ModelFile(
                "tokenizer.json",
                f"{_WHISPER}/tokenizer.json",
                "297b13372ac43916285644fb9687add3cc62ee2a1adb60da3dc25cc94c1871fd",
                2710337,
            ),
            ModelFile(
                "vocabulary.json",
                f"{_WHISPER}/vocabulary.json",
                "c69260f2ab26d659b7c398f9a2b2b48ed0df16c3b47d7326782fd9cba71690c1",
                1068114,
            ),
        ),
        license="MIT",
        default=True,
    ),
    # torchaudio HDEMUCS_HIGH_MUSDB_PLUS checkpoint (the one Phase 0 used). Demucs is MIT;
    # torchaudio publishes no separate licence statement for these weights.
    ModelSpec(
        model_id="hdemucs-high-musdb-plus",
        area="separation",
        backend="torchaudio-hdemucs",
        version="torchaudio-hdemucs_high_trained",
        files=(
            ModelFile(
                "hdemucs_high_trained.pt",
                "https://download.pytorch.org/torchaudio/models/hdemucs_high_trained.pt",
                "a004b2790d73ffeaa535db458a1a79b539dfdbafbccc31f275d07e632ebd7816",
                334697255,
            ),
        ),
        license="MIT (Demucs); weights licence not separately stated by torchaudio",
        default=True,
    ),
)
