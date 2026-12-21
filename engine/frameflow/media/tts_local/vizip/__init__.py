# Vendored from https://github.com/iamdinhthuan/ViZipvoice/blob/7c09abc215c775ea0c6377bd018e90aa45bddcc8/zipvoice/__init__.py (Apache-2.0; derived from k2-fsa/ZipVoice). Modified for FrameFlow: package marker for the vendored inference subset.
"""ViZipVoice inference subset, vendored (see LICENSE and NOTICE in this directory).

Only what ``frameflow.media.tts_local.vizip_engine`` needs to run the pinned checkpoint from
local files: the ZipVoice model (``zipvoice``, ``zipformer``, ``scaling``, ``solver``,
``common``), the Vocos fbank (``feature``), the character tokenizer (``tokenizer``), sentence
generation (``infer``) and the Vietnamese text helpers (``text``). No training, download or
Chinese/English text code. Every module except ``text`` needs torch (``tts-local`` extra).
"""
