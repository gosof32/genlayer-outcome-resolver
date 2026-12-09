import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

GENVM_VERSION = "v0.2.16"  # matches the contract header
ROOT = Path(__file__).resolve().parents[2]
CONTRACT = str(ROOT / "contracts" / "outcome_resolver.py")
FIXTURES = ROOT / "tests" / "fixtures"

# Questions are created at the warp base; the default deadline is 7 days out.
NOW = "2026-12-09T00:00:00Z"

PAGE_URL = "https://example.com/aurora-7"
PAGE_RE = r"example\.com/aurora-7"

QUESTION = "Has the Aurora-7 satellite launched?"
EVIDENCE = "Aurora-7 has launched"


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


PAGE_YES = fixture("page_yes.txt")
PAGE_NO = fixture("page_no.txt")
PAGE_CASE = fixture("page_case.txt")
PAGE_CURLY = fixture("page_curly.txt")
PAGE_EMPTY = fixture("page_empty.txt")


def dl(days=7, base=NOW) -> int:
    """Unix seconds `days` after the warp base."""
    t = datetime.fromisoformat(base.replace("Z", "+00:00")) + timedelta(days=days)
    return int(t.timestamp())


def hexaddr(a) -> str:
    return (a.as_hex if hasattr(a, "as_hex") else str(a)).lower()


def create_args(question=None, url=None, evidence=None, deadline=None):
    # NB: `x if x is not None else <default>` — a plain `or` would swallow "" (a
    # falsy value the validation tests must actually reach the contract).
    return dict(question=question if question is not None else QUESTION,
                source_url=url if url is not None else PAGE_URL,
                evidence=evidence if evidence is not None else EVIDENCE,
                deadline=deadline if deadline is not None else dl())


def serve_page(vm, body=PAGE_YES, status=200, clear=True):
    """Mock the source fetch. body=None and status=200 means: no mock (fetch fails)."""
    if clear:
        vm.clear_mocks()
    if body is not None or status != 200:
        vm.mock_web(PAGE_RE, {"status": status, "body": body})


def at(vm, minutes=0, hours=0, days=0, base=NOW):
    t = datetime.fromisoformat(base.replace("Z", "+00:00")) + timedelta(minutes=minutes, hours=hours,
                                                                         days=days)
    vm.warp(t.isoformat().replace("+00:00", "Z"))
    return t


def deploy(vm, direct_deploy):
    vm.check_pickling = True
    vm.warp(NOW)
    return direct_deploy(CONTRACT, sdk_version=GENVM_VERSION)


@pytest.fixture
def pd(direct_vm, direct_deploy):
    return deploy(direct_vm, direct_deploy)


@pytest.fixture
def module(pd):
    return sys.modules[type(pd).__module__]


def create(vm, pd, who, **over):
    args = create_args(**over)
    with vm.prank(who):
        return pd.create_question(**args)


def as_(vm, who, fn, *args):
    with vm.prank(who):
        return fn(*args)


def resolve_with(vm, pd, qid, who=None):
    if who is None:
        return pd.resolve(qid)
    with vm.prank(who):
        return pd.resolve(qid)


def expire_with(vm, pd, qid, who=None):
    if who is None:
        return pd.expire(qid)
    with vm.prank(who):
        return pd.expire(qid)
