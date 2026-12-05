#!/usr/bin/env python3
"""Refuse to rebuild or re-sign a dmx binary while a process is running from it.

`make build` (and so `make kernel`, `qemu`, `fex`) re-signs .build/release/dmx in place. Doing that
under a running build VM slowed its builds about 30-fold (kernel: 1 h 52 min unfinished, 3.5 min alone;
2026-11-20). Wait for the run to finish or stop it; there is no override.

usage: check-dmx-idle.py <path to dmx binary>
"""
import os
import subprocess
import sys


def running_from(binary: str, listing: str):
    """pids in a `ps -axo pid=,comm=` listing whose executable is `binary`."""
    target = os.path.realpath(binary)
    found = []
    for line in listing.splitlines():
        pid, _, comm = line.strip().partition(" ")
        if pid.isdigit() and int(pid) != os.getpid() and comm.strip() and os.path.realpath(comm.strip()) == target:
            found.append(pid)
    return found


def main(argv) -> int:
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    listing = subprocess.run(["ps", "-axo", "pid=,comm="], capture_output=True, text=True, check=True).stdout
    pids = running_from(argv[1], listing)
    if pids:
        print(f"check-dmx-idle: {argv[1]} is running (pid {', '.join(pids)}); building now would re-sign it under the "
              "running VM and slow it about 30-fold. Wait for it to finish (a build VM: its make/python3 build script), "
              "or stop a leftover one (`dmx stop`, or kill the pid), then run make again.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
