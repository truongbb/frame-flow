import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_tts_local_resolution_keeps_bundled_versions():
    with open(ROOT / "uv.lock", "rb") as fh:
        v = {p["name"]: p["version"] for p in tomllib.load(fh)["package"]}
    assert (
        v["torch"],
        v["torchaudio"],
        v["tokenizers"],
        v["transformers"],
        v["vocos"],
        v["onnxruntime"],
        v["numpy"],
        v["huggingface-hub"],
    ) == ("2.15.0", "2.11.1", "0.23.3", "5.24.1", "0.1.0", "1.32.0", "2.5.5", "1.33.0")
    assert v["soe-vinorm"] == "0.3.2" and "lhotse" in v
    assert "vieneu" not in v and "gradio" not in v


def test_tts_local_declares_vizip_dependencies_and_overrides():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    extra = project["project"]["optional-dependencies"]["tts-local"]
    assert "lhotse>=2.0,<3" in extra and "soe-vinorm==0.3.2" in extra
    overrides = project["tool"]["uv"]["override-dependencies"]
    for pin in ("numpy>=1.26,<3", "onnxruntime>=1.20,<2; sys_platform != 'win32'", "huggingface-hub>=0.33,<2"):
        assert pin in overrides
