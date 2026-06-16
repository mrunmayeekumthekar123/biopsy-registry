from flask import Blueprint, render_template, session, request, redirect, url_for, flash, jsonify
from app import db
from app.auth.routes import login_required
from app.audit.logger import log_action
from sqlalchemy import text
from datetime import date, timedelta
import uuid

cases_bp = Blueprint('cases', __name__)


@cases_bp.route('/')
@login_required
def index():
    _refresh_followup_statuses()

    # Get search/filter parameters from URL
    # e.g. /cases/?search=sharma&indication=aki&status=draft
    search     = request.args.get('search', '').strip()
    indication = request.args.get('indication', '')
    status     = request.args.get('status', '')

    # Build query dynamically based on what filters are active
    # We use parameterized queries — never string concatenation —
    # to prevent SQL injection
    filters = []
    params  = {}

    if search:
        filters.append("""
            (LOWER(p.first_name) LIKE :search
            OR LOWER(p.last_name) LIKE :search
            OR LOWER(bc.case_number) LIKE :search)
        """)
        params['search'] = f'%{search.lower()}%'

    if indication:
        filters.append("bc.indication = :indication")
        params['indication'] = indication

    if status:
        filters.append("bc.status = :status")
        params['status'] = status

    where_clause = ('WHERE ' + ' AND '.join(filters)) if filters else ''

    cases = db.session.execute(text(f"""
        SELECT
            bc.id,
            bc.case_number,
            bc.status,
            bc.presentation_date,
            bc.indication,
            bc.created_at,
            p.first_name,
            p.last_name,
            p.date_of_birth,
            COUNT(bf.id) FILTER (WHERE bf.status = 'overdue')   as overdue_count,
            COUNT(bf.id) FILTER (WHERE bf.status = 'due_soon')  as due_soon_count,
            COUNT(bf.id) FILTER (WHERE bf.status = 'available') as completed_count
        FROM biopsy_cases bc
        JOIN patients p ON p.id = bc.patient_id
        LEFT JOIN biopsy_followups bf ON bf.biopsy_case_id = bc.id
        {where_clause}
        GROUP BY bc.id, bc.case_number, bc.status, bc.presentation_date,
                 bc.indication, bc.created_at, p.first_name, p.last_name,
                 p.date_of_birth
        ORDER BY bc.created_at DESC
    """), params).fetchall()

    total_cases    = len(cases)
    overdue_total  = sum(c.overdue_count  or 0 for c in cases)
    due_soon_total = sum(c.due_soon_count or 0 for c in cases)

    log_action(action='VIEW_DASHBOARD',
               hospital_id=session['hospital_id'],
               user_id=session['user_id'])

    return render_template('cases/index.html',
        cases=cases,
        total_cases=total_cases,
        overdue_total=overdue_total,
        due_soon_total=due_soon_total,
        search=search,
        indication=indication,
        status=status
    )
# ── Dashboard ─────────────────────────────────────────────────


# ── New case ──────────────────────────────────────────────────

@cases_bp.route('/new', methods=['GET', 'POST'])
@login_required
def new_case():
    if request.method == 'POST':
        return _handle_new_case(request.form)
    return render_template('cases/new_case.html')


