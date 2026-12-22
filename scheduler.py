"""Run one notification scheduler alongside the dashboard server."""
import json
import fcntl
import threading
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
from Notifications import Notifications

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")


class NotificationDatabase:
  def __init__(self, database, state_path):
    self.database = database
    self.path = Path(state_path)

  def __getattr__(self, name):
    return getattr(self.database, name)

  def get_notification_state(self, key):
    if not self.path.exists():
      return None
    state = json.loads(self.path.read_text())
    return datetime.fromisoformat(state[key]) if key in state else None

  def set_notification_state(self, key, value):
    state = json.loads(self.path.read_text()) if self.path.exists() else {}
    state[key] = value.astimezone(timezone.utc).isoformat()
    self.path.parent.mkdir(parents=True, exist_ok=True)
    temporary = self.path.with_suffix('.tmp')
    temporary.write_text(json.dumps(state))
    os.replace(temporary, self.path)


def run_scheduler(database, state_path, stop_event):
  state_path = Path(state_path)
  state_path.parent.mkdir(parents=True, exist_ok=True)
  lock_path = state_path.with_suffix(state_path.suffix + ".lock")
  with lock_path.open("a") as lock:
    while not stop_event.is_set():
      try:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        break
      except BlockingIOError:
        stop_event.wait(30)
    else:
      return
    db = NotificationDatabase(database, state_path)
    notifications = Notifications(db)
    started = datetime.now(timezone.utc)
    logging.info("Dashboard notification scheduler started")
    while not stop_event.is_set():
      now = datetime.now(timezone.utc)
      try:
        last_data = db.latest_sample_time()
      except (FileNotFoundError, OSError):
        logging.warning("Collector database unavailable; monitoring for an outage")
        last_data = None
      except Exception:
        logging.exception("Could not read the latest monitor sample")
        last_data = None
      try:
        notifications.check(now, last_data, started)
      except Exception:
        logging.exception("Could not check notification schedule")
      stop_event.wait(30)


def start_scheduler(database):
  state_path = Path(os.getenv("NOTIFICATION_STATE_PATH", "var/notifications.json"))
  if not state_path.is_absolute():
    state_path = ROOT / state_path
  stop_event = threading.Event()
  thread = threading.Thread(target=run_scheduler, args=(database, state_path, stop_event),
                            name="notification-scheduler", daemon=True)
  thread.start()
  return stop_event, thread
