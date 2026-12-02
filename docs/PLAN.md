# dmx plan and progress

This is the source of truth for what dmx is, what has been decided, and what to do next.
An agent asked to "continue" (이어서 진행해) starts at [Next up](#next-up), does that work,
then updates this file in the same commit. See [AGENTS.md](../AGENTS.md) for the working rules.

## Goal

A container engine for macOS (Apple Silicon) with three properties:

1. **Memory that comes back.** The VM costs close to nothing when idle and returns memory the
   guest stops using. This is the main reason the project exists: the author rejected tools that
   pin a fixed chunk (for example 8 GB) of a 16 GB Mac.
2. **Docker compatible.** The `docker` CLI and Compose work unchanged against a dmx socket.
3. **AI native.** Agents drive it as easily as people: `--json` on every command, structured
   errors with a hint, no interactive prompts, MCP tools and disposable sandboxes.

UI scope: a manually launched native menu app (approved 2026-10-29), without a dashboard or
login item. Other non-goals for now: Intel Macs and Windows/Linux hosts.

## Architecture

```
dmx (CLI) ──▶ dmx daemon (launchd agent, socket activated)
                ├─ Linux VM on dmx's own VMM (Hypervisor.framework, Swift in DMXCore)
                │    guest RAM mapped by dmx; virtio-mmio: console, rng, vsock,
                │    balloon with free page reporting, mem (hotplug), blk, net, fs
                ├─ memory controller (free page reporting, idle stop, host pressure)
                └─ ~/.dmx/docker.sock ◀── docker CLI / compose
                      │ vsock
Linux guest:  /init ─▶ dmx-agent (Rust) ─▶ dockerd/containerd first, own runtime later

dmx mcp (stdio) ── talks to the daemon over its control socket; started by AI clients
dmx.app (AppKit) ── short-lived control calls; passive run/engine.json + process-exit observation
```

- One Swift binary, `dmx`, has three entry points: the CLI, `dmx daemon`, and `dmx mcp`.
  `Sources/DMXCore` holds all logic so every entry point shares it.
- The daemon is not the MCP server. AI clients start `dmx mcp`, which is short lived, so the
  daemon can stop completely when idle.
- Guest side code is Rust (`guest/agent`), cross compiled to static musl.

## Decisions

| Decision | Why |
|---|---|
| Use a VM | macOS has no namespaces/cgroups/Linux syscall ABI. Syscall translation (WSL1 style) failed on compatibility and filesystem speed. |
| Own VMM on Hypervisor.framework, not Virtualization.framework (2026-10-23) | VZ never returns guest memory while the VM runs: ballooned pages stay in the host footprint, there is no free page reporting, and restore backs the whole ceiling (see Findings). With guest RAM mapped by dmx itself, dmx can release freed pages (`hv_vm_unmap` + `madvise(MADV_ZERO)`, with a REUSABLE fallback). Costs: we write the virtio devices, and lose Rosetta. Phase 1 to 2 ran on VZ. |
| The VMM is Swift, in DMXCore (2026-10-23) | One language and one binary for all host code; Hypervisor.framework is a C API Swift calls directly. Maintainer's choice over a Rust VMM process. |
| macOS 15 or later (2026-10-23) | Hypervisor.framework has an in-kernel GICv3 (`hv_gic_create`) from macOS 15, so dmx does not emulate an interrupt controller. |
| x86_64 images through QEMU user mode + binfmt, not Rosetta (2026-10-23) | Rosetta for Linux exists only inside Virtualization.framework. Most images are multi-arch; emulation is a fallback. FEX-Emu replaced QEMU as the default on 2026-10-26 (below). |
| x86_64 images through FEX-Emu with hardware TSO, QEMU as a setting (2026-10-26) | Same image matrix (9/9 amd64 either way), but FEX runs CPU-bound x86 code 2.5–9× faster than QEMU (python loop 1663 → 193 ms, 100 MB sha256 3.3× → 1.3× native, postgres workload 5.2 → 2.8 s), because the Apple CPU's TSO mode, which the guest can set through Hypervisor.framework on macOS 15, removes the barriers x86 memory ordering otherwise needs. Docker Desktop likewise defaults to Rosetta and keeps QEMU as an option: `x86_emulator` (fex, qemu). Node's slow start was fixed by capping a translated block at 150 x86 instructions (260 ms now). Costs: a static musl build of FEX with a dmx patch (no FEXServer, four glibc assumptions), Asahi Linux's out-of-tree TSO kernel patches, and +1 MB in docker.img. |
| Hardware TSO's model switches stay unoptimised (2026-10-26) | Each `ACTLR_EL1` write traps to Hypervisor.framework, so every switch between a TSO thread and a plain one costs 0.78 µs. On one vCPU an x86 program piping 80 MB to a native reader pays it 38,000 times: 69 ms against 39 ms with TSO off. With vCPUs free the same workload shows no difference (33–34 ms either way), because each process stays on its own vCPU and switches 6× less, and two x86 processes never pay it. The alternative, leaving TSO on for native threads, would slow all native code ([measurements](measurements/2026-10-26-tso-switch-and-unpack.json)). |
| selftest's idle number includes the first boot's unpack (2026-10-26) | selftest boots a fresh data disk, so /init unpacks the emulator and the pages it frees are in blocks free page reporting cannot hand back: 99 MB at boot, 85–87 MB five seconds later when the first idle sweep runs. The memory is not lost and a user's disk unpacks once per version, so the FEX number (94–100 MB) sits a few MB above the qemu-only one (88–91) in that window only. Compaction in /init does nothing there (the pages are not in the allocator's lists yet) and compaction in the idle sweep buys 0–2 MB for a 4 ms call, so neither is adopted. |
| First release choices (maintainer, 2026-10-25) | `v0.1.0`, SemVer, an ordinary GitHub release; GPL source attached to every release as `dmx-sources-<version>.tar` (3a) instead of a three-year written offer; ad-hoc signing for v0.1.0, Developer ID signing and notarization from the next release (maintainer, 2026-10-25); the name stays "dmx", described as Docker-compatible, with a trademark notice. See [release.md](release.md#decisions-maintainer-2026-10-25). |
| dmx builds its own qemu-x86_64 with a 2^47 guest base (2026-10-25) | Upstream QEMU gives a 64-bit guest any host address; on the 48-bit aarch64 guest kernel that includes addresses above x86-64's 47-bit user space, and jemalloc (Redis) crashed. A default in the binfmt interpreter covers run, exec, fork and chroots; an environment variable would leak into containers and a wrapper breaks binfmt's `F`/`O`/`C`. Same pinned source, Alpine patches and configure line, one small patch; `QEMU_GUEST_BASE` still overrides. |
| Shared-file ownership stored in a host xattr; guests see only `user.*` xattrs (2026-10-25) | virtio-fs always mounts with default_permissions, so the guest kernel checks the owner it is told: with every host file shown as root's, non-root container users could not write to bind mounts or even to directories they had just made (postgres's initdb failed). chown and non-root creations store `uid:gid` in `com.dmx.owner`, as Docker's osxfs did with `com.docker.owner`; the host still checks access as the host user. Only `user.*` xattrs pass, so the guest cannot clear `com.apple.quarantine` or plant `security.capability`. |
| Data disk flushes stay `F_BARRIERFSYNC` (maintainer, 2026-10-25) | Plain `fsync`, as Lima/Colima use, makes warm `docker run` 125 → 76 ms, but the SSD may reorder writes across a power cut and corrupt the ext4 data disk (images, volumes); with the barrier a power cut loses only the last writes. See [benchmark.md](benchmark.md#warm-docker-run-profile-2026-10-25). |
| One long lived VM, not one VM per container | One kernel's overhead instead of N. Revisit per-container VMs for sandboxes (phase 9). |
| The daemon exits when idle; the CLI starts it if launchd does not (2026-10-24) | An idle dmx should cost nothing, not even a 4 MB daemon. `dmx install` is optional: without it `dmx exec` still just works, which matters for agents. One daemon per `DMX_HOME`, enforced by a lock file. |
| Docker from a read-only image unpacked onto the data disk, started on first use (2026-10-24) | Docker is ~170 MB unpacked: in the initramfs it would sit in guest RAM. A pinned image on a read-only disk is unpacked only when its sha256 changes, and dockerd starts only when `docker.sock` is first used, so a VM nobody runs Docker in costs nothing extra. |
| Drop dmx's own mappings of guest RAM after device traffic (2026-10-24) | macOS charges a page to `ri_phys_footprint` once per mapping; guest RAM is mapped by dmx and by stage 2, so pages a device filled counted twice (1 GB read = +2 GB). Remapping dmx's view onto itself (`mach_vm_remap` overwrite) after traffic leaves one mapping; devices fault pages back in. |
| Transparent huge pages off in the guest (2026-10-24) | With 16K pages a huge page is 32 MB. `madvise` (2026-10-23) still let qemu's 128 MB code buffer take 32 MB per x86 process (`sleep` 38 MB RSS, 5.4 MB without); nothing in dmx needs huge pages. Replaces the `madvise` choice. |
| Guest network is a user space NAT inside dmx, not vmnet (2026-10-24) | vmnet needs root or `com.apple.vm.networking`, which Apple grants on request (verified: an ad-hoc process gets VMNET_FAILURE, the entitlement gets it killed). Guest flows map onto host sockets like passt: no TCP stack, no second process, bounded buffers, and traffic is dmx's own so VPNs and firewalls apply. Costs: IPv4 only, no ICMP errors; inbound goes through vsock port forwarding. |
| `vm.overcommit_memory=1` (2026-11-04) | With memory plugged on demand, MemTotal says nothing about what the VM can reach, so the default heuristic refused mappings the VM could serve. LinuxKit sets the same value. |
| FEX holds a signal for a guest handler until the guest state is exact (2026-11-04) | Handlers may move the guest, and FEX can only show an exact state at checks at block entries, loop edges and system call starts. So the signal goes back to the kernel, blocked, until a check; the kernel keeps its mask and payload. Costs a store per block entry and loop edge, plus a few system calls per signal: 1-4% in the measured workloads. |
| The engine asks for macOS's local network permission when the VM starts (2026-11-04) | A launchd-started process has no terminal to inherit it from, and Apple offers no way around the prompt. Asking at VM start means the answer holds before the first real connection; waiting for a container to need the LAN made that connection fail with nothing saying why. The usage description gives the reason, and `dmx status`, `dmx doctor` and the log report the state. Blocked is not a doctor failure: images, the public internet and the Mac itself work, and the owner may have said no on purpose. |
| Guest IPv6 is a unique local prefix behind dmx's NAT (2026-10-25) | The guest cannot have the Mac's own prefix without a bridge (vmnet, which needs root). With fd64:646d:7800::/64 the guest's resolvers keep IPv4 first for names with both families (RFC 6724 label matching), so IPv6 adds IPv6-only destinations without making anything that works over IPv4 depend on the Mac's IPv6. AAAA records the Mac cannot route to are left out, as Docker Desktop does on a Mac without IPv6. |
| An unanswered AAAA does not fail a name that has an A record (2026-11-04) | Some networks never answer AAAA queries. macOS apps do not notice, but musl fails a whole lookup when either family's query fails, so a static uv in a container could not resolve `pypi.org`. Once a name's A lookup has found an address, its AAAA lookup waits 300 ms more and then reports no records. RFC 8305 waits for AAAA after A in the same way (50 ms). The guest prefers IPv4 for names with both families, so a late AAAA costs it nothing. Without an A answer nothing changes: SERVFAIL after 5 s, which the client may retry. An AAAA query with no A query beside it (`AF_INET6`, 2026-11-05) starts an A lookup of its own and waits 1 s after an address is found, longer because a real AAAA that comes late is that client's only answer. |
| DNS over TCP gets the same answers as DNS over UDP (2026-11-05) | A client retries over TCP when a reply comes back truncated, and that retry went to the first `nameserver` of `/etc/resolv.conf`, so it skipped macOS's resolver (split DNS, `.local`, the current network, the AAAA rule above). glibc sends both families on the retry and fails the lookup if the connection breaks waiting for one. The gateway now answers TCP itself through `HostDNS`, on a socket pair behind the guest's TCP flow, so no flow reaches the network and no permission applies. Replies go in the order asked, which every client takes. Over TCP, what `HostDNS` does not take (zone transfers, the root name, several questions, another opcode) gets NOTIMP rather than a server the Mac did not choose; a client that needs one can name the server. UDP still forwards those. Names in replies are compressed, as a resolver's are, so answers such as an S3 bucket's fit UDP and take no retry. |
| No host file I/O directly on guest RAM (2026-10-26) | Direct I/O (`F_NOCACHE`) between the disk image and guest pages corrupted guest memory while macOS was short of memory: zeroed page tables, stacks and lists crashed the guest kernel, and files were lost (18 of 28 fsck boots under swap, 0 of 36 after). macOS presumably moves or copies a page under a direct transfer, and the guest's stage-2 mapping then sees another page than the one it wrote once the page is compressed and comes back. virtio-blk copies through a buffer of its own (reads got faster: 0.9 → 1.8 GB/s for 1 MB reads); virtio-fs no longer passes the guest's O_DIRECT on as `F_NOCACHE`. `make pressuretest` reproduces the old bug. |
| Defaults and security follow Docker Desktop (2026-10-24) | Maintainer's rule: Docker must just work, and security choices match standard tools. So: host directories shared read-write at the same path (/Users, /Volumes, /private, /tmp, /var/folders), containers reach host services through `host.docker.internal` (`host.dmx.internal` also works), dmx port forwards bind 127.0.0.1 unless asked (Docker published ports follow their bindings), host user ↔ guest root on shares, `init_on_alloc` on as in stock kernels, no TLS tools in the base guest (dockerd does its own TLS). Port forwards persist and keep the 4 MB daemon up while they exist. MCP tools are `dmx_*`, argv-based, 8 KiB/120 s defaults. |
| No GitHub CI, no Homebrew dependency (2026-10-24) | Maintainer's choice: GitHub is only for distribution (source and releases). Checks run locally before a release (`make build`, `swift test`, selftest, daemontest, dockertest). dmx ships its own pinned Docker CLI tools instead of relying on Homebrew. |
| dmx ships the docker CLI, Compose, Buildx and the keychain credential helper (2026-10-24) | Docker Desktop does, and users should not need Homebrew. Pinned upstream darwin-arm64 builds (the static CLI is trust-on-first-download: Docker publishes no checksum for it). Plugins through `cliPluginsExtraDirs`; no shell rc files edited. All Apache-2.0. |
| Sandboxes are containers in the one VM (2026-10-24) | No state of dmx's own to clean up (labels), egress rules inside each sandbox's namespace cover every protocol. Isolation is Docker's: a guest kernel exploit reaches the whole guest and its shares; per-sandbox VMs are a possible later step for hostile code. |
| Guest memory beyond 1 GB is hotplugged with virtio-mem (2026-10-24) | The memmap (struct page) costs ~16 MB/GB with 4K pages (about 4.7 MB/GB with the earlier 16K kernel) even for unused RAM known to Linux. Plugging on demand makes the ceiling free until used. Under host pressure, unplug spare RAM first; the balloon squeezes boot RAM and blocks that cannot be removed. |
| 4K Linux pages for x86 compatibility (2026-10-25) | The image matrix exposed Python shared-library mapping and Java partial msync failures on the previous 16K kernel. A 4K control resolved them for the same image digests and QEMU. At 2 CPUs/4G, idle rose from 64–66 to 77–78 MB; virtio-mem limits the memmap cost to present RAM. Default kernel is now 6.18.58-dmx-4k. A bounded whole-free-list reporting pass replaces the upstream 1/16 budget, which took 8–10 s to return 1 GB on 4K; reporting remains idle when no pages are freed. Redis amd64 still has a separate QEMU address-layout issue (compatibility.md). |
| `dmx install` links `~/.docker/run/docker.sock` to dmx's socket, not `/var/run/docker.sock` (2026-10-27) | A user hit a tool that ignores docker contexts and tries only Docker Desktop's paths (`/var/run/docker.sock`, `~/.docker/run/docker.sock`, `~/.docker/desktop/docker.sock`). The second is in the user's home, so a symlink needs no sudo; one Docker Desktop serves stays. `/var/run` needs root (Docker Desktop's privileged helper, OrbStack's admin prompt) and dmx does not prompt, so README points those tools at `DOCKER_HOST`. |
| CLI remains independent; add a manually launched menu app (2026-10-29) | Supersedes the initial CLI-only choice. The maintainer approved launching dmx.app from the app launcher, engine/container/memory controls and errors; normal quit and idle engine stop also close the menu process. No login item or periodic status polling; pay for the UI only while using it. |
| Kernel hardening over a few MB (2026-10-24) | Maintainer's choice: `rodata=noalias` would save 4 MB at 8G (page tables of a page-by-page linear map) but leaves the linear alias of kernel text writable, so the default stays `rodata=full`. |
| Memory savings are always on | Balloon, idle stop and cache trimming are defaults, not options. The user's standing preference: improvements are not toggles. |
| Docker compatibility first via dockerd in the guest | Gets `docker run` working early; own runtime replaces pieces later. |
| Alpine Linux artifacts, pinned by sha256 | Small, musl, official signed packages. A custom kernel is allowed when needed (see phase 3). |
| Apache-2.0 | Same as Docker/moby and containerd; includes a patent grant. |
| State in `~/.dmx`, override with `DMX_HOME` | Simple for people and agents; easy to sandbox in tests. |
| Local names listen on 0.0.0.0:80/443 and take only loopback connections (2026-11-20) | macOS refuses a user `127.0.0.1:80` (EACCES) but allows the wildcard. Closing every connection whose local address is not 127/8 keeps other machines out without a root helper or pf rule. A container publishing 80/443 still takes the port (names give it up and take it back). DNS answers A 127.0.0.1 for every name under dmx.local and no AAAA, so there is one IPv4 listener per port. |
| The names CA is name-constrained, its key in a file, trusted in the user's login keychain (2026-11-20) | `permittedSubtrees dNSName dmx.local` (critical) makes macOS reject anything else it signs (unit test fails without it), so trusting it is not trusting a general root. A key file (0600) instead of a keychain item avoids keychain prompts after every re-signed build. User-domain trust needs only the user's password; the resolver file is the one administrator step. |
| The daemon keeps the guest clock on the host's (2026-11-06) | The guest counter stops while the Mac sleeps and the guest has no other time source, so a locked Mac's guest stayed behind after waking (maintainer report). After sleep or a step of the Mac's clock the guest is stepped at once (seen every 15 s and before each Docker, port or exec request); every 60 s an offset under 128 ms is slewed, as NTP clients do, so a periodic sync never sets the clock back. Host-driven like the other engines' time sync, no NTP daemon in the guest. |

## Phases

Status: `[x]` done, `[ ]` to do. Each phase lists how to tell it is done.

### Phase 1: Boot a Linux VM (done)

- [x] Swift package, `dmx` binary, ad-hoc signed with `com.apple.security.virtualization` (`make build`)
- [x] Guest build from pinned Alpine 3.24 minirootfs + linux-virt 6.18 (`make guest`):
      raw arm64 `Image` extracted from the EFI zboot `vmlinuz`, initramfs with 25 modules
- [x] `guest/init` as PID 1: mounts, cgroup2, loads balloon/vsock/rng modules, shell on hvc0
- [x] `dmx doctor` (host, entitlement, guest files)
- [x] `dmx boot` with an interactive console (raw tty, Ctrl-C goes to the guest, Ctrl-] powers off)
- [x] `dmx boot --selftest --json` (boot, guest reports, power off)

Done when: `make build guest selftest` passes. Measured: boot 0.7 s, guest uses 64 MB inside.

### Phase 2: Guest agent and control channel (done)

- [x] `guest/agent` Rust crate, built for `aarch64-unknown-linux-musl` from macOS with
      `rustup target add` + the bundled `rust-lld` (no zig or Linux C toolchain needed).
      `make guest` builds it (`cargo build --locked`) and puts it at `/sbin/dmx-agent`.
- [x] Protocol over vsock port 1024, specified in [agent-protocol.md](agent-protocol.md):
      length-prefixed frames carrying JSON or stdin/stdout/stderr bytes, versioned by `hello`.
- [x] Agent calls: `exec` (streams, tty, resize, signal, exit code), `stats` (meminfo,
      per-cgroup `memory.current`), `drop_caches`, `shutdown`, `time_sync`.
- [x] Host side `AgentClient` in DMXCore via `VZVirtioSocketDevice.connect(toPort:)`: one
      connection for control calls, one per exec. Retries until the agent listens.
- [x] `dmx boot --selftest` drives the agent (exec with stdin, stderr, exit code, tty, a missing
      binary; modules; drop_caches; stats) and powers off through it. `/init` no longer has a
      selftest mode.
- [x] The hvc0 console stays as a debug fallback (`dmx boot`); `/init` restarts the agent if it dies.

Done when: the selftest runs `uname -a` through the agent and gets stats as JSON. Measured: agent
answers 0.35 to 0.5 s after `start()`, clean shutdown through the agent takes 15 ms.

### Phase 3: Own VMM on Hypervisor.framework (done)

Virtualization.framework never gives guest memory back while the VM runs (see Findings), so dmx
runs its own VMM, in Swift in `Sources/DMXCore`, on Hypervisor.framework. Guest RAM is memory dmx
maps itself, so dmx decides when it goes back to macOS. Needs macOS 15 (`hv_gic_create`).
Measure boot time and idle footprint at each step against the VZ numbers (8G: 181 MB, agent up in
~0.3 s).

- [x] Boot to a kernel console (`dmx boot --vmm hvf`, `Sources/DMXCore/HV`): `com.apple.security.hypervisor` entitlement; guest RAM from
      `mmap` mapped with `hv_vm_map`; in-kernel GICv3 (`hv_gic`); a device tree (memory, cpus with
      PSCI, GIC, arch timer, PL011 UART, chosen with bootargs and initrd); the raw Image and the
      initramfs loaded into guest RAM; one thread per vCPU; exits for MMIO data aborts, PSCI over
      HVC (VERSION, CPU_ON, SYSTEM_OFF, SYSTEM_RESET), WFI and the vtimer. Console on a PL011.
      10 vCPUs come up; shell prompt on ttyAMA0 0.18 to 0.57 s after start; idle CPU ~0%.
      WFI waits are capped at 1 ms because SGIs between vCPUs are invisible to us; revisit.
- [x] virtio-mmio transport with split virtqueues, shared by every device. `/init` loads
      `virtio_mmio` (a module in the current kernel config) before the other virtio modules.
- [x] virtio-console (hvc0) for the debug console, and virtio-rng.
- [x] virtio-vsock: the host end of each stream is one end of a Unix socketpair, so
      `AgentConnection` is unchanged. Credit flow control both ways; data the guest sent before
      SHUTDOWN is flushed before the connection closes.
- [x] `hostFootprint()` for the new VMM: `ri_phys_footprint` of the dmx process.
- [x] Switch `Machine` to the new VMM so the selftest passes unchanged, then remove the
      Virtualization.framework backend. Done: `Machine` is the Hypervisor.framework VM, the
      only entitlement is `com.apple.security.hypervisor`, doctor checks `kern.hv_support`.
- [x] virtio-balloon with free page reporting (`VIRTIO_BALLOON_F_REPORTING`): for each reported
      range, `hv_vm_unmap`, `madvise(MADV_FREE_REUSABLE)`, `hv_vm_map` again. Deflate on OOM is
      offered; inflated pages are released the same way. The stats queue is left for the memory
      controller (phase 4). The selftest checks it: 1 GB touched and freed must come back
      within 10 s (`reclaim`).

Done when: the selftest passes on the new VMM, boot time and idle footprint are no worse than on
VZ, and after the guest touches and frees 1 GB the host footprint falls back within 10 s.
Result: agent up in ~0.3 s, idle 172 MB at 8G (VZ 181), 1 GB comes back in 0.5 to 2 s.

### Phase 4: Memory (done)

This is the core feature. Measure before and after every change and log numbers below.

