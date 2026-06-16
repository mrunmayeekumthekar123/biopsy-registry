from flask import Blueprint, render_template, session, request, redirect, url_for, flash
from app import db, bcrypt
from app.auth.routes import login_required, require_role
from app.audit.logger import log_action
from sqlalchemy import text
import uuid

admin_bp = Blueprint('admin', __name__)


@admin_bp.route('/')
@login_required
@require_role('admin')
def index():
    # All users in this hospital (RLS scopes this automatically)
    users = db.session.execute(text("""
        SELECT id, full_name, email, role, designation, is_active, created_at, last_login
        FROM users
        ORDER BY created_at DESC
    """)).fetchall()

    # Recent audit logs for this hospital
    logs = db.session.execute(text("""
        SELECT al.*, u.full_name as user_name
        FROM audit_logs al
        LEFT JOIN users u ON u.id = al.user_id
        ORDER BY al.created_at DESC
        LIMIT 50
    """)).fetchall()

    return render_template('admin/index.html', users=users, logs=logs)


@admin_bp.route('/users/new', methods=['GET', 'POST'])
@login_required
@require_role('admin')
def new_user():
    if request.method == 'POST':
        email     = request.form.get('email', '').strip().lower()
        full_name = request.form.get('full_name', '').strip()
        role      = request.form.get('role')
        desig     = request.form.get('designation', '').strip()
        initials  = request.form.get('initials', '').strip().upper()
        password  = request.form.get('password', '')

        # Check email not already taken
        existing = db.session.execute(
            text("SELECT id FROM users WHERE email = :email"),
            {'email': email}
        ).fetchone()

        if existing:
            flash('A user with that email already exists.', 'danger')
            return render_template('admin/new_user.html')

        password_hash = bcrypt.generate_password_hash(password).decode('utf-8')

        user_id = str(uuid.uuid4())
        db.session.execute(text("""
            INSERT INTO users
                (id, hospital_id, email, password_hash, full_name,
                 role, designation, initials, is_active)
            VALUES
                (:id, :hospital_id, :email, :password_hash, :full_name,
                 :role, :designation, :initials, true)
        """), {
            'id':            user_id,
            'hospital_id':   session['hospital_id'],
            'email':         email,
            'password_hash': password_hash,
            'full_name':     full_name,
            'role':          role,
            'designation':   desig,
            'initials':      initials,
        })
        db.session.commit()

        log_action(
            action='CREATE_USER',
            hospital_id=session['hospital_id'],
            user_id=session['user_id'],
            resource_type='user',
            resource_id=user_id,
            details={'email': email, 'role': role}
        )

        flash(f'User {full_name} created successfully.', 'success')
        return redirect(url_for('admin.index'))

    return render_template('admin/new_user.html')


@admin_bp.route('/users/<user_id>/toggle', methods=['POST'])
@login_required
@require_role('admin')
def toggle_user(user_id):
    user = db.session.execute(
        text("SELECT id, is_active, full_name FROM users WHERE id = :id"),
        {'id': user_id}
    ).fetchone()

    if not user:
        flash('User not found.', 'danger')
        return redirect(url_for('admin.index'))

    new_status = not user.is_active
    db.session.execute(
        text("UPDATE users SET is_active = :status WHERE id = :id"),
        {'status': new_status, 'id': user_id}
    )
    db.session.commit()

    action = 'ACTIVATE_USER' if new_status else 'DEACTIVATE_USER'
    log_action(action=action, hospital_id=session['hospital_id'],
               user_id=session['user_id'], resource_type='user',
               resource_id=user_id)

    flash(f"{'Activated' if new_status else 'Deactivated'} {user.full_name}.", 'success')
    return redirect(url_for('admin.index'))