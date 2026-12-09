# Outcome Resolver — a GenLayer Intelligent Contract

Anyone can ask a **yes/no question about a real-world event** and name the public
source that settles it. Validators fetch that source and apply **one
deterministic rule — no model, no judgement, no tolerance**:

* **evidence string found on the source → YES**
* **evidence string not found → NO**
* **source unreadable → UNDECIDED** (fetch failed, HTTP error, too large, not
  UTF-8, binary, empty page)

On agreement the question settles: `YES`/`NO` resolves it (status `RESOLVED`),
an unreadable source settles it as `UNDECIDED` (status `UNDECIDED`, outcome
`UNDECIDED`). A question can only be resolved while `OPEN` and no later than its
deadline; after the deadline it can only expire (status `EXPIRED`). Resolving an
already-settled question reverts.

There are **no funds in this contract** — nothing is escrowed, paid or refunded
— so there is no way for value to get stuck. No admin keys, no upgrade hooks,
no fees.

## How consensus is used

* **Leader** (`resolve`): GETs the question's `source_url` and applies the rule.
  The evidence is the canonical evidence string stored at creation; the match is
  a substring test on the source body after the same normalization on both sides
  (whitespace collapsed, typographic quotes/dashes folded to ASCII, case
  folded). The result carries the sha256 of the normalized body.
* **Validator**: repeats the read on its own and votes yes only if the leader's
  result is well formed and its canonical tuple is **strictly equal** to its own:
  `(outcome, body_sha256, evidence)`. A leader that forges an outcome, a hash,
  or the evidence is rejected. `UNDECIDED` results agree regardless of reason,
  so two validators that both fail (one gets a 503, the other a timeout) do not
  block each other.
* **Determinism**: consensus agreement uses **exact equality on canonical values
  only — no tolerance anywhere** (the lesson of the Terms Watch rejection, Dec
  2026: a tolerance in agreement lets two different values both become the
  baseline and flips later decisions). There is no LLM in this contract at all,
  so there is no model output to disagree on: the rule is a pure function of
  the fetched bytes. Values are canonicalized before comparison (normalized
  body, normalized evidence stored once at creation), so formatting-only
  differences cannot split consensus.
* **After consensus**, the outcome is deterministic: `YES`/`NO` resolves,
  `UNDECIDED` settles as undecided, `EXPIRED` closes an unanswered question.

## Contract API

| Method | Who | Notes |
| --- | --- | --- |
| `create_question(question, source_url, evidence, deadline)` | anyone | Validates `question` (1–500 chars), `source_url` (plain http(s), public host, ≤300 chars), `evidence` (1–200 chars after normalization), `deadline` (unix seconds, in the future). Returns the question id. Max 10 questions per asker, 1 create/minute/asker, 500 total. |
| `resolve(question_id)` | anyone, `OPEN` only | Only up to and including the deadline (later reverts `[TOO_LATE]` — call `expire()` instead). Runs the consensus read; returns the outcome (`YES` / `NO` / `UNDECIDED`, `evidence`, `reason`, `body_sha256`, `resolved_at`). |
| `expire(question_id)` | anyone, `OPEN` only | Only after the deadline (earlier reverts `[TOO_EARLY]`). Sets status `EXPIRED`, outcome stays `NONE`. |
| `get_question(question_id)` | view | Full question record, incl. canonical `evidence`, `deadline`, `resolved_at`, `last_reason`, `last_body_sha256`. |
| `question_count()` | view | Number of questions asked. |
| `list_questions(offset, limit)` | view | All questions, paged (limit capped at 50). |
| `questions_of_asker(asker)` | view | `OPEN` questions of an asker. |
| `get_stats()` | view | Question count, per-status counts, resolve/expire counts. |
| `get_config()` | view | All limits and accepted values. |

## Repo layout

