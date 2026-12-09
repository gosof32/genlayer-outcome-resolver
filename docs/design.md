# Outcome Resolver — design

## What it is

A yes/no question about a real-world event, settled by validator consensus
against a public source the asker names. Anyone can ask; anyone can call
`resolve()`; anyone can call `expire()`. There are no funds in the contract —
no escrow, no payments, no refunds — so the only thing at stake is the recorded
answer.

A question record:

| Field | Meaning |
| --- | --- |
| `asker` | who asked (an address) |
| `question` | the yes/no question, 1–500 chars |
| `source_url` | public http(s) page or feed that settles it, ≤300 chars |
| `evidence` | the canonical evidence string, 1–200 chars, normalized once at creation |
| `deadline` | unix seconds; resolution is allowed up to and including this second |
| `status` | `OPEN`, `RESOLVED`, `UNDECIDED`, `EXPIRED` |
| `outcome` | `NONE`, `YES`, `NO`, `UNDECIDED` |
| `created_at`, `resolved_at` | ISO times; `resolved_at` is set when the question leaves `OPEN` |
| `last_reason`, `last_body_sha256` | the resolve read's reason and body hash, for audit |

## Lifecycle

```
create_question ──► OPEN ── resolve() ──► RESOLVED (YES / NO)
                    │                     └─► UNDECIDED (source unreadable)
                    └── expire() ──► EXPIRED (after the deadline, outcome NONE)
```

`RESOLVED`, `UNDECIDED` and `EXPIRED` are all final. Resolving or expiring a
non-`OPEN` question reverts (`[FINAL]`). Resolving after the deadline reverts
(`[TOO_LATE]` — call `expire()` instead). Expiring before the deadline reverts
(`[TOO_EARLY]`).

## The one rule

`resolve()` fetches `source_url` once (raw `GET`, no rendering, no model) and
applies exactly one deterministic rule to the bytes:

1. Fetch fails, HTTP status is not 200, body is over 256 KiB, body is not
   strict UTF-8, body contains a NUL byte, or body is empty after stripping
   → **UNDECIDED**.
2. Otherwise the body is normalized (LF line ends, each line trimmed, blank
   lines dropped) and hashed (sha256). The canonical evidence string is
   searched as a **case-insensitive substring** of the normalized body
   (whitespace collapsed, typographic quotes/dashes folded to ASCII, case
   folded on both sides).
3. Found → **YES**. Not found → **NO**.

The evidence string is normalized **once at creation** and stored canonical,
so a caller that types extra spaces or curly quotes cannot split consensus:
every validator matches against the same stored string.

## Consensus, and why it cannot split

The leader's read returns a result dict:

```json
{"outcome": "YES|NO|UNDECIDED", "evidence": "<canonical evidence or ''>",
 "body_sha256": "<sha256 of the normalized body or ''>",
 "reason": "ok|fetch_failed|http_error|too_large|not_utf8|binary|empty_page",
 "http_status": 200}
```

Each validator repeats the read on its own copy of the source and votes yes
only if:

- the leader's result is **well formed** (right keys, `outcome` in
  `YES|NO|UNDECIDED`, `reason` in the known set, `body_sha256` a 64-hex digest
  whenever the outcome is not `UNDECIDED`, `evidence` present exactly when the
  outcome is `YES`, `http_status` a real int), and
- the canonical tuple is **strictly equal** to its own:
  `(outcome, body_sha256, evidence)`.

`UNDECIDED` results agree regardless of reason — one validator's timeout and
another's 503 are the same answer ("we could not read the source"), so a
flaky source does not deadlock consensus.

### The determinism argument (Terms Watch lesson)

The Terms Watch project was rejected because a decimal tolerance in consensus
let two different baselines both count as agreement, which flipped later
material-change decisions. This contract applies the fix as a design rule:

- **Exact equality only.** There is no tolerance, no rounding, no "close
  enough" anywhere in `_agree` or in the evidence comparison.
- **Canonical values only.** The body is normalized before hashing; the
  evidence is normalized before storing and before matching. Formatting-only
  differences (extra spaces, curly vs straight quotes, `\r\n` vs `\n`) cannot
  produce two different canonical values from the same source.
- **No LLM anywhere.** Unlike Proof-of-Delivery's text sources, this contract
  never asks a model anything. The rule is a pure function of the fetched
  bytes: the same bytes always give the same outcome, the same hash, the same
  evidence. The only nondeterminism is the fetch itself, and that is exactly
  what `run_nondet_unsafe` + exact-equality consensus exists to handle: if
  validators see different bytes (a page that changed between fetches), their
  body hashes differ and they disagree — which is the correct answer, not a
  bug. A changed page should not silently produce agreement.

### What can still disagree (honestly)

- **The page changes between the leader's fetch and a validator's fetch.**
  Then the hashes differ and consensus fails. This is inherent to web sources
  and is the safe failure: no answer is recorded rather than a wrong one.
  Mitigation: resolve sources that change slowly (a published article, a
  status page), not a live ticker.
- **The source is down at resolve time.** Then every validator reads
  `UNDECIDED` and the question settles as `UNDECIDED` — final. This is the
  sharpest edge in v1 (see README "Limits"): check the source is reachable
  before calling `resolve()`.
- **The asker controls the source.** A source the asker controls can say
  anything, so the answer is only as trustworthy as the source. This contract
  deliberately does not try to judge sources; it records what the named source
  said. Pick a source you do not control.

## Anti-spam limits

Max 500 questions in the registry, max 10 per asker, one create per minute per
asker. These mirror Proof-of-Delivery's limits and exist only to bound storage
growth; the contract holds no funds, so there is nothing else to protect.

## Why no LLM

Proof-of-Delivery needs a model because "did the provider deliver?" is a
judgement call over a page. "Does this exact string appear on this page?" is
not a judgement call — it is a substring test. Using a model for it would add
a whole class of disagreement (different phrasings, different quotes) for zero
benefit. The strongest determinism guarantee is to not have a model in the
loop at all.
