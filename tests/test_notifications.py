from datetime import datetime, timedelta, timezone

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "emonitor"))
from EMonitorDB import EMonitorDB as CollectorDB
from database import DashboardDatabase
from scheduler import NotificationDatabase


def EMonitorDB(path):
  writer = CollectorDB(path)
  db = NotificationDatabase(DashboardDatabase(path), path.with_suffix('.json'))
  db._connect = writer._connect
  return db
from Notifications import Notifications



def test_outage_alerts_repeat_and_survive_restart(tmp_path, monkeypatch):
  monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
  monkeypatch.setenv("SMTP_FROM", "sender@example.com")
  db = EMonitorDB(tmp_path / "test.db")
  notices = Notifications(db)
  sent = []
  monkeypatch.setattr(notices, "_send", lambda subject, body: sent.append(subject))
  start = datetime(2026, 12, 21, 12, tzinfo=timezone.utc)
  # Avoid an unrelated catch-up report.
  db.set_notification_state("weekly_report", start)
  notices.check(start + timedelta(minutes=29), None, start)
  assert sent == []
  notices.check(start + timedelta(minutes=30), None, start)
  notices.check(start + timedelta(hours=6), None, start)
  assert len(sent) == 1
  notices = Notifications(db)
  monkeypatch.setattr(notices, "_send", lambda subject, body: sent.append(subject))
  notices.check(start + timedelta(hours=6, minutes=30), None, start)
  assert len(sent) == 2
  notices.check(start + timedelta(hours=7), start + timedelta(hours=7), start)
  notices.check(start + timedelta(hours=7, minutes=30), start + timedelta(hours=7), start)
  assert len(sent) == 3


def test_weekly_report_once_and_retry_after_error(tmp_path, monkeypatch):
  monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
  monkeypatch.setenv("SMTP_FROM", "sender@example.com")
  db = EMonitorDB(tmp_path / "test.db")
  notices = Notifications(db)
  sent = []
  def send(subject, body, html=None, images=None):
    sent.append((subject, body, html))
    if len(sent) == 1:
      raise OSError("temporary")
  monkeypatch.setattr(notices, "_send", send)
  now = datetime(2026, 12, 21, 1, tzinfo=timezone.utc)  # Sunday 7pm Chicago
  notices.check(now, now, now)
  notices.check(now + timedelta(minutes=14), now, now)
  assert len(sent) == 1
  notices.check(now + timedelta(minutes=15), now, now)
  notices.check(now + timedelta(minutes=16), now, now)
  assert len(sent) == 2
  assert "No completed energy periods" in sent[-1][1]


def test_weekly_html_contains_daily_totals_cost_coverage_and_escaped_names(tmp_path):
  db = EMonitorDB(tmp_path / "test.db")
  with db._connect() as connection:
    connection.executemany(
      "INSERT INTO meta_data VALUES (?, ?, 0, 20, 120, 0)",
      [(1, "Main Power"), (2, "Solar Panels"), (3, "Kitchen <script>")],
    )
    connection.executemany(
      "INSERT INTO channel_usage VALUES (?, ?, ?, ?, 0, 0, 0, ?, 1, 100)",
      [
        ("2026-12-20T00:00:00+00:00", "2026-12-20T00:30:00+00:00", 1, 1000, 1800),
        ("2026-12-20T00:00:00+00:00", "2026-12-20T00:30:00+00:00", 2, 500, 1800),
        ("2026-12-20T00:00:00+00:00", "2026-12-20T00:30:00+00:00", 3, 300, 1800),
        ("2026-12-20T00:30:00+00:00", "2026-12-20T01:00:00+00:00", 1, 1000, 1800),
      ],
    )
    connection.execute("INSERT INTO comed_half_hour_prices VALUES (?, ?, 10, 1, 10, 1, ?)",
                       ("2026-12-20T00:00:00+00:00", "2026-12-20T00:30:00+00:00", "2026-12-20T01:00:00+00:00"))
  notices = Notifications(db, {"SMTP_HOST": "smtp.example.com", "SMTP_FROM": "sender@example.com", "COMED_VARIABLE_ADDON_CENTS_PER_KWH": "5"})
  sent = []
  notices._send = lambda subject, text, html, images: sent.append((subject, text, html))
  notices.send_weekly_report(datetime(2026, 12, 21, 1, tzinfo=timezone.utc))
  _, text, html = sent[0]
  assert "2.00 kWh" in html and "0.50 kWh" in html
  assert "$0.15 (partial)" in html
  assert "0.6% coverage" in html
  assert "Kitchen &lt;script&gt;" in html and "Kitchen <script>" not in html
  assert "Kitchen <script>" in text
  assert "Dec 13, 2026" in html and "Dec 20, 2026" in html


