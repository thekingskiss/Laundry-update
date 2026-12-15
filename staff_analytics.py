"""Staff attendance, order performance, and cashflow pages for the laundry app."""

import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta
from flask import abort, redirect, render_template, request, url_for


SHIFT_START = time(8, 0)
GRACE_MINUTES = 10
ATTENDANCE_FORMAT = "%Y-%m-%d %H:%M:%S"


def _connect(database):
    connection = sqlite3.connect(database)
    connection.row_factory = sqlite3.Row
    return connection


@contextmanager
def _database(database):
    connection = _connect(database)
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def init_staff_tables(database):
    """Create attendance tables and add order attribution to existing databases."""
    with _database(database) as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS staff (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT '',
                active INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE IF NOT EXISTS attendance (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                staff_id INTEGER NOT NULL REFERENCES staff(id),
                work_date TEXT NOT NULL,
                clock_in TEXT,
                clock_out TEXT,
                UNIQUE(staff_id, work_date)
            );
            CREATE TABLE IF NOT EXISTS absences (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                staff_id INTEGER NOT NULL REFERENCES staff(id),
                work_date TEXT NOT NULL,
                left_at TEXT NOT NULL,
                returned_at TEXT,
                reason TEXT NOT NULL DEFAULT ''
            );
            """
        )
        tables = {row["name"] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )}
        if "orders" in tables:
            columns = {row["name"] for row in connection.execute("PRAGMA table_info(orders)")}
            if "handled_by" not in columns:
                connection.execute("ALTER TABLE orders ADD COLUMN handled_by TEXT")


def _parse_timestamp(value):
    if not value:
        return None
    return datetime.fromisoformat(value)


def _duration_minutes(start, end):
    if not start or not end:
        return 0
    return max(0, int((end - start).total_seconds() // 60))


def _duration_label(total_minutes):
    return f"{total_minutes // 60}h {total_minutes % 60:02d}m"


def _period_range(period, today):
    if period == "weekly":
        start = today - timedelta(days=today.weekday())
        return start, today, "This week"
    if period == "monthly":
        start = today.replace(day=1)
        return start, today, today.strftime("%B %Y")
    return today, today, "Today"


def register_staff_pages(app, requires_login, database, shop, currency):
    """Register staff and analytics routes using the app's shared database and auth."""
    init_staff_tables(database)

    @app.route("/attendance")
    @requires_login
    def attendance_page():
        today = date.today()
        day = today.isoformat()
        current = datetime.now()
        latest_start = datetime.combine(today, SHIFT_START) + timedelta(minutes=GRACE_MINUTES)
        staff_rows = []
        absences = []
        counts = {"in": 0, "away": 0, "none": 0, "late": 0}

        with _database(database) as connection:
            staff = connection.execute(
                "SELECT * FROM staff WHERE active=1 ORDER BY name COLLATE NOCASE"
            ).fetchall()
            for member in staff:
                shift = connection.execute(
                    "SELECT * FROM attendance WHERE staff_id=? AND work_date=?",
                    (member["id"], day),
                ).fetchone()
                breaks = connection.execute(
                    "SELECT * FROM absences WHERE staff_id=? AND work_date=? ORDER BY id",
                    (member["id"], day),
                ).fetchall()
                open_break = any(row["returned_at"] is None for row in breaks)
                if shift is None:
                    state, label, style = "none", "Not in", "none"
                elif shift["clock_out"]:
                    state, label, style = "out", "Clocked out", "out"
                elif open_break:
                    state, label, style = "away", "Stepped out", "away"
                else:
                    state, label, style = "in", "On shift", "in"
                counts[state] += 1
                started = _parse_timestamp(shift["clock_in"]) if shift else None
                late = bool(started and started > latest_start)
                counts["late"] += int(late)
                break_minutes = sum(
                    _duration_minutes(
                        _parse_timestamp(item["left_at"]),
                        _parse_timestamp(item["returned_at"]) or current,
                    )
                    for item in breaks
                )
                staff_rows.append({
                    "id": member["id"], "name": member["name"], "role": member["role"],
                    "state": state, "label": label, "style": style, "late": late,
                    "clock_in": started.strftime("%H:%M") if started else "—",
                    "clock_out": (_parse_timestamp(shift["clock_out"]).strftime("%H:%M")
                                  if shift and shift["clock_out"] else "—"),
                    "break_time": _duration_label(break_minutes) if breaks else "—",
                })
                for item in breaks:
                    left = _parse_timestamp(item["left_at"])
                    returned = _parse_timestamp(item["returned_at"]) if item["returned_at"] else None
                    absences.append({
                        "name": member["name"], "left": left.strftime("%H:%M"),
                        "returned": returned.strftime("%H:%M") if returned else "Still away",
                        "duration": _duration_label(_duration_minutes(left, returned or current)),
                        "reason": item["reason"] or "—",
                    })

        return render_template(
            "attendance.html", shop=shop, currency=currency, page="attendance",
            rows=staff_rows, absences=absences, today=today.strftime("%A, %d %b %Y"),
            n_in=counts["in"], n_away=counts["away"], n_none=counts["none"],
            n_late=counts["late"], shift=SHIFT_START.strftime("%H:%M"),
            grace=GRACE_MINUTES,
        )

    @app.post("/attendance/staff")
    @requires_login
    def add_staff():
        name = request.form.get("name", "").strip()
        role = request.form.get("role", "").strip()
        if not name:
            abort(400, "Enter a staff member's name.")
        with _database(database) as connection:
            connection.execute("INSERT INTO staff(name, role) VALUES (?, ?)", (name[:100], role[:100]))
        return redirect(url_for("attendance_page"))

    @app.post("/attendance/<int:staff_id>/<action>")
    @requires_login
    def attendance_action(staff_id, action):
        if action not in {"in", "step_out", "back", "out"}:
            abort(404)
        today = date.today().isoformat()
        stamp = datetime.now().strftime(ATTENDANCE_FORMAT)
        with _database(database) as connection:
            member = connection.execute(
                "SELECT id FROM staff WHERE id=? AND active=1", (staff_id,)
            ).fetchone()
            if member is None:
                abort(404, "Staff member not found.")
            shift = connection.execute(
                "SELECT * FROM attendance WHERE staff_id=? AND work_date=?", (staff_id, today)
            ).fetchone()
            if action == "in" and shift is None:
                connection.execute(
                    "INSERT INTO attendance(staff_id, work_date, clock_in) VALUES (?, ?, ?)",
                    (staff_id, today, stamp),
                )
            elif action == "step_out" and shift and not shift["clock_out"]:
                open_break = connection.execute(
                    "SELECT 1 FROM absences WHERE staff_id=? AND work_date=? AND returned_at IS NULL",
                    (staff_id, today),
                ).fetchone()
                if open_break is None:
                    connection.execute(
                        "INSERT INTO absences(staff_id, work_date, left_at, reason) VALUES (?, ?, ?, ?)",
                        (staff_id, today, stamp, request.form.get("reason", "").strip()[:250]),
                    )
            elif action == "back" and shift and not shift["clock_out"]:
                connection.execute(
                    "UPDATE absences SET returned_at=? WHERE staff_id=? AND work_date=? AND returned_at IS NULL",
                    (stamp, staff_id, today),
                )
            elif action == "out" and shift and not shift["clock_out"]:
                connection.execute(
                    "UPDATE absences SET returned_at=? WHERE staff_id=? AND work_date=? AND returned_at IS NULL",
                    (stamp, staff_id, today),
                )
                connection.execute("UPDATE attendance SET clock_out=? WHERE id=?", (stamp, shift["id"]))
        return redirect(url_for("attendance_page"))

    @app.route("/analytics")
    @requires_login
    def analytics_page():
        period = request.args.get("period", "daily").lower()
        if period not in {"daily", "weekly", "monthly"}:
            period = "daily"
        today = date.today()
        start, end, label = _period_range(period, today)
        start_text, end_text = start.isoformat(), end.isoformat()
        day_count = (end - start).days + 1
        stamp_now = datetime.now()
        payment_day = "substr(COALESCE(NULLIF(paid_at, ''), date_received), 1, 10)"

        with _database(database) as connection:
            staff = connection.execute(
                "SELECT id, name FROM staff WHERE active=1 ORDER BY name COLLATE NOCASE"
            ).fetchall()
            staff_by_id = {str(member["id"]): member["name"] for member in staff}
            collected = connection.execute(
                f"SELECT COALESCE(SUM(amount), 0) FROM orders WHERE paid=1 AND {payment_day} BETWEEN ? AND ?",
                (start_text, end_text),
            ).fetchone()[0]
            outstanding = connection.execute(
                "SELECT COALESCE(SUM(amount), 0) FROM orders WHERE paid=0"
            ).fetchone()[0]
            order_count = connection.execute(
                "SELECT COUNT(*) FROM orders WHERE substr(date_received, 1, 10) BETWEEN ? AND ?",
                (start_text, end_text),
            ).fetchone()[0]
            totals_by_day = {
                row["day"]: row["total"] for row in connection.execute(
                    f"SELECT {payment_day} AS day, SUM(amount) AS total FROM orders "
                    f"WHERE paid=1 AND {payment_day} BETWEEN ? AND ? GROUP BY day",
                    (start_text, end_text),
                )
            }
            method_rows = connection.execute(
                f"SELECT COALESCE(payment_method, 'Unspecified') AS method, SUM(amount) AS total "
                f"FROM orders WHERE paid=1 AND {payment_day} BETWEEN ? AND ? "
                "GROUP BY payment_method ORDER BY total DESC",
                (start_text, end_text),
            ).fetchall()
            methods = [dict(method=row["method"], total=row["total"]) for row in method_rows]

            performance_rows = connection.execute(
                "SELECT handled_by, COUNT(*) AS order_count, COALESCE(SUM(amount), 0) AS order_value, "
                "COALESCE(SUM(CASE WHEN paid=1 THEN amount ELSE 0 END), 0) AS collected "
                "FROM orders WHERE substr(date_received, 1, 10) BETWEEN ? AND ? "
                "GROUP BY handled_by ORDER BY order_count DESC",
                (start_text, end_text),
            ).fetchall()
            performance = []
            unassigned = 0
            for row in performance_rows:
                staff_name = staff_by_id.get(str(row["handled_by"])) if row["handled_by"] else None
                if staff_name:
                    performance.append({
                        "name": staff_name, "orders": row["order_count"],
                        "value": row["order_value"], "collected": row["collected"],
                    })
                else:
                    unassigned += row["order_count"]

            attendance_summary = []
            present_days = 0
            for member in staff:
                shifts = connection.execute(
                    "SELECT * FROM attendance WHERE staff_id=? AND work_date BETWEEN ? AND ?",
                    (member["id"], start_text, end_text),
                ).fetchall()
                absence_rows = connection.execute(
                    "SELECT * FROM absences WHERE staff_id=? AND work_date BETWEEN ? AND ?",
                    (member["id"], start_text, end_text),
                ).fetchall()
                worked_minutes = sum(
                    _duration_minutes(
                        _parse_timestamp(shift["clock_in"]),
                        _parse_timestamp(shift["clock_out"]) or stamp_now,
                    )
                    for shift in shifts if shift["clock_in"]
                )
                away_minutes = sum(
                    _duration_minutes(
                        _parse_timestamp(item["left_at"]),
                        _parse_timestamp(item["returned_at"]) or stamp_now,
                    )
                    for item in absence_rows
                )
                late_count = sum(
                    bool(shift["clock_in"] and
                         _parse_timestamp(shift["clock_in"]).time() >
                         (datetime.combine(date.today(), SHIFT_START) + timedelta(minutes=GRACE_MINUTES)).time())
                    for shift in shifts
                )
                present_days += len(shifts)
                attendance_summary.append({
                    "name": member["name"], "days": len(shifts), "late": late_count,
                    "worked": _duration_label(worked_minutes),
                    "away": _duration_label(away_minutes),
                    "net": _duration_label(max(0, worked_minutes - away_minutes)),
                })

        daily_totals = []
        for offset in range(day_count):
            current_day = start + timedelta(days=offset)
            daily_totals.append({
                "label": current_day.strftime("%d %b") if day_count > 7 else current_day.strftime("%a %d"),
                "total": totals_by_day.get(current_day.isoformat(), 0) or 0,
            })
        max_total = max((row["total"] for row in daily_totals), default=0)
        for row in daily_totals:
            row["height"] = max(2, round(row["total"] / max_total * 100)) if max_total else 2

        expected_days = day_count * len(staff)
        attendance_rate = f"{round(present_days / expected_days * 100)}%" if expected_days else "—"
        return render_template(
            "analytics.html", shop=shop, page="analytics", period=period, label=label,
            start=start_text, end=end_text, currency=currency, collected=collected,
            outstanding=outstanding, order_count=order_count, attendance_rate=attendance_rate,
            daily_totals=daily_totals, methods=methods, performance=performance,
            unassigned=unassigned, attendance=attendance_summary,
        )
