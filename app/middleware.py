from flask import session
from app import db
from sqlalchemy import text

def set_rls_context():
    hospital_id = session.get('hospital_id')

    if hospital_id:
        db.session.execute(
            text("SET app.current_hospital_id = :hid"),
            {'hid': str(hospital_id)}
        )
    else:
        # Use a nil UUID — valid format but matches no hospital
        db.session.execute(
            text("SET app.current_hospital_id = '00000000-0000-0000-0000-000000000000'")
        )