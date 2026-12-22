from app import create_app


def test_email_buttons_use_collector_and_protect_posts(tmp_path, monkeypatch):
  class FakeNotifications:
    def __init__(self, db):
      self.recipient = "paul@example.com"
      self.host = "smtp.example.com"
      self.sender = "sender@example.com"
    def send_test(self): pass
    def send_weekly_report(self, now): pass
  monkeypatch.setattr("app.Notifications", FakeNotifications)
  client = create_app(tmp_path / "db.sqlite").test_client()
  assert client.post("/email/test").status_code == 400
  page = client.get("/")
  assert b"Send test email" in page.data
  assert b"Email report for the past week" in page.data
  with client.session_transaction() as session:
    token = session["csrf_token"]
  for kind, message in [("test", b"Test email sent"), ("report", b"Weekly report sent")]:
    response = client.post(f"/email/{kind}", data={"csrf_token": token}, follow_redirects=True)
    assert message in response.data
  assert client.post("/email/other", data={"csrf_token": token}).status_code == 404


def test_email_error_is_reported(tmp_path, monkeypatch):
  monkeypatch.setenv("SMTP_HOST", "")
  monkeypatch.setenv("SMTP_FROM", "")
  client = create_app(tmp_path / "db.sqlite").test_client()
  client.get("/")
  with client.session_transaction() as session:
    token = session["csrf_token"]
  response = client.post("/email/test", data={"csrf_token": token}, follow_redirects=True)
  assert b"Email is not configured" in response.data


def test_report_button_uses_real_collector_report_and_read_only_database(tmp_path, monkeypatch):
  import sqlite3
  from pathlib import Path
  monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
  monkeypatch.setenv("SMTP_FROM", "sender@example.com")
  monkeypatch.setenv("SMTP_SECURITY", "none")
  monkeypatch.delenv("SMTP_USERNAME", raising=False)
  path = tmp_path / "data.db"
  with sqlite3.connect(path) as connection:
    connection.executescript('''
      CREATE TABLE meta_data (id INTEGER PRIMARY KEY, name TEXT);
      CREATE TABLE channel_usage (period_start TEXT, period_end TEXT, id INTEGER,
                                  energy_wh REAL, measured_seconds REAL);
      CREATE TABLE comed_half_hour_prices (period_start TEXT, period_end TEXT, average_price_cents_per_kwh REAL);
    ''')
  sent = []
  import smtplib
  class FakeSMTP:
    def __init__(self, *args, **kwargs): pass
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def send_message(self, message): sent.append(message)
  monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
  client = create_app(path).test_client()
  client.get("/")
  with client.session_transaction() as session:
    token = session["csrf_token"]
  response = client.post("/email/report", data={"csrf_token": token}, follow_redirects=True)
  assert b"Weekly report sent" in response.data
  assert sent[0].get_body(preferencelist=("html",)).get_content_type() == "text/html"
