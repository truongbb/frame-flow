"""Local zh->vi translation probe with Ollama qwen2.5:7b, using FrameFlow's v1 prompt and schema."""
import json, math, re, sys, time, urllib.request
MODEL = sys.argv[1] if len(sys.argv) > 1 else "qwen2.5:7b"
CJK = re.compile(r"[\u3400-\u9fff]")
leaks = []
sys.path.insert(0, "/Users/buibatruong/Documents/Projects/frame-flow/engine")
from frameflow.media.localization.translation import SUPPORTED_PROMPT_REVISIONS
from frameflow.providers.translation_anthropic import TRANSLATION_SCHEMA
from frameflow.domain.hashing import canonical_json
FEAS = "/Users/buibatruong/Documents/Projects/frame-flow/work/feasibility"

def ask(items, before=(), after=(), mode="translate"):
    payload = {"mode": mode, "source_language": "zh", "target_language": "vi", "glossary": [],
               "context_before": [{"source_text": t} for t in before], "items": items,
               "context_after": [{"source_text": t} for t in after]}
    body = {"model": MODEL, "stream": False, "think": False, "format": TRANSLATION_SCHEMA,
            "options": {"temperature": 0, "seed": 42, "num_ctx": 8192},
            "messages": [{"role": "system", "content": SUPPORTED_PROMPT_REVISIONS[1]},
                         {"role": "user", "content": canonical_json(payload).decode()}]}
    req = urllib.request.Request("http://127.0.0.1:11434/api/chat", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    t = time.monotonic(); r = json.load(urllib.request.urlopen(req, timeout=600)); dt = time.monotonic() - t
    out = json.loads(r["message"]["content"])["translations"]
    ids_ok = [o["id"] for o in out] == [i["segment_id"] for i in items]
    leaks.extend(o["text"] for o in out if CJK.search(o["text"]))
    return out, dt, ids_ok, r.get("eval_count")

def syl(ms): return max(1, math.floor(ms * 4.5 / 1000))
ocr = json.load(open(f"{FEAS}/mac-vietnamese-demo/segments.json"))
items = [{"segment_id": f"s{x['id']}", "source_text": x["source_text"], "target_syllables": syl(x["source_end_ms"] - x["source_start_ms"])} for x in ocr]
out, dt, ok, toks = ask(items)
print(f"## OCR cues (6, one request) {dt:.1f}s ids_in_order={ok} tokens={toks}")
for x, o in zip(ocr, out): print(f"  {x['source_text']}\n    qwen: {o['text']}\n    ref:  {x['translated_text']}")
asr = json.load(open(f"{FEAS}/mac-ocr-asr/asr-raw.json")); segs = asr.get("segments", asr) if isinstance(asr, dict) else asr
items = [{"segment_id": f"a{i}", "source_text": s["text"], "target_syllables": syl(int((s["end"] - s["start"]) * 1000))} for i, s in enumerate(segs)]
out, dt, ok, toks = ask(items)
print(f"## ASR cues ({len(items)}, one request) {dt:.1f}s ids_in_order={ok} tokens={toks}")
for s, o in zip(segs, out): print(f"  {s['text']} -> {o['text']}")
short = [{"segment_id": "s4", "source_text": ocr[3]["source_text"], "target_syllables": 6, "current_translation": "Bánh nóng xốp mềm, thơm đậm mùi lúa mì."}]
out, dt, ok, _ = ask(short, mode="shorten")
print(f"## shorten {dt:.1f}s ids_ok={ok}: {out[0]['text']}")

print(f"## {MODEL}: lines with Chinese characters left: {len(leaks)} {leaks}")