def test_html_email_has_plain_text_alternative(tmp_path, monkeypatch):
  notices = Notifications(EMonitorDB(tmp_path / "test.db"), {"SMTP_HOST": "smtp.example.com", "SMTP_FROM": "sender@example.com", "SMTP_SECURITY": "none"})
  messages = []
  class FakeSMTP:
    def __init__(self, *args, **kwargs): pass
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def send_message(self, message): messages.append(message)
  monkeypatch.setattr("Notifications.smtplib.SMTP", FakeSMTP)
  notices.send_weekly_report(datetime(2026, 12, 21, 1, tzinfo=timezone.utc))
  message = messages[0]
  assert message.get_content_type() == "multipart/alternative"
  assert [part.get_content_type() for part in message.iter_parts()] == ["text/plain", "multipart/related"]
  assert message.get_body(preferencelist=("html",)).get_content_type() == "text/html"


def test_graph_report_compares_weeks_and_independent_market_prices():
  from WeeklyReport import render
  end = datetime(2026, 12, 21, 0, tzinfo=timezone.utc)
  start = end - timedelta(days=7)
  def row(days_ago, channel, name, wh):
    timestamp = end - timedelta(days=days_ago)
    return {"period_start": timestamp.isoformat(), "period_end": (timestamp + timedelta(minutes=30)).isoformat(), "id": channel, "name": name, "energy_wh": wh, "measured_seconds": 1800, "market_price": None}
  rows = [row(2, 2, "Solar Panels", 3000), row(9, 2, "Solar Panels", 2000), row(2, 3, "Kitchen", 1000)]
  prices = [{"period_start": (end - timedelta(days=1)).isoformat(), "price": 8.0}]
  text, html, images = render(start, end, rows, 7.0, prices)
  assert "Change +1.00 kWh (+50.0%)" in html
  assert "Min 8.00 ¢ · Average 8.00 ¢ · Max 8.00" in html
  assert "Main Power · half-hour power" in html
  assert len(images) == 6 and all(data.startswith(b"\x89PNG") for data in images.values())
  assert all(f"cid:{name}" in html for name in images)
  assert "Kitchen: 1.00 kWh" in text


def test_history_uses_main_power_and_donut_includes_only_top_twenty(monkeypatch):
  import WeeklyReport
  end = datetime(2026, 12, 21, tzinfo=timezone.utc)
  start = end - timedelta(days=7)
  timestamp = end - timedelta(days=1)
  def row(channel, name, wh):
    return {"period_start": timestamp.isoformat(), "period_end": (timestamp + timedelta(minutes=30)).isoformat(), "id": channel, "name": name, "energy_wh": wh, "measured_seconds": 1800, "market_price": 5}
  rows = [row(1, "Main Power", 2000)] + [row(i + 2, f"Circuit {i:02}", 1000 - i) for i in range(25)]
  chart_values = []
  monkeypatch.setattr(WeeklyReport, "bars", lambda values, *args: chart_values.append(values) or b"png")
  donut_values = []
  monkeypatch.setattr(WeeklyReport, "donut", lambda values: donut_values.extend(values) or b"png")
  _, html, _ = WeeklyReport.render(start, end, rows, 7)
  assert max(v for v in chart_values[2] if v is not None) == 4000
  assert len(donut_values) == 20
  section = html.split("Where the circuits used energy", 1)[1].split("CIRCUIT POWER HISTORY", 1)[0]
  assert "Circuit 19" in section and "Circuit 20" not in section
  assert "shares of these circuits" in section


def test_weekly_rankings_compare_separate_periods_and_price_coverage():
  from WeeklyReport import render
  end = datetime(2026, 12, 21, tzinfo=timezone.utc)
  start = end - timedelta(days=7)
  def row(when, name, energy, price):
    return {"period_start": when.isoformat(), "period_end": (when + timedelta(minutes=30)).isoformat(), "id": 5, "name": name, "energy_wh": energy, "measured_seconds": 1800, "market_price": price}
  rows = [row(start + timedelta(days=1), "This week circuit", 2000, 5),
          row(start - timedelta(days=1), "Last week circuit", 1000, None)]
  text, html, _ = render(start, end, rows, 5, [])
  rankings = html.split("Top 20 circuits by energy", 1)[1].split("ComEd real-time prices", 1)[0]
  assert rankings.index("This week circuit") < rankings.index("Last week") < rankings.index("Last week circuit")
  assert "2.0 kWh" in rankings and "1.0 kWh" in rankings
  assert "$0.20" in rankings and "100.0%" in rankings
  assert "Last week top circuits:\nLast week circuit: 1.00 kWh" in text


def test_chart_axis_uses_same_coordinates_for_labels_grid_and_values():
  from WeeklyReport import _chart_canvas
  pixels, _, y = _chart_canvas([0, 100], 720, 180)
  assert y(100) == 25 and y(0) == 165
  for coordinate in (25, 60, 95, 130, 165):
    offset = (coordinate * 720 + 75) * 3
    assert tuple(pixels[offset:offset + 3]) == (227, 236, 224)
  _, _, y = _chart_canvas([-5, 15], 720, 180)
  assert y(15) == 25 and y(0) == 130 and y(-5) == 165
