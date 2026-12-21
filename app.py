"""Live dashboard for data collected by the eMonitor application."""

from __future__ import annotations

import os
import hmac
import importlib.util
import secrets
from datetime import datetime, timezone
import sqlite3
from pathlib import Path

from dotenv import dotenv_values, load_dotenv
from flask import Flask, abort, flash, jsonify, redirect, render_template, request, session, url_for
from waitress import serve

from database import DashboardDatabase
from system_metrics import SystemMetrics


PROJECT_ROOT = Path(__file__).resolve().parent
load_dotenv(PROJECT_ROOT / ".env")


def create_app(
  database_path: str | Path | None = None,
  system_metrics: SystemMetrics | None = None,
) -> Flask:
  app = Flask(__name__)
  app.secret_key = os.getenv("DASHBOARD_SECRET_KEY") or secrets.token_hex(32)
  configured_path = database_path or os.getenv(
    "EMONITOR_DATABASE_PATH", "../emonitor/db/emonitor.db"
  )
  path = Path(configured_path)
  if not path.is_absolute():
    path = PROJECT_ROOT / path
  database = DashboardDatabase(
    path,
    latitude=float(os.getenv("SOLAR_LATITUDE", "41.8781")),
    longitude=float(os.getenv("SOLAR_LONGITUDE", "-87.6298")),
  )
  metrics = system_metrics or SystemMetrics()
  variable_addon = float(os.getenv(
    "COMED_VARIABLE_ADDON_CENTS_PER_KWH", "7.791438"
  ))

  @app.get("/")
  def dashboard():
    session.setdefault("csrf_token", secrets.token_urlsafe(32))
    return render_template("dashboard.html", csrf_token=session["csrf_token"])

  @app.post("/email/<kind>")
  def send_email(kind):
    token = session.get("csrf_token", "")
    if not token or not hmac.compare_digest(token, request.form.get("csrf_token", "")):
      abort(400)
    if kind not in {"test", "report"}:
      abort(404)
    try:
      collector_dir = Path(os.getenv("EMONITOR_APP_DIR", str(PROJECT_ROOT.parent / "emonitor"))).expanduser().resolve()
      spec = importlib.util.spec_from_file_location("emonitor_notifications", collector_dir / "Notifications.py")
      if spec is None or spec.loader is None:
        raise RuntimeError("Collector notification module not found")
      module = importlib.util.module_from_spec(spec)
      spec.loader.exec_module(module)
      config = {key: value for key, value in dotenv_values(collector_dir / ".env").items() if value is not None}
      config.update(os.environ)
      notifications = module.Notifications(database, config=config)
      if kind == "test":
        notifications.send_test()
        flash(f"Test email sent to {notifications.recipient}.", "success")
      else:
        notifications.send_weekly_report(datetime.now(timezone.utc))
        flash(f"Weekly report sent to {notifications.recipient}.", "success")
    except Exception:
      app.logger.exception("Could not send email")
      flash("Could not send email. Check the collector SMTP settings and dashboard log.", "error")
    return redirect(url_for("dashboard") + "#email-notifications")

  @app.get("/api/dashboard")
  def dashboard_data():
    requested_id = request.args.get("circuit_id", type=int)
    try:
      payload = database.snapshot(
        requested_id,
        variable_addon_cents_per_kwh=variable_addon,
      )
      payload["system"] = metrics.snapshot()
      return jsonify(payload)
    except (FileNotFoundError, sqlite3.DatabaseError, ValueError) as error:
      app.logger.warning("Could not read dashboard data: %s", error)
      return jsonify({"error": str(error)}), 503

  @app.get("/api/circuit-usage")
  def circuit_usage():
    period = request.args.get("period", "24h")
    try:
      return jsonify(database.circuit_usage(
        period,
        variable_addon_cents_per_kwh=variable_addon,
      ))
    except ValueError as error:
      return jsonify({"error": str(error)}), 400
    except (FileNotFoundError, sqlite3.DatabaseError) as error:
      app.logger.warning("Could not read circuit usage: %s", error)
      return jsonify({"error": str(error)}), 503

  @app.get("/api/solar-history")
  def solar_history():
    period = request.args.get("period", "14d")
    try:
      return jsonify(database.solar_history(period))
    except ValueError as error:
      return jsonify({"error": str(error)}), 400
    except (FileNotFoundError, sqlite3.DatabaseError) as error:
      app.logger.warning("Could not read solar history: %s", error)
      return jsonify({"error": str(error)}), 503

  @app.get("/api/circuit-history")
  def circuit_history():
    circuit_id = request.args.get("circuit_id", type=int)
    period = request.args.get("period", "30d")
    if circuit_id is None:
      return jsonify({"error": "circuit_id is required"}), 400
    try:
      return jsonify(database.circuit_history(
        circuit_id,
        period,
        variable_addon_cents_per_kwh=variable_addon,
      ))
    except ValueError as error:
      return jsonify({"error": str(error)}), 400
    except (FileNotFoundError, sqlite3.DatabaseError) as error:
      app.logger.warning("Could not read circuit history: %s", error)
      return jsonify({"error": str(error)}), 503

  return app


app = create_app()


if __name__ == "__main__":
  host = os.getenv("DASHBOARD_HOST", "127.0.0.1")
  port = int(os.getenv("DASHBOARD_PORT", "5000"))
  print(f"eMonitor dashboard available at http://{host}:{port}", flush=True)
  serve(app, host=host, port=port, threads=4)

