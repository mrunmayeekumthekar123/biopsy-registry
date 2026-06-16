import os
import uuid
os.environ['DATABASE_URL'] = 'postgresql://biopsy_registry_db_user:wOfBJiS2Q7uR2fR7iupYZg9rCkolPy7s@dpg-d8oba7n7f7vs73ehevpg-a.oregon-postgres.render.com/biopsy_registry_db'

from app import create_app, bcrypt, db
from sqlalchemy import text

app = create_app()
with app.app_context():
    # Hospital already exists — just get its ID
    hospital = db.session.execute(
        text("SELECT id FROM hospitals WHERE code = 'SUHRC'")
    ).fetchone()

    hospital_id = str(hospital.id)
    print('Found hospital:', hospital_id)

    # Set RLS context
    db.session.execute(
        text("SET app.current_hospital_id = :hid"),
        {'hid': hospital_id}
    )

    pw = bcrypt.generate_password_hash('changeme123').decode('utf-8')
    db.session.execute(text("""
        INSERT INTO users
            (id, hospital_id, email, password_hash, full_name, role, initials, is_active)
        VALUES
            (:id, :hid, :email, :pw, :name, :role, :initials, true)
    """), {
        'id':       str(uuid.uuid4()),
        'hid':      hospital_id,
        'email':    'admin@suhrc.in',
        'pw':       pw,
        'name':     'Dr. Admin',
        'role':     'admin',
        'initials': 'AD'
    })
    db.session.commit()
    print('Done. User created.')