from app import db
from sqlalchemy import text
from flask import request, session
import uuid

def log_action(action, hospital_id, user_id=None, status='success',
               resource_type=None, resource_id=None, details=None):
    """
    Write a structured audit log entry.

    Called throughout the app whenever something significant happens:
    login, logout, view patient, create case, export CSV, etc.

    We use raw SQL here instead of the ORM because audit logs
    need to write even when the RLS context isn't set correctly —
    for example, logging a failed login attempt.
    """
    import json

    try:
        db.session.execute(
            text("""
                INSERT INTO audit_logs
                    (id, hospital_id, user_id, action, resource_type,
                     resource_id, ip_address, status, details, created_at)
                VALUES
                    (:id, :hospital_id, :user_id, :action, :resource_type,
                     :resource_id, :ip_address, :status, :details, NOW())
            """),
            {
                'id':            str(uuid.uuid4()),
                'hospital_id':   str(hospital_id),
                'user_id':       str(user_id) if user_id else None,
                'action':        action,
                'resource_type': resource_type,
                'resource_id':   str(resource_id) if resource_id else None,
                'ip_address':    request.remote_addr if request else None,
                'status':        status,
                'details':       json.dumps(details) if details else None,
            }
        )
        db.session.commit()
    except Exception as e:
        # Audit logging must never crash the main application.
        # If logging fails, we print the error but let the request continue.
        print(f'[AUDIT ERROR] Failed to log action {action}: {e}')