def _handle_new_case(form):
    """
    Process the new case form submission.
    Creates a patient record, a biopsy case, and 4 follow-up slots.
    All in one database transaction — if anything fails, nothing is saved.
    """
    import json

    hospital_id = session['hospital_id']
    user_id     = session['user_id']

    # ── 1. Generate IDs ───────────────────────────────────────
    patient_id    = str(uuid.uuid4())
    case_id       = str(uuid.uuid4())
    case_number   = _generate_case_number(form.get('nephrologist_initials', 'XX'))

    # ── 2. Parse presentation date ────────────────────────────
    presentation_date = form.get('presentation_date') or None
    biopsy_date       = form.get('biopsy_date') or None

    # ── 3. Build JSONB sections from form fields ──────────────
    # Each section maps directly to a CRF section.
    # We pull individual fields from the form and pack them into JSON.

    symptoms = {
        'edema':                 {'present': form.get('s_edema') == 'yes',        'duration': form.get('s_edema_dur')},
        'facial_puffiness':      {'present': form.get('s_facial') == 'yes',       'duration': form.get('s_facial_dur')},
        'ascites':               {'present': form.get('s_ascites') == 'yes',      'duration': form.get('s_ascites_dur')},
        'dyspnoea':              {'present': form.get('s_dyspnoea') == 'yes',     'duration': form.get('s_dyspnoea_dur')},
        'hematuria':             {'present': form.get('s_hematuria') == 'yes',    'duration': form.get('s_hematuria_dur')},
        'cola_urine':            {'present': form.get('s_cola') == 'yes',         'duration': form.get('s_cola_dur')},
        'decreased_urine':       {'present': form.get('s_decreased') == 'yes',   'duration': form.get('s_decreased_dur')},
        'rash':                  {'present': form.get('s_rash') == 'yes',         'duration': form.get('s_rash_dur')},
        'joint_pains':           {'present': form.get('s_joints') == 'yes',       'duration': form.get('s_joints_dur')},
        'fever':                 {'present': form.get('s_fever') == 'yes',        'duration': form.get('s_fever_dur')},
        'oliguria':              {'present': form.get('s_oliguria') == 'yes',     'duration': form.get('s_oliguria_dur')},
        'deranged_creatinine':   {'present': form.get('s_creatinine') == 'yes'},
    }

    comorbidities = {
        'dm': {
            'present':     form.get('c_dm') == 'yes',
            'duration_yrs': form.get('c_dm_duration'),
            'retinopathy': form.get('c_dm_retinopathy') == 'yes',
            'neuropathy':  form.get('c_dm_neuropathy') == 'yes',
        },
        'htn': {
            'present':      form.get('c_htn') == 'yes',
            'duration_yrs': form.get('c_htn_duration'),
            'retinopathy':  form.get('c_htn_retinopathy') == 'yes',
            'num_antihypertensives': form.get('c_htn_drugs'),
        },
    }

    medications = {
        'acei_arb':        form.get('m_acei') == 'yes',
        'nsaids':          form.get('m_nsaids') == 'yes',
        'aminoglycosides': form.get('m_amino') == 'yes',
        'diuretics':       form.get('m_diuretics') == 'yes',
        'alternative':     form.get('m_alternative') == 'yes',
        'other':           form.get('m_other', ''),
    }

    examination = {
        'weight_kg':     form.get('e_weight'),
        'height_cm':     form.get('e_height'),
        'sbp':           form.get('e_sbp'),
        'dbp':           form.get('e_dbp'),
        'bmi':           form.get('e_bmi'),
        'fluid_overload': form.get('e_fluid_overload') == 'yes',
        'other_findings': form.get('e_other', ''),
    }

    labs = {
        'creatinine':    form.get('l_creatinine'),
        'urea':          form.get('l_urea'),
        'proteins':      form.get('l_proteins'),
        'albumin':       form.get('l_albumin'),
        'hb':            form.get('l_hb'),
        'tc':            form.get('l_tc'),
        'pc':            form.get('l_pc'),
        'urine_alb':     form.get('l_urine_alb'),
        'urine_sugar':   form.get('l_urine_sugar'),
        'urine_casts':   form.get('l_urine_casts'),
        'urine_rbc':     form.get('l_urine_rbc'),
        'urine_wbc':     form.get('l_urine_wbc'),
        'upcr':          form.get('l_upcr'),
        'uacr':          form.get('l_uacr'),
        'urine_24hr':    form.get('l_urine_24hr'),
    }

    serology = {
        'hiv':       form.get('ser_hiv'),
        'hbsag':     form.get('ser_hbsag'),
        'hcv':       form.get('ser_hcv'),
        'ana':       form.get('ser_ana'),
        'dsdna':     form.get('ser_dsdna'),
        'pr3_anca':  form.get('ser_pr3'),
        'mpo_anca':  form.get('ser_mpo'),
        'anti_gbm':  form.get('ser_gbm'),
        'c3':        form.get('ser_c3'),
        'c4':        form.get('ser_c4'),
        'hba1c':     form.get('ser_hba1c'),
        'pla2r':     form.get('ser_pla2r'),
    }

    histology = {
        'glomeruli_total':        form.get('h_total'),
        'sclerosed':              form.get('h_sclerosed'),
        'foot_process':           form.get('h_foot_process') == 'yes',
        'segmental_sclerosis':    form.get('h_seg_sclerosis'),
        'crescents_cellular':     form.get('h_cres_cellular'),
        'crescents_fibrocellular':form.get('h_cres_fibrocellular'),
        'crescents_fibrous':      form.get('h_cres_fibrous'),
        'wire_loops':             form.get('h_wire_loops') == 'yes',
        'necrosis':               form.get('h_necrosis') == 'yes',
        'interstitial_fibrosis':  form.get('h_if'),
        'tubular_atrophy':        form.get('h_ta'),
        'acute_tubular_injury':   form.get('h_ati') == 'yes',
    }

    immunofluorescence = {
        'IgA':  form.get('if_iga'),
        'IgM':  form.get('if_igm'),
        'IgG':  form.get('if_igg'),
        'C3':   form.get('if_c3'),
        'C1q':  form.get('if_c1q'),
        'C4d':  form.get('if_c4d'),
        'kappa':form.get('if_kappa'),
        'lambda':form.get('if_lambda'),
        'PLA2R':form.get('if_pla2r'),
    }

    treatment = {
        'acei_arb':          form.get('t_acei') == 'yes',
        'steroids':          form.get('t_steroids') == 'yes',
        'mmf':               form.get('t_mmf') == 'yes',
        'cni':               form.get('t_cni') == 'yes',
        'cyclophosphamide':  form.get('t_cyclo'),
        'rituximab':         form.get('t_rituximab') == 'yes',
        'plex':              form.get('t_plex') == 'yes',
        'dose_duration':     form.get('t_dose_duration', ''),
    }

    try:
        # ── 4. Insert patient ─────────────────────────────────
        db.session.execute(text("""
            INSERT INTO patients
                (id, hospital_id, first_name, last_name, date_of_birth, gender, phone, created_by)
            VALUES
                (:id, :hospital_id, :first_name, :last_name, :dob, :gender, :phone, :created_by)
        """), {
            'id':          patient_id,
            'hospital_id': hospital_id,
            'first_name':  form.get('first_name', '').strip(),
            'last_name':   form.get('last_name', '').strip(),
            'dob':         form.get('date_of_birth'),
            'gender':      form.get('gender'),
            'phone':       form.get('phone', '').strip(),
            'created_by':  user_id,
        })

        # ── 5. Insert biopsy case ─────────────────────────────
        db.session.execute(text("""
            INSERT INTO biopsy_cases (
                id, hospital_id, patient_id, created_by, case_number,
                presentation_date, native_or_allograft, indication,
                symptoms, comorbidities, medications, examination,
                labs, serology, clinical_impression_pre,
                histology, immunofluorescence, electron_microscopy,
                clinician_commentary, treatment, status
            ) VALUES (
                :id, :hospital_id, :patient_id, :created_by, :case_number,
                :presentation_date, :native_or_allograft, :indication,
                :symptoms, :comorbidities, :medications, :examination,
                :labs, :serology, :clinical_impression_pre,
                :histology, :immunofluorescence, :electron_microscopy,
                :clinician_commentary, :treatment, 'draft'
            )
        """), {
            'id':                     case_id,
            'hospital_id':            hospital_id,
            'patient_id':             patient_id,
            'created_by':             user_id,
            'case_number':            case_number,
            'presentation_date':      presentation_date,
            'native_or_allograft':    form.get('native_or_allograft'),
            'indication':             form.get('indication'),
            'symptoms':               json.dumps(symptoms),
            'comorbidities':          json.dumps(comorbidities),
            'medications':            json.dumps(medications),
            'examination':            json.dumps(examination),
            'labs':                   json.dumps(labs),
            'serology':               json.dumps(serology),
            'clinical_impression_pre':form.get('clinical_impression_pre', ''),
            'histology':              json.dumps(histology),
            'immunofluorescence':     json.dumps(immunofluorescence),
            'electron_microscopy':    form.get('electron_microscopy', ''),
            'clinician_commentary':   form.get('clinician_commentary', ''),
            'treatment':              json.dumps(treatment),
        })

        # ── 6. Create follow-up schedule ──────────────────────
        # Automatically generate 4 follow-up slots from biopsy date
        _create_followup_schedule(case_id, hospital_id, biopsy_date)

        db.session.commit()

        log_action(
            action='CREATE_CASE',
            hospital_id=hospital_id,
            user_id=user_id,
            resource_type='biopsy_case',
            resource_id=case_id,
            details={'case_number': case_number}
        )

        flash(f'Case {case_number} created successfully.', 'success')
        return redirect(url_for('cases.view_case', case_id=case_id))

    except Exception as e:
        db.session.rollback()
        flash(f'Error creating case: {str(e)}', 'danger')
        return redirect(url_for('cases.new_case'))


