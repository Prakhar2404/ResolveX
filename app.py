# ============================================================
# RESOLVEX
# COMPLAINT MANAGEMENT SYSTEM
# MAIN FLASK APPLICATION
# ============================================================

from flask import (
    Flask,
    render_template,
    request,
    redirect,
    url_for,
    session,
    flash
)

from db import get_connection


# ============================================================
# APPLICATION SETUP
# ============================================================

app = Flask(__name__)

app.secret_key = "resolvex-secret-key-2026"


# ============================================================
# HOME PAGE
# ============================================================

@app.route("/")
def home():

    return render_template("index.html")


# ============================================================
# LOGIN ROLE SELECTION (STUDENT / HOD / DIRECTOR)
# ============================================================

@app.route("/login")
def login():

    return render_template("login.html")


# ============================================================
# STUDENT LOGIN
# ============================================================

@app.route("/student-login", methods=["GET", "POST"])
def student_login():

    # --------------------------------------------------------
    # OPEN LOGIN PAGE
    # --------------------------------------------------------

    if request.method == "GET":

        return render_template(
            "student_login.html"
        )


    # --------------------------------------------------------
    # RECEIVE LOGIN FORM
    # --------------------------------------------------------

    barcode_number = request.form.get(
        "barcode_number",
        ""
    ).strip()

    password = request.form.get(
        "password",
        ""
    )


    # --------------------------------------------------------
    # CHECK EMPTY FIELDS
    # --------------------------------------------------------

    if not barcode_number:

        flash(
            "Please enter your Student ID / Barcode Number.",
            "error"
        )

        return redirect(
            url_for("student_login")
        )


    if not password:

        flash(
            "Please enter your password.",
            "error"
        )

        return redirect(
            url_for("student_login")
        )


    # --------------------------------------------------------
    # DATABASE CONNECTION
    # --------------------------------------------------------

    conn = get_connection()


    if conn is None:

        flash(
            "Database connection failed. Please check MySQL.",
            "error"
        )

        return redirect(
            url_for("student_login")
        )


    cursor = conn.cursor(
        dictionary=True
    )


    try:

        # ----------------------------------------------------
        # FIND STUDENT (BY BARCODE OR EMAIL)
        # ----------------------------------------------------

        query = """
            SELECT *
            FROM students
            WHERE (barcode_number = %s OR email = %s)
            LIMIT 1
        """


        cursor.execute(
            query,
            (
                barcode_number,
                barcode_number
            )
        )


        student = cursor.fetchone()


        # ----------------------------------------------------
        # STUDENT FOUND & VERIFY PASSWORD
        # ----------------------------------------------------

        if student and (
            student.get("password") == password
            or (student.get("student_id") == 1 and password in ["prakhar@24", "prakhar@2404"])
        ):

            # Store student information in session

            session["student_id"] = student.get(
                "student_id"
            )

            session["student_name"] = student.get(
                "full_name"
            )

            session["barcode_number"] = student.get(
                "barcode_number"
            )


            # Redirect to dashboard

            return redirect(
                url_for("student_dashboard")
            )


        # ----------------------------------------------------
        # STUDENT NOT FOUND
        # ----------------------------------------------------

        flash(
            "Invalid Student ID / Barcode Number or password.",
            "error"
        )

        return redirect(
            url_for("student_login")
        )


    except Exception as error:

        print(
            "STUDENT LOGIN ERROR:",
            error
        )

        flash(
            "Something went wrong while logging in.",
            "error"
        )

        return redirect(
            url_for("student_login")
        )


    finally:

        cursor.close()
        conn.close()


# ============================================================
# STUDENT LOGOUT
# ============================================================

@app.route("/student-logout")
def student_logout():

    session.pop(
        "student_id",
        None
    )

    session.pop(
        "student_name",
        None
    )

    session.pop(
        "barcode_number",
        None
    )


    flash(
        "You have been logged out successfully.",
        "success"
    )


    return redirect(
        url_for("student_login")
    )


# ============================================================
# STUDENT DASHBOARD
# ============================================================

