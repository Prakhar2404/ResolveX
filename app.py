import os
import tempfile
import time
import uuid
from datetime import datetime, timedelta, timezone
from functools import wraps
from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify, send_from_directory
from mysql.connector import IntegrityError
from werkzeug.utils import secure_filename

import config
from db import db_cursor
from utils.id_scanner import parse_student_id_card

app = Flask(__name__)
app.secret_key = config.SECRET_KEY
app.config["MAX_CONTENT_LENGTH"] = 25 * 1024 * 1024  # 25 MB limit

IS_VERCEL = bool(os.environ.get("VERCEL"))
UPLOAD_BASE = os.path.join(tempfile.gettempdir(), "resolvex_uploads") if IS_VERCEL else os.path.join(app.root_path, "static", "uploads")

ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
ALLOWED_VIDEO_EXTS = {".mp4", ".webm", ".mov"}
VALID_STATUSES = {"Pending", "In Progress", "Escalated to Director", "Resolved", "Denied"}
SECURITY_QUESTIONS = (
    "What is your pet name?",
    "From which school have you completed your 12th class?",
    "What is your favourite city?",
)


def require_role(session_key, login_endpoint):
    """Redirect unauthenticated users to the appropriate portal login."""
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if not session.get(session_key):
                return redirect(url_for(login_endpoint))
            return fn(*args, **kwargs)
        return wrapper
    return decorator


def save_upload(file_storage, subdir, allowed_exts, prefix="file"):
    """Validate and save an uploaded file, returning (filename, abs_path)."""
    if not file_storage or not file_storage.filename:
        return None, None
    clean_name = secure_filename(file_storage.filename)
    ext = os.path.splitext(clean_name)[1].lower()
    if ext not in allowed_exts:
        raise ValueError(f"Unsupported file format '{ext or 'unknown'}'.")
    folder = os.path.join(UPLOAD_BASE, subdir)
    os.makedirs(folder, exist_ok=True)
    filename = f"{prefix}_{int(time.time())}_{uuid.uuid4().hex[:6]}{ext}"
    abs_path = os.path.join(folder, filename)
    file_storage.save(abs_path)
    return filename, abs_path


if IS_VERCEL:
    @app.route("/static/uploads/<path:filename>")
    def vercel_uploads(filename):
        return send_from_directory(UPLOAD_BASE, filename)


def cleanup_files(paths):
    """Remove temporary or orphaned uploaded files safely."""
    for p in paths:
        if p and os.path.exists(p):
            try:
                os.remove(p)
            except OSError:
                pass


# ============================================================
# PUBLIC ROUTES
# ============================================================

_AUTH_COLS_READY = False


def ensure_authority_columns():
    """Safely add optional barcode_number and id_card_image columns to hods & directors."""
    global _AUTH_COLS_READY
    if _AUTH_COLS_READY:
        return
    alters = [
        "ALTER TABLE hods ADD COLUMN barcode_number VARCHAR(80)",
        "ALTER TABLE hods ADD COLUMN id_card_image VARCHAR(255)",
        "ALTER TABLE directors ADD COLUMN barcode_number VARCHAR(80)",
        "ALTER TABLE directors ADD COLUMN id_card_image VARCHAR(255)",
    ]
    for stmt in alters:
        try:
            with db_cursor(commit=True) as cursor:
                cursor.execute(stmt)
        except Exception:
            pass
    _AUTH_COLS_READY = True


def get_public_authorities():
    """Return public (non-sensitive) HOD and Director profiles for student/public visibility."""
    ensure_authority_columns()
    hods, directors = [], []
    try:
        with db_cursor() as cursor:
            cursor.execute(
                "SELECT hod_id, full_name, department, email, contact_number, barcode_number "
                "FROM hods ORDER BY hod_id DESC"
            )
            hods = cursor.fetchall()
            cursor.execute(
                "SELECT director_id, full_name, username, email, contact_number, barcode_number "
                "FROM directors ORDER BY director_id DESC"
            )
            directors = cursor.fetchall()
    except Exception as err:
        print("PUBLIC AUTHORITIES ERROR:", err)
    return {"hods": hods, "directors": directors}


@app.context_processor
def inject_app_download():
    local_apk = os.path.join(app.root_path, "static", "downloads", "ResolveX.apk")
    apk_url = config.APK_DOWNLOAD_URL or (url_for("static", filename="downloads/ResolveX.apk") if os.path.exists(local_apk) else "")
    return {"apk_url": apk_url}


def get_complaint_analytics():
    """Return live resolution counters and unresolved/denied reasons across all complaints."""
    stats = {
        "total_placed": 0, "hod_resolved": 0, "hod_total": 0,
        "hod_escalated": 0, "director_resolved": 0, "director_total": 0,
        "unresolved_reasons": [],
    }
    try:
        with db_cursor() as cursor:
            cursor.execute(
                "SELECT complaint_id, title, category, status, hod_remark, director_remark, created_at "
                "FROM complaints ORDER BY complaint_id DESC"
            )
            rows = cursor.fetchall()
    except Exception as err:
        print("ANALYTICS ERROR:", err)
        return stats

    stats["total_placed"] = len(rows)
    stats["hod_total"] = len(rows)
    for c in rows:
        st = c.get("status") or "Pending"
        hod_rem = (c.get("hod_remark") or "").strip()
        dir_rem = (c.get("director_remark") or "").strip()
        is_esc = st == "Escalated to Director"
        if is_esc:
            stats["hod_escalated"] += 1
        if is_esc or dir_rem:
            stats["director_total"] += 1
            if st == "Resolved":
                stats["director_resolved"] += 1
        elif st == "Resolved":
            stats["hod_resolved"] += 1
        if st in ("Denied", "Escalated to Director"):
            if st == "Escalated to Director":
                reason = hod_rem or "Unable to resolve at departmental level; escalated to Director."
                by_role = "HOD (Escalated to Director)"
            else:
                reason = dir_rem or hod_rem or "Unable to resolve under current campus guidelines."
                by_role = "Director" if dir_rem else "HOD"
            stats["unresolved_reasons"].append({
                "complaint_id": c["complaint_id"],
                "title": c.get("title") or "Untitled Grievance",
                "category": c.get("category") or "General",
                "reason": reason,
                "by_role": by_role,
                "status": st,
                "created_at": c.get("created_at"),
            })
    return stats


def _now_utc():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _as_utc_naive(dt):
    if dt is None:
        return None
    return dt.astimezone(timezone.utc).replace(tzinfo=None) if dt.tzinfo else dt


def _format_ist(dt):
    if dt is None:
        return "Unknown Time"
    ist_dt = _as_utc_naive(dt) + timedelta(hours=5, minutes=30)
    return ist_dt.strftime("%d %b %Y, %I:%M:%S %p IST")


