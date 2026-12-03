# FEX x86 emulator

Moved from `docs/memory.md` (index) on 2026-12-04 to keep the index under 15 KB. Entries are verbatim.

- 2026-11-05: Keep a shell parent when testing `timeout` in a container: `sh -c 'timeout 1 sleep 5'`
  can exec sleep as PID 1, which does not take the default SIGTERM termination. It returned 0 after
  five seconds on both native arm64 and FEX; adding a command after timeout made both return 143
  after one second. That earlier "timeout failed" record was a harness mistake, not FEX evidence.
- 2026-11-05: A review's low-severity note can still be a real fault loop. Opus's inherited
  ignored-signal note reproduced, including a plain SIGSEGV; fix and regression-test the actual
  sequence. Rerun managed exceptions and measurements on the emulator built after that last fix,
  rather than carrying forward an earlier successful result.
- 2026-11-04: A crash that matches a reviewer's finding is not that finding. I called a code-write crash "confirmed" before reading its core, which showed
  a different bug; a build without the reviewed fix then passed, so the fixture was not testing it. Read the crash record, then test the fix by removing it.
- 2026-11-04: A wider use of an existing mechanism inherits limits it never needed. FEX's deferred frames were safe around short C++ sections and wrong
  around guest code: two rounds of green fixtures did not show that, a review did. Use the kernel's own queue where it can do the job.
- 2026-10-27: Diagnose an emulator crash from what the crash report recorded, not from repeat counts. Asking which
  byte mix of the old and new code produces exactly the recorded fault address and registers pinned the FEX Java
  crash in one pass, after 330 Java runs had stayed statistically inconclusive. A race probe must hit one site
  continuously and hold each state long enough; it is a regression test only once old and new emulators differ on it.
- 2026-10-27: Candidate emulator tests count only after the file packed into docker.img and the
  live `/var/lib/dmx/x86/FEX` match the candidate's sha256. `build-guest.py`'s `X86_EMULATORS`
  captures `DMX_FEX` at import time; changing only the latter on an imported module still packages
  the old emulator. Prefer the normal build recipe; use `test-images.py --expect-emulator-sha256`
  for candidate runs. A run with the wrong artifact is baseline evidence, not candidate evidence.