def _generate_case_number(initials):
    """
    Generate a case number like GK01, GK02, GK03.
    Finds the highest existing number for these initials and increments.
    """
    initials = initials.upper().strip()
    result = db.session.execute(text("""
        SELECT case_number FROM biopsy_cases
        WHERE case_number LIKE :pattern
        ORDER BY case_number DESC
        LIMIT 1
    """), {'pattern': f'{initials}%'}).fetchone()

    if result:
        # Extract the number from e.g. 'GK03' → 3 → 4
        try:
            num = int(result.case_number[len(initials):]) + 1
        except ValueError:
            num = 1
    else:
        num = 1

    return f'{initials}{num:02d}'


def _create_followup_schedule(case_id, hospital_id, biopsy_date_str):
    """
    Create 4 follow-up rows with computed due dates.
    Called automatically when a new case is created.
    """
    offsets = {'1m': 30, '3m': 90, '6m': 180, '12m': 365}

    if biopsy_date_str:
        from datetime import datetime
        biopsy_date = datetime.strptime(biopsy_date_str, '%Y-%m-%d').date()
    else:
        biopsy_date = date.today()

    for time_point, days in offsets.items():
        due_date = biopsy_date + timedelta(days=days)
        db.session.execute(text("""
            INSERT INTO biopsy_followups
                (id, biopsy_case_id, hospital_id, time_point, status, due_date)
            VALUES
                (:id, :case_id, :hospital_id, :time_point, 'pending', :due_date)
        """), {
            'id':          str(uuid.uuid4()),
            'case_id':     case_id,
            'hospital_id': hospital_id,
            'time_point':  time_point,
            'due_date':    due_date,
        })