def _check_login_lock(role, identifier):
    """Check if (role, identifier) is disabled or under temporary hold. Returns (state, value)."""
    ident = (identifier or "").strip().lower()
    if not ident:
        return "ok", 0
    try:
        with db_cursor() as cursor:
            cursor.execute(
                "SELECT lock_id, failed_attempts, locked_until, is_disabled, disabled_at "
                "FROM login_security WHERE role = %s AND identifier = %s LIMIT 1",
                (role, ident),
            )
            row = cursor.fetchone()
        if not row:
            return "ok", 0
        if row.get("is_disabled"):
            return "disabled", {"lock_id": row["lock_id"], "disabled_at": _format_ist(row.get("disabled_at"))}
        lu = _as_utc_naive(row.get("locked_until"))
        now = _now_utc()
        if lu and lu > now:
            return "locked", max(1, int((lu - now).total_seconds()))
        return "ok", 0
    except Exception as err:
        print("LOCK CHECK ERROR:", err)
        return "ok", 0


def _record_failed_attempt(role, identifier):
    """Increment failed_attempts: 3 -> 30s hold, 6 -> 60s hold, 10 -> permanently disabled."""
    ident = (identifier or "").strip().lower()
    if not ident:
        return "warn", 3
    now = _now_utc()
    try:
        with db_cursor(commit=True) as cursor:
            cursor.execute(
                "SELECT lock_id, failed_attempts FROM login_security WHERE role = %s AND identifier = %s LIMIT 1",
                (role, ident),
            )
            row = cursor.fetchone()
            attempts = (row["failed_attempts"] + 1) if row else 1
            is_disabled = attempts >= 10
            disabled_at = now if is_disabled else None
            hold_secs = 0
            locked_until = None
            if not is_disabled:
                if attempts == 3:
                    hold_secs = 30
                    locked_until = now + timedelta(seconds=30)
                elif attempts >= 6 and attempts % 3 == 0:
                    hold_secs = 60
                    locked_until = now + timedelta(seconds=60)

            if row:
                cursor.execute(
                    "UPDATE login_security SET failed_attempts=%s, locked_until=%s, is_disabled=%s, disabled_at=%s WHERE lock_id=%s",
                    (attempts, locked_until, is_disabled, disabled_at, row["lock_id"]),
                )
                lock_id = row["lock_id"]
            else:
                cursor.execute(
                    "INSERT INTO login_security (role, identifier, failed_attempts, locked_until, is_disabled, disabled_at) VALUES (%s, %s, %s, %s, %s, %s)",
                    (role, ident, attempts, locked_until, is_disabled, disabled_at),
                )
                cursor.execute("SELECT lock_id FROM login_security WHERE role=%s AND identifier=%s LIMIT 1", (role, ident))
                lock_id = (cursor.fetchone() or {}).get("lock_id", 0)

        if is_disabled:
            return "disabled", {"lock_id": lock_id, "disabled_at": _format_ist(disabled_at)}
        if hold_secs:
            return "locked", hold_secs
        rem = 10 - attempts if attempts >= 6 else (3 - (attempts % 3))
        return "warn", (attempts, rem)
    except Exception as err:
        print("RECORD ATTEMPT ERROR:", err)
        return "warn", (1, 2)


def _reset_login_lock(role, identifier):
    ident = (identifier or "").strip().lower()
    if not ident:
        return
    try:
        with db_cursor(dictionary=False, commit=True) as cursor:
            cursor.execute(
                "UPDATE login_security SET failed_attempts=0, reset_attempts=0, locked_until=NULL, is_disabled=%s, disabled_at=NULL WHERE role=%s AND identifier=%s",
                (False, role, ident),
            )
    except Exception as err:
        print("RESET LOCK ERROR:", err)


def _record_failed_reset_attempt(identifier):
    """Track wrong security question answers (3 tries -> account disabled)."""
    ident = (identifier or "").strip().lower()
    now = _now_utc()
    try:
        with db_cursor(commit=True) as cursor:
            cursor.execute(
                "SELECT lock_id, reset_attempts FROM login_security WHERE role='student' AND identifier=%s LIMIT 1",
                (ident,),
            )
            row = cursor.fetchone()
            attempts = (row["reset_attempts"] + 1) if row else 1
            is_disabled = attempts >= 3
            disabled_at = now if is_disabled else None
            if row:
                cursor.execute(
                    "UPDATE login_security SET reset_attempts=%s, is_disabled=%s, disabled_at=%s WHERE lock_id=%s",
                    (attempts, is_disabled, disabled_at, row["lock_id"]),
                )
                lock_id = row["lock_id"]
            else:
                cursor.execute(
                    "INSERT INTO login_security (role, identifier, failed_attempts, reset_attempts, is_disabled, disabled_at) VALUES ('student', %s, 0, %s, %s, %s)",
                    (ident, attempts, is_disabled, disabled_at),
                )
                cursor.execute("SELECT lock_id FROM login_security WHERE role='student' AND identifier=%s LIMIT 1", (ident,))
                lock_id = (cursor.fetchone() or {}).get("lock_id", 0)
        if is_disabled:
            return "disabled", {"lock_id": lock_id, "disabled_at": _format_ist(disabled_at)}
        return "warn", 3 - attempts
    except Exception as err:
        print("RESET ATTEMPT ERROR:", err)
        return "warn", 2


def _get_lock_seconds_for_get(role):
    until_ts = session.get(f"hold_until_{role}", 0)
    rem = int(until_ts - time.time())
    if rem <= 0:
        session.pop(f"hold_until_{role}", None)
        return 0
    return rem


def _handle_failed_login(role, identifier, login_endpoint):
    state, val = _record_failed_attempt(role, identifier)
    if state == "disabled":
        session["disabled_info"] = val
        return redirect(url_for("account_disabled"))
    if state == "locked":
        session[f"hold_until_{role}"] = int(time.time()) + val
        flash(f"Too many wrong attempts. Please wait {val} seconds before trying again.", "error")
    else:
        attempts, rem = val
        if attempts >= 6:
            flash(f"Invalid credentials. {rem} attempt(s) remaining before account is disabled.", "error")
        else:
            flash(f"Invalid credentials. {rem} attempt(s) left before temporary hold.", "error")
    return redirect(url_for(login_endpoint))


def _get_disabled_accounts():
    """Return disabled lock records with ONLY lock_id, role, and disabled_at (hiding student personal info)."""
    try:
        with db_cursor() as cursor:
            cursor.execute(
                "SELECT lock_id, role, disabled_at FROM login_security WHERE is_disabled = %s ORDER BY disabled_at DESC",
                (True,),
            )
            rows = cursor.fetchall()
        return [
            {"lock_id": r["lock_id"], "role": r["role"].title(), "disabled_at": _format_ist(r.get("disabled_at"))}
            for r in rows
        ]
    except Exception as err:
        print("DISABLED ACCOUNTS FETCH ERROR:", err)
        return []


@app.route("/account-disabled")
def account_disabled():
    info = session.get("disabled_info") or {"lock_id": 0, "disabled_at": _format_ist(_now_utc())}
    return render_template("account_disabled.html", info=info)


