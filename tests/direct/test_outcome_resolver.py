"""
Direct-mode tests for Outcome Resolver.

Run with:  pytest -q
Web responses are mocked. Page fixtures are hand-built text pages carrying (or
not carrying) the evidence string. Questions are created at the warp base
2026-12-09T00:00:00Z; the default deadline is 7 days out.
"""
import hashlib

import pytest

from conftest import (
    EVIDENCE, PAGE_CASE, PAGE_CURLY, PAGE_EMPTY, PAGE_NO, PAGE_URL, PAGE_YES,
    QUESTION, as_, at, create, create_args, dl, expire_with, hexaddr, resolve_with,
    serve_page,
)

OTHER = "0x" + "ab" * 20


# ---------------------------------------------------------------- deployment / config


class TestDeploy:
    def test_config(self, pd):
        cfg = pd.get_config()
        assert cfg["max_questions"] == 500 and cfg["max_questions_per_asker"] == 10
        assert cfg["min_create_interval_s"] == 60
        assert cfg["max_question_len"] == 500 and cfg["max_evidence_len"] == 200
        assert cfg["max_url_len"] == 300 and cfg["max_body_bytes"] == 262144
        assert cfg["question_statuses"] == ["OPEN", "RESOLVED", "UNDECIDED", "EXPIRED"]
        assert cfg["outcomes"] == ["NONE", "YES", "NO", "UNDECIDED"]

    def test_empty_stats(self, pd):
        s = pd.get_stats()
        assert s["questions"] == 0 and s["resolves"] == 0 and s["expires"] == 0
        assert s["by_status"] == {}


# ---------------------------------------------------------------- create: validation


class TestCreateValidation:
    @pytest.mark.parametrize("bad", ["", "   ", "x" * 501])
    def test_bad_question(self, direct_vm, pd, direct_alice, bad):
        with direct_vm.expect_revert("[INVALID]"):
            create(direct_vm, pd, direct_alice, question=bad)

    @pytest.mark.parametrize("bad", [
        "ftp://example.com/aurora-7",
        "example.com/aurora-7",
        "https://localhost/aurora-7",
        "https://127.0.0.1/aurora-7",
        "https://example.com/aurora-7?" + "a" * 300,
        "",
    ])
    def test_bad_url(self, direct_vm, pd, direct_alice, bad):
        with direct_vm.expect_revert("[INVALID]"):
            create(direct_vm, pd, direct_alice, url=bad)

    @pytest.mark.parametrize("bad", ["", "   ", "x" * 201])
    def test_bad_evidence(self, direct_vm, pd, direct_alice, bad):
        with direct_vm.expect_revert("[INVALID]"):
            create(direct_vm, pd, direct_alice, evidence=bad)

    @pytest.mark.parametrize("bad", [dl(-1), dl(0), "not-a-number", True])
    def test_bad_deadline(self, direct_vm, pd, direct_alice, bad):
        with direct_vm.expect_revert("[INVALID]"):
            create(direct_vm, pd, direct_alice, deadline=bad)

    def test_create_interval(self, direct_vm, pd, direct_alice):
        create(direct_vm, pd, direct_alice)
        with direct_vm.expect_revert("[TOO_SOON]"):
            create(direct_vm, pd, direct_alice)
        at(direct_vm, minutes=2)
        create(direct_vm, pd, direct_alice)

    def test_per_asker_limit(self, direct_vm, pd, direct_alice):
        for i in range(10):
            at(direct_vm, minutes=2 * i)
            create(direct_vm, pd, direct_alice)
        at(direct_vm, minutes=20)
        with direct_vm.expect_revert("[LIMIT]"):
            create(direct_vm, pd, direct_alice)


