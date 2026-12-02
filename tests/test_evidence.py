from datetime import datetime, timedelta

from eeeyse.acquire import EvidenceStore
from eeeyse.acquire import delivery


def test_put_is_content_addressed(tmp_path):
    store = EvidenceStore(tmp_path)
    a = store.put(source="github", kind="readme", url="https://github.com/a/b",
                  content="# b\nhello", title="a/b", confidence="high")
    b = store.put(source="github", kind="readme", url="https://github.com/a/b",
                  content="# b\nhello", title="a/b", confidence="high")
    assert a.id == b.id
    assert len(store.search("hello")) == 1


def test_content_changed_new_id(tmp_path):
    store = EvidenceStore(tmp_path)
    a = store.put(source="github", kind="readme", url="https://github.com/a/b", content="v1")
    b = store.put(source="github", kind="readme", url="https://github.com/a/b", content="v2")
    assert a.id != b.id
    assert store.content(a.id) == "v1"
    assert store.content(b.id) == "v2"


def test_ttl(tmp_path):
    store = EvidenceStore(tmp_path)
    ev = store.put(source="web", kind="article", url="https://x/y", content="text", ttl_days=7)
    assert store.is_fresh(ev)
    old = ev.__class__(**{**ev.to_dict(),
                          "fetched_at": (datetime.now().astimezone() - timedelta(days=9)).isoformat()})
    assert not store.is_fresh(old)


def test_delivery_preserves_evidence_reference(tmp_path):
    ev = EvidenceStore(tmp_path).put(source="arxiv", kind="paper", url="https://arxiv.org/abs/1",
                                     title="Paper", content="Abstract", confidence="high",
                                     meta={"channel": "arxiv", "tier": 1, "published": "2026-11-27T00:00:00Z"})
    b = delivery.batch("hreq-1", [ev], period="2026-11-27")
    assert b["schema"] == delivery.SIGNALS_SCHEMA
    assert b["signals"][0]["evidence_id"] == ev.id
    assert b["signals"][0]["tier"] == 1
