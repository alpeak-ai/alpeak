"""The process has one Container, even when several threads ask for it at once."""
import threading

from app.container import get_container


def test_threads_asking_at_once_share_one_container(monkeypatch):
    # The app's own threads (problems, alert mail, the scheduler) and the first request
    # can all ask while it's being built: each building its own would split the store,
    # so a write landed where no later read looked.
    monkeypatch.setenv("DATABASE_URL", "memory://")
    get_container.cache_clear()
    start = threading.Barrier(4)
    got: list[object] = []

    def ask() -> None:
        start.wait()
        got.append(get_container())

    threads = [threading.Thread(target=ask) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    get_container.cache_clear()
    assert len(got) == 4 and len({id(c) for c in got}) == 1
