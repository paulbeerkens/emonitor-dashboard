"""Persistent outage alerts and local-time weekly energy reports."""
import logging
import importlib.util
from pathlib import Path
import os
import smtplib
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from zoneinfo import ZoneInfo


class Notifications:
  def __init__(self, db, config=None):
    self.db = db
    config = os.environ if config is None else config
    self.logger = logging.getLogger("emonitor")
    self.host = config.get("SMTP_HOST", "")
    self.port = int(config.get("SMTP_PORT", "587"))
    self.username = config.get("SMTP_USERNAME", "")
    self.password = config.get("SMTP_PASSWORD", "")
    self.sender = config.get("SMTP_FROM", self.username)
    self.recipient = config.get("EMAIL_TO", "paulbeerkens@gmail.com")
    self.security = config.get("SMTP_SECURITY", "starttls").lower()
    if self.security not in {"starttls", "ssl", "none"}:
      raise ValueError("SMTP_SECURITY must be starttls, ssl, or none")
    self.zone = ZoneInfo(config.get("REPORT_TIMEZONE", "America/Chicago"))
    self.hour = int(config.get("WEEKLY_REPORT_HOUR", "19"))
    self.variable_addon = float(config.get("COMED_VARIABLE_ADDON_CENTS_PER_KWH", "7.791438"))
    if not 0 <= self.hour <= 23:
      raise ValueError("WEEKLY_REPORT_HOUR must be between 0 and 23")
    self.next_attempt = datetime.min.replace(tzinfo=timezone.utc)
    if not self.host or not self.sender:
      self.logger.warning("Email notifications disabled: configure SMTP_HOST and SMTP_FROM")

  def _send(self, subject, body, html=None, images=None):
    message = EmailMessage()
    message["From"] = self.sender
    message["To"] = self.recipient
    message["Subject"] = subject
    message.set_content(body)
    if html is not None:
      message.add_alternative(html, subtype="html")
      if images:
        html_part = message.get_payload()[-1]
        for name, image in images.items():
          html_part.add_related(image, maintype="image", subtype="png", cid=f"<{name}>", disposition="inline")
    smtp_class = smtplib.SMTP_SSL if self.security == "ssl" else smtplib.SMTP
    with smtp_class(self.host, self.port, timeout=15) as smtp:
      if self.security == "starttls":
        smtp.starttls()
      if self.username:
        smtp.login(self.username, self.password)
      smtp.send_message(message)

  def send_test(self):
    self._require_configuration()
    self._send("EMonitor: test email", "This is a test email from EMonitor.")

  def _require_configuration(self):
    if not self.host or not self.sender:
      raise ValueError("Email is not configured. Set SMTP_HOST and SMTP_FROM.")

  def send_weekly_report(self, end):
    self._require_configuration()
    report_end = end.astimezone(self.zone)
    report_start = report_end - timedelta(days=7)
    rows = self.db.weekly_report_data(report_end - timedelta(weeks=14), report_end)
    report_path = Path(__file__).with_name("WeeklyReport.py")
    spec = importlib.util.spec_from_file_location("emonitor_weekly_report", report_path)
    if spec is None or spec.loader is None:
      raise RuntimeError("Weekly report module not found")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    price_end = report_end.replace(hour=0, minute=0, second=0, microsecond=0)
    prices = self.db.weekly_market_prices(price_end - timedelta(days=7), price_end)
    text, html, images = module.render(report_start, report_end, rows, self.variable_addon, prices)
    self._send("EMonitor: weekly energy summary", text, html, images)

  def check(self, now, last_data, started_at):
    if not self.host or not self.sender or now < self.next_attempt:
      return
    try:
      outage_start = last_data or started_at
      last_alert = self.db.get_notification_state("outage_alert")
      if now - outage_start >= timedelta(minutes=30) and (
        last_alert is None or last_alert < outage_start or
        now - last_alert >= timedelta(hours=6)
      ):
        self._send("EMonitor: no data received", f"No monitor data has been recorded since {outage_start.isoformat()}.\nChecked at {now.isoformat()}.")
        self.db.set_notification_state("outage_alert", now)

      local = now.astimezone(self.zone)
      sunday = local.date() - timedelta(days=(local.weekday() - 6) % 7)
      report_end = datetime(sunday.year, sunday.month, sunday.day, self.hour, tzinfo=self.zone)
      last_report = self.db.get_notification_state("weekly_report")
      if local >= report_end and (last_report is None or last_report < report_end):
        self.send_weekly_report(report_end)
        self.db.set_notification_state("weekly_report", now)
    except Exception:
      self.next_attempt = now + timedelta(minutes=15)
      self.logger.exception("Could not send email notification; retrying in 15 minutes")