class TestCreate:
    def test_create_returns_id_and_fields(self, direct_vm, pd, direct_alice):
        qid = create(direct_vm, pd, direct_alice)
        assert qid == 1
        v = pd.get_question(1)
        assert v["asker"] == hexaddr(direct_alice)
        assert v["question"] == QUESTION and v["source_url"] == PAGE_URL
        assert v["evidence"] == EVIDENCE and v["deadline"] == dl()
        assert v["status"] == "OPEN" and v["outcome"] == "NONE"
        assert v["created_at"] == "2026-12-09T00:00:00Z" and v["resolved_at"] == ""
        assert v["last_reason"] == "" and v["last_body_sha256"] == ""

    def test_http_url_allowed(self, direct_vm, pd, direct_alice):
        qid = create(direct_vm, pd, direct_alice, url="http://example.com/aurora-7")
        assert qid == 1
        assert pd.get_question(1)["source_url"] == "http://example.com/aurora-7"

    def test_count_and_list(self, direct_vm, pd, direct_alice):
        for i in range(3):
            at(direct_vm, minutes=2 * i)
            create(direct_vm, pd, direct_alice)
        assert pd.question_count() == 3
        rows = pd.list_questions(0, 10)
        assert [r["id"] for r in rows] == [1, 2, 3]
        assert [r["id"] for r in pd.list_questions(1, 1)] == [2]
        assert pd.list_questions(3, 10) == []
        assert pd.list_questions(0, 0) == []

    def test_questions_of_asker(self, direct_vm, pd, direct_alice):
        create(direct_vm, pd, direct_alice)
        at(direct_vm, minutes=2)
        create(direct_vm, pd, direct_alice)
        serve_page(direct_vm, PAGE_YES)
        resolve_with(direct_vm, pd, 1)
        open_qs = pd.questions_of_asker(hexaddr(direct_alice))
        assert [q["id"] for q in open_qs] == [2]

    def test_questions_of_asker_bad_address(self, direct_vm, pd):
        with direct_vm.expect_revert("[INVALID]"):
            pd.questions_of_asker("not-an-address")

    def test_get_unknown(self, direct_vm, pd):
        with direct_vm.expect_revert("[NOT_FOUND]"):
            pd.get_question(99)


# ---------------------------------------------------------------- resolve: YES


class TestResolveYes:
    def test_yes(self, direct_vm, pd, direct_alice):
        create(direct_vm, pd, direct_alice)
        serve_page(direct_vm, PAGE_YES)
        r = resolve_with(direct_vm, pd, 1)
        assert r["status"] == "RESOLVED" and r["outcome"] == "YES"
        assert r["evidence"] == EVIDENCE and r["reason"] == "ok"
        assert r["http_status"] == 200 and r["resolved_at"] == "2026-12-09T00:00:00Z"
        assert len(r["body_sha256"]) == 64
        v = pd.get_question(1)
        assert v["status"] == "RESOLVED" and v["outcome"] == "YES"
        assert v["resolved_at"] == "2026-12-09T00:00:00Z"
        assert v["last_reason"] == "ok" and v["last_body_sha256"] == r["body_sha256"]

    def test_yes_case_insensitive(self, direct_vm, pd, direct_alice):
        create(direct_vm, pd, direct_alice)
        serve_page(direct_vm, PAGE_CASE)
        r = resolve_with(direct_vm, pd, 1)
        assert r["outcome"] == "YES"

    def test_yes_evidence_normalized_at_creation(self, direct_vm, pd, direct_alice):
        # Evidence typed with extra spaces and curly quotes is stored canonical,
        # and still matches the straight-quote page.
        create(direct_vm, pd, direct_alice, question="Is the \u2018Aurora-7\u2019 mission complete?",
               evidence="  the \u2018Aurora-7\u2019   mission  ")
        assert pd.get_question(1)["evidence"] == "the 'Aurora-7' mission"
        serve_page(direct_vm, PAGE_CURLY)
        r = resolve_with(direct_vm, pd, 1)
        assert r["outcome"] == "YES"
        assert r["evidence"] == "the 'Aurora-7' mission"

    def test_resolve_by_anyone(self, direct_vm, pd, direct_alice):
        create(direct_vm, pd, direct_alice)
        serve_page(direct_vm, PAGE_YES)
        with direct_vm.prank(OTHER):
            r = pd.resolve(1)
        assert r["outcome"] == "YES" and r["resolved_by"] == OTHER.lower()


# ---------------------------------------------------------------- resolve: NO


class TestResolveNo:
    def test_no(self, direct_vm, pd, direct_alice):
        create(direct_vm, pd, direct_alice)
        serve_page(direct_vm, PAGE_NO)
        r = resolve_with(direct_vm, pd, 1)
        assert r["status"] == "RESOLVED" and r["outcome"] == "NO"
        assert r["evidence"] == "" and r["reason"] == "ok"
        assert len(r["body_sha256"]) == 64
        v = pd.get_question(1)
        assert v["status"] == "RESOLVED" and v["outcome"] == "NO"

    def test_no_body_hash_is_deterministic(self, direct_vm, pd, direct_alice):
        create(direct_vm, pd, direct_alice)
        serve_page(direct_vm, PAGE_NO)
        r = resolve_with(direct_vm, pd, 1)
        expected = hashlib.sha256(
            "\n".join(ln.strip() for ln in PAGE_NO.split("\n") if ln.strip()).encode()
        ).hexdigest()
        assert r["body_sha256"] == expected


# ---------------------------------------------------------------- resolve: UNDECIDED