def _refresh_followup_statuses():
    today = date.today()
    soon  = today + timedelta(days=14)

    db.session.execute(text("""
        UPDATE biopsy_followups SET status = 'due_soon'
        WHERE status = 'pending' AND due_date <= :soon AND due_date >= :today
    """), {'soon': soon, 'today': today})

    db.session.execute(text("""
        UPDATE biopsy_followups SET status = 'overdue'
        WHERE status IN ('pending', 'due_soon') AND due_date < :today
    """), {'today': today})

    db.session.commit()


# ── View case ─────────────────────────────────────────────────

@cases_bp.route('/<case_id>')
@login_required
def view_case(case_id):
    case = db.session.execute(text("""
        SELECT bc.*, p.first_name, p.last_name, p.date_of_birth, p.gender, p.phone
        FROM biopsy_cases bc
        JOIN patients p ON p.id = bc.patient_id
        WHERE bc.id = :case_id
    """), {'case_id': case_id}).fetchone()

    if not case:
        flash('Case not found.', 'danger')
        return redirect(url_for('cases.index'))

    followups = db.session.execute(text("""
        SELECT * FROM biopsy_followups
        WHERE biopsy_case_id = :case_id
        ORDER BY CASE time_point
            WHEN '1m' THEN 1 WHEN '3m' THEN 2
            WHEN '6m' THEN 3 WHEN '12m' THEN 4
        END
    """), {'case_id': case_id}).fetchall()

    log_action(action='VIEW_CASE', hospital_id=session['hospital_id'],
               user_id=session['user_id'], resource_type='biopsy_case',
               resource_id=case_id)

    return render_template('cases/view_case.html', case=case, followups=followups)


# ── Follow-up entry ───────────────────────────────────────────

@cases_bp.route('/<case_id>/followup/<time_point>', methods=['GET', 'POST'])
@login_required
def enter_followup(case_id, time_point):
    if request.method == 'POST':
        return _handle_followup(case_id, time_point, request.form)

    followup = db.session.execute(text("""
        SELECT bf.*, bc.case_number, p.first_name, p.last_name
        FROM biopsy_followups bf
        JOIN biopsy_cases bc ON bc.id = bf.biopsy_case_id
        JOIN patients p ON p.id = bc.patient_id
        WHERE bf.biopsy_case_id = :case_id AND bf.time_point = :time_point
    """), {'case_id': case_id, 'time_point': time_point}).fetchone()

    if not followup:
        flash('Follow-up not found.', 'danger')
        return redirect(url_for('cases.view_case', case_id=case_id))

    return render_template('cases/followup_form.html',
                           followup=followup,
                           case_id=case_id,
                           time_point=time_point)


