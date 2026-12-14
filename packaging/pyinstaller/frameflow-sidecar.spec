import json
import os
from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

block_cipher = None
hiddenimports = collect_submodules("uvicorn") + collect_submodules("websockets")
datas = collect_data_files("frameflow", includes=["db/migrations/*.sql", "media/render/fonts/*"])
binaries = []
backend_packages = {"ocr": ("rapidocr_onnxruntime", "onnxruntime", "cv2", "numpy"), "asr": ("faster_whisper", "ctranslate2"), "separation": ("torch", "torchaudio"), "providers": (), "tts-local": ("f5_tts", "vocos", "x_transformers", "torchdiffeq", "ema_pytorch")}
for extra in json.loads(os.environ.get("FRAMEFLOW_BUILD_EXTRAS", "[]")):
    for pkg in backend_packages[extra]:
        d, b, h = collect_all(pkg)
        binaries += b
        datas += d
        hiddenimports += h
a = Analysis(["packaging/pyinstaller/sidecar_entry.py"], pathex=["engine"], binaries=binaries, datas=datas, hiddenimports=hiddenimports)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [("X utf8_mode=1", None, "OPTION")], exclude_binaries=True, name="frameflow-sidecar", console=True)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="sidecar")
