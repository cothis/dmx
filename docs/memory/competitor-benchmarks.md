# Comparison benchmarks against other engines

Moved from `docs/memory.md` (index) on 2026-12-04 to keep the index under 15 KB. Entries are verbatim.

- Installing Docker Desktop, OrbStack or Colima briefly on this Mac for comparison benchmarks is OK
  (2026-10-25). Back up and restore what they change (`~/.docker`, contexts, PATH links), stop them while measuring
  others, uninstall afterwards. License and admin-password prompts stay the maintainer's.
  Removing the apps is not enough (2026-10-27: they had been left behind): also undo what they write
  outside their own folders. Docker Desktop: PATH blocks in `~/.zprofile` and `~/.profile`, a
  completion block with `compinit` in `~/.zshrc`, `credsStore` in `~/.docker/config.json` (the
  helper goes with the app, which breaks later pulls), a `com.docker.helper` launchd job. OrbStack:
  `~/.zprofile` and `~/.ssh/config` includes, `~/OrbStack` (read-only: `chmod u+w` first), its group container,
  `~/.docker` (`credsStore`, contexts, cli-plugins links), and as root `/var/run/docker.sock`, its privileged
  helper and LaunchDaemon, and `orb`/`orbctl`/`docker`/`kubectl` links in `/usr/local/bin` (2026-11-20). Docker
  Desktop 4.99: its `Contents/MacOS/uninstall` asks for the administrator once and removes the root parts; also
  restore `~/.docker` (bin, cli-plugins, daemon.json, models, mutagen) and dmx's `~/.docker/run/docker.sock` link. Colima: an
  `~/.ssh/config` include, `~/Library/Caches/colima` (317 MB).