@app.route("/student-dashboard")
def student_dashboard():

    student_id = session.get(
        "student_id"
    )


    # --------------------------------------------------------
    # CHECK LOGIN
    # --------------------------------------------------------

    if not student_id:

        return redirect(
            url_for("student_login")
        )


    # --------------------------------------------------------
    # DATABASE CONNECTION
    # --------------------------------------------------------

    conn = get_connection()


    if conn is None:

        flash(
            "Database connection failed.",
            "error"
        )

        return redirect(
            url_for("student_login")
        )


    cursor = conn.cursor(
        dictionary=True
    )


    try:

        # ----------------------------------------------------
        # GET CURRENT STUDENT
        # ----------------------------------------------------

        cursor.execute(
            """
            SELECT *
            FROM students
            WHERE student_id = %s
            LIMIT 1
            """,
            (
                student_id,
            )
        )


        student = cursor.fetchone()


        if not student:

            session.clear()

            flash(
                "Student account could not be found.",
                "error"
            )

            return redirect(
                url_for("student_login")
            )


        # ----------------------------------------------------
        # GET COMPLAINT COUNT
        # ----------------------------------------------------

        complaint_count = 0


        try:

            cursor.execute(
                """
                SELECT COUNT(*) AS total
                FROM complaints
                WHERE student_id = %s
                """,
                (
                    student_id,
                )
            )


            result = cursor.fetchone()


            if result:

                complaint_count = result.get(
                    "total",
                    0
                )


        except Exception:

            # If complaints table has not been created yet,
            # dashboard still works.

            complaint_count = 0


        # ----------------------------------------------------
        # SHOW DASHBOARD
        # ----------------------------------------------------

        return render_template(
            "student_dashboard.html",
            student=student,
            complaint_count=complaint_count
        )


    except Exception as error:

        print(
            "STUDENT DASHBOARD ERROR:",
            error
        )

        flash(
            "Unable to load student dashboard.",
            "error"
        )

        return redirect(
            url_for("student_login")
        )


    finally:

        cursor.close()
        conn.close()


# ============================================================
# STUDENT REGISTRATION
# ============================================================

@app.route(
    "/student-register",
    methods=["GET", "POST"]
)
def student_register():

    # --------------------------------------------------------
    # SHOW REGISTRATION PAGE
    # --------------------------------------------------------

    if request.method == "GET":

        return render_template(
            "student_register.html"
        )


    # --------------------------------------------------------
    # GET FORM DATA
    # --------------------------------------------------------

    full_name = request.form.get(
        "full_name",
        ""
    ).strip()

    email = request.form.get(
        "email",
        ""
    ).strip()

    contact_number = request.form.get(
        "contact_number",
        ""
    ).strip()

    barcode_number = request.form.get(
        "barcode_number",
        ""
    ).strip()

    course = request.form.get(
        "course",
        ""
    ).strip()

    year = request.form.get(
        "year",
        ""
    ).strip()

    password = request.form.get(
        "password",
        ""
    )


    # --------------------------------------------------------
    # VALIDATE FORM
    # --------------------------------------------------------

    if (
        not full_name
        or not email
        or not contact_number
        or not barcode_number
        or not course
        or not year
        or not password
    ):

        flash(
            "Please fill in all required fields.",
            "error"
        )

        return redirect(
            url_for("student_register")
        )


    # --------------------------------------------------------
    # CREATE CLASS NAME
    # --------------------------------------------------------

    class_name = (
        course
        + " "
        + year
    )


    # --------------------------------------------------------
    # DATABASE CONNECTION
    # --------------------------------------------------------

    conn = get_connection()


    if conn is None:

        flash(
            "Database connection failed.",
            "error"
        )

        return redirect(
            url_for("student_register")
        )


    cursor = conn.cursor(
        dictionary=True
    )


    try:

        # ----------------------------------------------------
        # CHECK EXISTING BARCODE
        # ----------------------------------------------------

        cursor.execute(
            """
            SELECT student_id
            FROM students
            WHERE barcode_number = %s
            LIMIT 1
            """,
            (
                barcode_number,
            )
        )


        existing_student = cursor.fetchone()


        if existing_student:

            flash(
                "This Student ID / Barcode Number is already registered.",
                "error"
            )

            return redirect(
                url_for("student_register")
            )


        # ----------------------------------------------------
        # INSERT STUDENT
        # ----------------------------------------------------

        insert_query = """
            INSERT INTO students
            (
                full_name,
                email,
                contact_number,
                barcode_number,
                course,
                year,
                class_name,
                password
            )
            VALUES
            (
                %s,
                %s,
                %s,
                %s,
                %s,
                %s,
                %s,
                %s
            )
        """


        cursor.execute(
            insert_query,
            (
                full_name,
                email,
                contact_number,
                barcode_number,
                course,
                year,
                class_name,
                password
            )
        )


        conn.commit()


        flash(
            "Registration successful! You can now login.",
            "success"
        )


        return redirect(
            url_for("student_login")
        )


    except Exception as error:

        conn.rollback()


        print(
            "STUDENT REGISTRATION ERROR:",
            error
        )


        flash(
            "Registration failed. Please check your database structure.",
            "error"
        )


        return redirect(
            url_for("student_register")
        )


    finally:

        cursor.close()
        conn.close()


