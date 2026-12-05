# Guest network, DNS and relays

Moved from `docs/memory.md` (index) on 2026-12-04 to keep the index under 15 KB. Entries are verbatim.

- 2026-11-12: Closing an owning connection can invalidate raw-fd cancellation and HTTP code outside that connection's frame reader. Audit every raw-fd user when adding an EOF/error close, and force descriptor reuse in an isolated process to verify the cancellation path too.
- 2026-11-12: On this Mac a blocking Unix stream remained blocked with `send(MSG_DONTWAIT)`;
  set `O_NONBLOCK` on the UDP relay stream and poll EAGAIN in its reply reader. Check that
  close actually drains flows, not just that an asynchronous close method returns.
- 2026-11-05: A fix on one path says nothing about the retry path beside it. The AAAA rule covered UDP; a reply
  over 512 bytes sent glibc to TCP, which went elsewhere, and only names with long answers hit it, so PyPI passed and
  S3 failed. When a client has a fallback, test the fallback too, with a name large enough to take it.
- 2026-11-04: "It works here" says little when the failure depends on the network. A diagnostic the
  affected Mac could run settled what no test here could, and a real client on the failing path matters:
  `pip` and `getaddrinfo` on glibc hid a failure that musl turns fatal. Compare clients on that path.
- 2026-10-27: Confirm a cause with a diagnostic before writing its fix. For the guest network stall I first wrote
  a change that moved mDNSResponder calls off the network queue, on a guess; a diagnostic build then logged the
  real cause (a receive-buffer deadlock), and the guess was reverted unshipped. Log the suspected state at the
  moment of failure, reproduce it, then fix.
- 2026-10-27: A suite failure is not "the environment" until something shows it. daemontest lost 6 network
  checks during v0.3.8's qualification; I blamed a DNS switch, a rerun passed, and I shipped. The same stall
  then hit a user's Mac: a 1-in-100 receive deadlock at boot (64 KB frames vs. the 32 x 1536 bytes of
  buffers Linux always keeps posted). Loop the failing step in isolation (here 300 fresh boots) before
  calling a failure environmental, and keep the first failure in the record either way.
- Guest agent: control and exec must use separate vsock connections, or you get `Broken pipe`. (Moved from the index on 2026-12-06.)
