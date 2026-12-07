"""Repeated row predictions answered from a store, and the lanes a hit does not take.

The backend here is a fake that counts what reached it, because the property under test is not what
a model computes: it is how many times the gateway asked one, and whether a stored answer still
costs the participant a lane.
"""

from __future__ import annotations

import json
import logging
import socket
import sqlite3
import threading
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient

from biohack_gateway.app import create_app
from biohack_gateway.cache import CacheStats, ResultCache, canonical_request
from biohack_gateway.models import Reply
from biohack_gateway.tokens import TokenPool

TEAM = "gw-01"
TOKEN = "zR3fTqk8Wm2Nv5Yc7Bd9Lh1Jp4Xs6Ag0Eu"
KEY = {"X-API-Key": TOKEN}
BASE = "https://data.example"

MODEL = "sam3.1-meta"
OTHER_MODEL = "gwfss-segformer-b4"
FIRST = "http://192.0.2.10:8000"
SECOND = "http://192.0.2.11:8000"
BACKEND_TOKEN = "backend-secret"

REVISION = "a" * 40
"""The revision the fixture index records; a test that changes it changes what is asked."""

DECLARATION: dict[str, Any] = {
    "model": MODEL,
    "resolution": 1008,
    "max_in_flight": 1,
    "parameters": [
        {"name": "prompt", "default": "wheat head"},
        {"name": "confidence_threshold", "default": 0.5, "minimum": 0.0, "maximum": 1.0},
    ],
}

COMPUTED_BY: dict[str, Any] = {
    "machine": "vast-pro6000",
    "gpu": "NVIDIA GeForce RTX 3090",
    "compute_capability": "8.6",
    "cuda": "12.8",
    "torch": "2.10.0+cu128",
}

PREDICTION: dict[str, Any] = {
    "model": MODEL,
    "resolution_used": 1008,
    "computed_by": COMPUTED_BY,
    "objects": [
        {
            "idx": 0,
            "category": "wheat head",
            "bbox": [2321.0, 1876.7, 766.1, 766.7],
            "area": 259818.0,
            "score": 0.582,
            "rle": {"size": [3456, 5184], "counts": "e[Ue"},
        }
    ],
}


class FakeBackends:
    """Answer every request the way one machine would, and remember what was asked.

    Attributes
    ----------
    asked : list of str
        One URL per prediction request, in order, so a test can count how often a backend was
        reached — which is the whole of what "the cache answered" means from outside.
    """

    def __init__(self, *, slow_row: int | None = None, delay: float = 0.0) -> None:
        """Program the answers.

        Parameters
        ----------
        slow_row : int or None, optional
            A row whose image the backend takes `delay` seconds to answer about. It is how a test
            holds lanes open: the work in flight is real, not a sleep inserted in the gateway.
        delay : float
            How long that answer takes.
        """
        self.slow_row = slow_row
        self.delay = delay
        self.asked: list[str] = []

    def __call__(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: bytes | None,
        timeout: float,
    ) -> Reply:
        """Answer one request, the way a real backend would."""
        if url.endswith("/health"):
            return Reply(status=200, body=json.dumps(DECLARATION).encode())
        self.asked.append(url)
        if self.delay and self.slow_row is not None:
            image = f"{self.slow_row:08d}.jpg"
            if image in (body or b"").decode("utf-8", "replace"):
                time.sleep(self.delay)
        return Reply(status=200, body=json.dumps(PREDICTION).encode())

    def predictions(self) -> list[str]:
        """Return the prediction requests only, leaving the startup declarations out.

        Returns
        -------
        list of str
            The URLs the gateway forwarded, in order.
        """
        return list(self.asked)


