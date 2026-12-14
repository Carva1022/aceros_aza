import csv
import hashlib
import time
import secrets
from threading import Lock
from collections import deque
from datetime import timezone

_failures = {}
_guard = Lock()


def _login_guard():
    now = time.monotonic()
    with _guard:
        for ip in list(_failures):
            queue = _failures[ip]
            while queue and queue[0] < now - 60:
                queue.popleft()
            if not queue:
                del _failures[ip]
        attempts = _failures.setdefault(request.remote_addr, deque())
        if len(attempts) >= 30:
            abort(429, "Demasiados intentos. Espere un minuto.")
        attempts.append(now)
    if session.get("challenge"):
        a, b = session["challenge"]
        if request.form.get("answer", "").strip() != str(a+b):
            session["challenge"] = [secrets.randbelow(9)+1,secrets.randbelow(9)+1]
            flash("Verifique la suma antes de continuar.", "error")
            return False
    return True

import hmac
import io
import json
import math
import sqlite3
from datetime import datetime, timedelta
from functools import wraps

from flask import (
    Blueprint, Response, abort, current_app, flash, g, jsonify, redirect,
    render_template, request, session, url_for,
)
from werkzeug.security import check_password_hash
from flask import send_from_directory

from src.database.auth import api_key_matches, hash_password
from src.database.connection import get_db, transaction
from src.capture_sync import (
    CaptureValidationError,
    enqueue_capture,
    forget_capture,
    process_capture,
    record_capture_failure,
)
from src.results_retention import cleanup_expired_images, retire_inspection_image
from src.simulation_manager import simulation_manager
from src.web.image_storage import remove_inspection_image, save_inspection_image

bp = Blueprint("web", __name__)
Error = sqlite3.Error
IntegrityError = sqlite3.IntegrityError

_DEFAULT_LOGIN_MAX_ATTEMPTS = 3
_DEFAULT_LOGIN_LOCK_MINUTES = 5

_PERMISSION_LABELS = {
    "events.read": "Ver eventos y alarmas",
    "inspections.read": "Ver inspecciones",
    "inspections.status.update": "Cambiar el estado de las inspecciones",
    "lots.manage": "Gestionar lotes y batches",
    "observations.create": "Agregar observaciones",
    "recipes.manage": "Gestionar recetas",
    "reports.read": "Ver reportes e indicadores",
    "retention.manage": "Gestionar retención de imágenes",
    "roles.manage": "Gestionar roles y permisos",
    "traceability.read": "Ver trazabilidad",
    "users.manage": "Gestionar usuarios",
}

_STATUS_LABELS = {
    "accepted": "Aceptada",
    "rejected": "Rechazada",
    "review": "En revisión",
}


def status_label(value: str | None) -> str:
    return _STATUS_LABELS.get(value or "", "Sin dato")


def _permissions_for(user_id: int) -> set[str]:
    cursor = get_db().cursor()
    cursor.execute(
        "SELECT DISTINCT p.code FROM permissions p "
        "JOIN role_permissions rp ON rp.permission_id=p.id "
        "JOIN user_roles ur ON ur.role_id=rp.role_id WHERE ur.user_id=%s",
        (user_id,),
    )
    permissions = {row[0] for row in cursor.fetchall()}
    cursor.close()
    return permissions


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("user_id"):
            return redirect(url_for("web.login", next=request.path))
        return view(*args, **kwargs)
    return wrapped


