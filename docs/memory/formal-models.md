# Formal models (TLA+ specs, correspondence tables)

Moved from `docs/memory.md` (index) on 2026-12-05 to keep the index near 12 KB. Entries are verbatim.

- 2026-12-02: Formal correspondence tables name code by declaration (`path::Type.member`), never by line
  range; `make formalcheck` rejects line numbers and missing names. When it fails, decide drift (update the
  table/model) versus a real bug before editing, and never weaken a frozen property to pass. Its name lookup
  ignores comments and strings; add a fixture to `formal/test_check_correspondence.py` for each new miss.

- 2026-10-29: Frozen formal properties can still be made tautological by ghost updates tied
  to a fix selector. Observe actual bindings/events and mutate guards, ownership, atomicity,
  error paths and replay independently. A progress test must assert before teardown supplies
  its wakeup; destructive FD reuse needs a child, not only suite serialization. Check newly
  added fallible work both before and after a transaction's first side effect.
