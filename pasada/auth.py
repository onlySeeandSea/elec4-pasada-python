"""Sessions, login checks and role checks (decorators)."""
from __future__ import annotations

from functools import wraps

from flask import flash, g, jsonify, redirect, request, session, url_for

from .db import get_db


def load_current_user() -> None:
    """Runs before every request: puts the signed-in user (or None) on flask.g."""
    g.user = None
    user_id = session.get("user_id")
    if user_id is not None:
        row = get_db().execute("SELECT id, full_name, email, phone, role FROM users WHERE id = ?", (user_id,)).fetchone()
        g.user = dict(row) if row else None


def _is_api() -> bool:
    return request.path.startswith("/api/")


def login_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if g.user is None:
            if _is_api():
                return jsonify(error="Please log in first"), 401
            flash("Please log in first.", "error")
            return redirect(url_for("views.login", next=request.path))
        return view(*args, **kwargs)
    return wrapper


def roles_required(*roles):
    """@roles_required('admin', 'operator') -- also implies login_required."""
    def decorator(view):
        @wraps(view)
        @login_required
        def wrapper(*args, **kwargs):
            if g.user["role"] not in roles:
                message = f"This page is for {' or '.join(roles)} accounts only"
                if _is_api():
                    return jsonify(error=message), 403
                flash(message + ".", "error")
                return redirect(url_for("views.dashboard"))
            return view(*args, **kwargs)
        return wrapper
    return decorator


def sign_in(user) -> None:
    session.clear()
    session["user_id"] = user["id"]


def sign_out() -> None:
    session.clear()
