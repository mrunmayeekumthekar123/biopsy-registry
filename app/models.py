from app import db
from datetime import datetime, timezone

class Hospital(db.Model):
    __tablename__ = 'hospitals'

    id          = db.Column(db.String, primary_key=True)
    name        = db.Column(db.String(255), nullable=False)
    code        = db.Column(db.String(10), nullable=False)
    city        = db.Column(db.String(100))
    state       = db.Column(db.String(100))
    is_active   = db.Column(db.Boolean, default=True)
    created_at  = db.Column(db.DateTime(timezone=True))

    # One hospital has many users and many patients
    users       = db.relationship('User', foreign_keys='User.hospital_id', backref='hospital')
    patients    = db.relationship('Patient', backref='hospital')


class User(db.Model):
    __tablename__ = 'users'

    id            = db.Column(db.String, primary_key=True)
    hospital_id   = db.Column(db.String, db.ForeignKey('hospitals.id'), nullable=False)
    email         = db.Column(db.String(255), nullable=False, unique=True)
    password_hash = db.Column(db.String(255), nullable=False)
    full_name     = db.Column(db.String(255), nullable=False)
    role          = db.Column(db.String(20), nullable=False)
    designation   = db.Column(db.String(100))
    initials      = db.Column(db.String(5))
    is_active     = db.Column(db.Boolean, default=True)
    created_at    = db.Column(db.DateTime(timezone=True))
    last_login    = db.Column(db.DateTime(timezone=True))


class Patient(db.Model):
    __tablename__ = 'patients'

    id            = db.Column(db.String, primary_key=True)
    hospital_id   = db.Column(db.String, db.ForeignKey('hospitals.id'), nullable=False)
    first_name    = db.Column(db.String(100), nullable=False)
    last_name     = db.Column(db.String(100), nullable=False)
    date_of_birth = db.Column(db.Date, nullable=False)
    gender        = db.Column(db.String(20))
    phone         = db.Column(db.String(20))
    created_at    = db.Column(db.DateTime(timezone=True))
    created_by    = db.Column(db.String, db.ForeignKey('users.id'), nullable=False)

    # One patient has many biopsy cases
    biopsy_cases  = db.relationship('BiopsyCase', backref='patient')


class BiopsyCase(db.Model):
    __tablename__ = 'biopsy_cases'

    id                      = db.Column(db.String, primary_key=True)
    hospital_id             = db.Column(db.String, db.ForeignKey('hospitals.id'), nullable=False)
    patient_id              = db.Column(db.String, db.ForeignKey('patients.id'), nullable=False)
    created_by              = db.Column(db.String, db.ForeignKey('users.id'), nullable=False)
    nephrologist_id         = db.Column(db.String, db.ForeignKey('users.id'))
    case_number             = db.Column(db.String(20), nullable=False, unique=True)
    data_entry_date         = db.Column(db.Date)
    presentation_date       = db.Column(db.Date)
    native_or_allograft     = db.Column(db.String(20))
    indication              = db.Column(db.String(50))
    symptoms                = db.Column(db.JSON, default=dict)
    comorbidities           = db.Column(db.JSON, default=dict)
    medications             = db.Column(db.JSON, default=dict)
    examination             = db.Column(db.JSON, default=dict)
    labs                    = db.Column(db.JSON, default=dict)
    serology                = db.Column(db.JSON, default=dict)
    clinical_impression_pre = db.Column(db.Text)
    histology               = db.Column(db.JSON, default=dict)
    immunofluorescence      = db.Column(db.JSON, default=dict)
    electron_microscopy     = db.Column(db.Text)
    clinician_commentary    = db.Column(db.Text)
    treatment               = db.Column(db.JSON, default=dict)
    status                  = db.Column(db.String(20), default='draft')
    created_at              = db.Column(db.DateTime(timezone=True))
    updated_at              = db.Column(db.DateTime(timezone=True))

    followups = db.relationship('BiopsyFollowup', backref='biopsy_case')


class BiopsyFollowup(db.Model):
    __tablename__ = 'biopsy_followups'

    id                 = db.Column(db.String, primary_key=True)
    biopsy_case_id     = db.Column(db.String, db.ForeignKey('biopsy_cases.id'), nullable=False)
    hospital_id        = db.Column(db.String, db.ForeignKey('hospitals.id'), nullable=False)
    time_point         = db.Column(db.String(5), nullable=False)
    status             = db.Column(db.String(20), default='pending')
    due_date           = db.Column(db.Date)
    entered_at         = db.Column(db.DateTime(timezone=True))
    entered_by         = db.Column(db.String, db.ForeignKey('users.id'))
    dialysis_dependent = db.Column(db.Boolean)
    serum_creatinine   = db.Column(db.Numeric(6, 2))
    urine_output       = db.Column(db.Numeric(8, 2))
    serum_proteins     = db.Column(db.Numeric(5, 2))
    urine_routine      = db.Column(db.JSON, default=dict)
    proteinuria        = db.Column(db.JSON, default=dict)
    recovery_status    = db.Column(db.String(30))
    remission_status   = db.Column(db.String(20))
    further_therapy    = db.Column(db.Text)
    clinical_impression = db.Column(db.Text)


class AuditLog(db.Model):
    __tablename__ = 'audit_logs'

    id            = db.Column(db.String, primary_key=True)
    hospital_id   = db.Column(db.String, db.ForeignKey('hospitals.id'), nullable=False)
    user_id       = db.Column(db.String, db.ForeignKey('users.id'))
    action        = db.Column(db.String(50), nullable=False)
    resource_type = db.Column(db.String(50))
    resource_id   = db.Column(db.String)
    ip_address    = db.Column(db.String(45))
    status        = db.Column(db.String(20), default='success')
    details       = db.Column(db.JSON)
    created_at    = db.Column(db.DateTime(timezone=True))