def permissions_required(*required):
    def decorate(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if not (g.permissions & set(required)):
                abort(403)
            return view(*args, **kwargs)
        return wrapped
    return decorate


def simulation_manage_required(view):
    @wraps(view)
    @login_required
    def wrapped(*args, **kwargs):
        if not {"recipes.manage", "lots.manage"}.issubset(g.permissions):
            abort(403)
        return view(*args, **kwargs)
    return wrapped


@bp.before_app_request
def load_user():
    g.user = None
    g.permissions = set()
    user_id = session.get("user_id")
    if user_id:
        now = int(time.time())
        if now - session.get("activity", now) >= 900:
            session.clear()
            return
        if request.endpoint != "static" and not request.headers.get("X-Requested-With") and not request.path.startswith("/api/"):
            session["activity"] = now
        cursor = get_db().cursor(dictionary=True)
        cursor.execute("SELECT id, username, active FROM users WHERE id=%s", (user_id,))
        g.user = cursor.fetchone()
        cursor.close()
        if not g.user or not g.user["active"]:
            session.clear()
            g.user = None
            return
        if current_app.config.get("LOGIN_GUARD"):
            version = get_db().execute("SELECT session_version FROM users WHERE id=?",(user_id,)).fetchone()[0]
            if session.get("version") != version:
                session.clear()
                g.user = None
                return
        g.permissions = _permissions_for(user_id)


def _csrf_token() -> str:
    import secrets
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


@bp.app_context_processor
def template_helpers():
    return {"csrf_token": _csrf_token, "status_label": status_label, "local_event": _local_event}


def _read_login_policy(cursor) -> tuple[int, int]:
    cursor.execute(
        "SELECT setting_key, setting_value FROM app_settings "
        "WHERE setting_key IN ('login_max_attempts', 'login_lock_minutes')"
    )
    rows = cursor.fetchall()
    if rows and isinstance(rows[0], dict):
        settings = {row["setting_key"]: row["setting_value"] for row in rows}
    else:
        settings = {key: value for key, value in rows}
    try:
        max_attempts = int(settings["login_max_attempts"])
        lock_minutes = int(settings["login_lock_minutes"])
    except (KeyError, TypeError, ValueError) as error:
        raise RuntimeError("La configuración de bloqueo de inicio de sesión no es válida.") from error
    if not 1 <= max_attempts <= 100 or not 1 <= lock_minutes <= 1440:
        raise RuntimeError("La configuración de bloqueo de inicio de sesión está fuera de rango.")
    return max_attempts, lock_minutes


@bp.before_app_request
def protect_forms():
    if request.method in {"POST", "PUT", "PATCH", "DELETE"} and not request.path.startswith("/api/"):
        supplied = request.form.get("_csrf_token", "")
        expected = session.get("_csrf_token", "")
        if not expected or not hmac.compare_digest(supplied, expected):
            abort(400, "Token de formulario inválido o expirado.")


@bp.route("/login", methods=["GET", "POST"])
def login():
    login_feedback = None
    guarded = current_app.config.get("LOGIN_GUARD", False)
    if guarded and request.method == "POST" and not _login_guard():
        return redirect(url_for("web.login"))
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        authenticated = False
        blocked_minutes = 0
        lockout_started = False
        attempts_used = None
        max_attempts = _DEFAULT_LOGIN_MAX_ATTEMPTS
        lock_minutes = _DEFAULT_LOGIN_LOCK_MINUTES
        with transaction() as connection:
            cursor = connection.cursor(dictionary=True)
            try:
                max_attempts, lock_minutes = _read_login_policy(cursor)
                cursor.execute(
                    "SELECT id, password_hash, active, failed_login_attempts, session_version, "
                    "locked_until, (locked_until > CURRENT_TIMESTAMP) AS is_locked, "
                    "GREATEST(TIMESTAMPDIFF('SECOND', CURRENT_TIMESTAMP, locked_until), 0) "
                    "AS lock_seconds FROM users WHERE username=%s FOR UPDATE",
                    (username,),
                )
                user = cursor.fetchone()
                if user and user["active"]:
                    if user["is_locked"]:
                        blocked_minutes = max(1, math.ceil(user["lock_seconds"] / 60))
                    else:
                        failed_attempts = user["failed_login_attempts"]
                        if user["locked_until"] is not None:
                            failed_attempts = 0
                        if check_password_hash(user["password_hash"], password):
                            cursor.execute(
                                "UPDATE users SET failed_login_attempts=0, locked_until=NULL "
                                "WHERE id=%s",
                                (user["id"],),
                            )
                            authenticated = True
                        else:
                            failed_attempts += 1
                            attempts_used = failed_attempts
                            if failed_attempts >= max_attempts:
                                cursor.execute(
                                    "UPDATE users SET failed_login_attempts=%s, "
                                    "locked_until=datetime(CURRENT_TIMESTAMP, '+' || %s || ' minutes') "
                                    "WHERE id=%s",
                                    (max_attempts, lock_minutes, user["id"]),
                                )
                                lockout_started = True
                            else:
                                cursor.execute(
                                    "UPDATE users SET failed_login_attempts=%s, "
                                    "locked_until=NULL WHERE id=%s",
                                    (failed_attempts, user["id"]),
                                )
            finally:
                cursor.close()
        if authenticated:
            session.clear()
            session["user_id"] = user["id"]
            session["version"] = user.get("session_version",0)
            session["activity"] = int(time.time())
            _csrf_token()
            return redirect(url_for("web.dashboard"))
        if blocked_minutes:
            login_feedback = (
                f"Intentos fallidos: {max_attempts} de {max_attempts}. "
                f"Cuenta bloqueada; intente nuevamente en {blocked_minutes} minuto(s)."
            )
        elif lockout_started:
            login_feedback = (
                f"Intentos fallidos: {max_attempts} de {max_attempts}. "
                f"Cuenta bloqueada; espere {lock_minutes} minutos."
            )
        elif attempts_used is not None:
            remaining_attempts = max_attempts - attempts_used
            login_feedback = (
                f"Intentos fallidos: {attempts_used} de {max_attempts}. "
                f"Le quedan {remaining_attempts} intento(s)."
            )
        else:
            login_feedback = "Usuario o contraseña no válidos."
    if request.method == "POST" and guarded:
        session["challenge"] = [secrets.randbelow(9)+1, secrets.randbelow(9)+1]
    if request.method == "GET":
        cursor = get_db().cursor(dictionary=True)
        max_attempts, lock_minutes = _read_login_policy(cursor)
        cursor.close()
    return render_template(
        "login.html",
        login_feedback=login_feedback,
        max_attempts=max_attempts,
        lock_minutes=lock_minutes,
    )


@bp.post("/logout")
@login_required
def logout():
    session.clear()
    return redirect(url_for("web.login"))


@bp.get("/")
@permissions_required("inspections.read")
def dashboard():
    connection = get_db()
    cursor = connection.cursor(dictionary=True)
    cursor.execute(
        "SELECT COUNT(*) AS total, "
        "SUM(status='accepted') AS accepted, SUM(status='rejected') AS rejected, "
        "SUM(status='review') AS review "
        "FROM inspections WHERE archived_at IS NULL"
    )
    summary = cursor.fetchone()
    cursor.execute(
        "SELECT i.id, i.inspected_at, i.status, i.measured_angle, i.image_path, r.ideal, r.min_angle, r.max_angle, "
        "r.name AS recipe, l.code AS lot, b.code AS batch "
        "FROM inspections i LEFT JOIN recipes r ON r.id=i.recipe_id "
        "LEFT JOIN lots l ON l.id=i.lot_id LEFT JOIN batches b ON b.id=i.batch_id "
        "WHERE i.archived_at IS NULL "
        "ORDER BY i.inspected_at DESC, i.id DESC LIMIT 10"
    )
    recent = cursor.fetchall()
    cursor.close()
    total = int(summary["total"] or 0)
    summary["approval_rate"] = round((int(summary["accepted"] or 0) / total) * 100, 1) if total else 0
    return render_template("dashboard.html", summary=summary, recent=recent)


def _inspection_filters():
    filters = {
        "from": request.args.get("from", "").strip(),
        "to": request.args.get("to", "").strip(),
        "lot": request.args.get("lot", "").strip(),
        "batch": request.args.get("batch", "").strip(),
        "recipe": request.args.get("recipe", "").strip(),
        "status": request.args.get("status", "").strip(),
    }
    clauses, params = ["i.archived_at IS NULL"], []
    for field, column in (("from", "i.inspected_at"), ("to", "i.inspected_at")):
        value = filters[field]
        if value:
            try:
                datetime.strptime(value, "%Y-%m-%d")
            except ValueError:
                abort(400, f"Fecha no válida: {field}.")
            clauses.append(f"{column} {'>=' if field == 'from' else '<'} %s")
            params.append(value if field == "from" else (datetime.strptime(value, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d"))
    if filters["lot"]:
        clauses.append("l.code LIKE %s")
        params.append(f"%{filters['lot']}%")
    if filters["batch"]:
        clauses.append("b.code LIKE %s")
        params.append(f"%{filters['batch']}%")
    if filters["recipe"]:
        clauses.append("r.name LIKE %s")
        params.append(f"%{filters['recipe']}%")
    if filters["status"]:
        if filters["status"] not in {"accepted", "rejected", "review"}:
            abort(400, "Estado de inspección no válido.")
        clauses.append("i.status=%s")
        params.append(filters["status"])
    return filters, clauses, params


def _inspection_query(clauses, params, limit: bool):
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    suffix = " LIMIT 51 OFFSET %s" if limit else ""
    if limit:
        params = [*params, (_page() - 1) * 50]
    return (
        "SELECT i.id, i.inspected_at, i.shift_name, i.status, i.measured_angle, "
        "r.name AS recipe, r.wire_rod_material, r.wire_rod_grade, "
        "l.code AS lot, b.code AS batch, u.username AS operator "
        "FROM inspections i LEFT JOIN recipes r ON r.id=i.recipe_id "
        "LEFT JOIN lots l ON l.id=i.lot_id LEFT JOIN batches b ON b.id=i.batch_id "
        "LEFT JOIN users u ON u.id=i.operator_id" + where +
        " ORDER BY i.inspected_at DESC, i.id DESC" + suffix,
        tuple(params),
    )


def _spreadsheet_safe(value):
    if isinstance(value, str) and value.lstrip(" \t\r\n").startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


@bp.get("/inspections")
@permissions_required("inspections.read")
def inspections():
    filters, clauses, params = _inspection_filters()
    query, query_params = _inspection_query(clauses, params, limit=True)
    cursor = get_db().cursor(dictionary=True)
    cursor.execute(query, query_params)
    rows = cursor.fetchall()
    cursor.close()
    return render_template("inspections.html", inspections=rows[:50], filters=filters, page=_page(), more=len(rows)>50)


@bp.get("/inspections/export.csv")
@permissions_required("inspections.read")
def export_inspections():
    filters, clauses, params = _inspection_filters()
    query, query_params = _inspection_query(clauses, params, limit=False)
    cursor = get_db().cursor(dictionary=True)
    cursor.execute(query, query_params)
    rows = cursor.fetchall()
    cursor.close()

    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(
        ["ID", "Fecha", "Turno", "Estado", "Medición", "Receta", "Material de alambrón",
         "Grado de alambrón", "Lote", "Batch", "Operador"]
    )
    for row in rows:
        writer.writerow(
            _spreadsheet_safe(row[key])
            for key in (
                "id", "inspected_at", "shift_name", "status", "measured_angle",
                "recipe", "wire_rod_material", "wire_rod_grade", "lot", "batch", "operator",
            )
        )
    filename = f"inspecciones_{datetime.now():%Y%m%d_%H%M%S}.csv"
    return Response(
        "\ufeff" + output.getvalue(),
        content_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@bp.get("/inspections/<int:inspection_id>")
@permissions_required("inspections.read")
def inspection_detail(inspection_id: int):
    cursor = get_db().cursor(dictionary=True)
    cursor.execute(
        "SELECT i.*, r.name AS recipe, r.min_angle, r.max_angle, "
        "r.wire_rod_material, r.wire_rod_grade, l.code AS lot, "
        "l.product, b.code AS batch, u.username AS operator "
        "FROM inspections i LEFT JOIN recipes r ON r.id=i.recipe_id "
        "LEFT JOIN lots l ON l.id=i.lot_id LEFT JOIN batches b ON b.id=i.batch_id "
        "LEFT JOIN users u ON u.id=i.operator_id WHERE i.id=%s",
        (inspection_id,),
    )
    item = cursor.fetchone()
    if not item:
        cursor.close()
        abort(404)
    cursor.execute(
        "SELECT o.body, o.created_at, u.username FROM observations o "
        "JOIN users u ON u.id=o.user_id WHERE o.inspection_id=%s ORDER BY o.created_at",
        (inspection_id,),
    )
    observations = cursor.fetchall()
    cursor.close()
    return render_template("inspection_detail.html", inspection=item, observations=observations)


@bp.post("/inspections/<int:inspection_id>/status")
@permissions_required("reports.read", "inspections.status.update")
def update_inspection_status(inspection_id: int):
    status = request.form.get("status", "").strip()
    if status not in {"accepted", "rejected", "review"}:
        flash("Seleccione un estado válido.", "error")
        return redirect(url_for("web.inspection_detail", inspection_id=inspection_id))
    archived = False
    with transaction() as connection:
        cursor = connection.cursor()
        try:
            cursor.execute(
                "SELECT archived_at FROM inspections WHERE id=%s",
                (inspection_id,),
            )
            row = cursor.fetchone()
            if row is None:
                abort(404)
            archived = row[0] is not None
            if not archived:
                cursor.execute(
                    "UPDATE inspections SET status=%s WHERE id=%s",
                    (status, inspection_id),
                )
        finally:
            cursor.close()
    if archived:
        flash("Restaure la inspección desde Retención antes de editar su estado.", "error")
        return redirect(url_for("web.inspection_detail", inspection_id=inspection_id))
    flash(f"Estado actualizado a {status_label(status)}.", "success")
    return redirect(url_for("web.inspection_detail", inspection_id=inspection_id))


@bp.get("/inspections/<int:inspection_id>/image")
@permissions_required("inspections.read")
def inspection_image(inspection_id: int):
    cursor = get_db().cursor()
    cursor.execute("SELECT image_path FROM inspections WHERE id=%s", (inspection_id,))
    row = cursor.fetchone()
    cursor.close()
    if not row or not row[0]:
        abort(404)
    try:
        return send_from_directory(
            current_app.config["IMAGE_DIR"],
            row[0],
            conditional=True,
            max_age=3600,
        )
    except (FileNotFoundError, ValueError):
        abort(404)


@bp.post("/inspections/<int:inspection_id>/retention")
@permissions_required("retention.manage")
def retire_inspection_image_route(inspection_id: int):
    try:
        result = retire_inspection_image(
            current_app._get_current_object(),
            inspection_id,
            deleted_by=g.user["id"],
        )
    except (OSError, ValueError, Error, RuntimeError):
        current_app.logger.exception(
            "No se pudo enviar a retención la imagen de inspección %s.",
            inspection_id,
        )
        flash(
            "No se pudo retirar la imagen. Revise el registro de la aplicación.",
            "error",
        )
        return redirect(url_for("web.inspection_detail", inspection_id=inspection_id))

    if result == "already_running":
        flash("Ya hay una limpieza de imágenes en curso. Intente nuevamente.", "error")
    elif result == "not_found":
        abort(404)
    elif result == "no_image":
        flash("La inspección no tiene una imagen para enviar a Retención.", "error")
    elif result == "missing":
        flash(
            "El archivo ya no existía; se quitó la referencia y quedó registrado en Retención.",
            "success",
        )
    else:
        flash(
            "Imagen retirada y registrada en Retención. La inspección se conservó.",
            "success",
        )
    return redirect(url_for("web.inspection_detail", inspection_id=inspection_id))


@bp.post("/inspections/<int:inspection_id>/archive")
@permissions_required("retention.manage")
def archive_inspection(inspection_id: int):
    with transaction() as connection:
        cursor = connection.cursor()
        try:
            cursor.execute(
                "SELECT external_id, archived_at FROM inspections WHERE id=%s",
                (inspection_id,),
            )
            row = cursor.fetchone()
            if row is None:
                abort(404)
            if row[1] is None:
                archived_at = datetime.now().isoformat(sep=" ")
                cursor.execute(
                    "UPDATE inspections SET archived_at=%s, archived_by=%s "
                    "WHERE id=%s AND archived_at IS NULL",
                    (archived_at, g.user["id"], inspection_id),
                )
                cursor.execute(
                    "INSERT INTO inspection_retention_log "
                    "(inspection_id, external_id, action, performed_by) "
                    "VALUES (%s, %s, 'archived', %s)",
                    (inspection_id, row[0], g.user["id"]),
                )
        finally:
            cursor.close()
    flash("Inspección enviada a Retención; puedes consultarla o restaurarla allí.", "success")
    return redirect(url_for("web.retention_page"))


@bp.post("/inspections/<int:inspection_id>/observations")
@permissions_required("observations.create")
def add_observation(inspection_id: int):
    body = request.form.get("body", "").strip()
    if not body or len(body) > 4000:
        flash("La observación es obligatoria y no debe superar 4.000 caracteres.", "error")
    else:
        with transaction() as connection:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    "SELECT archived_at FROM inspections WHERE id=%s",
                    (inspection_id,),
                )
                row = cursor.fetchone()
                if row is None:
                    abort(404)
                if row[0] is not None:
                    flash(
                        "Restaure la inspección desde Retención antes de agregar observaciones.",
                        "error",
                    )
                else:
                    cursor.execute(
                        "INSERT INTO observations "
                        "(inspection_id, user_id, body) VALUES (%s, %s, %s)",
                        (inspection_id, g.user["id"], body),
                    )
            finally:
                cursor.close()
        if row[0] is None:
            flash("Observación registrada.", "success")
    return redirect(url_for("web.inspection_detail", inspection_id=inspection_id))


@bp.get("/reports")
@permissions_required("reports.read")
def reports():
    now = datetime.now()
    if request.args:
        filters = {
            "from": request.args.get("from", "").strip(),
            "to": request.args.get("to", "").strip(),
        }
    else:
        filters = {
            "from": (now.date() - timedelta(days=29)).isoformat(),
            "to": now.date().isoformat(),
        }

    parsed_dates = {}
    for field in ("from", "to"):
        value = filters[field]
        if not value:
            parsed_dates[field] = None
            continue
        try:
            parsed_dates[field] = datetime.strptime(value, "%Y-%m-%d").date()
        except ValueError:
            abort(400, f"Fecha no válida: {field}.")
    if (
        parsed_dates["from"]
        and parsed_dates["to"]
        and parsed_dates["from"] > parsed_dates["to"]
    ):
        abort(400, "La fecha inicial no puede ser posterior a la fecha final.")

    date_clauses = ["i.archived_at IS NULL"]
    date_params = []
    if parsed_dates["from"]:
        date_clauses.append("i.inspected_at >= %s")
        date_params.append(
            datetime.combine(parsed_dates["from"], datetime.min.time())
        )
    if parsed_dates["to"]:
        date_clauses.append("i.inspected_at < %s")
        date_params.append(
            datetime.combine(
                parsed_dates["to"] + timedelta(days=1),
                datetime.min.time(),
            )
        )
    date_where = " WHERE " + " AND ".join(date_clauses) if date_clauses else ""

    cursor = get_db().cursor(dictionary=True)
    cursor.execute("SELECT l.code AS lot, b.code AS batch, COUNT(*) AS total, "
                   "SUM(i.status='accepted') AS ok, SUM(i.status='rejected') AS bad "
                   "FROM inspections i LEFT JOIN lots l ON l.id=i.lot_id LEFT JOIN batches b ON b.id=i.batch_id "
                   + date_where + " GROUP BY l.code,b.code ORDER BY l.code,b.code", tuple(date_params))
    batches = cursor.fetchall()
    cursor.execute("SELECT DATE(i.inspected_at) AS day, COUNT(*) AS n, "
                   "AVG(i.measured_angle) AS angle, AVG(i.status='accepted')*100 AS rate "
                   "FROM inspections i " + date_where + " GROUP BY 1 ORDER BY 1", tuple(date_params))
    trend = cursor.fetchall()
    cursor.execute(
        "SELECT DATE(i.inspected_at) AS day, i.shift_name, r.name AS recipe, "
        "COUNT(*) AS total, SUM(i.status='accepted') AS accepted, "
        "SUM(i.status='rejected') AS rejected, AVG(i.measured_angle) AS average_angle "
        "FROM inspections i LEFT JOIN recipes r ON r.id=i.recipe_id "
        + date_where
        + " GROUP BY DATE(i.inspected_at), i.shift_name, r.name "
        "ORDER BY day DESC",
        tuple(date_params),
    )
    metrics = cursor.fetchall()
    recent_cutoff = now - timedelta(days=30)
    cursor.execute(
        "SELECT u.username AS operator, COUNT(*) AS total, "
        "SUM(i.status='accepted') AS accepted, "
        "SUM(i.status='rejected') AS rejected, "
        "SUM(i.status='review') AS review, AVG(i.measured_angle) AS average_angle "
        "FROM inspections i JOIN users u ON u.id=i.operator_id "
        "WHERE i.inspected_at >= %s AND i.archived_at IS NULL "
        "GROUP BY u.id, u.username "
        "ORDER BY (SUM(i.status='accepted') * 1.0 / COUNT(*)) DESC, total DESC, u.username",
        (recent_cutoff,),
    )
    operator_metrics = cursor.fetchall()
    cursor.close()
    return render_template(
        "reports.html",
        metrics=metrics,
        operator_metrics=operator_metrics, trend=trend, batches=batches,
        filters=filters,
    )


def _admin_page(table: str, template: str):
    cursor = get_db().cursor(dictionary=True)
    if table == "recipes":
        cursor.execute("SELECT a.*, p.name AS previous FROM recipes a LEFT JOIN recipes p ON a.previous_id=p.id ORDER BY a.name")
    elif table == "lots":
        cursor.execute("SELECT * FROM lots ORDER BY created_at DESC")
    elif table == "batches":
        cursor.execute(
            "SELECT b.*, l.code AS lot FROM batches b LEFT JOIN lots l ON l.id=b.lot_id "
            "ORDER BY b.created_at DESC"
        )
    else:
        cursor.close()
        raise ValueError("Tabla de administración no soportada.")
    rows = cursor.fetchall()
    if table == "batches":
        cursor.execute("SELECT id, code FROM lots ORDER BY code")
        lots = cursor.fetchall()
    else:
        lots = []
    cursor.close()
    return render_template(template, rows=rows, lots=lots)


@bp.get("/admin/recipes")
@permissions_required("recipes.manage")
def recipes_page():
    return _admin_page("recipes", "recipes.html")


@bp.post("/admin/recipes")
@permissions_required("recipes.manage")
def create_recipe():
    name = request.form.get("name", "").strip()
    wire_rod_material = request.form.get("wire_rod_material", "").strip()
    wire_rod_grade = request.form.get("wire_rod_grade", "").strip()
    try:
        minimum, maximum = float(request.form.get("min_angle", "")), float(request.form.get("max_angle", ""))
        diameter = float(request.form["diameter"])
        billet = float(request.form["billet_yield"])
        ideal = float(request.form["ideal"])
        parent = request.form.get("previous_id") or None
        if not (wire_rod_material and 0 < diameter < math.inf and 0 < billet <= 100 and minimum <= ideal <= maximum):
            raise ValueError
        if (
            not name
            or len(name) > 100
            or len(wire_rod_material) > 120
            or len(wire_rod_grade) > 120
            or not (math.isfinite(minimum) and math.isfinite(maximum))
            or minimum > maximum
        ):
            raise ValueError
        with transaction() as connection:
            cursor = connection.cursor()
            cursor.execute(
                "INSERT INTO recipes "
                "(name, min_angle, max_angle, wire_rod_material, wire_rod_grade,diameter,billet_yield,ideal,previous_id) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (name, minimum, maximum, wire_rod_material, wire_rod_grade,diameter,billet,ideal,parent),
            )
            if parent:
                if parent == str(cursor.lastrowid):
                    raise ValueError
                cursor.execute("UPDATE recipes SET active=0 WHERE id=%s AND active=1", (parent,))
                if cursor.rowcount != 1:
                    raise ValueError
            cursor.close()
        flash("Receta registrada.", "success")
    except ValueError:
        flash("Ingrese nombre y tolerancias válidas (mínimo ≤ máximo).", "error")
    except IntegrityError:
        flash("Ya existe una receta con ese nombre.", "error")
    return redirect(url_for("web.recipes_page"))


@bp.post("/admin/recipes/<int:recipe_id>/deactivate")
@permissions_required("recipes.manage")
def deactivate_recipe(recipe_id: int):
    with transaction() as connection:
        cursor = connection.cursor()
        cursor.execute("UPDATE recipes SET active=FALSE WHERE id=%s", (recipe_id,))
        cursor.close()
    flash("Receta desactivada; se conserva para trazabilidad.", "success")
    return redirect(url_for("web.recipes_page"))


@bp.post("/admin/recipes/<int:recipe_id>/activate")
@permissions_required("recipes.manage")
def activate_recipe(recipe_id: int):
    with transaction() as connection:
        cursor = connection.cursor()
        cursor.execute("UPDATE recipes SET active=TRUE WHERE id=%s", (recipe_id,))
        changed = cursor.rowcount > 0
        if not changed:
            cursor.execute("SELECT id FROM recipes WHERE id=%s", (recipe_id,))
            changed = cursor.fetchone() is not None
        cursor.close()
    flash(
        "Receta activada o ya estaba activa." if changed else "Receta inexistente.",
        "success" if changed else "error",
    )
    return redirect(url_for("web.recipes_page"))


@bp.get("/admin/lots")
@permissions_required("lots.manage")
def lots_page():
    return _admin_page("lots", "lots.html")


@bp.post("/admin/lots")
@permissions_required("lots.manage")
def create_lot():
    code = request.form.get("code", "").strip()
    product = request.form.get("product", "").strip()
    if not code or len(code) > 100:
        flash("El código del lote es obligatorio (máximo 100 caracteres).", "error")
    else:
        try:
            with transaction() as connection:
                cursor = connection.cursor()
                cursor.execute("INSERT INTO lots (code, product) VALUES (%s, %s)", (code, product[:120]))
                cursor.close()
            flash("Lote registrado.", "success")
        except IntegrityError:
            flash("Ya existe un lote con ese código.", "error")
    return redirect(url_for("web.lots_page"))


@bp.get("/admin/batches")
@permissions_required("lots.manage")
def batches_page():
    return _admin_page("batches", "batches.html")


@bp.post("/admin/batches")
@permissions_required("lots.manage")
def create_batch():
    lot_id = request.form.get("lot_id", "").strip() or None
    try:
        with transaction() as connection:
            cursor = connection.cursor()
            cursor.execute(
                "SELECT setting_value FROM app_settings "
                "WHERE setting_key='batch_code_sequence' FOR UPDATE"
            )
            sequence_row = cursor.fetchone()
            if not sequence_row:
                raise RuntimeError("No está inicializada la secuencia automática de batches.")
            sequence = int(sequence_row[0])
            cursor.execute(
                "SELECT COALESCE(MAX(CAST(SUBSTR(code, 7) AS INTEGER)), 0) "
                "FROM batches WHERE code REGEXP '^BATCH-[0-9]+$'"
            )
            existing_max = int(cursor.fetchone()[0] or 0)
            next_number = max(sequence, existing_max) + 1
            code = f"BATCH-{next_number:04d}"
            recipe = request.form.get("recipe", "").strip()
            if recipe and lot_id:
                linked = connection.execute("SELECT l.code FROM lots l,recipes r WHERE l.id=? AND r.name=? AND r.active=1",
                                            (lot_id, recipe)).fetchone()
                if not linked:
                    abort(400, "Revise la receta y el lote.")
                code = f"{datetime.now():%Y%m%d-%H%M}-{recipe}-{linked[0]}-B{next_number:04d}"
                if len(code)>100:
                    abort(400, "El código supera 100 caracteres. Acorte el lote o la receta.")
            cursor.execute(
                "UPDATE app_settings SET setting_value=%s "
                "WHERE setting_key='batch_code_sequence'",
                (str(next_number),),
            )
            cursor.execute(
                "INSERT INTO batches (code, lot_id) VALUES (%s, %s)",
                (code, lot_id),
            )
            cursor.close()
        flash(f"Batch {code} registrado.", "success")
    except IntegrityError:
        flash("No se pudo generar el batch o el lote seleccionado no existe.", "error")
    except (TypeError, ValueError):
        flash("La secuencia automática de batches no es válida.", "error")
    return redirect(url_for("web.batches_page"))


@bp.post("/admin/batches/<int:batch_id>/lot")
@permissions_required("lots.manage")
def associate_batch(batch_id: int):
    lot_id = request.form.get("lot_id", "").strip() or None
    try:
        with transaction() as connection:
            cursor = connection.cursor()
            if connection.execute("SELECT 1 FROM inspections WHERE batch_id=? AND lot_id IS NOT ? LIMIT 1",
                                  (batch_id, lot_id)).fetchone():
                raise ValueError("El batch tiene inspecciones. Cree uno nuevo para cambiar de lote.")
            cursor.execute("UPDATE batches SET lot_id=%s WHERE id=%s", (lot_id, batch_id))
            if cursor.rowcount == 0:
                cursor.execute("SELECT id FROM batches WHERE id=%s", (batch_id,))
                if cursor.fetchone() is None:
                    abort(404)
                cursor.execute("SELECT id FROM lots WHERE id=%s", (lot_id,))
                if lot_id and cursor.fetchone() is None:
                    raise ValueError("El lote seleccionado no existe.")
            cursor.close()
        flash("Asociación de batch actualizada.", "success")
    except IntegrityError:
        flash("No se pudo asociar el batch al lote seleccionado.", "error")
    except ValueError as error:
        flash(str(error), "error")
    return redirect(url_for("web.batches_page"))


@bp.get("/admin/users")
@permissions_required("users.manage")
def users_page():
    search_term = request.args.get("q", "").strip()
    role_id = request.args.get("role_id", "").strip()
    filters = {"q": search_term, "role_id": role_id}
    clauses = []
    params = []
    if search_term:
        clauses.append("LOWER(u.username) LIKE LOWER(%s)")
        params.append(f"%{search_term}%")
    if role_id:
        clauses.append("ur.role_id=%s")
        params.append(role_id)
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    cursor = get_db().cursor(dictionary=True)
    max_attempts, lock_minutes = _read_login_policy(cursor)
    cursor.execute(
        "SELECT u.id, u.username, u.active, u.display_name, "
        "CASE WHEN u.locked_until IS NOT NULL "
        "AND u.locked_until <= CURRENT_TIMESTAMP THEN 0 "
        "ELSE u.failed_login_attempts END AS failed_login_attempts, "
        "u.locked_until, (u.locked_until > CURRENT_TIMESTAMP) AS is_locked, "
        "GREATEST(TIMESTAMPDIFF('SECOND', CURRENT_TIMESTAMP, u.locked_until), 0) "
        "AS lock_seconds, GROUP_CONCAT(r.name ORDER BY r.name) AS roles "
        "FROM users u LEFT JOIN user_roles ur ON ur.user_id=u.id "
        "LEFT JOIN roles r ON r.id=ur.role_id" + where +
        " GROUP BY u.id ORDER BY u.username",
        tuple(params),
    )
    users = cursor.fetchall()
    cursor.execute("SELECT id, name FROM roles ORDER BY name")
    roles = cursor.fetchall()
    cursor.close()
    return render_template(
        "users.html",
        users=users,
        roles=roles,
        filters=filters,
        max_attempts=max_attempts,
        lock_minutes=lock_minutes,
    )


@bp.post("/admin/login-security")
@permissions_required("users.manage")
def set_login_security():
    try:
        max_attempts = int(request.form.get("max_attempts", ""))
        lock_minutes = int(request.form.get("lock_minutes", ""))
        if not 1 <= max_attempts <= 100 or not 1 <= lock_minutes <= 1440:
            raise ValueError
    except ValueError:
        flash(
            "Los intentos deben estar entre 1 y 100 y la espera entre 1 y 1.440 minutos.",
            "error",
        )
        return redirect(url_for("web.users_page"))
    with transaction() as connection:
        cursor = connection.cursor()
        cursor.executemany(
            "INSERT INTO app_settings (setting_key, setting_value) VALUES (%s, %s) "
            "ON CONFLICT(setting_key) DO UPDATE SET setting_value=excluded.setting_value",
            (
                ("login_max_attempts", str(max_attempts)),
                ("login_lock_minutes", str(lock_minutes)),
            ),
        )
        cursor.close()
    flash("Configuración de bloqueo actualizada.", "success")
    return redirect(url_for("web.users_page"))


@bp.post("/admin/users")
@permissions_required("users.manage")
def create_user():
    username = request.form.get("username", "").strip()
    password = request.form.get("password", "")
    role_id = request.form.get("role_id", "")
    if not username or len(username) > 80 or len(password) < 12:
        flash("Usuario requerido y contraseña de al menos 12 caracteres.", "error")
    else:
        try:
            with transaction() as connection:
                cursor = connection.cursor()
                cursor.execute(
                    "INSERT INTO users (username, password_hash) VALUES (%s, %s)",
                    (username, hash_password(password)),
                )
                cursor.execute(
                    "INSERT INTO user_roles (user_id, role_id) VALUES (%s, %s)",
                    (cursor.lastrowid, role_id),
                )
                cursor.close()
            flash("Usuario creado.", "success")
        except IntegrityError:
            flash("Usuario existente o rol inválido.", "error")
    return redirect(url_for("web.users_page"))


@bp.post("/admin/users/<int:user_id>/toggle")
@permissions_required("users.manage")
def toggle_user(user_id: int):
    if user_id == g.user["id"]:
        flash("No puede desactivar su propia cuenta.", "error")
        return redirect(url_for("web.users_page"))
    with transaction() as connection:
        cursor = connection.cursor()
        cursor.execute("UPDATE users SET active=NOT active WHERE id=%s", (user_id,))
        cursor.close()
    flash("Estado de usuario actualizado.", "success")
    return redirect(url_for("web.users_page"))


@bp.post("/admin/users/<int:user_id>/delete")
@permissions_required("users.manage")
def delete_user(user_id: int):
    if user_id == g.user["id"]:
        flash("No puede borrar su propia cuenta.", "error")
        return redirect(url_for("web.users_page"))
    try:
        with transaction() as connection:
            cursor = connection.cursor()
            cursor.execute("SELECT id FROM users WHERE id=%s FOR UPDATE", (user_id,))
            if cursor.fetchone() is None:
                raise ValueError("El usuario ya no existe.")
            cursor.execute("SELECT COUNT(*) FROM observations WHERE user_id=%s", (user_id,))
            observation_count = cursor.fetchone()[0]
            if observation_count:
                raise ValueError(
                    "No se puede borrar este usuario porque tiene observaciones registradas. "
                    "Desactívelo para conservar el historial."
                )
            cursor.execute("DELETE FROM users WHERE id=%s", (user_id,))
            cursor.close()
        flash(
            "Usuario borrado. Sus inspecciones se conservan, pero ya no mostrarán su nombre.",
            "success",
        )
    except ValueError as error:
        flash(str(error), "error")
    return redirect(url_for("web.users_page"))


@bp.post("/admin/users/<int:user_id>/roles")
@permissions_required("users.manage")
def assign_user_role(user_id: int):
    try:
        role_id = int(request.form.get("role_id", ""))
    except ValueError:
        flash("Seleccione un rol válido.", "error")
        return redirect(url_for("web.users_page"))
    try:
        with transaction() as connection:
            cursor = connection.cursor()
            cursor.execute("SELECT id FROM users WHERE id=%s FOR UPDATE", (user_id,))
            if cursor.fetchone() is None:
                raise ValueError("Usuario inexistente.")
            cursor.execute("SELECT id FROM roles WHERE id=%s", (role_id,))
            if cursor.fetchone() is None:
                raise ValueError("El rol seleccionado no existe.")
            cursor.execute("DELETE FROM user_roles WHERE user_id=%s", (user_id,))
            cursor.execute(
                "INSERT INTO user_roles (user_id, role_id) VALUES (%s, %s)",
                (user_id, role_id),
            )
            cursor.close()
        flash("Rol actualizado. El usuario ahora tiene solo el rol seleccionado.", "success")
    except ValueError as error:
        flash(str(error), "error")
    return redirect(url_for("web.users_page"))


@bp.post("/admin/users/<int:user_id>/password")
@permissions_required("users.manage")
def reset_user_password(user_id: int):
    password = request.form.get("password", "")
    if len(password) < 12:
        flash("La contraseña debe tener al menos 12 caracteres.", "error")
        return redirect(url_for("web.users_page"))
    with transaction() as connection:
        cursor = connection.cursor()
        cursor.execute(
            "UPDATE users SET password_hash=%s WHERE id=%s",
            (hash_password(password), user_id),
        )
        changed = cursor.rowcount > 0
        cursor.close()
    flash("Contraseña actualizada." if changed else "Usuario inexistente.", "success" if changed else "error")
    return redirect(url_for("web.users_page"))


@bp.get("/admin/roles")
@permissions_required("roles.manage")
def roles_page():
    cursor = get_db().cursor(dictionary=True)
    cursor.execute(
        "SELECT r.id, r.name, r.description, "
        "GROUP_CONCAT(p.code ORDER BY p.code) AS permissions "
        "FROM roles r LEFT JOIN role_permissions rp ON rp.role_id=r.id "
        "LEFT JOIN permissions p ON p.id=rp.permission_id "
        "GROUP BY r.id ORDER BY r.name"
    )
    roles = cursor.fetchall()
    cursor.execute("SELECT id, code, description FROM permissions ORDER BY code")
    permissions = cursor.fetchall()
    cursor.close()
    permission_labels = {
        permission["code"]: _PERMISSION_LABELS.get(permission["code"], permission["description"])
        for permission in permissions
    }
    return render_template(
        "roles.html",
        roles=roles,
        permissions=permissions,
        permission_labels=permission_labels,
    )


@bp.post("/admin/roles")
@permissions_required("roles.manage")
def create_role():
    name = request.form.get("name", "").strip().lower()
    description = request.form.get("description", "").strip()
    if not name or len(name) > 40 or not name.replace("_", "").isalnum():
        flash("El nombre del rol solo puede contener letras, números y guion bajo.", "error")
        return redirect(url_for("web.roles_page"))
    try:
        with transaction() as connection:
            cursor = connection.cursor()
            cursor.execute(
                "INSERT INTO roles (name, description) VALUES (%s, %s)",
                (name, description[:255]),
            )
            role_id = cursor.lastrowid
            selected = request.form.getlist("permissions")
            if selected:
                marks = ", ".join(["%s"] * len(selected))
                cursor.execute(
                    f"SELECT id, code FROM permissions WHERE code IN ({marks})",
                    tuple(selected),
                )
                permission_rows = cursor.fetchall()
                if len(permission_rows) != len(set(selected)):
                    raise ValueError("Se enviaron permisos no reconocidos.")
                cursor.executemany(
                    "INSERT INTO role_permissions (role_id, permission_id) VALUES (%s, %s)",
                    [(role_id, permission_id) for permission_id, _code in permission_rows],
                )
            cursor.close()
        flash("Rol creado.", "success")
    except IntegrityError:
        flash("Ya existe un rol con ese nombre.", "error")
    except ValueError as error:
        flash(str(error), "error")
    return redirect(url_for("web.roles_page"))


@bp.post("/admin/roles/<int:role_id>/permissions")
@permissions_required("roles.manage")
def update_role_permissions(role_id: int):
    selected = request.form.getlist("permissions")
    try:
        with transaction() as connection:
            cursor = connection.cursor()
            cursor.execute("SELECT id FROM roles WHERE id=%s", (role_id,))
            if cursor.fetchone() is None:
                abort(404)
            cursor.execute("DELETE FROM role_permissions WHERE role_id=%s", (role_id,))
            if selected:
                marks = ", ".join(["%s"] * len(selected))
                cursor.execute(
                    f"SELECT id, code FROM permissions WHERE code IN ({marks})",
                    tuple(selected),
                )
                permission_rows = cursor.fetchall()
                if len(permission_rows) != len(set(selected)):
                    raise ValueError("Se enviaron permisos no reconocidos.")
                cursor.executemany(
                    "INSERT INTO role_permissions (role_id, permission_id) VALUES (%s, %s)",
                    [(role_id, permission_id) for permission_id, _code in permission_rows],
                )
            cursor.close()
        flash("Permisos actualizados.", "success")
    except ValueError as error:
        flash(str(error), "error")
    return redirect(url_for("web.roles_page"))


@bp.post("/admin/roles/<int:role_id>/delete")
@permissions_required("roles.manage")
def delete_role(role_id: int):
    protected_roles = {"admin", "operator", "supervisor"}
    try:
        with transaction() as connection:
            cursor = connection.cursor()
            cursor.execute("SELECT name FROM roles WHERE id=%s FOR UPDATE", (role_id,))
            role = cursor.fetchone()
            if role is None:
                abort(404)
            if role[0] in protected_roles:
                raise ValueError("Los roles base del sistema no se pueden eliminar.")
            cursor.execute("SELECT COUNT(*) FROM user_roles WHERE role_id=%s", (role_id,))
            assigned_users = cursor.fetchone()[0]
            if assigned_users:
                raise ValueError(
                    f"No se puede eliminar el rol porque está asignado a {assigned_users} usuario(s). "
                    "Reasigne esos usuarios primero."
                )
            cursor.execute("DELETE FROM roles WHERE id=%s", (role_id,))
            cursor.close()
        flash("Rol eliminado.", "success")
    except ValueError as error:
        flash(str(error), "error")
    return redirect(url_for("web.roles_page"))


@bp.get("/events")
@permissions_required("events.read")
def events_page():
    cursor = get_db().cursor(dictionary=True)
    cursor.execute(
        "SELECT e.id, e.inspection_id, e.event_type, e.message, e.created_at "
        "FROM events e WHERE e.inspection_id IS NULL OR NOT EXISTS "
        "(SELECT 1 FROM inspections i WHERE i.id=e.inspection_id "
        "AND i.archived_at IS NOT NULL) "
        "ORDER BY e.created_at DESC LIMIT 100"
    )
    events = cursor.fetchall()
    cursor.close()
    return render_template("events.html", events=events)


@bp.get("/admin/retention")
@permissions_required("retention.manage")
def retention_page():
    cursor = get_db().cursor(dictionary=True)
    cursor.execute("SELECT setting_value FROM app_settings WHERE setting_key='image_retention_days'")
    row = cursor.fetchone()
    cursor.execute(
        "SELECT setting_value FROM app_settings "
        "WHERE setting_key='image_retention_enabled'"
    )
    enabled_row = cursor.fetchone()
    cursor.execute(
        "SELECT d.inspection_id, d.image_path, d.deleted_at, u.username "
        "FROM deletion_log d LEFT JOIN users u ON u.id=d.deleted_by "
        "ORDER BY d.deleted_at DESC LIMIT 50"
    )
    deletion_log = cursor.fetchall()
    cursor.execute(
        "SELECT i.id, i.external_id, i.inspected_at, i.shift_name, i.status, "
        "i.archived_at, r.name AS recipe, l.code AS lot, b.code AS batch, "
        "u.username AS archived_by "
        "FROM inspections i LEFT JOIN recipes r ON r.id=i.recipe_id "
        "LEFT JOIN lots l ON l.id=i.lot_id LEFT JOIN batches b ON b.id=i.batch_id "
        "LEFT JOIN users u ON u.id=i.archived_by "
        "WHERE i.archived_at IS NOT NULL ORDER BY i.archived_at DESC LIMIT 100"
    )
    archived_inspections = cursor.fetchall()
    cursor.execute(
        "SELECT log.inspection_id, log.external_id, log.action, log.performed_at, "
        "u.username AS performed_by "
        "FROM inspection_retention_log log "
        "LEFT JOIN users u ON u.id=log.performed_by "
        "ORDER BY log.performed_at DESC, log.id DESC LIMIT 100"
    )
    retention_log = cursor.fetchall()
    cursor.close()
    return render_template(
        "retention.html",
        days=row["setting_value"] if row else "365",
        auto_delete_images=(
            enabled_row is None or enabled_row["setting_value"] == "1"
        ),
        deletion_log=deletion_log,
        archived_inspections=archived_inspections,
        retention_log=retention_log,
    )


@bp.post("/admin/retention")
@permissions_required("retention.manage")
def set_retention():
    try:
        days = int(request.form.get("days", ""))
        if not 1 <= days <= 36500:
            raise ValueError
    except ValueError:
        flash("El periodo debe ser un número entre 1 y 36.500 días.", "error")
        return redirect(url_for("web.retention_page"))
    with transaction() as connection:
        cursor = connection.cursor()
        cursor.executemany(
            "INSERT INTO app_settings (setting_key, setting_value) VALUES (%s, %s) "
            "ON CONFLICT(setting_key) DO UPDATE SET setting_value=excluded.setting_value",
            (
                ("image_retention_days", str(days)),
                (
                    "image_retention_enabled",
                    "1" if request.form.get("auto_delete_images") == "on" else "0",
                ),
            ),
        )
        cursor.close()
    flash("Configuración de retención actualizada.", "success")
    return redirect(url_for("web.retention_page"))


@bp.post("/admin/retention/run")
@permissions_required("retention.manage")
def run_retention_cleanup():
    result = cleanup_expired_images(
        current_app._get_current_object(),
        deleted_by=g.user["id"],
    )
    if result["status"] == "already_running":
        flash("Ya hay una limpieza en curso. Intente nuevamente más tarde.", "error")
    elif result["failed"]:
        flash(
            f"Limpieza terminada con errores: {result['removed']} archivo(s) retirado(s), "
            f"{result['missing']} ya no existían y {result['failed']} no se pudieron procesar.",
            "error",
        )
    else:
        flash(
            f"Limpieza terminada: {result['removed']} archivo(s) retirado(s), "
            f"{result['missing']} ya no existían; se conservaron los registros de inspección.",
            "success",
        )
    return redirect(url_for("web.retention_page"))


@bp.post("/admin/retention/inspections/<int:inspection_id>/restore")
@permissions_required("retention.manage")
def restore_archived_inspection(inspection_id: int):
    with transaction() as connection:
        cursor = connection.cursor()
        try:
            cursor.execute(
                "SELECT external_id, archived_at FROM inspections WHERE id=%s",
                (inspection_id,),
            )
            row = cursor.fetchone()
            if row is None:
                abort(404)
            if row[1] is not None:
                cursor.execute(
                    "UPDATE inspections SET archived_at=NULL, archived_by=NULL "
                    "WHERE id=%s AND archived_at IS NOT NULL",
                    (inspection_id,),
                )
                cursor.execute(
                    "INSERT INTO inspection_retention_log "
                    "(inspection_id, external_id, action, performed_by) "
                    "VALUES (%s, %s, 'restored', %s)",
                    (inspection_id, row[0], g.user["id"]),
                )
        finally:
            cursor.close()
    flash("Inspección restaurada a los listados e indicadores activos.", "success")
    return redirect(url_for("web.retention_page"))


@bp.post("/admin/retention/inspections/<int:inspection_id>/delete")
@permissions_required("retention.manage")
def delete_archived_inspection(inspection_id: int):
    result = _delete_archived_inspection_record(
        inspection_id,
        deleted_by=g.user["id"],
    )
    if result == "not_found":
        abort(404)
    if result == "not_archived":
        flash("Solo se pueden eliminar inspecciones archivadas.", "error")
    elif result == "already_running":
        flash("Hay una limpieza de imágenes en curso; intente nuevamente.", "error")
    elif result == "failed":
        flash(
            "No se pudo completar la eliminación. La inspección permanece archivada; "
            "si tenía imagen, esta puede haber sido retirada. Revise el registro de la aplicación.",
            "error",
        )
    else:
        flash(
            "Inspección eliminada definitivamente. Se conservó el registro de auditoría.",
            "success",
        )
    return redirect(url_for("web.retention_page"))


def _delete_archived_inspection_record(
    inspection_id: int,
    deleted_by: int,
) -> str:
    cursor = get_db().cursor()
    try:
        cursor.execute(
            "SELECT archived_at FROM inspections WHERE id=%s",
            (inspection_id,),
        )
        row = cursor.fetchone()
    finally:
        cursor.close()
    if row is None:
        return "not_found"
    if row[0] is None:
        return "not_archived"

    try:
        image_result = retire_inspection_image(
            current_app._get_current_object(),
            inspection_id,
            deleted_by=deleted_by,
        )
    except (OSError, ValueError, Error, RuntimeError):
        current_app.logger.exception(
            "No se pudo preparar la eliminación de inspección %s.",
            inspection_id,
        )
        return "failed"
    if image_result == "already_running":
        return "already_running"
    if image_result == "not_found":
        return "not_found"

    try:
        with transaction() as connection:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    "SELECT external_id, archived_at FROM inspections WHERE id=%s",
                    (inspection_id,),
                )
                row = cursor.fetchone()
                if row is None:
                    return "not_found"
                if row[1] is None:
                    return "not_archived"
                cursor.execute(
                    "INSERT INTO inspection_retention_log "
                    "(inspection_id, external_id, action, performed_by) "
                    "VALUES (%s, %s, 'deleted', %s)",
                    (inspection_id, row[0], deleted_by),
                )
                cursor.execute(
                    "DELETE FROM events WHERE inspection_id=%s",
                    (inspection_id,),
                )
                cursor.execute(
                    "DELETE FROM inspections "
                    "WHERE id=%s AND archived_at IS NOT NULL",
                    (inspection_id,),
                )
                if cursor.rowcount != 1:
                    raise RuntimeError(
                        f"No se pudo eliminar la inspección {inspection_id}."
                    )
            finally:
                cursor.close()
    except (Error, RuntimeError):
        current_app.logger.exception(
            "No se pudo eliminar la inspección archivada %s.",
            inspection_id,
        )
        return "failed"

    return "deleted"


@bp.post("/admin/retention/inspections/bulk")
@permissions_required("retention.manage")
def bulk_manage_archived_inspections():
    action = request.form.get("action")
    if action not in {"restore", "delete"}:
        flash("La acción seleccionada no es válida.", "error")
        return redirect(url_for("web.retention_page"))

    raw_ids = request.form.getlist("inspection_ids")
    if not raw_ids:
        flash("Selecciona al menos una inspección archivada.", "error")
        return redirect(url_for("web.retention_page"))
    if len(raw_ids) > 100:
        flash("Puedes procesar hasta 100 inspecciones a la vez.", "error")
        return redirect(url_for("web.retention_page"))

    try:
        inspection_ids = list(dict.fromkeys(int(value) for value in raw_ids))
        if any(inspection_id <= 0 for inspection_id in inspection_ids):
            raise ValueError
    except ValueError:
        flash("La selección contiene identificadores no válidos.", "error")
        return redirect(url_for("web.retention_page"))

    if action == "restore":
        restored = 0
        not_archived = 0
        not_found = 0
        with transaction() as connection:
            cursor = connection.cursor()
            try:
                for inspection_id in inspection_ids:
                    cursor.execute(
                        "SELECT external_id, archived_at FROM inspections WHERE id=%s",
                        (inspection_id,),
                    )
                    row = cursor.fetchone()
                    if row is None:
                        not_found += 1
                        continue
                    if row[1] is None:
                        not_archived += 1
                        continue
                    cursor.execute(
                        "UPDATE inspections SET archived_at=NULL, archived_by=NULL "
                        "WHERE id=%s AND archived_at IS NOT NULL",
                        (inspection_id,),
                    )
                    if cursor.rowcount == 1:
                        cursor.execute(
                            "INSERT INTO inspection_retention_log "
                            "(inspection_id, external_id, action, performed_by) "
                            "VALUES (%s, %s, 'restored', %s)",
                            (inspection_id, row[0], g.user["id"]),
                        )
                        restored += 1
            finally:
                cursor.close()
        skipped = not_archived + not_found
        flash(
            f"Restauradas: {restored}. Omitidas (ya activas o no encontradas): {skipped}.",
            "success" if skipped == 0 else "error",
        )
        return redirect(url_for("web.retention_page"))

    deleted = 0
    not_archived = 0
    not_found = 0
    already_running = 0
    failed = 0
    for inspection_id in inspection_ids:
        result = _delete_archived_inspection_record(
            inspection_id,
            deleted_by=g.user["id"],
        )
        if result == "deleted":
            deleted += 1
        elif result == "not_archived":
            not_archived += 1
        elif result == "not_found":
            not_found += 1
        elif result == "already_running":
            already_running += 1
        else:
            failed += 1
    skipped = not_archived + not_found + already_running + failed
    flash(
        f"Eliminadas: {deleted}. Omitidas o con error: {skipped} "
        f"(ya activas: {not_archived}, no encontradas: {not_found}, "
        f"limpieza en curso: {already_running}, errores: {failed}). "
        "La auditoría se conserva.",
        "success" if skipped == 0 else "error",
    )
    return redirect(url_for("web.retention_page"))


@bp.get("/simulation")
@simulation_manage_required
def simulation_page():
    return render_template("simulation.html")


@bp.get("/simulation/status")
@simulation_manage_required
def simulation_status():
    return jsonify(simulation_manager.snapshot())


@bp.post("/simulation/start")
@simulation_manage_required
def start_simulation():
    try:
        request_count = int(request.form.get("requests", "100"))
        workers = int(request.form.get("workers", "4"))
    except ValueError:
        return jsonify(error="La cantidad y los trabajadores deben ser números enteros."), 400
    try:
        state = simulation_manager.start(
            current_app._get_current_object(),
            request_count,
            workers,
        )
    except ValueError as error:
        return jsonify(error=str(error)), 400
    except RuntimeError as error:
        return jsonify(error=str(error)), 409
    return jsonify(state), 202


@bp.post("/simulation/stop")
@simulation_manage_required
def stop_simulation():
    state = simulation_manager.stop()
    if state["status"] not in {"running", "stopping"}:
        return jsonify(error="No hay una simulación en curso.", state=state), 409
    return jsonify(state)


@bp.post("/api/inspections")
def receive_inspection():
    supplied_key = request.headers.get("X-API-Key", "")
    registry = current_app.config.get("DEVICE_KEYS")
    if registry:
        device = request.headers.get("X-Device-ID","")
        valid = any(isinstance(entry,dict) and entry.get("id") == device and device
                    and int(time.time()) < entry.get("expires",0)
                    and api_key_matches(supplied_key,entry.get("key","")) for entry in registry)
    else:
        valid = api_key_matches(supplied_key, current_app.config["CAPTURE_API_KEY"])
    if not valid:
        return jsonify(error="No autorizado"), 401
    image_upload = None
    if request.mimetype == "multipart/form-data":
        try:
            payload = json.loads(request.form.get("metadata", ""))
        except (json.JSONDecodeError, TypeError):
            return jsonify(error="El campo metadata debe contener un objeto JSON válido"), 400
        if not isinstance(payload, dict):
            return jsonify(error="El campo metadata debe contener un objeto JSON"), 400
        image_upload = request.files.get("image")
    elif request.is_json:
        payload = request.get_json(silent=True)
    else:
        return jsonify(error="Use JSON o multipart/form-data"), 415
    if not isinstance(payload, dict):
        return jsonify(error="Se requiere un objeto JSON"), 400
    if "image_path" in payload:
        return jsonify(error="No envíe image_path; adjunte el archivo en el campo image"), 400
    if "operator" in payload and (
        not isinstance(payload["operator"], str) or len(payload["operator"].strip()) > 80
    ):
        return jsonify(error="operator debe ser el nombre de usuario registrado (máximo 80 caracteres)"), 400
    required = ("external_id", "recipe", "lot", "batch", "measured_angle")
    if any(payload.get(key) in (None, "") for key in required):
        return jsonify(error="Faltan campos obligatorios", required=list(required)), 400
    try:
        angle = float(payload["measured_angle"])
        if not math.isfinite(angle):
            raise ValueError
        inspected_at = datetime.fromisoformat(payload.get("inspected_at", "").replace("Z", "+00:00")) if payload.get("inspected_at") else datetime.now()
        if inspected_at.tzinfo:
            inspected_at = inspected_at.astimezone().replace(tzinfo=None)
    except (TypeError, ValueError, AttributeError, OverflowError):
        return jsonify(error="Fecha o medición inválida"), 400
    external_id = str(payload["external_id"]).strip()
    if not external_id or len(external_id) > 120:
        return jsonify(error="external_id debe tener entre 1 y 120 caracteres"), 400
    image_path = None
    try:
        if image_upload and image_upload.filename:
            image_path = save_inspection_image(image_upload)
    except ValueError as error:
        return jsonify(error=str(error)), 400
    try:
        added_to_outbox = enqueue_capture(
            current_app.config["CAPTURE_OUTBOX_PATH"],
            external_id,
            {
                **payload,
                "external_id": external_id,
                "measured_angle": angle,
                "inspected_at": inspected_at.isoformat(sep=" "),
            },
            image_path,
        )
    except Exception:
        remove_inspection_image(image_path)
        raise
    if not added_to_outbox:
        remove_inspection_image(image_path)
        return jsonify(
            external_id=external_id,
            status="queued",
            duplicate=True,
            sync_pending=True,
        ), 202
    try:
        result = process_capture(
            {
                **payload,
                "external_id": external_id,
                "measured_angle": angle,
                "inspected_at": inspected_at.isoformat(sep=" "),
            },
            image_path,
        )
    except Error as error:
        record_capture_failure(
            current_app.config["CAPTURE_OUTBOX_PATH"],
            external_id,
            str(error),
        )
        current_app.logger.warning(
            "Inspección %s guardada localmente; SQLite no está disponible.",
            external_id,
            exc_info=True,
        )
        return jsonify(
            external_id=external_id,
            status="queued",
            duplicate=False,
            sync_pending=True,
        ), 202
    except CaptureValidationError as error:
        forget_capture(current_app.config["CAPTURE_OUTBOX_PATH"], external_id)
        remove_inspection_image(image_path)
        return jsonify(error=str(error)), error.status_code
    except Exception as error:
        record_capture_failure(
            current_app.config["CAPTURE_OUTBOX_PATH"],
            external_id,
            str(error),
        )
        current_app.logger.exception(
            "No se pudo confirmar la inspección %s; se conserva en la cola local.",
            external_id,
        )
        raise
    forget_capture(current_app.config["CAPTURE_OUTBOX_PATH"], external_id)
    if image_path and not result["duplicate"]:
        result["image_url"] = url_for(
            "web.inspection_image",
            inspection_id=result["id"],
        )
    return jsonify(result), 200 if result["duplicate"] else 201


@bp.get("/api/events")
@permissions_required("events.read")
def recent_events():
    cursor = get_db().cursor(dictionary=True)
    cursor.execute(
        "SELECT e.id, e.inspection_id, e.event_type, e.message, e.created_at "
        "FROM events e WHERE e.inspection_id IS NULL OR NOT EXISTS "
        "(SELECT 1 FROM inspections i WHERE i.id=e.inspection_id "
        "AND i.archived_at IS NOT NULL) "
        "ORDER BY e.created_at DESC LIMIT 100"
    )
    rows = cursor.fetchall()
    cursor.close()
    return jsonify(events=rows)


@bp.errorhandler(403)
def forbidden(_error):
    if request.path.startswith("/api/"):
        return jsonify(error="Permiso insuficiente"), 403
    return render_template("error.html", code=403, message="No tiene permiso para acceder a esta sección."), 403


@bp.errorhandler(400)
def bad_request(error):
    message = getattr(error, "description", "Solicitud no válida.")
    if request.path.startswith("/api/"):
        return jsonify(error=message), 400
    return render_template("error.html", code=400, message=message), 400


@bp.errorhandler(413)
def request_too_large(_error):
    return jsonify(error="La solicitud supera el límite permitido de 12 MB."), 413


def _page():
    return min(10000000, max(1, request.args.get("page", 1, type=int)))


@bp.post("/admin/users/<int:user_id>/edit")
@permissions_required("users.manage")
def edit_profile(user_id):
    name = request.form.get("display_name", "").strip()
    if not 1 <= len(name) <= 80:
        abort(400, "Indique un nombre de hasta 80 caracteres.")
    with transaction() as db:
        if not db.execute("UPDATE users SET display_name=? WHERE id=?", (name,user_id)).rowcount:
            abort(404)
    flash("Perfil actualizado. Se conserva el identificador de acceso.", "success")
    return redirect(url_for("web.users_page"))


def _can_unlock():
    return "users.manage" in g.permissions or bool(get_db().execute(
        "SELECT 1 FROM user_roles ur JOIN roles r ON r.id=ur.role_id WHERE ur.user_id=? AND r.name='supervisor'",
        (g.user["id"],)).fetchone())


@bp.get("/access")
@login_required
def locked_accounts():
    if not _can_unlock():
        abort(403)
    rows = get_db().execute("""SELECT u.id,u.username FROM users u JOIN user_roles ur ON ur.user_id=u.id
        JOIN roles r ON r.id=ur.role_id WHERE r.name='operator' AND u.active=1 AND u.locked_until>CURRENT_TIMESTAMP
        AND (SELECT count(*) FROM user_roles x WHERE x.user_id=u.id)=1""").fetchall()
    return render_template("access.html", rows=rows)


@bp.post("/access/<int:user_id>")
@login_required
def unlock(user_id):
    with transaction() as db:
        if not _can_unlock():
            abort(403)
        if not db.execute("""UPDATE users SET failed_login_attempts=0,locked_until=NULL
            WHERE id=? AND active=1 AND locked_until>CURRENT_TIMESTAMP
            AND (SELECT count(*) FROM user_roles WHERE user_id=users.id)=1
            AND EXISTS(SELECT 1 FROM user_roles ur JOIN roles r ON ur.role_id=r.id
                       WHERE ur.user_id=users.id AND r.name='operator')""",(user_id,)).rowcount:
            abort(403)
    return redirect(url_for("web.locked_accounts"))


def _local_event(value):
    return datetime.fromisoformat(str(value)).replace(tzinfo=timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S")


@bp.route("/recovery", methods=["GET","POST"])
@login_required
def issue_recovery():
    code = None
    if request.method == "POST":
        with transaction() as db:
            current = db.execute("SELECT password_hash FROM users WHERE id=?", (g.user["id"],)).fetchone()
            if not check_password_hash(current[0],request.form.get("password","")):
                abort(403)
            code = secrets.token_urlsafe(32)
            db.execute("UPDATE users SET recovery_digest=?, recovery_until=? WHERE id=?",
                       (hashlib.sha256(code.encode()).hexdigest(),int(time.time())+90*86400,g.user["id"]))
    return Response(render_template("recovery.html", issue=True,code=code),headers={"Cache-Control":"no-store"})


@bp.route("/recover", methods=["GET","POST"])
def recover():
    if request.method == "POST":
        password = request.form.get("password","")
        digest = hashlib.sha256(request.form.get("code","").strip().encode()).hexdigest()
        if not 12 <= len(password) <= 256:
            abort(400,"Use entre 12 y 256 caracteres.")
        with transaction() as db:
            row = db.execute("""SELECT id FROM users WHERE username=? AND active=1
                AND recovery_digest=? AND recovery_until>?""",
                (request.form.get("username","").strip(),digest,int(time.time()))).fetchone()
            if not row:
                abort(400,"Código inválido o vencido.")
            db.execute("UPDATE users SET password_hash=?,failed_login_attempts=0,locked_until=NULL WHERE id=?",
                       (hash_password(password),row[0]))
            db.execute("INSERT INTO events(event_type,message) VALUES('account_recovery',?)",
                       (f"Recuperación de cuenta #{row[0]}",))
        session.clear()
        flash("Contraseña actualizada. Inicie sesión y emita otro código de reserva.","success")
        return redirect(url_for("web.login"))
    return render_template("recovery.html",issue=False)
