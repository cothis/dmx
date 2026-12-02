# Credit model correspondence

| Model action | Real code | Abstraction |
|---|---|---|
| Send | `Sources/DMXCore/Agent.swift::FrameConnection.writeStdin` credit wait/subtract; `guest/agent/src/exec.rs::InputQueue.push` | Socket transit and byte append are one atomic transition; frame sizes 1..2 stand for 1..32768 |
| Take | `guest/agent/src/exec.rs::InputQueue.take` | Model takes one original frame; real code coalesces up to 32768 bytes, reducing frame-count overhead |
| Write | stdin writer in `guest/agent/src/exec.rs::run`: write_all then stdin_credit; `Sources/DMXCore/Agent.swift::FrameConnection.nextEvent` grants credit | Child write and returned credit are combined; no liveness claim for a blocked write |
| Terminated | Finite harness (no production statement): idle environment / finished bounded input | Stuttering permits no further external work; no fairness assumption |

Properties are frozen in tla/Properties.tla. The queue-full observation is computed from actual
queued byte or frame counts, independently of the chosen mutation. Fixed capacity rejects when
queued bytes plus the new payload exceed the byte window. The host-credit mutant removes the
send guard; the frame-capacity mutant replaces byte admission with the development three-slot
admission check. Neither mutation changes the property. Model results are bounded safety only.

Other repairs are exercised through real-code failure injection or isolated guest/device tests;
they are not represented by this credit model. See README.md and the measurement record.