class TestResolveUndecided:
    @pytest.mark.parametrize("body,status,reason", [
        (None, 200, "fetch_failed"),   # no mock: the fetch fails
        (PAGE_YES, 404, "http_error"),
        (PAGE_YES, 500, "http_error"),
        (PAGE_EMPTY, 200, "empty_page"),
        ("x" * 300_000, 200, "too_large"),
        (b"hello\x00world", 200, "binary"),
        (b"\xff\xfe invalid", 200, "not_utf8"),
    ])
    def test_undecided(self, direct_vm, pd, direct_alice, body, status, reason):
        create(direct_vm, pd, direct_alice)
        serve_page(direct_vm, body, status=status)
        r = resolve_with(direct_vm, pd, 1)
        assert r["status"] == "UNDECIDED" and r["outcome"] == "UNDECIDED"
        assert r["reason"] == reason and r["evidence"] == "" and r["body_sha256"] == ""
        assert r["http_status"] == (0 if reason == "fetch_failed" else status)
        v = pd.get_question(1)
        assert v["status"] == "UNDECIDED" and v["outcome"] == "UNDECIDED"
        assert v["resolved_at"] == "2026-12-09T00:00:00Z" and v["last_reason"] == reason

    def test_undecided_is_final(self, direct_vm, pd, direct_alice):
        create(direct_vm, pd, direct_alice)
        serve_page(direct_vm, None)  # fetch fails
        resolve_with(direct_vm, pd, 1)
        serve_page(direct_vm, PAGE_YES)
        with direct_vm.expect_revert("[FINAL]"):
            resolve_with(direct_vm, pd, 1)


# ---------------------------------------------------------------- resolve: errors


class TestResolveErrors:
    def test_resolve_unknown(self, direct_vm, pd):
        with direct_vm.expect_revert("[NOT_FOUND]"):
            resolve_with(direct_vm, pd, 99)

    def test_double_resolve(self, direct_vm, pd, direct_alice):
        create(direct_vm, pd, direct_alice)
        serve_page(direct_vm, PAGE_YES)
        resolve_with(direct_vm, pd, 1)
        with direct_vm.expect_revert("[FINAL]"):
            resolve_with(direct_vm, pd, 1)

    def test_resolve_after_deadline(self, direct_vm, pd, direct_alice):
        create(direct_vm, pd, direct_alice, deadline=dl(1))
        at(direct_vm, days=2)
        serve_page(direct_vm, PAGE_YES)
        with direct_vm.expect_revert("[TOO_LATE]"):
            resolve_with(direct_vm, pd, 1)

    def test_resolve_at_deadline_second(self, direct_vm, pd, direct_alice):
        create(direct_vm, pd, direct_alice, deadline=dl(1))
        at(direct_vm, days=1)  # exactly at the deadline second: still allowed
        serve_page(direct_vm, PAGE_YES)
        r = resolve_with(direct_vm, pd, 1)
        assert r["outcome"] == "YES"

    def test_resolve_expired(self, direct_vm, pd, direct_alice):
        create(direct_vm, pd, direct_alice, deadline=dl(1))
        at(direct_vm, days=2)
        expire_with(direct_vm, pd, 1)
        with direct_vm.expect_revert("[FINAL]"):
            resolve_with(direct_vm, pd, 1)


# ---------------------------------------------------------------- expire


class TestExpire:
    def test_expire_too_early(self, direct_vm, pd, direct_alice):
        create(direct_vm, pd, direct_alice, deadline=dl(1))
        with direct_vm.expect_revert("[TOO_EARLY]"):
            expire_with(direct_vm, pd, 1)

    def test_expire(self, direct_vm, pd, direct_alice):
        create(direct_vm, pd, direct_alice, deadline=dl(1))
        at(direct_vm, days=2)
        r = expire_with(direct_vm, pd, 1)
        assert r["status"] == "EXPIRED" and r["outcome"] == "NONE"
        assert r["resolved_at"] == "2026-12-11T00:00:00Z"
        v = pd.get_question(1)
        assert v["status"] == "EXPIRED" and v["resolved_at"] == "2026-12-11T00:00:00Z"

    def test_expire_resolved(self, direct_vm, pd, direct_alice):
        create(direct_vm, pd, direct_alice)
        serve_page(direct_vm, PAGE_YES)
        resolve_with(direct_vm, pd, 1)
        with direct_vm.expect_revert("[FINAL]"):
            expire_with(direct_vm, pd, 1)

    def test_expire_unknown(self, direct_vm, pd):
        with direct_vm.expect_revert("[NOT_FOUND]"):
            expire_with(direct_vm, pd, 99)