def _handle_followup(case_id, time_point, form):
    import json

    urine_routine = {
        'albumin': form.get('ur_albumin'),
        'sugar':   form.get('ur_sugar'),
        'casts':   form.get('ur_casts'),
        'rbc_hpf': form.get('ur_rbc'),
        'wbc_hpf': form.get('ur_wbc'),
    }

    proteinuria = {
        'upcr':       form.get('p_upcr'),
        'uacr':       form.get('p_uacr'),
        'urine_24hr': form.get('p_24hr'),
    }

    try:
        db.session.execute(text("""
            UPDATE biopsy_followups SET
                status              = 'available',
                entered_at          = NOW(),
                entered_by          = :user_id,
                dialysis_dependent  = :dialysis,
                serum_creatinine    = :creatinine,
                urine_output        = :urine_output,
                serum_proteins      = :proteins,
                urine_routine       = :urine_routine,
                proteinuria         = :proteinuria,
                recovery_status     = :recovery,
                remission_status    = :remission,
                further_therapy     = :therapy,
                clinical_impression = :impression
            WHERE biopsy_case_id = :case_id AND time_point = :time_point
        """), {
            'user_id':       session['user_id'],
            'dialysis':      form.get('dialysis_dependent') == 'yes',
            'creatinine':    form.get('serum_creatinine') or None,
            'urine_output':  form.get('urine_output') or None,
            'proteins':      form.get('serum_proteins') or None,
            'urine_routine': json.dumps(urine_routine),
            'proteinuria':   json.dumps(proteinuria),
            'recovery':      form.get('recovery_status') or None,
            'remission':     form.get('remission_status') or None,
            'therapy':       form.get('further_therapy', ''),
            'impression':    form.get('clinical_impression', ''),
            'case_id':       case_id,
            'time_point':    time_point,
        })

        db.session.commit()

        log_action(
            action='ENTER_FOLLOWUP',
            hospital_id=session['hospital_id'],
            user_id=session['user_id'],
            resource_type='biopsy_followup',
            details={'case_id': case_id, 'time_point': time_point}
        )

        flash(f'{time_point} follow-up saved successfully.', 'success')
        return redirect(url_for('cases.view_case', case_id=case_id))

    except Exception as e:
        db.session.rollback()
        flash(f'Error saving follow-up: {str(e)}', 'danger')
        return redirect(url_for('cases.enter_followup',
                                case_id=case_id, time_point=time_point))



import csv
import io
from flask import Response