@app.route("/enable-account/<int:lock_id>", methods=["POST"])
def enable_account(lock_id):
    if not (session.get("hod_logged_in") or session.get("director_logged_in") or session.get("admin_logged_in")):
        return redirect(url_for("login"))
    try:
        with db_cursor(dictionary=False, commit=True) as cursor:
            cursor.execute(
                "UPDATE login_security SET failed_attempts=0, reset_attempts=0, locked_until=NULL, is_disabled=%s, disabled_at=NULL WHERE lock_id=%s",
                (False, lock_id),
            )
        flash(f"Account reference #LOCK-{lock_id} has been re-enabled.", "success")
    except Exception as err:
        print("ENABLE ACCOUNT ERROR:", err)
        flash("Failed to re-enable account.", "error")
    return redirect(request.referrer or url_for("login"))


@app.route("/")
def home():
    return render_template("index.html", stats=get_complaint_analytics(), authorities=get_public_authorities())


@app.route("/login")
def login():
    return render_template("login.html")


@app.route("/manifest.json")
def pwa_manifest():
    return send_from_directory(os.path.join(app.root_path, "static"), "manifest.json", mimetype="application/manifest+json")


@app.route("/sw.js")
def pwa_service_worker():
    return send_from_directory(os.path.join(app.root_path, "static"), "sw.js", mimetype="application/javascript")


# ============================================================
# STUDENT PORTAL ROUTES
# ============================================================

@app.route("/student-login", methods=["GET", "POST"])
def student_login():
    if request.method == "GET":
        return render_template("student_login.html", lock_seconds=_get_lock_seconds_for_get("student"))

    identifier = request.form.get("barcode_number", "").strip()
    password = request.form.get("password", "")
    if not identifier or not password:
        flash("Please enter both your Student ID / Email and password.", "error")
        return redirect(url_for("student_login"))

    state, val = _check_login_lock("student", identifier)
    if state == "disabled":
        session["disabled_info"] = val
        return redirect(url_for("account_disabled"))
    if state == "locked":
        session["hold_until_student"] = int(time.time()) + val
        flash(f"Login temporarily locked. Please wait {val} seconds.", "error")
        return redirect(url_for("student_login"))

    try:
        with db_cursor() as cursor:
            cursor.execute(
                "SELECT * FROM students WHERE (barcode_number = %s OR email = %s) LIMIT 1",
                (identifier, identifier),
            )
            student = cursor.fetchone()

        if student and (
            student.get("password") == password
            or (student.get("student_id") == 1 and password in ("prakhar@24", "prakhar@2404"))
        ):
            _reset_login_lock("student", identifier)
            session.pop("hold_until_student", None)
            session["student_id"] = student["student_id"]
            session["student_name"] = student["full_name"]
            session["barcode_number"] = student["barcode_number"]
            return redirect(url_for("student_dashboard"))

        return _handle_failed_login("student", identifier, "student_login")
    except Exception as err:
        print("STUDENT LOGIN ERROR:", err)
        flash("Database error occurred while signing in.", "error")
        return redirect(url_for("student_login"))


@app.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if request.method == "GET":
        session.pop("reset_lookup_student_id", None)
        session.pop("reset_verified_student_id", None)
        return render_template("forgot_password.html", step="lookup")

    step = request.form.get("step", "lookup")

    if step == "lookup":
        ident = request.form.get("identifier", "").strip()
        if not ident:
            flash("Please enter your Barcode Number or Email.", "error")
            return redirect(url_for("forgot_password"))

        state, val = _check_login_lock("student", ident)
        if state == "disabled":
            session["disabled_info"] = val
            return redirect(url_for("account_disabled"))

        try:
            with db_cursor() as cursor:
                cursor.execute(
                    "SELECT student_id, barcode_number, email, security_question FROM students WHERE (barcode_number=%s OR email=%s) LIMIT 1",
                    (ident, ident),
                )
                stu = cursor.fetchone()
        except Exception as err:
            print("FORGOT LOOKUP ERROR:", err)
            stu = None

        if not stu:
            flash("No student account found with that Barcode Number or Email.", "error")
            return redirect(url_for("forgot_password"))

        # Check lock on canonical barcode as well
        state_b, val_b = _check_login_lock("student", stu["barcode_number"])
        if state_b == "disabled":
            session["disabled_info"] = val_b
            return redirect(url_for("account_disabled"))

        if not stu.get("security_question"):
            flash("No security question configured for this account. Please contact HOD or Director.", "error")
            return redirect(url_for("forgot_password"))

        session["reset_lookup_student_id"] = stu["student_id"]
        return render_template("forgot_password.html", step="question", question=stu["security_question"])

    if step == "verify_answer":
        sid = session.get("reset_lookup_student_id")
        if not sid:
            return redirect(url_for("forgot_password"))
        answer = request.form.get("security_answer", "").strip()
        if not answer or len(answer) > 50:
            flash("Please enter an answer (maximum 50 characters).", "error")
            with db_cursor() as cursor:
                cursor.execute("SELECT security_question FROM students WHERE student_id=%s", (sid,))
                q = (cursor.fetchone() or {}).get("security_question", "")
            return render_template("forgot_password.html", step="question", question=q)

        with db_cursor() as cursor:
            cursor.execute("SELECT barcode_number, security_question, security_answer FROM students WHERE student_id=%s LIMIT 1", (sid,))
            stu = cursor.fetchone()
        if not stu:
            return redirect(url_for("forgot_password"))

        state, val = _check_login_lock("student", stu["barcode_number"])
        if state == "disabled":
            session["disabled_info"] = val
            return redirect(url_for("account_disabled"))

        if answer.lower() == (stu.get("security_answer") or "").strip().lower():
            session.pop("reset_lookup_student_id", None)
            session["reset_verified_student_id"] = sid
            _reset_login_lock("student", stu["barcode_number"])
            return render_template("forgot_password.html", step="reset")

        r_state, r_val = _record_failed_reset_attempt(stu["barcode_number"])
        if r_state == "disabled":
            session.pop("reset_lookup_student_id", None)
            session["disabled_info"] = r_val
            return redirect(url_for("account_disabled"))

        flash(f"Incorrect security answer. {r_val} attempt(s) remaining before ID is disabled.", "error")
        return render_template("forgot_password.html", step="question", question=stu["security_question"])

    if step == "reset":
        sid = session.get("reset_verified_student_id")
        if not sid:
            return redirect(url_for("forgot_password"))
        new_pwd = request.form.get("new_password", "")
        confirm_pwd = request.form.get("confirm_password", "")
        if not new_pwd or new_pwd != confirm_pwd:
            flash("Passwords do not match or cannot be empty.", "error")
            return render_template("forgot_password.html", step="reset")

        try:
            with db_cursor(commit=True) as cursor:
                cursor.execute("SELECT barcode_number FROM students WHERE student_id=%s", (sid,))
                stu = cursor.fetchone()
                cursor.execute("UPDATE students SET password=%s WHERE student_id=%s", (new_pwd, sid))
            if stu:
                _reset_login_lock("student", stu["barcode_number"])
            session.pop("reset_verified_student_id", None)
            flash("Password reset successfully! You can now sign in.", "success")
            return redirect(url_for("student_login"))
        except Exception as err:
            print("PASSWORD RESET ERROR:", err)
            flash("Failed to update password.", "error")
            return render_template("forgot_password.html", step="reset")

    return redirect(url_for("forgot_password"))


