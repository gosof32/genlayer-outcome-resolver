# Changelog

All notable changes to this project will be documented in this file.

## Unreleased

## v0.1.0 — 2026-12-09

Initial build (local only — not deployed, not submitted anywhere).

- `contracts/outcome_resolver.py`: `OutcomeResolver` — anyone can ask a yes/no
  question about a real-world event and name the public source that settles it.
  `create_question` (question 1–500 chars, http(s) source URL, evidence 1–200
  chars normalized once at creation, deadline as unix seconds in the future),
  `resolve` (consensus read, OPEN only, up to and including the deadline),
  `expire` (OPEN only, after the deadline), views `get_question`,
  `question_count`, `list_questions`, `questions_of_asker`, `get_stats`,
  `get_config`. No funds anywhere in the contract: no escrow, no payments, no
  refunds. No constructor args.
- Consensus: leader fetches the source and applies ONE deterministic rule —
  evidence found means YES, absent means NO, unreadable source means UNDECIDED.
  Validators must agree on strict equality of `(outcome, body_sha256,
  evidence)`; UNDECIDED agrees regardless of reason. NO LLM anywhere in the
  contract, so there is no model output to disagree on. NO tolerance anywhere
  in agreement (Terms Watch lesson).
- `tests/direct/`: direct-mode suite (create validation, YES/NO/UNDECIDED
  resolve paths incl. all seven unreadable reasons, resolve/expire errors,
  consensus unit tests incl. hash/evidence/outcome mismatches and malformed
  results, views/stats). Fixtures: synthetic source pages (yes / no /
  all-caps / curly quotes / empty).
- `scripts/deploy-seed-studionet.mjs`: deploy + seed a demo question on
  Studionet (dry-run plan mode, throwaway-key funding, state in
  `deployments/studionet.json`). Demo question: "Does example.com say
  'Example Domain'?" — resolves YES any time before its deadline.

Verification done in this environment (2026-12-09):

- `python3 -m py_compile contracts/outcome_resolver.py` — passed.
- `node --check scripts/deploy-seed-studionet.mjs` — passed.
- `pytest -q` (venv, genlayer-test 0.29.2 + pytest 9.2.0) — **67 passed, 0 failed**.
  One bug was found and fixed by the suite itself: `gl.message.sender_address`
  is a plain `str` (no `.as_hex`) when a test pranks with a raw hex string, so
  the contract normalizes the sender through `_sender()` / `_sender_hex()`.
- `DRY_RUN=1 node scripts/deploy-seed-studionet.mjs` — passed (plan printed).

Deploy status in this environment (2026-12-09): NOT deployed (local build and
direct-mode tests only, per instructions). Deploy from GenLayer Studio: upload
`contracts/outcome_resolver.py` (no constructor args) and call
`create_question` from the contract page, or run the deploy script.
