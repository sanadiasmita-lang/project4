import re
import math
import sqlite3
from datetime import date, datetime

from flask import Flask, render_template, request, redirect, url_for, flash, g

app = Flask(__name__)
app.secret_key = "change-this-secret-key"

DB = "db.sqlite"
PER_PAGE = 5

# Price per night
ROOM_RATES = {
    "Single": 1500,
    "Double": 2500,
    "Deluxe": 4000,
    "Suite": 7000,
}
STATUSES = ["Booked", "Checked-In", "Checked-Out", "Cancelled"]

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
PHONE_RE = re.compile(r"^[6-9]\d{9}$")          # 10-digit Indian mobile number
NAME_RE = re.compile(r"^[A-Za-z][A-Za-z .'-]{1,58}$")


# ---------------------------------------------------------------- database
def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    con = sqlite3.connect(DB)
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS bookings (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            guest_name  TEXT    NOT NULL,
            email       TEXT    NOT NULL,
            phone       TEXT    NOT NULL,
            room_type   TEXT    NOT NULL,
            guests      INTEGER NOT NULL,
            check_in    TEXT    NOT NULL,
            check_out   TEXT    NOT NULL,
            days        INTEGER NOT NULL,
            total_cost  REAL    NOT NULL,
            status      TEXT    NOT NULL DEFAULT 'Booked',
            created_at  TEXT    NOT NULL
        )
        """
    )
    con.commit()
    con.close()


# -------------------------------------------------------------- validation
def validate(form, is_new=True):
    """Returns (errors, cleaned_data)."""
    errors = []
    data = {
        "guest_name": form.get("guest_name", "").strip(),
        "email": form.get("email", "").strip().lower(),
        "phone": form.get("phone", "").strip(),
        "room_type": form.get("room_type", "").strip(),
        "guests": form.get("guests", "").strip(),
        "check_in": form.get("check_in", "").strip(),
        "check_out": form.get("check_out", "").strip(),
        "status": form.get("status", "Booked").strip(),
    }

    if not NAME_RE.match(data["guest_name"]):
        errors.append("Guest name must be 2-59 characters (letters, spaces, . ' - only).")

    if not EMAIL_RE.match(data["email"]):
        errors.append("Enter a valid email address (e.g. name@example.com).")

    if not PHONE_RE.match(data["phone"]):
        errors.append("Phone must be a 10-digit mobile number starting with 6, 7, 8 or 9.")

    if data["room_type"] not in ROOM_RATES:
        errors.append("Select a valid room type.")

    try:
        g_count = int(data["guests"])
        if not 1 <= g_count <= 6:
            raise ValueError
        data["guests"] = g_count
    except ValueError:
        errors.append("Number of guests must be between 1 and 6.")

    if data["status"] not in STATUSES:
        errors.append("Select a valid status.")

    days = None
    try:
        ci = datetime.strptime(data["check_in"], "%Y-%m-%d").date()
        co = datetime.strptime(data["check_out"], "%Y-%m-%d").date()
        if co <= ci:
            errors.append("Check-out date must be after the check-in date.")
        else:
            days = (co - ci).days
            if days > 90:
                errors.append("A single booking cannot exceed 90 days.")
        if is_new and ci < date.today():
            errors.append("Check-in date cannot be in the past.")
    except ValueError:
        errors.append("Enter valid check-in and check-out dates.")

    # Automatic cost calculation: rate per night x number of days
    if not errors:
        data["days"] = days
        data["total_cost"] = ROOM_RATES[data["room_type"]] * days

    return errors, data


# ------------------------------------------------------------------ views
def render_index(form=None, errors=None, edit_id=None):
    db = get_db()

    q = request.args.get("q", "").strip()
    room_filter = request.args.get("room_type", "").strip()
    status_filter = request.args.get("status", "").strip()
    try:
        page = max(1, int(request.args.get("page", 1)))
    except ValueError:
        page = 1

    where, params = [], []
    if q:
        where.append("(guest_name LIKE ? OR email LIKE ? OR phone LIKE ?)")
        like = f"%{q}%"
        params += [like, like, like]
    if room_filter in ROOM_RATES:
        where.append("room_type = ?")
        params.append(room_filter)
    if status_filter in STATUSES:
        where.append("status = ?")
        params.append(status_filter)
    clause = (" WHERE " + " AND ".join(where)) if where else ""

    total = db.execute(f"SELECT COUNT(*) FROM bookings{clause}", params).fetchone()[0]
    pages = max(1, math.ceil(total / PER_PAGE))
    page = min(page, pages)

    rows = db.execute(
        f"SELECT * FROM bookings{clause} ORDER BY id DESC LIMIT ? OFFSET ?",
        params + [PER_PAGE, (page - 1) * PER_PAGE],
    ).fetchall()

    # Editing: load the record into the form
    if edit_id is None:
        edit_id = request.args.get("edit", type=int)
    if form is None:
        form = {}
        if edit_id:
            rec = db.execute("SELECT * FROM bookings WHERE id = ?", (edit_id,)).fetchone()
            if rec:
                form = dict(rec)
            else:
                edit_id = None

    return render_template(
        "index.html",
        bookings=rows,
        form=form,
        errors=errors or [],
        edit_id=edit_id,
        q=q,
        room_filter=room_filter,
        status_filter=status_filter,
        page=page,
        pages=pages,
        total=total,
        rates=ROOM_RATES,
        statuses=STATUSES,
        today=date.today().isoformat(),
    )


@app.route("/")
def index():
    return render_index()


@app.route("/add", methods=["POST"])
def add():
    errors, data = validate(request.form, is_new=True)
    if errors:
        return render_index(form=request.form, errors=errors)

    db = get_db()
    db.execute(
        """INSERT INTO bookings
           (guest_name, email, phone, room_type, guests, check_in, check_out,
            days, total_cost, status, created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (
            data["guest_name"], data["email"], data["phone"], data["room_type"],
            data["guests"], data["check_in"], data["check_out"], data["days"],
            data["total_cost"], data["status"], datetime.now().isoformat(timespec="seconds"),
        ),
    )
    db.commit()
    flash(f"Booking added. Total cost: ₹{data['total_cost']:,.2f} ({data['days']} night(s)).", "success")
    return redirect(url_for("index"))


