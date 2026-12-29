
Final verification: `./.venv/bin/python -m pytest tests/engine/ai/test_recap_prompts.py tests/engine/test_recap_scripts.py tests/engine/ai/test_runtime.py -q` passed 24 tests with no warnings.

Fixes in this pass: edits now use the immutable script service and preserve structured metadata. Approval records source transcript and understanding-provider hashes, validates artifact bytes, and accepts only the current approved version. Duplicate identical edits are idempotent. Script and regenerate routes enforce recap ownership. Pydantic serializer warnings are gone.
