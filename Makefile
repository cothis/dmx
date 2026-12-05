BIN := .build/release/dmx

.PHONY: build app install-app apptest localnettest localnetupdatetest menutest install kernel qemu fex guest selftest daemontest mcptest clocktest sandboxtest x86test dockertest soaktest importtest launchdtest namestest crashtest imagetest javatest storagetest pressuretest benchmark test identitycheck testenvcheck formaltest formalcheck lifecycletest remaininglifecycletest release clean

PREFIX ?= $(HOME)/.local

# Hypervisor.framework refuses to run without this entitlement; ad-hoc signing is enough locally.
# A running dmx executes $(BIN); re-signing it in place slowed a running build VM about 30-fold,
# so every target that builds (kernel, qemu, fex, selftest, the tests) refuses first.
build:
	python3 -I scripts/check-dmx-idle.py $(BIN)
	swift build -c release
	codesign --force --sign - --entitlements dmx.entitlements $(BIN)

# A local ad-hoc-signed app; public Developer ID signing/notarization is a release step.
app: build
	python3 -I scripts/build-app.py

# One verified app owns the CLI too; replacement preserves existing running VM processes.
install-app: build
	python3 -I scripts/build-app.py --install --bin-dir "$(PREFIX)/bin"

apptest: app
	DMX_APP_TEST_BUNDLE="$(abspath .build/dmx.app)" swift test --filter AppInstallationTests
	python3 -I scripts/test-app-install.py $(BIN) .build/dmx.app

# A launchd-started engine inside the app: what it reports about macOS's local network permission
# against what a container gets. Holds in either state; may raise macOS's prompt for this app.
localnettest: app
	python3 -I scripts/test-local-network.py .build/dmx.app

# Whether that permission survives an update at the same path, for an app and for a standalone CLI.
# Needs an Apple-issued signing identity; the first run on a Mac raises two prompts.
localnetupdatetest:
	python3 -I scripts/test-local-network-update.py

# Copies dmx to $(PREFIX)/bin (default ~/.local/bin, no sudo). If the launchd agent is installed,
# points it at the new copy. The guest stays in ~/.dmx/guest (`make guest`).
install: build
	install -d $(PREFIX)/bin
	install -m 755 $(BIN) $(PREFIX)/bin/.dmx.new
	mv -f $(PREFIX)/bin/.dmx.new $(PREFIX)/bin/dmx
	@if [ -f $(HOME)/Library/LaunchAgents/io.github.cothis.dmx.plist ]; then $(PREFIX)/bin/dmx install; fi

# Builds the trimmed 4K page guest kernel inside a dmx VM (several minutes). `make guest` needs it.
kernel: build
	python3 -I scripts/build-kernel.py

# Builds qemu-x86_64 (pinned QEMU source, Alpine's patches, a guest-base fix) inside a dmx VM.
# `make guest` needs it.
qemu: build
	python3 -I scripts/build-qemu.py

# Builds FEX-Emu, the default x86_64 emulator (pinned source, a dmx patch, static musl), inside a
# dmx VM. `make guest` needs it.
fex: build
	python3 -I scripts/build-fex.py

guest:
	python3 -I scripts/build-guest.py

selftest: build
	$(BIN) boot --selftest --json

# The daemon, its socket and exec paths, idle stop, in a throwaway DMX_HOME (about 45 s).
daemontest: build
	python3 -I scripts/test-daemon.py $(BIN)

# Passive receipts, unexpected shutdown and idle release after a real Docker listing.
menutest: build
	python3 -I scripts/test-menu.py $(BIN)
	DMX_MENU_VM=1 DMX_MENU_EXECUTABLE="$(abspath $(BIN))" swift test --filter MenuEngineVMTests

# The guest clock following the host's: an hour behind is set, 50 ms ahead is slewed (about 3 min).
clocktest: build
	python3 -I scripts/test-clock.py $(BIN)

# `dmx mcp` driven over pipes like an MCP client: tools, output limits, timeouts (about 6 s).
mcptest: build
	python3 -I scripts/test-mcp.py $(BIN)

# Sandboxes through `dmx mcp`: policies, egress, checkpoints, forks, logs, TTL (needs the
# internet; about 2 min on a new data disk).
sandboxtest: build
	python3 -I scripts/test-sandbox.py $(BIN)

# x86 programs through binfmt_misc and FEX/QEMU: static, dynamic, python3, node, speed against
# native (pinned Alpine x86_64 packages, ~40 MB the first time; about 2 min).
x86test: build
	python3 -I scripts/test-x86.py $(BIN)

# The stock docker CLI, Compose and Buildx (dmx's own copies, `dmx tools install`) against dmx,
# in a throwaway DMX_HOME (needs the internet; a few minutes).
dockertest: build
	python3 -I scripts/test-docker.py $(BIN)

# 300 `docker run --rm` and 50 Compose up/down cycles, then fds, threads, guest processes and
# memory against the start, each after the idle sweep (needs the internet; about 4 min).
soaktest: build
	python3 -I scripts/test-soak.py $(BIN)

# `dmx import` from a real second engine: a Compose project with a built image, named and
# anonymous volumes, two networks and a shared namespace; FROM=colima|orbstack|docker-desktop.
importtest: build
	python3 -I scripts/test-import.py $(BIN) --from $(or $(FROM),colima)

# Local names (`dmx names`) in a throwaway DMX_HOME with test ports, macOS left alone: DNS,
# HTTP and HTTPS routing, LAN refusal, 200 parallel requests, port takeover (about 1 min).
namestest: build
	python3 -I scripts/test-names.py $(BIN)