@app.route("/update/<int:booking_id>", methods=["POST"])
def update(booking_id):
    errors, data = validate(request.form, is_new=False)
    if errors:
        return render_index(form=request.form, errors=errors, edit_id=booking_id)

    db = get_db()
    db.execute(
        """UPDATE bookings SET guest_name=?, email=?, phone=?, room_type=?, guests=?,
           check_in=?, check_out=?, days=?, total_cost=?, status=? WHERE id=?""",
        (
            data["guest_name"], data["email"], data["phone"], data["room_type"],
            data["guests"], data["check_in"], data["check_out"], data["days"],
            data["total_cost"], data["status"], booking_id,
        ),
    )
    db.commit()
    flash(f"Booking #{booking_id} updated. New total: ₹{data['total_cost']:,.2f}.", "success")
    return redirect(url_for("index"))


@app.route("/delete/<int:booking_id>", methods=["POST"])
def delete(booking_id):
    db = get_db()
    db.execute("DELETE FROM bookings WHERE id = ?", (booking_id,))
    db.commit()
    flash(f"Booking #{booking_id} deleted.", "warning")
    return redirect(url_for("index"))


@app.route("/dashboard")
def dashboard():
    db = get_db()

    summary = db.execute(
        """SELECT COUNT(*) AS total,
                  COALESCE(SUM(CASE WHEN status != 'Cancelled' THEN total_cost END), 0) AS revenue,
                  COALESCE(AVG(CASE WHEN status != 'Cancelled' THEN total_cost END), 0) AS avg_cost,
                  COALESCE(SUM(CASE WHEN status != 'Cancelled' THEN days END), 0) AS nights
           FROM bookings"""
    ).fetchone()

    by_room = db.execute(
        """SELECT room_type, COUNT(*) AS cnt,
                  COALESCE(SUM(CASE WHEN status != 'Cancelled' THEN total_cost END), 0) AS revenue
           FROM bookings GROUP BY room_type"""
    ).fetchall()
    room_map = {r["room_type"]: r for r in by_room}
    room_labels = list(ROOM_RATES.keys())
    room_counts = [room_map[r]["cnt"] if r in room_map else 0 for r in room_labels]
    room_revenue = [room_map[r]["revenue"] if r in room_map else 0 for r in room_labels]

    by_status = {r["status"]: r["cnt"] for r in db.execute(
        "SELECT status, COUNT(*) AS cnt FROM bookings GROUP BY status")}
    status_counts = [by_status.get(s, 0) for s in STATUSES]

    monthly = db.execute(
        """SELECT substr(check_in, 1, 7) AS month, COUNT(*) AS cnt,
                  COALESCE(SUM(CASE WHEN status != 'Cancelled' THEN total_cost END), 0) AS revenue
           FROM bookings GROUP BY month ORDER BY month"""
    ).fetchall()

    return render_template(
        "dashboard.html",
        summary=summary,
        room_labels=room_labels,
        room_counts=room_counts,
        room_revenue=room_revenue,
        status_labels=STATUSES,
        status_counts=status_counts,
        month_labels=[m["month"] for m in monthly],
        month_counts=[m["cnt"] for m in monthly],
        month_revenue=[m["revenue"] for m in monthly],
    )


if __name__ == "__main__":
    init_db()
    app.run(debug=True)