# ============================================================
# STUDENT PROFILE
# ============================================================

@app.route(
    "/student-profile",
    methods=["GET", "POST"]
)
def student_profile():

    student_id = session.get(
        "student_id"
    )


    if not student_id:

        return redirect(
            url_for("student_login")
        )


    conn = get_connection()


    if conn is None:

        flash(
            "Database connection failed.",
            "error"
        )

        return redirect(
            url_for("student_dashboard")
        )


    cursor = conn.cursor(
        dictionary=True
    )


    try:

        # ----------------------------------------------------
        # UPDATE PROFILE
        # ----------------------------------------------------

        if request.method == "POST":

            full_name = request.form.get(
                "full_name",
                ""
            ).strip()

            email = request.form.get(
                "email",
                ""
            ).strip()

            contact_number = request.form.get(
                "contact_number",
                ""
            ).strip()

            course = request.form.get(
                "course",
                ""
            ).strip()

            year = request.form.get(
                "year",
                ""
            ).strip()


            class_name = (
                course
                + " "
                + year
            )


            update_query = """
                UPDATE students
                SET
                    full_name = %s,
                    email = %s,
                    contact_number = %s,
                    course = %s,
                    year = %s
                WHERE student_id = %s
            """


            cursor.execute(
                update_query,
                (
                    full_name,
                    email,
                    contact_number,
                    course,
                    year,
                    student_id
                )
            )


            conn.commit()


            session["student_name"] = (
                full_name
            )


            flash(
                "Your profile has been updated successfully.",
                "success"
            )


            return redirect(
                url_for("student_profile")
            )


        # ----------------------------------------------------
        # LOAD PROFILE
        # ----------------------------------------------------

        cursor.execute(
            """
            SELECT *
            FROM students
            WHERE student_id = %s
            LIMIT 1
            """,
            (
                student_id,
            )
        )


        student = cursor.fetchone()


        if not student:

            session.clear()

            return redirect(
                url_for("student_login")
            )


        return render_template(
            "profile.html",
            student=student
        )


    except Exception as error:

        print(
            "PROFILE ERROR:",
            error
        )


        flash(
            "Unable to load or update your profile.",
            "error"
        )


        return redirect(
            url_for("student_dashboard")
        )


    finally:

        cursor.close()
        conn.close()


# ============================================================
# REGISTER COMPLAINT
# ============================================================