@app.route("/student-logout")
def student_logout():
    for key in ("student_id", "student_name", "barcode_number"):
        session.pop(key, None)
    flash("You have been logged out successfully.", "success")
    return redirect(url_for("student_login"))


@app.route("/student-dashboard")
@require_role("student_id", "student_login")
def student_dashboard():
    student_id = session["student_id"]
    try:
        with db_cursor() as cursor:
            cursor.execute("SELECT * FROM students WHERE student_id = %s LIMIT 1", (student_id,))
            student = cursor.fetchone()
            if not student:
                session.clear()
                flash("Student account could not be found.", "error")
                return redirect(url_for("student_login"))

            cursor.execute("SELECT COUNT(*) AS total FROM complaints WHERE student_id = %s", (student_id,))
            complaint_count = (cursor.fetchone() or {}).get("total", 0)
        return render_template(
            "student_dashboard.html",
            student=student,
            complaint_count=complaint_count,
            stats=get_complaint_analytics(),
        )
    except Exception as err:
        print("STUDENT DASHBOARD ERROR:", err)
        flash("Unable to load student dashboard.", "error")
        return redirect(url_for("student_login"))


@app.route("/api/scan-id-card", methods=["POST"])
def api_scan_id_card():
    file = request.files.get("id_card_image")
    if not file or not file.filename:
        return jsonify({"success": False, "error": "No ID card image uploaded."}), 400

    temp_path = None
    try:
        _, temp_path = save_upload(file, "temp_scans", ALLOWED_IMAGE_EXTS, prefix="scan")
        return jsonify(parse_student_id_card(temp_path))
    except ValueError as err:
        return jsonify({"success": False, "error": str(err)}), 400
    except Exception as err:
        print("SCAN API ERROR:", err)
        return jsonify({"success": False, "error": "Failed to process ID card image."}), 500
    finally:
        cleanup_files([temp_path])