@cases_bp.route('/export/csv')
@login_required
def export_csv():
    cases = db.session.execute(text("""
        SELECT
            bc.case_number,
            bc.data_entry_date,
            bc.presentation_date,
            bc.native_or_allograft,
            bc.indication,
            bc.status,
            bc.clinical_impression_pre,
            bc.electron_microscopy,
            bc.clinician_commentary,
            p.first_name,
            p.last_name,
            p.date_of_birth,
            p.gender,
            p.phone,
            bc.symptoms,
            bc.comorbidities,
            bc.medications,
            bc.examination,
            bc.labs,
            bc.serology,
            bc.histology,
            bc.immunofluorescence,
            bc.treatment
        FROM biopsy_cases bc
        JOIN patients p ON p.id = bc.patient_id
        ORDER BY bc.created_at DESC
    """)).fetchall()

    # Build CSV in memory — no temp file needed
    output = io.StringIO()
    writer = csv.writer(output)

    # Header row
    writer.writerow([
        'Case Number', 'Data Entry Date', 'Presentation Date',
        'Native/Allograft', 'Indication', 'Status',
        'First Name', 'Last Name', 'Date of Birth', 'Gender', 'Phone',
        # Examination
        'Weight (kg)', 'Height (cm)', 'SBP', 'DBP', 'BMI',
        # Labs
        'Creatinine', 'Urea', 'Proteins', 'Albumin', 'Hb',
        'UPCR', 'UACR', '24hr Urine Protein',
        'Urine Albumin', 'Urine Sugar', 'Urine Casts',
        # Serology
        'HIV', 'HBsAg', 'HCV', 'ANA', 'dsDNA',
        'PR3-ANCA', 'MPO-ANCA', 'Anti-GBM', 'PLA2R',
        'C3', 'C4', 'HbA1c',
        # Comorbidities
        'DM', 'DM Duration (yrs)', 'HTN', 'HTN Duration (yrs)',
        # Medications
        'ACEi/ARB', 'NSAIDs', 'Aminoglycosides', 'Alternative Meds',
        # Histology
        'Total Glomeruli', 'Sclerosed', 'Foot Process Effacement',
        'Segmental Sclerosis', 'Cellular Crescents',
        'Fibrocellular Crescents', 'Fibrous Crescents',
        'Wire Loops', 'Necrosis', 'Interstitial Fibrosis', 'Tubular Atrophy',
        # IF
        'IF IgA', 'IF IgM', 'IF IgG', 'IF C3', 'IF C1q',
        'IF C4d', 'IF Kappa', 'IF Lambda', 'IF PLA2R',
        # Treatment
        'Steroids', 'MMF', 'CNI', 'Cyclophosphamide', 'Rituximab', 'PLEX',
        # Notes
        'Clinical Impression Pre-Biopsy', 'EM Findings', 'Clinician Commentary',
    ])

    for c in cases:
        # Parse JSONB fields — they come back as dicts from SQLAlchemy
        exam  = c.examination      or {}
        labs  = c.labs             or {}
        ser   = c.serology         or {}
        co    = c.comorbidities    or {}
        meds  = c.medications      or {}
        hist  = c.histology        or {}
        imf   = c.immunofluorescence or {}
        treat = c.treatment        or {}

        dm  = co.get('dm',  {})
        htn = co.get('htn', {})

        writer.writerow([
            c.case_number,
            c.data_entry_date,
            c.presentation_date,
            c.native_or_allograft,
            c.indication,
            c.status,
            c.first_name,
            c.last_name,
            c.date_of_birth,
            c.gender,
            c.phone,
            # Examination
            exam.get('weight_kg'), exam.get('height_cm'),
            exam.get('sbp'), exam.get('dbp'), exam.get('bmi'),
            # Labs
            labs.get('creatinine'), labs.get('urea'),
            labs.get('proteins'),   labs.get('albumin'), labs.get('hb'),
            labs.get('upcr'),       labs.get('uacr'),    labs.get('urine_24hr'),
            labs.get('urine_alb'),  labs.get('urine_sugar'), labs.get('urine_casts'),
            # Serology
            ser.get('hiv'),     ser.get('hbsag'),   ser.get('hcv'),
            ser.get('ana'),     ser.get('dsdna'),
            ser.get('pr3_anca'), ser.get('mpo_anca'), ser.get('anti_gbm'),
            ser.get('pla2r'),   ser.get('c3'),       ser.get('c4'),
            ser.get('hba1c'),
            # Comorbidities
            dm.get('present'),  dm.get('duration_yrs'),
            htn.get('present'), htn.get('duration_yrs'),
            # Medications
            meds.get('acei_arb'), meds.get('nsaids'),
            meds.get('aminoglycosides'), meds.get('alternative'),
            # Histology
            hist.get('glomeruli_total'), hist.get('sclerosed'),
            hist.get('foot_process'),    hist.get('segmental_sclerosis'),
            hist.get('crescents_cellular'), hist.get('crescents_fibrocellular'),
            hist.get('crescents_fibrous'),
            hist.get('wire_loops'), hist.get('necrosis'),
            hist.get('interstitial_fibrosis'), hist.get('tubular_atrophy'),
            # IF
            imf.get('IgA'), imf.get('IgM'), imf.get('IgG'),
            imf.get('C3'),  imf.get('C1q'), imf.get('C4d'),
            imf.get('kappa'), imf.get('lambda'), imf.get('PLA2R'),
            # Treatment
            treat.get('steroids'), treat.get('mmf'), treat.get('cni'),
            treat.get('cyclophosphamide'), treat.get('rituximab'), treat.get('plex'),
            # Notes
            c.clinical_impression_pre,
            c.electron_microscopy,
            c.clinician_commentary,
        ])

    log_action(
        action='EXPORT_CSV',
        hospital_id=session['hospital_id'],
        user_id=session['user_id'],
        details={'case_count': len(cases)}
    )

    # Return as downloadable file
    output.seek(0)
    hospital_name = session.get('hospital_name', 'hospital').replace(' ', '_')
    filename = f"biopsy_cases_{hospital_name}_{date.today()}.csv"

    return Response(
        output.getvalue(),
        mimetype='text/csv',
        headers={'Content-Disposition': f'attachment; filename={filename}'}
    )


