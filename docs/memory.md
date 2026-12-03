# Agent memory: maintainer preferences and lessons

Long-term memory shared by Claude Code and Codex. Rules are in `AGENTS.md` (`CLAUDE.md` imports it), plans and
measurements in `docs/PLAN.md`, the next-session handoff in `docs/HANDOFF.md`. This file holds only what code and git
do not record. Add a dated line under the right heading when you learn something, and commit it with the work.
This repo is public: no private hostnames, IPs or personal details here.

## Project

- 2026-10-23: dmx is a Docker-compatible container engine for macOS, open source (Apache-2.0) from the start.
  Goals: a VM that does not hold memory (balloon, idle stop), docker CLI compatibility (Engine API socket),
  AI-native (`--json`, structured errors, `dmx mcp`). The maintainer accepts a VM but dislikes fixed memory allocation,
  so memory savings are the main differentiator.

## Maintainer preferences

- 2026-11-21: Keep `dmx mcp` ("클로드데스크탑 같은데서도 쓸때 필요하다면 유지"). Agents with a shell can use the
  `--json` CLI directly; MCP is for clients without one (Claude Desktop). Add a tool to MCP only when such a client
  needs it.
- 2026-11-20: Declined the Homebrew tap as a separate public repository ("공개저장소가 여러개로 나뉘는건 별로").
  Do not create `homebrew-dmx` or other side repositories; a cask inside this repo is possible only if asked.
- 2026-11-20: Approved local names (`*.dmx.local`) with an admin prompt and a trusted, name-constrained CA ("로컬이름은 ok").

- 2026-11-20: Approved Phase 13 in PLAN.md (ideas from comparing dmx with Kiri; README first). Work it one item per
  session through "이어서 진행해", not with parallel subagents: one VM and quiet-host measurements. Keep real dockerd.

- 2026-11-12: A requested review work list includes its remaining findings. Do not end after a
  self-selected repair batch when the remaining scope is already authorized; finish the list,
  validating or clearing suspected findings, and report any actual blocker explicitly.

- 2026-11-11: 사용자는 디자인 시스템이 잘못된 디자인을 고착시키는 문제를 전반적으로 수정하도록 요청했다. DESIGN.md는 현재 구현 참고이며 미적 선택은 변경 가능하다. 사용자 목적·접근성·플랫폼 동작·실제 화면 검증을 우선하고, 시스템 준수 자체를 품질로 판정하지 않는다.