- [x] Host footprint measurement (on VZ): `Machine.hostFootprint()` finds the
      `com.apple.Virtualization.VirtualMachine` XPC process whose responsible pid is us
      (`responsibility_get_pid_responsible_for_pid`; falls back to "appeared after we created the
      VM") and reads `ri_phys_footprint` with `proc_pid_rusage`. Selftest JSON has `host`
      (`pid`, `footprint_mb`, `peak_footprint_mb`), read after drop_caches. Status JSON comes in phase 5.
- [x] Shrink the baseline that scales with the ceiling (was 2G → 170 MB, 8G → 356 MB host
      footprint while the guest used 64 MB). Now 2G → 137 MB, 8G → 181 MB, about 7 MB/GB.
      1. [x] What the kernel touches at boot for the whole ceiling. Host footprint ≈ guest
         "reserved" (dmesg `Memory:` line) + guest used, and reserved explains the whole slope.
         SWIOTLB was sized to the ceiling (64 MB at 8 GB, zeroed by memblock); `swiotlb=noforce`
         is now a default kernel arg (8G: 356 → 291 MB). What scales now is the memmap,
         16 MB/GB (128 MB at 8 GB). `init_on_alloc=0` and `rodata=on` change nothing at idle;
         no page poisoning, KASAN or page_owner in the Alpine config.
      2. [x] A custom kernel: initially 16K pages; now 4K for image compatibility (2026-10-25 decision).
         `make kernel` (`scripts/build-kernel.py`) builds kernel.org
         6.18.58 with Alpine's trimmed virt config, 48-bit VA, no debug info/BTF/module
         signing/GCC plugins, inside a dmx VM booted from the stock Alpine kernel, with a pinned
         offline toolchain (34 Alpine apks). `make guest` uses it. 8G: 291 → 181 MB.
      3. [x] Early balloon inflation: not needed for the baseline. Pages the guest never touches
         are never backed, so there is nothing to give back at boot. The balloon matters for
         memory touched and then freed, which is the balloon controller task.
- [x] Shrink the fixed part: 8G 173 → 145 MB, 2G 126 → 114 MB. Measured by host page
      (`mincore` on guest RAM) against guest `/proc/kpageflags`. Now default kernel args:
      fixed dentry/inode/TCP hash sizes (−15 MB; the kernel sized them to the ceiling), free page
      reporting from order 5 (512 KB), per-CPU free lists capped at ~1 MB per vCPU (they could hold
      38 MB each, unreported). The dmx guest drops apk and OpenSSL from the initramfs (−6 MB of
      shmem; the `make kernel` bootstrap guest keeps them). What is left at 145 MB: guest pages
      121 MB (memmap 32, kernel image 29, slab 23, unattributed page allocations 20, reserved
      other 7, shmem 5), dmx's own memory 5 MB, and ~24 MB that `ri_phys_footprint` charges to
      the process but that is neither a guest page nor a dmx region (see Findings).
- [x] dmx's own memory when streaming: 100 MB of guest stdout through `dmx boot --` peaked at
      349 MB and left 90 MB behind. Two causes: each vsock connection queued bytes in a `Data`
      whose `removeFirst` keeps the consumed front allocated, so it grew by everything that
      passed (500 MB streamed: 637 MB); and exec output went into an unbounded
      `AsyncThrowingStream`. Now a `ByteQueue` that reuses consumed space, and exec output is
      read from the socket only as the caller consumes it, so the guest waits on vsock credit.
      500 MB out: peak 157 MB (idle 145). 500 MB in: peak 151 MB.
- [x] Memmap scales with the ceiling: the guest boots with 1 GB and our virtio-mem device
      (`HV/VirtioMem.swift`, policy `HV/MemoryPlugPolicy.swift`) plugs the rest of the ceiling in
      32 MB blocks as needed, from the balloon's stats queue: keep 1 GB available plus 0.5 s of
      current growth, unplug after 5 s with more than 1.5 GB available (was 30 s before 4K
      memmap costs made it miss the 10 s return goal); poll at least once per second during that
      countdown. The guest onlines plugged
      memory as movable (`memhp_default_state=online`, `online_policy=auto-movable`). Idle footprint
      ~80 MB on the earlier 16K kernel at any ceiling. `CONFIG_VIRTIO_MEM` is built in on the
      current 4K kernel; it no longer needs a module.
- [x] Each vCPU costs ~2.3 MB of guest memory at idle (1 vCPU 125 MB, 10: 147 at 8G before the
      kernel trim). `slub_max_order=1` (default now) took 10 vCPUs to 141 MB. Taking 9 vCPUs
      offline at idle gives back only 2 to 5 MB (121 → 116 to 119 MB with the trimmed kernel):
      per-CPU areas and parked kthreads stay. Not worth an idle policy. Trying it found that a
      vCPU turned off and on again crashed the guest (fixed, and the selftest checks it).
- [x] Trim the kernel config to what dmx and Docker need (`CONFIG` in `scripts/build-kernel.py`,
      checked after olddefconfig by `MUST`; `--config-only` writes the resulting .config in ~30 s).
      Built in: virtio-mmio, balloon, vsock, rng, blk, net, fs, ext4, overlay, zram. Out: ACPI,
      EFI, PCI, NUMA, 32-bit user space, other platforms, real hardware, KVM, sleep, kexec, audit,
      IMA, KFENCE; NR_CPUS 4096 → 64; THP default madvise. Built-in symbols 1579 → 1179, modules
      894 → 653. Build 2 h 21 min → 19 min. 8G 141 → 120 MB, 2G 109 → 87 MB, agent up in 140 to
      180 ms. Netfilter, bridge, veth, overlay, namespaces and all cgroup v2 controllers still work.
- [x] Memory controller in the daemon (`Daemon/MemoryController.swift`, [daemon-protocol.md](daemon-protocol.md)):
      host pressure from `DispatchSource.makeMemoryPressureSource`. Normal: after 30 s with no exec
      and the guest under 5 % of a CPU, trim clean page cache to 16 MB (`memory.reclaim` with
      swappiness 0). Warning: trim at once, then after 5 s idle. Critical: also push cold anonymous
      and tmpfs pages to zram and reduce free headroom to 256 MB; unplug spare RAM before using
      the balloon for boot RAM and blocks that cannot be removed. After critical, warning
      restores 1 GB headroom; normal restores the usual policy and deflates the balloon.
      `dmx status` shows a `memory` object; actions are logged with `memory:`.
- [x] Guest policy: zram swap (lz4, a quarter of the ceiling) turned on by the agent the first time
      the guest is squeezed or passes half its ceiling (its empty metadata costs memory;
      the earlier 16K measurement was ~3.5 MB for 2G swap);
      `vm.swappiness=100` and `vm.page-cluster=0` with it. Transparent huge pages off (`never`; was `madvise` until qemu's code buffer took 32 MB per x86 process).
      `init_on_alloc` stays on: on dmx's VMM inflating costs CPU (~1.5 s for 7.8 GB), not memory.
- [x] Freed guest blocks under 512 KB (after connection bursts, small-file work): when idle, the
      controller lowers free page reporting to 16 KB (order 2 at 4K, order 0 at 16K) and has every
      slab cache free its empty slabs (agent `reporting_order`, `shrink_slabs`); 512 KB reporting
      returns on the next use (order 7 at 4K, order 5 at 16K).
      Footprint returns to idle + 1 to 6 MB; idle CPU unchanged. ~10 MB after network traffic stays
      (probably virtio-net rx buffers).
- [x] Host pressure drives the controller above. `memory_pressure -S` needs root, so tests use the
      daemon's `simulate_pressure` method.
- [x] Expose virtio-mem state in `dmx status` (text and JSON, also MCP): `memory.plug` has boot,
      requested and plugged MB and plug/unplug request counts. Requested/plugged cover only the
      added region; present RAM is boot + plugged, independent of the configured ceiling.
- [x] Coordinate hotplug and pressure: remove spare RAM immediately at critical (no normal delay),
      leaving 256 MB plus growth-rate headroom. Keep the balloon deflated during unplug progress;
      after 5 s without progress, use it for blocks that remain. Boot-only guests retain the
      balloon fallback. `make daemontest` verifies growth, removal, allocations under critical,
      warning/normal recovery and the no-hotplug fallback on the real VM.

Done when: idle VM host footprint is under 150 MB at an 8 GB ceiling, and after a container that
uses 2 GB exits, footprint falls back within 10 s. Numbers recorded in the log.

### Phase 5: Daemon and lifecycle (done)

- [x] `dmx daemon` (`Sources/DMXCore/Daemon`): owns the VM, control socket `~/.dmx/dmx.sock`
      speaking the agent protocol's framing ([daemon-protocol.md](daemon-protocol.md)), errors with
      the CLI's codes. An exec is relayed byte for byte between the client and the agent. One
      daemon per `DMX_HOME` (flock); without launchd, `start`/`exec`/`shell` spawn it detached
      when nothing answers, so dmx works without installing anything. `Machine` now waits for its
      vCPU threads and destroys the VM on stop, so one process can boot again after a stop.
- [x] launchd user agent with socket activation (`dmx install` / `dmx uninstall`, label
      `io.github.cothis.dmx`, `ThrottleInterval` 1, `ProcessType` Interactive). Install asks a
      CLI-started daemon to quit first; uninstall's SIGTERM powers the guest off cleanly.
- [x] `dmx start`, `dmx stop`, `dmx status --json` (state, uptime, cpus, ceiling, guest used, host
      footprint, clients, execs, idle timeout and time left). `containers` is null until phase 7.
- [x] Idle stop: no connection that used the VM for `idle_timeout` (default 5 min) → power off
      through the agent; VM stopped and no client for 10 s → the daemon exits; the next
      connection starts one. `status` calls do not count as use. No snapshots: a cold boot is
      0.15 to 0.25 s, so restoring one has nothing to win.
- [x] `dmx exec [-t] [-e K=V] [-w dir] -- cmd` and `dmx shell` through the daemon and agent:
      stdin, exit status, pty with window size changes, SIGINT/SIGTERM/SIGHUP passed on, and a
      killed client kills its guest process. Fixed on the way: every guest process started with
      SIGINT and SIGQUIT ignored (inherited from `/init`'s background subshell), so Ctrl-C did
      nothing; the agent now resets signal dispositions before exec.
- [x] `dmx config get/set/unset` (cpus, memory, idle_timeout) stored in `~/.dmx/config.json`,
      read at each boot.
- [x] `make daemontest` (`scripts/test-daemon.py`): all of the above on the real VM in a
      throwaway `DMX_HOME`, about 45 s.

Done when: after `dmx install`, connecting to the socket boots the VM, and an idle VM disappears and its processes exit.
Result: verified with launchd and without; see Findings for timings and memory.

### Phase 6: Storage, network, file sharing (done)

- [x] Data disk: `$DMX_HOME/data.img` (sparse, `disk_size` default 64G, applies at creation) on our
      virtio-blk (`HV/VirtioBlock.swift`: `F_NOCACHE` through a bounce buffer, never direct I/O on
      guest pages (2026-10-26, see Decisions), flush = `F_BARRIERFSYNC`, discard and
      write-zeroes punch holes, requests off the vCPU thread, image locked against a second VM).
      `/init` formats a blank disk with pinned e2fsprogs (deleted after mount), ext4 at /var/lib
      with discard; the agent freezes it before power-off. Checked at every boot (e2fsck -p, then -fy
      if that cannot repair it; 2026-10-25), and grown when `disk_size` is raised. The idle sweep
      also trims it (FITRIM, 2026-10-27): online discard misses blocks freed by a journal replay
      or e2fsck, or whose discard a killed VM lost, and one Mac's data.img held 5.9 GB for 260 MB
      of data until a manual fstrim.
- [x] Network: our virtio-net (MTU 65520, mergeable rx buffers, no checksums) with a passt-like
      user space NAT in dmx ([network.md](network.md)): guest TCP/UDP/ICMP echo flows mapped onto
      host sockets, no TCP stack of our own; DNS on the gateway forwarded to the host's first
      nameserver; static guest config 192.168.127.2, gateway .1, `host.dmx.internal` =
      192.168.127.254 = host loopback. HTTP from the internet works. HTTPS in the guest needs
      OpenSSL and the CA bundle (+12 MB idle), not adopted. Left: IPv6, ICMP errors, split DNS.
- [x] Port forwarding: `dmx port add/rm/ls` ([daemon-protocol.md](daemon-protocol.md)): a daemon
      listener (127.0.0.1 unless given) → a vsock stream per connection → agent `connect` to the
      guest's loopback. Saved in `$DMX_HOME/ports.json`; while forwards exist the daemon stays up
      (4 MB with the VM stopped) and the first connection boots the VM; open connections count as
      use. Half close both ways (vsock now answers host EOF with SHUTDOWN, not RST). Callable from
      code for phase 7. Found on the way: two exec data-loss bugs (agent sent `exit` before output
      stuck behind a slow host; the relay discarded a finished peer's output when a write failed).
- [x] Our virtio-fs device (`HV/VirtioFS.swift`, FUSE server `HV/FUSEServer.swift`): `shares` config
      (default `~` read-write; `path:ro`, `none`) mounted at the same path by `/init`. Containment:
      every lookup is relative to the share root's descriptor with `O_NOFOLLOW_ANY`, host symlinks
      are returned as links, never followed; read-only enforced on the host; setuid/setgid dropped.
      Host user ↔ guest root, others nobody, unless an owner is stored (below). 1 s attribute cache
      (like virtiofsd cache=auto) plus a re-lookup when opening a file the host changed. `make test`
      covers hostile requests. Left: ACLs, DAX.

Done when: the guest can `wget` from the internet, a guest web server is reachable on `localhost`, and a host directory is readable/writable in the guest.

Follow-ups beyond the completed acceptance criteria:

- [x] Storage: fsck at boot (2026-10-25): `e2fsck -p`, and `e2fsck -fy` when preen mode cannot
      repair the disk; output kept in `/var/lib/dmx/log/fsck.log` unless the disk was clean;
      `broken_system_clock` because the guest has no real-time clock until the host sets it.
- [x] Storage: growing the data disk (2026-10-25): a raised `disk_size` grows `data.img`
      (sparse `ftruncate`) before the next boot, and the agent grows ext4 online
      (`EXT4_IOC_RESIZE_FS`) before it answers the host. A smaller `disk_size` is ignored with a
      log line: disks do not shrink.
- [x] Network: split DNS (2026-10-25): guest DNS over UDP is answered by macOS's resolver
      (`DNSServiceQueryRecord`, `HostDNS.swift`): VPN per-domain servers, `.local` names, network
      changes. Missing names get an empty NOERROR (mDNSResponder does not tell them apart).
- [x] Network: DNS replies as a resolver sends them (2026-11-05): names compressed, so an S3 bucket's
      answer fits UDP; DNS over TCP answered through `HostDNS`, not the first `nameserver`.
- [x] Network: IPv6 (2026-10-25): the guest has fd64:646d:7800::2/64 next to its IPv4 address;
      the gateway answers neighbor solicitations and ping on ::1, DNS on ::1 port 53, and ::254 is
      the Mac's ::1. TCP, UDP and ICMPv6 echo map onto the Mac's IPv6 sockets. AAAA records the
      Mac has no route to are left out. dockerd keeps Docker's default `ip6tables` (no longer
      forced off), so `docker network create --ipv6` networks reach out through NAT66.
- [x] Network: ICMP errors to the guest (2026-10-25): destination unreachable when the Mac
      cannot reach a TCP or UDP destination (network, host, prohibited) or a UDP port is closed,
      so connects fail with the real reason and UDP clients do not wait. Time exceeded and
      packet too big are not generated (see network.md).
- [x] Port forwarding on the Mac's IPv6 too (2026-10-25): `-p 8080:80` listens on `::` as well as
      0.0.0.0, and 127.0.0.1 forwards (`dmx port add`'s default) on ::1, as Docker Desktop does;
      TCP and UDP. The IPv6 socket is best effort (logged if taken).
- [x] File sharing: Unix sockets, xattrs and stored ownership (2026-10-25). A guest `bind()` in a
      share leaves a host socket file (bound with `pthread_fchdir_np`, as macOS has no bindat) and
      guest programs connect through the guest kernel. `user.*` xattrs only, stored under the same
      names; host namespaces (quarantine, provenance) stay hidden and unchangeable. chown by guest
      root, and files a non-root guest user creates, store `uid:gid` in the host xattr
      `com.dmx.owner`; virtio-fs mounts with default_permissions, so this is what lets a non-root
      container user write to a bind mount it was given (postgres's data directory). Owner reads
      are cached per node by ctime. FUSE 7.33 with `HANDLE_KILLPRIV_V2`: dmx clears setuid/setgid
      on write, truncate and chown, and the guest stops asking for `security.capability` before
      every write.
- [x] The Mac's SSH agent in containers (2026-10-25), as on Docker Desktop: the agent listens on
      `/run/host-services/ssh-auth.sock` (0666) and opens a vsock stream to host port 1025 per
      connection; the vsock device now accepts guest-initiated connections on ports the host
      listens on (`VirtioVsock.listen`, `HostServices.swift`). The host side uses the daemon's
      `SSH_AUTH_SOCK`, else launchd's, else macOS's own `com.openssh.ssh-agent` socket.
- [ ] File sharing: ACLs and DAX; other host Unix sockets reachable from containers.

### Phase 7: Docker compatibility (done)

- [x] dockerd 29.9.2, containerd 2.3.7, runc 1.4.3, tini, iptables (nf_tables), libseccomp and the CA
      bundle from pinned Alpine apks in `docker.img` ([docker.md](docker.md)): a read-only virtio-blk
      disk (header + gzip'd tar, 52 MB) that `guest/docker` unpacks onto the data disk when its
      sha256 changes; the initramfs grows by 3 KB. dockerd starts on the first `docker.sock`
      connection after a boot (agent `docker_start`), in its own mount namespace on a
      switch_root-style root so runc keeps `pivot_root`. Running containers and open Docker
      connections count as use; `containers` in `dmx status`.
- [x] `~/.dmx/docker.sock` (0600) forwarded to the guest's `/var/run/docker.sock` over vsock (agent
      `connect` takes a Unix path); a second launchd socket `Docker` activates the daemon.
- [x] `dmx install` creates and selects a `docker context` named `dmx`; `dmx uninstall` removes it.
- [x] Published ports follow Docker's start/die events like Docker Desktop: `-p 8080:80` on 0.0.0.0,
      `-p 127.0.0.1:...` on loopback; shown as `(docker)` in `dmx port ls`, never persisted.
      UDP published ports too (one vsock stream per peer, datagrams framed). A taken host port fails
      `docker run`/`compose up` with Docker Desktop's error: every docker.sock connection goes through
      a proxy (`DockerProxy.swift`) that takes the ports before dockerd starts the container.
- [x] Bind mounts through virtio-fs; default shares are Docker Desktop's (`/Users`, `/Volumes`,
      `/private`; dockerd sees `/tmp` and `/var/folders` as the Mac's). `host.docker.internal` and
      `gateway.docker.internal` answered by the NAT's DNS; `host-gateway` is the Mac.
- [x] x86_64 binaries through QEMU user mode: a static `qemu-x86_64` 11.0.3 (since 2026-10-25 built
      by `make qemu` from pinned source like Alpine's, plus a guest-base patch) registered with binfmt_misc, flags `POCF` (Docker Desktop uses `CF`; `P` keeps
      argv[0]). Carried at the end of docker.img and unpacked onto the data disk on first boot
      or a version change, so qemu uses guest RAM only while x86 code runs (initramfs 3.1 → 2.1 MB).
      The current 4K kernel restores partial-page mappings, msync, zeroing and guard-page
      semantics; `make x86test` now requires the 4K probes to pass. The 16K limitations remain
      in Findings as historical measurements. x86_64 programs only see addresses below 2^47, which
      jemalloc needs ([compatibility.md](compatibility.md)).
- [x] `make dockertest` (`scripts/test-docker.py`, 57 checks in the current run): hello-world, `run -it`, BuildKit,
      compose with a volume, published TCP/UDP ports and a bind mount, taken-port errors, restart
      policies, amd64, idle stop with Docker and the context, using only dmx's bundled tools.

Done when: the test suite passes with the stock `docker` CLI.
Result: passes with dmx's docker 29.9.2, Compose 5.6.1 and Buildx 0.38.1. Containers with a restart policy
come back at boot (agent `docker_autostart` reads dockerd's records; no dockerd otherwise); dmx
does not start at login, so after a Mac reboot they wait for the VM to boot. `docker build` uses
BuildKit through dmx's Buildx; the deprecated legacy builder remains available through Docker's
`DOCKER_BUILDKIT=0` setting.

### Phase 8: Own runtime

- [ ] OCI image pull and unpack (registry auth, layers, content store) in Rust.
- [ ] overlayfs snapshotter.
- [ ] Container runtime: namespaces, cgroups v2, seccomp, capabilities (study youki/runc).
- [ ] Serve a subset of the Docker Engine API from dmx itself; replace dockerd piece by piece while the phase 7 suite keeps passing.

### Phase 9: AI native (done)

- [x] `dmx mcp` (`Sources/DMXCore/MCP`, [mcp.md](mcp.md)): stdio JSON-RPC serving MCP 2026-07-28
      (`server/discover`, per-request `_meta`) and the `initialize` revisions 2024-11-05 to
      2025-11-25. Tools `dmx_exec`, `dmx_status`, `dmx_start`, `dmx_stop`, `dmx_config_get`,
      `dmx_config_set`. One daemon connection per call, so idle stop still works. `make mcptest`.
      Sandbox and logs tools are implemented below.
- [x] Sandboxes ([sandbox.md](sandbox.md)): containers in the guest with a policy: network none / all /
      IPv4 allowlist (iptables in the sandbox's own network namespace, `NET_RAW` dropped), host paths
      read-only unless granted and only under the shares, cpu/memory/pids limits, TTL enforced by
      the daemon's `SandboxReaper` even after the client left. State lives in container labels.
      CLI `dmx sandbox …`, MCP `dmx_sandbox_*`, `make sandboxtest`. Isolation is Docker's.
- [x] Checkpoints: `docker commit` (filesystem only); rollback and fork from a checkpoint or the
      current state.
- [x] Output limits: head and tail per stream (default 8 KiB, at most 1 MiB), cut on UTF-8
      boundaries, with a marker giving the bytes left out and totals; bounded memory while reading.
      Timeout and cancellation kill the guest process group. `dmx_logs` reads container logs with
      the same caps and a pattern-based summary (counts, first and last error-looking lines).

### Phase 10: Release

- [x] `make install`: copies dmx to `~/.local/bin` (`PREFIX` to change), no sudo, and repoints the
      launchd agent if it is installed. Building from source still needs Xcode, Python and Rust.
- [x] `dmx tools install` (also part of `dmx install`): the docker CLI 29.9.2, Compose 5.6.1, Buildx
      0.38.1 and the keychain credential helper from upstream, pinned by sha256, in `~/.dmx/bin` and
      `~/.dmx/cli-plugins` (through `cliPluginsExtraDirs`, as Docker Desktop does), `docker` linked
      into `~/.local/bin` when that is on PATH. `docker build` uses BuildKit. No Homebrew.
- [x] Guest downloaded and verified by dmx (`GuestStore`): `dmx-guest-<v>.tar.gz` from
      `<base>/<tag>/` (`DMX_RELEASE_URL`, default the GitHub releases) when the guest is missing or
      from another release, checked against sha256s compiled in (`GuestPin.swift`). A local
      `make guest` build is left alone. `dmx guest [fetch]`; doctor reports the guest's origin.
- [x] `make release VERSION=x` (`scripts/release.py`, [release.md](release.md)): binary tarball, guest
      archive, SHA256SUMS, kernel config, third-party list with licenses, `install.sh` with the
      version and sha256 baked in (installs to `~/.local/bin`, no sudo, no Homebrew).
- [x] Digest-pinned popular-image matrix on arm64/amd64 ([compatibility.md](compatibility.md),
      `make imagetest`): nine images, real SQL/WAL, HTTP, persistence, Java/JIT and mmap work.
      16K control 15/18; 4K control 17/18. Python and Java failures resolved by 4K pages.
- [x] Default-layout amd64 Redis allocator failure fixed: dmx builds qemu-x86_64 (`make qemu`,
      pinned QEMU 11.0.3, Alpine's patches and configure line) with a 2^47 x86_64 guest base, so
      guest addresses stay in x86-64's 47-bit user space. Default matrix 18/18 without any
      setting; `make x86test` checks the address range (with an upstream-layout control) and
      Python with jemalloc and mimalloc preloaded.
- [x] Comparison with Docker Desktop 4.96.3, OrbStack 2.2.5 and Colima 0.10.3 at 2 CPUs/4 GiB,
      three alternating rounds, host load 2–6 ([benchmark.md](benchmark.md#results-2026-10-25)):
      idle 180 / 528 / 1097 / 1176 MB (dmx / OrbStack / Colima / Docker Desktop); after freeing
      2 GiB dmx and OrbStack return within seconds, the VZ engines keep it. dmx's warm `docker run`
      (118 ms) trails Colima (73) and Docker Desktop (99). Quiet-Mac rerun 2026-10-26
      ([benchmark.md](benchmark.md#results-2026-10-26-quiet-mac)): idle 198 / 530 / 1093 / 1053 MB,
      the same picture with narrow ranges; `docker run` 101 / 95 / 52 / 67 ms.
- [x] dmx's idle CPU, 1.4 % of one core at 2 CPUs (other engines 0.4–0.6 %): the idle trim
      repeated every 5 s, because `memory.reclaim` took dockerd's and containerd's file pages,
      which they read back. Trimming once per idle spell: 0.57 % (benchmark, three runs).
- [x] An idle footprint that reads ~100 MB higher in some runs (2026-10-26): the reading fell
      before the idle trim, which takes ~70 MB back 30 s after the last activity. `benchmark.py`
      samples the whole idle window now (floor and steady state), so the number cannot land on
      the edge of the trim again.
- [x] 32-bit x86 images (2026-10-26): `linux/386` runs under FEX. `/init` registers a second
      binfmt entry for `EM_386` with FEX, and dmx's patch makes the page a 32-bit program enters
      the kernel through executable. Image matrix 24/24 across arm64, amd64 and 386.
- [x] x86_64 images faster than QEMU (maintainer, 2026-10-26): FEX-Emu (FEX-2610, MIT) is the
      default binfmt handler, built by `make fex` as a static musl PIE from pinned sources with a
      dmx patch; the guest kernel carries Asahi's `PR_SET_MEM_MODEL` patches, so FEX runs x86
      code with the CPU's TSO mode instead of barriers. QEMU stays as `x86_emulator qemu`. x86test
      runs both (36/36): sha256 1.3× native (QEMU 3.3×), python loop 8.6× faster. Image matrix
      amd64 9/9 with each ([compatibility.md](compatibility.md#amd64-through-fex-emu-2026-10-26)).
- [x] Node started slower under FEX (2026-10-26): multiblock compiled superblocks of up to 5000
      x86 instructions out of code that runs once. A translated block now holds 150, so
      `node -e 0` takes 260 ms against QEMU's 386 and nothing measured got slower.
- [x] Release decisions (2026-10-25): `v0.1.0`, attached sources, ad-hoc signing, name "dmx".
      `release.py` builds `dmx-sources-<version>.tar` (467 MiB, byte-identical for the same
      inputs): aports directories and sha512-checked distfiles of all 21 Alpine source packages,
      kernel and QEMU tarballs, patches, config and recipes. No written offer.
- [x] First public release [v0.1.0](https://github.com/cothis/dmx/releases/tag/v0.1.0)
      (2026-10-25): binary, guest archive and source bundle on GitHub Releases, downloaded and
      verified by `dmx`, so users need no Xcode, Python or Rust. Verified from GitHub: all assets
      match SHA256SUMS; `curl … | sh` installs 0.1.0 without quarantine; a fresh `DMX_HOME`
      fetched the guest in 5.4 s and passed the selftest (idle 90 MB). dmx stays Apache-2.0: the
      GPL programs run as separate programs in the guest.
- [x] Profiled warm `docker run` (118 ms vs Colima 73): the gap is the data disk's ~80 flushes per
      run (bolt DB fdatasyncs in containerd and dockerd), each an `F_BARRIERFSYNC`. Plain `fsync`
      matches Colima (75–78 ms) but loses write ordering on a power cut; kept the barrier
      (maintainer). Found on the way: dockerd ran in the root cgroup, so every `--memory` warned
      "no swap limit support" and swap stayed unlimited; dockerd now has its own cgroup.
- [x] Release [v0.2.0](https://github.com/cothis/dmx/releases/tag/v0.2.0) (2026-10-25): the first signed and
      notarized one, with phase 11. Verified from GitHub: assets match SHA256SUMS, `curl … | sh`
      installs a notarized 0.2.0, a fresh `DMX_HOME` fetched the v0.2.0 guest and passed the
      selftest (91 MB).
- [x] Release [v0.2.1](https://github.com/cothis/dmx/releases/tag/v0.2.1) (2026-10-25): shared-file
      sockets, xattrs and ownership, the Mac's SSH agent, DNS through macOS's resolver, boot-time
      e2fsck, disk growth. Verified from GitHub: assets match SHA256SUMS (sources by size),
      `curl … | sh` installs a notarized 0.2.1, a fresh `DMX_HOME` fetched the v0.2.1 guest and
      passed the selftest (96 MB).
- [x] Developer ID signing and notarization (2026-10-25, applies from the next release): `release.py`
      signs a copy with "Developer ID Application: MINHO YUN (V4YA23448U)", hardened runtime and
      secure timestamp, and submits it to `notarytool`; settings live in `~/.dmx-signing/release.json`.
      The hardened-runtime binary passes the selftest and daemontest.

- [x] Pre-announcement review (2026-10-27): fixed FUSE handle lifetime and read-only mutation,
      virtqueue address overflow, malformed sandbox CIDRs, signed-size and MCP TTL conversion
      crashes; ten unit regressions and six additional MCP/sandbox checks. Updated public docs
      and the handoff. Full results in [review-2026-10-27.md](review-2026-10-27.md).
      Fixes are on main, pending a patch release; this does not mark the announcement complete.

### Phase 11: Work Macs

Company Macs differ from personal ones: proxies, TLS inspection, internal registries and
mirrors, managed software policies, and an open-source review before adoption.

- [x] README for users and reviewers (comparison, quick start, "Using dmx at work": licensing,
      what dmx contacts, data, security model, signing, known gaps, uninstalling), `SECURITY.md`
      with GitHub private vulnerability reporting (enabled 2026-10-25), repository topics.
- [x] The user's Docker Engine settings (`registry-mirrors`, `insecure-registries`, `proxies`,
      ...) from `~/.docker/daemon.json` (`$DOCKER_CONFIG`), where Docker Desktop keeps them,
      merged under dmx's keys (`DockerEngineConfig.swift`) and passed with agent `docker_start`;
      keys dmx owns are ignored with a log line, an invalid file fails the client with
      `docker_config_invalid`. dockertest checks both.
- [x] HTTP(S) proxy: the Mac's system proxy (`CFNetworkCopySystemProxySettings`) becomes dockerd's
      `proxies` unless daemon.json sets them; a loopback proxy is given as 192.168.127.254; the
      Mac's exceptions join `no-proxy` in Go's syntax. PAC files and proxy passwords: not yet.
- [x] Certificates with trust settings in the keychain's admin/user domains, plus
      `$DMX_HOME/ca-certificates.pem`, appended to dockerd's CA bundle (`HostCertificates.swift`).
- [x] Mirrors for dmx's own downloads: settings `release_url` (the guest, GitHub's layout) and
      `tools_url` (the docker CLI tools under their upstream file names), so they also reach a
      launchd-started daemon; `DMX_RELEASE_URL`/`DMX_TOOLS_URL` override them. Downloads are still
      checked against the pinned sha256; `dmx tools ls --json` lists each URL for whoever fills the
      mirror.
- [x] Developer ID signing and notarization (phase 10), so managed Macs that allow only
      notarized software can run dmx; first signed binary ships with the next release.

Done when: on a Mac whose only way out is an HTTP proxy (no authentication) with TLS inspection,
`docker pull` and `docker build` work after `dmx install`, with no file edited by hand.

### Later, maybe

- macOS-native mode without a VM: sandbox profiles + APFS clones to isolate macOS programs (cannot run Linux images; weaker isolation).

### Phase 12: Manually launched native menu app (2026-10-29)

- [x] A source-built `dmx.app` in ~/Applications: manually launch from the app launcher,
      Applications or Spotlight; no menu login item. CLI remains independently usable.
- [x] Native NSStatusItem/NSMenu: engine state and engine/menu footprint, container list and
      Start/Stop submenus, Refresh, logs, recoverable errors and normal Quit.
- [x] Passive atomic lifecycle receipt + process-exit observation; no control lease or repeating
      status polling. Normal/idle stop closes the UI; failures keep recovery visible.
- [x] Explicit Quit drains menu actions, stops the guest and exits/reaps the helper. Standalone
      Docker keepalive is independent: menu calls use a running-guest-only control tunnel and never
      clear CLI socket use.
- [x] Retry recreates a failed observer and dismisses/updates old errors. Menu requests do not
      spawn a fallback UI process; a one-shot HTTP deadline wakes stalled socket waits safely.
- [x] Local packaging, ad-hoc signature verification and real VM/API regression coverage.
- [ ] Capture the full running menu/submenus and verify container buttons and Quit through GUI
      input. Current native automation can capture the error dialog and its OK callback, but
      cannot select a windowless menu app. API/VM proof is separate from these UI interactions.
- [x] Unified app/CLI archive, Developer ID signing, hardened runtime, notarization/staple,
      archive roundtrip and whole-app update implementation. Source signing requires an explicit
      exception to replace an installed Developer ID app.
- [x] Publish v0.4.0 from `9297d39`; all 14 public assets match the qualified local bytes.
      Fresh unified installation, public VM selftest and arm64/amd64/386 containers pass.
      Whole-app updates and migration from the previous public CLI keep the live VM, running
      container and named-volume data. The published app/CLI is installed locally too.

Local implementation and proof: [menu-app.md](menu-app.md). Direct GUI acceptance remains
separate from Core/VM tests and the completed public distribution checks.

### Storage/log hardening (2026-10-30, v0.4.1 published)

- [x] Delete regenerable duplicate development/release artifacts; preserve user data and pinned inputs.
- [x] Bound host daemon/console and guest dockerd diagnostics to 1 MiB x3 per stream.
- [x] Set new-container default json-file rotation to 10m x2; preserve explicit logging choices.
- [x] Finish actual-VM overflow, old-log migration, memory comparison and release qualification.
- [x] Resolve actual Opus 5.5 review findings, sign/notarize and publish v0.4.1; verify public bytes
      and fresh/update paths, then install the signed app and matching guest locally.

### FEX follow-up (2026-11-05, v0.4.4 candidate)

- [x] Honour edited signal contexts, handler masks and temporary wait masks, including i386.
- [x] Preserve ordinary queued realtime signals until an exact guest state; reclaim abandoned host
      signal frames; finish vfork waits when the child exits even if a descendant shares its descriptors.
- [x] Invalidate code changed through a new writable alias, as .NET's W^X does.
- [x] Implement x86 DIV/IDIV faults, preserving registers, flags and x87 state; exercise managed exceptions on the final emulator.
- [x] Rebuild host/guest, run unit tests and real-VM selftest, and compare dmx12/dmx13 on a quiet host.
- [x] Obtain actual Opus 5.5 approval of the final delta and both inherited-fault follow-ups; reproduce and resolve its low-severity finding.
- [x] Publish v0.4.4 after approval, with signed/notarized assets and verification from public URLs.

### Phase 13: Easier to try and to trust (2026-11-20)

Ideas taken from comparing dmx with Kiri (a Rust engine that also replaces Docker Desktop and got
wide attention). dmx keeps real dockerd: Kiri's own runtime gives it 2.5 ms runs, and its issue
tracker is full of Docker behaviour differences. What dmx lacks is visible proof and a lower cost
to switch. One item per session, in this order; each is verified on the real VM.

- [x] README front page: one claim (a Docker Desktop replacement that gives memory back), the
      numbers that prove it first, Quick start before details, AI native as the third reason.
      Done when: the first screen says what dmx is, why to switch and how to install, and every
      number on it links to its measurement.
- [x] `dmx bench`: the comparison users can run themselves. Memory over time while a container
      takes and frees 2 GiB, idle footprint and warm `docker run`, for dmx and any other engine
      running beside it (`--endpoint`/process detection as `scripts/benchmark.py` does). `--json`
      output and a plotted SVG for the README. Done when: the README graph comes from `dmx bench`
      on this Mac with the method linked. Done 2026-11-20: `--engine NAME=SOCKET,PID...` (explicit
      PIDs, as the script; no guessing), `--svg`; README graph from `dmx bench --svg`
      ([method](benchmark.md#dmx-bench)). Not yet run against OrbStack, Colima or Docker Desktop
      (none installed); the `--engine` path was checked against a second dmx.
- [x] Soak check: hundreds of `docker run --rm` and Compose up/down cycles, then idle footprint,
      guest memory, open fds and daemon threads against the start. Opt-in from selftest. Done when:
      it runs on the real VM and the numbers are recorded here. Done 2026-11-20: `make soaktest`
      (`scripts/test-soak.py`, a target of its own beside selftest, which has no dockerd), 28
      checks, 300/50 cycles by default; nothing leaked, also over 1500/250
      ([finding](#soak-check-2026-11-20)).
- [x] Guest crash recovery: when the guest dies (kernel panic, VMM fault), keep the console tail,
      boot a new VM with backoff, and restart containers whose policy is `always` or
      `unless-stopped`. Done when: a forced guest crash in a test brings those containers back
      and leaves `no` ones stopped. Done 2026-11-20: `panic=-1` (a panic used to leave the VM
      "running" and spinning), PSCI SYSTEM_RESET as `Machine.Exit.guestReset`, `guest-crash.log`,
      backoff 1 s doubling to 60 s, `guest_crash` in status; `make crashtest` 30/30, fails on
      v0.4.8 ([finding](#guest-crash-recovery-2026-11-20)). A VMM fault takes the same path but
      was not forced.
- [x] `dmx import`: bring images, volumes and (stopped) container definitions over from Docker
      Desktop, OrbStack or Colima through their Docker sockets. Done when: an import from a real
      second engine restores an image, a named volume's data and a Compose project. Done
      2026-11-20: `dmx import [--from] [--project] [--dry-run]` (DMXCore/Import.swift), images by
      save/load or by digest, volume data by `docker cp` between never-started helpers, bridge
      networks, containers created not started; `make importtest FROM=colima` 26/26 against a
      real Colima ([finding](#dmx-import-2026-11-20)), 29/29 also from Colima with the classic image
      store. OrbStack and Docker Desktop not tried.
      MCP tool `dmx_import` (same report) added the same day.
- Homebrew tap: declined (maintainer, 2026-11-20: no second public repository). A cask kept in
      this repository (`brew tap cothis/dmx https://github.com/cothis/dmx`) would need no new
      repository; not started, only if asked.
- [x] Local names (approved 2026-11-20, admin prompt and a trusted CA): `<container>.dmx.local`
      and `<service>.<project>.dmx.local` over HTTP and HTTPS, with a CA whose name constraints
      allow only `*.dmx.local`, and `/etc/resolver/dmx.local`. Implemented 2026-11-20: `dmx names
      setup|ls|remove` (DMXCore/Names), [docs/names.md](names.md), `make namestest` 32/32 with
      macOS left alone ([finding](#local-names-2026-11-20)). Done when: one real `dmx names setup`
      (both dialogs) makes `curl https://web.dmx.local` and Safari work with no flags, and `dmx
      names remove` undoes it. Done the same day with the maintainer's dialogs: curl and nscurl
      with no flags; Safari was opened but not seen by the agent.
- Not planned now: Kubernetes (k3s), Windows/Linux hosts, an own runtime in place of dockerd.

## Next up

**v0.5.0 is published** (2026-11-21, signed, notarized and stapled, tag commit `a015df8`).
- The 14 assets re-downloaded from the public URLs are byte-identical to the local ones.
- `test-release.py public` passed 39/41. It covered a fresh install (selftest 23/23 at 98 MB),
  sandbox cancel, crash recovery in 2 s, an update from 0.4.8 that kept the VM, its container
  and its volume, and the 0.4.8-guest fallback. The two `.local` failures came from
  unanswered local network prompts ([qualification](#v050-release-qualification-2026-11-20)).

**Next:**
- `dmx status` and `dmx doctor` should notice when mDNSResponder withholds `.local` answers.
  Today the `local_network` probe asks the kernel, which said `allowed` while every `.local`
  lookup failed under an open prompt. One option: resolve the Mac's own `LocalHostName`
  through the same path HostDNS uses.
- No community announcement was made; that is the maintainer's call.

**Phase 13 is done; its open ends are closed except two that need the maintainer** (2026-11-20).
`dmx import` now passes from OrbStack and Docker Desktop too ([finding](#import-from-orbstack-and-docker-desktop-2026-11-20)).
Local names work in Safari and Chrome with no warning ([finding](#local-names-in-browsers-2026-11-20)).
The audit with Mythos 5.2 and the review with Codex gpt-6.2-sol both found release blockers; all
findings but three noted limitations are fixed and re-checked ([review](reviews/2026-11-20-unreleased.md)).
A second and a third round (Opus 5.5: no blockers both times; Codex gpt-6.2-sol: blockers both
times) found fixes that missed a path; those are fixed and re-checked too. A full audit of the
whole code base by three Opus 5.5 agents (no blockers; Codex refused it) found defects, several in
released code, all fixed but three noted ([audit](reviews/2026-11-20-full-audit.md)). A second
audit round (a fix review by Opus and Codex, and three whole-code audits by concern: resource
lifetimes, concurrency, docs against behaviour) found fixes that missed a path, a cancelled
`dmx sandbox exec` that never killed its command (released), and doc drift; all fixed but rare
races, which are recorded ([round 2](reviews/2026-11-20-audit-round2.md)). Findings are now
narrow interleavings rather than broken paths, so another round is unlikely to pay; the next step
is release preparation. A release is the maintainer's decision. Everything since
v0.4.8 is unreleased, now including a guest rebuilt from re-pinned inputs (Docker 29.9.3, runc
1.4.4, the restart rule), libmalloc's space-efficient mode and vCPU threads at userInitiated
([finding](#open-ends-2026-11-20)). The rebuilt guest lives in a separate DMX_HOME on this Mac;
the installed v0.4.8 guest is untouched. Still open from local names: Network.framework's TLS
cost per burst is now mostly given back (malloc), not measured with real browsers.

Earlier in Phase 13 (2026-11-20): README front
page, `dmx bench` ([finding](#dmx-bench-first-runs-2026-11-20)), the soak check ([finding](#soak-check-2026-11-20)),
guest crash recovery ([finding](#guest-crash-recovery-2026-11-20)) and `dmx import`
([finding](#dmx-import-2026-11-20)). Next: the Homebrew tap and local names, both waiting for the
maintainer (a new public repository; an admin prompt and a trusted CA). Without those, the open
ends: `dmx import` (CLI and the `dmx_import` MCP tool) was run against Colima (both image stores)
and a second dmx only; OrbStack and Docker Desktop not tried, their sockets are known. From crash recovery, both guest-side
(`docker_autostart`'s count, needs a guest build): an `always` container stopped with `docker
stop` does not start dockerd at boot although dockerd restarts it once started, and an
`on-failure` container running at a crash is not counted. From bench: warm `docker run` is
bimodal on this Mac (77–80 or 143–251 ms); `--engine` measured a real Colima
([benchmark.md](benchmark.md#dmx-bench)): it kept the 2 GiB, dmx gave it back in about 4 s.
`make guest` needs `make kernel` first here: `~/.dmx/cache` no longer has the kernel tarball
(sessions since bench verified with the installed v0.4.8 guest, unchanged). `UDPBackpressureTests`
failed once in a full `make test` with `port_in_use` (it reserves an ephemeral port, closes it and
binds it again, which a parallel test can take); it passed on its own three times and in the next
full run.


**v0.4.8 is published** (2026-11-12), signed, notarized and stapled, from tag commit `5cb05c3`.
All 17 original lifecycle review items are resolved (16 repairs, L6 checked and cleared), including
follow-up repairs found in four review rounds. Sonnet 5.5 and Codex Sol 6.1 high both ended with
NO RELEASE BLOCKERS. See [review](reviews/2026-11-12-release-0.4.8.md) and
[release measurements](measurements/2026-11-12-release-0.4.8.json).

Real-VM qualification passed; final Swift tests: 137; entitled VM checks: 5 plus bounded fail-stop;
fd/EMFILE probes: 9. Local signed install/update: 37/37; anonymous-public install/update: 37/37.
Both include 19 lifecycle failure scenarios and 9 previous-guest fallback checks on the exact signed
helper. All 14 draft and public assets match the local bytes. Second packaging kept the pin.
Public fresh selftest: 23/23, 99 MiB; these per-run measurements are not a memory-saving claim.
Running-VM PID, container and volume survive the update; restart serves the new guest.

The new guest provides negotiated stdin credit. If an offline update retains an old guest,
small stdin works but more than 4 KiB fails with `guest_upgrade_required` and an upgrade hint.
A stuck host share exits within the 20 s teardown budget; boot stop grace is 30 s and launchd
allows 75 s. LAN checks matched macOS's blocked state; permission retention/granted LAN access
is not claimed.

**Next:** no open lifecycle or release gate remains for v0.4.8. Resume the existing Phase 12
direct GUI acceptance, or a maintainer-selected Apple container comparison. Existing FEX
compatibility limits remain separate follow-ups. No community announcement is authorized by
this release request.

**Earlier release record — v0.4.5** (2026-11-05, signed, notarized and stapled, tag commit `93da890`). It fixes S3
lookups through boto: a bucket's name came back truncated, and glibc's retry over TCP left macOS's resolver, so
`AF_UNSPEC` failed where `AF_INET` worked: see [the finding](#s3-bucket-names-and-dns-over-tcp-2026-11-05). All
gates passed on version 0.4.5; second packaging said `pin_changed: false`; the 14 draft assets and the same 14 from
anonymous public URLs matched byte for byte. `scripts/test-release.py public` passed 28/28: fresh install and
selftest 23 (102 MB), arm64, amd64 and 386, the fix and real boto3 calls, signed 0.4.4-to-0.4.5 update with the VM,
container and volume kept. No community announcement was made. At that release this Mac's app, CLI and guest were 0.4.5.
[Record](measurements/2026-11-05-release-0.4.5.json).

**Local-network check on the real thing: passed.** Updating this Mac's signed app in place, the first launchd run of
a new UUID read `blocked` and `allowed` about a second later, with no answer given. See
[the finding](#local-network-permission-across-updates-2026-11-05).

**Confirmed where it failed (2026-11-05, reported by the maintainer):** S3 `AF_UNSPEC` went from 10/10 failures on
0.4.4 to 25/25 successes on 0.4.5, and five other hosts passed 110/110. A lookup takes about 0.3 s, and about none
with glibc's `no-aaaa`: the AAAA grace, so that network does not answer AAAA. `AF_INET6`-only lookups still fail at
times there, one host taking 95 s for 10; see the finding.

**v0.4.6 is published** (2026-11-05, signed, notarized and stapled, tag commit `f0b293b`). `AF_INET6` lookups on a
network that never answers AAAA now get "no such address" in about 1 s, not a failure after 5 to 10 s; see the finding.
All gates passed on version 0.4.6; second packaging said `pin_changed: false`; the 14 draft assets and the same 14 from
anonymous public URLs matched byte for byte. `scripts/test-release.py public` passed 30/30, with the fix on a fresh install and
after a signed 0.4.5-to-0.4.6 update with the VM, container and volume kept. This Mac's app, CLI and guest are 0.4.6:
`blocked`, then `allowed` about a second later, with no answer given. No community announcement was made.
[Record](measurements/2026-11-05-release-0.4.6.json). v0.4.5's public notes were corrected (assets and tag unchanged).

**Reported working on the network that showed the failure (2026-11-05, by the maintainer, without numbers).**

**v0.4.7 is published** (2026-11-06, signed, notarized and stapled, tag commit `d038460`): the guest clock follows the
Mac's after sleep and macOS clock steps. All gates passed on 0.4.7; second packaging said `pin_changed: false`; the 14
draft assets and the same 14 from anonymous public URLs matched byte for byte. `scripts/test-release.py` passed 33/33
locally and from the public URLs (fresh install, selftest 23 at 102 MB, arm64/amd64/386, the clock fixes on a fresh
install and after a signed 0.4.6-to-0.4.7 update with VM, container and volume kept). This Mac's app, CLI and guest
are 0.4.7: `blocked`, then `allowed` about a second later, with no answer given.
[Record](measurements/2026-11-06-release-0.4.7.json). Announced on GeekNews afterwards (Show GN, 2026-11-06,
https://news.hada.io/topic?id=36695), with dmx alone re-measured on 0.4.7 first (docs/benchmark.md). A real Mac sleep is still to be seen on the released build.

**Guest clock follows the host (2026-11-06).** A locked, sleeping Mac left the guest clock behind by the
time it slept, and a step of the Mac's clock by macOS was never followed: the guest was set only at boot and before
`dmx exec`, never for Docker. The daemon now sets it after sleep or a host clock step and slews drift once a minute;
see [the finding](#guest-clock-after-sleep-and-host-clock-steps-2026-11-06). Shipped in v0.4.7 with its agent; an older
guest takes the same calls and steps instead.

**Next:** documented FEX compatibility limits remain separate follow-ups. The AAAA grace stays at 300 ms (the maintainer's decision, 2026-11-05).

**v0.4.4 is published** (2026-11-05, signed, notarized and stapled, tag commit `387f171`).
All required release gates passed on version 0.4.4 and the new guest pin. The final packaging said
`pin_changed: false`; all 14 draft assets downloaded byte-identical, and the same 14 files matched
again from anonymous public URLs. Public install/update verification passed 32 checks: fresh
install and selftest 23 (98 MiB, guest fetched), live FEX `a75324c3ee1e`, arm64/amd64/386,
division state, signed 0.4.3-to-0.4.4 update with the VM/container/volume kept, data and container
identity after restart, and .NET/Java managed exceptions three times each. No community
announcement was made. The existing personal CLI on this Mac is 0.4.3; only isolated
installations were upgraded by this release task.

**Local-network permission across updates: diagnosed, no product change needed (2026-11-05).** The
`allowed -> blocked` recorded for 0.4.4 came from test copies at new temporary paths, not from an
update in place: see [the finding](#local-network-permission-across-updates-2026-11-05). On a stable
path, app and standalone CLI recover by themselves in about a second, with no prompt.

**v0.4.2 is published** (2026-11-04, signed and notarized, tag commit `23193b3`). The 14 draft assets
downloaded byte-identical to the qualified files before it went public; second packaging said
`pin_changed: false`. From the public URLs, 25 checks passed: a fresh install and selftest 23 (101 MB,
guest fetched), containers on arm64 and amd64 and 386, public 0.4.1 updated with a VM, container and
volume running (same daemon pid, `stop_to_switch`, container kept; after a restart 0.4.2 serves and the
volume's data is there), and the published signed standalone binary resolving a stalled-AAAA name with
`uv` in 0.385 s and installing real packages from PyPI. This Mac's app, CLI and guest are 0.4.2: with
launchd and the signed app, `dmx status`, `dmx doctor` and the log all say `blocked` (`allowed` once the owner
allowed it, below), 386 reports `LONG_BIT` 32, and the unchanged guest was not downloaded again. No community
announcement was made.

**v0.4.3 is published** (2026-11-04, signed and notarized, tag commit `4076136`): `fex-2610-dmx12`, `vm.overcommit_memory=1` and `vm.max_map_count=262144`. A first
`gh release create` got HTTP 502 before making anything; the retry worked. The 14 draft assets downloaded byte-identical to the qualified files before it went public, and the second packaging said `pin_changed: false`.
From the public URLs 27 checks passed: a fresh install and selftest 23 (101 MB, guest fetched), the live emulator's hash and both sysctls, arm64, amd64 and 386 (`LONG_BIT` 32), `timeout`, 1000 `gosu` runs, `go build -a std`,
6 GiB mapped and touched, and public 0.4.2 updated with a VM, container and volume running (same daemon pid, container kept, volume intact after restart, new guest fetched). This Mac's app, CLI and guest are 0.4.3. No community announcement was made.

**Local network follow-up:** the first observation after updating 0.4.2 to 0.4.3 was `blocked`, with
an old binary UUID in macOS's `uuidcache`. The inference that every update requires another user
answer was not established. The November 4 candidate's launchd/app test reported `allowed` and LAN access
worked (12 checks), before the FEX-only fatal-signal follow-ups. A blocked startup probe is now retried after three seconds before it is logged;
status still probes and reports the current state. This local test does not prove permission
continuity across a newly signed public update; keep that in release verification.

**Also open:** the AAAA fix has not run on the network that showed the failure. The four older FEX
defects previously listed here are addressed in dmx13; its remaining compatibility limits are
recorded with the measurements below. Direct native-menu GUI acceptance and the existing optional
engine comparisons remain separate work.

**`.build/storage-review/qualified-v0.4.1` no longer exists.** `.build` was already absent on
2026-11-03 before any build that day (`git check-ignore .build` failed, which it does only when the
directory is missing). The published release assets remain the reference.

**v0.4.1 is published and installed** (2026-10-30), from `241aaae`. The authorized artifact
cleanup, log hardening, actual Opus5.5 review/repairs and release are complete. CLI/app Apple
notarization, staple/Gatekeeper and second-package pin stability pass. All14 public bytes match
the independently qualified reference. Public checks19/19 include fresh selftest23, storage64,
arm64/amd64/386, previous0.4.0 app live update and VM/container/volume preservation. Restart
preserves the data disk and old unlimited log policy; a new container gets10m×2. The local app,
CLI and guest are0.4.1; user data.img is unchanged and no user VM was started. `.build` is now
1.618GiB versus5.437GiB at resumed preflight; original qualified reference files are retained.
No hosted workflow or community announcement was used.

See [release](https://github.com/cothis/dmx/releases/tag/v0.4.1),
[review/proof](reviews/2026-10-30-storage-opus55/README.md), and
[measurements](measurements/2026-10-30-storage.json). No unfinished storage/release work remains.
Next up is the existing Phase12 direct GUI acceptance, or maintainer-selected Apple container
comparison/community announcement; these remain separate from this completed release.

**v0.4.0 is published**, the first unified native app/CLI distribution, from tagged commit
`9297d39`. Actual Opus 5.5 final code review approved after all reported defects were resolved.
The full matrix and final-source targeted checks passed. Final packaging kept the guest pin;
Apple accepted the CLI and app, and the app has its stapled ticket. All 14 public downloads
match the qualified local files. Fresh installation, real-VM selftest, arm64/amd64/386 images,
whole-app update and migration from the previous public CLI pass; the latter two retain the
running VM, container and named-volume contents. The published signed app and CLI are installed
on this Mac, with no engine started by installation.

See [release v0.4.0](https://github.com/cothis/dmx/releases/tag/v0.4.0),
[reviews](reviews/2026-10-29-menu-opus55/README.md) and
[measurements](measurements/2026-10-29-release-0.4.0.json).
The remaining Phase 12 work is direct menu/submenu GUI acceptance, separate from the completed
review and public distribution. Community publication is still the maintainer's decision.

The native tool cannot select a windowless menu app. Actual Finder launch/reopen, real refresh
error, subsequent idle stop and UI exit are verified through production callback receipts.
Direct container/Quit GUI clicks and complete menu/submenu captures remain a separate open
acceptance item. API/VM evidence does not close it. See [menu-app.md](menu-app.md).

**v0.3.4 is published** (signed and notarized, 2026-10-27; all 14 assets checked after download,
fresh installation and update from 0.3.3 verified with running-VM/data preservation). It ships
the pre-announcement review fixes and the FEX signal/Java fixes. It also includes `dmx update`,
and [WORKORDER.md](WORKORDER.md) — the maintainer's bugs-and-regressions list — is finished:
B1 `AT_SECURE` for setuid x86 programs, B2 FEX without `/proc`, B3 the three unrun checks (which
found a broken `make release`), R1 node's slow start (256 ms in the final 0.3.4 suite, faster than QEMU), R2 FEX's
extra memory (gone with R1), R3 the TSO switch cost (0.78 µs, invisible unless vCPUs are
oversubscribed: accepted), R4 the first-boot unpack (returned by the first idle sweep: accepted),
O1 the ~100 MB high idle readings (measurements taken before the idle trim; the harness now
samples the window), I1 32-bit x86 images and I2 Cephes' exact licence terms. The four-engine
comparison was re-measured with 0.3.0 and README and benchmark.md carry those numbers.

The 2026-10-27 pre-announcement review found additional host/guest boundary and invalid-input
bugs in 0.3.3. They are fixed and shipped in 0.3.4, with regression tests; see
[review-2026-10-27.md](review-2026-10-27.md). The maintainer authorized releasing them after
finishing the documentation (2026-10-27). Release qualification exposed an intermittent amd64 Java crash
with FEX: 39/40 passes on both the candidate and published 0.3.3; QEMU passed 20/20.
The maintainer chose to fix Java before releasing (2026-10-27). The final `fex-2610-dmx9`
guest restores signal-return state and snapshots aligned instruction words during decoding.
It passed the 100-run Java gate and all release suites; the decoder-only candidate passed
150/150. See [the diagnosis and controls](fex-java-2026-10-27.md) and
[release measurements](measurements/2026-10-27-release-0.3.4.json). The published guest was also
verified to load dmx9 after an update, preserving the existing data disk.

The follow-up investigation (2026-10-27) confirmed the Java cause: the crash reports' registers
and fault addresses are exactly what a decode mixing HotSpot's old and new method-entry bytes
produces, and a new fixture fails 18/20 on the old FEX and passes on dmx9. It also found stale
translations: code rewritten while a block was being translated kept running after the new
bytes were published, on every FEX build including the shipped dmx9. `fex-2610-dmx11` fixes it
without slowing compiles (dmx10, the first fix, cost 19 % in a compile storm) and ships in v0.3.5.
**v0.3.5 is published** (2026-10-27, signed and notarized, tag commit `610c3c5`): all 14 assets
checked after download, fresh installation and an update from a running 0.3.4 verified (VM and
data kept, dmx11 loaded at the next boot), arm64/amd64/386 containers ran.
**v0.3.6 is published** (2026-10-27, tag commit `14d7866`): the idle sweep also trims the data
disk. Same checks as 0.3.5, from a running 0.3.5, plus an idle trim in the updated VM.
**v0.3.7 is published** (2026-10-27, tag commit `b4f9da0`): a dangling `docker` link is replaced,
README documents signing. Same checks from a running 0.3.6 (unchanged guest kept, not
downloaded again), plus the published binary replacing a dangling link in a throwaway HOME. See [the follow-up](fex-java-2026-10-27.md#follow-up-cause-confirmed-and-a-second-defect-2026-10-27).
**v0.3.8 is published** (2026-10-27, tag commit `7f32e3f`): `dmx install` waits for launchd.
Same published checks from a running 0.3.7, and the published binary installed 5/5 with the VM up
(0.3.7: 5/10).
**v0.3.9 is published** (2026-10-27, tag commit `1051460`): guest MTU 49126 against the receive
deadlock. Same published checks from a running 0.3.8, and the published binary started 300 fresh
VMs with a download each without a stall (0.3.8: 3 in 300).
**v0.3.10 is published** (2026-10-27, tag commit `aa061fc`): `dmx install` links
`~/.docker/run/docker.sock` to dmx's socket. Same published checks from a running 0.3.9, plus
the published binary's `dmx install` creating the link on a free path and over a dangling one.
Found while verifying, not new in 0.3.10: when the boot files were unchanged, a boot never
rewrote the guest receipt (`release.json`), so `dmx guest` on this Mac named v0.3.6 under 0.3.10.
Fixed on main after the release (`GuestStore.ensure` now also runs `fetch` for a renamed
release, which downloads nothing and records the tag), and shipped in v0.3.11.

The 2026-10-29 formal bug hunt also fixed `FrameConnection` I/O using a descriptor number
after close, when that number could name another connection. Frames now retain an owned
duplicate acquired under the close lock, and close shuts down pending I/O. Three real-socket
regressions fail on the original code and pass with the fix; the bounded TLA+ model checks
134 reachable states. See [the report](../formal/reports/frame-connection-lifetime.html)
and [re-run instructions](../formal/README.md). This fix ships in v0.3.11.

**v0.3.11 is published** (2026-10-29, signed and notarized, tag commit `13c1257`): it combines
the receipt and socket lifetime fixes above. All release suites passed: unit 66, VM selftest
23 (idle 96 MiB), daemon 58, MCP 33, x86 53, Docker 69, sandbox 44, images 24, Java 100.
The second packaging kept the pin; all 14 uploaded and re-downloaded files match. A fresh
GitHub installation passed selftest 23/23 (95 MiB). Updating a running 0.3.10 kept its VM,
container and volume data; the next boot with guest downloads blocked refreshed the receipt
to v0.3.11 without replacing any of the four byte-identical boot files. The published binary
ran arm64/amd64/386 containers and passed MCP 33/33 (streams, timeout and cancellation).
See [the release](https://github.com/cothis/dmx/releases/tag/v0.3.11) and
[the measurements](measurements/2026-10-29-release-0.3.11.json).

**v0.3.12 is published** (2026-10-29, signed/notarized, tag commit `e01befa`): R1–R5,
two secondary Opus findings and the memory-test sampling repair are complete. Final Opus
Core review recommends release; the scoped gate review's full-suite conditions passed.
Second packaging kept the pin. All 14 uploaded/downloaded files match. Fresh public
installation passed selftest 23/23 (96 MiB); update from a live 0.3.11 kept its VM,
container, disk and volume data. First boot with guest downloads blocked refreshed the tag
without replacing any boot file. Published CLI error prefixes, arm64/amd64/386 containers
(386 ELF class 1), FEX hash and MCP 33/33 passed. The verifier also confirms isolated test
daemon cleanup. See [the release](https://github.com/cothis/dmx/releases/tag/v0.3.12),
[measurements](measurements/2026-10-29-release-0.3.12.json), and
[why formal verification missed the bugs](formal-verification-miss-2026-10-29.md).

In order:

1. Finish Phase 12's direct menu/submenu GUI acceptance with a tool that can reach the status
   item, or a manual check. v0.4.0's review and public distribution are complete; never describe
   API tests as GUI-click proof.
2. Measure Apple's `container` (and a Container Machine) with the engine comparison's protocol
   when the Mac is quiet (maintainer, 2026-10-27: worth adding, not now). It runs on
   Virtualization.framework and its docs give a machine half the host's memory by default; HN's
   Container Machines thread (1269 points) argued about exactly this. Install Apple's signed
   package, record idle, 2 GiB held/returned, `docker run` equivalent, then uninstall and undo
   what it changed (see docs/memory.md). The announcement drafts say it was not measured yet.
3. Community announcement (Show HN, Reddit, GeekNews) is now the maintainer’s next decision.
   The requested review, documentation and release work through v0.3.12 are complete; no community post was
   sent by this release work.
4. Phase 11's acceptance on a real corporate network (inspecting proxy), when one is at hand.
5. Open, not blocking: `qemu-x86_64` cannot run 32-bit programs, so `linux/386` needs
   `x86_emulator fex` (the default); adding qemu-i386 would be a separate build. Warm `docker run`
   (~100 ms on a quiet Mac) stays behind Colima by choice (data disk barrier flushes, see
   Decisions). FEX's emulated `uname -m` says `x86_64` even for a 32-bit process.

Phase 8 (own runtime) remains unstarted; Docker uses dockerd/containerd/runc. Storage, network and
sharing extensions are tracked under phase 6. None is silently marked complete by the finished
acceptance suites.

## Findings and measurements

### Local names in browsers (2026-11-20)

Real setup with this build in a throwaway DMX_HOME (rebuilt guest), the maintainer answering both
dialogs: `https://web.dmx.local` served by nginx opened in Chrome and Safari with no certificate
warning; Chrome's site panel says the connection is secure. Chrome asked once for macOS's
permission to reach the local network before loading it. Safari's networking log for the load:
DNS to 127.0.0.1 in 4 ms, TLS 1.3, the CA's trust evaluated true, `GET` 200 in 13 ms. `dmx names
remove` waits on macOS's dialogs as long as they are unanswered (a first run hit a 28-minute limit
with nothing removed, as the earlier session saw); answered, it removed the CA from the keychain
and trust settings and the resolver file. Every system change here needs the user's own answer:
setup, remove and the engines' cleanup asked six times in all.


OrbStack 2.2.5 (dockerd 29.8.2) and Docker Desktop 4.99.0 (dockerd 29.9.3), both with the
containerd image store, installed for the check, the maintainer answering their licence and
administrator prompts, and removed afterwards with everything they wrote outside their folders.
`make importtest FROM=orbstack` first failed at the source check: OrbStack's socket answers an
HTTP/1.0 request in HTTP/1.1, keeps the connection open, and sends larger bodies chunked, so
`DockerAPI.call` waited for a close until its 5 s deadline, then read chunk sizes as JSON. Requests
now say `Connection: close`, a reply is read to its Content-Length, and a chunked body is decoded
(two unit tests; dmx's own dockerd answers HTTP/1.0 and is unaffected: sandboxtest 44/44, mcptest
38/38, daemontest 63/63). Then OrbStack 29/29 twice (import 3.2–3.3 s) and Docker Desktop 29/29
twice (2.9–3.0 s); without `--from`, `dmx import` found Docker Desktop by itself.
[Raw](measurements/2026-11-20-import-orbstack-docker-desktop.json).

### Open ends (2026-11-20)

**Guest inputs re-pinned.** `make kernel` failed with 404: Alpine had removed 15 of the 196 pinned
packages (the Alpine kernel that boots build VMs, docker-engine 29.9.2-r0, runc 1.4.3-r2 and
toolchain packages). Re-pinned with each build script's `--lock` and the current versions
(linux-virt 6.18.64-r0 for the build VM, docker-engine 29.9.3-r1, runc 1.4.4-r0; same
dependencies), every new file checked with the new `scripts/verify-apk.py` (signature against the
minirootfs's Alpine keys, data against the signed datahash; 122 ok, a flipped byte fails). The
dmx kernel stays kernel.org 6.18.58: its config is identical to v0.4.8's, and the Image,
qemu-x86_64 and FEX came out byte-identical to v0.4.8's with the new toolchains (kernel 209 s,
FEX 45 s, qemu 30 s). The guest was built into a separate DMX_HOME. A first attempt ran the
kernel, qemu and FEX builds side by side: each `make` target re-signs `.build/release/dmx` while
the other build VMs ran from it, and the builds slowed about 30-fold (docs/memory.md).

**Restart rule.** On the real VM dockerd 29 started again, at its start, an `always` and an
`on-failure` container stopped with `docker stop`, and an `on-failure` container that was running
when the VM died; it kept down a never-started `always`, an `on-failure` that exited 0 and an
`unless-stopped` stopped by hand (moby's RestartManager checks `docker stop` only for
`unless-stopped`). The agent's `docker_autostart` now counts exactly that, so those containers come
back at boot without a Docker client (agent unit test; fails with the old rule). A container
started less than a few seconds before the VM dies comes back as `Created`: dockerd writes its
start record without fsync and ext4 commits every 5 s, as on a Linux host losing power.

**VMM fault forced.** `scripts/fixtures/vmm-fault-aarch64.S` maps an unclaimed MMIO page through
`/dev/mem` and reads it with `ldp`, which gives the hypervisor no syndrome: the VM stops as `VM
failed: vcpu N: data abort without a valid syndrome`, and recovery boots a new one in 1 s as for a
panic. `make crashtest` now has that phase (only an `on-failure` container running, back without a
Docker client) and a plain boot by `dmx exec` after `docker stop` (`always` and `on-failure` back,
`unless-stopped` and `no` down): 40/40 with the new guest, 37/40 with the installed v0.4.8 guest
(exactly the three new-rule checks fail).

**malloc.** The daemon's default zone held 13.7 MB dirty right after starting, 89 % of it free
fragments, and 25.0 MB 165 s after three bursts of 200 HTTPS requests (1.3 MB allocated);
`malloc_zone_pressure_relief` did not return it. With libmalloc's `MallocSpaceEfficient=1` the same
runs read 3.5 MB before and 3.9 MB after. `dmx daemon` and `dmx boot` now set it and execute
themselves again at start (same pid and descriptors, so launchd's sockets survive; older plists
need no change). Selftest footprint alternating off/on: 99/96, 99/96 MB. No cost seen: soak `docker
run` median 142 ms and Compose cycle 0.94 s (both as before), soak footprint 220 → 239 MB (before:
239 → 253), HTTPS 100 MB 0.46 s (before 0.41–0.49).

**Warm `docker run` bimodal: efficiency cores.** On a quiet Mac 78–90 ms over 40 runs, whatever the
guest (new or v0.4.8) or malloc mode; after 3 s idle about 105 ms (clock ramp; the page reporting
order 0, 7 or 10 makes no difference, so it is not free page reporting). With the daemon forced to
efficiency cores (`taskpolicy -b`) 255–355 ms, and with every core busy the slow group of the
bench came back (median 116/120 ms, up to 303/418). This Mac has 2 Super, 4 Performance and 6
Efficiency cores. vCPU threads now run at QoS userInitiated, one step below the UI: with every
core busy medians 86/83 ms (max 184/147), quiet unchanged (76–86, 100–114 after 3 s).

**Also:** `UDPBackpressureTests` takes a new port when the one it reserved was taken meanwhile.
New guest qualification (separate DMX_HOME, this build): daemontest 63/63 (twice), dockertest
81/81, namestest 32/32, mcptest 38/38, soaktest 28/28, importtest 29/29 (the installed dmx as the
source), imagetest 24/24, selftest 23/23 at 93–96 MB, unit 163. [Raw](measurements/2026-11-20-open-ends.json).

### Local names (2026-11-20)

`dmx names setup --no-system` and `make namestest` (throwaway `DMX_HOME`, ports 18080/18443/15353,
installed v0.4.8 guest): 32/32. DNS: A 127.0.0.1 under dmx.local, empty AAAA, REFUSED elsewhere.
Routing by Host and SNI to a container, a Compose service, the `dmx.http-port` label and a
`--network container:` sidecar; 404 lists the names, 502 names the label; the leaf is for the
name, issued by the CA, ALPN http/1.1; without the CA the certificate is refused; a connection to
the Mac's LAN address gets nothing. 200 HTTPS requests 50 at a time: 200/200 (three runs before
the check existed, 600/600). 100 MB: HTTP 0.05 s, HTTPS 0.41–0.49 s, sha256 matching. `docker run
-p 18080:80` takes the port; names take it back after `docker rm` (retry with backoff, since the
forward's socket closes a moment later). Unit 162 (8 new; the name-constraint test fails with the
constraint removed), selftest 23/23 at 99 MB, daemontest 63/63, mcptest 38/38.

Bugs found on the way: DNS source handlers inferred `@MainActor` trapped on the global queue;
reload rebinding raced the previous socket's asynchronous close (fixed with `dup2` onto an unbound
socket, which frees the port at once); TLS connection queues targeting one serial queue blocked
each other, and a cancelled connection's state handler shut down a descriptor number reused by
another connection (HTTPS: 58 of 200 failed, 15 with "agent closed the connection").

Memory (host footprint from `dmx status`, idle nginx, alternating off/on twice): turning names
on costs 0–1 MB; 200 HTTP requests about 2 MB (mostly guest); the first 200 HTTPS requests 11–13
MB, later bursts 3–5 MB. The daemon's objects return to their starting count within two minutes
(Network.framework holds finished TLS connections that long), but malloc keeps about 7–10 MB of
freed pages; `malloc_zone_pressure_relief` 2 s and 150 s after the last connection did not lower
`vmmap`'s dirty size. Names are off until `dmx names setup`.

Real setup on this Mac (throwaway `DMX_HOME`, default ports, the maintainer answering the
dialogs): the trust dialog and the administrator dialog, then `scutil --dns` lists a `dmx.local`
resolver on 127.0.0.1:53530 and `dscacheutil` resolves `web.dmx.local` to 127.0.0.1, so the
resolver file wins over mDNS for `.local`. `curl https://web.dmx.local/` and `http://` with no
flags: nginx, 200, 49 ms; `nscurl` (URLSession, the system trust): nginx. Safari was opened on
the URL; the agent could not see the screen (no capture or automation permission). `dmx names
remove`: the CA's trust and keychain item went after the maintainer answered macOS's dialog; the
resolver file's administrator dialog timed out unanswered and the file was removed with sudo
instead; afterwards the name no longer resolves. A CLI waiting on these dialogs waits until they
are answered (the trust removal waited over 6 minutes). Chrome not tried.

### dmx import (2026-11-20)

Source: Colima 0.10.3 (Lima 2.3.0, vz, 2 CPU / 2 GiB), dockerd 29.5.2 with the containerd image
store, installed from the official release binaries for this check (sha256 checked) and removed
afterwards. dmx: `main` after 0.4.8 with the installed v0.4.8 guest, dockerd 29.9.2.

By hand first, into the everyday dmx: a Compose project with a built image, `postgres:17-alpine`
on a named volume with a table row, `redis:7-alpine` with its anonymous `/data` and a key, two
networks and a published port, plus a standalone container and a volume with uid 999 files, mode
700, a hard link and a symlink. 13 items in 4.6 s; `compose up -d` in the same directory started
all three services without recreating them, and the row, the key, owners, modes and both links
were there; a second run reported all 13 as already in dmx.

Three things that first pass got wrong, found by `scripts/test-import.py`: a container in another's
network namespace carries that one's hostname, which dockerd refuses on create; anonymous volumes
mounted by name made `compose down -v` leave them behind (they now stay anonymous: dockerd makes
new ones and the import fills them); and overwriting `com.docker.compose.image` with dmx's image
ID made Compose recreate everything (it is not the image ID; the label now comes over unchanged).
`container:NAME` is kept by dockerd as written while Compose compares the ID, so references name
the new container by its ID. A service with `network_mode: service:web` is still recreated on the
first `up`: Compose hashes web's container ID into the sidecar's config hash, and IDs cannot be
chosen. The containerd store lists `alpine@sha256:...` among an image's tags and `docker load`
cannot restore that name, so such images are pulled by digest.

A Sonnet 5.5 review of the code found, among others: a failed volume copy left the helper
holding the volume, so deleting the half-filled volume failed silently and the next run called it
`exists`; a failed anonymous-volume copy was never retried; `--dry-run` removed helpers of any
run, including a concurrent one; the `--platform` retry hid the first error; `IpcMode`/`PidMode
container:` were not remapped; and no warning when dmx's tag is a different image or a container
mounts a volume that was skipped. All fixed (helpers removed before the volume, the container
removed again, helpers labelled per run and left alone in a dry run). Not changed: Int values
above `Int.max` in inspect output would come back as doubles (JSONValue), and the helper image is
the smallest one each engine has, without checking its platform. The failure paths were reviewed,
not forced; the tag warning was seen with a retagged image.

`make importtest FROM=colima`, throwaway `DMX_HOME`: 26/26 four times (twice after the review fixes); the import itself 2.6–2.7 s,
the whole check 8–9 s after the first pull. Dry run changes nothing; a second import is all
`exists`; the running worker is reported and its live volume named in a warning; in dmx `compose
up -d` recreates only the sidecar; files, owners, modes, links, the anonymous volume, the digest
name, the shared namespace, the port and the service alias are there; `compose down -v` leaves no
container, volume or network; Colima's containers, images, volumes and networks are unchanged and
no helper is left. Unit 154 (9 new), selftest 23/23 at 99 MB.
[Raw](measurements/2026-11-20-import.json).

The same day `dmx_import` went into `dmx mcp` (`from`, `projects`, `dry_run`; the result is the
`--json` report, `isError` when an item failed). `make importtest` now also lists it and calls it
through `dmx mcp` for a dry run and a second import (all `exists`): 29/29 with the installed
v0.4.8 dmx as the source (`FROM=unix://$HOME/.dmx/docker.sock`, dockerd 29.9.2; Colima is no
longer installed), import 3.0 s, the check 12 s; the source was left with no container. `make
mcptest` 38/38 (argument and missing-tools errors), unit 154, selftest 23/23 at 99 MB. No memory
path changed.

Later the same day, from Colima with the classic image store (`overlay2`, containerd snapshotter
off): `make importtest` first showed 29/29 while Compose had in fact recreated web and worker; the
check looked for "Creat" and missed "Recreated" (now case-insensitive). The cause:
`com.docker.compose.image` is Compose's localContentDigest, the image ID in the classic store and
the available linux/arm64 manifest digest with the containerd store's per-manifest data, so it
differs between stores for the same image. A label that matches what Compose computes in the
source is now recomputed in dmx (`Import.composeImageDigest`, API 1.48 for `manifests=1`); an
outdated one is kept, so Compose still recreates what was stale. After the fix: classic store
29/29 (import 3.1 s), containerd store 29/29 twice (2.6 and 3.0 s). Unit 163, selftest 23/23 at
103, 100 and 100 MB (import touches no memory path). The same Colima at 2 CPU / 4 GiB went into
`dmx bench --engine` ([benchmark.md](benchmark.md#dmx-bench)): idle 1123 MB, then 3106 MB in
round 2 after keeping the 2 GiB of round 1, against dmx's 234 and 223 MB.
[Raw](measurements/2026-11-20-bench-colima.json). Colima was removed afterwards and `~/.docker`,
`~/.ssh/config` restored.

### Guest crash recovery (2026-11-20)

Before the change a guest kernel panic (`echo c > /proc/sysrq-trigger` in `dmx exec`) left the
VM `running` in `dmx status`, `dmx exec` failing with "no answer from the guest", and the daemon
at 1172% CPU until stopped: the kernel's default `panic=0` waits forever. Now the guest boots with
`panic=-1`, a panic resets it through PSCI SYSTEM_RESET, and the daemon keeps that boot's console
tail (32 KiB at most) in `guest-crash.log`. With containers running it boots a new VM after a
backoff. The first version never rebooted: the crashing VM's vsock closes before it has
stopped, the events stream ends first and `dockerdStopped` cleared the container count, so the
daemon saw nothing running. It now uses the count from the last listing.

`make crashtest` (this Mac, installed v0.4.8 guest, throwaway `DMX_HOME`): 30/30. Four busybox
containers, `always` (httpd on a published port), `unless-stopped`, `no`, and `unless-stopped`
after `docker stop`. Panic 1: `always` and `unless-stopped` running again and the port answering
1.7 s after the panic (1 s backoff included); the other two exited; same daemon pid; the daemon
at 3% CPU afterwards; footprint 394 MB before and 346 MB after. Panic 2 right after: 2 s backoff, back in 2.7 s.
Panic 3 with `dmx stop` during the 4 s backoff: no reboot. Panic 4 with nothing running: the VM
stays stopped; the next Docker client boots it and only `always` comes back (as on any dockerd
start). Against v0.4.8 the check fails at the first panic: `dmx exec` does not return in 30 s.
Selftest footprint alternating v0.4.8/new on the same guest: 102/100, 100/100, 100/99 MB.
[Raw](measurements/2026-11-20-crash.json).

### Soak check (2026-11-20)

`make soaktest` on this Mac (12 cores, 32 GB, load 1.6–2.5), dmx defaults in a throwaway
`DMX_HOME`, installed v0.4.8 guest. 300 `docker run --rm alpine true` and 50 Compose cycles (busybox
httpd on a published port with a named volume, an alpine worker; up `--wait`, one HTTP GET, down
`-v`): 0 failures in 90 s, run median 142 ms, Compose cycle median 0.94 s. Before → after, each
10 s after the idle sweep: host footprint 239 → 253 MB, guest used 111 → 118 MB, daemon 19 → 19
fds and 20 → 20 threads, dockerd/containerd/dmx-agent fds 26/18/20 unchanged, threads +1/+1/0;
no container, network, volume, port forward, shim, veth, netns, mount or user process left.
Five times as long (1500/250, 457 s): 239 → 247 MB, guest 113 → 119 MB, fds unchanged, daemon
threads 21 → 23 (20–29 during the run); dockerd RSS rises 43 → 72 MB in the first 150 runs and
then only to 77 MB by 1500, so it settles rather than leaks. Two runs with the first version also
passed (237 → 249, 239 → 250 MB).

A fixed 35 s wait was not enough: one long run read 230 → 529 MB. The idle trim needs 30 s
without activity and a quiet guest CPU, checked every 5 s, so after a soak it came at 35.1 s;
1 s samples show 522 MB until then and 240 MB 2 s later. The check now waits for the sweep
counter in `dmx status` and 10 s more. Also: `/proc` files read as size 0 (`[ -s ]` is always
false), and PID 1 `sleep`/`httpd` ignore SIGTERM, so `compose down` waited 10 s per cycle until
the services got `init: true`. [Raw](measurements/2026-11-20-soak.json).

### dmx bench first runs (2026-11-20)

`dmx bench` on this Mac (12 cores, 32 GB, macOS 27.2.1; not the Mac of the README table), dmx
alone in a throwaway `DMX_HOME` at 2 CPUs / 4 GiB, four rounds, host load 2.0–4.1: idle 200 MB
(193–228) steady, 144 (138–210) floor, 0.43 % of one core; 2375 MB holding 2 GiB, 292 MB
(282–320) 10 s after freeing it, back within 64 MB in 4.1 s (2.0–4.7); `docker run alpine true`
151 ms (145–159). Memory agrees with the 0.4.7 re-check. The footprint drops in two steps after
the free (to ~330 MB at +2 s, ~285 MB at +4 s). Warm `docker run` samples are bimodal (77–80 or
143–251 ms), also when the docker CLI is timed from Python, so it is not the bench; not explained.
`docker run --rm` adds about 25 ms to a run; the bench times the run and not the removal, as
`scripts/benchmark.py` always did (the README row said `--rm`; corrected). Docker's MemTotal for
dmx is the plugged RAM (1244–1372 MB at a 4G ceiling), so the report adds `memory_ceiling`.
A unit test caught the first `--engine` check missing a Docker Desktop path linked to dmx's
socket (`/var` vs `/private/var`, and a link to a socket that does not exist yet).
[Raw](measurements/2026-11-20-dmx-bench.json), [method](benchmark.md#dmx-bench).

### v0.5.0 release qualification (2026-11-20)

The maintainer asked for the release after the second audit round ("리리즈해라"). The version is
0.5.0 because `dmx import`, local names, `dmx bench` and crash recovery are new commands and
behaviour. The guest was rebuilt from the release commit's tree into `.build/guest-0.5.0`; it is
byte-identical to the guest every suite since the re-pin ran on. The suites ran with
DMX_HOME=/tmp/dmx-rel050 on the 0.5.0 build:

| Suite | Result |
|---|---|
| Swift unit tests | 174 |
| formal models | 15 |
| formal code probes | 17 |
| selftest | 23/23 at 96 MB |
| daemon | 63/63 |
| MCP | 39/39 |
| x86 | 77/77 |
| Docker | 81/81 |
| sandbox | 45/45 |
| crash | 40/40 |
| names | 37/37 |
| launchd | 10/10 |
| soak | 28/28 |
| storage | 64/64 |
| images | 24/24 |
| amd64 Java | 100/100 |
| menu | 25/25, plus its VM test |
| app install | 14/14, plus its unit test |
| LAN | 13/13 (`lan` and `compared` true; access blocked) |
| lifecycle cycles | 4/4 |
| remaining lifecycle | 19/19 |

Two things in the test kit needed repair; neither touched the product:

- **x86test.** Alpine had dropped three of its pinned x86_64 packages, so the check failed on a
  404. They are re-pinned: libexpat 2.10.0-r0, nodejs 24.22.3-r0, python3 3.14.10-r1. Each
  passed `verify-apk`'s signature and datahash check against the keys in the x86_64
  minirootfs.
- **formaltest.** It needs `~/.cache/proof-skills/tla2tools.jar`, which was gone after the Mac
  migration. The jar the v0.3.12 evidence names (sha256 `fc6878c6…`) matches no tlaplus release
  between v1.7.1 and v1.8.0; it was probably a v1.8.0 nightly. The official v1.8.0 jar
  (`fdffef24…`) ran it.
- **test-release local, first run 38/41, second run 40/41; public 39/41.** The failures are explained:
  - `fix_crash_recovers` (new). The panic came about 4 s after `docker run -d`, before ext4's
    5 s commit, so dockerd's record of the start was lost and the container came back as
    `created`, as after a power cut. With `sync` before the panic it was back in 3 s; the
    check now syncs first.
  - `fix_af_inet6_alone`: failed in both local runs, and twice in the public run (39/41).
    Cause, confirmed: macOS's local network prompts. Every fresh dmx.app copy the checks
    installed at a new temporary path raised "dmx would like to find devices on your local
    network" (about ten that evening). While prompts were unanswered, mDNSResponder gave that
    copy no `.local` answers at all: IPv4 failed, and so did the Mac's own name. The daemon
    still started its own A query 13 ms after the AAAA, as designed. The published 0.4.8
    failed the same way (3/3), so it is not a 0.5.0 regression.
    After the maintainer answered the prompts, the installed app (a separate DMX_HOME, so no
    new prompt) resolved:
    - a registered name in 0.01 s (IPv4) and 0.31 s (`AF_UNSPEC`), and IPv6 alone as no
      address in 0.31 s;
    - the Mac's `LocalHostName` to the gateway addresses.

    In that state `dmx status` still said `local_network: allowed`: its kernel probe and
    mDNSResponder's decision differ while a prompt is open. That is the next fix (below).
  - `update_previous_guest_fallback`. test-legacy-exec.py assumed a guest without stdin
    credit (0.4.7). The 0.4.8 guest has credit and correctly holds 1 MiB back instead of
    refusing it. `--credit` checks that, then Ctrl-C (exit 130 in 9 ms) and reaping: 10/10.
- **release.py.** It used `Path | None` annotations, which the Xcode Python 3.9 left on this Mac
  cannot evaluate. It now uses `from __future__ import annotations`.

### v0.4.8 release qualification (2026-11-12)

Four independent-model review rounds finished clean on Sonnet 5.5 and Sol 6.1 high. Review
repairs and isolated counterexamples are recorded in the [release review](reviews/2026-11-12-release-0.4.8.md).
Swift 137; entitled VM 5 plus expected exit 70; fd/EMFILE 9; selftest 23; daemon 63; MCP 36;
x86 77; Docker 81; sandbox 44; image workloads 24; amd64 Java 100; menu 25 plus VM interaction;
app install 14 plus unit test; storage 64; LAN 13; lifecycle scenarios 19 and four restart/data cycles.
Selftest/daemon/MCP were repeated after the final production repair; signed MCP: 36/36.
Host selftest footprint: 97 MiB; local signed fresh: 99 MiB; public signed fresh: 99 MiB
(single runs, not a controlled memory comparison).

Signed local and public verification: 37/37 each, with 19 nested fault scenarios and 9 old-guest
fallback checks each. Public fresh boots the pinned v0.4.8 guest; running-v0.4.7 update keeps
its PID/container/volume and restart applies v0.4.8. All 14 uploaded/re-downloaded assets are
byte-identical, including corresponding GPL sources. Exact helper hash, source hashes, commands,
model settings and result bounds: [measurements](measurements/2026-11-12-release-0.4.8.json).

### Remaining lifecycle repairs (2026-11-12)

Twelve defects repaired and L6 cleared. The original stalled exec leaks its guest child, a
lost daemon spawn fails after 15 s, and a full isolated host volume returns EIO that aborts
ext4's journal and remounts read-only. The candidate reaps stalled execs, retries the lost spawn,
and holds disk writes until space is freed. The 64 KiB stdin bound counts bytes, including tiny
terminal frames; a transient three-frame queue failed legitimate fragmented input and was
replaced by a byte queue. The model explores 139 states at window 4, chunk 1..2, total input 8;
frame-count, credit-guard and reachability mutations fail. No liveness/whole-program proof.

A real blocked-share VM process exits 70 after an injected 0.5 s watchdog (default 20 s), rather
than freeing RAM still held by a callback. Fresh shutdown and clock connections avoid waiting
behind reclaim; UDP sockets explicitly use O_NONBLOCK because MSG_DONTWAIT alone did not
prevent a blocking Unix write. Half-close expiry measures inactivity, not total response time;
real progress renews it and IPv4/IPv6 forward keepalive options read back correctly.

Original unpack corruption, an actual dead network mount and a disappeared physical LAN client
were not reproduced; durable ordering, an injected blocked share and OS socket options are the
respective evidence. Real first-boot SIGTERM and three unpack crashes recover; those samples do
not exhaust crash timings or prove a maximum for all storage/hardware failures. Full commands,
measurements and artifact hashes: [record](measurements/2026-11-12-lifecycle-remaining.json).


### VM lifetime repair (2026-11-12)

A queued net callback demonstrates that the original stop returned before device work ended.
An entitled probe forces an old Machine.release after a successor owns the process-wide HV
slot: removing the alive guard prevents the successor from booting. Failed-init, failed-start
and late swap-reply mutations each fail their corresponding VM regression; the restored four
VM regressions pass. Device queues drain before VM destruction; all guest RAM remains mapped
until teardown finishes. L4 also fences async controller completions; G10's root wrapper is eager.

The finite safety model has 10 reachable states (one split callback, one independent late
callback and two VM generations), with no fairness or state constraints. Removing queue draining
or the alive guard independently violates a frozen property. No natural race rate or whole-system
correctness is claimed. Selftest before/after is 98/97 MiB (one sample each); daemon idle/stopped
is 100/9 MiB. The same hashed release binary passed selftest 23 and daemon 63 checks.
See [measurements](measurements/2026-11-12-lifecycle.json) and
[rerun instructions](../formal/vm-device-lifetime/README.md). The remaining 13 review items stay open.


### Guest clock after sleep and host clock steps (2026-11-06)

Reported by the maintainer: after locking the Mac the VM clock is behind and stays so. The guest's virtual counter
runs with `mach_absolute_time`, which stops while the Mac sleeps, and the daemon set the guest clock only at boot and
before `dmx exec` (at most every 30 s); Docker requests go through docker.sock and never set it.

- A second cause showed up while testing: at 10:12:55 macOS `timed` stepped this Mac's clock back 2.05 s after an NTP
  answer (`TDTF,RejectATime,innv,-2.053392`, then `ResetSynthesizer`). The installed v0.4.6 VM then read 2,070 ms
  ahead of the host (best of 8 `docker exec date +%s.%N`, 23 ms round trip), and would have stayed so until a reboot or
  `dmx exec`. The new daemon logged `the Mac's clock moved by -2 s; the guest was 2.1 s ahead` and stepped it.
- `scripts/test-clock.py` (`make clocktest`, about 3 min): a guest set an hour back is corrected within 61 s by the
  periodic sync on both guests. A guest set 50 ms ahead is slewed by the new agent: 38.7 ms recovered within the
  130 s window, worst backward step of CLOCK_REALTIME 0.0 ms. The v0.4.6 agent ignores `slew_below_ns`: it stepped
  back 48.7 ms and the check fails there, as it should.
- Slew must be measured against CLOCK_MONOTONIC_RAW: CLOCK_MONOTONIC is slewed with CLOCK_REALTIME, and the
  difference of the two stayed at 0.0 ms through a working slew.
- Not exercised: a real sleep (it would sleep this Mac). Sleep is seen as ContinuousClock running ahead of
  SuspendingClock, covered by `GuestClockTests`.
- Memory: selftest `host.footprint_mb` 97 with the new guest, as before; the change adds one agent call a minute.
  Unit 113, daemon 63/63 (v0.4.6 guest), MCP 33/33, selftest passed.
- Review (Sonnet 5.5 and Codex gpt-6.1-sol, independently, on `e7dfaac`): both found that `time_sync` carries the
  host time from before the call, which can wait behind other calls on the shared control connection (reclaim,
  FITRIM), so a sync that waited set the guest back by the wait. Reproduced: with dmx-agent paused for 1.5 s at a
  time for 94 s, `e7dfaac` stepped CLOCK_REALTIME back 188 ms. Now the daemon measures first (`measure`, nothing
  changes; offset less half the round trip), drops a measurement that took over 100 ms unless the offset is over
  1 s, and moves the clock relatively (`adjust_ns`), so the second call's wait does not matter: 0.0 ms back under
  the same pauses (`make clocktest` `stale`). Also from the review: after a failed sync, requests do not wait for
  another for 15 s; and a Docker connection kept open across sleep now has the clock checked before each request
  that runs a process (container start or restart, exec start), not only when it connects. An older agent ignores
  `measure` and sets the clock as before: with the v0.4.6 guest the step check passes, slew and stale fail.
- Second review (Sonnet 5.5, on `5c3656e`): a slow measurement let through for an offset over 1 s was still taken
  at its middle, which can be off by half a 2 s wait, and step a correct guest back by about a second. The true
  offset lies in [arrival - round trip, arrival]; a slow measurement now corrects only by the end of that range
  nearest zero (never more than the real offset), nothing if it holds zero, and is measured again in 15 s.
  `GuestClockTests.estimates`; clocktest step, slew and stale pass again.
- During v0.4.7 qualification `stale` failed once: the guest went back 1,871.7 ms because macOS's timed stepped this
  Mac's clock back 1.86 s at 11:16:55 (`innv,-1.864527`, `ResetSynthesizer`), an hour after the 2.05 s step at
  10:12:55, and the daemon followed it (`the Mac's clock moved by -2 s`). Correct behaviour; the check now watches the
  Mac's own clock too and allows a guest step back only up to the host's plus 50 ms. Rerun on the release guest:
  4/4 with no host step.

### v0.4.4 release qualification (2026-11-05)

All required local release gates pass on version 0.4.4 and its new guest pin: unit 101, bounded
formal checks, selftest 23 (96 MiB), daemon 61, MCP 33, x86 77, Docker 69, sandbox 44, images 24,
Java JIT 100/100, menu 25, app installation 14, storage 64, and local network 13 checks
(real LAN compared, blocked). Both image runs verified live emulator `a75324c3ee1e`.
The first signed/notarized packaging updated GuestPin.swift; the second retained it
(`pin_changed: false`). Signed local installation/update rehearsal passed 32 checks, including
live VM/container/data preservation and the final managed workloads. It also read
`allowed -> blocked` for LAN permission from a new temporary path (later diagnosed as a test artifact, see the finding below). The initial mirror rehearsal omitted the local
base URL from its launchd fixture and intentionally fell back after a public HTTP 404; forwarding
the mirror setting fixed that test setup, with no product change. Raw logs stay local; the [release record](measurements/2026-11-05-release-0.4.4.json)
contains sanitized results. Publication is complete: 14 public assets match and all 32 public
install/update checks pass. Both runs read `allowed -> blocked` from new temporary paths, the same test artifact. The public fresh selftest used 98 MiB.
The installed personal CLI is 0.4.3; these update tests used isolated installations.

### dmx13: signal contexts, writable code aliases and divide errors (2026-11-05, candidate)

Final emulator: `a75324c3ee1e228ead62b88a71c7b42734e8ce7420fdeb592366217af19c7682`.
The complete patch applies to the sha256-pinned FEX 2610 source; all 42 patched files match the
canonical review source. The final emulator was rebuilt with `make fex`, the guest repackaged with
`make guest`, and its live hash checked before the managed-runtime tests.
The earlier successful .NET run preceded the last emulator build and was not counted as final proof.

Actual Opus 5.5 approved the final delta and two small follow-ups; Sonnet fallback was not needed.
Its initially low-severity inherited-SIGFPE note reproduced as a fault loop. A second probe found the
same issue after restoring SIG_DFL and on a plain SIGSEGV. All three now terminate with 136/139,
instead of needing the three-second SIGKILL watchdog. The local previous-host-action copy preserves
non-forced asynchronous behavior. Static review verdicts and model identity are retained in
[the review record](reviews/2026-11-05-fex-dmx13/identity.json); those approvals are limited to the
specified deltas, not an independent review of the entire dmx13 patch.

Changes:

- Signal frames honour an edited `uc_sigmask` and register-only context changes. Handler masks add
  to the interrupted mask; temporary masks for ppoll/pselect/epoll and related waits have their own
  lifetime, including the i386 wrappers. Required host signals still obey the guest's mask when sent
  asynchronously; a blocked or ignored synchronous fatal fault terminates the program.
- One ordinary asynchronous signal is held per thread until a block-entry, loop-edge or syscall
  check has an exact guest state; later signals remain queued in the kernel. Abandoned host signal
  frames are reclaimed, with a threshold to avoid dropping frames used by stack-switching handlers.
  vfork also waits on a pidfd, so descendants holding the pipe no longer prolong the parent's wait.
- A newly writable shared alias of translated executable memory is protected and invalidates its
  executable views when written. The code-page single-step path releases the translated block's stack.
- DIV/IDIV now raise x86's SIGFPE/FPE_INTDIV on zero divisors and quotient overflow at every width.
  The conditional fault preserves pre-instruction flags and x87 state, and 64-bit IDIV loads a memory
  divisor once on either path. REP CMPS waits until its temporary PF/AF operands become real flags.

Final-build runtime results, each run three times on linux/amd64 with digest-pinned images:

| Workload | Required and observed result |
|---|---|
| .NET 8, eight tasks mixing null and divide-by-zero exceptions | `dotnet-ok 320000`, exit 0, 3/3 |
| Java 21, int and long divide-by-zero | 400000 exceptions, accumulator 0, 3/3 |
| Java MIN_VALUE / -1 | `-2147483648` and `-9223372036854775808`, 3/3 |

Fresh final-source checks: `make build`, `make fex`, `make guest`, `make test` (101),
`make selftest` (23) and `make x86test` (77, both FEX and QEMU).
The November 4 qualification logs on the earlier `fb3b0acde0a8` emulator also pass: formal, daemon 61, MCP 33,
x86 77, Docker 69, sandbox 44, images 24, Java JIT 100, menu 25, app installation 14, storage 64 and
local network 12. The earlier Go stress/standard-library build also passed. Those older suite runs
predate the inherited-fatal-signal fixes and are not represented as fresh final-build executions.

Same final host binary, matching kernel/initramfs/agent and 10 vCPUs/8 GiB (the boot defaults), fresh selftest disks,
order dmx12/dmx13/dmx13/dmx12: footprint 97/96 MiB for dmx12 and 96/97 MiB for dmx13, both medians
96.5 MiB (`ri_phys_footprint`). This measures fresh boot, not managed-runtime peak memory.

Cost against released dmx12 on 4 vCPUs/8 GiB, eight paired rounds alternating order, one warmup then best of six per
workload/build, median of round bests. Each round starts only with host CPU idle >=80% and load1 <=3;
observed pre-round idle 80.94-95.99%, load1 1.40-2.43. During timed rounds macOS paged in 227 16-KiB
pages (3.55 MiB) and paged out none. Assembly uses guest CLOCK_MONOTONIC; Python uses a native guest
timer, excluding host exec round trips. Both emulator hashes were verified in the same VM/chroot.

| Measure | dmx12 | dmx13 | Change |
|---|---|---|---|
| Tight loop, `dec; jnz`, 3e9 iterations | 1454.247 ms | 1453.769 ms | -0.03% |
| Compile storm, 262144 new blocks | 248.328 ms | 248.267 ms | -0.02% |
| Python loop | 230.448 ms | 230.548 ms | +0.04% |
| Python start | 105.192 ms | 105.707 ms | +0.49% |

All four median differences are below 0.5%; this is not a claim about every amd64 application. Workloads,
pins, source hashes, raw round samples and managed outputs are in
[the measurement record](measurements/2026-11-05-fex-dmx13.json).

Remaining FEX limits: cancelling a held signal around a synchronous fault can reorder realtime
signals, or lose a payload if the kernel queue is full; asynchronous copies of signals that must
remain unblocked on the host can still see inexact state. Returning to a reclaimed frame after more
than 128 frames and a handler's stack switch can restart an interrupted syscall. A syscall writing
to a protected code alias gets EFAULT, and splitting an alias by protection can prevent a later
mremap. An inherited ignored SIGSEGV can also still bypass an asynchronous re-raise after a guest
restores SIG_DFL (observed on both dmx12 and dmx13); the synchronous-fault fix preserves that older
host-action behavior. These are recorded limits, not covered by the successful managed workloads.

### S3 bucket names and DNS over TCP (2026-11-05)

Reported: boto3 S3 calls fail with name resolution errors, an IPv4-only lookup succeeds, after the
PyPI lookup fix had shipped. boto3 addresses a bucket as `<bucket>.s3.<region>.amazonaws.com`, a CNAME
and eight addresses. dmx did not compress names, so that reply took more than 512 bytes and was
truncated; the same records from a real server over TCP took 211. PyPI's replies fit, so the AAAA rule
of 2026-11-04, which is on the UDP path, was all they ever needed. Measured on this Mac, whose network
answers everything, so no client failed on real names here:

| `dmx-dns-test.s3.ap-northeast-2.amazonaws.com` | 0.4.3 | Fixed |
|---|---|---|
| UDP A | TC, 8 of 9 records, 512 bytes | whole, 9 records, 211 bytes |
| UDP AAAA | 155 bytes | 83 bytes |
| Server answering TCP | first `nameserver` of `/etc/resolv.conf` | macOS's resolver |

What real clients do on the retry, against a fake resolver that truncates UDP A and answers TCP A
(the same in the container with `--network=none`, UDP AAAA empty):

| TCP AAAA | glibc 2.41 `AF_INET` | glibc 2.41 `AF_UNSPEC` | musl `AF_INET` / `AF_UNSPEC` |
|---|---|---|---|
| answered, or SERVFAIL | ok | ok | ok / ok |
| no answer | ok | still blocked at 25 s | ok / ok |
| connection closed or reset | ok | `Temporary failure in name resolution` | ok / ok |
| TCP refused | fails | fails | `Try again` / `Try again` |

glibc sends both families on the retry. The second and third rows match the reported symptom, and an
earlier report came from a network that drops AAAA; that this one does the same is inferred. amd64 under FEX and arm64 gave the same results on real names, so
the x86 work is not involved. Reproduced on a real VM with no network setting changed: multicast
records registered as shared answer A and leave AAAA silent, and macOS alone knows the name.

| 4 and 40 records, A answered, AAAA silent | 0.4.3 | Fixed |
|---|---|---|
| UDP A, 40 records | TC | TC, the only one still cut |
| TCP A / AAAA, 40 records | NXDOMAIN / NXDOMAIN (another server) | all records / empty in 0.31 s |
| glibc and musl, default bridge and user network | fail | ok, glibc `AF_UNSPEC` at most 0.96 s |

dockertest's 11 new checks: on released 0.4.3 ten fail and the other 70 checks pass (`dns_large_udp_cut`
passes on both, as it should); the fix passes 80/80. Real boto3 `head_bucket` on a missing bucket reaches
S3's 404 in glibc and musl, default bridge and user network, and amd64. daemontest 61/61, unit 105,
selftest 23/23 three times at 102, 97 and 100 MB. 1000 TCP connections to the gateway: 1000 answers in
0.4 s, descriptors 30 before and 30 after; 50 left open were closed by the gateway when idle.

Memory: dockertest read `one_container` at 415 MB here and 281 MB on 0.4.3, with guest use 138 and 137,
on different guests. Pre-fix source of the same version against the fix, same guest and data disk, four
rounds each in the order base, new, new, base, base, new, new, base:

| Host footprint, average MB (range) | Before the fix | With the fix |
|---|---|---|
| dockerd idle | 270.75 (269-273) | 270.75 (268-276) |
| One container | 295.75 (294-298) | 295.25 (293-300) |
| After 200 lookups of a bucket's name | 322.5 (321-325) | 322.75 (320-327) |

No cost. The 415 is that test's order and timing, not this change.

On the network that showed the failure, as reported above: `AF_INET6` alone still failed at times, 95 s for 10 lookups of
one host. Reproduced here with a multicast record that answers A and leaves AAAA silent: the AAAA rule needed an A lookup
in flight or within the last 5 s, so alone it got SERVFAIL after 5 s, and glibc's two attempts made about 10 s and
`Temporary failure`. Now it starts an A lookup of its own:

| Lookup alone, glibc in a container | 0.4.5 | Fixed |
|---|---|---|
| A answered, AAAA silent: raw AAAA | SERVFAIL 5.06 s | empty NOERROR 1.01 s |
| The same: `AF_INET6` | `Temporary failure`, 5.06 and 10.03 s | no address, 1.04 and 1.01 s |
| The same: `AF_UNSPEC` | ok 0.31 s | ok 0.31 s |
| A and AAAA both answered: `AF_INET6` | ok 0.01 s | ok 0.00 s |
| Neither answered: raw AAAA | SERVFAIL 5.02 s | SERVFAIL 5.00 s |

daemontest's `dns_aaaa_alone` and dockertest's `dns_glibc_aaaa_alone` are the only new failures on 0.4.5 (63 and 81 checks;
daemontest's `update_*` also fail there, since an installed binary is not a source build). The fix passes 63/63 and 81/81, unit
106. selftest 96-99 MB; dockertest with one container 310 MB, 318 MB on 0.4.5, idle 84 MB both. Shipped in 0.4.6, and the maintainer
reports it works on that network (no numbers). The first version of the dockertest check passed on nothing: `getent ahostsv6` asks with `AI_ADDRCONFIG`, which sends
no query on a network without IPv6. It finished in 0.2 s where the wait is 1 s, which gave it away.

### DNS on a network that does not answer AAAA (2026-11-04)

A work Mac on 0.4.1: `RUN uv pip install` in `docker build` failed with `failed to lookup address
information: Try again`, at a different package each time, with or without `--network=host`, while
the Mac resolved `pypi.org`. 40 rounds measured in a musl container on that Mac:

| Query | Result |
|---|---|
| dmx gateway, `pypi.org` A | NOERROR 40/40, at most 0.67 s |
| dmx gateway, `pypi.org` AAAA | SERVFAIL 40/40, at most 5.01 s |
| dmx gateway, `files.pythonhosted.org` AAAA | NOERROR 40/40 (CNAME only), at most 5.01 s |
| 1.1.1.1 directly, A / AAAA | NOERROR / timeout 40/40 |
| `getaddrinfo("pypi.org")` | `Try again` 40/40 |
| TCP to a `pypi.org` address, port 443 | connected 40/40 |

The network drops AAAA queries; dmx turned that silence into SERVFAIL after 5 s. What each client
does, against a fake resolver:

| A | AAAA | glibc | uv (static musl) |
|---|---|---|---|
| answer | empty | ok | ok |
| answer | SERVFAIL | ok at once | `Try again` after 5.1 s |
| answer | no reply | ok after 15 s | `Try again` after 5.1 s |

Reproduced without changing any network setting: a multicast DNS record registered as shared answers
A and never answers AAAA (a unique one gets a negative answer at once). uv pointed at that name on a
closed port, so `Connection refused` means the name resolved:

| Path | Before | After |
|---|---|---|
| Gateway, A and AAAA together | A 0.01 s; AAAA SERVFAIL 5.01 s | A 0.01 s; AAAA empty NOERROR 0.31 s |
| Gateway, AAAA after A | SERVFAIL 5.01 s | empty NOERROR 0.30 s |
| uv, default bridge | `Try again` 5.08 s | refused 0.39 s |
| uv, user network (dockerd's DNS) | `Try again` 5.09 s | refused 0.38 s |
| uv, `docker build` RUN | `Try again` at 5.2 s | refused at 0.5 s |
| glibc, default bridge / user network | ok 5.02 s / 4.02 s | ok 0.31 s / 0.32 s |

daemontest's new `dns_aaaa_unanswered`: the old code fails only that check, 58/59 (5059 ms); the fix
passes 59/59 (344 ms). Unit 100. selftest 23/23 in a throwaway home, three runs each: 96-98 MB before,
94-98 MB after, within noise. A real `docker build` of 16 requirements (78 packages) through the fix
succeeded; 36 requirements (141 packages) succeeded 3/3 on the old code on this Mac's network, whose
resolvers answer AAAA. The fix has not yet run on the affected network.

A cause ruled out on the way: file descriptors stayed at 32 through those builds.

### FEX: signals and an exact guest state (2026-11-04, shipped in v0.4.3)

The amd64 `postgres` crash below is `gosu`, a Go program, and not Postgres: `gosu postgres true` failed about 14% of runs under
FEX and none under QEMU (600/600), with `true`, `busybox`, `bash` and `psql` at 0/400. `GODEBUG=asyncpreemptoff=1` made it 0/300. Load
raised the rate because a slower start gives Go more time to preempt. So this hits amd64 Go programs generally.

Go's handler pushes the interrupted RIP on the interrupted stack and resumes at `asyncPreempt`. It needs an exact state, and FEX could not
show one: inside a block only the instruction's RIP, with that instruction half done; in the dispatcher, stale saved registers. A handler that
returns never notices, because the host context resumes exactly. A handler that moves the guest restarts from that state.
Splitting blocks with `FEX_MAXINST=1` made it worse (123/200), which pointed at the dispatcher rather than RIP reconstruction.

`fex-2610-dmx12` sends such a signal back to the kernel, keeps it blocked, and takes it at the next check at a block entry, loop edge or system
call start. A first version queued it in FEX's own deferred frames. Review found that design wrong outside short C++ sections (masks inverted by a synchronous
fault, reentrancy, loss), and it would have hung: the InSyscallInfo bug below, seen as a `gosu` spinning for 30 minutes with three threads asleep in `futex` with signals masked.

Five more defects came up on the way, all fixed in dmx12: `InSyscallInfo` was lost on a signal during a system call (our dmx9 restored 0 while the call was still in progress); busybox's `timeout` always ran to its limit, because a vfork
child's forked watcher inherited the pipe the parent waits on (`timeout 3 true` exited 143 after 3 s); a signal during `exit_group` ran its handler with the thread's state gone (10/10 crashes with a timer armed);
`GetArmESR` stepped through signal frame records 16 bytes per byte, reading off the end of the stack (a guest SIGSEGV could crash FEX itself, also in upstream main); and a moved RIP leaked the block's spill stack.

| Check | dmx11 | dmx12 |
|---|---|---|
| `gosu postgres true` | 96 of 700 failed | 0 of 1000 |
| `gosu root true` | 81 of 300 failed | 0 of 1000 |
| `FEX_MAXINST=1 gosu postgres true` | not run | 0 of 1000 |
| `signal-resume` fixture | 0 of 10 passed | 10 of 10 |
| `signal-syscall` fixture, its first version | 0 of 10 passed | 10 of 10 |
| `signal-mask` fixture, without its code page phase | 0 of 6 passed | 10 of 10 |
| `timeout 3 true` | exit 143 after 3 s | exit 0 at once |
| x86test | failed the 3 checks it had gained by then, in each of 3 runs | 61/61 with QEMU too |

Load was 3-20 for those. Those are on the candidate before the last change; see the qualification below. `signal-mask` catches the code page
case: a build without the page opening passed 1 of 10, after a first version of the fixture let that build pass 10 of 10.
The 123/200 figure above came from an interim dmx12. Reviewed by Opus 5.5 (three passes) and Codex (two complete passes): the last of each asked for changes, and those
that were not older behaviour went in without a further pass.
Accepted limits: two realtime signals of one number queued to one thread can swap order, `siginfo` is lost if the kernel's queue is exhausted, and asynchronous copies of SIGSEGV and
similar signals are still delivered inexactly.

### dmx12 qualification and cost (2026-11-04)

Final emulator `60c150a89c`. Cost against dmx11, eight rounds alternating in both orders, each the best of 6 runs, medians of those, load 2-6 in this set:

| Measure | dmx11 | dmx12 | Change |
|---|---|---|---|
| Tightest loop, `dec; jnz`, 3e9 times | 1405 ms | 1459 ms | +3.9% |
| Compile storm (262144 new blocks) | 251 ms | 254 ms | +1.2% |
| Python loop | 650 ms | 680 ms | +4.6% |
| Python start | 104 ms | 104 ms | unchanged |

Earlier forms measured the same way: the check before every backward branch, Python loop +3.7%, which review showed wrong for REP SCAS; the check on the taken path reached by a jump, +9.9%. The final form inverts the branch.

The last review found the REP SCAS case: a check before the branch restarted a search whose match was already decided (`signal-resume` 4 of 6 failed, QEMU passed). Now only a taken backward branch has a check. Also accepted from that review: a handler reading EFLAGS during `rep cmps` sees temporaries in PF and AF, which a restart recomputes.

Suites on the final source and emulator, live hash checked: unit 101, formal, selftest 23 (97 MB), daemon 61, MCP 33, x86 61, Docker 69, sandbox 44, images 24 with 200 `gosu` runs per platform, Java 100/100, menu 25, app, storage 64, localnet 12 (allowed). A first run of the Docker suite failed on port 20081: a daemon left by my own interrupted run held it, shown by `lsof` and its `DMX_HOME`; stopped, the suite passed.
A Go 1.27 program with call-free loops on 4 goroutines and an allocator ran 480 s on 4 vCPUs on an earlier dmx12 with the same signal design: 1225906 rounds, 238 collections, no arithmetic errors, no crash. On dmx11 the same image's `go version` itself segfaulted. Nothing measures the spill stack directly.
Touching memory at 5-8 GiB/s right after boot, 6 and 7 GiB of an 8 GiB ceiling: no OOM kill.

### Large allocations refused by the overcommit heuristic (2026-11-04)

`go build -a std` under FEX failed with `fork/exec ...: cannot allocate memory`. `MemTotal` is what virtio-mem has plugged so far (1.2-1.9 GB in a VM with an 8 GB ceiling), and the default heuristic refuses any
single mapping larger than that. Not specific to FEX: in a native arm64 container at `MemTotal` 1244 MB, an anonymous mmap of 1 GiB worked and 2, 3, 4 and 6 GiB failed with ENOMEM. With `vm.overcommit_memory=1`, which LinuxKit also sets,
all succeed, and `go build -a std` passed on 3 of 3 fresh boots in 42-44 s. It is a kernel command line setting, so the guest is unchanged by it. Too much memory now ends in the OOM killer rather than ENOMEM, as on Docker Desktop.
`vm.max_map_count=262144`, also from LinuxKit and asked for by images such as Elasticsearch, went in with it (maintainer, 2026-11-04). It raises a limit and reserves nothing.

### Local network permission across updates (2026-11-05)

The real thing, measured with v0.4.5: this Mac's signed app updated in place from 0.4.3, on a UUID no launchd test had
run. `dmx status` read `blocked` at the first look and `allowed` about a second later, with no answer given. The
probes below predicted it.

Why the owner had to answer again at 09:06 after publishing 0.4.4: the prompt came from
`prove-release.py`, whose launchd job runs from a new temporary folder every time. 0.4.3 read `allowed`
there only because its UUID was already allowed for the installed copy; 0.4.4 had a new UUID and no rule
for that path. So that check could not show whether an update in place keeps the permission, and the
release notes' wording overstated it. [Raw results](measurements/2026-11-05-local-network-update.json).

How macOS decides, from `nehelper`'s log and `com.apple.networkextension.plist`: an answer is stored by
signing identifier and path, and the kernel's policy lists Mach-O UUIDs read from that path. A release
changes the UUID, so its first local network operation is refused. macOS then logs `allowed by preference
... but received prompt. Clearing cached UUIDs`, re-reads the path and allows the next one, with no prompt.

Small launchd probes under identifiers macOS had never seen, so one rule each as on an ordinary Mac:

| Situation | Result |
|---|---|
| App engine, update at the same path | first probe blocked, allowed 1 s later, no prompt (4/4) |
| Same, with `AssociatedBundleIdentifiers` | identical (2/2); the rule stays on the helper's identifier and path |
| Standalone CLI, update at the same path | identical (4/4) |
| Same identifier at a new path | blocked, prompt raised, no repair |
| Allowed path while another copy's prompt is open | blocked, no system log; still blocked 4 minutes after the copy was deleted; allowed within 2 s of the answer |
| Started from a shell | allowed at once, same unapproved build (an agent's shell, not Terminal.app) |

So 0.4.4's three-second recheck is enough for an update in place, and moving the permission to the app's
bundle is not needed; the earlier idea that a stale UUID cache would block one-rule Macs for long was wrong.
The open-prompt row is consistent with the installed 0.4.3 staying blocked from 19:43 to 19:58 on November
4 while a test copy's prompt waited, and 19:59:15's repair is the same log line on real dmx.

What this means for each installation: a legacy CLI moving to the app, or a moved app, asks once more (new
path). `make install` and `make app` builds are ad-hoc signed, which macOS names `dmx-55554944<uuid>`: each
build is a new program and asks again; five such rules had piled up at `.build/dmx.app`. A rule for a
deleted path stays in Settings, and this macOS has no way to remove it.

Not measured: a Developer ID signed dmx through a new release on a stable path (the probes used an Apple
Development identity), an engine started by the menu app across an update, and a denied answer. `make
localnetupdatetest` repeats the probe rows; after two prompts on first use it needs no answers, even after
`/private/tmp` was emptied, and passed 4/4 here with 1 s recoveries.

### Local network permission allowed (2026-11-04)

After the owner allowed dmx on the Mac that measured `blocked`: on the installed signed 0.4.2 under launchd, `dmx status` says `allowed`, the Mac's own
`.local` name resolves in 0.24 s, a LAN DNS server answers, and `make localnettest`'s script passes 12/12 with `compared: true`. Measured with a VM started after allowing, so
the moment of the change itself is still unmeasured.

### amd64 crashes under FEX on a busy Mac (2026-11-04, cause found above)

The 0.4.2 image matrix failed once: `postgres` on `linux/amd64` exited 139 about 0.3 s after starting,
with no output. Looping that image, 25 at a time, candidate always first, while other work on the Mac
pushed the load from 4 to 149:

| Round (candidate first) | 0.4.2 | 0.4.1 |
|---|---|---|
| 1 (load up to 149, then 40) | 9/25 | 7/25 |
| 2 (20, then 9) | 10/25 | 4/25 |
| 3 (8, then 4) | 6/25 | 1/25 |

Candidate 25/75 against 12/75 looked like a regression, with load falling through each pair. So the
order was reversed, in short blocks of 15 at a load of 3 to 6, published version first:

| Round (published first) | 0.4.1 | 0.4.2 |
|---|---|---|
| 1-2 | 0/30 | 0/30 |
| 3 | 2/15 | 0/15 |
| 4 | 3/15 | 0/15 |
| `linux/arm64` control | 0/15 | 0/15 |

Not a regression: same guest and emulator bytes (`ade3c89d...`), and the difference followed the order.
Of the 37 crashes in the first set: 30 exit 139, 18 of them with no output at all; 6 exit 2, among them
Go's `all goroutines are asleep` from a recursive `internal/godebug.update` during `gosu`'s
start-up; and one exit 1, `mkdir: can't create directory ''`. That reads as x86 code or data going
wrong under FEX, not as Postgres. `dmesg` reported nothing. Java's 100/100 in the same qualification
came while the load was also about 10, so this is not simply load. The cause is unknown; a single
matrix run passes most of the time, which is why earlier releases show 24/24. Written before the cause was found: see above.

### Local network privacy under launchd (2026-11-03 to 11-04)

A launchd-started process has no app to inherit macOS's permission from. A shell-started one inherits
the terminal's, which is why daemontest never saw this. Measured with a small probe, undecided state,
on the same Mac and network:

| Process | Multicast and LAN UDP `send` | LAN TCP `connect` | Own `.local` through mDNSResponder | Public UDP |
|---|---|---|---|---|
| launchd, inside a bundle | EPIPE | EHOSTUNREACH at once | no answer | ok |
| launchd, no bundle | EPIPE | EHOSTUNREACH at once | answered | ok |
| shell, inside a bundle | ok | connects | no answer | ok |
| shell, no bundle | ok | connects | answered | ok |

So this is not a v0.4.0 regression for LAN addresses: a launchd-started binary is blocked with or
without a bundle (older releases were not run). The bundle adds the `.local` gate, and an earlier entry
here that called launchd irrelevant had measured only `.local`. On the installed 0.4.1 the permission
stayed pending overnight with the prompt raised, and nothing told the user why LAN access failed.
macOS shows the prompt ("Showing local network alert ... even though not in the foreground").

The first run of a newly signed build answered `.local` with its sockets blocked, later runs did not,
so a blocked report does not promise that a `.local` lookup fails. The probe sees sockets only; a
shell-started daemon inside the bundle reports `allowed` while mDNSResponder still holds its `.local`
queries, and the doctor text says so. `make localnettest` holds in either state: the report against a
real TCP connection from the guest, under a real launchd job.

Not measured: the allowed state of a launchd engine, what happens the moment the prompt is answered,
denial, older releases, and a Mac whose first DNS server is on the LAN (DNS over TCP goes straight to
that server, so it should fail the same way). Answering macOS's prompt takes the Mac's owner.

### Storage preflight (2026-10-30)

Regenerable local output was 5.437 GiB. Removed 4,718,551,040 allocated bytes (4.394 GiB)
from duplicate old distributions, test installations and old guest copies. Kept compiled build
cache, v0.4.0 guest baseline, raw review/transport helpers, all committed evidence, installed
app/CLI and `~/.dmx` (including user data and pinned source build cache). Before cleanup,
`~/.dmx` used about 1.837 GiB: cache 1.195 GiB, sparse 64 GiB data disk 451.55 MiB allocated,
daemon log about 60 KiB. These observations do not establish the cause of earlier macOS swap.
At resumed preflight, macOS swap was 0 MiB. No host pressure stress was run.

Source-qualified v0.4.1 and actual Opus5.5 final approval are recorded in
[the review](reviews/2026-10-30-storage-opus55/README.md) and
[measurements](measurements/2026-10-30-storage.json). The initial review found inherited-pipe
collector lock retention and fatal/silent diagnostic setup. Fixed child-owned cancellation,
bounded contention wait, best-effort sinks with status warnings, and same-daemon boot retries.
Latest source/pin passes unit97, storage64 (including four real-Linux Rust tests), selftest23,
daemon58, MCP33, menu25+typedVM1 and app14+typed install1. Earlier full compatibility passes
x8653, Docker69, sandbox44, images24, Java100; normal Docker/emulator payloads are unchanged.
The first menu fixture lacked its source bin/cli-plugins links; corrected the isolated home
and retained the failure/diagnosis before the final pass.

Paired fresh 2CPU/2GiB samples: VM-only 75.735→75.798 MiB; Docker-idle 187.345→192.454 MiB,
15-second one-core CPU samples all <0.04%. Guest used memory stayed63MiB; cache75→81MiB
accompanies the Docker footprint difference. Single paired samples do not establish a fixed
5.11MiB logging cost or a CPU improvement. Selftest idle98→97MiB, final reclaim104MiB in314ms.
No host pressure stress was run. Disabled/unsafe sinks preserve engine availability; agent
restart/surviving-child diagnostic pipe limitations are documented separately from container logs.

Baseline source v0.4.0 selftest: 23 checks passed, host idle 98 MiB, after-reclaim 103 MiB.
Initial flood test failed its LF-only console marker assertion. Independent real-VM diagnosis
observed `opost onlcr` and the exact tail `CONSOLE-TAIL\r\n`; current/backup log sizes were
422/1,048,576/1,048,576 bytes. Corrected the harness to accept the actual terminal newline;
this is a test defect, not evidence of dropped console output. Retain the failed result and
byte/stty diagnosis with final verification evidence.


### Native app review and unified installation (2026-10-29, v0.4.0 published)

Actual `claude-opus-5-5` reviewed immutable source snapshots read-only. Initial and follow-up
findings were repaired: setup and operation errors no longer retain a normally stopped UI;
slow first downloads have no artificial start deadline and remain cancellable; accepted lifecycle
receipts outrank late boot snapshots; passive menu reads neither boot the VM nor reset idle,
and active completion timestamps survive overlapping passive requests. Every helper is reaped.

App installation verifies publisher and version before executing incoming code, exchanges
complete app directories atomically with `RENAME_SWAP`, and atomically replaces the CLI link.
Rollback preserves the original app inode on failed CLI commit. The destination's Developer ID
identity is checked even when the installer CLI is source/ad-hoc; a runnable marker-writing
fixture was rejected before execution, with an explicit source-signing positive control.

The actual native app recovered from a real bad-context setup failure and exited on normal
idle stop. A real pinned guest streamed slowly reached ready at **179.019 seconds**, then the
UI exited on idle stop. Neither test injected a lifecycle receipt. The narrow late-snapshot
interleaving is covered by a deterministic production-state test; direct menu/submenu clicks
remain outside the available native tool's proof. Initial/final selftest engine samples were
98/94 MiB; the preceding feature sample was93 MiB. These are individual samples, not a claimed
memory improvement or regression. [Reviews](reviews/2026-10-29-menu-opus55/README.md),
[measurements and staged checks](measurements/2026-10-29-release-0.4.0.json).

Final signed package at `9297d39` kept `pin_changed: false`. Apple accepted CLI submission
`66a23bd8-e241-4d59-bd2b-cbc21650b739` and app submission
`df0826c9-2a5b-40fb-b2f4-1c64443c7eb6` (no issues). The compiled sections outside
`__LINKEDIT` match the tagged source build, and the bundled helper matches the signed CLI.
The 5,400,328-byte app/CLI archive has SHA256
`5c01c86b721b28a653cdcfaacce493cd1481b94ee36e16d289e156ca97c41a12`.
Its generated installer installs the complete app, CLI link and pinned tools without starting
the engine; codesign, stapler and Gatekeeper accept the installed result. Stock notarytool
uploads timed out; an authenticated official Apple REST/S3 upload completed over verified TLS
and was accepted. This transport workaround changed no product code or global network settings.

Distribution upload: the maintainer authorized one manual upload-only GitHub Actions job after
local large-file transfer remained slow. The job reconstructed the exact pinned source archive
from the previous public release, uploaded it in 25 seconds, and its active workflow was then
removed from main. App builds and acceptance stayed local. This does not adopt GitHub CI.
[Reviewed workflow and run evidence](reviews/2026-10-29-menu-opus55/distribution-upload/README.md).

Public distribution: all 14 uploaded sizes/digests and all 14 re-downloaded files match.
A fresh public installer (uncached pinned tools and guest) passes signature/ticket/Gatekeeper
checks, VM selftest 23 and real arm64/amd64/386 container checks. Public whole-app update retains
VM PID, running container ID and named-volume contents. The previous public v0.3.12 CLI updates
to v0.4.0, then the unified installer adds the app and CLI link while the same old daemon,
container and volume stay alive. All isolated daemons are cleaned up. The published installer
then updates this Mac's app/CLI without starting its engine. Detailed outcomes are in the
release measurement file; direct GUI Start/Stop/Quit acceptance remains open.

### Native menu app (earlier on 2026-10-29, source/local installation)

The maintainer approved dmx.app with engine/container controls and normal/idle UI exit.
The local ad-hoc-signed app is installed in ~/Applications; the CLI binary does not link
AppKit. Public v0.3.12 remains CLI-only.

Final Core checks: unit 81 executed (the runner reports 82, including one opt-in VM skip),
VM selftest 23, daemon 58, MCP 33, sandbox 44, menu lifecycle 12, plus the separately enabled
typed MenuEngine real-VM container/start/stop/shutdown test. A silent connected peer returns
docker_timeout on a one-second deadline while the server is still open; assertions precede
teardown. Independent code review resolved reconnect/observer/error-window findings, then
approved the deadline and startup-receipt fixes at those scopes.

After opening the menu with no containers, the menu process measured
14.95 → 14.92 MiB and 0.002103% of one core over 45.002 s.
This is one sample (host-pressure level 2 throughout), not a general overhead guarantee.
Engine selftest was 97 → 93 MiB in single before/after samples; no memory
improvement is inferred. External stop closed the actual menu process, and the daemon exited
after its usual linger.

The actual error dialog, OK callback and a synthetic QA receipt updating the existing error
window were checked. Full menu/submenu screenshots and direct GUI container/Quit clicks remain
unverified because the native tool cannot select a windowless menu app. API/VM evidence is
not presented as GUI-click proof. See [raw measurements and scope](measurements/2026-10-29-menu-app.json)
and [reproduction](menu-app.md).


### Formal-review repair for v0.3.12 (2026-10-29)

[The causal analysis](formal-verification-miss-2026-10-29.md) separates a newly introduced
post-send dup failure, precomputed observation flags, teardown-supplied wakeup and shared
FD test hazards. RPC exchanges now hold one pre-send lease, validate IDs and retire on
uncertain errors without replay. Server reply failure closes the connection; daemon errors
preserve code/message/hint. Equal-archive tag receipts also refresh.

The original FD properties stay frozen. Two fixed models check 134 FD states and 26 RPC
states; thirteen required mutation/reachability failures include guard harm, atomicity and
replay. Unit tests use safe binding substitution; destructive/gated FD reuse is child-only.
Source binding and shutdown mutants now fail concrete assertions. `make formaltest` builds
current Core and runs the integrated guard. These are finite safety checks, not unbounded
or whole-program proof. [Skill deltas and blind evaluation](../formal/skill-improvements/README.md)
and final Opus model identity/read-only verdicts are retained.

A post-review daemon run passed 57/58; the failing critical memory check discarded its
qualifying tuple and gated on an immediate new sample. Original failure, five isolated
original-path passes, a synthetic replay proving a legal false rejection and the scoped
Opus review are retained. Exact attribution of the original failure remains inferred
because its qualifying tuple was not recorded. The repair keeps the same joint limits
and deadline; no memory-controller behavior was altered.


### Independent Opus 5.5 review (2026-10-29, after v0.3.11)

Claude Code explicitly selected `claude-opus-5-5`; both initialization and assistant
messages reported it. It completed 38 read-only turns (22 Read, 14 Grep, 1 Glob), with no
fallback. The parent independently validated its three findings: (R1) a child-process-only
second-lease EMFILE injection made actual `AgentClient.call("second")` return the first
request's result; control returned the second result; (R2) removing the model's closed guard
still passed, 254 generated / 108 distinct states, depth 13; (R3) an isolated Core build
without close's shutdown still passed all three original socket tests. The parent also
forced R4's close/open/dup2 schedule, replacing an unrelated test file FD with a socket.
These are code-level/fault-injection observations, not production frequency measurements
or injections into the signed binary. No P0/P1 was identified in this review scope.

The original model's green 134-state result remains a historical observation but does not
adequately protect against guard regression. Frozen Properties.tla and original logs are
unchanged; the report now makes the caveat prominent. Product fixes remain next work.
See [the validated review](review-2026-10-29-opus55.md) for corrected code locations,
original reviewer output, reproduction sources, saved logs, and the lower-priority
same-archive/different-tag observation (not applicable to the official 0.3.10 -> 0.3.11 pair).

### v0.3.11 qualification (2026-10-29)

All checks ran sequentially against a guest built in `.build/guest-0.3.11`, through an
isolated `DMX_HOME`; the installed guest was not overwritten by this release work. Unit 66,
selftest 23, daemon 58, MCP 33, x86 53, Docker 69, sandbox 44, all 24 pinned image cases and
the 100-run Java gate passed on their first runs. The formal model, mutation and reachability
sanity checks also passed their expected outcomes in an isolated copy, preserving the
original investigation's evidence. The four boot files match 0.3.10's pin byte for byte.

Selftest measured **96 MiB idle**, returning the 1 GiB allocation from **1121 to 100 MiB
in 2112 ms**. This is a single fresh-boot sample, not a comparative performance claim.
Commands, durations, check results, image digests, live emulator identity and memory readings
are in [the release record](measurements/2026-10-29-release-0.3.11.json).

Published from `13c1257` with Developer ID signing and Apple notarization. Both packaging
runs were accepted; the second reported `pin_changed: false`. All 14 uploaded asset sizes
and digests matched, then all 14 downloaded files matched locally. Local installation
rehearsal selftest: 23/23, 97 MiB; fresh GitHub installation: 23/23, 95 MiB. The signed
0.3.10 updater kept the running VM and container, and the data disk and named volume survived
the subsequent VM stop/start. Before any explicit guest fetch, with the guest download URL
set to an unreachable local port, the receipt, `dmx guest` and `dmx doctor` reported
v0.3.11; every boot-file inode and hash stayed the same. Published arm64, amd64 and 386
containers passed (the 386 busybox is ELF class 1); the live FEX hash matched the build.
The downloaded binary also passed MCP 33/33, including large streams, timeout and cancellation.
Deterministic descriptor reuse remains covered by the source regression tests and model,
not claimed as forced through the public CLI. All details are in the same release record.

### FrameConnection formal bug hunt (2026-10-29)

- [x] Scope close versus queued/in-flight framed socket I/O; freeze two protocol invariants
  before running the model, record a source correspondence map and the model's assumptions.
- [x] Reproduce wrong-socket reads and writes on unchanged `2ed2c21` with forced descriptor
  reuse. Keep failing property assertions in `formal/frame-connection-lifetime/evidence/repro-before.log`.
  A third test observes the header/body boundary before close; the original pending read
  did not finish by its deadline. This is code-path evidence, not a demonstrated guest escape
  or a measurement of production failure frequency.
- [x] Fix frame ownership with a close-locked `F_DUPFD_CLOEXEC` lease, released on frame
  completion; shut down on close to wake pending I/O. Public signatures and framing stay the same.
- [x] Recheck TLA+: one connection, two frame operations, two syscalls each, one descriptor
  reuse; 290 generated / 134 distinct states, graph depth 13. `NoForeignIO`, `NoLateAcquire`
  and `TypeOK` hold. All actions are exercised; both must-fail reachability checks and the
  unfixed mutation fail as expected. No fairness, state constraints, unbounded proof or
  blocked-I/O liveness claim. Frozen properties are unchanged.
- [x] `make build`, `make guest`, selftest 23/23, unit 66/66, daemon 58/58, MCP 33/33.
  Single before/after `ri_phys_footprint` samples: idle **94 → 96 MiB**; after touching/freeing
  1 GiB **1122 → 101 MiB in 309 ms** before, **1123 → 104 MiB in 110 ms** after. These
  samples do not establish a memory or speed improvement/regression. No new guest RAM allocation.
- The model excludes raw `.fd` users (splice/relay, Docker HTTP), kernel internals, VM
  destruction and guest vsock flow control. The report, JSON findings, model, reproduction,
  correspondence checks and all cited logs are in `formal/`. No Artifact tool was available,
  so the report is self-contained local HTML. The investigation added no GitHub CI or signed
  release; the fixes were subsequently published in v0.3.11 (see the release record above).
- Next verification candidates, not findings: old VM memory callbacks versus reattachment;
  virtio-block flush ordering with the guest's request submission rules included.

### v0.3.4 qualification (2026-10-27)

The final FEX guest passed unit 59, selftest 23, daemon 57, MCP 33, x86 49, Docker 69, sandbox
44, image matrix 24 and repeated amd64 Java 100. Idle footprint was 97 MiB (before: 95);
reclaim was 1125 → 105 MiB in 105 ms (before: 1123 → 102 in 320 ms). These are local samples,
not a fresh cross-engine comparison. The old FEX failed one in 40 Java runs on both host versions;
the signal-only fix still failed one in 100, while the decoder-only candidate passed 150/150.
Early experiments that packaged the wrong emulator are classified as baseline, not candidate
proof. Full artifact hashes, commands and evidence limits are in
[the release measurements](measurements/2026-10-27-release-0.3.4.json).

Publication: 14 uploaded assets matched their local hashes and were downloaded and checked again.
The installer fetched the signed/notarized binary, and its guest selftest passed (97 MiB idle).
Updating a running 0.3.3
kept the old VM alive, retained its data, then loaded the new guest/FEX at the next boot. The
published binary ran arm64, amd64 and 386 containers. Tag: `v0.3.4`, commit: `04ef90d`.

### FEX code patching (2026-10-27, after v0.3.4)

The six Java crash reports are reproduced byte for byte by decoding the first one or two bytes of
HotSpot's verified-entry word from the old version and the rest from the patched `jmp`. That
includes three fault addresses, a register truncated by the mixed `mov ebx, edi`, and the
SIGILL/#GP offsets. `entry-patch` fixture, 20 runs each: dmx8 2/20, signal-only 2/20,
decoder-only 20/20, dmx9 20/20, dmx10 20/20, QEMU 20/20. `code-stale` fixture: dmx9 0/20 and dmx8
0/10 (every run still executed an old version), QEMU 30/30, dmx10 20/20 and the candidate 15/15.
dmx10 suites: selftest (idle 96 MiB, reclaim 1121 → 102 MiB in 217 ms; dmx9: 97, 1125 → 105 in
105 ms), x86 53/53 (node 256 ms, python loop 193 ms, both unchanged), image matrix 24/24, Java 100/100 with javac's
median 2.08 s (dmx9 2.09). A compile storm (262,144 new blocks) exposed dmx10's cost: 318–324 ms
against dmx9's 268–270, from re-protecting protected pages. dmx11 skips pages it protected since
their last invalidation: 248–259 ms. dmx11 passed every suite: unit 59, selftest 23 (idle 97 MiB,
1123 → 104 MiB in 320 ms), daemon 57, MCP 33, x86 53 (node 270 ms, python loop 200 ms), Docker
69, sandbox 44, images 24 and Java 100 (median 2.08 s). Details, hashes and excluded runs:
[measurements](measurements/2026-10-27-fex-code-patching.json).

### Data disk idle trim (2026-10-27)

One Mac's `data.img` held 5.9 GB on the host while the guest used 260 MB; `fstrim` gave back
5.4 GB. Reproduced: 2 GB deleted with online discard off left the host file at 2059 MB, one
FITRIM returned it to 11 MB. The idle sweep now trims the disk: 10 ms after boot on a 64 GB disk,
0 ms when nothing was freed since, 0.24 s right after deleting 3 GB, 40 ms in a fresh daemon.
daemontest's new `disk_idle_trim` (256 MB freed without discard) fails on the v0.3.5 guest
(266 → 266 MB) and passes with the new agent (266 → 10 MB), 58/58. Selftest unchanged: idle
97 MiB, 1123 → 102–103 MiB in 217–322 ms (v0.3.5: 97, 1123 → 104 in 320 ms). Unit 59/59.

### Earlier measurements

| Date | What | Result |
|---|---|---|
| 2026-10-23 | Boot to init report | 725 ms (10 vCPU, 8 GB ceiling) |
| 2026-10-23 | Guest memory used after boot | 64 MB |
| 2026-10-23 | Host footprint of the VM process (VZ) | 170 MB at 2 GB ceiling, 354 MB at 8 GB |
| 2026-10-23 | Static aarch64 musl agent (hello world, opt-level s, LTO, stripped) | 330 KB; builds in 3 s with rust-lld |
| 2026-10-23 | Agent built with vsock, exec, stats (libc, serde, serde_json) | 545 KB binary; 448 KB RSS idle, 1 thread |
| 2026-10-23 | Boot to agent `hello` (host clock, 10 vCPU) | 335 to 520 ms at 2 GB and 8 GB ceilings |
| 2026-10-23 | Clean shutdown via agent `shutdown` until `guestDidStop` | 15 ms |
| 2026-10-23 | Guest clock at boot vs host | 0.25 to 0.3 s behind; `time_sync` corrects it |
| 2026-10-23 | Guest used (total - free - buffers - cached + shmem, after drop_caches) | 72 to 86 MB. `total - MemAvailable` reads ~175 MB at 8 GB because MemAvailable subtracts the watermark reserve, so it is not used. |
| 2026-10-23 | Selftest `host.footprint_mb` (after drop_caches, 10 vCPU) | 171 MB at 2G, 274 MB at 4G, 356 MB at 8G; guest used 64 to 79 MB. Matches `footprint <pid>`. Baseline grows ~31 MB per GB of ceiling. |
| 2026-10-23 | Finding the VM process | `proc_name` truncates to 32 bytes, shorter than `com.apple.Virtualization.VirtualMachine`; match on `proc_pidpath`. Other VMs (other apps, stale dmx runs) share the name, so match on responsible pid. |
| 2026-10-23 | Guest "reserved" at boot (dmesg `Memory:`) | 89 MB at 2G, 271 MB at 8G: +182 MB, same as the host footprint's +184 MB. At 8G: memmap 128 MB, SWIOTLB 64 MB, kernel image ~35 MB. |
| 2026-10-23 | `swiotlb=noforce` (default now) | 8G: 356 → 291 MB. 2G 165, 4G 208, 8G 291 MB. Selftest passes. Remaining slope ~21 MB/GB, mostly memmap. |
| 2026-10-23 | `init_on_alloc=0`, `rodata=on` | No change at idle (355 MB, 293 MB). Not adopted. |
| 2026-10-23 | Virtio features VZ offers | Balloon: MUST_TELL_HOST and DEFLATE_ON_OOM only; no free page reporting, no stats queue. No device offers ACCESS_PLATFORM. Returning memory needs the balloon. |
| 2026-10-23 | Boot time vs host load | 240 to 640 ms for the same build; host load average was 17 during the slow runs. Compare boot times only on a quiet host. |
| 2026-10-23 | 16K page kernel (6.18.58-dmx), selftest `host.footprint_mb` | 2G 137 MB (was 165), 4G 150 MB (was 208), 8G 181 MB (was 291). Guest used 81 to 100 MB (was 64 to 79): 16K pages cost some memory. All selftest checks pass; agent up in 315 to 350 ms. |
| 2026-10-23 | Guest reserved with 16K pages | 59 MB at 2G, 96 MB at 8G: ~6 MB/GB, of which memmap is 4 MB/GB. |
| 2026-10-23 | Guest memory at idle, 16K, 8G | MemTotal - MemFree = 98 MB: slab 22 MB, shmem (initramfs) 12 MB, vmalloc 5.6 MB, kernel stacks 1.9 MB, percpu 1.9 MB, page tables 0.9 MB; ~54 MB in no counter. |
| 2026-10-23 | Kernel build in a dmx VM (8G, 10 vCPU, tmpfs) | 8460 s compile, Image + 887 modules, with host load average 40 to 170 from other work. VM footprint peaked at 4.8 GB and was all returned when the VM exited. 42 MB output tar. |
| 2026-10-23 | Kernel config pitfalls | The 16K default VA size is 52 bits (needs LPA2, trips a fixmap static_assert); keep 48. `MODULE_SIG_KEY` is still used via IMA_APPRAISE_MODSIG, so the build needs the `openssl` CLI. apk needs `--force-non-repository` for offline local packages. |
| 2026-10-23 | Balloon on VZ (macOS 26.6.1, 16K and 4K guests, 8G) | Guest touched 1 GB and freed it: footprint 179 → 1205 MB. Target set to used + 256 MB: guest inflated 7.5 GB in ~1 s, footprint stayed 1205 MB for 40 s and after deflating. `footprint` shows guest RAM as dirty, 0 reclaimable. Resident fell (1234 → 854 MB) only because macOS compressed pages. Same with the stock 4K kernel. Matches [ArcBox](https://arcbox.dev/blog/macos-vm-memory-ratchet), [msl #37](https://github.com/onexay/msl/issues/37), [nagstaku/macos-container-vm-memory](https://github.com/nagstaku/macos-container-vm-memory). |
| 2026-10-23 | Balloon and `init_on_alloc=1` (Alpine default) | Inflating zeroes each page it takes: footprint jumped 1205 → 7826 MB and stayed there. Never inflate with init_on_alloc on, whatever the VMM. |
| 2026-10-23 | Save/restore on VZ (8G) | Save after 1 GB of random data was freed: 1088 MB file in 3.3 s (zero pages are skipped: 63 MB with a zero fill). Restore into a new VM process: 3.5 s, footprint 8301 MB, so the whole ceiling is backed. Restore needs the same `machineIdentifier` and a fixed MAC address (otherwise "invalid argument"). Not a reclaim path. |
| 2026-10-23 | Own VMM (HVF), idle footprint of the dmx process, guest RAM included | 2G 126 MB, 8G 171 MB (VZ: 137 and 181 MB, not counting dmx itself). Shell prompt 0.18 to 0.57 s after start, 10 vCPUs. |
| 2026-10-23 | Measuring an HVF VM | `footprint <pid>` leaves out guest pages dirtied through `hv_vm_map` (it showed 58 MB while the guest held 1 GB); `ri_phys_footprint` from `proc_pid_rusage` counts them and matches the drop in host free memory. Read the kernel and initramfs with `.alwaysMapped`: copies held in malloc cost 27 MB. |
| 2026-10-23 | Hypervisor.framework GIC and MPIDR | The redistributor region is 32 MB (sized for the framework's maximum vCPUs), 128 KB per vCPU, handed out in vCPU creation order. MPIDR_EL1 starts at 0 on every vCPU; set it (Aff0 = index) or the kernel finds no redistributor. Linux traps OSLAR_EL1/OSDLR_EL1 at boot; ignoring them is fine. |
| 2026-10-23 | Selftest on the own VMM (8G, 10 vCPU) | All checks pass. Agent up in 299 to 321 ms (VZ: 252 to 350 ms), shutdown 1 to 5 ms (VZ: 11 to 15), dmx process footprint 172 to 173 MB including guest RAM (VZ service process alone: 181). |
| 2026-10-23 | vsock throughput on the own VMM | 500 MB guest → host in ~2.7 s after boot (~180 MB/s, one stream, 256 KB window, socketpair buffers 1 MB). 50 MB both ways round trip intact. |
| 2026-10-23 | Stock Alpine 4K kernel on the own VMM | Boots and passes the selftest (footprint 287 MB at 8G, the 4K memmap), so `make kernel` bootstraps without VZ. |
| 2026-10-23 | Free page reporting on the own VMM (8G) | 1 GB of random data in tmpfs, then `rm`: footprint 1197 to 1199 MB → 205 to 253 MB in 0.5 to 2 s, 8 to 9 reports. 2G: 1131 → 155 MB in 2 s. Stock 4K kernel: 1310 → 290 MB in 3.5 s, 27 reports (2 MB blocks). A second fill is counted again (1152 MB footprint, 1204 MB resident: ~50 MB of re-dirtied reusable pages go uncounted). |
| 2026-10-23 | Release safety | A 512 MB file kept its md5 across five 1 GB fill/free/report cycles; no kernel warnings. `page_reporting_order` is -1 (pageblock order: 32 MB blocks with 16K pages). |
| 2026-10-23 | Where the 8G idle footprint goes (173 MB, before the changes below) | `mincore` over guest RAM: 144.5 MB resident guest pages. By kpageflags: reserved 79 MB (kernel 29, memmap 32, dentry+inode hash 12, rest 6), slab 21, pages with no flags 31 (freed initrd and init memory parked on per-CPU lists, hash tables allocated after boot), shmem 12, free buddy pages 0. dmx's own regions 5 MB (`footprint` tool). ~24 MB more is charged to the process but is neither. |
| 2026-10-23 | The ~24 MB nobody owns | `task_info(TASK_VM_INFO)`: all of `phys_footprint` is `internal`; nothing compressed, reusable or tagged. Constant across ceilings (2G, 8G) and vCPU counts (1, 2, 10), absent before the first vCPU runs, appears within 50 ms of boot. Likely Hypervisor.framework state charged to the process; unexplained. |
| 2026-10-23 | Per-CPU free page lists (pcp) | 2200 to 2900 pages (35 to 45 MB) on pcp lists after boot at 8G, 10 vCPUs; `high_min` 1055 and `high_max` 2428 pages per CPU. Free page reporting sees only the buddy lists, and idle CPUs never run the vmstat work that would drain them. `vm.percpu_pagelist_high_fraction=100000` caps them at 60 pages. |
| 2026-10-23 | Kernel arg experiments, 8G, three runs each | Baseline 172 to 174 MB. `kfence.sample_interval=0`: 171 to 172 (not adopted). `page_reporting_order` 9/7/5 alone: no change at idle. `dhash_entries=131072 ihash_entries=65536 thash_entries=16384`: 155 to 160. With twice those: 161 to 162. Plus pcp cap: 158 to 160, residue after the 1 GB test 176 to 192 (was 196 to 272). Plus order 5: residue 162 to 164 MB, back in 0.3 to 0.5 s (order 7: 168 to 262). |
| 2026-10-23 | Initramfs without apk, OpenSSL, CA bundle, zlib | 5.6 → 2.5 MB compressed, shmem 12 → 5 MB. |
| 2026-10-23 | Selftest with all of the above (16K kernel, 10 vCPU) | 8G 144 to 145 MB, 4G 125, 2G 114 (were 172, 150, 126). Agent up in 220 to 270 ms (was ~300). 1 GB fill then free: back to idle + 4 to 5 MB in 1.0 to 1.3 s at 8G, ~2 s at 2G and 4G. The selftest `reclaim` check now requires idle + 32 MB (was 128). Stock 4K bootstrap guest: 273 MB (was 287), apk still present. |
| 2026-10-23 | Streaming guest stdout through the agent | `dmx boot -- sh -c 'head -c 100000000 /dev/zero; sleep 8'`: footprint peaks at 349 MB and stays at 235 MB after the stream (idle 174): 44 MB MALLOC_SMALL and 10 MB MALLOC_LARGE dirty in the `footprint` tool. |
| 2026-10-23 | Streaming through vsock, before and after `ByteQueue` and pull-based exec output | Guest stdout 100 MB: peak 349 → 151 MB; 500 MB: 637 → 157 MB, ~130 MB/s with a kernel build running beside it. Host stdin 500 MB into `md5sum`: peak 151 MB, 2.5 s, checksum matches. `malloc_history` pinned the growth on `Data.append` in `VirtioVsock.receiveFromGuest` (2 buffers, 119 MB). |
| 2026-10-23 | Transparent huge pages with 16K pages (32 MB each), 8G | A 1 GB anonymous mapping with one byte touched per 32 MB: `always` (Alpine's default) RssAnon 1048640 kB, `madvise` 576 kB. One byte per 1 MB: 1 GB vs 16 MB. `transparent_hugepage=madvise` is now a default kernel arg; idle footprint unchanged (146 MB with a kernel build running beside it). |
| 2026-10-24 | Per-vCPU cost and slab order, 8G | Footprint by vCPU count: 1: 125, 2: 129, 4: 133, 10: 146 to 148 MB. `slub_max_order=0`: 10 vCPUs 139 to 142; `=1`: 141 to 142, 1 vCPU unchanged (125). Shrinking slabs and `cpu_partial=0` at runtime: no gain. Adopted order 1 (order 0 would put one kmalloc-16k object per slab). 2G 109 MB (was 114). |
| 2026-10-24 | Trimmed kernel config (6.18.58-dmx), 10 vCPU | Compile 1130 s with host load ~25 (was 8460 s). Image 22.4 → 17.4 MB, initramfs 2.5 → 1.6 MB (6 modules left). dmesg: kernel code 13.3 → 11.4 MB, bss 9.3 MB → 463 KB (NR_CPUS), reserved 82 → 59 MB. Slab 11 MB, shmem 3.6 MB. Selftest 8G 120 to 121 MB (was 141), 2G 87 (was 109); agent up in 140 to 180 ms; after the 1 GB test 122 to 124 MB in 0.2 to 0.3 s. |
| 2026-10-24 | vCPU offline at idle (trimmed kernel, 8G) | 1 vCPU booted: 104 MB; 10 vCPUs: 118 to 121 MB; 9 of 10 taken offline: 116 to 119 MB. Bringing one back online crashed the guest ("kernel stack overflow"): CPU_ON reused the old EL1 state, so the CPU entered the kernel with the MMU on. Now the vCPU's EL1 registers as created are restored on every CPU_ON. |
| 2026-10-24 | Selftest hangs under host load ~40 | 1 of 5 runs hung forever before any change today. Cause found in code: the virtio-mmio ack path lowered the interrupt line after releasing the lock, so a buffer used in between could leave the line low with work pending. Lowered under the lock now. Also a timed-out selftest never returned: stopping the VM did not close vsock streams, so agent reads blocked; they get EOF now. After both: 29 of 30 runs pass (the other hit the 30 s selftest timeout while host load was 40 to 76); 12 of 12 with an 80 s timeout. |
| 2026-10-24 | The "~24 MB nobody owns" was a measuring error | A 112-byte test guest that writes one word per 16K page with the MMU off: touching 0 MB gives a footprint of 3 MB, 100 MB → 103 to 104, 1000 MB → 1003 to 1004, with 1 or 10 vCPUs. `mincore` reported 0 MB for all of it. So Hypervisor.framework plus dmx cost ~3 MB, stage-2 tables under 1 MB per GB touched, and `mincore` misses guest pages: the 24 MB were guest pages. Guest accounting has to come from inside the guest (reserved + MemTotal - MemFree ≈ footprint - 4 MB). |
| 2026-10-24 | Reserved memory by caller (`memblock=debug`, trimmed kernel, 8G) | memmap 32 MB, kernel image 17.3, linear map page tables 4.0 (258 tables of 16 KB: RAM mapped page by page), hash tables 1.5, percpu first chunk 1.3. `rodata=on` is the same as full on 6.18; `rodata=noalias` maps the linear map in 32 MB blocks: 3 tables, footprint 119-120 → 114-117 MB. |
| 2026-10-24 | Guest MemTotal - MemFree at idle (48 MB) | per-CPU free lists 11.3 MB (722 pages over 20 lists: DMA and Normal zone per vCPU), slab 10, vmalloc ~5 (3 MB of it the atomic DMA pools), shmem 3.6, kernel stacks 2, page tables 1.8, percpu 1.8, the rest driver buffers. `coherent_pool=64K` (pools of 1 MB per zone otherwise): 112 to 113 MB. |
| 2026-10-24 | Kernel without the lockdown LSM | `MODULE_SIG` off; modprobe no longer taints the kernel. Compiled in 7423 s at host load 30 to 76. Selftest with `rodata=noalias coherent_pool=64K`: 112 MB at 8G (3 runs), back to 113 to 118 MB after the 1 GB test. |
| 2026-10-24 | Kernel without ZONE_DMA/ZONE_DMA32 (one Normal zone) | Compiled in 933 s at host load ~10 to 25. Per-CPU free lists 20 → 10, but they hold the same in total (776 pages, 12 MB): each list's high mark grows with its zone. Selftest 8G 111 to 112 MB (was 112), 2G 87; after the 1 GB test 113 MB in 0.3 s. Kept: nothing in dmx needs memory below 4 GB. |
| 2026-10-24 | Back to `rodata=full` (maintainer's choice) | Selftest 8G 115 to 116 MB (was 111 to 112 with `rodata=noalias`), after the 1 GB test 116 to 118 MB in 0.3 s; agent up in 140 to 170 ms. |
| 2026-10-24 | Daemon (8G, 10 vCPU, standalone and launchd) | Cold `dmx exec -- uname -r` with no daemon running: 0.22 to 0.29 s end to end (spawn or launchd start, boot, exec); warm exec 14 ms; VM up in 140 to 240 ms, stopped through the agent in 6 to 13 ms. Daemon footprint: VM running and idle 114 to 116 MB (same as the selftest), VM stopped 4 MB. 8 concurrent cold `dmx exec`: one daemon, the other 7 exit on the lock. |
| 2026-10-24 | Streams through the daemon relay | 500 MB guest stdout into `wc -c`: 2.1 s (~240 MB/s); 300 MB stdin into `md5sum`: 0.95 s, checksum matches. Footprint after both 123 to 127 MB (idle 116), guest used unchanged: the same +11 MB of guest pages as streaming through `dmx boot --` (see the vsock rows); the daemon's own malloc 5.5 MB. |
| 2026-10-24 | launchd socket activation | With `ThrottleInterval` 1 and the daemon lingering 10 s, relaunch on the next connection is immediate (`dmx status` 33 ms including the start). `launch_activate_socket` is missing from Swift's Darwin module; it is looked up with `dlsym`. |
| 2026-10-24 | Signals in the guest | `/proc/<pid>/status` SigIgn 0x6 for every exec'd process: `/init` starts the agent in `( ... ) &`, and POSIX shells start background jobs with SIGINT and SIGQUIT ignored, which survives exec. Ctrl-C reached the pty but killed nothing. |
| 2026-10-24 | Idle footprint with the memory controller | 112 to 116 MB over 8 boots (113 to 115 before); selftest 115 to 116 MB. |
| 2026-10-24 | Idle trim of 1.5 GB clean page cache | Before: stayed at 1653 MB until idle stop. Now trimmed 33 s after the last exec; reclaim 10 ms; footprint 1653 → 134 MB within 3 s. Under warning: 512 MB trimmed in 2.0 to 2.2 s, idle trim 7.5 to 8.2 s after the exec. |
| 2026-10-24 | Simulated critical, guest holding 1 GB tmpfs + 512 MB cache | Footprint 1639 → 1147 MB in 1 s, then 1010 MB; 525 MB of tmpfs into zram (lz4 1.3x on copied binaries). Balloon took 6.9 GB in under 2 s and gave it back in under 2 s at normal, footprint unchanged by either. 1.5 GB more into tmpfs under the cap: no OOM kill, the balloon target followed use. |
| 2026-10-24 | Balloon and `init_on_alloc` on dmx's VMM | Inflating 7.8 GB with init_on_alloc on: ~1.5 s CPU, ~2 s wall, peak +2 MB, nothing lasting (each 1 MB batch is released as it arrives); off: ~0.3 s CPU. The VZ rule "never inflate with init_on_alloc" does not apply here. |
| 2026-10-24 | zram swap at idle | 2 GB disksize costs 3.7 MB of guest memory (table and swap maps), +1 to 3 MB footprint: turned on on demand. |
| 2026-10-24 | Footprint under real host pressure | At critical one reading was 217 MB while the guest held 1.6 GB: macOS swapped guest pages out and `ri_phys_footprint` drops them. Compare footprints only at normal or simulated pressure. |
| 2026-10-24 | vmnet without root (macOS 26.6.1, ad-hoc signed) | `vmnet_start_interface` shared and host mode: VMNET_FAILURE (1001); macOS 26 `vmnet_network_create`: 1002; adding `com.apple.vm.networking` to an ad-hoc signature: killed at launch. |
| 2026-10-24 | Guest network (user space NAT), load 7 to 20 | Idle selftest 115 to 118 MB (114 to 117 before). 500 MB host → guest over HTTP 0.25 to 0.5 s (1 to 2 GB/s; 16 s before publishing each frame's rx buffers at once, the guest dropped partial frames). 500 MB guest → host 0.9 to 1.4 s. 394 MB from the Alpine CDN: 32.1 s in the guest, 32.07 s with curl on the host. DNS through exec 70 to 100 ms; ping gateway 0.2 to 0.3 ms. Footprint +15 to 17 MB after traffic, then flat: freed guest blocks under 512 KB that reporting skips; dmx's own heap 2.8 MB after 1 GB. |
| 2026-10-24 | Port forwarding, load 8 to 17 | Guest → host 500 MB at 1.0 to 1.1 GB/s; host → guest into busybox `nc` 252 MiB/s; 4 parallel 250 MB 1.18 GB/s. 1000 GETs at 100 concurrent in 0.39 s; 500 slow requests at once all OK. A connection with the VM stopped boots it: 0.22 to 0.36 s until the guest answers. Footprint 116 → 150 to 152 MB after 500 MB each way (guest pages); +76 MB after a burst of 500 connections: freed guest blocks of 32 to 256 KB, under the 512 KB reporting order. |
| 2026-10-24 | Exec data loss with a slow reader | `dmx exec -- head -c 8000000 /dev/zero` into a slow reader lost 205,900 bytes and exited 0: the agent sent `exit` while an output pump was still blocked on the host. 0 of 20 after the fix. "Connection closed before the process exited" in 1 of 5 to 10 daemontest cold-start rounds: the relay shut both sockets when the client's last stdin write failed, discarding the guest's output. 0 of 960 after. |
| 2026-10-24 | Device interrupts waited out the 1 ms WFI cap | `VCPU.wake()` was never called, so a vCPU in WFI noticed a device interrupt only at the cap. Raising a line now wakes the vCPU it is routed to: over virtio-fs `find` 1.69 → 0.28 s, reading 9,200 files 75 → 10 s. The selftest's 1 GB reclaim now returns in ~0.4 s. |
| 2026-10-24 | virtio-fs throughput, load 7 to 18 | 1 GB write with fsync 0.81 to 0.91 GB/s (host ~1 GB/s without fsync); read 1.4 to 1.5 GB/s (host 2.3 warm); O_DIRECT read 3.1 GB/s. 9,200 kernel source files (106 MB), share / guest tmpfs / host: untar 20 to 23 / 0.6 / 10 s; find 0.32 / 0.03 / 0.07; ls -lR 0.33 / 0.03 / 0.16; read all 5.8 / 0.5 / 0.36; rm -rf 4.1 / 0.07 / 1.4. Server time 20 to 70 µs per request; the rest is round trips. |
| 2026-10-24 | virtio-fs memory (before the mapping fix) | Idle with a share 113 to 121 MB (116 to 121 without, noise). dmx's heap ~11 MB after repeated traffic. Reading 1 GB through the guest page cache cost 2 GB of footprint, all returned when the guest dropped its cache; writes showed the same. Resolved by dropping dmx's duplicate mappings (the later "Pages counted twice" measurement). |
| 2026-10-24 | Data disk (virtio-blk), load 6 to 25 | Initramfs 1.63 → 2.02 MB (mke2fs, deleted after mount; shmem unchanged). Idle footprint ~115 MB, unchanged within ~1 MB (118 without `no_prefetch_block_bitmaps`). Write 2 GB 1.1 to 1.2 GB/s, read 2.1 to 2.2 GB/s. Through the host cache: 323 MB/s write and +2 GB footprint (host cache charged to dmx), hence `F_NOCACHE`. 2 GB deleted: host allocation 1.9 GB → 11 to 22 MB in 0.08 to 0.17 s. Online discard costs 1.28 vs 0.48 s per GB deleted; without it nothing comes back until fstrim. 4K write + fsync 2.8 to 6.6 ms with barrier flush, 9.8 to 16.7 ms with `F_FULLFSYNC`. SIGKILL mid-write ×3: journal replayed, e2fsck clean. First boot formats in 0.3 to 0.9 s. |
| 2026-10-24 | Selftest under host load ~29 (several agents' VMs) | Agent up after 5 to 11 s instead of ~0.2 s; the 30 s and even 60 s selftest timeouts are hit, `--timeout 180` passes. Compare timings only on a quiet host. |
| 2026-10-24 | Fragmented free memory and the idle sweep, load 25 to 85 | Before: 500 forwarded connections 119 → 163 MB (free blocks of order 0 to 4 hold ~33 MB, slab +7 MB); untar/rm of 9,200 files in tmpfs 122 → 151 MB; 500 MB wget 117 → 136 MB. `page_reporting_order` is writable at runtime (0644): writing 0 gave 163 → 128 MB in ~10 s, then shrinking slabs 133 → 115 MB. With the sweep: connections 161 → 112 MB, untar/rm 150 → 113 MB, wget 134 → 125 MB (idle 107 to 112). A sweep takes 40 to 1050 ms wall, under 0.1 s daemon CPU. Idle daemon CPU per 60 s: 0.05 to 0.06 s (0.06 to 0.07 before). Order 0 always on showed no cost while busy, but the host was too loaded to be sure; not adopted. |
| 2026-10-24 | Guest soft lockup at host load 80 to 86 | Once, right after an untar/rm workload: `soft lockup - CPU#N stuck for 140s` in ksoftirqd/rcu_preempt on 6 vCPUs, daemon at ~40 % CPU. Not reproduced in 24 stress rounds. Suspected vCPU starvation on an overloaded host rather than the sweep; open. |
| 2026-10-24 | daemontest at host load 40 to 61 | The 500 MB stdout check took over 60 s (6 MB/s; 90 to 240 MB/s on a quieter host) for old and new builds alike. Test timeouts are now 300 s and a timeout fails its check instead of the script. |
| 2026-10-24 | x86_64 through qemu-x86_64, load 25 to 90 | Initramfs 2.03 → 3.09 MB. Idle +~2 MB (115 to 117 → 117 to 119), guest used unchanged; first-boot unpack leaves +4 to 8 MB of freed pages. x86 process RSS with THP madvise / never: `sleep` 38 / 5.4 MB, python3 43 to 47 / 15.7 MB, node 23.5 MB; x86 `true` 201 → 49 ms. Rough speed (loaded host): `true` 22 to 62 ms vs 1 to 6 native, sha256 1.8 to 4.5x native. Static, dynamic (chroot), python3 (ssl, sqlite, threads), node 24 (JIT, wasm) work. |
| 2026-10-24 | x86 programs on 16K guest pages | x86 code sees 4096-byte pages. Works: brk, MAP_PRIVATE at 4K offsets (copied, not shared), MAP_SHARED at 4K offsets without MAP_FIXED. EINVAL on a 4K page inside a 16K page: msync (Python `mmap.flush()`), mincore, MADV_DONTNEED (page not zeroed), MAP_FIXED|MAP_SHARED misaligned to 16K. Not enforced: mprotect and munmap of a single 4K page (guard pages fail silently). Likely victims: stack guards, LMDB-style msync databases, the JVM's 4K polling page (untested). |
| 2026-10-24 | binfmt `C` flag | As `nobody`, a setuid-root x86 binary with `QEMU_LOG_FILENAME=/root/x` creates a root-owned file: qemu honours `QEMU_*` while privileged. Docker Desktop's `CF` has the same exposure; kept to match it. |
| 2026-10-24 | Pages counted twice | Standalone test: 512 MB touched by host and guest = 1026 MB footprint whichever side goes first; a second mapping in one process without a VM (`mach_vm_remap` alias) does the same; the VM object held 512 MB. Dropping either mapping halves it. Fix: 1 GB virtio-fs read +2046 → +1024 MB; selftest idle 115 to 117 → 97 to 99 MB (the host's copies of kernel and initramfs had counted twice); idle footprint now equals the guest's own count (reserved + used). ~30 remaps per GB, 0.3 to 3 ms each. Side effect: a page only a device filled and the guest never touched is uncounted until touched (small with init_on_alloc on). |
| 2026-10-24 | Reusable pages re-dirtied by the guest (before MADV_ZERO) | After `MADV_FREE_REUSABLE` and a full guest rewrite, footprint stayed 2 MB with 512 MB dirty, counted only once macOS paged them out. Real VM: a 500 MB refill came in ~50 MB short. Resolved with `MADV_ZERO`; see "Reused pages after free page reporting" below for the final fix and the fault-driven alternative. |
| 2026-10-24 | Docker (stock CLI 29.9.1, Compose 5.6.0), load 16 to 50 | Idle without Docker 99 MB (with the double-count fix). dockerd + containerd idle: guest +52 MB (RSS 37 + 25); footprint 305 MB right after start, 210 MB after the idle trim and sweep (guest used 91, cache 45). One `busybox sleep` container: guest +10 to 12 MB. First Docker use (unpack + start) 10 to 35 s; dockerd start on a later boot 1.5 to 4.7 s. hello-world with pull 6.6 to 27 s, warm 2.0 to 3.2 s, cold from a stopped VM 7.5 s; pull alpine 5.3 to 8.9 s; small build 3 to 24 s; compose up 2 to 21 s. Bind mount write with fsync 30 MB/s in a container. |
| 2026-10-24 | Interrupted first-boot format | The daemon gave up on a boot after 30 s; on a loaded Mac that cut `mke2fs` short, and since `/init` formatted only an all-zero first MB, the disk was never formatted again. Now it formats a disk without an ext4 superblock (mke2fs writes it last) and the daemon waits 120 s; checked with a disk whose first MB is random. |
| 2026-10-24 | dmx's Docker tools, load 15 to 20 | Download 112 MB in 10 to 11 s, 137 MB on disk (docker 41, buildx 62, compose 29, credential helper 2.3); resumes with HTTP ranges; re-checking all present 0.17 to 0.3 s. BuildKit build (FROM alpine, RUN, COPY) 1.2 to 2.0 s, `--no-cache` 0.5 to 1.1 s; multi-stage with a cache mount 3.3 to 3.8 s; `compose build` 0.8 to 1.6 s. |
| 2026-10-24 | Guest download | Release guest archive 61.7 MB; download, check and unpack from a local server 0.3 to 0.6 s. Hashing with `FileHandle.read` left ~130 MB in the daemon (autoreleased chunks, no pool drains); one 1 MB buffer now. Daemon after a download: 10 MB with the VM stopped (4 MB otherwise), until it exits idle. |
| 2026-10-24 | Sandboxes, load 10 to 28 | First create on a new data disk (boot, dockerd, pull) 6.2 to 6.9 s; create with the image present 0.21 to 0.53 s; exec `true` 35 to 52 ms; checkpoint 0.17 to 0.27 s (1.0 s with 3 MB changed, +3.8 MB per 4 MB written); rollback 0.25 to 0.36 s; fork 0.19 to 0.69 s; remove 0.09 to 0.14 s; a 10 s TTL removes it after 10.3 to 10.5 s with the client gone. Guest memory per idle sandbox 7 to 8 MB. Allowlist sandboxes still resolve any name (Docker's resolver runs outside the sandbox). |
| 2026-10-24 | virtio-mem, load 8 to 50 | Idle footprint by ceiling, all memory at boot → virtio-mem: 2G 79 → 80, 4G 88 → 80, 8G 107 → 79, 16G 145 → 83 MB; guest reserved 32/41/59/95 → 27.5 MB. Idle: 1 GB boot + 256 MB plugged. Burst of 4 × 512 MB into tmpfs in 0.5 to 0.7 s: no OOM, lowest MemAvailable 425 MB, 1.9 GB plugged 60 ms after the request (~32 ms/GB); back to 1.25 GB present 30 s after deleting, footprint 79 to 90 MB. 10 × 200 MB: a fixed 1 GB headroom gave 7 OOM kills (plugging needs memory for its memmap and CPU from a guest busy reclaiming, ~700 ms); the rate-based step none. Idle CPU 0.12 % of a core (0.08 % before). Coordinator's run after merging: selftest 81 MB, daemontest 83, x86test 81, dockertest idle without Docker 67, dockerd idle 274. |
| 2026-10-24 | Docker gaps, load 5 to 14 | qemu moved into docker.img: initramfs 3.10 → 2.06 MB; idle without Docker 92 to 94 vs 91 to 95 MB (no measurable difference). UDP: first reply 0.14 to 0.19 s after `docker run -d`; 2000 round trips at 190 to 300 µs; 200 new peers at once all answered. Restart policy: the container answers 1.0 to 1.2 s after `dmx start` returns, dockerd up in 170 to 190 ms. Proxy integrity: 50 MB through `docker run -i` and `docker exec -i`, checksums match. |
| 2026-10-24 | Reused pages after free page reporting | `MADV_FREE_REUSABLE` pages the guest writes again stay uncounted until macOS reclaims them. Release now uses `MADV_ZERO` (after `hv_vm_unmap`; with stage 2 mapped it only zeroes in place), falling back to REUSABLE: 1 GB tmpfs refills 12 of 12 counted (1125 to 1128 MB) vs 5 of 12 up to 220 MB short; standalone 512 MB rewrite 514 MB vs 2 MB. Refill 0.26 to 0.44 s per GB (0.23 to 0.33), release of 512 MB 13 to 25 ms (7 to 16). A fault-driven alternative (`MADV_FREE_REUSE` on stage-2 abort) worked but cost 4 to 14 µs per exit. |
| 2026-10-24 | Memory left after network traffic | Linux sizes mergeable rx buffers by the average frame: after bulk traffic each takes a 32 KB fragment, 256 posted = 8 MB with no meminfo counter. Receive ring 256 → 64: after 3 × 500 MB +5 to 6 MB footprint instead of +11 to 12; host → guest median 1.3 → 1.7 GB/s. |
| 2026-10-24 | macOS loses the EOF wakeup of a blocking read on a socketpair | A thread blocked in `read()` on one end of a Unix socketpair can sleep forever after the other end writes and then `shutdown(SHUT_WR)`, though a non-blocking peek returns 0 at once (C repro: hangs within 2,000 to 80,000 rounds on macOS 26.6.1; `poll()` first: 4 million rounds, no hang; `close()` instead of shutdown never hung). vsock streams are such socketpairs, and the docker.sock proxy made blocking reads common: sandboxtest failed 2 of 3 runs (stuck inspections held starts, a stuck listing froze the container count). Every blocking socket read now waits in `poll()` first (`readSocket`): 6,000 hammer cycles (~25,000 connections) without a hang, sandboxtest 5 of 5 and 3 of 3 after merging. Coordinator re-ran the C repro: blocking read hung after ~51,600 and ~56,300 rounds (data + shutdown) and ~4,600 (shutdown only); poll first, 2,000,000 rounds clean. Reported to Apple as FB25307646 (2026-10-24, with the repro). |
| 2026-10-24 | `dmx mcp` (stdio MCP), load 5 to 6 | `make mcptest` 5.3 to 6.3 s, 30 of 30 checks. Cold `dmx_exec uname -a` with no daemon 215 to 376 ms end to end; warm 0 to 2 ms. 200 MB of stdout capped to 8 KiB in 0.65 to 1.41 s; `dmx mcp` RSS 8 to 9 MB, 10 MB at peak. A 2 s timeout returns in 2.01 to 2.13 s with the guest processes gone. `tools/list` is 4.6 KB (3.8 KB without `outputSchema`). |
| 2026-10-24 | Truncated exec output after a boot | `dmx stop`, an exec, then 200 MB of stdout: 5 to 6 of 40 runs ended with "daemon closed the connection mid-frame" (load 9 to 15); logging the shutdown path hid it. The guest sometimes sends RST right after its SHUTDOWN, and the host dropped the connection with up to 200 KB from the guest still unwritten to the full host socket. Now an RST on an open stream delivers what the guest sent, then closes: 0 of 50. Found by the `dmx mcp` tests. |
| 2026-10-24 | Pressure unplug and status, host load ~5, 8G ceiling, 10 vCPU | Selftest before/after: idle 80/81 MB, 1 GB freed returned in 2115/1065 ms (single runs, not a timing claim). Same separate 2 GB tmpfs fill/free scenario: before, MemTotal stayed 5096 MB with a 4778 MB balloon and 94 MB host footprint at 2 s of simulated critical; after, MemTotal fell from 6376 to 1000 MB, hotplug 5376 → 0 MB, balloon 698 MB, footprint 76 MB at 2 s (88/67 MB at 20 s). Initial hotplug sizes differ because growth-rate lookahead follows each run; idle was 76 MB in both. Daemontest separately removed 4480 MB of hotplug RAM in 0.9 s, allocated 1536 MB of incompressible tmpfs under critical without OOM, restored warning/normal headroom, and passed the 1G no-hotplug balloon fallback. 40/40 daemon checks; 32 unit tests, including rejecting late pressure callbacks after VM teardown. Pressure was simulated, not real macOS memory exhaustion. |
| 2026-10-24 | Regression suites after pressure/status changes | Selftest 21/21, daemon 40/40, MCP 30/30, Docker 57/57, sandbox 41/41, x86 13/13, unit tests 32/32. Docker settled footprints: 65 MB unused, 273 MB dockerd idle, 305 MB one container. The x86 suite still observes the known 4K msync, guard-page and MADV_DONTNEED failures as expected probe results; passing it does not close the popular-image compatibility matrix. |
| 2026-10-24 | Final lifecycle verification | After guarding queued pressure/stat callbacks at VM teardown, `make build && make guest && make selftest` and `make daemontest` passed again: idle 81 MB in both, 1 GB returned in 2198 ms, 2944 MB hotplug removed in 1.2 s, critical footprint 88 MB. Growth-rate lookahead varies the transient hotplug size between runs. |
| 2026-10-25 | Image matrix and 4K default | Nine digest-pinned images × arm64/amd64. Previous 16K: 15/18; current 4K: 17/18 (all 9 native images). Python's libpython mapping and Java's partial msync now work. Redis amd64 still fails with default QEMU layout; its full BGSAVE/AOF/restart workload passes with QEMU_GUEST_BASE=0x800000000000, recorded separately. Pin hashes, guest hashes and raw results are in compatibility.md and docs/measurements. No default failures are skipped. |
| 2026-10-25 | Reporting budget, matched 2-CPU/4G profiles | Three runs each: 16K idle 64–66 MB / 1 GB return 411–2156 ms; 4K with upstream 1/16 budget 77–78 MB / 8289–9998 ms; 4K with a whole bounded free-list pass 78 MB / 317–2114 ms. The source retains its 2 s scheduling delay but no longer spreads the initial list over sixteen passes. Current kernel 6.18.58-dmx-4k built in 737 s (compile 719); artifact sha256 afd14657b5ec43272dc2fdb9919cda7956bfd602645e09be1ef1864604cbc9e4. Recipe/source-patch notices now accompany release assets. |
| 2026-10-25 | 2 GB container return, including 4K memmap | Data reporting alone left the default 10-CPU/8G profile 78.86 MB above baseline after 10.08 s: normal unplug still waited 30 s. Normal surplus now waits 5 s and gets stats at least once per second during that countdown; already-pending unplug does not restart it. Same profile: held 2425.77 MB → 236.60 MB vs pre-workload 300.60 MB in 6.14 s. 2-CPU/4G profile: held 2368.69 → 328.78 MB vs 272.08 MB, within the +64 MB goal in 1.50 s. Host pressure was normal (1) throughout. Daemontest independently returned RAM and footprint in 7.0 s at normal, unplugged after critical in 0.8 s. This is local acceptance evidence, not a cross-engine benchmark. |
| 2026-10-25 | Final 4K validation | Selftest 21/21 (default 8G, 10 CPU idle 89–90 MB); daemon 41/41 including the new normal-unplug deadline; Docker 57/57; MCP 30/30; sandbox 41/41; x86 13/13 with all ten 4K syscall probes true; unit tests 33/33. Daemon and Docker repeated after the 5 s policy change. Final image run has no module-verification, BUG or soft-lockup messages. The default image matrix remains 17/18 until Redis's QEMU layout is fixed. |
| 2026-10-25 | amd64 Redis and QEMU's guest address layout | QEMU 11.0.3 gives a 64-bit guest any host address (`guest_addr_max = ~0` without `-R`); with a taken hint the 48-bit guest kernel searches top-down from just below 2^48, so x86_64 code got `0x0000ffff...`, above its 47-bit user space, and jemalloc's sign-extended pointers faulted. dmx's qemu-x86_64 (2^47 guest base): Redis amd64 passes in 3.6 s; default matrix 18/18, no kernel problems ([report](measurements/2026-10-25-images-guest-base.json)). Before switching, all nine amd64 images passed with the base set via `QEMU_GUEST_BASE`. x86test 16/16: probe addresses below 2^47 (upstream layout control: above); python3 with jemalloc preloaded exits 139 under the upstream layout and passes with dmx's; mimalloc passes both. `make qemu` 23–27 s (compile 8–10 s), two builds same sha256, 3.85 MB (Alpine's 3.78 MB). |
| 2026-10-25 | qemu-x86_64 before/after, x86test twice each, load ~2–6 | Alpine → dmx build: x86 `sleep` RSS 5 → 5 MB; `true` 2–4 ms both; python3 start 126 → 120–123 ms; node 403–420 → 396–400 ms; 100 MB sha256 x86 1040–1050 → 1020 ms; footprint after x86 work 216–221 → 215–223 MB, after cleanup 122–123 → 117–121 MB. No regression ([raw](measurements/2026-10-25-qemu-guest-base.json)). |
| 2026-10-25 | Gates after the QEMU change, load 4–6 | Selftest 21/21 (8G/10 CPU idle 92 MB, 1 GiB back in 634 ms), daemon 41/41, Docker 57/57, MCP 30/30, sandbox 41/41, x86 16/16, unit tests 33/33. Benchmark (native arm64, so qemu is not on its path): 2 CPU/4G idle 180–292 MB over three runs (recorded 193; the 292 MB run is the outlier), 2 GiB returned to baseline +64 MB in 1.6–6.5 s; 10 CPU/8G back below its baseline in 6.6 s. |
| 2026-10-25 | Engine comparison, 2 CPUs/4 GiB, three alternating rounds, load 2.4–6.4 | Median idle: dmx 180, OrbStack 528, Colima 1097, Docker Desktop 1176 MB. Holding 2 GiB: 2373 / 2621 / 3172 / 3373 MB. 10 s after freeing: 332 / 618 / 3180 / 3362 MB; dmx back in 5.9 s, OrbStack 4.2 s; Docker Desktop fell to 365 MB only when Resource Saver stopped its VM (2–5 min), Colima still 3394 MB at 6 min. Warm `docker run` 118 / 123 / 73 / 99 ms; SHA-256 of 256 MiB 954 / 1469 / 912 / 1739 ms ([raw](measurements/2026-10-25-engine-comparison.json)). Engines installed temporarily and removed. |
| 2026-10-25 | Warm `docker run` profile, 2 CPUs/4 GiB, load 3–8 | Create 35–38 ms, start 48–54, exit to `wait` reply ~16; proxy/vsock round trips ~0.3 ms; WFI cap 100 µs or 20 ms: no change. ~80 guest flushes per run + rm (containerd meta.db 24 fdatasyncs, dockerd local-kv.db 14, snapshotter metadata.db 12, ~11 files). Host flush: `F_BARRIERFSYNC` ~0.35 ms, `fsync` 15 µs, `F_FULLFSYNC` 3.7 ms; guest fsync of 4 KB 2.1 ms vs 0.46 ms with flushes skipped. Medians, three alternating rounds: barrier 122–137 ms, early answer + barrier 115–130, plain fsync 75–78, no flush 69. Barrier kept ([benchmark.md](benchmark.md#warm-docker-run-profile-2026-10-25)). |
| 2026-10-25 | dockerd in its own cgroup | `--memory 256m` now sets `memory.swap.max` 256 MB (was `max`, with the "no swap limit support" warning); `docker info` SwapLimit true. Warm `docker run` at load ~17, dockerd/containerd moved between cgroups live, three rounds: 200–218 vs 210–231 ms in the root (no cost). Idle after a container and 45 s: 144–154 MB vs 145 before (single runs). dockertest 58/58 (dockerd idle 289 MB, one container 266), daemontest 41/41, sandboxtest 41/41, selftest ok (92 MB). |
| 2026-10-25 | User daemon.json | Labels and an insecure registry from `$DOCKER_CONFIG/daemon.json` show in `docker info`; its `hosts` is ignored; a truncated file fails `docker version` with the path and hint. dockertest 60/60 at load ~12 (idle without Docker 75 MB, dockerd idle 270, one container 252), sandboxtest 41/41, selftest 22/22 checks ok, unit tests 34/34. |
| 2026-10-25 | The Mac's proxy and certificates for dockerd | dockertest 63/63 at load ~4.5: a CONNECT proxy on the Mac's loopback named in daemon.json carried `registry-1.docker.io:443` and `auth.docker.io:443`; a registry stub with a self-signed CA on the Mac failed with `x509: certificate signed by unknown authority`, then answered `not found` (TLS accepted) after the CA went into `DMX_HOME/ca-certificates.pem` and `dmx stop`. Changing the Mac's system proxy needs admin rights and changes the whole Mac's network, so `HostProxy.parse` is unit-tested instead (36 unit tests). Footprints: idle without Docker 75 MB, dockerd idle 275, one container 404 (other runs today 252–460; noisy at this step). |
| 2026-10-25 | Guest kernel oops (once) | dockertest, ~31 s after boot (idle sweep time): `Unable to handle kernel NULL pointer dereference` in `sysfs_kf_seq_show+0x50` from `dmx-agent` reading a sysfs file (`kobj->ktype->sysfs_ops` NULL). The agent stopped answering and `dmx status` waited 120 s. Not reproduced by 20,000 reads of `page_reporting_order`. `dmx status` now gives up on guest memory after 2 s. Resolved 2026-10-26: guest memory corrupted by direct I/O while the Mac swapped (see "cause and fix"). |
| 2026-10-25 | Developer ID signing and notarization | New "Developer ID Application" certificate (G2, until 2027-11-24) from a CSR made on this Mac, in a signing keychain. Signed with hardened runtime + timestamp; `notarytool` accepted in 29 s. Gatekeeper: `spctl` said "Unnotarized" for the first minute, then "valid but not an app" (normal for a tool); a quarantined copy then asked "downloaded from the Internet … Open?" instead of refusing. Hardened-runtime binary: selftest ok (88 MB), daemontest 41/41. |
| 2026-10-25 | Download mirrors | `release_url` set to a local server: `dmx guest fetch` took `/v0.1.0/dmx-guest-0.1.0.tar.gz` from it; `tools_url` lists and installs from `<url>/<upstream name>` (unit test with an unreachable upstream, 37 unit tests); a non-http URL is refused with `bad_config_value`. Selftest ok. |
| 2026-10-25 | 0.2.0 release checks, load 2.6–3.4 | Unit 37/37, selftest ok, daemon 41/41, MCP 30/30, x86 16/16, Docker 63/63 (idle without Docker 75 MB, dockerd idle 283, one container 257; warm hello-world 195 ms), sandbox 41/41. Oops reproduction: 25 rounds of boot, first Docker use and the idle sweep at load 2.3–27, no oops, `dmx status` always answered. Release directory: guest 61.7 MB, binary tarball 1.7 MB (signed, notarized), sources 467 MiB. |
| 2026-10-25 | Stuck agent | Control calls time out after 60 s (`agent_timeout`) and the connection is shut down and replaced. With the agent paused 75 s by SIGSTOP from inside the guest: `dmx status` answered in at most 2.1 s, the daemon logged the reconnect, and exec and guest stats worked once the agent ran again. Now a daemontest check (42/42). Selftest ok, MCP 30/30, Docker 63/63, sandbox 41/41, unit 37/37 at load 1.3–3. |
| 2026-10-25 | Boot-time e2fsck | Initramfs 2.06 → 2.19 MB (e2fsck and its config, deleted after mount with mke2fs). Selftest before/after, three runs each: footprint 87–89 / 89–90 MB, boot 231–248 / 227–247 ms (load ~1.3). An error recorded with `trigger_fs_error` forced a check at the next boot that cleared it; a superblock with a bad checksum made `e2fsck -p` give up (exit 8) and `e2fsck -fy` repaired it from a backup in a 1.07 s boot, files intact. Without `broken_system_clock` every boot would force a full check: the guest clock reads 1970 until the host sets it. daemontest 44/44. |
| 2026-10-25 | Growing the data disk | 2G → 64G with a file on it: grown at boot, file kept, `df` 64,367 MB, host allocation 8 MB, boot + first exec 190 ms (120 without growth). Growing in a thread let the first command still see the old size, so the agent grows before it listens. daemontest 46/46 (64G → 80G; 16G afterwards leaves 80G). Selftest 88–90 MB, boot 231–250 ms. |
| 2026-10-25 | Guest DNS through macOS's resolver | The Mac's own `cothis-mac.local` (multicast DNS only) resolves in the guest to its LAN address and 192.168.127.254 (its loopback, translated); `www.github.com` returns the CNAME and the address; glibc (debian:13-slim `getent`) and musl containers resolve both. A name that does not exist: empty NOERROR (`getent` exit 2). 20 lookups in one exec: 1.7 ms each for github.com, 2.2 ms for a two-CNAME chain (cached by mDNSResponder). daemontest 48/48, Docker 63/63, sandbox 41/41, MCP 30/30, unit 38/38, selftest 89 MB. A VPN's per-domain resolver could not be created without admin rights; mDNS names exercise the same path (answers only mDNSResponder has). |
| 2026-10-25 | Sockets, xattrs and stored ownership on shares | Host costs (C, APFS): fstatat 1.0 µs; `listxattr` 1.6 µs; `getxattr` ~8 µs whether the attribute exists or not; open + `fsetxattr` + close 50 µs. So the owner is looked for with `listxattr` first (lookup in the server 1.8 → 3.6 µs, 2.3 µs once cached by ctime) and stored only when it differs from the default. A first version mapped the host group separately, so in `/tmp` (group wheel) tar's chown to 0:0 stored an xattr on every file: untar 3.1 → 4.0 s, `find` 0.06 → 0.19 s. With the host user's files always 0:0 and the cache: 9,200 files in a share, old / new, load 4: untar 2.5–4.1 / 2.5–3.7 s, `find` 0.07–0.08 / 0.06–0.08, `ls -lR` 0.09–0.10 / 0.08–0.09, read all 0.9–1.4 / 0.8–1.4, rm 0.7–1.5 / 0.7–1.0; cold (caches dropped) `find` 0.05–0.12 / 0.07–0.10. Answering GETXATTR made the guest ask for `security.capability` before every write (2 extra round trips per file); `HANDLE_KILLPRIV_V2` removes them (untar 3.5 → 3.0 s). postgres:17-alpine with its data directory in a share: before, `initdb: could not access directory: Permission denied`; after, starts and serves queries. Selftest 89 MB, daemontest 48/48 (one earlier run had 3 network timeouts that did not recur), dockertest 65/65 (2 new), unit 42/42. |
| 2026-10-25 | The Mac's SSH agent in containers | A non-root container user (`-u 1000`) lists the keys of an agent the daemon's `SSH_AUTH_SOCK` names; with no `SSH_AUTH_SOCK` and `launchctl getenv` empty (a shell outside the login session), the socket of macOS's `com.openssh.ssh-agent` job answers ("The agent has no identities"). Old / new guest, same host binary, three rounds after one exec: host 82/82, 79/79, 84/84 MB, guest used 37/36, 33/34, 39/44 MB (noise); selftest 86–93 MB. dockertest 66/66 (new `ssh_agent`), daemontest 48/48. |
| 2026-10-25 | CNAME answers without the address | daemontest's `dns_cname_chain` failed once: `www.github.com` came back with its CNAME and no address, for A and AAAA alike. After a CNAME, HostDNS waited only 1.5 s for the record it leads to, so a slow uncached target was answered with the chain alone. On a working network mDNSResponder sends the target's record, or that it has none, at once (A, AAAA and NXDOMAIN all 0.00 s in the guest), so the grace bought nothing: a CNAME now waits up to the query's 5 s timeout. Also: dockertest's `one_container` footprint read 478–530 MB with the new bind and SSH checks running just before it; measured before them again it is 270 MB (0.2.0: 257). |
| 2026-10-25 | 0.2.1 release checks, load 1.2–3.3 | Unit 42/42, selftest ok (86 MB), daemon 48/48 (one run before the CNAME fix failed `dns_cname_chain`; after it 48/48), MCP 30/30, x86 16/16, Docker 66/66 (idle without Docker 79 MB, dockerd idle 285, one container 270; warm hello-world 180 ms), sandbox 41/41. Release directory: guest 61.8 MB, binary tarball 1.8 MB (signed, notarized), sources 467 MiB (21 packages). |
| 2026-10-25 | IPv6 in the guest network, load 5–6.5 | On this Mac (no IPv6 default route, a Tailscale ULA only): ping fd64:646d:7800::1 0.12 ms, ::254 0.15 ms, the Mac's Tailscale address 0.35 ms; 64 MB over HTTP from the Mac's ::1 at 250–528 MB/s (IPv4 the same run 434–540); UDP echo and AAAA lookups over the gateway's IPv6 address; google.com's AAAA left out (no route). Neighbor entries for ::1 and ::254 REACHABLE. Containers: on a `--ipv6` network a container reaches the Mac's ::1 through dockerd's NAT66 (`ip6tables` on by default now), `getent ahosts host.docker.internal` lists IPv4 first; default-bridge containers unchanged. The first UDP replies were dropped by the guest (Udp6InCsumErrors): IPv6 forbids a zero UDP checksum, so dmx now computes it for UDP over IPv6. Memory: selftest 88–92 MB (86–93 before); dockerd idle 267/266 MB with `ip6tables` on, 267/266 with it off, guest used 79–85 vs 82–84 MB: no cost. Unit 42/42, daemon 50/50 (one earlier run failed with its output lost; three runs after it passed), MCP 30/30, x86 16/16, Docker 67/67, sandbox 41/41. |
| 2026-10-25 | ICMP errors to the guest, load 6–10 | A TCP connect to 2001:4860:4860::8888 (no IPv6 route on this Mac) and to 240.0.0.1 fails in the guest at once with "Host is unreachable" (before: "Connection refused"); a closed port on the Mac's 127.0.0.1 and ::1 over connected UDP raises ConnectionRefusedError in 0.0 s in a python:3-alpine container on an IPv6 network (through Docker's NAT and NAT66), instead of the 3 s timeout. TCP to a closed port is still refused by reset. Unit 42/42, selftest 87 MB, daemon 52/52 (new `icmp_errors`, `tcp_unreachable`), MCP 30/30, x86 16/16, Docker 67/67 (idle without Docker 78 MB, dockerd idle 214, one container 284), sandbox 41/41. |
| 2026-10-25 | IPv6 port forwarding | `dmx port add 18780:80` answers on ::1 (daemontest `portfwd_ipv6_loopback`); `-p 20081:80` and `-p 127.0.0.1:20082:80` answer on [::1] (`published_ipv6`); a published UDP port echoes over ::1 (`udp_ipv6_loopback`). Port forward throughput 289 MB/s guest to host, 338 MB/s host to guest (load ~8). Docker 69/69, daemon 52/53: `fsck_repaired` failed, see the next row. |
| 2026-10-25 | Guest kernel stack overflow, reproduced | The boot that runs `e2fsck -fy` after a corrupted superblock (daemontest `fsck_repaired`) hung: "Insufficient stack space to handle exception", `kworker/6:1` (`mm_percpu_wq`), pc `el1h_64_sync`, lr `__switch_to+0xe0`, sp at the bottom of the task stack while the frame pointer is at its top: a synchronous exception taken over and over in a context switch until the stack ran out. A loop of corrupt-and-boot (throwaway `DMX_HOME`, shares off) hit it on the second boot. Likely the unexplained daemontest failure earlier the same day. Not caused by the network work (no network code runs there). Resolved: see "cause and fix" below. |
| 2026-10-26 | Guest memory corruption under host memory pressure: cause and fix | The kernel stack overflow and the other oopses (NULL `list_head`s in `anon_vma_clone`, `free_pgtables`, `page_vma_mapped_walk`, a zero PTE under a vmalloc'd stack, two CPUs overflowing at once) were guest memory read back as zeros. They came only while the Mac swapped: 0 of 44 fsck boots under busy loops, an 8 GB compressible hog or heavy disk writes; 10 of 10 with an 11 GB incompressible hog (14 % free, 10 GB swap), files on the data disk lost too. Ruled out one by one under pressure: free page reporting and balloon releases (still 4 of 8 with them and the mapping remap off), the `HostMappings` remap, virtio-mem (5 of 10 at `memory=1G`), MMIO misrouting (no unhandled accesses logged). Turning off `F_NOCACHE` on the data disk: 0 of 18 against 18 of 28 with it. Fix: a bounce buffer in virtio-blk: 0 of 36 under pressure. 1 GB in the guest with direct I/O, clean main against the fix (load 4–12): writes 2.0–2.5 → 2.1 GB/s, 1 MB reads 0.91–1.0 → 1.8 GB/s, 4K reads 70–86 → 91–95 MB/s. virtio-fs O_DIRECT reads now come from the Mac's cache: 6.2–6.4 GB/s (3.1 before), writes 2.1 GB/s. A false lead on the way: reads past the used part of the disk differed from zeros, but those were ext4's bitmaps and backup superblocks, not corruption. Checks after the fix: unit 42/42, selftest 91 MB, daemon 53/53, MCP 30/30, x86 16/16, Docker 69/69 (dockerd idle 288 MB, one container 287, warm hello-world 159–176 ms), sandbox 41/41, `make pressuretest` passes (the old build fails it: 3 of 12 rounds). |
| 2026-10-23 | Console on a tty | stdin shares a file description with stdout, which the serial attachment makes non-blocking; the stdin reader must handle EAGAIN |
| 2026-10-26 | 0.2.2 release checks, load 1.2–2.0 | Unit 42/42, selftest ok (91 MB), daemon 53/53, MCP 30/30, x86 16/16, Docker 69/69 (idle without Docker 79 MB, dockerd idle 293, one container 267), sandbox 41/41. daemon's `portfwd_footprint_after_streams_mb` read 1671 MB: the memory checks' 1.5 GB was still coming back (766 → 119 MB within 2 s when sampled); the test now waits for it, 123 → 127 MB across 400 MB of port forward streams. Release directory: guest 61.8 MB, binary tarball 1.8 MB (signed, notarized), sources 467 MiB (21 packages). |
| 2026-10-26 | 0.2.2 as a user gets it | `make pressuretest` with the release binary: 12 of 12 rounds intact (12 GB hog, 34 % free, 3.4 GB swap used). From a local server: guest download and selftest (94 MB), install.sh, `spctl` accepts it as Notarized Developer ID. From GitHub: `curl … install.sh \| sh` installs 0.2.2, the first boot downloads the v0.2.2 guest, selftest ok (97 MB). 13 assets. Release notes gained a "Changes since 0.2.1" section (SHA256SUMS updated for NOTES.md). |
| 2026-10-26 | Engine comparison on a quiet Mac (load 1.0–1.6), 2 CPUs/4 GiB, three rounds | Median idle: dmx 198, OrbStack 530, Colima 1093, Docker Desktop 1053 MB. Holding 2 GiB: 2380 / 2614 / 3132 / 3225 MB. After freeing: 342 / 546 / 3138 / 3223 MB; dmx back in 1.9 s, OrbStack 5.4 s, the VZ engines not within 10 s. Warm `docker run` 101 / 95 / 52 / 67 ms; SHA-256 of 256 MiB 853 / 1261 / 806 / 818 ms. Idle CPU 1.4 / 0.6 / 0.6 / 0.4 % of one core. dmx v0.2.1 against v0.2.2 alternating, three each: idle 182–297 vs 187–284 MB, CPU 1.4–1.6 vs 1.3–1.9 %, so neither the idle CPU nor the occasional ~100 MB higher idle is new in 0.2.2 ([raw](measurements/2026-10-26-engine-comparison.json)). Engines installed temporarily and removed. |
| 2026-10-26 | What a dmx VM does at idle, 2 CPUs, dockerd up | Process CPU 1.0–1.5 % of one core with dockerd, 0.23 % without. In the guest (`/proc/*/task/*/schedstat`, 30 s): 110 ms of CPU over both vCPUs, dockerd and containerd ~60 ms; timer interrupts 40/s, IPIs 11/s. The vCPUs never leave `hv_vcpu_run` for WFI or the vtimer on macOS 26.6 with the in-kernel GIC (0 such exits counted; Hypervisor.framework waits in the kernel), so the 1 ms WFI cap is never reached: caps of 1, 10 and 100 ms gave the same CPU. MMIO exits ~50/s (data disk, balloon stats, vsock). `HostMappings` remaps 0.3/s, 0.6–6 ms per 10 s; turning them off changed nothing measurable. The cost was the idle trim repeating: 124 MB at the first trim, then 33–51 MB every 5–20 s, which dockerd and containerd read back (35 MB of disk reads in 30 s). |
| 2026-10-26 | Idle trim once per idle spell | Alternating with 0.2.2, four rounds, CPU from 35 to 65 s after `docker info`: 1.05–1.23 % → 0.77–0.83 %, trims in that window 4 → 1, footprint 181–205 → 193–199 MB. `benchmark.py`, three runs: idle CPU 0.57 % (0.55–0.72; 1.4 % before), idle 195–200 MB, `docker run` 95–106 ms, 2 GiB held 2391 MB, 353 MB after freeing it (342 before) in 2.0–5.4 s. Unit 42/42, selftest 90 MB, daemon 53/53 (`memory_idle_trim_s` 10.1), Docker 69/69 ([raw](measurements/2026-10-26-idle-cpu.json)). |
| 2026-10-26 | FEX-Emu first try (FEX-2610, glibc build in an Ubuntu container, software TSO), best of 3 | Same x86 Alpine root, ms, QEMU → FEX: busybox sha256 of 100 MB 1027 → 496, gzip -1 100 MB 6617 → 1576, python3 start 114 → 74, python3 loop 4446 → 680, node start 385 → 658, node JIT loop ~3400 → ~3900. With TSO emulation off (the ceiling hardware TSO can reach): sha256 403, python loop 410. RSS: `sleep` 8.7 vs 5.8 MB, python 21 vs 23 MB. |
| 2026-10-26 | Hardware TSO in a Hypervisor.framework guest (M4, macOS 26.6.1) | The guest sees MIDR implementer 0x61 (Apple). With Asahi's four TSO patches the kernel detects "TSO memory model (Apple)" and `PR_SET_MEM_MODEL` works with no VMM change. Message-passing litmus (2 threads): 18–52 reorderings per run in the default model, 0 in TSO, five runs each ([raw](measurements/2026-10-26-hardware-tso.json)). Each guest ACTLR_EL1 access traps (~0.7 µs): the patches as written read and write it on every context switch, pipe round trip 950 → 3850 ns. Writing it only when the next thread's value differs: 994–1019 vs 1001–1027 ns without the patches at the same load; TSO↔TSO 1125 ns, TSO↔plain alternating 2670 ns. |
| 2026-10-26 | FEX as a static musl binary | glibc-only assumptions found by running it: a rwlock re-locked to check ownership (glibc returns EDEADLK, musl waits forever: every x86 program hung), `PTHREAD_STACK_MIN` 2 KB before FEX's stack pivot and a second `pthread_detach` of an exiting thread (both crashed threaded programs), the `getdents64` prototype (compile error). FEXServer cannot run in containers (no binary there, its abstract socket is per network namespace); dmx runs FEX without it. FEX needs `/proc`: without it (a bare chroot) it cannot reserve the address space above 2^47, x86 programs get `0xffff...` addresses and `ldd` fails; containers always have `/proc`. `make fex` 62–70 s (compile 65 s alone; 184 s with a kernel build beside it), 5.7 MB, two builds same sha256. |
| 2026-10-26 | x86test with both emulators, load 2–6 | 36/36. FEX / QEMU: 100 MB sha256 390–400 / 1000–1010 ms (native 310: 1.3× / 3.0–3.3×), python loop 190–193 / 1663–1696 ms, python3 start 66–70 / 110–116 ms, node start 650–660 / 366–373 ms, `true` 3 / 2–3 ms, x86 `sleep` RSS 5 / 5 MB, idle 96–99 / 92–97 MB, footprint after the x86 work 275–292 / 227–231 MB, after cleanup 115–138 / 126–127 MB. FEX's hardware TSO check: `PR_GET_MEM_MODEL` 1 in an x86 process ([raw](measurements/2026-10-26-x86test-fex-qemu.json)). |
| 2026-10-26 | Image matrix amd64, FEX and QEMU | 9/9 with each; workload FEX / QEMU: python 0.40 / 1.06 s, postgres 2.84 / 5.17 s, Temurin 2.65 / 3.91 s, node 1.05 / 0.97 s, the rest within 0.05 s. arm64 9/9 on the TSO kernel; no kernel problems ([compatibility.md](compatibility.md#amd64-through-fex-emu-2026-10-26)). |
| 2026-10-26 | Unpacking the x86 emulators at boot | selftest boots a fresh data disk, so it pays the unpack each time: idle 78 MB without docker.img, 88–91 with qemu alone, 105 with both emulators unpacked (dropping the page cache afterwards changed nothing: freed pages, not cache), 94–97 unpacking only FEX. The daemon's data disk keeps the unpacked copy, so this happens once per version. docker.img 53.3 → 54.3 MB (x86 tar 2.1 MB xz). |
| 2026-10-26 | Gates with FEX, the TSO kernel and the ACTLR fix | Unit tests pass, selftest 94 MB, daemon 53/53 (`dns_host_resolver` now compares with the Mac's own answer: on a LAN macOS answers its `.local` name with the LAN address, not loopback), x86 36/36, Docker 69/69, MCP 30/30, sandbox 41/41, image matrix 18/18. Kernel alone 315 s (3110 s with a FEX build in the daemon VM at the same time). |
| 2026-10-26 | FEX and setuid x86 programs (WORKORDER B1) | Confirmed, then fixed. binfmt's `C` flag runs FEX with the x86 file's credentials, and FEX read the caller's configuration for such an exec: as `nobody`, `FEX_OUTPUTLOG` made a setuid-root x86 program create a root-owned file at a path the caller chose, and a `FEX_APP_CONFIG` file the caller owned was parsed. The configuration also chooses the rootfs x86 libraries load from, so this was worse than QEMU's accepted `QEMU_LOG_FILENAME`. dmx's FEX now checks `AT_SECURE`: it drops every `FEX_*` variable from the environment and keeps only the built-in defaults and the system-wide config (no `$HOME/.fex-emu`, `FEX_APP_CONFIG`, Steam layers). x86test gained `fex.setuid_ignores_caller_config` and a control that shows the same program without setuid still writes the log: 38/38, selftest 96 MB, idle 100 MB (FEX), footprint after the x86 work 273 MB. FEX is `fex-2610-dmx2`. |
| 2026-10-26 | FEX without `/proc` (WORKORDER B2) | Fixed. FEX reserves [2^47, 2^48) from the gaps it reads in `/proc/self/maps`; without them upstream reserves nothing, and x86 programs got host addresses above 2^47 (`0xffff...`), which jemalloc and mimalloc abort on. dmx's patch probes for the gaps with `MAP_FIXED_NOREPLACE`, halving only the chunks that come back EEXIST, and keeps a 64 MB readable-writable window below the stack so it can still grow; if even that fails it writes a message and exits instead of running with the wrong layout. In a chroot with `/proc` unmounted: `user_space_47bit=True` and all 11 page checks pass, jemalloc and mimalloc pass, x86 `sleep` 6.3 MB RSS over 61 mappings. The probe costs 31 ms per x86 process (x86 `true` 3 → 34 ms), so it stays the fallback; containers always have `/proc`. x86test gained `pages_4k_without_proc` for both emulators: 40/40, selftest 95 MB. FEX is `fex-2610-dmx3`. |
| 2026-10-26 | Hardware TSO across CPU hotplug (WORKORDER B3) | Holds, in both directions. A native message-passing litmus (`measurements/tso-litmus.c`, built static with Alpine clang in a dmx VM; writer and reader pinned to cpu8 and cpu9): default model 2.39M reorderings per 4M iterations, TSO 0. After taking both vCPUs offline and online, eight TSO runs: 0 each. A plain run on the same freshly onlined vCPUs still reorders (1.5M, 1.7M), so the kernel does not leave TSO on either. A TSO litmus of 60M iterations while its two vCPUs were offlined and onlined six times under it: 0 reorderings, all vCPUs back online. The VMM's `ACTLR_EL1` reset on CPU_ON and the kernel's cached value agree, because a CPU going down always switches to its idle task first ([raw](measurements/2026-10-26-tso-hotplug.json)). |
| 2026-10-26 | pressuretest on the FEX and TSO guest (WORKORDER B3) | 12 of 12 rounds intact (12 GB incompressible hog, 32 % free, half the cores busy, e2fsck boots). The new kernel's context switch path and the VMM's CPU_ON reset did not disturb the bounce-buffered virtio-blk. |
| 2026-10-26 | Release dry run, 0.3.0-rc (WORKORDER B3) | Found a bug: `source_bundle`'s FEX loop shadowed its `path` parameter, so `make release` had failed with `AttributeError` since FEX landed (`ed5bd64`); nothing after the guest archive was written. Fixed, then packaged with `--ad-hoc`: guest 62.9 MB, binary 1.8 MB, sources 496 MB (21 packages, was 467 MB), 52 packages listed, 15 license texts and every id in THIRD_PARTY.md's table has one (0BSD and BSL-1.0 are new, from rpmalloc and range-v3 in FEX). The source bundle carries `fex/` (FEX plus its seven submodules, dmx's patch, the build script) and `linux/asahi-tso/` (four patches). NOTES.md still has no change summary; 0.3.0 needs it written by hand. Output deleted, nothing tagged, the version and guest pin restored. |
| 2026-10-26 | Node's slow start under FEX (WORKORDER R1) | The cost was multiblock compilation of 5000-instruction superblocks out of code that runs once, not the JIT, SMC tracking, TSO or threads (`--jitless` 616, `FEX_SMCCHECKS=0` 636, `FEX_TSOENABLED=0` 646, `UV_THREADPOOL_SIZE=1` 650 ms, all unchanged). `FEX_MULTIBLOCK=0` gives 199 ms but costs CPython 2.8× (1M-iteration loop 193 → 540 ms), so multiblock stays on and the block cap `MaxInst` becomes 150 instead of 5000 (build-time default in `build-fex.py`). Alternating A/B under load: node start 666–763 → 260–295 ms, node's JIT loop 3938–4342 → 3583–3814 ms, python start, python loop, imports and a 100 MB sha256 unchanged. x86test 40/40 with node start 260 ms against QEMU's 386; amd64 image matrix 9/9 (node 1.05 → 0.76 s, Temurin 2.65 → 2.08 s, postgres and python unchanged). Footprint after the x86 work fell with it: 275–302 → 240 MB (QEMU 225), which is most of R2 ([raw](measurements/2026-10-26-maxinst.json)). selftest 95 MB, dockertest 69/69. FEX is `fex-2610-dmx4`. |
| 2026-10-26 | FEX's extra guest memory (WORKORDER R2) | Explained and mostly gone with R1. The bulk was the code caches of 5000-instruction superblocks: x86test's footprint after the x86 work 275–302 → 240 MB (QEMU 225). Per process FEX is now the cheaper of the two: an x86 python holding 100 MB has RSS 117.8 MB over 69 mappings against QEMU's 126.2 MB over 43. What is left is timing, not memory: after a mix of x86 work, cleanup and `drop_caches`, FEX reads 180 MB and QEMU 176, and once the idle sweep has run both sit at 80 and 79 MB. |
| 2026-10-26 | TSO switch cost on a real workload (WORKORDER R3) | 0.78 µs per memory-model change, and only when x86 and native threads share a vCPU. An x86 `dd` piping 80 MB to a native `cat`, one vCPU, 38,000 context switches: 68–69 ms with hardware TSO against 38–39 ms with `FEX_TSOENABLED=0`, which is (69−39) ms / 38.3k = 0.78 µs each; two x86 processes (no model change) 45–46 ms; native to native 29–30 ms. With all ten vCPUs online the switches drop to 6,500 and the TSO and non-TSO runs are the same (33–34 ms). Accepted in Decisions rather than fixed, since the fix would slow native code ([raw](measurements/2026-10-26-tso-switch-and-unpack.json)). |
| 2026-10-26 | First boot's unpack and the idle footprint (WORKORDER R4) | The freed pages come back at the first idle sweep: fresh-disk boot 98–99 MB, then 85–87 MB five seconds later and flat after that. Two fixes were tried and measured away: `compact_memory` in /init right after the unpack changed nothing (selftest 96–100 MB; the pages are not in the buddy allocator's lists yet), and compaction in the idle sweep (plus a 4 MB touch to wake free page reporting, 4 ms in the guest) gained 2 MB on a fresh boot and nothing after heavy x86 work, so neither was kept. A manual compaction a minute after boot still finds 2–4 MB, which is the ceiling here. Accepted in Decisions. |
| 2026-10-26 | The idle footprint that read ~100 MB high (WORKORDER O1) | Explained: it is where the reading falls in dmx's idle cycle, not lost memory. With dockerd up the footprint stays at ~260 MB until the idle trim and sweep fire 30 s after the last activity (5 s tick, the host has it ~2 s later), drops to 185–205 MB, then creeps to 210–225 MB as dockerd and containerd read files back. One run sampled every 8 s: 259.5 MB at 8, 16, 24 and 32 s, 189 MB at 40 s, with guest used 65–66 MB the whole time. Twelve runs with the old fixed 35 s settle: 203 MB once (its longer image pull pushed the reading past the trim) and 265–276 MB the rest. `benchmark.py` now samples 35, 50, 65, 80 and 95 s and reports `idle_at_35s`, `idle_min` and `idle`: three runs gave floors 191/194/204 MB, steady 226/216/224 MB, idle CPU 0.44–0.53 %. Guest compaction from the idle sweep was tried again here (it looks like an 80 MB win in the pre-trim state) and dropped: A/B with the same build gave floor 191–204 and steady 216–225 MB with it against 184–186 and 213–214 without ([raw](measurements/2026-10-26-idle-readings.json)). README and benchmark.md quote the 35 s definition, so the steady state is ~20 MB above the published 198 MB: a rerun of the four-engine comparison is the maintainer's call. |
| 2026-10-26 | Cephes' exact terms (WORKORDER I2) | FEX links ten of Stephen L. Moshier's Cephes files for x87 long double maths (`sinll`, `tanll`, `atanll`, `exp2ll`, `log2ll`, `floorll`, `polevll`, `constll`, `mtherr` and FEX's `Impl.cpp`; the symbols are in dmx's binary), releases 2.0 to 2.3, Copyright 1984–1995 Stephen L. Moshier. Netlib's terms are "What you see here may be used freely but it comes with no support or guarantee"; the author gave written permission to license it as BSD ("BSD license is fine, modification is OK"), and FEX's `External/cephes/LICENSE` quotes that e-mail in full. THIRD_PARTY.md now says all of this instead of "BSD licensed". |
| 2026-10-26 | 32-bit x86 under FEX (WORKORDER I1) | Blocked on FEX, not on dmx. The binfmt entry works (`FEX-x86`, ELFCLASS32 and `EM_386` with the same mask as the 64-bit entry, registered for FEX only), but every 32-bit program dies with `E NoExec instruction in entry block: FFFFF000` and SIGSEGV: FEX starts at the page its 32-bit allocator marks as taken, so the program's ELF was never mapped. Same for Alpine's static PIE busybox (ET_DYN, entry 0x1b44f) and for the dynamically linked busybox of the x86 minirootfs in a chroot with `/proc`; unchanged by `FEX_MAXINST=5000`, `FEX_MULTIBLOCK=0`, `FEX_SMCCHECKS=0`/`2`, `FEX_TSOENABLED=0` and `FEX_ROOTFS`. The code was reverted; the pinned and signature-checked 32-bit inputs and the next debugging step are in WORKORDER I1. |
| 2026-10-26 | 32-bit x86 images work (WORKORDER I1, fixed) | The crash was FEX's fallback vsyscall page: with no VDSO thunk (dmx builds none) FEX writes `int 0x80` into a page of its own and leaves it read-only, so the first syscall a 32-bit program makes through `AT_SYSINFO` hit a page FEX tracks as non-executable — `NoExec instruction in entry block: FFFFF000`, which is that page's address, not a failed mapping. dmx's patch maps it read-execute and tells FEX's VMA tracking (`AddVirtualPage`). `/init` registers `FEX-x86` (ELFCLASS32, `EM_386`) when the emulator is FEX; with QEMU the entry stays out, since `qemu-x86_64` cannot run those programs. x86test 44/44, including a pinned 32-bit Alpine root (static busybox, the dynamic one through `ld-musl-i386.so.1`, i386 `sleep` 5 MB RSS, `true` 3 ms). Image matrix 24/24 with all three platforms on a quiet Mac: the six images that publish 386 pass, Redis's jemalloc and PostgreSQL included ([raw](measurements/2026-10-26-images-all-platforms.json)). `test-images.py` gained optional platforms and `--pin-optional`, so adding one does not move the pins already measured. FEX's `uname -m` says `x86_64` even for a 32-bit process (QEMU's i386 says `i686`); written down in compatibility.md. FEX is `fex-2610-dmx5`. |
| 2026-10-26 | 0.3.0 release and its verification | Signed and notarized, published as [v0.3.0](https://github.com/cothis/dmx/releases/tag/v0.3.0) with 14 assets (binary 1.8 MB, guest 62.9 MB, sources 496 MB, 21 packages). Gates before it: unit 42/42, selftest 97 MB, daemon 53/53, MCP 30/30, x86 44/44, Docker 69/69, sandbox 41/41, pressure 12/12, image matrix 24/24. `make release` ran twice with `pin_changed` false on the second, so the tag builds the binary that was published. NOTES.md gained a hand-written "Changes since 0.2.2" section and SHA256SUMS was recomputed for it. From a local server: guest download, boot and selftest ok (101 MB), install.sh installs and `spctl` says Notarized Developer ID. From GitHub as a user: install.sh, `guest fetch`, selftest 96 MB, the `FEX-x86` binfmt entry present, and `docker run` on all three platforms (arm64, amd64, 386). |
| 2026-10-26 | Engine comparison with 0.3.0 (maintainer asked to re-measure) | Quiet Mac (load 1.0–1.7), one engine at a time, three rounds alternating, the same Docker Desktop and OrbStack installers as before (sha256 match), Colima from Homebrew. Medians: idle steady state dmx 222 MB, OrbStack 379, Colima 1100, Docker Desktop 1026; dmx's floor 194 MB. Idle CPU dmx 0.40 % of one core, now the lowest of the four (1.4 % in 0.2.2), against 0.53 / 0.67 / 0.46. Holding 2 GiB: 2390 / 2693 / 3160 / 3154 MB; ten seconds after freeing it: dmx 356 MB (back in 2–5 s), the others still holding. Longer probes: OrbStack returns it by 20 s, Colima still holds 3100 MB at five minutes, Docker Desktop holds 3117 MB at five minutes and then its Resource Saver stops the VM (258 MB at six minutes). `docker run` 104 / 97 / 52 / 63 ms; 256 MiB SHA-256 847 / 1334 / 795 / 819 ms. README and benchmark.md now quote the steady state with the floor beside it ([raw](measurements/2026-10-26-engine-comparison-0.3.0.json)). The three engines were removed afterwards. |
| 2026-10-26 | Updating an installed dmx | Before this there was no update path but re-running `install.sh`, and nothing said that the daemon already running keeps serving the old version: measured on a 0.2.2 → 0.3.0 update, the old daemon (pid, version 0.2.2) answered every command, `dmx stop` only powered the VM off, the daemon exited ~10 s later (its linger), and the next command started 0.3.0 and fetched the matching guest. `dmx update` now does the whole thing: resolve the newest release from GitHub's `releases/latest` redirect (a mirror needs `--version`), check the archive against the published `.sha256`, run the unpacked binary to confirm the version, rename it over the running file, then quit an idle daemon (`handover: quit`) or say `stop_to_switch` when the VM is up. It refuses a `.build` binary (`update_source_build`) and an unwritable directory (`update_not_writable`), both with hints. Every command now prints a two-line notice when the daemon answering is another version. daemontest gained four checks (57/57): the plan, the source-build guard, a copy of the binary really updated to 0.2.2, and the notice. |
| 2026-10-26 | 0.3.1 release and its verification | Signed and notarized, published as [v0.3.1](https://github.com/cothis/dmx/releases/tag/v0.3.1) with 14 assets; it ships `dmx update` and the notice about a daemon from another dmx. Gates: unit 42/42, selftest 97 MB, daemon 57/57, MCP 30/30, x86 44/44, Docker 69/69, sandbox 41/41. Two release runs, `pin_changed` false on the second. NOTES.md's "Changes since 0.3.0" written by hand, SHA256SUMS recomputed. From a local server: boot `--selftest` ok (98 MB), install.sh installs, `spctl` says Notarized Developer ID. As a user: 0.3.0 installed from GitHub has no `update` (as README says), `install.sh` from `releases/latest` takes it to 0.3.1, `dmx update --check` then answers "0.3.1 is the newest release", and a real `dmx update --version 0.3.0` with the VM up installed it and reported the handover rather than touching the VM. |
| 2026-10-26 | 0.3.2: four things the releases showed were missing | (1) A release whose boot files are unchanged is no longer downloaded again: the pin and the receipt both carry each file's sha256, so comparing them is free. Measured on the published releases: `dmx update` from 0.3.1 to 0.3.2 moved 1.86 MB instead of 64.7 MB, kept the guest, rewrote `release.json` to v0.3.2 and booted on it; a guest whose files differ (0.2.2's) still downloads. (2) `dmx update` checks the download's Developer ID against the running binary's and runs `codesign --verify`: from the published 0.3.2 it reports `signature: V4YA23448U`, and a build from source reports that it skipped the check instead of claiming a match. (3) `docs/release-notes/<version>.md` holds the change summary and `release.py` folds it into NOTES.md before writing SHA256SUMS, which 0.2.2, 0.3.0 and 0.3.1 had done by hand; packaging without notes is refused. (4) `dmx doctor` names the daemon and, when it is from another dmx, says what to do. Gates: unit 46/46, selftest 97 MB, daemon 57/57, MCP 30/30, x86 44/44, Docker 69/69, sandbox 41/41. Published as [v0.3.2](https://github.com/cothis/dmx/releases/tag/v0.3.2) (the tag push needed a retry: GitHub answered 500 once). |
| 2026-10-27 | Review of the day's code by two other models | Asked Claude Sonnet 5.5 and Codex (`gpt-6.1-sol`, which answered "at capacity", then `gpt-6-astra`) to review `1d2614c..5b054be` adversarially. Both found the same two worst defects in `dmx update`, which 0.3.2 shipped: (1) the downloaded binary was **executed** by `check(binary:is:)` before its signature was checked, so a release server could run code as the user and only then be rejected; (2) `handOver` treated every state that was not `running` — including `starting`, `stopping` and a `status` call that failed — as idle and sent `quit`, which powers the VM off, so an update could kill a booting VM and its containers. Also found: concurrent updates shared `downloads/update-<version>` so one could install what the other had not verified; a `dmx` symlink inside the archive would have made every check read the binary being replaced and the rename would have replaced it with a link to itself; `--version` was unvalidated although it reaches a URL, a directory name and a `removeItem`; an update with no version named would silently downgrade a dmx newer than the newest release; `writeReceipt` was not atomic, and a truncated `release.json` makes a downloaded guest look locally built, which dmx never replaces; the `/proc`-less address-space probe split on ENOMEM, which under an `RLIMIT_AS` means ~68 billion mmap calls; `AT_SECURE` still left FEX reading `$HOME/.fex-emu/ThunksDB.json` through `GetConfigDirectory`; x86test ignored whether its `umount /proc` worked; and test-images.py passed when an explicit `--image`/`--platform` pair had no pins. All fixed: signature (now with a `codesign -R` requirement tying it to Apple's anchor and the team, not a string compare) before execution, no `quit` at all, per-process work directory, archive member must be a plain file, `^\d+\.\d+\.\d+(-…)?$`, a SemVer ordering check, atomic receipt, ENOMEM stops the probe, the three FEX directory functions answer with the system-wide path under `AT_SECURE`, and both tests now fail when the thing they check breaks. Gates after: unit 48/48, selftest 97 MB, daemon 57/57, MCP 30/30, x86 46/46, Docker 69/69, sandbox 41/41. |
| 2026-10-27 | The reviews' second half | Sonnet's findings 7–17 after the first message was truncated, each checked against the code: `try? verify.run()` followed by `waitUntilExit()` would have raised and ended dmx if codesign could not start; two errors had no hint, against the project's own rule; the signature branches had no test, so the decision is now a pure function (`teamToRequire`) with one test per combination; the `_exit(1)` for an empty reservation also fired on the procfs path, where upstream runs with the host allocator, so it is now scoped to the probe path; the `.sha256` parser mismatched a file holding only the digest and an uppercase one; `setAttributes(0o755)` ran before the plain-file check, so a symlink member would have been chmod'd through; the staged copy was not re-hashed before the rename; `dmx doctor` dropped its daemon check silently when the daemon spoke another protocol, which is exactly what it should report; `release.py` raised AttributeError if the version line were reformatted; and the setuid control proved nothing about `$HOME/.fex-emu/Config.json` because the environment layer wins — x86test now has two controls (47/47, one per source). Gates after: unit 49/49, selftest 94 MB, daemon 57/57, Docker 69/69, MCP 30/30, sandbox 41/41, x86 47/47. FEX is `fex-2610-dmx8`. |
| 2026-10-27 | 0.3.3 release and its verification | Signed and notarized, published as [v0.3.3](https://github.com/cothis/dmx/releases/tag/v0.3.3) with 14 assets: the two security defects the reviews found in 0.3.2's `dmx update` and the fifteen smaller ones. Gates: unit 49/49, selftest 94 MB, daemon 57/57, MCP 30/30, x86 47/47, Docker 69/69, sandbox 41/41. Two release runs, `pin_changed` false on the second; NOTES.md's change summary came from `docs/release-notes/0.3.3.md` with nothing edited by hand. Local server: boot `--selftest` ok (100 MB), install.sh, `spctl` Notarized Developer ID, SHA256SUMS 10/10. As a user: 0.3.2 from GitHub updated itself to 0.3.3 (1.86 MB; its guest did change this time, so the 62 MB came too), the published 0.3.3 then ran the hardened signature check on a downgrade to 0.3.2 and reported team V4YA23448U, selftest from GitHub 98 MB, `dmx doctor` names the daemon, and `docker run` works on arm64, amd64 and 386. |
| 2026-10-27 | Pre-announcement review of 0.3.3 | Six code findings fixed, stale docs corrected. Unit 59/59; selftest 23/23; daemon 57/57; MCP 33/33; x86 47/47; Docker 69/69; sandbox 44/44; image matrix 24/24; pressure 12/12 rounds (12 GiB host allocation). Selftest host footprint 97 MiB before, 94–97 after; final 1 GiB reclaim 1123 → 103 MiB in 329 ms (before 1122 → 102 in 214 ms). Published 0.3.3 installer, guest fetch, strict signature/notarization check, selftest (97 MiB) and signed same-version update pass; local guest hashes match published. [Review](review-2026-10-27.md), [bounded results](measurements/2026-10-27-preannouncement-review.json). These fixes are not released. |

## Progress log

- 2026-12-02: `make formalcheck` joins the AGENTS.md checks: all four TLA+ models (pass, ~10 s, logs under `.build/formal-check`) plus `formal/check-correspondence.py`, which resolves every CORRESPONDENCE.md row to a declaration. The FD and RPC tables pointed at Agent.swift line ranges that had drifted since v0.4.8 (drift, not a bug: the code still dups under the close lock and keeps one copy per exchange); all tables now name symbols. Renaming a named function, moving it to another type, deleting its file, or a line-number reference each fails the check.
- 2026-12-02: Review fixes for the correspondence check. It now blanks comments and string/char literals (nested block comments, Swift raw/multiline strings and interpolation, Rust raw strings, chars vs lifetimes) before reading names and braces: an old `func duplicateOpenFD` left in a `/* */` comment had hidden a rename (full gate passed), and one `// }` line inside FrameConnection failed 19 rows. `formal/test_check_correspondence.py` keeps those cases plus rename, other owner, missing file and line numbers as fixtures and runs in `make formalcheck`; each failed on the old checker. A relative `TLA2TOOLS` is now made absolute by make and both newer runners resolve it (the VM model had failed with ClassNotFoundException). All 137 Swift/Rust/C sources keep balanced braces after blanking.
- 2026-11-21: Published v0.5.0 from `a015df8`. The suites passed on the 0.5.0 build: unit 174, formal 15+17, selftest, daemon 63, MCP 39, x86 77, Docker 81, sandbox 45, crash 40, names 37, launchd 10, soak 28, storage 64, images 24, Java 100, menu 25, app 14, LAN 13, lifecycle. Two packagings, the second with `pin_changed: false`; the assets are byte-identical to the local ones; test-release public 39/41. The two `.local` failures came from local network prompts the fresh test copies raised, confirmed once the maintainer answered them. Test-kit repairs: x86 re-pins, release.py on Python 3.9, test-release checks for 0.5.0's own fixes, crash check syncs first, legacy check for guests with stdin credit.
- 2026-11-20: Second audit round (fix review by Opus 5.5 and Codex gpt-6.2-sol on 25ff416..609c671; whole-code audits by Opus 5.5 for resource lifetimes, concurrency and docs vs behaviour). Fixed: FUSE opens reserve the handle before `O_TRUNC`; vsock double drop; cancelled sandbox exec now kills its command; fence failures stop the sandbox; MCP EOF wait bounded; import/bench docker processes end on cancel; tools resume after a 200 and a cancellable install lock; guest fetch no longer blocks boots and every boot holds the guest lock; config set/unset under a lock and checks at use; every failure carries a hint; crash streak stops at ten; forward, docker.sock (1024), control (256) and names (1024) limits; standalone daemon refused beside launchd; NAT keepalive; ByteQueue capacity; stale work dirs, guarded-port files and bench containers cleaned; agent thread spawns no longer abort it; docs corrected. Unit 174, agent 8/8; namestest 37/37, crashtest 40/40, daemontest 63/63, sandboxtest 45/45 (new `exec_cancel_kills`, which v0.4.8 fails), mcptest 39/39, dockertest 81/81, soaktest 28/28, launchdtest 10/10, importtest 29/29, selftest 23/23 ×2 at 96 MB ([review](reviews/2026-11-20-audit-round2.md)).
- 2026-11-20: Full code audit (three Opus 5.5 agents by area; Codex gpt-6.2-sol refused the whole repository three times on OpenAI's cybersecurity flag). Fixed, several in released code: a memory ceiling not in whole 128 MB blocks crashed the daemon at boot; shares' descriptor budget; guest-controlled overflows and copy sizes in the VMM; recovery boots after `dmx stop` and endless crash loops; sandboxes left running without their rules, and IPv6 in sandboxes; per-forward connection and UDP peer limits; MCP waits for cancelled calls; names leave sandboxes out and bound head readers; a linked docker config.json, concurrent tool installs, JSON envelopes for every failure, the update hint URL, config.json checked on load, `dmx_config_set` limited to cpus/memory/idle_timeout, download size bounds, the guest lock held while a VM opens its files. Unit 173; namestest 37/37, crashtest 40/40, daemontest 63/63, sandboxtest 44/44, mcptest 39/39, dockertest 81/81, soaktest 28/28, launchdtest 10/10, importtest 29/29, selftest 97–98 MB.
- 2026-11-20: Third review round (Opus 5.5 no blockers, Codex gpt-6.2-sol blockers) fixed: names table freshness after events and during connects, guarded ports shared between daemons and TLS listeners that accept only names' own connections, the import journal by run id with a lock and label check, ownership read back before copy and rollback, anonymous volumes without copy-up and shared ones by name, old CAs removable, resolver ownership, crash counting after autostart and retried recovery boots, verify-apk reading like the builder, split ClientHellos. Unit 172; namestest 37/37, crashtest 40/40, daemontest 63/63, sandboxtest 44/44, mcptest 38/38, dockertest 81/81, importtest 29/29, launchdtest 10/10, selftest 96–97 MB.
- 2026-11-20: Second review round (Opus 5.5, Codex gpt-6.2-sol) of the fixes: TLS listener ports guarded from containers, volume ownership by a per-run label, an import journal for interrupted copies, stale helpers recognised by host and shape, cancellation, a stale names table waits for the next listing, rename followed, old CAs refused, resolver ownership, names take ports back from removed forwards, DockerAPI framing, verify-apk's signature stream, bench and launchdtest fixes. Unit 171; namestest 37/37 (36/37 on the previous commit), crashtest 40/40, daemontest 63/63, sandboxtest 44/44, mcptest 38/38, dockertest 81/81, importtest 29/29, launchdtest 10/10, selftest 96–97 MB.
- 2026-11-20: Reviews of everything since v0.4.8 (Mythos 5.2 full audit, Codex gpt-6.2-sol): RELEASE BLOCKERS from both, all fixed except three documented limitations. Names: TLS listeners only for running names, failed handshakes close, containers cannot reach names through the host gateway, the CA excludes IP addresses, network events refresh the table, remove leaves another home's resolver. Import: no copy-up or leftover pulls in the source, volumes made meanwhile left alone, no container on a missing volume, stale helpers removed, dry run does not boot dmx, arguments checked. DockerAPI chunked/short replies, crash-reboot decision after a fresh start, `on-failure:N`, verify-apk's stream count, bench names, names after a failed forward; `make launchdtest` for launchd activation through the re-exec. Unit 168, namestest 35/35 (32/35 on the previous build), crashtest 40/40, daemontest 63/63, sandboxtest 44/44, mcptest 38/38, dockertest 81/81, importtest 29/29, launchdtest 9/9, selftest 96 MB.
- 2026-11-20: `dmx import` from OrbStack and Docker Desktop: 29/29 twice each, after fixing `DockerAPI` for sockets that keep HTTP/1.0 connections open and send chunked bodies (OrbStack's). Both engines installed for the check and removed. Left for the maintainer: local names in browsers, the audit and review, release.
- 2026-11-20: Closed Phase 13's open ends. Re-pinned the guest inputs Alpine had removed (Docker 29.9.3, runc 1.4.4; kernel, FEX and qemu rebuilt byte-identical to v0.4.8) with `scripts/verify-apk.py`; the agent's restart rule now matches dockerd's (`docker stop` keeps only `unless-stopped` down; `on-failure` that died with the VM comes back); `make crashtest` forces a VMM fault too (40/40, 37/40 on the old guest); the daemon runs with libmalloc's space-efficient mode (13.7/25.0 → 3.5/3.9 MB dirty, selftest 99 → 96 MB); vCPU threads at userInitiated (busy-Mac `docker run` 116 → 86 ms median; the bimodal runs were efficiency cores). Full real-VM qualification of the new guest passed. Left for the maintainer: import from OrbStack/Docker Desktop, local names in browsers, reviews, release.
- 2026-11-20: `dmx import` from the classic image store: Compose's image label is recomputed for dmx, so such projects are not recreated (importtest's recreate check had missed "Recreated"; fixed). importtest 29/29 from Colima with each store. `dmx bench --engine` against a real Colima, two rounds: Colima kept the 2 GiB (3106 MB idle in round 2), dmx back to 299–324 MB in about 4 s. Unit 163, selftest 23/23 (100 MB). Colima removed again.
- 2026-11-20: Local names verified for real with the maintainer's dialogs: the resolver file wins over mDNS for `.local`; `curl` and `nscurl` reach `https://web.dmx.local` with no flags; `dmx names remove` undid trust, keychain item, resolver file (by sudo after its dialog timed out) and the CA. Phase 13 done. Docs only.
- 2026-11-20: Local names: `dmx names setup|ls|remove` (DMXCore/Names): DNS on 127.0.0.1:53530 for `/etc/resolver/dmx.local`, HTTP/HTTPS on 80/443 routed by Host and SNI to `<container>.dmx.local` and `<service>.<project>.dmx.local`, a name-constrained CA with leaves issued per name. `make namestest` 32/32 (macOS left alone), unit 162, selftest 23/23 (99 MB), daemontest 63/63. The real setup (two dialogs) waits for the maintainer. Homebrew tap declined (no second public repository).
- 2026-11-20: Added the MCP tool `dmx_import` (the `dmx import --json` report; `from`, `projects`, `dry_run`). `make importtest` 29/29 with a second dmx as the source, `make mcptest` 38/38, unit 154, selftest 23/23 (99 MB). Phase 13's remaining items still wait for the maintainer.
- 2026-11-20: Added `dmx import` (DMXCore/Import.swift): images, volumes with their data, bridge networks and containers (created, not started) from Docker Desktop, OrbStack, Colima, Rancher Desktop or any socket; `--project`, `--dry-run`, `--json`; existing names are never overwritten, the source is never changed. `make importtest` (`scripts/test-import.py`) 26/26 against a real Colima, installed for the check and removed; unit 154, selftest 23/23 (99 MB). Phase 13's remaining items wait for the maintainer.
- 2026-11-20: Guest crash recovery. Fixed a guest kernel panic leaving the VM "running" at about 1200% CPU (`panic=-1`; SYSTEM_RESET is now `Machine.Exit.guestReset`). The daemon keeps the crashed boot's console tail in `logs/guest-crash.log`, shows `guest_crash` in status, and with containers running boots a new VM after 1 s doubling to 60 s, cancelled by `dmx stop`. `make crashtest` 30/30 (fails on v0.4.8); unit 145, selftest 23/23 (99–100 MB, unchanged), daemontest 63/63, menu script 25/25. Next: `dmx import`.
- 2026-11-20: Added the soak check, `make soaktest` (`scripts/test-soak.py`): 300 `docker run --rm` and 50 Compose cycles, then footprint, guest memory, daemon fds/threads, guest dockerd/containerd/agent fds/threads/RSS and leftovers against the start, each after the idle sweep. 28/28 at 300/50 and at 1500/250; no leak found. Unit 142, selftest 23/23 (99 MB). Next: guest crash recovery.
- 2026-11-20: Added `dmx bench` (DMXCore/Bench.swift, BenchChart.swift): idle window, idle CPU, warm `docker run`, and memory every 100 ms while a container takes and frees 2 GiB, for dmx and each `--engine NAME=SOCKET,PID...`; `--json` and `--svg`. README graph and benchmark.md section from it; four rounds recorded. Unit 142 (5 new), selftest 23/23 (99 MB). `make guest` could not run: the kernel tarball is gone from `~/.dmx/cache` (the musl Rust target was also missing and is installed now). Next: the soak check.

- 2026-11-20: Started Phase 13 after comparing dmx with Kiri: bench, soak, crash recovery, import, then the Homebrew tap and local names (maintainer decisions). Rewrote the README front page: one claim, install in three lines, the comparison table first, AI native as the last reason. Docs only.

- 2026-11-12: Published signed/notarized/stapled v0.4.8 from `5cb05c3` after Sonnet 5.5 and Sol 6.1 high final reviews returned NO RELEASE BLOCKERS. Full real-VM qualification passed; local/public signed install/update 37/37 each, nested lifecycle faults 19 and old-guest fallback 9 each; all 14 draft/public assets byte-identical. Running VM, container and volume preserved, restart uses the pinned new guest. Second packaging kept the pin. Verification and source hashes are in the release measurement record. No community announcement.

- 2026-11-12: Pre-release v0.4.8 review by actual Sonnet 5.5 and `codex exec` Sol 6.1 high: four rounds, final NO RELEASE BLOCKERS from both. Repaired UDP response EAGAIN, dockerd retry/socket lifetime, EOF/legacy stdin handling, early-exit result preservation, clock setup/deadlines and MCP late-cancellation fd reuse. Swift 137; entitled VM 5 plus bounded exit-70; core probes 9; full real-VM release matrix and 100 amd64 Java repeats passed. Developer ID signing, notarization and stapling passed; the new guest pin is generated. Local signed install/update/fallback rehearsal and publication remain.

- 2026-11-12: Finished the remaining lifecycle work: G1/G2/G3/G4/G5/G6/G7/G8/G9/L3/L5/G11 repaired; L6 checked and cleared. Added negotiated stdin byte credit, PID/PTY lifetime guards, fresh urgent control, bounded teardown/boot stop, ENOSPC recovery, durable unpack markers, network/listing/spawn retry and expiry guards. Real failure probes, independent mutants and a bounded credit model are recorded; the original read-only hunt now has no open findings. Source work only; no release.

- 2026-11-12: Repaired lifecycle findings L1/L2/L4/G10: drain device work before HV destruction, fence stale callbacks, clean partial VM init and failed starts, reject old controller completions, initialize the FUSE root eagerly. Original net regression and four independent code mutations fail as required; unit 120, entitled VM 4, selftest 23, daemon 63 and four 2 GiB same-process restarts pass. Footprint 98 -> 97 MiB (one sample each). Thirteen findings remain; Next up is G1. No public release.

- 2026-11-12: Read-only bug hunt of the VM and process lifecycle at `9852647`: 17 items, none fixed or reproduced yet, in [docs/reviews/2026-11-12-lifecycle-bug-hunt.md](reviews/2026-11-12-lifecycle-bug-hunt.md). Worst: balloon/virtio-mem work that outlives the VM calls process-wide Hypervisor APIs against the next VM (L1); exec stdin blocking the hang-up kill (G1); `shutdown` queued behind a control call (G4).
- 2026-11-06: Re-measured dmx alone on 0.4.7 (idle 225 MB, 2 GiB back to 348 MB in 2 s, docker run 96 ms; same range as 0.3.x). The maintainer posted Show GN on GeekNews.
- 2026-11-06: Published signed/notarized/stapled v0.4.7 from `d038460` and verified it from the public assets, 33/33; installed it on this Mac (local network `blocked`, then `allowed` in about a second). Reviews by Sonnet 5.5 and Codex found three clock-sync defects before release, all fixed.
- 2026-11-06: Fixed review findings in the clock sync: a sync that waited behind another agent call stepped the guest back by the wait (reproduced, 188 ms); now measured, then adjusted relatively. Docker keep-alive connections check the clock before process starts; failed syncs back off 15 s. `make clocktest` gained `stale`.
- 2026-11-06: The daemon keeps the guest clock on the host's: stepped after the Mac sleeps or macOS steps its clock, drift slewed once a minute (new agent `slew_below_ns`). Added `make clocktest`; it fails on the v0.4.6 guest. Not released. The maintainer declined a bug-report tool in `dmx mcp`.
- 2026-11-05: The maintainer reports v0.4.6 works on the network that showed the failure.
- 2026-11-05: Published signed/notarized/stapled v0.4.6 from `f0b293b` and verified it from the public assets, 30/30; installed it on this Mac. Corrected v0.4.5's public notes. Kept the AAAA grace at 300 ms.
- 2026-11-05: Fixed `AF_INET6` lookups on networks that do not answer AAAA: a lone AAAA now starts its own A lookup, and a name with an address gets "no such address" in 1 s, not a failure after 5 to 10 s. Daemon 63/63, Docker 81/81, unit 106; the new checks fail on 0.4.5. Not released.
- 2026-11-05: Published signed/notarized/stapled v0.4.5 from `93da890` and verified it from the public assets, 28/28; installed it on this Mac. Fixed a review finding first (a connection left with part of a query stayed open). The signed update on this Mac read `blocked`, then `allowed` about a second later. Added `scripts/test-release.py`, since the earlier proof script had not been kept.
- 2026-11-05: Fixed S3 bucket lookups failing under glibc: names in DNS replies are compressed, so the answer fits UDP, and DNS over TCP is answered through macOS's resolver instead of the first `nameserver`. Unit 105, daemon 61/61, Docker 80/80 (ten new checks fail on 0.4.3), selftest 97-102 MB, footprint unchanged by an alternating comparison. Not released.
- 2026-11-05: Published signed/notarized/stapled v0.4.4 from `387f171`. Final packaging kept the pin; all 14 draft assets and all 14 anonymous public downloads matched the qualified bytes. Public fresh-install/update verification passed 32 checks, including the final FEX and managed exceptions, with VM/container/volume retention. Both signed update paths reproduced LAN permission `allowed -> blocked`; recorded in the release notes. The personal CLI remains 0.4.3. Next: diagnose permission continuity across signed updates.
- 2026-11-05: The maintainer approved v0.4.4. Completed every required release qualification gate on version 0.4.4 and the new guest pin; initial CLI/app Developer ID signing, notarization and stapling passed. Prepared release notes and install links. Next: second packaging, signed rehearsal, tag/publication and public-asset verification.
- 2026-11-05: Qualified the v0.4.4 candidate with `fex-2610-dmx13` (`a75324c3ee1e`). Actual Opus 5.5 approved the final delta and two follow-ups; its inherited-ignored-fault finding was reproduced and fixed, including default SIGFPE and SIGSEGV. Rebuilt FEX/guest, verified the live hash, reran unit 101, selftest 23, x86 77 and .NET/Java exception workloads three times each. Final-build paired performance and boot-footprint measurements are recorded above. Updated handoff and retained sanitized review/evidence records. Not released: ask the maintainer about v0.4.4.
- 2026-11-04: Published signed/notarized v0.4.3 from `4076136` and verified it from the public assets, 27/27; installed it on this Mac. Reviewed by Opus 5.5 and Codex: the final Codex pass found REP SCAS restarted after its match, fixed and measured; its remaining note, PF and AF during `rep cmps`, is recorded. Found after publishing: the local network permission reads `blocked` after the update (see Next up).
- 2026-11-04: Qualified `fex-2610-dmx12` (see Findings: cost 1-4%, guest suites pass, a long Go program runs). `go build -a std` exposed a general bug: the overcommit heuristic refused mappings larger than the memory plugged so far, 2 GiB natively in a VM with an 8 GB ceiling; fixed with `vm.overcommit_memory=1`. Not released.
- 2026-11-04: Found and fixed the amd64 crash under FEX, with five related FEX defects, in `fex-2610-dmx12` (see Findings); added x86test's `signal_moves_program`, `signal_blocking_syscall`, `signal_mask_preserved` and `vfork_grandchild`, and a 200-run `gosu` loop in the image matrix. `make localnettest`'s script passes in the allowed state on the signed app. Not released: images, Java, Docker, a long Go run and the cost are still to run on a quiet Mac.
- 2026-11-04: Published signed/notarized v0.4.2 from `23193b3` and verified it from the public assets (see Next up); installed it on this Mac. Next: the amd64 crash under FEX.
- 2026-11-04: Local network permission made visible: usage description, a probe in the daemon at VM start and on status while running, `dmx status`, `dmx doctor` and the log; `make localnettest` checks it under a real launchd job, in either state. Three review rounds by Opus 5.5 and two by Codex; the last Opus round approved. Qualification: formal, x86, Docker, sandbox and Java 100/100 passed on the source before the final doctor and test-script changes; unit 101, selftest 23, daemon 59, MCP 33, menu 25, app, storage 64 and localnet 13 on the final source. Image matrix 23/24: amd64 postgres crashed under FEX, explained as present in 0.4.1 with the same bytes and recorded as open, not fixed. For 0.4.2.
- 2026-11-04: Fixed name lookups on networks that do not answer AAAA: once a name has an A answer its AAAA ends after 300 ms as an empty NOERROR, so musl clients such as uv no longer fail with `Try again`. Reproduced first on a real VM with a multicast record whose AAAA never answers; daemontest gained `dns_aaaa_unanswered`, which fails on the old code (58/59, then 59/59), unit 100, selftest 23/23 with memory unchanged. Recorded, not fixed: the app-installed engine cannot reach the local network until macOS grants it. Not released.
- 2026-10-30: Resumed authorized artifact cleanup and log growth hardening. Removed 4.394 GiB
  of regenerable outputs, added bounded diagnostic streams/default container rotation and
  regression tests. Resolved actual Opus5.5 F1/F2/R1/R2 findings; source/pin qualification and
  final approval complete. Published signed/notarized v0.4.1; all14 public bytes and public19
  checks pass. Installed the app/CLI/guest locally with unchanged user data and no VM boot.
  Removed post-verification duplicates; .build is1.618GiB. No hosted workflow was used.

- 2026-10-29: Published signed/notarized/stapled v0.4.0 from `9297d39` after actual Opus 5.5 approval. All 14 public assets, fresh unified install, selftest23, arm64/amd64/386 containers, public whole-app update and previous-CLI migration pass; live VM/container/volume preservation and daemon cleanup verified. Installed the published app/CLI locally without starting the engine. Direct status-menu GUI acceptance remains open.

- 2026-10-29: Qualified the unified v0.4.0 native app candidate after actual Opus 5.5 reviews;
  fixed lifecycle/setup/snapshot races, passive CLI independence, cancellable first startup,
  atomic whole-app updates and pre-execution identity checks. Final code gate approve; first
  Developer ID/notarized/stapled archive and installer roundtrip passed. Publication pending.

- 2026-10-29: Added and locally installed the manually launched native menu app; passive
  receipts/process observation, container controls, bounded HTTP waits, Retry recovery and
  graceful shutdown/reaping. Core/VM regressions passed; app measured 14.92 MiB and
  0.002103% of one core in one 45-second sample. Main-menu GUI proof and public app
  distribution remain open; v0.3.12 is still the public CLI release.

- 2026-10-29: Published signed/notarized v0.3.12 from `e01befa`; second pin stable,
  14 uploaded/public-download hashes match. Fresh selftest 23/23, live 0.3.11 update with
  VM/container/volume preservation, offline first-boot receipt refresh without replacing
  files, arm64/amd64/386 workloads and public MCP 33/33 passed. Requested repair, re-review,
  causal analysis, installed skill improvements, main/tag push and release are complete.

- 2026-10-29: Repaired R1–R5 and two secondary Opus findings for v0.3.12; final Core review
  recommends release. Added semantic FD/RPC models with independent mutations, child syscall
  probes, safe binding/retirement tests, and installed formal skill improvements with blind
  evaluation. Retained and diagnosed a daemon memory-test failure; same-sample assertion
  preserves its original thresholds/deadline. Signing/publication subsequently completed (see release record above).

- 2026-10-29: Requested independent Opus 5.5 review of v0.3.11 (`claude-opus-5-5`, confirmed
  by CLI/API metadata). Parent reproduced one new P2 RPC-alignment bug and two validation
  gaps, plus an additional test-only FD isolation issue. No P0/P1 found in review scope.
  Recorded evidence and corrected the formal report's strength claims; product fixes and
  a subsequent release remain follow-up work. See `review-2026-10-29-opus55.md`.
- 2026-10-29: Published signed/notarized v0.3.11 from `13c1257`. Second packaging kept the
  guest pin; all 14 uploaded and downloaded assets match. Local rehearsal (97 MiB), a fresh
  GitHub installation (95 MiB), update from a running 0.3.10 with a container and named volume,
  first boot with guest downloads blocked refreshing the receipt without replacing boot files,
  arm64/amd64/386 containers and published-binary MCP 33/33 passed. Next: the maintainer's
  existing Next up priorities (Apple container comparison, community announcement, corporate network).
- 2026-10-29: Qualified v0.3.11 (socket lifetime and guest receipt fixes): unit 66, selftest 23
  (96 MiB; 1121 → 100 MiB in 2112 ms), daemon 58, MCP 33, x86 53, Docker 69, sandbox 44,
  images 24, Java 100, plus the bounded formal checks. Guest boot files match 0.3.10 exactly.
  The maintainer requested publication; the resulting release is recorded above.
- 2026-10-29: Formal verification found and reproduced framed socket I/O crossing into a new
  connection after descriptor reuse. Fixed frame descriptor lifetime and pending-read shutdown;
  three new regressions pass, bounded TLC checks 134 states and rejects the unfixed mutation.
  Unit 66, selftest 23 (96 MiB), daemon 58 and MCP 33 pass. Evidence and the local HTML report
  are in `formal/`. Not released at that checkpoint; subsequently shipped in v0.3.11.
- 2026-10-23: Phase 1 done. Repo published at https://github.com/cothis/dmx (commit e630133).
- 2026-10-23: Phase 2 started. Rust agent cross compiles on macOS and runs in the guest.
- 2026-10-23: Phase 2 done. Host and guest talk over vsock; the selftest runs entirely through the agent.
- 2026-10-23: Phase 3 started. Selftest reports the VM process's host footprint.
- 2026-10-23: Baseline at 8G down from 356 to 181 MB: no SWIOTLB, and a 16K page kernel built inside dmx.
- 2026-10-23: Found that VZ's balloon and save/restore return no host memory. Balloon controller blocked on a VMM decision.
- 2026-10-23: Maintainer decision: own VMM on Hypervisor.framework, written in Swift in DMXCore; macOS 15+; x86 images via QEMU binfmt. New phase 3; later phases renumbered.
- 2026-10-23: dmx's own VMM boots the guest to a shell on 10 vCPUs, smaller than on VZ at idle.
- 2026-10-23: virtio-mmio, console, rng and vsock on the own VMM; the selftest passes on it. Virtualization.framework removed.
- 2026-10-23: Phase 3 done. Free page reporting returns 1 GB the guest freed within 2 s; the selftest checks it.
- 2026-10-23: Idle footprint at 8G from 173 to 145 MB, under the phase 4 target: fixed kernel hash sizes, finer free page reporting, capped per-CPU page lists, no apk in the guest.
- 2026-10-23: Streaming through vsock no longer grows dmx's memory with the bytes passed (500 MB: 637 → 157 MB peak).
- 2026-10-23: Transparent huge pages only on madvise: with 32 MB huge pages, a sparse 1 GB heap cost 1 GB instead of 0.6 MB.
- 2026-10-24: Slabs capped at 32 KB: idle at 8G 146 → 141 MB.
- 2026-10-24: Kernel config trimmed to what dmx and Docker use: idle at 8G 141 → 120 MB, kernel build 19 min instead of 2 h 21 min.
- 2026-10-24: VMM fixes: vCPUs come back after CPU_OFF, no lost virtio interrupts on ack, a stopped VM closes its vsock streams.
- 2026-10-24: The unexplained 24 MB turned out to be guest pages `mincore` misses. Linear map in blocks and small atomic DMA pools: idle at 8G 120 → 112 MB.
- 2026-10-24: One memory zone in the guest kernel; idle 111 MB at 8G.
- 2026-10-24: Kept kernel text protected in the linear map (no `rodata=noalias`); idle 115 MB at 8G.
- 2026-10-24: Phase 5 done. `dmx daemon` boots the VM on first use and stops it when idle; `dmx exec`, `shell`, `start`, `stop`, `status`, `config`, `install` (launchd socket activation). Ctrl-C now reaches guest processes.
- 2026-10-24: `make install`. Phase 4 memory work and phases 6 and 9 started in parallel worktrees.
- 2026-10-24: `dmx mcp` merged: AI clients run commands in the VM over MCP with capped output. Fixed truncated exec output after a vsock reset.
- 2026-10-24: Memory controller merged: idle page cache trims, zram on demand, balloon under host pressure. Phase 4 tasks done except the memmap.
- 2026-10-24: Guest networking merged: virtio-net and a user space NAT; the guest reaches the internet over HTTP.
- 2026-10-24: Port forwarding merged (`dmx port`), with two exec data-loss fixes.
- 2026-10-24: virtio-fs merged: host directories at the same path in the guest. Device interrupts now wake their vCPU.
- 2026-10-24: Maintainer: "Docker must just work; security like standard programs." Open decisions settled to Docker Desktop behavior (Decisions). Agents `double` (2x footprint of host-written guest pages) and `frag` (fragmented freed guest memory) started.
- 2026-10-24: Data disk merged; phase 6 done. Phase 7 (Docker) next.
- 2026-10-24: Idle sweep merged: guest memory freed in small blocks goes back to macOS when idle.
- 2026-10-24: x86_64 binaries run in the guest through qemu-x86_64 and binfmt_misc; THP off.
- 2026-10-24: Phase 7 done: the stock docker CLI and Compose work against `~/.dmx/docker.sock` (`make dockertest`). Pages devices touch are no longer counted twice (idle 99 MB). An interrupted first-boot format is redone.
- 2026-10-24: Maintainer: no GitHub CI and no Homebrew. Agents `cli`, `gaps`, `reuse`, `memmap`, `phase9`, `release` started.
- 2026-10-24: `dmx tools` (docker CLI, Compose, Buildx without Homebrew; BuildKit builds) and release groundwork (guest download, `make release`, install.sh) merged.
- 2026-10-24: Phase 9 done: sandboxes with policies and TTLs, checkpoints, fork, rollback and logs, in the CLI and over MCP.
- 2026-10-24: virtio-mem merged: the guest boots with 1 GB and plugs the rest on demand; idle ~80 MB at any ceiling (8G was 107, 16G 145).
- 2026-10-24: Docker gaps closed (UDP ports, taken-port errors, restart policies at boot, qemu in docker.img); reused guest pages counted again (`MADV_ZERO`); smaller rx ring. daemontest updated for virtio-mem.
- 2026-10-24: Flaky sandboxtest fixed: a macOS socketpair bug lost EOF wakeups of blocking reads; all socket reads poll first. A sandbox exec no longer lets its stdin writer outlive the stream.
- 2026-10-24: The socketpair EOF-wakeup bug reported to Apple (FB25307646).
- 2026-10-24: Phase 4 follow-ups done: status exposes hotplug RAM, critical pressure unplugs spare RAM before balloon fallback, and allocations still grow RAM under pressure. Refreshed README, the daemon protocol and stale PLAN entries; tracked phase 6 extensions and phase 10 image/benchmark validation explicitly.
- 2026-10-25: Ran the 9×2 pinned image matrix; switched to 4K pages for Python/Java and real 4K mapping/guard semantics. Fixed slow page reporting and normal hotplug metadata return; 2 GB containers return within 10 s at both the 4G comparison profile and default 8G profile. Added raw evidence, a benchmark harness with checked Mach-time CPU accounting, and source-patch release notices. Redis amd64's default QEMU layout and unavailable comparison engines remain open; no public release made.
- 2026-10-25: Added HANDOFF.md and linked it from Next up so a new session can continue directly with the pinned amd64 Redis reproduction, verified memory gates and remaining release work. Documentation only; no new runtime validation claimed.
- 2026-10-25: Fixed the default amd64 Redis crash: dmx builds qemu-x86_64 from pinned QEMU 11.0.3 with Alpine's patches and a 2^47 x86_64 guest base (`make qemu`). Image matrix 18/18; x86test checks the address range and jemalloc/mimalloc; release packager ships the QEMU recipe and its static libraries' licenses. Remaining phase 10 work needs maintainer decisions.
- 2026-10-25: Cross-engine comparison against Docker Desktop, OrbStack and Colima (installed briefly, then removed); dmx lowest at idle and under load and returns memory within seconds. README gained a Docker trademark notice. Release recommendation written for the maintainer.
- 2026-10-25: Released v0.1.0 on GitHub (binary, guest, 467 MiB source bundle); installed and booted from GitHub as a user would.
- 2026-10-25: Profiled warm `docker run`: the gap to Colima is data disk barrier flushes; plain fsync would close it but risks the disk on a power cut, so the barrier stays (maintainer). dockerd now runs in its own cgroup, so `--memory` limits swap without a warning. Next: boot-time fsck.
- 2026-10-25: Phase 11 (work Macs) started: README rewritten for users and company reviewers, SECURITY.md and private vulnerability reporting, repository topics. Maintainer: announce to communities after more improvements.
- 2026-10-25: dockerd reads the user's Docker Engine settings from `~/.docker/daemon.json` like Docker Desktop (mirrors, insecure registries, proxies), under dmx's own keys.
- 2026-10-25: dockerd uses the Mac's proxy and its added root certificates; `dmx status` no longer hangs on a stuck agent; a dangling guest link no longer loops guest downloads. Developer ID certificate created and release.py signs and notarizes; the next release is the first notarized one.
- 2026-10-25: Download mirrors as settings (`release_url`, `tools_url`) for company networks. Phase 11 done except a test on a real corporate network; next is the 0.2.0 release.
- 2026-10-25: Released v0.2.0, the first Developer ID signed and notarized release, with the work-Mac features; installed and booted from GitHub as a user would.
- 2026-10-25: A stuck guest agent no longer wedges the daemon: control calls time out after 60 s and the connection is replaced (daemontest pauses the agent to check). The oops's cause stays open. Next: boot-time fsck.
- 2026-10-25: The data disk is checked with e2fsck at every boot and repaired unattended when needed. Next: data disk resizing.
- 2026-10-25: Raising `disk_size` grows an existing data disk at the next boot, online. Next: split DNS for company VPNs.
- 2026-10-25: Guest DNS goes through macOS's resolver: split DNS from VPNs, `.local` names, network changes. Next: Unix sockets and xattrs on shared files.
- 2026-10-25: Shared files: Unix sockets bind in shares, `user.*` xattrs, and ownership stored by chown and by non-root creators, so non-root containers can write to bind mounts (postgres data directory works). Next: the Mac's SSH agent in containers.
- 2026-10-25: The Mac's SSH agent is at `/run/host-services/ssh-auth.sock` in the VM, as on Docker Desktop; the vsock device accepts guest-initiated connections. Next: IPv6 in the guest network.
- 2026-10-25: A CNAME answer waits for the address it leads to (up to the query's 5 s), instead of answering with the CNAME alone after 1.5 s. Next: release 0.2.1.
- 2026-10-25: Released v0.2.1 (signed, notarized); installed and booted from GitHub as a user would. Next: IPv6 in the guest network.
- 2026-10-25: IPv6 in the guest network: a ULA prefix behind the NAT, NDP and ICMPv6 echo from the gateway, TCP/UDP onto the Mac's IPv6 sockets, unroutable AAAA records left out; Docker `--ipv6` networks work. Next: ICMP errors to the guest.
- 2026-10-25: ICMP errors to the guest: destination unreachable for TCP and UDP flows the Mac cannot reach and for closed UDP ports. Next: port forwarding on the Mac's IPv6.
- 2026-10-25: Port forwards listen on the Mac's IPv6 too (::1 with 127.0.0.1, :: with 0.0.0.0), TCP and UDP. A guest kernel stack overflow reproduces on fsck-repair boots. Next: that crash.
- 2026-10-26: The guest kernel crashes were guest memory corrupted by direct I/O on guest pages while the Mac swapped; virtio-blk now copies through a bounce buffer and virtio-fs ignores O_DIRECT on the host. `make pressuretest` keeps the reproducer. Next: release 0.2.2 (maintainer's call).
- 2026-10-26: Released v0.2.2 (signed, notarized) with the guest memory corruption fix and guest IPv6; installed and booted from GitHub. daemontest's port forward footprint now waits for the memory checks' memory to come back. Next: the engine comparison on a quiet Mac.
- 2026-10-26: Engine comparison rerun on a quiet Mac (Docker Desktop, OrbStack, Colima installed briefly, then removed): same picture with narrow ranges; README shows the new numbers. dmx's idle CPU is the highest of the four and predates 0.2.2. Next: what wakes dmx at idle.
- 2026-10-26: dmx's idle CPU came from the idle trim repeating (dockerd's file pages reclaimed and read back every few seconds); trimming once per idle spell takes it from 1.4 to 0.57 % of a core. The WFI cap and the mapping remaps were ruled out by measurement. Next: x86_64 images faster than QEMU (FEX-Emu, hardware TSO).
- 2026-10-26: x86_64 images run through FEX-Emu with the Apple CPU's hardware TSO (Asahi's kernel patches, ACTLR_EL1 written only when the memory model changes); QEMU stays as `x86_emulator qemu`. CPU-bound x86 code 2.5–9× faster, image matrix 18/18. Next: release 0.3.0 (maintainer's call).
- 2026-10-26: Maintainer: fix bugs and regressions before releasing. docs/WORKORDER.md lists them in order (FEX and setuid programs, FEX without /proc, unrun checks, node start, FEX memory, TSO switch cost, first-boot unpack, the high idle readings). Next: WORKORDER B1.
- 2026-10-26: WORKORDER B1 fixed: FEX took its configuration from the caller even for a setuid x86 program, which binfmt's `C` flag runs with the file's credentials. dmx's FEX now honours `AT_SECURE` (no `FEX_*` variables, no user config), x86test checks it with a control, and docker.md says so. Next: WORKORDER B2 (FEX without `/proc`).
- 2026-10-26: WORKORDER B2 fixed: without `/proc` FEX reserved nothing above 2^47 and x86 programs got addresses they cannot hold; dmx's FEX now probes for the free parts with `MAP_FIXED_NOREPLACE` (31 ms per process, only on that path) and refuses to run if it cannot. x86test checks the layout and both allocators in a chroot without `/proc`. Next: WORKORDER B3 (pressuretest, TSO with CPU hotplug, release dry run).
- 2026-10-26: WORKORDER B3 done, P0 complete. pressuretest passes on the FEX and TSO guest (12/12); hardware TSO survives vCPU offline/online in both directions (native litmus, 0 reorderings against 2.4M in the default model); the release dry run found `make release` broken since FEX landed (a loop variable shadowed the output path) and now packages FEX's sources, the Asahi patches and the new licenses. Next: WORKORDER P1 (node start under FEX).
- 2026-10-26: WORKORDER R1 fixed: node started slowly under FEX because multiblock compiled 5000-instruction superblocks out of code that runs once. A translated block now holds 150 x86 instructions (build-time default), so node starts in 260 ms against QEMU's 386, its JIT loop is 8 % faster, nothing measured got slower, and the memory FEX held after x86 work fell from 275–302 to 240 MB. Next: WORKORDER R2 (the 15 MB that is left).
- 2026-10-26: WORKORDER P1 finished. R2 was the superblock code caches R1 removed (x86test footprint after x86 work 275–302 → 240 MB; per process FEX is now cheaper than QEMU, 117.8 vs 126.2 MB, and both end at 80 MB after the idle sweep). R3 measured: 0.78 µs per TSO↔plain switch, 69 vs 39 ms on one vCPU for a pipe-bound x86-to-native workload, no difference when vCPUs are free; accepted. R4 measured: the unpack's pages come back 5 s after boot, and both compaction fixes tried were worth 0–2 MB, so accepted. Next: WORKORDER P2 (the occasional ~100 MB high idle).
- 2026-10-26: WORKORDER P2 explained: the ~100 MB high idle readings were taken before the idle trim, which returns ~70 MB 30 s after the last activity; the footprint then settles ~20 MB above its floor as dockerd reads files back. `benchmark.py` samples 35–95 s and reports the floor and the steady state. Guest compaction was tried again and dropped on an A/B. Next: WORKORDER I1 (32-bit x86 images through FEX).
- 2026-10-26: WORKORDER I2 done: THIRD_PARTY.md now names the ten Cephes files FEX links, their copyright and releases, Netlib's "used freely, no support or guarantee" terms and the author's written BSD permission, instead of "BSD licensed". Next: WORKORDER I1 (32-bit x86 images through FEX).
- 2026-10-26: WORKORDER I1 attempted and reverted: the `FEX-x86` binfmt entry registers fine, but FEX never maps a 32-bit program's ELF (`NoExec instruction in entry block: FFFFF000`), for static PIE and dynamic programs alike and under every config knob tried. The reproduction, the pinned 32-bit Alpine inputs and the next debugging step are written down; x86test is green at 40/40 and node starts in 246 ms against QEMU's 370. The work order is now done except I1. Next: the maintainer's call on releasing 0.3.0.
- 2026-10-26: WORKORDER I1 done, work order finished: `linux/386` images run. FEX's fallback vsyscall page (used when there is no VDSO thunk) was mapped read-only, so every 32-bit program died on its first syscall; it is now read-execute and tracked as such. x86test 44/44 with a pinned 32-bit Alpine root, image matrix 24/24 across arm64, amd64 and 386 on a quiet Mac, selftest 97 MB, dockertest 69/69. Next: 0.3.0, which needs the maintainer's call to tag and publish.
- 2026-10-26: Released v0.3.0 (signed, notarized): FEX-Emu with hardware TSO for amd64 and 386 images, the idle CPU fix and everything the work order fixed. NOTES.md carries a hand-written change summary. Verified from GitHub as a user: install.sh, guest download, selftest 96 MB and `docker run` on arm64, amd64 and 386. Next: rerun the four-engine comparison with 0.3.0 and update the published idle numbers (maintainer asked for it).
- 2026-10-26: Re-measured the four-engine comparison with 0.3.0 on a quiet Mac (same installers by sha256, Docker Desktop with its Resource Saver left on). Idle steady state: dmx 222 MB against OrbStack 379, Colima 1100 and Docker Desktop 1026; idle CPU 0.40 % of one core, now the lowest of the four. README and benchmark.md quote the steady state with dmx's 194 MB floor beside it, and record that OrbStack returns 2 GiB by 20 s while the Virtualization-framework engines hold it for minutes. Engines removed afterwards. Next: the maintainer's call on announcing the project.
- 2026-10-26: `dmx update` added: it checks the newest release, verifies the published sha256, replaces the running binary and hands the daemon over (quits an idle one, tells you to `dmx stop` when the VM is up); every command now says when the daemon answering is another version, which is what made an update look like it had not taken effect. README has an Updating section, release.md documents the mechanism, and the version literal moved to `Sources/DMXCore/Version.swift` so the daemon client can compare it (release.py reads it there). daemontest 57/57, including a real update of a copied binary. Next: the maintainer's call on a 0.3.1 that ships it, and on announcing the project.
- 2026-10-26: Released v0.3.1 (signed, notarized): `dmx update`, the notice when the daemon answering is another dmx, and the daemontest additions. Verified as a user: 0.3.0 from GitHub has no `update`, `install.sh` from `releases/latest` takes it to 0.3.1, and from there `dmx update --check` and a real update behave as documented. Next: the maintainer's call on announcing the project.
- 2026-10-26: Released v0.3.2 with the four gaps the 0.3.0/0.3.1 releases exposed: no guest re-download when the boot files are unchanged (1.86 MB instead of 64.7 MB to update), a Developer ID check on what `dmx update` downloads, release notes kept in `docs/release-notes/` and folded into NOTES.md by `release.py`, and a daemon line in `dmx doctor`. A stray `scripts/__pycache__/*.pyc` from an earlier commit was removed and ignored. Next: the maintainer's call on announcing the project.
- 2026-10-27: Fixed the rest of what the two reviews found (Sonnet 7–17): a codesign launch failure could end dmx, two errors had no hint, the signature branches had no test, the hard exit for an empty reservation reached the procfs path, the `.sha256` parser was too strict, a symlink member was chmod'd before being rejected, the staged copy was not re-hashed, doctor hid a protocol mismatch, release.py could raise, and the setuid control proved only half of what it claimed. Everything verified: unit 49/49, x86 47/47, and the other five suites green. Next: the maintainer's call on releasing 0.3.3 with the update-path fixes.
- 2026-10-27: Released v0.3.3: the two security defects two independent reviews found in 0.3.2's update path (the downloaded binary was executed before its signature was checked; an update could stop a VM that was booting) and fifteen smaller ones. Verified from GitHub: 0.3.2 updates itself to 0.3.3, the hardened codesign requirement passes on the published binary, selftest 98 MB, containers on arm64, amd64 and 386. Next: the maintainer's call on announcing the project.
- 2026-10-27: Completed the pre-announcement review: fixed guest FUSE file/directory lifetime races, a read-only open mutating host modes, virtqueue address overflow, malformed allowlists, and oversized size/TTL conversions. Added regressions, refreshed README/release docs/help/HANDOFF, and reran the real-VM suites, 24-image matrix and 12 pressure rounds. No idle-memory increase observed (97 MiB before, 94–97 after). Published 0.3.3 still installs, verifies and boots; the new fixes await a patch release before community announcement.
- 2026-10-27: Maintainer authorized the release after documentation cleanup. Preparing v0.3.4 with the six pre-announcement review fixes and their regressions; release notes and install URLs are updated. Community posting remains a separate step.
- 2026-10-27: Completed v0.3.4 qualification after fixing FEX signal-return state and atomic instruction-word decoding. Added a deterministic signal regression and the 100-run Java gate, verified live emulator hashes, and recorded failed controls and the initial candidate-packaging error. All release suites passed; signing and publication remain next.

- 2026-10-27: Published signed/notarized v0.3.4 from 04ef90d. Verified all 14 uploaded/downloaded assets, fresh installation and selftest (97 MiB), update from a running 0.3.3 with VM/data preservation and new guest activation, and arm64/amd64/386 containers. Review, documentation and release are complete; community posting remains the maintainer’s decision.
- 2026-10-27: Java crash cause confirmed and a second FEX defect fixed. All six crash reports match a mixed decode of HotSpot's atomic method-entry patch (fault addresses and registers recomputed exactly). A new fixture fails 18/20 on the old FEX and the signal-only build and passes on the decoder fix, dmx9 and QEMU. FEX also kept running translations of code that changed between decoding and write protection (0/20 on dmx9). `fex-2610-dmx10` rechecks the decoded words once the pages are protected and redecodes; x86test gains both fixtures (53/53), image matrix 24/24, Java 100/100, selftest 96 MiB. Not released. Next: the maintainer's call on a patch release.
- 2026-10-27: Removed dmx10's compile cost: it re-protected already protected pages on every compile (262,144-block storm 318–324 ms against dmx9's 268–270). `fex-2610-dmx11` remembers protected pages until their next invalidation (248–259 ms), passes both fixtures and every suite, and is pinned for v0.3.5 (release notes written; the maintainer asked to release after the tuning). Next: package, sign, publish and verify v0.3.5.
- 2026-10-27: Published signed/notarized v0.3.5 (dmx11) from 610c3c5 at the maintainer's request. Second packaging kept the pin; the local rehearsal, the 14 uploaded and re-downloaded digests, a fresh install (selftest 94 MiB), an update from a running 0.3.4 that kept the VM and data and loaded dmx11 next boot, and arm64/amd64/386 containers all passed. Next: the maintainer's call on the community announcement.
- 2026-10-27: The idle sweep trims the data disk (FITRIM through a new agent call): one Mac's data.img held 5.9 GB for 260 MB of data because blocks freed without online discard (journal replay, e2fsck, a killed VM's lost discards) were never punched. daemontest's `disk_idle_trim` fails on the v0.3.5 guest and passes now (58/58); idle footprint unchanged at 97 MiB. Not released. Next: the maintainer's call on v0.3.6.
- 2026-10-27: v0.3.6 qualified with the idle disk trim: unit 59, selftest 23 (97 MiB, 1123 → 102 MiB in 320 ms), daemon 58, MCP 33, x86 53, Docker 69, sandbox 44, images 24, Java 100. The guest differs from 0.3.5 only in its initramfs (agent). Next: publish and verify v0.3.6.
- 2026-10-27: Published signed/notarized v0.3.6 (idle disk trim) from 14d7866. Second packaging kept the pin; local rehearsal (selftest 97 MiB), the 14 uploaded and re-downloaded digests, a fresh install, an update of a running 0.3.5 (VM and data kept, new guest next boot, idle trim logged in 32 ms) and arm64/amd64/386 containers passed. Next: the maintainer's call on the community announcement.
- 2026-10-27: `dmx tools install` (and so `dmx install`) replaces a `~/.local/bin` link that points at nothing instead of skipping it, and `dmx tools ls` calls such a link broken. On one Mac a deleted temporary DMX_HOME had left `docker` dangling, so after removing Homebrew's docker the install would have left no `docker` at all. Links that still resolve stay untouched. Unit 60/60 (the new test fails on the old code), dockertest 69/69. Not released.
- 2026-10-27: Re-measured dmx alone with the 0.3.0 comparison's protocol (v0.3.6 guest, three rounds, load 1.1–1.4): idle 222 MB, floor 193, idle CPU 0.37 %, 2 GiB held 2389 → 358 MB in 2 s, `docker run` 102 ms, SHA-256 839 ms, all within the 0.3.0 ranges. README notes it; the other engines were not re-measured.
- 2026-10-27: v0.3.7 qualified (dangling docker link fix, README signing section, benchmark re-check; guest byte-identical to 0.3.6): unit 60, selftest 23 (95 MiB, 1123 → 102 MiB in 101 ms), daemon 58, MCP 33, x86 53, Docker 69, sandbox 44, images 24, Java 100. Next: publish and verify v0.3.7.
- 2026-10-27: Published signed/notarized v0.3.7 from b4f9da0. Second packaging kept the pin; local rehearsal (selftest 96 MiB), 14 uploaded and re-downloaded digests, a fresh install (97 MiB), an update of a running 0.3.6 that kept VM, data and the unchanged guest, the published binary replacing a dangling docker link, and arm64/amd64/386 containers passed. Next: the maintainer's call on the community announcement.
- 2026-10-27: `dmx install` failed on another Mac ("launchd did not start the daemon") although launchd ran the daemon. Reproduced here as a race: `launchctl bootout` returns while the old daemon is still exiting (over a second when it powers a VM off), so the immediate bootstrap fails with EIO or loads a job whose socket does not answer yet, and install tried to connect exactly once. With the VM up before each run, 0.3.7 installed 5/10 (all failures `Bootstrap failed: 5: Input/output error`). install now waits until launchd has let go of the job and its process, retries bootstrap on EIO for 5 s and connects for up to 10 s, and its error names the connect errno and launchd's job state: 10/10 with the VM up, 10/10 without. Not released.
- 2026-10-27: v0.3.8 qualified (dmx install waits for launchd; guest byte-identical to 0.3.7): unit 60, selftest 23 (96 MiB, 1123 → 102 MiB in 321 ms), MCP 33, x86 53, Docker 69, sandbox 44, images 24, Java 100. daemontest's first run failed 6 network checks (DNS timeouts, the 64 MB HTTP download, IPv6) while the Mac's DNS switched to Tailscale's resolver mid-run; the rerun under the same network passed 58/58. Next: publish and verify v0.3.8.
- 2026-10-27: Published signed/notarized v0.3.8 from 7f32e3f. Second packaging kept the pin; local rehearsal (selftest 97 MiB), 14 uploaded and re-downloaded digests, a fresh install (96 MiB), an update of a running 0.3.7 (VM, data and unchanged guest kept), the dangling-link replacement and arm64/amd64/386 containers passed. The published binary then ran `dmx install` 5/5 with the VM up on this Mac. Next: the maintainer's call on the community announcement.
- 2026-10-27: Fixed a permanent guest receive stall: a user's Mac lost all guest networking (DNS, TCP) right after a fresh boot until the VM restarted, and daemontest's 6 failed network checks during v0.3.8's qualification were the same bug, not the DNS switch blamed then. With MTU 65520 a 64 KB frame could wait for receive buffers Linux adds only after it receives something (it refills only once more than 32 of the 64 slots are empty; buffers are at least 1536 bytes), and every frame behind it waited too: logged as "head frame 65546 bytes; guest posted 59360 bytes in 38 buffers". The MTU is now 49126, so the largest frame always fits the 32 x 1536 bytes always posted; a frame over it is dropped instead of blocking. Fresh boots with a 1 MiB download each: 0.3.8 stalled 3/300, the fix 0/900 (Fisher p = 0.016). Host to guest 64 MB: 440-467 MB/s (0.3.5-0.3.8: 453-506), memory unchanged; daemontest 58/58 twice, unit 61. Codex (gpt-6-astra) independently ranked the same deadlock first and cited the Linux 6.18 refill and min-buffer code. Not released.
- 2026-10-27: v0.3.9 qualified (MTU 49126 against the receive deadlock; guest byte-identical to 0.3.8): unit 61, selftest 23 (97 MiB), daemon 58 (64 MB at 501 MB/s), MCP 33, x86 53, Docker 69, sandbox 44, images 24, Java 100. The suite's selftest returned 1 GiB in 2062 ms, against 101-423 ms before; three reruns took 314-325 ms with the Mac at load 2.7-3.7, and the change does not touch memory, so it is recorded as an outlier. Next: publish and verify v0.3.9.
- 2026-10-27: Published signed/notarized v0.3.9 from 1051460. The first packaging failed because I had removed the temporary DMX_HOME it reads the guest from, and the release commit was made without the pin; it was amended before any push. Second packaging kept the pin; local rehearsal (selftest 97 MiB), 14 uploaded and re-downloaded digests, a fresh install (97 MiB), an update of a running 0.3.8, the dangling-link replacement and arm64/amd64/386 containers passed, then the published binary started 300 fresh VMs with a 1 MiB download each without a stall. Next: the maintainer's call on the community announcement.
- 2026-10-27: `dmx install` links `~/.docker/run/docker.sock` (Docker Desktop's path) to `~/.dmx/docker.sock`, keeping a socket another engine serves; `dmx uninstall` removes only its own link. A user's tool failed on Docker Desktop's hardcoded paths while the docker CLI worked through the context. Unit test (free, taken, dead and dangling paths); on this Mac `dmx install` made the link, `docker -H unix://~/.docker/run/docker.sock version` answered 29.9.2 and `curl --unix-socket` `_ping` OK. No VM or memory change. Not released.
- 2026-10-27: v0.3.10 qualified (`~/.docker/run/docker.sock` link; guest boot files byte-identical to 0.3.9): unit 62, selftest 23 (96 MiB, 1122 → 101 MiB in 214 ms), daemon 58 (64 MB at 501 MB/s), MCP 33, x86 53, Docker 69, sandbox 44, images 24, Java 100. Next: publish and verify v0.3.10.
- 2026-10-27: Published signed/notarized v0.3.10 from aa061fc. Second packaging kept the pin; local rehearsal (selftest 23/23, 101 MiB) and install.sh from it; 14 uploaded and re-downloaded files byte-identical to the local ones; a fresh install from GitHub (selftest 23/23, 101 MiB, guest v0.3.10 downloaded); `dmx update` of a running 0.3.9 with a container (stop_to_switch, container kept, volume data kept, the unchanged guest not downloaded); arm64, amd64 and 386 (LONG_BIT 32) containers; the published `dmx install` made the link on a free path and replaced a dangling one, and docker and curl `_ping` answered through it. The guest receipt still names v0.3.6 (recorded in Next up). Next: the maintainer's call on the community announcement.
- 2026-10-27: A boot now records the new tag when a release keeps the boot files (the receipt had stayed at v0.3.6 through 0.3.7-0.3.10). Unit 63 (the new test fails without the change); a copy of this Mac's v0.3.6 guest booted with downloads blocked: selftest 23/23 (97 MiB), receipt, `dmx guest` and `dmx doctor` say v0.3.10. Not released.
- 2026-11-05: Diagnosed the repeated local network prompt: test copies at new paths raised it, and an open prompt blocks every copy; updates in place recover in 1 s with no prompt for app and CLI (no product change, `AssociatedBundleIdentifiers` measured and rejected). Added `make localnetupdatetest`; corrected the 0.4.4 note in the repository and, on approval, in the published release body (assets and tag unchanged).
