# Releases and publishing

Moved from `docs/memory.md` (index) on 2026-12-04 to keep the index under 15 KB. Entries are verbatim.

- 2026-11-12: The maintainer authorized committing, pushing and publishing the lifecycle release after reviews by Sonnet 5.5 and `codex exec` Sol 6.1 with high reasoning, provided findings are repaired and validation passes. This authorization covers v0.4.8; it does not authorize a community announcement.
- 2026-11-06: The maintainer posted dmx 0.4.7 to GeekNews as Show GN (https://news.hada.io/topic?id=36695), from the
  account cothis1030, after reviewing a draft and pressing submit themselves. GeekNews allows one Show GN per project for
  a period, so do not post dmx there again. Hacker News (same account name) still restricts Show HN for new accounts.
- 2026-11-06: Authorized publishing v0.4.7 with the guest clock fix ("릴리즈해야지"). As before, no community announcements.
- 2026-11-05: Authorized publishing v0.4.6 and correcting v0.4.5's public notes. Keep the AAAA grace at 300 ms. Community announcements stay out of scope.
- 2026-11-05: Authorized publishing v0.4.5 ("릴리즈 배포해"). As before, this does not include community announcements.
- 2026-10-30: Authorized deleting regenerable development/release artifacts, hardening log
  growth, actual Opus 5.5 review and release after resolving defects. Preserve user VM data
  and pinned build inputs. Paused during preflight, then explicitly resumed. This authorization
  does not include community announcements or a new GitHub Actions exception.
- 2026-10-29: Allowed one manually dispatched GitHub Actions job to reconstruct the byte-identical,
  pinned GPL source archive from the previous public release and upload it to the existing draft.
  App builds and tests stay local; remove the active workflow after upload. This is a one-time
  distribution exception, not adoption of GitHub CI.
- 2026-10-29: Requested actual Opus 5.5 review and authorized release conditional on resolving
  review defects. The public app installation should include its CLI in one installation, with
  whole-app updates preserving the signed bundle; old CLI-only updaters require the new
  installer once to add the app. Community announcements are not part of release authorization.
- 2026-11-05: Keep the script that verifies a release in the repository. v0.4.4's 32-check proof lived in a temporary
  folder and only its logs survived, so v0.4.5 had to rewrite it. A check you run for every release is code.
- 2026-11-05: A local release mirror is the daemon's environment too. A signed-update rehearsal
  passed DMX_RELEASE_URL only to the CLI; launchd tried the unpublished public guest URL, got 404,
  and correctly booted the previous guest. Forward the mirror into the job and verify both the
  receipt and live emulator hash before calling a run evidence for the new release.
- Review a self-updater as hostile input end to end: check the signature before running the downloaded binary, treat
  only an explicit `stopped` as idle before touching a VM, reject an archive member that is not a plain file, validate
  anything that reaches a URL or a path, and write receipts atomically.
