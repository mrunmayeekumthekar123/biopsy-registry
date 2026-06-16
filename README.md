# Nephrology Biopsy Registry

A multi-tenant clinical research platform built for a real nephrology 
practice. Enables multiple hospitals to register kidney biopsy cases, 
track patient outcomes over 12 months, and export research-ready data — 
with complete data isolation between hospitals enforced at the database level.

**Live demo:** https://biopsy-registry.onrender.com  
**Demo credentials:** email `admin@suhrc.in` / password `changeme123`

---

## The Real-World Context

My father is a nephrologist at SUHRC, Pune, part of a multi-centre 
research group collecting kidney biopsy data across hospitals in 
Maharashtra. The group was using paper Clinical Research Forms (CRFs). 
This platform digitises that workflow — the forms, the follow-up 
schedule, and the data export — while enforcing strict data isolation 
so each hospital only ever sees their own patients.

---

## Core Features

### Multi-Tenant Architecture
Multiple hospitals share one platform and one database. A doctor at 
City Hospital cannot see, query, or export General Hospital's patients 
— even if the application code has a bug. Data isolation is enforced 
at the PostgreSQL engine level, not the application level.

### PostgreSQL Row Level Security (RLS)
The security centrepiece of the system. Every table that holds patient 
data has an RLS policy attached:

```sql
CREATE POLICY tenant_isolation ON patients
    USING (
        hospital_id = current_setting('app.current_hospital_id', TRUE)::UUID
    );
```

Before every database query, a Flask middleware sets a PostgreSQL 
session variable:

```python
def set_rls_context():
    hospital_id = session.get('hospital_id')
    db.session.execute(
        text("SET app.current_hospital_id = :hid"),
        {'hid': str(hospital_id)}
    )
```

PostgreSQL automatically appends `WHERE hospital_id = <current_hospital>` 
to every query on protected tables. Two independent security layers — 
if the application forgets a filter, the database enforces it anyway.

### Longitudinal Follow-Up Tracking
When a biopsy case is created, the system automatically generates four 
follow-up slots at 1, 3, 6, and 12 months with computed due dates. 
Status is calculated automatically:

- **Pending** — not yet due
- **Due soon** — due within 14 days
- **Overdue** — past due date, no data entered
- **Available** — data entered
- **Unavailable** — patient lost to follow-up

The dashboard surfaces overdue and upcoming follow-ups so clinicians 
never miss a data collection window.

### Role-Based Access Control
Three roles with different permissions:

| Capability | Staff | Doctor | Admin |
|---|---|---|---|
| View cases | ✅ | ✅ | ✅ |
| Create / edit cases | ✅ | ✅ | ✅ |
| Enter follow-up data | ✅ | ✅ | ✅ |
| Export CSV | ✅ | ✅ | ✅ |
| View audit logs | ❌ | ❌ | ✅ |
| Manage users | ❌ | ❌ | ✅ |

### Structured Audit Logging
Every significant action writes a structured log entry — login, logout, 
case creation, follow-up entry, CSV export, failed login attempts. Audit 
logs are immutable: the application database role has `UPDATE` and 
`DELETE` revoked on the `audit_logs` table at the PostgreSQL level.

### JSONB for Complex Clinical Data
The biopsy CRF has 80+ fields across sections — symptoms, labs, 
serology, histology, immunofluorescence, treatment. Rather than an 
80-column table, complex sections are stored as JSONB, which is 
structured, indexed, and queryable:

```sql
WHERE labs->>'hiv' = 'Pos'
WHERE histology->>'interstitial_fibrosis' = 'severe'
```

### Hospital-Scoped CSV Export
Researchers can export all their hospital's cases as a flat CSV for 
statistical analysis. RLS ensures the export query is automatically 
scoped — it is architecturally impossible to export another hospital's 
data.

---

## Tech Stack

| Layer | Technology | Why |
|---|---|---|
| Backend | Python / Flask | Explicit architecture, full control over every component |
| Database | PostgreSQL 17 | Native Row Level Security, JSONB, UUID support |
| ORM | SQLAlchemy | Parameterised queries, Python-to-SQL mapping |
| Auth | Flask-Bcrypt | Industry-standard password hashing with salt |
| Frontend | Bootstrap 5 | Responsive, professional UI without custom CSS overhead |
| Hosting | Render | Simple deployment, managed PostgreSQL, automatic SSL |

---

## Database Schema
hospitals        — tenant root, one row per hospital

users            — staff/doctor/admin accounts, scoped to hospital

patients         — demographic records, one per patient

biopsy_cases     — one per biopsy event, references patient

complex sections stored as JSONB

biopsy_followups — one row per time point (1m/3m/6m/12m) per case