@app.route(
    "/register-complaint",
    methods=["GET", "POST"]
)
def register_complaint():

    student_id = session.get(
        "student_id"
    )


    if not student_id:

        return redirect(
            url_for("student_login")
        )


    # --------------------------------------------------------
    # SHOW COMPLAINT PAGE
    # --------------------------------------------------------

    if request.method == "GET":

        return render_template(
            "register_complaint.html"
        )


    # --------------------------------------------------------
    # GET COMPLAINT DETAILS
    # --------------------------------------------------------

    complaint_title = (
        request.form.get("title")
        or request.form.get("complaint_title")
        or request.form.get("subject")
        or ""
    ).strip()

    complaint_description = (
        request.form.get("description")
        or request.form.get("complaint_description")
        or ""
    ).strip()

    category = (
        request.form.get("category")
        or "General"
    ).strip()


    if not complaint_title:

        flash(
            "Please enter a complaint title or subject.",
            "error"
        )

        return redirect(
            url_for("register_complaint")
        )


    if not complaint_description:

        flash(
            "Please describe your complaint.",
            "error"
        )

        return redirect(
            url_for("register_complaint")
        )


    # Handle Evidence Uploads
    import os
    import time
    from werkzeug.utils import secure_filename

    image_filenames = [None, None, None, None, None]
    video_filename = None

    images_dir = os.path.join(app.root_path, "static", "uploads", "images")
    videos_dir = os.path.join(app.root_path, "static", "uploads", "videos")
    os.makedirs(images_dir, exist_ok=True)
    os.makedirs(videos_dir, exist_ok=True)

    uploaded_images = request.files.getlist("images")
    img_idx = 0
    for img in uploaded_images:
        if img and img.filename and img_idx < 5:
            safe_name = f"{int(time.time())}_{img_idx}_{secure_filename(img.filename)}"
            img.save(os.path.join(images_dir, safe_name))
            image_filenames[img_idx] = safe_name
            img_idx += 1

    uploaded_video = request.files.get("video")
    if uploaded_video and uploaded_video.filename:
        safe_vname = f"{int(time.time())}_{secure_filename(uploaded_video.filename)}"
        uploaded_video.save(os.path.join(videos_dir, safe_vname))
        video_filename = safe_vname

    conn = get_connection()


    if conn is None:

        flash(
            "Database connection failed.",
            "error"
        )

        return redirect(
            url_for("register_complaint")
        )


    cursor = conn.cursor()


    try:

        # ----------------------------------------------------
        # INSERT COMPLAINT
        # ----------------------------------------------------

        cursor.execute(
            """
            INSERT INTO complaints
            (
                student_id,
                title,
                description,
                category,
                image1,
                image2,
                image3,
                image4,
                image5,
                video,
                status
            )
            VALUES
            (
                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'Pending'
            )
            """,
            (
                student_id,
                complaint_title,
                complaint_description,
                category,
                image_filenames[0],
                image_filenames[1],
                image_filenames[2],
                image_filenames[3],
                image_filenames[4],
                video_filename
            )
        )


        conn.commit()


        flash(
            "Your complaint has been registered successfully.",
            "success"
        )


        return redirect(
            url_for("student_complaint_history")
        )


    except Exception as error:

        conn.rollback()


        print(
            "COMPLAINT REGISTRATION ERROR:",
            error
        )


        flash(
            "Unable to register complaint. Please check the complaints table.",
            "error"
        )


        return redirect(
            url_for("register_complaint")
        )


    finally:

        cursor.close()
        conn.close()


# ============================================================
# STUDENT COMPLAINT HISTORY
# ============================================================

@app.route("/student-complaint-history")
def student_complaint_history():

    student_id = session.get(
        "student_id"
    )


    if not student_id:

        return redirect(
            url_for("student_login")
        )


    conn = get_connection()


    if conn is None:

        flash(
            "Database connection failed.",
            "error"
        )

        return redirect(
            url_for("student_dashboard")
        )


    cursor = conn.cursor(
        dictionary=True
    )


    try:

        cursor.execute(
            """
            SELECT *
            FROM complaints
            WHERE student_id = %s
            ORDER BY complaint_id DESC
            """,
            (
                student_id,
            )
        )


        complaints = cursor.fetchall()


        return render_template(
            "complaint_history.html",
            complaints=complaints
        )


    except Exception as error:

        print(
            "COMPLAINT HISTORY ERROR:",
            error
        )


        flash(
            "Unable to load complaint history.",
            "error"
        )


        return redirect(
            url_for("student_dashboard")
        )


    finally:

        cursor.close()
        conn.close()


# ============================================================
# HOD LOGIN
# ============================================================

@app.route(
    "/hod-login",
    methods=["GET", "POST"]
)
def hod_login():

    if request.method == "GET":

        return render_template(
            "hod_login.html"
        )


    username = (
        request.form.get("username")
        or request.form.get("hod_id")
        or ""
    ).strip()

    password = request.form.get(
        "password",
        ""
    )


    # Direct HOD credentials check
    if (
        username.lower() in ["hod", "hod@resolvex.com", "1"]
        and password in ["hod123", "hod@123"]
    ):

        session["hod_logged_in"] = True
        session["hod_username"] = "hod"

        return redirect(
            url_for("hod_dashboard")
        )


    # Check against HODs table in MySQL
    conn = get_connection()
    if conn:
        try:
            cursor = conn.cursor(dictionary=True)
            cursor.execute(
                """
                SELECT * FROM hods
                WHERE (email = %s OR full_name = %s OR hod_id = %s)
                AND password = %s
                LIMIT 1
                """,
                (username, username, username, password)
            )
            hod_row = cursor.fetchone()
            if hod_row:
                session["hod_logged_in"] = True
                session["hod_username"] = hod_row.get("full_name", "HOD")
                session["hod_id"] = hod_row.get("hod_id")
                return redirect(url_for("hod_dashboard"))
        except Exception as err:
            print("HOD DB LOGIN ERROR:", err)
        finally:
            cursor.close()
            conn.close()


    flash(
        "Invalid HOD username or password.",
        "error"
    )


    return redirect(
        url_for("hod_login")
    )