def _cache(tmp_path: Path, *, max_bytes: int = 1 << 20) -> ResultCache:
    """Build a store of this test's own.

    Parameters
    ----------
    tmp_path : Path
        The test's temporary directory.
    max_bytes : int, optional
        The cap, large enough that nothing is pruned unless the test asks for it.

    Returns
    -------
    ResultCache
        An enabled store, explicitly: the suite runs with the host's cache switched off, so a test
        that wants one has to say so.
    """
    return ResultCache(tmp_path / "cache.sqlite", max_bytes, enabled=True)


def _app(
    tmp_path: Path,
    index_dir: Path,
    backends: FakeBackends,
    cache: ResultCache | None,
    *,
    cap: int | None = None,
) -> FastAPI:
    """Build the application over the fixture index and the fake backends.

    Parameters
    ----------
    tmp_path : Path
        The test's temporary directory.
    index_dir : Path
        The fixture index the addresses resolve through.
    backends : FakeBackends
        The transport standing in for the machines.
    cache : ResultCache or None
        The store to use, or `None` to let the environment decide, which is how the off switch is
        tested.
    cap : int or None, optional
        The per-token lane ceiling.

    Returns
    -------
    FastAPI
        The application, not yet serving.
    """
    pool = tmp_path / "tokens.json"
    TokenPool({TEAM: TOKEN}).save(pool)
    models_path = tmp_path / "models.json"
    models_path.write_text(json.dumps({MODEL: [FIRST], OTHER_MODEL: [SECOND]}), encoding="utf-8")
    return create_app(
        tokens_path=pool,
        index_dir=index_dir,
        data_base_url=BASE,
        models_path=models_path,
        backend_token=BACKEND_TOKEN,
        model_transport=backends,
        max_concurrent_per_token=cap,
        cache=cache,
    )


@contextmanager
def _client(
    tmp_path: Path,
    index_dir: Path,
    backends: FakeBackends,
    cache: ResultCache | None,
    *,
    cap: int | None = None,
) -> Iterator[TestClient]:
    """Serve that application to a `TestClient`, and close both when the block ends."""
    with TestClient(
        _app(tmp_path, index_dir, backends, cache, cap=cap), raise_server_exceptions=False
    ) as client:
        yield client


def _predict(
    client: TestClient, *, row: int, query: str = "", model: str = MODEL
) -> httpx.Response:
    """Ask one model about one published row."""
    return client.post(
        f"/models/{model}/predict{query}", headers=KEY, json={"dataset": "gwhd", "row": row}
    )


