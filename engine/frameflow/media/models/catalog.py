"""Pinned model catalog.

Every entry is an exact upstream download: URLs are pinned to an immutable revision and
each SHA-256 was taken from the host's LFS metadata or computed after downloading the
file (2026-12-13). Quality of each model on FrameFlow inputs is still an acceptance item.
Tests use their own fake catalog.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

ModelArea = Literal["ocr", "asr", "separation", "tts"]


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
    runtime: str | None = None
    extra_disk_bytes: int = 0

    @property
    def size_bytes(self) -> int:
        return sum(f.size_bytes for f in self.files)


_RAPIDOCR = "https://huggingface.co/SWHL/RapidOCR/resolve/1cfba2e90fc938db55889873735088de210cc173"
_F5_VIVOICE = (
    "https://huggingface.co/hynt/F5-TTS-Vietnamese-ViVoice/resolve/"
    "57ebac495a15cbbe7f8eff2f7e42df5320995105"
)
_VOCOS = (
    "https://huggingface.co/charactr/vocos-mel-24khz/resolve/"
    "0feb3fdd929bcd6649e0e7c5a688cf7dd012ef21"
)
F5_MODEL_ID = "f5-tts-vi-vivoice"
VIZIP_MODEL_ID = "vizipvoice-vi"
VIENEU_MODEL_ID = "vieneu-tts-v3-turbo"
_VIZIP = (
    "https://huggingface.co/contextboxai/ViZipvoice/resolve/"
    "7903dcb99d5a17c2e59a0ef5f7db32de4bed357b"
)
_VINORM = (
    "https://huggingface.co/vinhdq842/soe-vinorm/resolve/cb9705bd465a4e60d75c2e267dd1f846cd0ad9cb"
)
_VIENEU = (
    "https://huggingface.co/pnnbao-ump/VieNeu-TTS-v3-Turbo/resolve/"
    "b5daee790bf7f94da74232259b4d8388dd2b80a7"
)
_MOSS_CODEC = (
    "https://huggingface.co/OpenMOSS-Team/MOSS-Audio-Tokenizer-Nano-ONNX/resolve/"
    "ceff0d0749bfb3fa2d61149794ec6feef0d1e1ae"
)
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
    # F5-TTS Vietnamese (ViVoice fine-tune, CC-BY-NC-SA-4.0: personal, non-commercial use) with
    # the Vocos 24 kHz mel vocoder (MIT). model_last.pt carries the EMA weights the feasibility
    # run accepted (364/364 tensors equal); the repository's config.json is byte-identical to
    # the accepted vocab.txt and is stored under that name. Vocos files live under vocos/.
    ModelSpec(
        model_id=F5_MODEL_ID,
        area="tts",
        backend="f5-tts",
        version="vivoice-57ebac4",
        files=(
            ModelFile(
                "model_last.pt",
                f"{_F5_VIVOICE}/model_last.pt",
                "b57eccca05a7b9e31d672efd6796de842208574e1fef8e068794428dd9771371",
                1348597231,
            ),
            ModelFile(
                "vocab.txt",
                f"{_F5_VIVOICE}/config.json",
                "031ab4b5cab593dfba597551159b7d6594f2cb6acf2fabf5897d56c3e695d2ea",
                11337,
            ),
            ModelFile(
                "vocos/pytorch_model.bin",
                f"{_VOCOS}/pytorch_model.bin",
                "97ec976ad1fd67a33ab2682d29c0ac7df85234fae875aefcc5fb215681a91b2a",
                54365991,
            ),
            ModelFile(
                "vocos/config.yaml",
                f"{_VOCOS}/config.yaml",
                "da9033922f969a47f0c160010226919e59f27761fd5066f3828d46de6650b0fc",
                461,
            ),
        ),
        license="CC-BY-NC-SA-4.0 (F5-TTS-Vietnamese-ViVoice weights, non-commercial); MIT (Vocos)",
        default=False,
    ),
    # ViZipVoice (ZipVoice flow-matching fine-tune for Vietnamese) with the Vocos 24 kHz vocoder
    # and the soe-vinorm text-normalisation models. Default voice-clone engine.
    ModelSpec(
        model_id=VIZIP_MODEL_ID,
        area="tts",
        backend="vizipvoice",
        version="vizip-7903dcb",
        files=(
            ModelFile(
                "checkpoint-1860000.pt",
                f"{_VIZIP}/checkpoint-1860000.pt",
                "d8b78bceaecd3242caae618e37452cdc0fd0c9d5173592b2915ea9317aaf7209",
                245595990,
            ),
            ModelFile(
                "config.json",
                f"{_VIZIP}/config.json",
                "51ceecd4492af00cb4474f791becdc67b76937156cfdf15c3bf8b67474169a0b",
                1463,
            ),
            ModelFile(
                "tokens.txt",
                f"{_VIZIP}/tokens.txt",
                "64683ba389911a7576bcd32a37fcfa658f3e4fd14c721065b202d44ed63267c7",
                1600,
            ),
            ModelFile(
                "vocos/pytorch_model.bin",
                f"{_VOCOS}/pytorch_model.bin",
                "97ec976ad1fd67a33ab2682d29c0ac7df85234fae875aefcc5fb215681a91b2a",
                54365991,
            ),
            ModelFile(
                "vocos/config.yaml",
                f"{_VOCOS}/config.yaml",
                "da9033922f969a47f0c160010226919e59f27761fd5066f3828d46de6650b0fc",
                461,
            ),
            ModelFile(
                "vinorm/abbreviation_expander/v0.2/config.json",
                f"{_VINORM}/abbreviation_expander/v0.2/config.json",
                "6f3ccd58c231e689b18a23894315db4a1f1a96f3e70ba409e9ac0189754aab53",
                84384,
            ),
            ModelFile(
                "vinorm/abbreviation_expander/v0.2/scorer.onnx",
                f"{_VINORM}/abbreviation_expander/v0.2/scorer.onnx",
                "ee395aacb9525bb043ebe1f28f230900ab449d01b7f2449451f7c29f23575de4",
                3519480,
            ),
            ModelFile(
                "vinorm/nsw_detector/crf.pkl",
                f"{_VINORM}/nsw_detector/crf.pkl",
                "d51161b768183f51937009d31c5d5788e113cefe6eeb652282c997f1e3061b6e",
                791570,
            ),
        ),
        license=(
            "Apache-2.0 (ViZipVoice weights, from k2-fsa/ZipVoice); MIT (Vocos); "
            "MIT (soe-vinorm models)"
        ),
        default=True,
    ),
    # VieNeu-TTS v3 Turbo (ONNX) with the MOSS audio tokenizer codec. Runs in an isolated
    # runtime (its libraries never enter runtime-packages), hence runtime/extra_disk_bytes.
    ModelSpec(
        model_id=VIENEU_MODEL_ID,
        area="tts",
        backend="vieneu",
        version="v3turbo-b5daee7",
        files=(
            ModelFile(
                "onnx_update/vieneu_prefill.onnx",
                f"{_VIENEU}/onnx_update/vieneu_prefill.onnx",
                "27f8b064f6b57b5448e95d095f1959588c005d614678045c2b97ecccf3b7a0f7",
                324499,
            ),
            ModelFile(
                "onnx_update/vieneu_decode_step.onnx",
                f"{_VIENEU}/onnx_update/vieneu_decode_step.onnx",
                "bedc379cea61ea5d616312750d95ad3924e055856662d19187a889a5edc24ceb",
                306134,
            ),
            ModelFile(
                "onnx_update/vieneu_acoustic_cached.onnx",
                f"{_VIENEU}/onnx_update/vieneu_acoustic_cached.onnx",
                "f631e3387c788c3d8b9a5ac5df94952af5bc4c4d1049ff8a751e76a246fff2d4",
                7207223,
            ),
            ModelFile(
                "onnx_update/vieneu_backbone_shared.data",
                f"{_VIENEU}/onnx_update/vieneu_backbone_shared.data",
                "c7c072193db33d0542457e2612c7272c44c4279d1cafaf0aa4c379964911db2f",
                415319040,
            ),
            ModelFile(
                "onnx_update/vieneu_v3_heads.npz",
                f"{_VIENEU}/onnx_update/vieneu_v3_heads.npz",
                "fb22484baa424bbb775133a6e5f0d00d6299b2b256fbe3312a864b85b9aed01e",
                52219622,
            ),
            ModelFile(
                "onnx_update/config.json",
                f"{_VIENEU}/onnx_update/config.json",
                "17d89d414ee302a82db7b330bf57b4cdf8541569392119c81f552178cafcb79b",
                2152,
            ),
            ModelFile(
                "onnx_update/tokenizer.json",
                f"{_VIENEU}/onnx_update/tokenizer.json",
                "6cc6bcbe380b8c37bd9f2514e37c5dfa3e00e122c6e3125dae5c4afe48e39158",
                22320,
            ),
            ModelFile(
                "speaker_encoder.onnx",
                f"{_VIENEU}/speaker_encoder.onnx",
                "a6ac6a63997761ae2997373e2ee1c47040854b4b759ea41ec48e4e42df0f4d73",
                28303423,
            ),
            ModelFile(
                "denoiser.onnx",
                f"{_VIENEU}/denoiser.onnx",
                "b7621953291cfe05e695a9c0ff4255aa2f93239fc17c26627e18b7b6b8f72f0b",
                42661414,
            ),
            ModelFile(
                "codec/moss_audio_tokenizer_decode_full.onnx",
                f"{_MOSS_CODEC}/moss_audio_tokenizer_decode_full.onnx",
                "0fbbafe3fd4afa2a019af5c5ced204af6e2d1db044fa40f021525d2aee95b4ac",
                681902,
            ),
            ModelFile(
                "codec/moss_audio_tokenizer_decode_shared.data",
                f"{_MOSS_CODEC}/moss_audio_tokenizer_decode_shared.data",
                "e69d52e0f4e84ca27850557ee54face46632d3a5a16c89bd246c7c408466dcad",
                44198912,
            ),
            ModelFile(
                "codec/moss_audio_tokenizer_decode_step.onnx",
                f"{_MOSS_CODEC}/moss_audio_tokenizer_decode_step.onnx",
                "9527c86a29e1837edec1f74db57d5eeaadb3a715af3382703566460afed25855",
                351400,
            ),
            ModelFile(
                "codec/moss_audio_tokenizer_encode.onnx",
                f"{_MOSS_CODEC}/moss_audio_tokenizer_encode.onnx",
                "eadea4a645abdcf98714c7aead122ee2ce7da6e080f9f80b977cd1ca8e19473a",
                815775,
            ),
            ModelFile(
                "codec/moss_audio_tokenizer_encode.data",
                f"{_MOSS_CODEC}/moss_audio_tokenizer_encode.data",
                "aa751265b2bab2887eac224484546b194875aa7494b607115439b3dc6b228a2c",
                44507136,
            ),
            ModelFile(
                "codec/codec_browser_onnx_meta.json",
                f"{_MOSS_CODEC}/codec_browser_onnx_meta.json",
                "3e291c883bb7d11ff2fe8e964e3e495519760358859f35c951254c7741592731",
                17036,
            ),
        ),
        license="Apache-2.0 (VieNeu-TTS v3 Turbo); Apache-2.0 (MOSS-Audio-Tokenizer-Nano)",
        default=False,
        runtime="vieneu",
        extra_disk_bytes=700 * 1024**2,
    ),
)