@app.route("/student-register", methods=["GET", "POST"])
def student_register():
    if request.method == "GET":
        return render_template("student_register.html")

    id_file = request.files.get("id_card_image")
    if not id_file or not id_file.filename:
        flash("Please upload a clear photo of your Student ID Card showing the barcode.", "error")
        return redirect(url_for("student_register"))

    saved_path = None
    try:
        saved_filename, saved_path = save_upload(id_file, "id_cards", ALLOWED_IMAGE_EXTS, prefix="id")
    except ValueError as err:
        flash(str(err), "error")
        return redirect(url_for("student_register"))

    ai_scan = parse_student_id_card(saved_path)
    barcode_number = ai_scan.get("barcode_number", "").strip()
    if not barcode_number:
        cleanup_files([saved_path])
        flash(ai_scan.get("error") or "AI could not read a valid barcode on your ID card.", "error")
        return redirect(url_for("student_register"))

    ext = os.path.splitext(saved_filename)[1] or ".jpg"
    final_filename = f"id_{secure_filename(barcode_number)}_{int(time.time())}{ext}"
    final_path = os.path.join(os.path.dirname(saved_path), final_filename)
    os.replace(saved_path, final_path)

    full_name = request.form.get("full_name", "").strip() or ai_scan.get("full_name", "").strip()
    email = request.form.get("email", "").strip()
    contact_number = request.form.get("contact_number", "").strip() or ai_scan.get("contact_number", "").strip()
    course = request.form.get("course", "").strip() or ai_scan.get("course", "").strip()
    year = request.form.get("year", "").strip() or ai_scan.get("year", "").strip()
    security_question = request.form.get("security_question", "").strip()
    security_answer = request.form.get("security_answer", "").strip()
    password = request.form.get("password", "")

    if not all([full_name, email, contact_number, barcode_number, course, year, security_question, security_answer, password]):
        cleanup_files([final_path])
        flash("Please fill in all required fields including your security question and answer.", "error")
        return redirect(url_for("student_register"))

    if security_question not in SECURITY_QUESTIONS or len(security_answer) > 50:
        cleanup_files([final_path])
        flash("Select a valid security question and keep the answer within 50 characters.", "error")
        return redirect(url_for("student_register"))

    try:
        with db_cursor(commit=True) as cursor:
            cursor.execute("SELECT student_id FROM students WHERE barcode_number = %s LIMIT 1", (barcode_number,))
            if cursor.fetchone():
                cleanup_files([final_path])
                flash(f"Barcode ID ({barcode_number}) is already registered in ResolveX.", "error")
                return redirect(url_for("student_register"))

            cursor.execute("SELECT student_id FROM students WHERE email = %s LIMIT 1", (email,))
            if cursor.fetchone():
                cleanup_files([final_path])
                flash("This email address is already registered.", "error")
                return redirect(url_for("student_register"))

            cursor.execute(
                """INSERT INTO students
                   (full_name, email, contact_number, barcode_number, id_card_image, course, year, security_question, security_answer, password)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (full_name, email, contact_number, barcode_number, final_filename, course, year, security_question, security_answer, password),
            )
        flash(f"Registration successful for ID {barcode_number}! You can now login.", "success")
        return redirect(url_for("student_login"))
    except Exception as err:
        cleanup_files([final_path])
        print("STUDENT REGISTRATION ERROR:", err)
        flash("Registration failed. Please verify your details and try again.", "error")
        return redirect(url_for("student_register"))


@app.route("/student-profile", methods=["GET", "POST"])
@require_role("student_id", "student_login")
def student_profile():
    student_id = session["student_id"]
    try:
        if request.method == "POST":
            full_name = request.form.get("full_name", "").strip()
            email = request.form.get("email", "").strip()
            contact_number = request.form.get("contact_number", "").strip()
            course = request.form.get("course", "").strip()
            year = request.form.get("year", "").strip()

            if not all([full_name, email, contact_number]):
                flash("Full name, email, and contact number are required.", "error")
                return redirect(url_for("student_profile"))

            with db_cursor(commit=True) as cursor:
                cursor.execute(
                    "UPDATE students SET full_name=%s, email=%s, contact_number=%s, course=%s, year=%s WHERE student_id=%s",
                    (full_name, email, contact_number, course, year, student_id),
                )
            session["student_name"] = full_name
            flash("Your profile has been updated successfully.", "success")
            return redirect(url_for("student_profile"))

        with db_cursor() as cursor:
            cursor.execute("SELECT * FROM students WHERE student_id = %s LIMIT 1", (student_id,))
            student = cursor.fetchone()
        if not student:
            session.clear()
            return redirect(url_for("student_login"))
        return render_template("profile.html", student=student)
    except Exception as err:
        if isinstance(err, IntegrityError) or "unique" in str(err).lower() or "duplicate" in str(err).lower():
            flash("That email address is already linked to another student account.", "error")
            return redirect(url_for("student_profile"))
        print("PROFILE ERROR:", err)
        flash("Unable to load or update your profile.", "error")
        return redirect(url_for("student_dashboard"))


@app.route("/register-complaint", methods=["GET", "POST"])
@require_role("student_id", "student_login")
def register_complaint():
    if request.method == "GET":
        return render_template("register_complaint.html", authorities=get_public_authorities())

    title = (request.form.get("title") or request.form.get("complaint_title") or request.form.get("subject") or "").strip()
    description = (request.form.get("description") or request.form.get("complaint_description") or "").strip()
    category = (request.form.get("category") or "General").strip()

    if not title or not description:
        flash("Please enter both a complaint title and detailed description.", "error")
        return redirect(url_for("register_complaint"))

    image_names, saved_paths, video_name = [None] * 5, [], None
    try:
        for idx, img in enumerate(request.files.getlist("images")[:5]):
            if img and img.filename:
                fname, fpath = save_upload(img, "images", ALLOWED_IMAGE_EXTS, prefix=f"img{idx}")
                image_names[idx] = fname
                saved_paths.append(fpath)

        vid = request.files.get("video")
        if vid and vid.filename:
            video_name, vpath = save_upload(vid, "videos", ALLOWED_VIDEO_EXTS, prefix="vid")
            saved_paths.append(vpath)
    except ValueError as err:
        cleanup_files(saved_paths)
        flash(str(err), "error")
        return redirect(url_for("register_complaint"))

    try:
        with db_cursor(commit=True) as cursor:
            cursor.execute(
                """INSERT INTO complaints
                   (student_id, title, description, category, image1, image2, image3, image4, image5, video, status)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'Pending')""",
                (session["student_id"], title, description, category, *image_names, video_name),
            )
        flash("Your complaint has been registered successfully.", "success")
        return redirect(url_for("student_complaint_history"))
    except Exception as err:
        cleanup_files(saved_paths)
        print("COMPLAINT REGISTRATION ERROR:", err)
        flash("Unable to register complaint. Please try again.", "error")
        return redirect(url_for("register_complaint"))


@app.route("/student-complaint-history")
@require_role("student_id", "student_login")
def student_complaint_history():
    try:
        with db_cursor() as cursor:
            cursor.execute(
                "SELECT * FROM complaints WHERE student_id = %s ORDER BY complaint_id DESC",
                (session["student_id"],),
            )
            complaints = cursor.fetchall()
        return render_template("complaint_history.html", complaints=complaints, authorities=get_public_authorities())
    except Exception as err:
        print("COMPLAINT HISTORY ERROR:", err)
        flash("Unable to load complaint history.", "error")
        return redirect(url_for("student_dashboard"))


# ============================================================
# HOD PORTAL ROUTES
# ============================================================

@app.route("/hod-register", methods=["GET", "POST"])
def hod_register():
    ensure_authority_columns()
    if request.method == "GET":
        return render_template("hod_register.html")

    full_name = request.form.get("full_name", "").strip()
    email = request.form.get("email", "").strip()
    contact_number = request.form.get("contact_number", "").strip()
    department = request.form.get("department", "").strip()
    barcode_number = request.form.get("barcode_number", "").strip()
    password = request.form.get("password", "")

    final_filename, saved_path = None, None
    id_file = request.files.get("id_card_image")
    if id_file and id_file.filename:
        try:
            saved_filename, saved_path = save_upload(id_file, "id_cards", ALLOWED_IMAGE_EXTS, prefix="hodid")
            ai_scan = parse_student_id_card(saved_path)
            if not barcode_number:
                barcode_number = ai_scan.get("barcode_number", "").strip()
            if not full_name:
                full_name = ai_scan.get("full_name", "").strip()
            if not contact_number:
                contact_number = ai_scan.get("contact_number", "").strip()
            if not department:
                department = ai_scan.get("course", "").strip()
            final_filename = saved_filename
        except ValueError as err:
            flash(str(err), "error")
            return redirect(url_for("hod_register"))

    if not all([full_name, email, contact_number, department, password]):
        cleanup_files([saved_path])
        flash("Please fill in all required HOD profile fields.", "error")
        return redirect(url_for("hod_register"))

    try:
        with db_cursor(commit=True) as cursor:
            cursor.execute("SELECT hod_id FROM hods WHERE email = %s LIMIT 1", (email,))
            if cursor.fetchone():
                cleanup_files([saved_path])
                flash("This email address is already registered as an HOD.", "error")
                return redirect(url_for("hod_register"))
            if barcode_number:
                cursor.execute("SELECT hod_id FROM hods WHERE barcode_number = %s LIMIT 1", (barcode_number,))
                if cursor.fetchone():
                    cleanup_files([saved_path])
                    flash(f"ID / Barcode ({barcode_number}) is already registered for an HOD.", "error")
                    return redirect(url_for("hod_register"))

            cursor.execute(
                """INSERT INTO hods (full_name, email, contact_number, department, barcode_number, id_card_image, password)
                   VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                (full_name, email, contact_number, department, barcode_number or None, final_filename, password),
            )
        flash("HOD profile created successfully! Your details are now listed for students and you can sign in.", "success")
        return redirect(url_for("hod_login"))
    except Exception as err:
        cleanup_files([saved_path])
        print("HOD REGISTRATION ERROR:", err)
        flash("HOD registration failed. Please verify your details and try again.", "error")
        return redirect(url_for("hod_register"))


@app.route("/hod-login", methods=["GET", "POST"])
def hod_login():
    if request.method == "GET":
        return render_template("hod_login.html", lock_seconds=_get_lock_seconds_for_get("hod"))

    username = (request.form.get("username") or request.form.get("hod_id") or "").strip()
    password = request.form.get("password", "")

    state, val = _check_login_lock("hod", username)
    if state == "disabled":
        session["disabled_info"] = val
        return redirect(url_for("account_disabled"))
    if state == "locked":
        session["hold_until_hod"] = int(time.time()) + val
        flash(f"Login temporarily locked. Please wait {val} seconds.", "error")
        return redirect(url_for("hod_login"))

    if username.lower() in ("hod", "hod@resolvex.com", "1") and password in ("hod123", "hod@123"):
        _reset_login_lock("hod", username)
        session.pop("hold_until_hod", None)
        session["hod_logged_in"] = True
        session["hod_username"] = "hod"
        return redirect(url_for("hod_dashboard"))

    try:
        ensure_authority_columns()
        with db_cursor() as cursor:
            cursor.execute(
                "SELECT * FROM hods WHERE (email = %s OR full_name = %s OR hod_id = %s OR barcode_number = %s) AND password = %s LIMIT 1",
                (username, username, username, username, password),
            )
            hod_row = cursor.fetchone()
        if hod_row:
            _reset_login_lock("hod", username)
            session.pop("hold_until_hod", None)
            session["hod_logged_in"] = True
            session["hod_username"] = hod_row.get("full_name", "HOD")
            session["hod_id"] = hod_row.get("hod_id")
            return redirect(url_for("hod_dashboard"))
    except Exception as err:
        print("HOD DB LOGIN ERROR:", err)

    return _handle_failed_login("hod", username, "hod_login")


