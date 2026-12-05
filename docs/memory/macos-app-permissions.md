# dmx.app, macOS permissions and dialogs

Moved from `docs/memory.md` (index) on 2026-12-04 to keep the index under 15 KB. Entries are verbatim.

- 2026-10-29: Approved a manually launched native dmx.app (app launcher/Applications) with a
  menu bar status item, memory and container start/stop controls, errors and engine shutdown.
  The menu app must exit with normal/idle engine shutdown instead of remaining resident;
  CLI use stays independent. Avoid background status polling and a menu login item. The
  earlier 10–30 MB estimate is not a benchmark: measure the actual app before claiming its cost.
- 2026-11-21: Every fresh dmx.app copy run from a new path raises macOS's local network prompt. While prompts wait,
  mDNSResponder gives that copy no `.local` answers, and `dmx status` still says `allowed`. A release check that
  installs copies raised about ten prompts and failed `.local` checks for that reason alone. Tell the maintainer
  before such runs, keep fresh installs few, and re-test against an already-answered copy (the installed app with a
  separate DMX_HOME) rather than a new one.
- 2026-11-20: macOS's trust-settings and `osascript` administrator dialogs wait until someone answers; an agent's call
  just times out. Tell the maintainer before triggering one and give it minutes. Trust changes need the GUI dialog even
  with sudo; a root file step can use sudo when the maintainer offers it (never write a password down).
- 2026-11-12: A Hypervisor test needs the entitlement on the executable loading the test bundle.
  Signing an xctest bundle alone leaves SwiftPM's loader unentitled. Use the repository's
  `formal/vm-device-lifetime/repro/Runner.swift` and check-code.py; they build/sign a local loader,
  run isolated tests, and preserve the ordinary Xcode installation.
- 2026-11-05: Before fixing a permission, check the test can see it. A release check ran from a new temporary
  path each time, so `allowed -> blocked` was certain whatever updates did; I then proposed a launchd key on a
  log-based theory, and probes under identifiers macOS had never seen refuted both. Isolate from the state
  this Mac has piled up, and let the measurement drop the fix.
- 2026-11-20: Approved local names (`*.dmx.local`) with an admin prompt and a trusted, name-constrained CA ("로컬이름은 ok"). (Moved from the index on 2026-12-06.)