```
contracts/outcome_resolver.py              # the contract (no-arg constructor)
tests/direct/                              # direct-mode tests (genlayer-test + pytest)
tests/fixtures/                            # synthetic source pages (yes / no / case / curly / empty)
scripts/deploy-seed-studionet.mjs          # deploy + seed a demo question on Studionet
docs/design.md                             # design, consensus, and the determinism argument
docs/sources.md                            # source and evidence rules, fixture provenance
deployments/                               # studionet.json is written here by the deploy script
```

## Tests

```sh
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt   # genlayer-test==0.29.2, pytest>=8
.venv/bin/pytest -q
```

The suite (67 tests) covers create validation (bad question / URL / evidence /
deadline, per-asker limit, create interval), create (returned id and fields,
http URLs allowed, count/list pagination, `questions_of_asker`), resolve `YES`
(evidence found, case-insensitive match, evidence normalized at creation,
resolve by any caller), resolve `NO` (evidence absent, deterministic body
hash), resolve `UNDECIDED` (all seven unreadable reasons, and `UNDECIDED` is
final), resolve errors (unknown id, double-resolve, after-deadline, at the
deadline second, on an expired question), expire (too early, after deadline,
on a resolved question, unknown id), views/stats, and strict-equality
consensus helpers (unit-tested directly, incl. hash/evidence/outcome
mismatches, `UNDECIDED` agreement regardless of reason, and all malformed
results).

**Verification done in this environment (2026-12-09): `pytest -q` → 67 passed,
0 failed** (venv with genlayer-test 0.29.2 + pytest 9.2.0). The suite runs
direct-mode only; nothing was submitted anywhere. One bug was found and fixed
by the suite itself: `gl.message.sender_address` is a plain `str` (no
`.as_hex`) when a test pranks with a raw hex string, so the contract now
normalizes the sender through `_sender()` / `_sender_hex()`.

## Deploy (Studionet)

```sh
npm install
DRY_RUN=1 node scripts/deploy-seed-studionet.mjs   # print the plan, touch nothing
node scripts/deploy-seed-studionet.mjs             # deploy + seed a demo question
RESOLVE=1 node scripts/deploy-seed-studionet.mjs   # also run resolve(<question id>) once
```

The demo question asks "Does example.com say 'Example Domain'?"
(`SOURCE_URL=https://example.com`, `EVIDENCE=Example Domain`,
`DEADLINE_DAYS=7`) on a throwaway key funded by the Studionet faucet. It
resolves `YES` any time before its deadline — there is nothing to wait for.
For a real question, run with `PRIVATE_KEY` set to an account holding test
GEN. State is saved to `deployments/studionet.json`; re-running reuses the
saved contract and question.

You can also deploy from GenLayer Studio: upload
`contracts/outcome_resolver.py` (the constructor takes no arguments), then call
`create_question` from the contract page.

**Deploy status in this environment (2026-12-09): NOT deployed** (local build
and direct-mode tests only, per instructions).

## Limits, stated honestly

- **The source is asker-chosen and public.** A source the asker controls can say
  anything, so a resolution only means something if the asker and the audience
  accept the source. Pick a source you do not control (a news page, a public
  status page, a feed). See `docs/sources.md`.
- **UNDECIDED is final.** A source that is down when `resolve()` runs ends the
  question — there is no re-check. Check the source is reachable before calling
  `resolve()` (fetch the URL yourself first). v2 direction: let `UNDECIDED`
  leave the question `OPEN` for a later re-resolve, like an unreadable check
  in Proof-of-Delivery.
- **The deadline is a hard cutoff for resolution.** After it, the question can
  only expire. Ask with enough slack, and resolve well before the deadline.
- **Evidence is a substring test.** The evidence string must appear contiguously
  in the raw source text (HTML markup can split a phrase across tags). Pick a
  short, distinctive string — a headline, a status word, a number.
- **A settled question never re-opens.** `RESOLVED`, `UNDECIDED` and `EXPIRED`
  are all final. If the source changes its mind afterwards, ask a new question.
