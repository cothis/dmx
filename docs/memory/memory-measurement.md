# Guest memory measurement and reclaim

Moved from `docs/memory.md` (index) on 2026-12-06 to keep the index near 12 KB. Entries are verbatim.

- `guest_used_mb` from `MemAvailable` overstates use; use `total - free - buffers - cached + shmem`. Intermediate
  balloon growth is not successful reclaim: wait for balloon state and footprint recovery. Unplug virtio-mem surplus
  before ballooning.
