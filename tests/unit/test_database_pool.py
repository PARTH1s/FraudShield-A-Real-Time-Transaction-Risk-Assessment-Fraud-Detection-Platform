import threading
from concurrent.futures import ThreadPoolExecutor

from app.db import database


def test_get_pool_creates_one_pool_under_concurrency(monkeypatch) -> None:
    """Regression test: 100 threads asking for the pool at once must share one pool."""
    created: list[object] = []

    def fake_new_pool() -> object:
        pool = object()
        created.append(pool)
        return pool

    monkeypatch.setattr(database, "_pool", None)
    monkeypatch.setattr(database, "_new_pool", fake_new_pool)

    barrier = threading.Barrier(100)

    def worker(_: int) -> object:
        barrier.wait()
        return database.get_pool()

    with ThreadPoolExecutor(max_workers=100) as ex:
        pools = list(ex.map(worker, range(100)))

    assert len(created) == 1
    assert all(p is created[0] for p in pools)
