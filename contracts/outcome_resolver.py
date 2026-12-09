# v0.1.0
# { "Depends": "py-genlayer:1jb45aa8ynh2a9c9xn3b7qqh8sm5q93hwfp7jqmwsfhh8jpz09h6" }
"""
Outcome Resolver: anyone can ask a yes/no question about a real-world event and
name the public source that settles it. Validators fetch that source and apply ONE
deterministic rule — no model, no judgement, no tolerance:

* source unreadable          -> UNDECIDED (fetch failed, HTTP error, too large,
                                            not UTF-8, binary, empty page)
* evidence string found      -> YES
* evidence string not found  -> NO

On agreement the question settles: YES/NO resolves it (status RESOLVED), an
unreadable source settles it as UNDECIDED (status UNDECIDED, outcome UNDECIDED).
A question can only be resolved while OPEN and no later than its deadline; after
the deadline it can only expire (status EXPIRED). Resolving an already-settled
question reverts. There are no funds in this contract — nothing is escrowed, paid
or refunded — so there is no way for value to get stuck.

How consensus is used
---------------------
* Leader (resolve): GETs the question's source_url and applies the rule above.
  The evidence is the canonical evidence string stored at creation; the match is
  a substring test on the source body after the same normalization on both sides
  (whitespace collapsed, typographic quotes/dashes folded to ASCII, case folded).
  The result carries the sha256 of the normalized body.
* Validator (custom, gl.vm.run_nondet_unsafe): repeats the read on its own and
  votes yes only if the leader's result is well formed and its canonical tuple
  is STRICTLY EQUAL to its own: (outcome, body_sha256, evidence). A leader that
  forges an outcome, a hash, or the evidence is rejected. UNDECIDED results agree
  regardless of reason, so two validators that both fail (one gets a 503, the
  other a timeout) do not block each other.
* Determinism (Terms Watch lesson, Dec 2026): consensus agreement uses EXACT
  equality on canonical values only. There is NO tolerance anywhere in _agree or
  in the evidence comparison — a validator that sees a different body hash or a
  different outcome disagrees. There is no LLM in this contract at all, so there
  is no model output to disagree on: the rule is a pure function of the fetched
  bytes. Values are canonicalized before comparison (normalized body, normalized
  evidence), so formatting-only differences cannot split consensus.

Known limitations (read docs/design.md): the source is asker-chosen and public.
A source the asker controls can say anything, so a resolution only means
something if the asker and the audience accept the source — pick a source you do
not control (a news page, a public status page, a feed). UNDECIDED is final: a
source that is down when resolve() runs ends the question, so check the source
is reachable before calling resolve(). The deadline is a hard cutoff for
resolution: after it, the question can only expire.
"""
import json
import re
import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from genlayer import *


# ---------------------------------------------------------------- constants

Q_OPEN = "OPEN"
Q_RESOLVED = "RESOLVED"
Q_UNDECIDED = "UNDECIDED"
Q_EXPIRED = "EXPIRED"
QUESTION_STATUSES = (Q_OPEN, Q_RESOLVED, Q_UNDECIDED, Q_EXPIRED)

O_NONE = "NONE"
O_YES = "YES"
O_NO = "NO"
O_UNDECIDED = "UNDECIDED"
OUTCOMES = (O_NONE, O_YES, O_NO, O_UNDECIDED)

MAX_QUESTIONS = 500
MAX_QUESTIONS_PER_ASKER = 10
MIN_CREATE_INTERVAL_S = 60  # per asker: one new question per minute
MAX_QUESTION_LEN = 500
MAX_EVIDENCE_LEN = 200
MAX_URL_LEN = 300
MAX_BODY_BYTES = 262_144