# ---------------------------------------------------------------- views / stats


class TestViewsStats:
    def test_stats(self, direct_vm, pd, direct_alice):
        create(direct_vm, pd, direct_alice)
        at(direct_vm, minutes=2)
        create(direct_vm, pd, direct_alice)
        serve_page(direct_vm, PAGE_YES)
        resolve_with(direct_vm, pd, 1)
        serve_page(direct_vm, PAGE_NO)
        resolve_with(direct_vm, pd, 2)
        at(direct_vm, minutes=4)
        create(direct_vm, pd, direct_alice, deadline=dl(1))
        at(direct_vm, days=2)
        expire_with(direct_vm, pd, 3)
        s = pd.get_stats()
        assert s["questions"] == 3
        assert s["by_status"] == {"RESOLVED": 2, "EXPIRED": 1}
        assert s["resolves"] == 2 and s["resolves_yes"] == 1 and s["resolves_no"] == 1
        assert s["resolves_undecided"] == 0 and s["expires"] == 1


# ---------------------------------------------------------------- consensus helpers (unit tests)


def _good_yes():
    return {"outcome": "YES", "evidence": EVIDENCE, "body_sha256": "a" * 64,
            "reason": "ok", "http_status": 200}


class TestConsensus:
    def test_agree_identical(self, module):
        r = _good_yes()
        assert module._well_formed(r) is True
        assert module._agree(r, dict(r)) is True
        assert module._canonical(r) == ("YES", "a" * 64, EVIDENCE)

    def test_agree_hash_mismatch(self, module):
        mine = _good_yes()
        theirs = dict(mine, body_sha256="b" * 64)
        assert module._agree(theirs, mine) is False

    def test_agree_evidence_mismatch(self, module):
        mine = _good_yes()
        theirs = dict(mine, evidence="something else")
        assert module._agree(theirs, mine) is False

    def test_agree_outcome_mismatch(self, module):
        mine = _good_yes()
        theirs = dict(mine, outcome="NO", evidence="")
        assert module._agree(theirs, mine) is False

    def test_agree_undecided_regardless_of_reason(self, module):
        a = {"outcome": "UNDECIDED", "evidence": "", "body_sha256": "",
             "reason": "fetch_failed", "http_status": 0}
        b = {"outcome": "UNDECIDED", "evidence": "", "body_sha256": "",
             "reason": "http_error", "http_status": 503}
        assert module._agree(a, b) is True

    def test_agree_undecided_vs_yes(self, module):
        a = {"outcome": "UNDECIDED", "evidence": "", "body_sha256": "",
             "reason": "fetch_failed", "http_status": 0}
        assert module._agree(a, _good_yes()) is False
        assert module._agree(_good_yes(), a) is False

    @pytest.mark.parametrize("bad", [
        {"outcome": "YES", "evidence": EVIDENCE, "body_sha256": "a" * 64, "reason": "ok"},
        {"outcome": "MAYBE", "evidence": "", "body_sha256": "a" * 64, "reason": "ok",
         "http_status": 200},
        {"outcome": "NONE", "evidence": "", "body_sha256": "a" * 64, "reason": "ok",
         "http_status": 200},
        {"outcome": "YES", "evidence": EVIDENCE, "body_sha256": "a" * 64,
         "reason": "unknown_reason", "http_status": 200},
        {"outcome": "YES", "evidence": EVIDENCE, "body_sha256": "xyz", "reason": "ok",
         "http_status": 200},
        {"outcome": "YES", "evidence": EVIDENCE, "body_sha256": "a" * 64, "reason": "ok",
         "http_status": True},
        {"outcome": "YES", "evidence": "", "body_sha256": "a" * 64, "reason": "ok",
         "http_status": 200},
        {"outcome": "NO", "evidence": EVIDENCE, "body_sha256": "a" * 64, "reason": "ok",
         "http_status": 200},
        {"outcome": "UNDECIDED", "evidence": "", "body_sha256": "a" * 64,
         "reason": "fetch_failed", "http_status": 0},
        {"outcome": "UNDECIDED", "evidence": "x", "body_sha256": "", "reason": "fetch_failed",
         "http_status": 0},
    ])
    def test_well_formed_rejects(self, module, bad):
        assert module._well_formed(bad) is False
        assert module._agree(bad, _good_yes()) is False

    def test_well_formed_no(self, module):
        r = {"outcome": "NO", "evidence": "", "body_sha256": "c" * 64, "reason": "ok",
             "http_status": 200}
        assert module._well_formed(r) is True
        assert module._agree(r, dict(r)) is True