# launchd socket activation through the daemon's MallocSpaceEfficient re-exec, under a test
# label and a throwaway DMX_HOME (about 30 s).
launchdtest: build
	python3 -I scripts/test-launchd-reexec.py $(BIN)

# Forced guest kernel panics: a new VM brings back `always`/`unless-stopped` containers, `no`
# ones stay exited; backoff, `dmx stop` during it, a crash with nothing running (about 1 min).
crashtest: build
	python3 -I scripts/test-crash.py $(BIN)

# Workloads in nine digest-pinned images, arm64/amd64 and six available 386 images; no skipped failures.
imagetest: build
	python3 -I scripts/test-images.py $(BIN)

# HotSpot repeatedly compiles and patches x86 code; one image run misses intermittent failures.
javatest: build
	python3 -I scripts/test-images.py $(BIN) --image java --platform linux/amd64 --repeat 100

# Diagnostic overflow/migration, Docker log defaults, failed-start retry, guest Rust unit tests.
storagetest: build
	python3 -I scripts/test-storage.py $(BIN)

# Guest memory and disk integrity while the Mac swaps (an incompressible hog of 3/4 of RAM,
# boots that run e2fsck -fy). Not a release check: the Mac slows down for a few minutes.
pressuretest: build
	python3 -I scripts/test-pressure.py $(BIN)

# Local dmx baseline. Cross-engine comparison needs matched settings and a quiet host;
# scripts/benchmark.py can also drive an existing engine (docs/benchmark.md).
benchmark: build
	python3 -I scripts/benchmark.py $(BIN)

# This repo is public: commits must carry the repo-local noreply identity, never a personal address.
identitycheck:
	@id='cothis <50898502+cothis@users.noreply.github.com>'; \
	test "$$(git config --local user.name) <$$(git config --local user.email)>" = "$$id" \
	  && git var GIT_AUTHOR_IDENT | grep -qF "$$id " && git var GIT_COMMITTER_IDENT | grep -qF "$$id " \
	  || { echo 'identitycheck: set the repo-local identity: git config user.name cothis && git config user.email 50898502+cothis@users.noreply.github.com, and unset GIT_AUTHOR_*/GIT_COMMITTER_* overrides' >&2; exit 1; }

# A test that sets a throwaway DMX_HOME and runs the docker CLI must also set DOCKER_HOST, or it wakes the installed engine.
testenvcheck:
	python3 -I scripts/check-test-env.py --selftest
	python3 -I scripts/check-test-env.py

# Unit tests that need no VM (the virtio-fs server's path containment).
test:
	swift test

# Device teardown, failed Machine initialization/start, stale memory ticks, and real VM churn.
lifecycletest: build
	python3 formal/vm-device-lifetime/check.py
	python3 formal/vm-device-lifetime/repro/check-code.py
	python3 -I scripts/test-lifecycle.py $(BIN)

# Remaining lifecycle fixes: credit model, entitled fail-stop/latch tests, isolated fault probes.
remaininglifecycletest: build guest
	python3 formal/lifecycle-remaining/check-model.py
	python3 formal/lifecycle-remaining/check-vm.py
	python3 -I scripts/test-lifecycle-remaining.py $(BIN)

# Every TLA+ model plus the model-to-code tables and their checker's regression cases, in about
# 15 s; part of the AGENTS.md checks. A relative TLA2TOOLS is made absolute (TLC runs in tla/).
# Missing Java or tla2tools.jar fails: a model check that cannot run must not pass.
# Logs go to .build/formal-check, so the committed evidence stays as recorded.
TLA2TOOLS ?= $(HOME)/.cache/proof-skills/tla2tools.jar
formalcheck:
	@java -version >/dev/null 2>&1 || { echo "formalcheck: no working java (Java 11+ needed)"; exit 1; }
	@test -f "$(abspath $(TLA2TOOLS))" || { echo "formalcheck: no $(TLA2TOOLS); set TLA2TOOLS to a local tla2tools.jar"; exit 1; }
	python3 -I formal/test_check_correspondence.py
	python3 formal/check-correspondence.py
	TLA2TOOLS="$(abspath $(TLA2TOOLS))" python3 formal/check.py --out .build/formal-check/rpc-fd
	TLA2TOOLS="$(abspath $(TLA2TOOLS))" python3 formal/vm-device-lifetime/check.py --out .build/formal-check/vm-device-lifetime
	TLA2TOOLS="$(abspath $(TLA2TOOLS))" python3 formal/lifecycle-remaining/check-model.py --out .build/formal-check/lifecycle-remaining

# Bounded safety models plus real Core FD/EMFILE probes (Java + cached TLA+ jar required).
# Child-only forced FD reuse never shares the unit runner's descriptor namespace.
formaltest: test
	python3 formal/check-correspondence.py
	python3 formal/check.py
	python3 formal/frame-connection-lifetime/repro/check-code.py

# Assembles a GitHub Release in .build/dist/v$(VERSION) from the guest `make guest` built, and
# pins that guest in Sources/DMXCore/GuestPin.swift. Uploads nothing (docs/release.md).
release:
	@test -n "$(VERSION)" || { echo "usage: make release VERSION=0.1.0"; exit 1; }
	python3 -I scripts/release.py --version $(VERSION)

# Refuses while docs/PLAN.md or docs/HANDOFF.md name preserved files inside .build (DMX_CLEAN_OK=1 after checking).
clean:
	python3 -I scripts/guard-clean.py
	rm -rf .build