URL_RE = re.compile(r"^https?://([A-Za-z0-9.-]+)(/[^\s<>\"'\\@#]*)?$")
HOST_RE = re.compile(r"^(?=.{4,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
RESULT_KEYS = ("outcome", "evidence", "body_sha256", "reason", "http_status")

REASONS = (
    "ok", "fetch_failed", "http_error", "too_large", "not_utf8", "binary", "empty_page",
)

ADDRESS_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")


# ---------------------------------------------------------------- storage


@allow_storage
@dataclass
class Question:
    asker: Address
    question: str
    source_url: str
    evidence: str  # canonical evidence string (normalized once at creation)
    deadline: u256  # unix seconds; resolution is allowed up to and including this second
    status: str
    outcome: str
    created_at: str  # ISO time the question was asked
    resolved_at: str  # ISO time the question left OPEN (resolve or expire), "" while OPEN
    last_reason: str  # reason of the last (only) resolve read, "" until resolved
    last_body_sha256: str  # sha256 of the normalized source body at resolve time


# ---------------------------------------------------------------- pure helpers: time


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(ts: datetime) -> str:
    return ts.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _sender() -> Address:
    """gl.message.sender_address as a real Address. Direct-mode pranks with a raw
    hex string leave it a plain str, which has no .as_hex — normalize it."""
    s = gl.message.sender_address
    return s if hasattr(s, "as_hex") else Address(str(s))


def _sender_hex() -> str:
    return _sender().as_hex.lower()


def _from_iso(value: str) -> datetime:
    ts = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


# ---------------------------------------------------------------- pure helpers: text


def _norm(text: str) -> str:
    """Whitespace collapsed, typographic quotes/dashes/spaces folded to ASCII. Case kept."""
    t = str(text or "")
    for a, b in (("\u2018", "'"), ("\u2019", "'"), ("\u201b", "'"), ("\u2032", "'"), ("\u201c", '"'),
                 ("\u201d", '"'), ("\u2013", "-"), ("\u2014", "-"), ("\u2011", "-"), ("\u2212", "-"),
                 ("\u00a0", " "), ("\u2009", " "), ("\u202f", " "), ("\u200b", ""), ("\ufeff", "")):
        t = t.replace(a, b)
    return " ".join(t.split())


def _normalize_body(text: str) -> str:
    """Canonical form that is hashed: LF line ends, each line trimmed, blank lines dropped."""
    if text.startswith("\ufeff"):
        text = text[1:]
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    kept = [ln.strip() for ln in lines]
    return "\n".join(ln for ln in kept if ln)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _decode(body: bytes):
    """Bytes -> (text | None, reason). Strict UTF-8, one leading BOM removed, no NUL bytes."""
    if body is None:
        return None, "fetch_failed"
    if len(body) > MAX_BODY_BYTES:
        return None, "too_large"
    try:
        text = bytes(body).decode("utf-8")
    except Exception:
        return None, "not_utf8"
    if text.startswith("\ufeff"):
        text = text[1:]
    if "\x00" in text:
        return None, "binary"
    return text, ""


# ---------------------------------------------------------------- input validation


def _check_url(url) -> str:
    u = str(url or "").strip()
    if len(u) > MAX_URL_LEN:
        raise gl.vm.UserError(f"[INVALID] source_url is too long (max {MAX_URL_LEN})")
    m = URL_RE.match(u)
    if m is None:
        raise gl.vm.UserError("[INVALID] source_url must be a plain http(s) URL")
    host = m.group(1).lower()
    if HOST_RE.match(host) is None:
        raise gl.vm.UserError("[INVALID] source_url must use a public host name")
    return u


def _clean_question(raw) -> str:
    s = " ".join(str(raw or "").split())
    if not (1 <= len(s) <= MAX_QUESTION_LEN):
        raise gl.vm.UserError(f"[INVALID] question must be 1-{MAX_QUESTION_LEN} characters")
    return s


def _clean_evidence(raw) -> str:
    """Normalized once at creation and stored: every validator matches against this
    exact canonical string, so a caller that types extra spaces or curly quotes
    cannot split consensus."""
    s = _norm(raw)
    if not (1 <= len(s) <= MAX_EVIDENCE_LEN):
        raise gl.vm.UserError(f"[INVALID] evidence must be 1-{MAX_EVIDENCE_LEN} characters")
    return s


def _check_deadline(raw, now_unix: int) -> int:
    if isinstance(raw, bool):
        raise gl.vm.UserError("[INVALID] deadline must be unix seconds in the future")
    try:
        d = int(raw)
    except Exception:
        raise gl.vm.UserError("[INVALID] deadline must be unix seconds in the future")
    if d <= now_unix:
        raise gl.vm.UserError("[INVALID] deadline must be in the future")
    return d


# ---------------------------------------------------------------- non-deterministic reads


def _result(outcome: str, evidence: str = "", body_sha256: str = "",
            reason: str = "", http_status: int = 0) -> dict:
    return {"outcome": outcome, "evidence": evidence, "body_sha256": body_sha256,
            "reason": reason, "http_status": int(http_status)}


def _get(url: str):
    """(http_status, body bytes | None). Network errors -> (0, None)."""
    try:
        resp = gl.nondet.web.get(url, headers={"User-Agent": "genlayer-outcome-resolver/0.1",
                                               "Accept": "text/html, application/atom+xml, "
                                                         "application/xml, text/xml, */*"})
    except Exception:
        return 0, None
    status = getattr(resp, "status", None) or getattr(resp, "status_code", 0) or 0
    return int(status), resp.body


def _read_source(q: Question) -> dict:
    """The ONE deterministic rule. Fetch the source and test the canonical evidence
    string against the normalized body (case-insensitive substring). Unreadable
    source -> UNDECIDED; evidence found -> YES; evidence absent -> NO."""
    status, body = _get(q.source_url)
    if status == 0:
        return _result(O_UNDECIDED, reason="fetch_failed")
    if status != 200:
        return _result(O_UNDECIDED, reason="http_error", http_status=status)
    text, err = _decode(body)
    if text is None:
        return _result(O_UNDECIDED, reason=err, http_status=status)
    if not text.strip():
        return _result(O_UNDECIDED, reason="empty_page", http_status=status)
    digest = _sha(_normalize_body(text))
    hay = _norm(text).lower()
    needle = q.evidence.lower()
    if needle in hay:
        return _result(O_YES, evidence=q.evidence, body_sha256=digest, reason="ok",
                       http_status=status)
    return _result(O_NO, body_sha256=digest, reason="ok", http_status=status)


def _well_formed(r) -> bool:
    if not isinstance(r, dict):
        return False
    for k in RESULT_KEYS:
        if k not in r:
            return False
    if r["outcome"] not in OUTCOMES or r["outcome"] == O_NONE or r["reason"] not in REASONS:
        return False
    if not isinstance(r["evidence"], str) or not isinstance(r["body_sha256"], str):
        return False
    if not isinstance(r["http_status"], int) or isinstance(r["http_status"], bool):
        return False
    if r["outcome"] == O_UNDECIDED:
        return r["evidence"] == "" and r["body_sha256"] == ""
    if re.fullmatch(r"[0-9a-f]{64}", r["body_sha256"]) is None:
        return False
    if r["outcome"] == O_YES:
        return bool(r["evidence"])
    # NO carries no evidence
    return r["evidence"] == ""


def _canonical(r: dict) -> tuple:
    """The values consensus must agree on EXACTLY. No tolerance anywhere: a different
    outcome, body hash or evidence string is a disagreement."""
    return (r["outcome"], r["body_sha256"], r["evidence"])


def _agree(theirs, mine: dict) -> bool:
    """Validator rule: strict equality on the canonical tuple of a well-formed
    result. UNDECIDED agrees regardless of reason."""
    if not _well_formed(theirs):
        return False
    if theirs["outcome"] == O_UNDECIDED or mine["outcome"] == O_UNDECIDED:
        return theirs["outcome"] == mine["outcome"]
    return _canonical(theirs) == _canonical(mine)


# ---------------------------------------------------------------- contract


class OutcomeResolver(gl.Contract):
    total_questions: u256
    questions: TreeMap[str, Question]
    asker_questions: TreeMap[str, str]  # lowercase asker hex -> JSON list of question ids
    last_create_at: TreeMap[str, str]  # lowercase asker hex -> iso time of its last create
    stats: TreeMap[str, u256]

    def __init__(self):
        self.total_questions = u256(0)

    # ----- internals

    def _bump(self, key: str, n: int = 1) -> None:
        self.stats[key] = u256(int(self.stats.get(key, u256(0))) + n)

    def _question(self, qid: int) -> Question:
        q = self.questions.get(str(qid))
        if q is None:
            raise gl.vm.UserError("[NOT_FOUND] unknown question")
        return q

    def _ids(self, key: str) -> list:
        return json.loads(self.asker_questions.get(key, "[]"))

    def _set_ids(self, key: str, ids: list) -> None:
        self.asker_questions[key] = json.dumps(ids)

    # ----- asker writes

    @gl.public.write
    def create_question(self, question: str, source_url: str, evidence: str,
                        deadline: int) -> int:
        """Ask a yes/no question about a real-world event and name the public source
        that settles it. Returns the question id. The deadline (unix seconds) must be
        in the future; resolution is allowed up to and including that second."""
        asker = _sender()
        q_text = _clean_question(question)
        url = _check_url(source_url)
        ev = _clean_evidence(evidence)
        now = _now()
        dl = _check_deadline(deadline, int(now.timestamp()))
        if int(self.total_questions) >= MAX_QUESTIONS:
            raise gl.vm.UserError(f"[LIMIT] the registry holds at most {MAX_QUESTIONS} questions")
        key = asker.as_hex.lower()
        last = self.last_create_at.get(key, "")
        if last and now < _from_iso(last) + timedelta(seconds=MIN_CREATE_INTERVAL_S):
            raise gl.vm.UserError(f"[TOO_SOON] one new question per {MIN_CREATE_INTERVAL_S} seconds per asker")
        mine = self._ids(key)
        if len(mine) >= MAX_QUESTIONS_PER_ASKER:
            raise gl.vm.UserError(f"[LIMIT] at most {MAX_QUESTIONS_PER_ASKER} questions per asker")
        qid = int(self.total_questions) + 1
        now_iso = _iso(now)
        self.total_questions = u256(qid)
        self.questions[str(qid)] = Question(
            asker=asker, question=q_text, source_url=url, evidence=ev, deadline=u256(dl),
            status=Q_OPEN, outcome=O_NONE, created_at=now_iso, resolved_at="",
            last_reason="", last_body_sha256="",
        )
        mine.append(qid)
        self._set_ids(key, mine)
        self.last_create_at[key] = now_iso
        self._bump("questions")
        return qid

    # ----- resolve (anyone)

    @gl.public.write
    def resolve(self, question_id: int) -> dict:
        """Anyone may call, OPEN only, up to and including the deadline. Validators
        fetch the source and apply the one deterministic rule; on agreement the
        question settles: YES/NO -> RESOLVED, unreadable source -> UNDECIDED."""
        q = self._question(question_id)
        if q.status != Q_OPEN:
            raise gl.vm.UserError(f"[FINAL] question is {q.status}; only OPEN questions can be resolved")
        now = _now()
        if int(now.timestamp()) > int(q.deadline):
            raise gl.vm.UserError("[TOO_LATE] deadline passed; call expire() instead")

        def leader_fn() -> dict:
            return _read_source(q)

        def validator_fn(leader_res) -> bool:
            if not isinstance(leader_res, gl.vm.Return):
                return False
            return _agree(leader_res.calldata, _read_source(q))

        reading = gl.vm.run_nondet_unsafe(leader_fn, validator_fn)
        return self._apply(question_id, q, reading, now, _sender_hex())

    def _apply(self, qid: int, q: Question, r: dict, now: datetime, caller: str) -> dict:
        now_iso = _iso(now)
        outcome = r["outcome"]
        q.last_reason = r["reason"]
        q.last_body_sha256 = r["body_sha256"]
        q.resolved_at = now_iso
        if outcome == O_UNDECIDED:
            q.status = Q_UNDECIDED
            q.outcome = O_UNDECIDED
            self._bump("resolves_undecided")
        else:
            q.status = Q_RESOLVED
            q.outcome = outcome
            self._bump("resolves_yes" if outcome == O_YES else "resolves_no")
        self._bump("resolves")
        return {"question_id": int(qid), "status": q.status, "outcome": q.outcome,
                "evidence": r["evidence"], "reason": r["reason"],
                "body_sha256": r["body_sha256"], "http_status": int(r["http_status"]),
                "resolved_at": now_iso, "resolved_by": caller}

    # ----- expire (anyone)

    @gl.public.write
    def expire(self, question_id: int) -> dict:
        """Anyone may call; if OPEN and the deadline has passed, the question becomes
        EXPIRED (outcome stays NONE). Before the deadline this reverts."""
        q = self._question(question_id)
        if q.status != Q_OPEN:
            raise gl.vm.UserError(f"[FINAL] question is {q.status}; only OPEN questions can expire")
        now = _now()
        if int(now.timestamp()) <= int(q.deadline):
            raise gl.vm.UserError("[TOO_EARLY] deadline has not passed yet")
        q.status = Q_EXPIRED
        q.resolved_at = _iso(now)
        self._bump("expires")
        return {"question_id": int(question_id), "status": q.status, "outcome": q.outcome,
                "resolved_at": q.resolved_at}

    # ----- views

    def _view(self, qid: int, q: Question) -> dict:
        return {
            "id": qid,
            "asker": q.asker.as_hex.lower(),
            "question": q.question,
            "source_url": q.source_url,
            "evidence": q.evidence,
            "deadline": int(q.deadline),
            "status": q.status,
            "outcome": q.outcome,
            "created_at": q.created_at,
            "resolved_at": q.resolved_at,
            "last_reason": q.last_reason,
            "last_body_sha256": q.last_body_sha256,
        }

    @gl.public.view
    def get_question(self, question_id: int) -> dict:
        return self._view(question_id, self._question(question_id))

    @gl.public.view
    def question_count(self) -> int:
        return int(self.total_questions)

    @gl.public.view
    def list_questions(self, offset: int, limit: int) -> list:
        total = int(self.total_questions)
        start = max(1, int(offset) + 1)
        end = min(total, int(offset) + max(0, min(int(limit), 50)))
        return [self._view(i, self.questions[str(i)]) for i in range(start, end + 1)]

    @gl.public.view
    def questions_of_asker(self, asker: str) -> list:
        """OPEN questions of `asker`."""
        key = str(asker or "").strip().lower()
        if ADDRESS_RE.match(key) is None:
            raise gl.vm.UserError("[INVALID] asker must be 0x + 40 hex characters")
        out = []
        for i in self._ids(key):
            q = self.questions[str(i)]
            if q.status == Q_OPEN:
                out.append(self._view(i, q))
        return out

    @gl.public.view
    def get_stats(self) -> dict:
        counts = {}
        for i in range(1, int(self.total_questions) + 1):
            q = self.questions[str(i)]
            counts[q.status] = counts.get(q.status, 0) + 1
        out = {"questions": int(self.total_questions), "by_status": counts}
        for k in ("resolves", "resolves_yes", "resolves_no", "resolves_undecided", "expires"):
            out[k] = int(self.stats.get(k, u256(0)))
        return out

    @gl.public.view
    def get_config(self) -> dict:
        return {"max_questions": MAX_QUESTIONS,
                "max_questions_per_asker": MAX_QUESTIONS_PER_ASKER,
                "min_create_interval_s": MIN_CREATE_INTERVAL_S,
                "max_question_len": MAX_QUESTION_LEN,
                "max_evidence_len": MAX_EVIDENCE_LEN,
                "max_url_len": MAX_URL_LEN,
                "max_body_bytes": MAX_BODY_BYTES,
                "question_statuses": list(QUESTION_STATUSES),
                "outcomes": list(OUTCOMES)}