- 2026-11-06: Declined a bug and feature report tool in `dmx mcp` that would file GitHub issues ("안할게"), after
  options (prefilled issue link, `gh` with the user's account, a relay bot) were offered. Do not propose it again unasked.

- 2026-11-05: Fix dmx's own misbehaviour even when nothing seen uses that path ("고쳐야하지 않아? dmx의 버그라면말이야"). I had recommended
  leaving `AF_INET6` lookups failing because no program in one workload called them. Ask whether it is dmx's fault, not whether anyone noticed.

- Chat with the maintainer in Korean, every message (status updates and plans too, not only the final report).
  Code, commits and docs stay English as the repo does (HANDOFF is Korean). The maintainer had to say "한글로 말해라"
  twice on 2026-10-24, and again on 2026-10-27 after a status message written in English mid-release.
- Work on `main` in the existing checkout, no branches or worktrees.
- Keep asking before: scope, naming, licensing, tags, GitHub releases, anything public.
- Open design and security choices: do what Docker Desktop and standard tools do; Docker must just work. Don't ask,
  record the choice in PLAN.md Decisions (2026-10-24: "도커가 정상적으로 동작하면 돼. 보안같은것도 표준 프로그램에 맞게").
  Examples: share `/Users` rw, `host.docker.internal` reaches the host, ports bind 127.0.0.1 by default.
- Keep hardening that costs only a few MB (2026-10-24: `rodata=noalias` saved 4 MB but was rejected, "4MB네
  보안강화면 좋은거같다"). If a memory saving weakens security, measure it, present the MB number and let the maintainer decide.
- Delegate simple checks (summaries, disassembly, reviews) to Sonnet subagents while doing the hard reasoning
  yourself (2026-10-27: "단순작업은 sonnet으로 확인하면서"). Verify what they report before relying on it.
- "남은 작업 진행하자. 문서도 현행화해": start at PLAN.md and HANDOFF.md, do one coherent next item, update
  plan/progress/measurements in the same work, verify on a real VM, commit, push.

## Lessons

- 2026-11-20: A test against a throwaway DMX_HOME must set DOCKER_HOST as well. Without it the `docker` CLI uses the
  `dmx` context, the maintainer's installed engine: it woke that engine and ran test containers in it. Its failures also
  looked like a product bug: a launchd engine has macOS's local network access blocked, so `.local` lookups fail there.
- 2026-11-20: Cleanup run inside a cancelled task does nothing if it goes through `DaemonClient.connect` (or anything
  that checks cancellation first): a cancelled `dmx sandbox exec` never killed its command, and two review rounds missed
  it because only the timeout path was tested. Run such cleanup in an unstructured `Task {}` and await it, and test the
  cancel path. A task group does not bound a wait either: it waits for every child; race a continuation instead.
- 2026-11-20: `make kernel`, `make qemu`, `make fex` and `make build` all re-sign `.build/release/dmx` in place
  (`codesign --force`). Starting one while a build VM runs from that binary slowed the running builds about
  30-fold (kernel 1 h 52 min unfinished, 3.5 min alone; FEX 45 s alone). Run them one at a time, and build a
  test binary elsewhere while a VM runs.
- 2026-11-20: Alpine removes superseded packages from its mirrors, so pinned guest inputs stop downloading
  (15 of 196 on 2026-11-20, docker-engine and runc among them). Re-pin with each build script's `--lock` and
  the current versions, then check every new file with `scripts/verify-apk.py`; `--lock` alone only hashes
  what HTTPS served. Build into a separate DMX_HOME (`build-guest.py --out`), not over the installed guest.
- 2026-11-20: Two sessions worked in this checkout at once, and one's "docs only" commit carried the other's
  uncommitted code (842165a). Stage the paths you changed (`git add <paths>`), not `git add -A`, and check
  `git status` for files you did not write before committing; leave those to their session.
- 2026-11-12: There is no `dmx quit` CLI. Isolated test cleanup must send the control-socket
  `quit` RPC and wait for daemon.lock to be released before deleting a fixture or detaching
  its volume. A CLI parser error is not successful teardown.

- 2026-11-06: This Mac's clock jumps by about ±2 s every half hour or so, and the cause is not the clock. macOS's timed
  accepts an NTP sample right after a failed exchange ("NTP failed 4 times, switching off of low source port"), and that
  sample is off by about its 2 s retry wait; the next clean sample sets the clock back. Between jumps all NTP servers agree
  within 30 ms. Expect host clock steps in timing tests here, and check timed's log before blaming dmx or the hardware.

- 2026-11-06: In zsh `log` is a builtin: `log show ...` prints nothing and looks like an empty log. Use `/usr/bin/log`.
  And a slew of CLOCK_REALTIME moves CLOCK_MONOTONIC too; measure it against CLOCK_MONOTONIC_RAW, or it reads 0.

- 2026-11-05: Read a passing check's timing. A new check on a path that waits 1 s passed in 0.2 s, because `getent ahostsv6` sends no
  query without IPv6. Run a new check against the old build too: this one has to fail there.
- 2026-11-05: A footprint difference between suites run on different builds and guests is not a measurement.
  dockertest read 415 vs 281 MB; the same guest and alternating rounds gave 295.25 vs 295.75. Isolate before concluding either way.

- 2026-11-04: Comparing two builds, alternate them in short blocks and swap which goes first. A loop
  that always ran the candidate first made it look twice as crash-prone (25/75 vs 12/75) while other
  work's load fell; swapped, at a steady load, the same builds gave 0/60 and 5/60.
- 2026-11-04: Look before `rm -rf .build`: PLAN and HANDOFF can name preserved references inside it. In
  zsh an unmatched glob aborts the whole command, so a failed `ls` proves nothing. Run test-daemon.py
  from a path with no symlink (`/tmp` resolves to `/private/tmp` and its daemon lookup finds nothing),
  and stop a crashed run's daemon: it keeps the suite's ports and breaks the next run.

- 2026-12-02: Formal correspondence tables name code by declaration (`path::Type.member`), never by line
  range; `make formalcheck` rejects line numbers and missing names. When it fails, decide drift (update the
  table/model) versus a real bug before editing, and never weaken a frozen property to pass. Its name lookup
  ignores comments and strings; add a fixture to `formal/test_check_correspondence.py` for each new miss.

- 2026-10-29: Frozen formal properties can still be made tautological by ghost updates tied
  to a fix selector. Observe actual bindings/events and mutate guards, ownership, atomicity,
  error paths and replay independently. A progress test must assert before teardown supplies
  its wakeup; destructive FD reuse needs a child, not only suite serialization. Check newly
  added fallible work both before and after a transaction's first side effect.

- 2026-10-27: Run every command you put in a document. README's signature check first used `codesign -dv`,
  which does not print the Authority chain it was meant to show; only running it caught that.
- 2026-10-27: A pipeline's exit status is its last command's. `cmd | tail && next` runs `next` after `cmd`
  failed (the v0.3.9 release commit lost its guest pin that way), and a reader at the end of a pipe can run
  before the writer finished (a rehearsal check read its result file too early). Capture exit codes, and read
  result files after the command returns.

- When stuck on a hard debugging problem, ask Codex for a second opinion (2026-10-26):
  `perl -e 'alarm 900; exec @ARGV' codex exec -m gpt-6-astra -s read-only - < prompt.txt`. Its sandbox cannot read
  files outside the repo, so put the symptom, what is ruled out, build specifics and code excerpts in the prompt, ask
  for ranked hypotheses plus the cheapest diagnostic, and verify the answer yourself. It found the FEX 32-bit cause
  (fallback vsyscall page mapped read-only) after a wrong lead of mine.
- Distilled Codex review transcripts (deliberate DNS choice, how to write review rounds): [docs/memory/codex-기록-2026-11.md](memory/codex-기록-2026-11.md).
- Two models reviewing the same diff is worth the tokens (2026-10-26, the maintainer asked for
  "sonnet 5.5 및 gpt sol6.1로 검수"): Claude Sonnet 5.5 through the Agent tool and
  `codex exec -m gpt-6.1-sol -s read-only` (if it answers "Selected model is at capacity", fall back to
  `gpt-6-astra`). Both found the same two worst defects in code that had already shipped, and between them nine more.
  Give them the diff range, the project rules and the riskiest areas, ask for file:line plus the sequence that breaks
  it, and verify every claim against the code before fixing: a few were already handled or needed narrowing.
- `guest_used_mb` from `MemAvailable` overstates use; use `total - free - buffers - cached + shmem`. Intermediate
  balloon growth is not successful reclaim: wait for balloon state and footprint recovery. Unplug virtio-mem surplus
  before ballooning.
- A pushed main and a green test matrix are not a public release; release and notarization are maintainer decisions.
- Guest agent: control and exec must use separate vsock connections, or you get `Broken pipe`.
- 2026-12-02: at the maintainer's request, history since 2026-11-15 was rewritten once (author/committer/tagger only, trees and dates unchanged, `v0.5.0` tag moved; 6 old SHAs quoted in 5 commit messages were rewritten to the new SHAs) because the repo-local identity had gone missing. "Never force-push" still stands; `make identitycheck` now runs first in the checks.

## Topic pages

- [docs/memory/codex-기록-2026-11.md](memory/codex-기록-2026-11.md): read before asking Codex for a review or touching the deliberate DNS choices.
- [docs/memory/releases.md](memory/releases.md): Read before a release, a tag, a GitHub release, an update/installer change or any public post.
- [docs/memory/competitor-benchmarks.md](memory/competitor-benchmarks.md): Read before installing Docker Desktop, OrbStack or Colima on this Mac for a comparison.
- [docs/memory/fex-emulator.md](memory/fex-emulator.md): Read when building, testing or debugging the FEX x86 emulator or comparing emulator builds.
- [docs/memory/guest-network.md](memory/guest-network.md): Read when working on guest networking, DNS (AAAA/TCP fallback), the UDP relay or raw-fd cancellation.
- [docs/memory/macos-app-permissions.md](memory/macos-app-permissions.md): Read when working on dmx.app, the menu bar item, local network permission, trust/admin dialogs or Hypervisor tests.
