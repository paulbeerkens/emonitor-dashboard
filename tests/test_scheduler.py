import fcntl
import threading
from datetime import datetime, timezone

from scheduler import run_scheduler


def test_scheduler_checks_once_and_stops(tmp_path, monkeypatch):
  done = threading.Event()
  calls = []
  sample = datetime(2026, 12, 20, tzinfo=timezone.utc)
  class Database:
    def latest_sample_time(self): return sample
  class Notices:
    def __init__(self, db): pass
    def check(self, now, last, started):
      calls.append(last)
      done.set()
  monkeypatch.setattr("scheduler.Notifications", Notices)
  run_scheduler(Database(), tmp_path / "state.json", done)
  assert calls == [sample]


def test_scheduler_waits_when_another_process_holds_lock(tmp_path, monkeypatch):
  state = tmp_path / "state.json"
  stopped = threading.Event()
  ran = threading.Event()
  monkeypatch.setattr("scheduler.Notifications", lambda db: ran.set())
  with (tmp_path / "state.json.lock").open("a") as lock:
    fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    thread = threading.Thread(target=run_scheduler, args=(object(), state, stopped))
    thread.start()
    stopped.set()
    thread.join(timeout=2)
  assert not thread.is_alive()
  assert not ran.is_set()
