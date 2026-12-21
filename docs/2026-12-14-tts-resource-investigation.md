# Local inference and the reported Mac restart

## Evidence and limits

- The current local `TTS_LOCAL_FAILED` job details say that the reference voice is missing. Those failures occur before F5 inference; they do not establish that F5 caused the restart.
- The system panic report `/Library/Logs/DiagnosticReports/.contents.panic`, inspected during this repair, records a watchdog timeout (no watchdogd check-ins for 93 seconds), compressor segments at their limit, and low swap space. It identifies `kernel_task` as the panicked task. This is evidence of system pressure, not attribution to one application.
- A separate read-only OS-counter snapshot during investigation showed a 16 GiB machine with approximately 4.16 GiB available RAM, 7.03/8 GiB swap used (87.9%), and 37.9 GiB free storage. These are point-in-time observations.
- No real F5 model load, GPU allocation, stress test or inference was launched during this investigation. Unit tests use injected counters and fake engines. The restart has not been reproduced or proven fixed.

## Implemented safeguards

- F5 admission checks use OS counters without importing torch. Loading requires at least 4 GiB available RAM. The next native chunk and output encoding require at least 2 GiB. At least 8 GiB of storage must remain free. Swap usage at or above 85% blocks admission when at least 2 GiB is already used. Failed probes refuse inference.
- The same admission check runs before an Ollama chat, after releasing the resident in-process model. It reports `LOCAL_PROVIDER_UNAVAILABLE`; the F5 guard reports `TTS_LOCAL_OOM`. Messages explain whether RAM, storage or swap prevented the step and allow a later manual retry.
- These thresholds are conservative product safety policy, not a measured guarantee that a particular model/input fits. Used swap can stay high after applications close; a restart may be needed if pressure does not fall.
- `HeavyModelLease` serializes use of the same resident model as well as different heavy operations. A failed/cancelled F5 borrow evicts the model before another caller can borrow it. Allocator caches are also released when model loading fails before a resident holder exists.
- Before F5 allocates Metal tensors, the process allocator ceiling is set to the smaller of half Metal's recommended working set and the currently available RAM minus a 2 GiB system reserve. A nonpositive budget refuses the load. The implementation never sets a zero/unlimited fraction or a fraction above the Metal recommendation.

The allocator API is documented in [PyTorch: set_per_process_memory_fraction](https://docs.pytorch.org/docs/stable/generated/torch.mps.set_per_process_memory_fraction.html); Metal's recommendation comes from [recommended_max_memory](https://docs.pytorch.org/docs/stable/generated/torch.mps.recommended_max_memory.html). The cap constrains allocations managed by PyTorch MPS, not every host allocation or other applications.

## Residual risks

A running native F5 chunk remains noninterruptible inside the current sidecar process; cancellation and resource checks happen between chunks. The guard cannot cancel a request already running in an external Ollama daemon, constrain that daemon's allocator, or prevent an unrelated kernel/driver failure. Stronger isolation would run inference in a supervised child process with a time limit; that architecture has not been implemented in this repair.

## Validation

Regression tests cover refusal before model load under pressure, refusal between chunks, disposal after refusal/OOM, same-model serialization, unavailable OS counters, disk/swap admission, Ollama refusal before chat, and a bounded nonzero Metal allocator fraction. The optional real-model smoke test remains skipped unless explicitly enabled.

## Follow-up: retry after freeing RAM (2026-12-16)

The admission thresholds and continuing-operation rules described above are superseded by [the 16 December adaptive resource policy](2026-12-16-pipeline-enhancements.md#memory-policy).

- The latest persisted voice attempt at `2026-12-16T03:12:05.783Z` reports the generic allocator OOM message, rather than the earlier admission refusal at 2.7 GiB available RAM. The original native exception and failure stage were discarded, so this record alone cannot identify the allocator or operation that failed.
- The installed upstream `load_checkpoint` loads checkpoint tensors onto its requested device while the destination model is already allocated there. FrameFlow now stages the float32 EMA weights on CPU and transfers the populated model to the inference device after the helper releases the checkpoint. This removes the duplicate checkpoint allocation from the Metal allocator during loading; it does not prove that the full inference fits.
- Allocator OOM messages now distinguish model loading, reference loading, generation and encoding, and identify an MPS/Metal memory budget failure separately from initial resource admission. Native exception text and user input are not included in these messages.
- Regression tests cover checkpoint staging before transfer, both load-time and inference-time OOM messages, and lease disposal. A supervised real-model load was not started because available RAM was below the existing 4 GiB admission threshold at that check. Successful real-model inference remains unverified.