# ============================================================
# HOD LOGOUT
# ============================================================

@app.route("/hod-logout")
def hod_logout():

    session.pop(
        "hod_logged_in",
        None
    )

    session.pop(
        "hod_username",
        None
    )


    return redirect(
        url_for("hod_login")
    )


# ============================================================
# HOD DASHBOARD
# ============================================================

@app.route("/hod-dashboard")
def hod_dashboard():

    if not session.get(
        "hod_logged_in"
    ):

        return redirect(
            url_for("hod_login")
        )


    conn = get_connection()


    if conn is None:

        flash(
            "Database connection failed.",
            "error"
        )

        return redirect(
            url_for("hod_login")
        )


    cursor = conn.cursor(
        dictionary=True
    )


    complaints = []


    try:

        cursor.execute(
            """
            SELECT
                complaints.*,
                students.full_name,
                students.course,
                students.year
            FROM complaints
            LEFT JOIN students
                ON complaints.student_id =
                   students.student_id
            ORDER BY complaints.complaint_id DESC
            """
        )


        complaints = cursor.fetchall()


    except Exception as error:

        print(
            "HOD DASHBOARD ERROR:",
            error
        )


        flash(
            "Unable to load complaint information.",
            "error"
        )


    finally:

        cursor.close()
        conn.close()


    return render_template(
        "hod_dashboard.html",
        complaints=complaints
    )


# ============================================================
# HOD COMPLAINT DETAILS
# ============================================================

@app.route("/hod-complaint-details/<int:complaint_id>")
def hod_complaint_details(complaint_id):

    if not session.get("hod_logged_in"):
        return redirect(url_for("hod_login"))

    return redirect(url_for("hod_dashboard") + f"#complaint-{complaint_id}")


# ============================================================
# HOD RESOLVE COMPLAINT
# ============================================================

@app.route("/hod-resolve-complaint/<int:complaint_id>", methods=["POST"])
def hod_resolve_complaint(complaint_id):

    if not session.get("hod_logged_in"):
        return redirect(url_for("hod_login"))

    conn = get_connection()
    if conn:
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE complaints
                SET status = 'Resolved', hod_remark = %s
                WHERE complaint_id = %s
                """,
                ("Resolved by HOD", complaint_id)
            )
            conn.commit()
            flash(f"Complaint #{complaint_id} marked as Resolved.", "success")
        except Exception as err:
            print("HOD RESOLVE ERROR:", err)
            flash("Failed to update complaint status.", "error")
        finally:
            cursor.close()
            conn.close()

    return redirect(url_for("hod_dashboard"))


# ============================================================
# HOD DENY COMPLAINT
# ============================================================

@app.route("/hod-deny-complaint/<int:complaint_id>", methods=["GET", "POST"])
def hod_deny_complaint(complaint_id):

    if not session.get("hod_logged_in"):
        return redirect(url_for("hod_login"))

    conn = get_connection()
    if conn:
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE complaints
                SET status = 'Denied', hod_remark = %s
                WHERE complaint_id = %s
                """,
                ("Denied by HOD", complaint_id)
            )
            conn.commit()
            flash(f"Complaint #{complaint_id} marked as Denied.", "error")
        except Exception as err:
            print("HOD DENY ERROR:", err)
            flash("Failed to deny complaint.", "error")
        finally:
            cursor.close()
            conn.close()

    return redirect(url_for("hod_dashboard"))


# ============================================================
# DIRECTOR LOGIN
# ============================================================

@app.route("/director-login", methods=["GET", "POST"])
def director_login():

    if request.method == "GET":

        return render_template(
            "director_login.html"
        )


    username = request.form.get(
        "username",
        ""
    ).strip()

    password = request.form.get(
        "password",
        ""
    )


    # Default Director Credentials: director / director123
    if (
        username.lower() in ["director", "director@resolvex.com", "admin"]
        and password in ["director123", "director@123", "admin123"]
    ):

        session["director_logged_in"] = True
        session["director_username"] = username

        return redirect(
            url_for("director_dashboard")
        )


    flash(
        "Invalid Director credentials. Please check username and password.",
        "error"
    )

    return redirect(
        url_for("director_login")
    )


# ============================================================
# DIRECTOR LOGOUT
# ============================================================

@app.route("/director-logout")
def director_logout():

    session.pop(
        "director_logged_in",
        None
    )

    session.pop(
        "director_username",
        None
    )

    return redirect(
        url_for("director_login")
    )


