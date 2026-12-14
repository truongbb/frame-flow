"""F5 Vietnamese on the app's torch/numpy stack (upstream f5-tts 1.2.0); scratch only."""
import json, os, sys, time, hashlib
from pathlib import Path
os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", PYTORCH_ENABLE_MPS_FALLBACK="1")
import numpy as np, soundfile as sf, torch, torchaudio
from omegaconf import OmegaConf
from importlib.resources import files
from f5_tts.model import DiT
from f5_tts.infer.utils_infer import load_model, load_vocoder, infer_batch_process

FEAS = Path("/Users/buibatruong/Documents/Projects/frame-flow/work/feasibility")
ASSETS = Path("/Users/buibatruong/audiobook/model")
OUT = Path(sys.argv[1]); OUT.mkdir(parents=True, exist_ok=True)
device = "mps" if torch.backends.mps.is_available() else "cpu"
cfg = OmegaConf.load(str(files("f5_tts").joinpath("configs/F5TTS_Base.yaml")))
t0 = time.monotonic()
model = load_model(DiT, cfg.model.arch, str(ASSETS / "model_ema.safetensors"), vocab_file=str(ASSETS / "vocab.txt"), device=device)
vocos = Path.home() / ".cache/huggingface/hub/models--charactr--vocos-mel-24khz/snapshots/0feb3fdd929bcd6649e0e7c5a688cf7dd012ef21"
vocoder = load_vocoder(vocoder_name="vocos", is_local=True, local_path=str(vocos), device=device)
load_s = time.monotonic() - t0
_ref, sr = sf.read(str(FEAS / "mac-voice-clone/reference-7.55s.wav"), dtype="float32", always_2d=True)
ref_audio = torch.from_numpy(_ref.T.copy())
ref_text = (FEAS / "mac-voice-clone/reference.txt").read_text().strip() + " "
segments = json.loads((FEAS / "mac-vietnamese-demo/segments.json").read_text())
report = {"numpy": np.__version__, "torch": torch.__version__, "torchaudio": torchaudio.__version__, "device": device, "model_load_s": round(load_s, 2), "segments": []}
for seg in segments[:6]:
    torch.manual_seed(42); t = time.monotonic()
    with torch.inference_mode():
        wav, rate, _ = next(infer_batch_process((ref_audio, sr), ref_text, [seg["translated_text"]], model, vocoder, nfe_step=32, speed=0.65, device=device, progress=None, cross_fade_duration=0.0))
    wav = np.asarray(wav, dtype=np.float32); assert rate == 24000 and wav.size and np.isfinite(wav).all()
    peak = float(np.abs(wav).max()); wav = wav * min(1.0, 0.95 / peak)
    p = OUT / f"{seg['id']:02}-new-stack.wav"; sf.write(str(p), wav, rate, subtype="PCM_16")
    item = {"id": seg["id"], "text": seg["translated_text"], "seconds": round(len(wav) / rate, 3), "gen_s": round(time.monotonic() - t, 2), "rms": round(float(np.sqrt((wav**2).mean())), 4)}
    report["segments"].append(item); print(json.dumps(item, ensure_ascii=False), flush=True)
(OUT / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
print("DONE", json.dumps({k: v for k, v in report.items() if k != "segments"}))
