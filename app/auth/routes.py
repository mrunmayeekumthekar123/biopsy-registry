from flask import Blueprint, render_template, request, session, redirect, url_for, flash, g
from sqlalchemy import text
from app import db, bcrypt
from app.models import User, Hospital
from app.audit.logger import log_action
from functools import wraps

auth_bp = Blueprint('auth', __name__)


# ── Decorators ────────────────────────────────────────────────
# These are reusable guards we put on any route that needs
# authentication or a specific role.

def login_required(f):
    """Redirect to login if user is not in session."""
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'user_id' not in session:
            flash('Please log in to access this page.', 'warning')
            return redirect(url_for('auth.login'))
        return f(*args, **kwargs)
    return decorated


def require_role(*roles):
    """Block access if user's role is not in the allowed list."""
    def decorator(f):
        @wraps(f)
        def decorated(*args, **kwargs):
            if session.get('role') not in roles:
                flash('You do not have permission to access this page.', 'danger')
                return redirect(url_for('cases.index'))
            return f(*args, **kwargs)
        return decorated
    return decorator


# ── Routes ────────────────────────────────────────────────────

@auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    # If already logged in, go straight to dashboard
    if 'user_id' in session:
        return redirect(url_for('cases.index'))

    if request.method == 'POST':
        email    = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')

        # Look up user by email
        # Note: this query runs WITHOUT RLS context because we
        # haven't set the hospital yet — that's why users table
        # needs to be queryable at login time.
        # We handle this by running this query as a direct lookup.
        user = db.session.execute(
            text("""
                SELECT u.id, u.email, u.password_hash, u.full_name,
                       u.role, u.hospital_id, u.is_active, u.initials,
                       h.name as hospital_name
                FROM users u
                JOIN hospitals h ON h.id = u.hospital_id
                WHERE u.email = :email
            """),
            {'email': email}
        ).fetchone()

        if not user or not user.is_active:
            flash('Invalid email or password.', 'danger')
            return render_template('auth/login.html')

        # bcrypt.check_password_hash compares the submitted password
        # against the stored hash. Even if someone steals the database,
        # they cannot reverse the hash to get the original password.
        if not bcrypt.check_password_hash(user.password_hash, password):
            # Log failed attempt — important for security monitoring
            log_action(
                action='LOGIN_FAILED',
                hospital_id=str(user.hospital_id),
                user_id=str(user.id),
                status='failure',
                details={'email': email, 'reason': 'wrong_password'}
            )
            flash('Invalid email or password.', 'danger')
            return render_template('auth/login.html')

        # Success — store everything we need in the session
        session.clear()
        session['user_id']       = str(user.id)
        session['hospital_id']   = str(user.hospital_id)
        session['role']          = user.role
        session['full_name']     = user.full_name
        session['hospital_name'] = user.hospital_name
        session['initials']      = user.initials

        # Update last_login timestamp
        db.session.execute(
            text("UPDATE users SET last_login = NOW() WHERE id = :id"),
            {'id': str(user.id)}
        )
        db.session.commit()

        log_action(
            action='LOGIN',
            hospital_id=str(user.hospital_id),
            user_id=str(user.id),
            status='success'
        )

        flash(f'Welcome back, {user.full_name}!', 'success')
        return redirect(url_for('cases.index'))

    return render_template('auth/login.html')


@auth_bp.route('/logout')
def logout():
    if 'user_id' in session:
        log_action(
            action='LOGOUT',
            hospital_id=session.get('hospital_id'),
            user_id=session.get('user_id'),
            status='success'
        )
    session.clear()
    flash('You have been logged out.', 'info')
    return redirect(url_for('auth.login'))