@cases_bp.route('/<case_id>/edit', methods=['GET', 'POST'])
@login_required
def edit_case(case_id):
    # Fetch existing case
    case = db.session.execute(text("""
        SELECT bc.*, p.first_name, p.last_name, p.date_of_birth,
               p.gender, p.phone
        FROM biopsy_cases bc
        JOIN patients p ON p.id = bc.patient_id
        WHERE bc.id = :case_id
    """), {'case_id': case_id}).fetchone()

    if not case:
        flash('Case not found.', 'danger')
        return redirect(url_for('cases.index'))

    if request.method == 'POST':
        return _handle_edit_case(case_id, case.patient_id, request.form)

    return render_template('cases/edit_case.html', case=case)


def _handle_edit_case(case_id, patient_id, form):
    import json

    symptoms = {
        'edema':               {'present': form.get('s_edema') == 'yes',      'duration': form.get('s_edema_dur')},
        'facial_puffiness':    {'present': form.get('s_facial') == 'yes',     'duration': form.get('s_facial_dur')},
        'ascites':             {'present': form.get('s_ascites') == 'yes',    'duration': form.get('s_ascites_dur')},
        'dyspnoea':            {'present': form.get('s_dyspnoea') == 'yes',   'duration': form.get('s_dyspnoea_dur')},
        'hematuria':           {'present': form.get('s_hematuria') == 'yes',  'duration': form.get('s_hematuria_dur')},
        'cola_urine':          {'present': form.get('s_cola') == 'yes',       'duration': form.get('s_cola_dur')},
        'decreased_urine':     {'present': form.get('s_decreased') == 'yes', 'duration': form.get('s_decreased_dur')},
        'rash':                {'present': form.get('s_rash') == 'yes',       'duration': form.get('s_rash_dur')},
        'joint_pains':         {'present': form.get('s_joints') == 'yes',     'duration': form.get('s_joints_dur')},
        'fever':               {'present': form.get('s_fever') == 'yes',      'duration': form.get('s_fever_dur')},
        'oliguria':            {'present': form.get('s_oliguria') == 'yes',   'duration': form.get('s_oliguria_dur')},
    }

    comorbidities = {
        'dm':  {'present': form.get('c_dm') == 'yes',  'duration_yrs': form.get('c_dm_duration'),
                'retinopathy': form.get('c_dm_retinopathy') == 'yes',
                'neuropathy':  form.get('c_dm_neuropathy') == 'yes'},
        'htn': {'present': form.get('c_htn') == 'yes', 'duration_yrs': form.get('c_htn_duration'),
                'retinopathy': form.get('c_htn_retinopathy') == 'yes',
                'num_antihypertensives': form.get('c_htn_drugs')},
    }

    medications = {
        'acei_arb': form.get('m_acei') == 'yes', 'nsaids': form.get('m_nsaids') == 'yes',
        'aminoglycosides': form.get('m_amino') == 'yes', 'diuretics': form.get('m_diuretics') == 'yes',
        'alternative': form.get('m_alternative') == 'yes', 'other': form.get('m_other', ''),
    }

    examination = {
        'weight_kg': form.get('e_weight'), 'height_cm': form.get('e_height'),
        'sbp': form.get('e_sbp'), 'dbp': form.get('e_dbp'), 'bmi': form.get('e_bmi'),
        'fluid_overload': form.get('e_fluid_overload') == 'yes',
        'other_findings': form.get('e_other', ''),
    }

    labs = {
        'creatinine': form.get('l_creatinine'), 'urea': form.get('l_urea'),
        'proteins': form.get('l_proteins'),     'albumin': form.get('l_albumin'),
        'hb': form.get('l_hb'),                 'tc': form.get('l_tc'),
        'pc': form.get('l_pc'),                 'upcr': form.get('l_upcr'),
        'uacr': form.get('l_uacr'),             'urine_24hr': form.get('l_urine_24hr'),
        'urine_alb': form.get('l_urine_alb'),   'urine_sugar': form.get('l_urine_sugar'),
        'urine_casts': form.get('l_urine_casts'),
        'urine_rbc': form.get('l_urine_rbc'),   'urine_wbc': form.get('l_urine_wbc'),
    }

    serology = {
        'hiv': form.get('ser_hiv'),         'hbsag': form.get('ser_hbsag'),
        'hcv': form.get('ser_hcv'),         'ana': form.get('ser_ana'),
        'dsdna': form.get('ser_dsdna'),     'pr3_anca': form.get('ser_pr3'),
        'mpo_anca': form.get('ser_mpo'),    'anti_gbm': form.get('ser_gbm'),
        'c3': form.get('ser_c3'),           'c4': form.get('ser_c4'),
        'hba1c': form.get('ser_hba1c'),     'pla2r': form.get('ser_pla2r'),
    }

    histology = {
        'glomeruli_total': form.get('h_total'),       'sclerosed': form.get('h_sclerosed'),
        'foot_process': form.get('h_foot_process') == 'yes',
        'segmental_sclerosis': form.get('h_seg_sclerosis'),
        'crescents_cellular': form.get('h_cres_cellular'),
        'crescents_fibrocellular': form.get('h_cres_fibrocellular'),
        'crescents_fibrous': form.get('h_cres_fibrous'),
        'wire_loops': form.get('h_wire_loops') == 'yes',
        'necrosis': form.get('h_necrosis') == 'yes',
        'interstitial_fibrosis': form.get('h_if'),
        'tubular_atrophy': form.get('h_ta'),
        'acute_tubular_injury': form.get('h_ati') == 'yes',
    }

    immunofluorescence = {
        'IgA': form.get('if_iga'),   'IgM': form.get('if_igm'),
        'IgG': form.get('if_igg'),   'C3': form.get('if_c3'),
        'C1q': form.get('if_c1q'),   'C4d': form.get('if_c4d'),
        'kappa': form.get('if_kappa'), 'lambda': form.get('if_lambda'),
        'PLA2R': form.get('if_pla2r'),
    }

    treatment = {
        'acei_arb': form.get('t_acei') == 'yes',     'steroids': form.get('t_steroids') == 'yes',
        'mmf': form.get('t_mmf') == 'yes',            'cni': form.get('t_cni') == 'yes',
        'cyclophosphamide': form.get('t_cyclo'),       'rituximab': form.get('t_rituximab') == 'yes',
        'plex': form.get('t_plex') == 'yes',           'dose_duration': form.get('t_dose_duration', ''),
    }

    try:
        # Update patient demographics
        db.session.execute(text("""
            UPDATE patients SET
                first_name    = :first_name,
                last_name     = :last_name,
                date_of_birth = :dob,
                gender        = :gender,
                phone         = :phone
            WHERE id = :patient_id
        """), {
            'first_name':  form.get('first_name', '').strip(),
            'last_name':   form.get('last_name', '').strip(),
            'dob':         form.get('date_of_birth'),
            'gender':      form.get('gender'),
            'phone':       form.get('phone', '').strip(),
            'patient_id':  patient_id,
        })

        # Update biopsy case
        db.session.execute(text("""
            UPDATE biopsy_cases SET
                presentation_date       = :presentation_date,
                native_or_allograft     = :native_or_allograft,
                indication              = :indication,
                symptoms                = :symptoms,
                comorbidities           = :comorbidities,
                medications             = :medications,
                examination             = :examination,
                labs                    = :labs,
                serology                = :serology,
                clinical_impression_pre = :clinical_impression_pre,
                histology               = :histology,
                immunofluorescence      = :immunofluorescence,
                electron_microscopy     = :electron_microscopy,
                clinician_commentary    = :clinician_commentary,
                treatment               = :treatment
            WHERE id = :case_id
        """), {
            'presentation_date':        form.get('presentation_date') or None,
            'native_or_allograft':      form.get('native_or_allograft'),
            'indication':               form.get('indication'),
            'symptoms':                 json.dumps(symptoms),
            'comorbidities':            json.dumps(comorbidities),
            'medications':              json.dumps(medications),
            'examination':              json.dumps(examination),
            'labs':                     json.dumps(labs),
            'serology':                 json.dumps(serology),
            'clinical_impression_pre':  form.get('clinical_impression_pre', ''),
            'histology':                json.dumps(histology),
            'immunofluorescence':       json.dumps(immunofluorescence),
            'electron_microscopy':      form.get('electron_microscopy', ''),
            'clinician_commentary':     form.get('clinician_commentary', ''),
            'treatment':                json.dumps(treatment),
            'case_id':                  case_id,
        })

        db.session.commit()

        log_action(
            action='EDIT_CASE',
            hospital_id=session['hospital_id'],
            user_id=session['user_id'],
            resource_type='biopsy_case',
            resource_id=case_id
        )

        flash('Case updated successfully.', 'success')
        return redirect(url_for('cases.view_case', case_id=case_id))

    except Exception as e:
        db.session.rollback()
        flash(f'Error updating case: {str(e)}', 'danger')
        return redirect(url_for('cases.edit_case', case_id=case_id))