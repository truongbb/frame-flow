# F5-TTS Vietnamese on the app's library stack (2026-12-13)

Upstream f5-tts 1.2.0 (MIT, installed --no-deps) with numpy 2.5.5 / torch 2.15.0 / torchaudio 2.11.1 — the
versions locked in FrameFlow — on MPS. Same Vietnamese checkpoint, vocab, Vocos, reference clip, seed 42,
nfe 32, speed 0.65 as the accepted demo in ../mac-voice-clone/speed-065.

- All six durations equal the accepted demo exactly (1472, 1333, 1835, 2336, 1333, 1387 ms).
- Generation 10-12 s per sentence (accepted demo: 21-62 s), model load 7.4 s.
- `old-then-new-6-sentences.wav`: for each sentence, the accepted version, then the new-stack version.
- Not done: listening comparison by the user; Windows/CUDA; packaging.