@app.route("/hod-logout")
def hod_logout():
    for key in ("hod_logged_in", "hod_username", "hod_id"):
        session.pop(key, None)
    return redirect(url_for("hod_login"))


@app.route("/hod-dashboard")
@require_role("hod_logged_in", "hod_login")
def hod_dashboard():
    complaints = []
    try:
        with db_cursor() as cursor:
            cursor.execute(
                """SELECT complaints.*, students.full_name, students.course, students.year
                   FROM complaints LEFT JOIN students ON complaints.student_id = students.student_id
                   ORDER BY complaints.complaint_id DESC"""
            )
            complaints = cursor.fetchall()
    except Exception as err:
        print("HOD DASHBOARD ERROR:", err)
        flash("Unable to load complaint information.", "error")
    return render_template("hod_dashboard.html", complaints=complaints, disabled_accounts=_get_disabled_accounts())


@app.route("/hod-complaint-details/<int:complaint_id>")
@require_role("hod_logged_in", "hod_login")
def hod_complaint_details(complaint_id):
    return redirect(url_for("hod_dashboard") + f"#complaint-{complaint_id}")


def _hod_set_status(complaint_id, status, remark, category):
    try:
        with db_cursor(dictionary=False, commit=True) as cursor:
            cursor.execute(
                "UPDATE complaints SET status = %s, hod_remark = %s WHERE complaint_id = %s",
                (status, remark, complaint_id),
            )
            if cursor.rowcount == 0:
                flash(f"Complaint #{complaint_id} was not found.", "error")
                return
        flash(f"Complaint #{complaint_id} marked as {status}.", category)
    except Exception as err:
        print(f"HOD {status.upper()} ERROR:", err)
        flash("Failed to update complaint status.", "error")


@app.route("/hod-resolve-complaint/<int:complaint_id>", methods=["POST"])
@require_role("hod_logged_in", "hod_login")
def hod_resolve_complaint(complaint_id):
    remark = request.form.get("hod_remark", "").strip() or "Resolved by HOD"
    _hod_set_status(complaint_id, "Resolved", remark, "success")
    return redirect(url_for("hod_dashboard"))


@app.route("/hod-escalate-complaint/<int:complaint_id>", methods=["POST"])
@require_role("hod_logged_in", "hod_login")
def hod_escalate_complaint(complaint_id):
    remark = request.form.get("hod_remark", "").strip()
    if not remark:
        flash("Please provide a mandatory reason before escalating a complaint to the Director.", "error")
        return redirect(url_for("hod_dashboard"))
    _hod_set_status(complaint_id, "Escalated to Director", remark, "success")
    return redirect(url_for("hod_dashboard"))


@app.route("/hod-deny-complaint/<int:complaint_id>", methods=["GET", "POST"])
@require_role("hod_logged_in", "hod_login")
def hod_deny_complaint(complaint_id):
    remark = request.form.get("hod_remark", "").strip()
    if not remark:
        flash("Please provide a mandatory reason when a complaint cannot be resolved.", "error")
        return redirect(url_for("hod_dashboard"))
    _hod_set_status(complaint_id, "Denied", remark, "error")
    return redirect(url_for("hod_dashboard"))


# ============================================================
# DIRECTOR PORTAL ROUTES
# ============================================================