def test_a_second_identical_call_is_answered_without_a_backend(
    tmp_path: Path, index_dir: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """The same question twice reaches the model once, and the wire says the second was stored.

    A live answer carries no `cached` field at all — the route sends what was set — so a participant
    who never repeats a call sees exactly the body they saw before the cache existed. A hit writes
    no `inference` line either: nothing reached a machine.
    """
    backends = FakeBackends()
    with (
        caplog.at_level(logging.INFO, logger="biohack_gateway.models"),
        _client(tmp_path, index_dir, backends, _cache(tmp_path)) as client,
    ):
        first = _predict(client, row=0)
        second = _predict(client, row=0)

    assert (first.status_code, second.status_code) == (200, 200)
    assert len(backends.predictions()) == 1, "the second call reached a backend"
    assert "cached" not in first.json()
    assert "cached_at" not in first.json()
    assert second.json()["cached"] is True
    assert second.json()["cached_at"] is not None
    lines = [
        record.getMessage()
        for record in caplog.records
        if record.getMessage().startswith("inference ")
    ]
    assert len(lines) == 1, "a cache hit logged an inference it did not make"
    verdicts = [
        record.getMessage().split()[0]
        for record in caplog.records
        if record.getMessage().startswith("cache=")
    ]
    assert verdicts == ["cache=miss", "cache=hit"], "one line per predict says which path answered"


def test_a_hit_carries_the_record_of_the_machine_that_ran(tmp_path: Path, index_dir: Path) -> None:
    """`computed_by` is the backend's own record and is returned untouched by the store.

    It exists so a difference between two answers is explainable, which a cache that substituted
    its own provenance would destroy: the machine that ran is a fact about the answer, not about
    how it was delivered.
    """
    backends = FakeBackends()
    with _client(tmp_path, index_dir, backends, _cache(tmp_path)) as client:
        _predict(client, row=0)
        hit = _predict(client, row=0).json()

    assert hit["computed_by"] == COMPUTED_BY
    assert hit["objects"] == PREDICTION["objects"]
    assert hit["resolution_used"] == 1008


def test_a_frame_is_returned_and_kept_by_the_cache(tmp_path: Path, index_dir: Path) -> None:
    """The box a client crops by is part of the answer, and a hit does not drop it."""
    frame = {"width": 1024, "height": 512, "content": [0.0, 0.0556, 1.0, 0.9444]}
    framed = {
        **PREDICTION,
        "image": {"media_type": "image/png", "width": 4, "height": 2, "data": "AAAA"},
        "frame": frame,
    }

    class Framed(FakeBackends):
        """Answer every prediction with a picture and the box it maps back to."""

        def __call__(
            self,
            method: str,
            url: str,
            headers: Mapping[str, str],
            body: bytes | None,
            timeout: float,
        ) -> Reply:
            """Keep the health answer, and frame every prediction."""
            reply = super().__call__(method, url, headers, body, timeout)
            if url.endswith("/health"):
                return reply
            return Reply(status=200, body=json.dumps(framed).encode())

    with _client(tmp_path, index_dir, Framed(), _cache(tmp_path)) as client:
        first = _predict(client, row=0).json()
        second = _predict(client, row=0).json()

    assert first["frame"] == frame
    assert second["frame"] == frame
    assert second["cached"] is True


def test_the_same_parameters_in_another_order_are_the_same_question(
    tmp_path: Path, index_dir: Path
) -> None:
    """Ordering is normalized away, so a client cannot multiply entries by sorting its query."""
    backends = FakeBackends()
    with _client(tmp_path, index_dir, backends, _cache(tmp_path)) as client:
        first = _predict(client, row=0, query="?prompt=wheat&confidence_threshold=0.7")
        second = _predict(client, row=0, query="?confidence_threshold=0.7&prompt=wheat")

    assert first.status_code == 200, "the first call never stored anything"
    assert second.json()["cached"] is True
    assert len(backends.predictions()) == 1


@pytest.mark.parametrize("change", ["row", "query", "model"])
def test_another_question_is_a_miss(tmp_path: Path, index_dir: Path, change: str) -> None:
    """A different row, parameter or model is a different question and reaches a backend."""
    backends = FakeBackends()
    with _client(tmp_path, index_dir, backends, _cache(tmp_path)) as client:
        _predict(client, row=0)
        if change == "row":
            second = _predict(client, row=1)
        elif change == "query":
            second = _predict(client, row=0, query="?prompt=rust")
        else:
            second = _predict(client, row=0, model=OTHER_MODEL)

    assert second.status_code == 200
    assert "cached" not in second.json()
    assert len(backends.predictions()) == 2


def test_a_republished_dataset_is_a_miss(tmp_path: Path, index_dir: Path) -> None:
    """Changing the published revision makes the store cold after a gateway restart.

    The same app would never see a new revision — the index is read once — so this is what a
    restart after a publish does, with the same file on disk.
    """
    backends = FakeBackends()
    path = tmp_path / "cache.sqlite"
    with _client(tmp_path, index_dir, backends, ResultCache(path, 1 << 20, enabled=True)) as client:
        assert _predict(client, row=0).status_code == 200

    connection = sqlite3.connect(index_dir / "gwhd.db")
    try:
        connection.execute("UPDATE dataset SET revision = ?", ("b" * 40,))
        connection.commit()
    finally:
        connection.close()

    with _client(tmp_path, index_dir, backends, ResultCache(path, 1 << 20, enabled=True)) as client:
        republished = _predict(client, row=0)

    assert "cached" not in republished.json()
    assert len(backends.predictions()) == 2


def test_the_key_persisted_is_the_canonical_question(tmp_path: Path, index_dir: Path) -> None:
    """An answer is stored under the readable question itself, not under a digest of it.

    Readable keys are what let an operator read the file, and every byte of provenance — dataset,
    revision, row, model, query — is in the key rather than in a column beside it.
    """
    backends = FakeBackends()
    path = tmp_path / "cache.sqlite"
    with _client(tmp_path, index_dir, backends, ResultCache(path, 1 << 20, enabled=True)) as client:
        assert _predict(client, row=0).status_code == 200

    expected = canonical_request(dataset="gwhd", revision=REVISION, row=0, model=MODEL, query="")
    connection = sqlite3.connect(path)
    try:
        keys = [record[0] for record in connection.execute("SELECT key FROM answers")]
    finally:
        connection.close()

    assert keys == [expected], "the persisted key is not the canonical question text"
    assert json.loads(keys[0])["revision"] == REVISION, "the revision left the key"


def test_an_entry_keyed_by_an_old_digest_does_not_replay(tmp_path: Path, index_dir: Path) -> None:
    """A file filled before the key was the question is cold, and fills again under the text.

    The schema is unchanged, so the old rows are still readable: they simply answer no lookup, and
    pruning ages them out. That is what lets this change ship without migrating or clearing a store.
    """
    backends = FakeBackends()
    path = tmp_path / "cache.sqlite"
    cache = ResultCache(path, 1 << 20, enabled=True)
    asked = canonical_request(dataset="gwhd", revision=REVISION, row=0, model=MODEL, query="")
    body = json.dumps(PREDICTION).encode()
    old_key = "a" * 64
    with _client(tmp_path, index_dir, backends, cache) as client:
        connection = sqlite3.connect(path)
        try:
            connection.execute(
                "INSERT INTO answers (key, request, body, computed_at, bytes)"
                " VALUES (?, ?, ?, ?, ?)",
                (old_key, asked, body, datetime.now(UTC).isoformat(), len(body)),
            )
            connection.commit()
        finally:
            connection.close()

        answer = _predict(client, row=0)

    assert len(backends.predictions()) == 1, "an answer keyed by a digest was replayed"
    assert "cached" not in answer.json()
    connection = sqlite3.connect(path)
    try:
        keys = {record[0] for record in connection.execute("SELECT key FROM answers")}
    finally:
        connection.close()
    assert asked in keys, "the miss was not stored under the canonical question"


def test_a_hit_answers_while_every_lane_is_busy(tmp_path: Path, index_dir: Path) -> None:
    """Three inferences in flight do not stop a fourth question the store can answer.

    This is the whole reason the lane moved out of the middleware: charging a stored answer a lane
    would refuse a participant for holding three, while the fourth answer costs no GPU at all.
    """
    backends = FakeBackends(slow_row=1, delay=0.6)
    app = _app(tmp_path, index_dir, backends, _cache(tmp_path), cap=3)
    served = _served_by_uvicorn(app)
    base = f"http://127.0.0.1:{next(served)}"
    try:
        warm = httpx.post(
            f"{base}/models/{MODEL}/predict",
            headers=KEY,
            json={"dataset": "gwhd", "row": 0},
            timeout=30,
        )
        assert warm.status_code == 200, "the answer was not stored before the burst"

        gate = threading.Barrier(4)  # the three senders and this thread
        held: list[int] = []
        lock = threading.Lock()

        def slow() -> None:
            gate.wait()
            code = httpx.post(
                f"{base}/models/{MODEL}/predict",
                headers=KEY,
                json={"dataset": "gwhd", "row": 1},
                timeout=30,
            ).status_code
            with lock:
                held.append(code)

        senders = [threading.Thread(target=slow) for _ in range(3)]
        for sender in senders:
            sender.start()
        gate.wait()
        time.sleep(0.15)  # all three lanes are now held by work inside the backend

        hit = httpx.post(
            f"{base}/models/{MODEL}/predict",
            headers=KEY,
            json={"dataset": "gwhd", "row": 0},
            timeout=30,
        )
        for sender in senders:
            sender.join(30)

        assert held == [200, 200, 200]
        assert hit.status_code == 200, "a stored answer was refused a lane it does not need"
        assert hit.json()["cached"] is True
    finally:
        next(served, None)


def test_stats_counts_entries_and_bytes_as_they_are_written_and_dropped(tmp_path: Path) -> None:
    """The figures `/pool` publishes are kept, not measured: the file can be gigabytes.

    Any participant key may call that route, so the alternative — a `SUM` over every stored body —
    turns a status read into a cold scan of the whole store.
    """
    cache = ResultCache(tmp_path / "cache.sqlite", 10_000, enabled=True)
    try:
        cache.put("a", b"x" * 100)
        cache.put("b", b"x" * 50)
        cache.put("a", b"x" * 10)  # a replacement, not a second entry
        assert (cache.stats().entries, cache.stats().bytes) == (2, 60)

        cache.forget("a")
        assert (cache.stats().entries, cache.stats().bytes) == (1, 50)
    finally:
        cache.close()


def test_a_reopened_store_counts_what_was_already_there(tmp_path: Path) -> None:
    """The totals survive a restart because they are read from the file once, at open."""
    path = tmp_path / "cache.sqlite"
    first = ResultCache(path, 10_000, enabled=True)
    first.put("a", b"x" * 40)
    first.put("b", b"x" * 60)
    first.close()

    again = ResultCache(path, 10_000, enabled=True)
    try:
        assert (again.stats().entries, again.stats().bytes) == (2, 100)
    finally:
        again.close()


def test_pruning_respects_the_cap_and_keeps_the_newest(tmp_path: Path) -> None:
    """Pruning drops the oldest answers until the store fits, and keeps the newest whole."""
    cache = ResultCache(tmp_path / "cache.sqlite", 250, enabled=True)
    keys: list[str] = []
    for row in range(5):
        key = canonical_request(dataset="gwhd", revision=REVISION, row=row, model=MODEL, query="")
        cache.put(key, b"x" * 100)
        keys.append(key)
        time.sleep(0.002)  # a distinct computed_at per entry, so "oldest" is decidable
    assert cache.stats().bytes == 500

    cache.prune()
    stats = cache.stats()
    kept = [cache.get(key) is not None for key in keys]
    cache.close()

    assert stats.bytes <= 250
    assert stats.entries == 2, "the prune kept more than the cap allows"
    assert kept == [False, False, False, True, True], "the newest answers were not the ones kept"


def _join_within(thread: threading.Thread, *, seconds: float = 5.0) -> None:
    """Wait for a thread, and fail the test instead of hanging the suite when it never finishes.

    Parameters
    ----------
    thread : threading.Thread
        The thread under test.
    seconds : float, optional
        How long to wait. A deadlock is what these tests are about, and an unbounded join would hang
        the test process rather than report it.
    """
    thread.join(seconds)
    assert not thread.is_alive(), f"{thread.name} did not finish within {seconds}s"


def _close_when_idle(cache: ResultCache, worker: threading.Thread) -> None:
    """Close a store unless the thread under test is still stuck holding it.

    Parameters
    ----------
    cache : ResultCache
        The store this test built.
    worker : threading.Thread
        The thread whose completion was asserted.

    Notes
    -----
    A deadlocked writer still holds the lock `close` needs, so closing after a failed join would
    turn a reported regression into a suite that cannot finish. The worker is a daemon thread, so
    skipping the close costs nothing beyond the descriptor it holds until the process ends.
    """
    if worker.is_alive():
        return
    cache.close()


def test_a_first_write_from_a_pool_thread_returns(tmp_path: Path) -> None:
    """A thread that has never touched the store writes without waiting on a lock it already holds.

    The predict handlers run in FastAPI's thread pool, so a first `put` on a pool thread is the
    common case: each thread opens its own connection, and opening is not something the write may do
    while holding the lock that opening needs.
    """
    cache = _cache(tmp_path)
    failures: list[BaseException] = []

    def write() -> None:
        try:
            cache.put("a", b"x" * 10)
        except BaseException as error:  # reported by the assertion, not swallowed
            failures.append(error)

    worker = threading.Thread(target=write, name="first-put", daemon=True)
    worker.start()
    try:
        _join_within(worker)
        assert failures == []
        answer = cache.get("a")
        assert answer is not None and answer.body == b"x" * 10
        assert (cache.stats().entries, cache.stats().bytes) == (1, 10)
    finally:
        _close_when_idle(cache, worker)


@pytest.mark.parametrize("method", ["forget", "prune"])
def test_a_first_forget_or_prune_from_a_pool_thread_returns(tmp_path: Path, method: str) -> None:
    """`forget` and `prune` open a connection on a new thread too, and return when they have.

    Both take the lock `put` takes, so both could wait for a lock they were holding: a stale answer
    dropped from a pool thread, or the prune that follows a write, would wedge the store.
    """
    cache = ResultCache(tmp_path / "cache.sqlite", 150, enabled=True)
    for row in range(3):
        cache.put(f"k{row}", b"x" * 100)
        time.sleep(0.002)  # a distinct computed_at per entry, so "oldest" is decidable
    assert cache.stats().bytes == 300

    def drop() -> None:
        """Drop one answer, one way or the other, on a thread that has no connection yet."""
        if method == "forget":
            cache.forget("k0")
        else:
            cache.prune()

    worker = threading.Thread(target=drop, name=f"first-{method}", daemon=True)
    worker.start()
    try:
        _join_within(worker)
        # The forget drops one answer; the prune drops oldest-first until the bodies fit the cap.
        assert cache.stats().bytes == (200 if method == "forget" else 100)
    finally:
        _close_when_idle(cache, worker)


def test_a_failed_open_is_retried_by_the_next_call(tmp_path: Path) -> None:
    """A store that could not be opened is not poisoned: the next call opens it and stores.

    The volume is gone for a moment, or the directory is a file over it. A connection that failed to
    open is cached nowhere, so the store recovers on the next write rather than staying a permanent
    miss for the life of the process — and a write that recovers must not deadlock on its own open.
    """
    blocker = tmp_path / "volume"
    blocker.write_text("not a directory", encoding="utf-8")
    cache = ResultCache(blocker / "cache.sqlite", 10_000, enabled=True)
    worker = threading.Thread(
        target=lambda: cache.put("a", b"x" * 10), name="recovering-put", daemon=True
    )
    try:
        assert cache.get("a") is None, "a store that could not be opened must miss"
        assert cache.stats().entries == 0

        blocker.unlink()
        blocker.mkdir()
        worker.start()
        _join_within(worker)

        answer = cache.get("a")
        assert answer is not None and answer.body == b"x" * 10
        assert (cache.stats().entries, cache.stats().bytes) == (1, 10)
    finally:
        _close_when_idle(cache, worker)


def test_stats_answers_while_another_thread_opens_a_connection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`/pool` is open to any key, so reading the counts may not wait on a connection being opened.

    Opening takes the lock itself. A write path that took the lock first would deadlock against its
    own open, and every reader behind it — `stats` among them — would wait for a lock nothing can
    release.
    """
    cache = _cache(tmp_path)
    opening = threading.Event()
    release = threading.Event()
    real_open = cache._open

    def slow_open() -> sqlite3.Connection:
        opening.set()
        release.wait(5)  # bounded: a failed assertion below must not leave the thread waiting
        return real_open()

    monkeypatch.setattr(cache, "_open", slow_open)
    observed: list[CacheStats] = []
    worker = threading.Thread(target=lambda: cache.put("a", b"x"), name="slow-open", daemon=True)

    worker.start()
    try:
        assert opening.wait(5), "the write never reached the open"

        reader = threading.Thread(target=lambda: observed.append(cache.stats()), name="stats")
        reader.start()
        _join_within(reader)

        assert [stats.entries for stats in observed] == [0], "stats waited on another thread's open"

        release.set()
        _join_within(worker)
        after = cache.stats()
    finally:
        release.set()  # the assertion above must not leave the open waiting on its timeout
        _close_when_idle(cache, worker)

    assert (after.entries, after.bytes) == (1, 1)


class _CommitFailsOnce:
    """A connection whose first commit fails, then delegates to the real one.

    A disk that filled, a volume that went away: the write reached SQLite and the commit did not.
    """

    def __init__(self, connection: sqlite3.Connection) -> None:
        """Wrap one real connection.

        Parameters
        ----------
        connection : sqlite3.Connection
            The connection to delegate to.
        """
        self._connection = connection
        self.failures = 1

    def execute(self, sql: str, parameters: tuple[Any, ...] = ()) -> sqlite3.Cursor:
        """Delegate one statement."""
        return self._connection.execute(sql, parameters)

    def commit(self) -> None:
        """Fail the first commit, then commit for real."""
        if self.failures:
            self.failures -= 1
            raise sqlite3.OperationalError("disk I/O error")
        self._connection.commit()

    def rollback(self) -> None:
        """Delegate the rollback."""
        self._connection.rollback()


def test_a_write_that_did_not_commit_is_neither_stored_nor_counted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A failed commit is rolled back, so a later commit cannot store a row nothing counted.

    SQLite keeps the failed transaction open. Left alone, the next write's commit would persist both
    rows while the kept counts describe one, and the figure `/pool` publishes would no longer
    describe the file it claims to measure.
    """
    cache = ResultCache(tmp_path / "cache.sqlite", 10_000, enabled=True)
    failing = _CommitFailsOnce(cache._connection())
    monkeypatch.setattr(cache, "_connection", lambda: failing)
    try:
        with caplog.at_level(logging.WARNING, logger="biohack_gateway.cache"):
            cache.put("a", b"x" * 10)
        assert cache.stats().entries == 0, "a write that never committed was counted"

        cache.put("b", b"y" * 20)
        assert cache.get("a") is None, (
            "the failed write was committed later by somebody else's commit"
        )
        assert cache.get("b") is not None
        assert (cache.stats().entries, cache.stats().bytes) == (1, 20)
    finally:
        cache.close()


def test_switching_the_cache_off_answers_every_call_from_the_backend(
    tmp_path: Path, index_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`BIOHACK_CACHE=off` is a no-op store: every call forwards and no file is created.

    The host needs one variable and one restart to take the cache out of the answer path, and a
    disabled store must not even create the file it would have used.
    """
    path = tmp_path / "cache.sqlite"
    monkeypatch.setenv("BIOHACK_CACHE", "off")
    monkeypatch.setenv("BIOHACK_CACHE_PATH", str(path))
    backends = FakeBackends()

    with _client(tmp_path, index_dir, backends, None) as client:
        first = _predict(client, row=0)
        second = _predict(client, row=0)

    assert (first.status_code, second.status_code) == (200, 200)
    assert "cached" not in second.json()
    assert len(backends.predictions()) == 2
    assert not path.exists(), "a switched-off cache created its file anyway"


def _served_by_uvicorn(app: Any) -> Iterator[int]:
    """Run the application on a real listening socket, the way the host does.

    Concurrency is the property under test, and `TestClient` answers one request per call, so it
    cannot show four requests holding lanes at once. A real server can.

    Parameters
    ----------
    app : Any
        The application to serve.

    Yields
    ------
    int
        The port it listens on.
    """
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="off")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(500):
        if server.started:
            break
        time.sleep(0.01)
    yield port
    server.should_exit = True
    thread.join(5)