status computed automatically from due dates

audit_logs       — immutable action log, no UPDATE/DELETE permitted

---

## Security Architecture

**Defence in depth** — security at every layer:

1. **bcrypt passwords** — intentionally slow hashing with automatic 
   salting. Cannot be reversed even if the database is stolen.

2. **PostgreSQL RLS** — tenant isolation enforced by the database 
   engine. Survives application-level bugs.

3. **Session-based auth** — Flask signed sessions. Server-side role 
   and hospital context stored in session, not trusted from the client.

4. **Role decorators** — every route is protected by `@login_required` 
   and `@require_role()`. Unauthorised access attempts are logged.

5. **Immutable audit logs** — `REVOKE UPDATE, DELETE ON audit_logs` 
   means the application literally cannot tamper with its own audit 
   trail.

6. **Parameterised queries throughout** — no string concatenation in 
   SQL. SQL injection is not possible.

---

## Project Structure
hospital_registry/

├── app/

│   ├── init.py          # App factory — creates Flask app

│   ├── config.py            # Environment-based configuration

│   ├── models.py            # SQLAlchemy models

│   ├── middleware.py        # RLS context middleware

│   ├── auth/

│   │   └── routes.py        # Login, logout, decorators

│   ├── cases/

│   │   └── routes.py        # Biopsy CRUD, follow-ups, CSV export

│   ├── admin/

│   │   └── routes.py        # User management, audit log viewer

│   ├── audit/

│   │   └── logger.py        # Structured audit logger

│   └── templates/

│       ├── shared/base.html # Base template with navbar

│       ├── auth/            # Login page

│       ├── cases/           # Dashboard, forms, case view

│       └── admin/           # Admin panel

├── migrations/

│   └── 001_schema.sql       # Full schema with RLS policies

├── static/

├── run.py                   # Entry point

├── gunicorn.conf.py         # Production server config

└── requirements.txt

---

## Local Setup

**Prerequisites:** Python 3.8+, PostgreSQL 16+

```bash
# Clone and set up environment
git clone https://github.com/YOUR_USERNAME/biopsy-registry.git
cd biopsy-registry
python -m venv venv
source venv/bin/activate  # Windows: venv\Scripts\activate
pip install -r requirements.txt

# Configure environment
cp .env.example .env
# Edit .env with your database credentials

# Set up database
psql -U postgres -c "CREATE DATABASE hospital_registry;"
psql -U postgres -c "CREATE USER hospital_app WITH PASSWORD 'yourpassword';"
psql -U postgres -c "GRANT ALL PRIVILEGES ON DATABASE hospital_registry TO hospital_app;"
psql -U postgres -d hospital_registry -f migrations/001_schema.sql

# Run
flask run
```

---

## Key Interview Talking Points

**"Why PostgreSQL RLS over application-level filtering?"**  
Application-level filtering means every developer must remember to add 
`WHERE hospital_id = current_hospital` to every query. One forgotten 
clause means a data breach. RLS moves that filter into the database 
engine — it applies automatically to every query regardless of what the 
application code does. Defence in depth.

**"Why JSONB for clinical data sections?"**  
The biopsy CRF has 80+ fields across symptoms, labs, histology, and 
immunofluorescence. An 80-column relational table is unmaintainable and 
schema migrations become painful. JSONB stores structured data flexibly 
while remaining queryable with standard SQL operators. Each JSONB section 
maps directly to a section in the paper CRF.

**"Why bcrypt over SHA-256?"**  
SHA-256 is designed to be fast — bad for passwords because attackers can 
try billions of guesses per second. bcrypt is intentionally slow, with 
a configurable work factor. It also automatically salts every hash, 
preventing rainbow table attacks. Industry standard for password storage.

**"How does multi-tenancy work here?"**  
One database, one application, multiple hospitals. Every data table has 
a `hospital_id` foreign key. At login, the user's `hospital_id` is 
stored in their session. A Flask middleware fires before every request 
and sets a PostgreSQL session variable. RLS policies read that variable 
and filter every query automatically. Hospitals are completely isolated 
from each other at the database engine level.

---

## Status

This is an active prototype currently being piloted at SUHRC, Pune as 
part of a multi-centre nephrology biopsy research study. Production 
deployment with full security hardening, HTTPS, backups, and compliance 
review is planned pending research group evaluation.

---

## Author

Built by [Mrunmayee Kumthekar] — second year ENTC student at [Cummins College of Engineering for Women, Pune].  
Targeting SWE internships for Summer 2027.  
[https://www.linkedin.com/in/mrunmayee-kumthekar-a20385331/] · [https://github.com/mrunmayeekumthekar123]