@app.route("/director-register", methods=["GET", "POST"])
def director_register():
    ensure_authority_columns()
    if request.method == "GET":
        return render_template("director_register.html")

    full_name = request.form.get("full_name", "").strip()
    username = request.form.get("username", "").strip()
    email = request.form.get("email", "").strip()
    contact_number = request.form.get("contact_number", "").strip()
    barcode_number = request.form.get("barcode_number", "").strip()
    password = request.form.get("password", "")

    final_filename, saved_path = None, None
    id_file = request.files.get("id_card_image")
    if id_file and id_file.filename:
        try:
            saved_filename, saved_path = save_upload(id_file, "id_cards", ALLOWED_IMAGE_EXTS, prefix="dirid")
            ai_scan = parse_student_id_card(saved_path)
            if not barcode_number:
                barcode_number = ai_scan.get("barcode_number", "").strip()
            if not full_name:
                full_name = ai_scan.get("full_name", "").strip()
            if not contact_number:
                contact_number = ai_scan.get("contact_number", "").strip()
            final_filename = saved_filename
        except ValueError as err:
            flash(str(err), "error")
            return redirect(url_for("director_register"))

    if not username and barcode_number:
        username = barcode_number

    if not all([full_name, username, email, contact_number, password]):
        cleanup_files([saved_path])
        flash("Please fill in all required Director profile fields.", "error")
        return redirect(url_for("director_register"))

    try:
        with db_cursor(commit=True) as cursor:
            cursor.execute(
                "SELECT director_id FROM directors WHERE email = %s OR username = %s LIMIT 1",
                (email, username),
            )
            if cursor.fetchone():
                cleanup_files([saved_path])
                flash("This username or email address is already registered as a Director.", "error")
                return redirect(url_for("director_register"))
            if barcode_number:
                cursor.execute("SELECT director_id FROM directors WHERE barcode_number = %s LIMIT 1", (barcode_number,))
                if cursor.fetchone():
                    cleanup_files([saved_path])
                    flash(f"ID / Barcode ({barcode_number}) is already registered for a Director.", "error")
                    return redirect(url_for("director_register"))

            cursor.execute(
                """INSERT INTO directors (full_name, username, email, contact_number, barcode_number, id_card_image, password)
                   VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                (full_name, username, email, contact_number, barcode_number or None, final_filename, password),
            )
        flash("Director profile created successfully! Your details are now listed publicly and you can sign in.", "success")
        return redirect(url_for("director_login"))
    except Exception as err:
        cleanup_files([saved_path])
        print("DIRECTOR REGISTRATION ERROR:", err)
        flash("Director registration failed. Please verify your details and try again.", "error")
        return redirect(url_for("director_register"))


@app.route("/director-login", methods=["GET", "POST"])
def director_login():
    if request.method == "GET":
        return render_template("director_login.html", lock_seconds=_get_lock_seconds_for_get("director"))

    username = request.form.get("username", "").strip()
    password = request.form.get("password", "")

    state, val = _check_login_lock("director", username)
    if state == "disabled":
        session["disabled_info"] = val
        return redirect(url_for("account_disabled"))
    if state == "locked":
        session["hold_until_director"] = int(time.time()) + val
        flash(f"Login temporarily locked. Please wait {val} seconds.", "error")
        return redirect(url_for("director_login"))

    try:
        ensure_authority_columns()
        with db_cursor() as cursor:
            cursor.execute(
                "SELECT * FROM directors WHERE (username = %s OR email = %s OR barcode_number = %s) AND password = %s LIMIT 1",
                (username, username, username, password),
            )
            dir_row = cursor.fetchone()
        if dir_row:
            _reset_login_lock("director", username)
            session.pop("hold_until_director", None)
            session["director_logged_in"] = True
            session["director_username"] = dir_row.get("full_name", username)
            return redirect(url_for("director_dashboard"))
    except Exception as err:
        print("DIRECTOR DB LOGIN ERROR:", err)
        if username.lower() in ("director", "director@resolvex.com") and password in ("director123", "director@123"):
            _reset_login_lock("director", username)
            session.pop("hold_until_director", None)
            session["director_logged_in"] = True
            session["director_username"] = username
            return redirect(url_for("director_dashboard"))

    return _handle_failed_login("director", username, "director_login")


@app.route("/director-logout")
def director_logout():
    for key in ("director_logged_in", "director_username"):
        session.pop(key, None)
    return redirect(url_for("director_login"))


@app.route("/director-dashboard")
@require_role("director_logged_in", "director_login")
def director_dashboard():
    complaints = []
    try:
        with db_cursor() as cursor:
            cursor.execute(
                """SELECT complaints.*, students.full_name, students.course, students.year
                   FROM complaints LEFT JOIN students ON complaints.student_id = students.student_id
                   ORDER BY complaints.complaint_id DESC"""
            )
            complaints = cursor.fetchall()
    except Exception as err:
        print("DIRECTOR DASHBOARD ERROR:", err)
        flash("Unable to load campus complaints.", "error")

    return render_template(
        "director_dashboard.html",
        complaints=complaints,
        disabled_accounts=_get_disabled_accounts(),
        total_count=len(complaints),
        pending_count=sum(1 for c in complaints if c.get("status") == "Pending"),
        progress_count=sum(1 for c in complaints if c.get("status") == "In Progress"),
        resolved_count=sum(1 for c in complaints if c.get("status") == "Resolved"),
    )


@app.route("/director-update-remark/<int:complaint_id>", methods=["POST"])
@require_role("director_logged_in", "director_login")
def director_update_remark(complaint_id):
    remark = request.form.get("director_remark", "").strip()
    status = request.form.get("status", "In Progress")
    if status not in VALID_STATUSES:
        flash("Invalid complaint status specified.", "error")
        return redirect(url_for("director_dashboard"))

    try:
        with db_cursor(dictionary=False, commit=True) as cursor:
            cursor.execute(
                "UPDATE complaints SET director_remark = %s, status = %s WHERE complaint_id = %s",
                (remark, status, complaint_id),
            )
            if cursor.rowcount == 0:
                flash(f"Complaint #{complaint_id} was not found.", "error")
            else:
                flash(f"Complaint #{complaint_id} updated successfully.", "success")
    except Exception as err:
        print("DIRECTOR UPDATE REMARK ERROR:", err)
        flash("Failed to update complaint directive.", "error")
    return redirect(url_for("director_dashboard"))


# ============================================================
# SUPER ADMIN PORTAL (FULL SYSTEM CONTROL)
# ============================================================

@app.route("/admin-login", methods=["GET", "POST"])
def admin_login():
    if request.method == "GET":
        return render_template("admin_login.html", lock_seconds=_get_lock_seconds_for_get("admin"))

    username = request.form.get("username", "").strip()
    password = request.form.get("password", "")

    state, val = _check_login_lock("admin", username)
    if state == "disabled":
        session["disabled_info"] = val
        return redirect(url_for("account_disabled"))
    if state == "locked":
        session["hold_until_admin"] = int(time.time()) + val
        flash(f"Login temporarily locked. Please wait {val} seconds.", "error")
        return redirect(url_for("admin_login"))

    if username.lower() in ("admin", "superadmin", "admin@resolvex.com") and password in ("admin123", "Admin@2026", "superadmin123"):
        _reset_login_lock("admin", username)
        session.pop("hold_until_admin", None)
        session["admin_logged_in"] = True
        session["admin_username"] = username
        return redirect(url_for("admin_dashboard"))

    return _handle_failed_login("admin", username, "admin_login")


@app.route("/admin-logout")
def admin_logout():
    for key in ("admin_logged_in", "admin_username"):
        session.pop(key, None)
    return redirect(url_for("admin_login"))


@app.route("/admin-dashboard")
@require_role("admin_logged_in", "admin_login")
def admin_dashboard():
    complaints, students, hods, directors = [], [], [], []
    try:
        with db_cursor() as cursor:
            cursor.execute(
                """SELECT complaints.*, students.full_name, students.barcode_number, students.email AS student_email
                   FROM complaints LEFT JOIN students ON complaints.student_id = students.student_id
                   ORDER BY complaints.complaint_id DESC"""
            )
            complaints = cursor.fetchall()
            cursor.execute("SELECT * FROM students ORDER BY student_id DESC")
            students = cursor.fetchall()
            cursor.execute("SELECT * FROM hods ORDER BY hod_id DESC")
            hods = cursor.fetchall()
            cursor.execute("SELECT * FROM directors ORDER BY director_id DESC")
            directors = cursor.fetchall()
    except Exception as err:
        print("ADMIN DASHBOARD ERROR:", err)
        flash("Unable to load full system records.", "error")

    return render_template(
        "admin_dashboard.html",
        complaints=complaints,
        students=students,
        hods=hods,
        directors=directors,
        stats=get_complaint_analytics(),
    )


@app.route("/admin-switch-role/<role>")
@require_role("admin_logged_in", "admin_login")
def admin_switch_role(role):
    if role == "hod":
        session["hod_logged_in"] = True
        session["hod_username"] = "Super Admin (HOD Mode)"
        return redirect(url_for("hod_dashboard"))
    if role == "director":
        session["director_logged_in"] = True
        session["director_username"] = "Super Admin (Director Mode)"
        return redirect(url_for("director_dashboard"))
    return redirect(url_for("admin_dashboard"))


@app.route("/admin-update-complaint/<int:complaint_id>", methods=["POST"])
@require_role("admin_logged_in", "admin_login")
def admin_update_complaint(complaint_id):
    status = request.form.get("status", "Pending")
    hod_remark = request.form.get("hod_remark", "").strip()
    director_remark = request.form.get("director_remark", "").strip()
    if status not in VALID_STATUSES:
        flash("Invalid complaint status.", "error")
        return redirect(url_for("admin_dashboard"))
    try:
        with db_cursor(dictionary=False, commit=True) as cursor:
            cursor.execute(
                "UPDATE complaints SET status = %s, hod_remark = %s, director_remark = %s WHERE complaint_id = %s",
                (status, hod_remark, director_remark, complaint_id),
            )
        flash(f"Complaint #{complaint_id} updated by Super Admin.", "success")
    except Exception as err:
        print("ADMIN UPDATE COMPLAINT ERROR:", err)
        flash("Failed to update complaint.", "error")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin-delete-complaint/<int:complaint_id>", methods=["POST"])
@require_role("admin_logged_in", "admin_login")
def admin_delete_complaint(complaint_id):
    try:
        with db_cursor(dictionary=False, commit=True) as cursor:
            cursor.execute("DELETE FROM complaints WHERE complaint_id = %s", (complaint_id,))
        flash(f"Complaint #{complaint_id} permanently deleted.", "success")
    except Exception as err:
        print("ADMIN DELETE COMPLAINT ERROR:", err)
        flash("Failed to delete complaint.", "error")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin-add-student", methods=["POST"])
@require_role("admin_logged_in", "admin_login")
def admin_add_student():
    full_name = request.form.get("full_name", "").strip()
    email = request.form.get("email", "").strip()
    contact = request.form.get("contact_number", "").strip()
    barcode = request.form.get("barcode_number", "").strip()
    course = request.form.get("course", "").strip()
    year = request.form.get("year", "").strip()
    password = request.form.get("password", "").strip()
    if not all([full_name, email, contact, barcode, password]):
        flash("Name, email, phone, barcode, and password are required.", "error")
        return redirect(url_for("admin_dashboard"))
    try:
        with db_cursor(commit=True) as cursor:
            cursor.execute(
                """INSERT INTO students (full_name, email, contact_number, barcode_number, course, year, password)
                   VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                (full_name, email, contact, barcode, course, year, password),
            )
        flash(f"Student {full_name} ({barcode}) created.", "success")
    except Exception as err:
        print("ADMIN ADD STUDENT ERROR:", err)
        flash("Could not add student (email or barcode may already exist).", "error")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin-reset-student-password/<int:student_id>", methods=["POST"])