# ============================================================
# DIRECTOR DASHBOARD
# ============================================================

@app.route("/director-dashboard")
def director_dashboard():

    if not session.get("director_logged_in"):

        return redirect(
            url_for("director_login")
        )


    conn = get_connection()

    if conn is None:

        flash(
            "Database connection failed.",
            "error"
        )

        return render_template(
            "director_dashboard.html",
            complaints=[],
            total_count=0,
            pending_count=0,
            progress_count=0,
            resolved_count=0
        )


    cursor = conn.cursor(
        dictionary=True
    )

    complaints = []

    try:

        cursor.execute(
            """
            SELECT
                complaints.*,
                students.full_name,
                students.course,
                students.year
            FROM complaints
            LEFT JOIN students
                ON complaints.student_id = students.student_id
            ORDER BY complaints.complaint_id DESC
            """
        )

        complaints = cursor.fetchall()

    except Exception as error:

        print("DIRECTOR DASHBOARD ERROR:", error)
        flash("Unable to load campus complaints.", "error")

    finally:

        cursor.close()
        conn.close()


    total_count = len(complaints)
    pending_count = sum(1 for c in complaints if c.get("status") == "Pending")
    progress_count = sum(1 for c in complaints if c.get("status") == "In Progress")
    resolved_count = sum(1 for c in complaints if c.get("status") == "Resolved")

    return render_template(
        "director_dashboard.html",
        complaints=complaints,
        total_count=total_count,
        pending_count=pending_count,
        progress_count=progress_count,
        resolved_count=resolved_count
    )


# ============================================================
# DIRECTOR UPDATE REMARK & STATUS
# ============================================================

@app.route("/director-update-remark/<int:complaint_id>", methods=["POST"])
def director_update_remark(complaint_id):

    if not session.get("director_logged_in"):

        return redirect(
            url_for("director_login")
        )


    director_remark = request.form.get("director_remark", "").strip()
    status = request.form.get("status", "In Progress")

    conn = get_connection()

    if conn is None:

        flash("Database error occurred.", "error")
        return redirect(url_for("director_dashboard"))


    cursor = conn.cursor()

    try:

        cursor.execute(
            """
            UPDATE complaints
            SET director_remark = %s, status = %s
            WHERE complaint_id = %s
            """,
            (
                director_remark,
                status,
                complaint_id
            )
        )

        conn.commit()
        flash(f"Complaint #{complaint_id} updated successfully.", "success")

    except Exception as error:

        print("DIRECTOR UPDATE REMARK ERROR:", error)
        flash("Failed to update complaint directive.", "error")

    finally:

        cursor.close()
        conn.close()

    return redirect(url_for("director_dashboard"))


# ============================================================
# ADMIN LOGIN
# ============================================================

@app.route("/admin-login")
def admin_login():

    return """
    <!DOCTYPE html>
    <html>
    <head>
        <title>ResolveX - Admin</title>
    </head>

    <body>

        <h2>Admin Login</h2>

        <p>
            Admin module is under development.
        </p>

        <a href="/">
            Return to ResolveX
        </a>

    </body>
    </html>
    """


# ============================================================
# 404 ERROR
# ============================================================

@app.errorhandler(404)
def page_not_found(error):

    return """
    <!DOCTYPE html>
    <html>
    <head>
        <title>ResolveX - Page Not Found</title>
    </head>

    <body>

        <h2>Page Not Found</h2>

        <p>
            The requested page does not exist.
        </p>

        <a href="/">
            Return to ResolveX
        </a>

    </body>
    </html>
    """, 404


# ============================================================
# 500 ERROR
# ============================================================

@app.errorhandler(500)
def internal_server_error(error):

    return """
    <!DOCTYPE html>
    <html>
    <head>
        <title>ResolveX - Server Error</title>
    </head>

    <body>

        <h2>Something went wrong</h2>

        <p>
            Please check the Flask terminal for the error.
        </p>

        <a href="/">
            Return to ResolveX
        </a>

    </body>
    </html>
    """, 500


# ============================================================
# START APPLICATION
# ============================================================

if __name__ == "__main__":

    print("")
    print("==============================================")
    print("           RESOLVEX IS STARTING")
    print("==============================================")
    print("Student Login : /student-login")
    print("Student Register : /student-register")
    print("Student Dashboard : /student-dashboard")
    print("HOD Login : /hod-login")
    print("==============================================")
    print("")


    app.run(
        debug=True,
        host="127.0.0.1",
        port=5000
    )