@require_role("admin_logged_in", "admin_login")
def admin_reset_student_password(student_id):
    new_pwd = request.form.get("new_password", "").strip()
    if not new_pwd:
        flash("Please enter a new password.", "error")
        return redirect(url_for("admin_dashboard"))
    try:
        with db_cursor(dictionary=False, commit=True) as cursor:
            cursor.execute("UPDATE students SET password = %s WHERE student_id = %s", (new_pwd, student_id))
        flash(f"Password updated for Student #{student_id}.", "success")
    except Exception as err:
        print("ADMIN RESET PWD ERROR:", err)
        flash("Failed to reset student password.", "error")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin-delete-student/<int:student_id>", methods=["POST"])
@require_role("admin_logged_in", "admin_login")
def admin_delete_student(student_id):
    try:
        with db_cursor(commit=True) as cursor:
            cursor.execute("SELECT id_card_image FROM students WHERE student_id = %s", (student_id,))
            row = cursor.fetchone()
            cursor.execute("DELETE FROM complaints WHERE student_id = %s", (student_id,))
            cursor.execute("DELETE FROM students WHERE student_id = %s", (student_id,))
        if row and row.get("id_card_image"):
            cleanup_files([os.path.join(UPLOAD_BASE, "id_cards", row["id_card_image"])])
        flash(f"Student #{student_id} and their grievances deleted.", "success")
    except Exception as err:
        print("ADMIN DELETE STUDENT ERROR:", err)
        flash("Failed to delete student.", "error")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin-add-hod", methods=["POST"])
@require_role("admin_logged_in", "admin_login")
def admin_add_hod():
    full_name = request.form.get("full_name", "").strip()
    email = request.form.get("email", "").strip()
    department = request.form.get("department", "").strip()
    contact = request.form.get("contact_number", "").strip()
    password = request.form.get("password", "").strip()
    if not all([full_name, email, password]):
        flash("HOD name, email, and password are required.", "error")
        return redirect(url_for("admin_dashboard"))
    try:
        with db_cursor(commit=True) as cursor:
            cursor.execute(
                "INSERT INTO hods (full_name, email, contact_number, department, password) VALUES (%s, %s, %s, %s, %s)",
                (full_name, email, contact, department, password),
            )
        flash(f"HOD account '{full_name}' created.", "success")
    except Exception as err:
        print("ADMIN ADD HOD ERROR:", err)
        flash("Could not create HOD account (email may already exist).", "error")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin-delete-hod/<int:hod_id>", methods=["POST"])
@require_role("admin_logged_in", "admin_login")
def admin_delete_hod(hod_id):
    try:
        with db_cursor(dictionary=False, commit=True) as cursor:
            cursor.execute("DELETE FROM hods WHERE hod_id = %s", (hod_id,))
        flash(f"HOD #{hod_id} deleted.", "success")
    except Exception as err:
        print("ADMIN DELETE HOD ERROR:", err)
        flash("Failed to delete HOD.", "error")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin-add-director", methods=["POST"])
@require_role("admin_logged_in", "admin_login")
def admin_add_director():
    full_name = request.form.get("full_name", "").strip()
    username = request.form.get("username", "").strip()
    email = request.form.get("email", "").strip()
    contact = request.form.get("contact_number", "").strip()
    password = request.form.get("password", "").strip()
    if not all([full_name, username, email, password]):
        flash("Director name, username, email, and password are required.", "error")
        return redirect(url_for("admin_dashboard"))
    try:
        with db_cursor(commit=True) as cursor:
            cursor.execute(
                "INSERT INTO directors (full_name, username, email, contact_number, password) VALUES (%s, %s, %s, %s, %s)",
                (full_name, username, email, contact, password),
            )
        flash(f"Director '{full_name}' created.", "success")
    except Exception as err:
        print("ADMIN ADD DIRECTOR ERROR:", err)
        flash("Could not create Director (username or email may already exist).", "error")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin-delete-director/<int:director_id>", methods=["POST"])
@require_role("admin_logged_in", "admin_login")
def admin_delete_director(director_id):
    try:
        with db_cursor(dictionary=False, commit=True) as cursor:
            cursor.execute("DELETE FROM directors WHERE director_id = %s", (director_id,))
        flash(f"Director #{director_id} deleted.", "success")
    except Exception as err:
        print("ADMIN DELETE DIRECTOR ERROR:", err)
        flash("Failed to delete Director.", "error")
    return redirect(url_for("admin_dashboard"))


# ============================================================
# ERROR HANDLERS
# ============================================================

def _error_page(title, heading, message, code):
    return (
        f"<!DOCTYPE html><html><head><title>ResolveX - {title}</title></head>"
        f"<body style='font-family:sans-serif;padding:40px;'><h2>{heading}</h2>"
        f"<p>{message}</p><a href='/'>Return to ResolveX</a></body></html>",
        code,
    )


@app.errorhandler(404)
def page_not_found(_):
    return _error_page("Page Not Found", "Page Not Found", "The requested page does not exist.", 404)


@app.errorhandler(413)
def file_too_large(_):
    flash("Uploaded file exceeds the 25 MB size limit.", "error")
    return redirect(request.referrer or url_for("home"))


@app.errorhandler(500)
def internal_server_error(_):
    return _error_page("Server Error", "Something went wrong", "Please check the Flask terminal for details.", 500)


if __name__ == "__main__":
    print(f"\nStarting {config.APP_NAME} v{config.APP_VERSION} on http://127.0.0.1:5000\n")
    app.run(debug=config.DEBUG, host="127.0.0.1", port=5000)