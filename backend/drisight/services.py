"""Business logic. Each function takes an open connection `c` and the logged-in user `u`.

Data belongs to a clinic: every query is filtered by the user's clinic_id, so members of one
clinic share patients and never see another clinic's records.
Roles: health_worker (screens patients), doctor (also reviews results), admin (also manages
the clinic and its members).
"""
import hmac
import json
from datetime import date, timedelta
from urllib.parse import quote

from . import analysis, auth, clinical, config, model
from .db import days_from_now, new_join_code, today, utcnow


class ServiceError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def _404(what='Record'):
    return ServiceError(404, f'{what} not found.')


def _need_review_rights(u):
    if u.get('role') not in ('doctor', 'admin'):
        raise ServiceError(403, 'Only doctors and clinic admins can do this.')


def _need_admin(u):
    if u.get('role') != 'admin':
        raise ServiceError(403, 'Only the clinic admin can do this.')


ROLE_NAMES = {'health_worker': 'Health worker', 'doctor': 'Doctor', 'admin': 'Clinic admin'}


# ================================================================ accounts
def register(c, body):
    username = body.username.strip().lower()
    if not username.replace('_', '').replace('.', '').replace('-', '').isalnum():
        raise ServiceError(400, 'Username can use letters, numbers, dot, dash and underscore only.')
    if not 3 <= len(username) <= 30:
        raise ServiceError(400, 'Username must be 3 to 30 characters.')
    if c.one('SELECT id FROM users WHERE username = ?', (username,)):
        raise ServiceError(409, 'That username is already taken.')
    if body.mode == 'join':
        code = body.join_code.strip().upper()
        clinic = c.one('SELECT id, name FROM clinics WHERE join_code = ?', (code,)) if code else None
        if clinic is None:
            raise ServiceError(400, 'That clinic code was not found. Ask your clinic admin for the 6-character code.')
        clinic_id, role = clinic['id'], 'health_worker'
        facility = body.facility.strip() or clinic['name']
    else:
        if config.INVITE_CODE and not hmac.compare_digest(body.invite.strip(), config.INVITE_CODE):
            raise ServiceError(403, 'A valid invite code is needed to create a new clinic.')
        name = body.clinic_name.strip() or body.facility.strip() or f"{body.full_name.strip() or username}'s clinic"
        clinic_id = c.insert('INSERT INTO clinics (name, join_code, created_at) VALUES (?,?,?)',
                             (name, new_join_code(c), utcnow()))
        role, facility = 'admin', body.facility.strip() or name
    uid = c.insert('INSERT INTO users (username, password_hash, full_name, facility, clinic_id, role, active, '
                   'created_at) VALUES (?,?,?,?,?,?,1,?)',
                   (username, auth.hash_pw(body.password), body.full_name.strip(), facility, clinic_id, role, utcnow()))
    return auth.create_session(c, uid)


def login(c, body, ip=''):
    username = body.username.strip().lower()
    key = f'{ip}|{username}'
    if auth.login_limiter.blocked(key):
        raise ServiceError(429, 'Too many failed attempts. Please wait 10 minutes and try again.')
    row = c.one('SELECT id, password_hash, active FROM users WHERE username = ?', (username,))
    if row is None or not auth.check_pw(body.password, row['password_hash']):
        auth.login_limiter.fail(key)
        raise ServiceError(401, 'Wrong username or password.')
    if row.get('active') == 0:
        raise ServiceError(403, 'This account has been removed from its clinic. Contact your clinic admin.')
    auth.login_limiter.reset(key)
    return auth.create_session(c, row['id'])


def update_profile(c, u, body):
    c.exec('UPDATE users SET full_name = ?, facility = ? WHERE id = ?',
           (body.full_name.strip(), body.facility.strip(), u['id']))
    return c.one('SELECT id, username, full_name, facility, created_at, role FROM users WHERE id = ?', (u['id'],))


def change_password(c, u, body, keep_token=None):
    row = c.one('SELECT password_hash FROM users WHERE id = ?', (u['id'],))
    if not auth.check_pw(body.old, row['password_hash']):
        raise ServiceError(400, 'Current password is wrong.')
    c.exec('UPDATE users SET password_hash = ? WHERE id = ?', (auth.hash_pw(body.new), u['id']))
    if keep_token:
        c.exec('DELETE FROM sessions WHERE user_id = ? AND token_hash <> ?', (u['id'], auth._token_hash(keep_token)))


def delete_account(c, u, password):
    row = c.one('SELECT password_hash FROM users WHERE id = ?', (u['id'],))
    if not auth.check_pw(password, row['password_hash']):
        raise ServiceError(400, 'Password is wrong.')
    others = c.value('SELECT COUNT(*) AS n FROM users WHERE clinic_id = ? AND id <> ? AND COALESCE(active, 1) = 1',
                     (u['clinic_id'], u['id'])) or 0
    if others:
        if u['role'] == 'admin' and not c.value("SELECT COUNT(*) AS n FROM users WHERE clinic_id = ? AND id <> ? "
                                                "AND role = 'admin' AND COALESCE(active, 1) = 1", (u['clinic_id'], u['id'])):
            raise ServiceError(400, 'Make another member a clinic admin before deleting your account.')
        # keep the clinic's records: hand them to another member
        heir = c.value('SELECT id FROM users WHERE clinic_id = ? AND id <> ? AND COALESCE(active, 1) = 1 ORDER BY id',
                       (u['clinic_id'], u['id']))
        for t in ('patients', 'screenings', 'referrals'):
            c.exec(f'UPDATE {t} SET user_id = ? WHERE user_id = ?', (heir, u['id']))
        c.exec('UPDATE reminders SET user_id = NULL WHERE user_id = ?', (u['id'],))
    else:
        for t in ('reminders', 'referrals', 'screenings', 'patients'):
            c.exec(f'DELETE FROM {t} WHERE clinic_id = ?', (u['clinic_id'],))
    c.exec('DELETE FROM sessions WHERE user_id = ?', (u['id'],))
    c.exec('DELETE FROM users WHERE id = ?', (u['id'],))
    if not others:
        c.exec('DELETE FROM clinics WHERE id = ?', (u['clinic_id'],))


# ================================================================ clinic & members
def get_clinic(c, u):
    cl = c.one('SELECT id, name, join_code, created_at FROM clinics WHERE id = ?', (u['clinic_id'],))
    if u['role'] != 'admin':
        cl.pop('join_code', None)
    members = c.all('SELECT id, username, full_name, role, created_at, COALESCE(active, 1) AS active FROM users '
                    'WHERE clinic_id = ? ORDER BY active DESC, role, full_name', (u['clinic_id'],))
    for m in members:
        m['role_name'] = ROLE_NAMES.get(m['role'], m['role'])
        m['screenings'] = c.value('SELECT COUNT(*) AS n FROM screenings WHERE user_id = ?', (m['id'],)) or 0
        m['reviews'] = c.value('SELECT COUNT(*) AS n FROM screenings WHERE clinic_id = ? AND reviewed_by IN (?, ?)',
                               (u['clinic_id'], m['full_name'] or '', m['username'])) or 0
    cl['members'] = members
    return cl


def update_clinic(c, u, body):
    _need_admin(u)
    c.exec('UPDATE clinics SET name = ? WHERE id = ?', (body.name.strip(), u['clinic_id']))
    return get_clinic(c, u)


def regenerate_code(c, u):
    _need_admin(u)
    c.exec('UPDATE clinics SET join_code = ? WHERE id = ?', (new_join_code(c), u['clinic_id']))
    return get_clinic(c, u)


def _member(c, u, mid):
    m = c.one('SELECT id, role FROM users WHERE id = ? AND clinic_id = ?', (mid, u['clinic_id']))
    if m is None:
        raise _404('Member')
    return m


def set_member_role(c, u, mid, body):
    _need_admin(u)
    m = _member(c, u, mid)
    if m['role'] == 'admin' and body.role != 'admin':
        admins = c.value("SELECT COUNT(*) AS n FROM users WHERE clinic_id = ? AND role = 'admin' AND COALESCE(active,1)=1",
                         (u['clinic_id'],))
        if admins <= 1:
            raise ServiceError(400, 'A clinic needs at least one admin.')
    c.exec('UPDATE users SET role = ? WHERE id = ?', (body.role, mid))
    return get_clinic(c, u)


def remove_member(c, u, mid):
    _need_admin(u)
    if mid == u['id']:
        raise ServiceError(400, 'You cannot remove yourself. Use "Delete account" instead.')
    _member(c, u, mid)
    c.exec('UPDATE users SET active = 0 WHERE id = ?', (mid,))
    c.exec('DELETE FROM sessions WHERE user_id = ?', (mid,))
    return get_clinic(c, u)


# ================================================================ patients
PATIENT_FIELDS = ('name', 'dob', 'gender', 'phone', 'address', 'district', 'diabetes_type', 'diabetes_years',
                  'hba1c', 'on_insulin', 'hypertension', 'prev_dr', 'notes')

PATIENT_LIST_SQL = '''
SELECT p.id, p.code, p.name, p.dob, p.age, p.gender, p.phone, p.address, p.district, p.diabetes_years, p.hba1c,
       p.created_at, p.updated_at,
       (SELECT COUNT(*) FROM screenings s WHERE s.patient_id = p.id) AS n_screenings,
       (SELECT COALESCE(s.review_grade, s.grade) FROM screenings s WHERE s.patient_id = p.id
           ORDER BY s.created_at DESC, s.id DESC LIMIT 1) AS last_grade,
       (SELECT MAX(s.created_at) FROM screenings s WHERE s.patient_id = p.id) AS last_screened,
       (SELECT MIN(s.next_due) FROM screenings s WHERE s.patient_id = p.id AND s.id IN
           (SELECT MAX(s3.id) FROM screenings s3 WHERE s3.patient_id = p.id GROUP BY s3.eye)) AS next_due,
       (SELECT COUNT(*) FROM referrals r WHERE r.patient_id = p.id
           AND r.status IN ('pending', 'referred')) AS open_referrals
FROM patients p WHERE p.clinic_id = ?'''


def age_from_dob(dob, fallback=None):
    try:
        d = date.fromisoformat(dob)
    except (TypeError, ValueError):
        return fallback
    t = today()
    return t.year - d.year - ((t.month, t.day) < (d.month, d.day))


def _check_dob(dob):
    try:
        d = date.fromisoformat(dob)
    except (TypeError, ValueError):
        raise ServiceError(400, 'Date of birth is not a valid date.')
    if d > today():
        raise ServiceError(400, 'Date of birth cannot be in the future.')
    if today().year - d.year > 120:
        raise ServiceError(400, 'Please check the date of birth.')


def _next_code(c, cid):
    n = c.value('SELECT COUNT(*) AS n FROM patients WHERE clinic_id = ?', (cid,)) or 0
    while True:
        n += 1
        code = f'P{n:04d}'
        if not c.one('SELECT id FROM patients WHERE clinic_id = ? AND code = ?', (cid, code)):
            return code


def list_patients(c, u, q='', due_only=False):
    sql, params = PATIENT_LIST_SQL, [u['clinic_id']]
    q = (q or '').strip().lower()
    if q:
        like = f'%{q}%'
        sql += (" AND (LOWER(p.name) LIKE ? OR LOWER(p.code) LIKE ? OR LOWER(COALESCE(p.address, '')) LIKE ?"
                " OR COALESCE(p.phone, '') LIKE ?)")
        params += [like, like, like, like]
    rows = c.all(sql + ' ORDER BY p.updated_at DESC LIMIT 1000', params)
    for r in rows:
        r['age'] = age_from_dob(r.get('dob'), r.get('age'))
        r['last_severity'] = clinical.LABELS[r['last_grade']] if r['last_grade'] is not None else None
        r['overdue'] = bool(r['next_due'] and r['next_due'] <= today().isoformat())
    if due_only:
        rows = [r for r in rows if r['overdue'] or r['n_screenings'] == 0]
    return rows


def _clean(v):
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, str):
        return v.strip()
    return v


def create_patient(c, u, body):
    _check_dob(body.dob)
    code = body.code.strip().upper() or _next_code(c, u['clinic_id'])
    if c.one('SELECT id FROM patients WHERE clinic_id = ? AND code = ?', (u['clinic_id'], code)):
        raise ServiceError(409, f'A patient with ID {code} already exists.')
    d = body.model_dump()
    now = utcnow()
    pid = c.insert(
        f'INSERT INTO patients (user_id, clinic_id, code, age, {", ".join(PATIENT_FIELDS)}, created_at, updated_at) '
        f'VALUES (?, ?, ?, ?, {", ".join("?" * len(PATIENT_FIELDS))}, ?, ?)',
        [u['id'], u['clinic_id'], code, age_from_dob(body.dob)] + [_clean(d[f]) for f in PATIENT_FIELDS] + [now, now])
    return get_patient(c, u, pid)


def _patient_row(c, u, pid):
    p = c.one('SELECT * FROM patients WHERE id = ? AND clinic_id = ?', (pid, u['clinic_id']))
    if p is None:
        raise _404('Patient')
    p['age'] = age_from_dob(p.get('dob'), p.get('age'))
    p['gender'] = p.get('gender') or p.get('sex')
    p['address'] = p.get('address') or p.get('village')
    return p


def _latest_bp(c, pid):
    return c.one('SELECT bp_sys AS sys, bp_dia AS dia, created_at FROM screenings WHERE patient_id = ? '
                 'AND bp_sys IS NOT NULL ORDER BY created_at DESC, id DESC LIMIT 1', (pid,))


def patient_risk(c, u, pid, patient=None, current_grade=None):
    p = patient or _patient_row(c, u, pid)
    if current_grade is None:
        current_grade = c.value('SELECT MAX(COALESCE(review_grade, grade)) AS g FROM screenings s WHERE s.patient_id = ? '
                                'AND s.id IN (SELECT MAX(id) FROM screenings WHERE patient_id = ? GROUP BY eye)', (pid, pid))
    return clinical.risk_score(p, current_grade, _latest_bp(c, pid))


def get_patient(c, u, pid):
    p = _patient_row(c, u, pid)
    p['on_insulin'] = bool(p['on_insulin'])
    p['hypertension'] = bool(p['hypertension'])
    p['screenings'] = [_public_screening(s) for s in c.all(
        f'SELECT {SCREENING_COLS} FROM screenings WHERE patient_id = ? AND clinic_id = ? ORDER BY created_at, id',
        (pid, u['clinic_id']))]
    p['referrals'] = c.all('SELECT * FROM referrals WHERE patient_id = ? AND clinic_id = ? ORDER BY id DESC',
                           (pid, u['clinic_id']))
    p['vitals'] = [{'date': s['created_at'][:10], 'hba1c': s['hba1c'], 'rbs': s['rbs'], 'bp_sys': s['bp_sys'],
                    'bp_dia': s['bp_dia']} for s in p['screenings']
                   if any(s[k] is not None for k in ('hba1c', 'rbs', 'bp_sys'))]
    p['risk'] = patient_risk(c, u, pid, p)
    p['last_reminder'] = c.one('SELECT channel, kind, created_at FROM reminders WHERE patient_id = ? '
                               'ORDER BY id DESC LIMIT 1', (pid,))
    return p


def update_patient(c, u, pid, body):
    _patient_row(c, u, pid)
    d = {k: _clean(v) for k, v in body.model_dump(exclude_unset=True).items() if k in PATIENT_FIELDS}
    if 'dob' in d:
        _check_dob(d['dob'])
        d['age'] = age_from_dob(d['dob'])
    if d:
        sets = ', '.join(f'{k} = ?' for k in d)
        c.exec(f'UPDATE patients SET {sets}, updated_at = ? WHERE id = ? AND clinic_id = ?',
               list(d.values()) + [utcnow(), pid, u['clinic_id']])
    return get_patient(c, u, pid)


def delete_patient(c, u, pid):
    _need_review_rights(u)
    _patient_row(c, u, pid)
    for t in ('reminders', 'referrals', 'screenings'):
        c.exec(f'DELETE FROM {t} WHERE patient_id = ? AND clinic_id = ?', (pid, u['clinic_id']))
    c.exec('DELETE FROM patients WHERE id = ? AND clinic_id = ?', (pid, u['clinic_id']))


# ================================================================ screenings
SCREENING_COLS = ('id, patient_id, user_id, created_at, eye, grade, severity, confidence, probs, referable_prob, '
                  'uncertain, advice, next_due, quality, symptoms, notes, hba1c, rbs, bp_sys, bp_dia, heat_kind, '
                  'review_status, review_grade, review_note, reviewed_by, reviewed_at')
EYES = ('left', 'right', 'unspecified')


def _public_screening(s):
    s = dict(s)
    s['probs'] = json.loads(s['probs']) if s.get('probs') else None
    s['quality'] = json.loads(s['quality']) if s.get('quality') else None
    if 'analysis' in s:
        s['analysis'] = json.loads(s['analysis']) if s.get('analysis') else None
    s['uncertain'] = bool(s.get('uncertain'))
    s['refer'] = (s['grade'] or 0) >= 2
    s['final_grade'] = s['review_grade'] if s.get('review_grade') is not None else s['grade']
    s['final_severity'] = clinical.LABELS[s['final_grade']] if s['final_grade'] is not None else None
    s['image_url'] = f"/api/screenings/{s['id']}/image/original"
    s['heatmap_url'] = f"/api/screenings/{s['id']}/image/heatmap"
    s['annotated_url'] = f"/api/screenings/{s['id']}/image/annotated"
    s['report_url'] = f"/api/screenings/{s['id']}/report.pdf"
    return s


def _num(v, lo, hi, name, cast=float):
    if v in (None, ''):
        return None
    try:
        x = cast(v)
    except (TypeError, ValueError):
        raise ServiceError(400, f'{name} must be a number.')
    if not lo <= x <= hi:
        raise ServiceError(400, f'{name} must be between {lo} and {hi}.')
    return x


def create_screening(c, u, patient_id, eye, image_bytes, symptoms='', notes='', vitals=None):
    patient = _patient_row(c, u, patient_id)
    eye = (eye or 'unspecified').lower()
    if eye not in EYES:
        raise ServiceError(400, 'Eye must be left, right or unspecified.')
    vitals = vitals or {}
    hba1c = _num(vitals.get('hba1c'), 3, 20, 'HbA1c')
    rbs = _num(vitals.get('rbs'), 20, 800, 'Blood sugar')
    bp_sys = _num(vitals.get('bp_sys'), 60, 260, 'Systolic blood pressure', int)
    bp_dia = _num(vitals.get('bp_dia'), 30, 160, 'Diastolic blood pressure', int)
    if not image_bytes:
        raise ServiceError(400, 'Please choose or capture a retinal image.')
    if len(image_bytes) > config.MAX_UPLOAD_MB * 1024 * 1024:
        raise ServiceError(413, f'Image is larger than {config.MAX_UPLOAD_MB:g} MB.')
    try:
        out = model.analyze(image_bytes)
    except ValueError as e:
        raise ServiceError(400, str(e))
    if 'probs' not in out:
        q = out['quality']
        err = ServiceError(422, 'Poor image quality: ' + ', '.join(q['issues']) + '. Please capture another image.')
        err.quality = q
        raise err

    r = clinical.interpret(out['probs'])
    now = utcnow()
    if hba1c is not None:       # keep the patient's latest HbA1c up to date
        c.exec('UPDATE patients SET hba1c = ? WHERE id = ?', (hba1c, patient_id))
        patient['hba1c'] = hba1c
    risk = clinical.risk_score(patient, r['grade'], {'sys': bp_sys, 'dia': bp_dia} if bp_sys else _latest_bp(c, patient_id))
    an, annotated = analysis.run(out['bgr'], out['probs'], out['cam'], risk['level'])
    if an['comparison']['level'] == 'mixed':
        r['uncertain'] = True
        r['uncertain_reasons'].append('The analysis methods disagree.')
    if an.get('stability') and not an['stability']['stable']:
        r['uncertain_reasons'].append('The AI result changed when the photo was slightly altered.')
        r['uncertain'] = True

    previous = c.one(f'SELECT {SCREENING_COLS} FROM screenings WHERE patient_id = ? AND clinic_id = ? '
                     'AND eye = ? ORDER BY created_at DESC, id DESC LIMIT 1', (patient_id, u['clinic_id'], eye))
    next_due = days_from_now(r['rescreen_days'])
    sid = c.insert(
        'INSERT INTO screenings (user_id, clinic_id, patient_id, created_at, eye, grade, severity, confidence, probs, '
        'referable_prob, uncertain, advice, next_due, quality, symptoms, notes, hba1c, rbs, bp_sys, bp_dia, analysis, '
        "orig_img, heat_img, annot_img, heat_kind, review_status) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'alpha','pending')",
        (u['id'], u['clinic_id'], patient_id, now, eye, r['grade'], r['severity'], r['confidence'],
         json.dumps(out['probs']), r['referable_prob'], int(r['uncertain']), r['advice'], next_due,
         json.dumps(out['quality']), (symptoms or '').strip()[:500], (notes or '').strip()[:1000],
         hba1c, rbs, bp_sys, bp_dia, json.dumps(an), out['orig_img'], out['heat_img'], annotated))
    c.exec('UPDATE patients SET updated_at = ? WHERE id = ?', (now, patient_id))

    referral = None
    if r['refer']:
        referral = _open_or_escalate(c, u, patient_id, sid, r['grade'], now)

    if previous is None:
        change, change_type = (f'First screening recorded for the {eye} eye.' if eye != 'unspecified'
                               else 'First screening recorded for this patient.'), 'first'
    else:
        diff = r['grade'] - previous['grade']
        when = previous['created_at'][:10]
        if diff > 0:
            change, change_type = (f"Worsened since {when}: {previous['severity']} → {r['severity']}. "
                                   'Consider earlier follow-up.'), 'worse'
        elif diff < 0:
            change, change_type = f"Improved since {when}: {previous['severity']} → {r['severity']}.", 'better'
        else:
            change, change_type = f"No change since {when} ({r['severity']}).", 'same'

    s = get_screening(c, u, sid)
    s.update(change=change, change_type=change_type, referral=referral or s.get('referral'))
    return s


def _open_or_escalate(c, u, patient_id, sid, grade, now):
    open_ref = c.one("SELECT id, urgency, due_date FROM referrals WHERE patient_id = ? AND clinic_id = ? "
                     "AND status IN ('pending', 'referred') ORDER BY id DESC LIMIT 1", (patient_id, u['clinic_id']))
    due = days_from_now(clinical.REFERRAL_DAYS[grade])
    if open_ref:   # one open referral per patient; escalate it if needed
        rank = ['routine', 'urgent', 'immediate']
        urg = max(open_ref['urgency'] or 'routine', clinical.URGENCY[grade], key=rank.index)
        c.exec('UPDATE referrals SET screening_id = ?, urgency = ?, due_date = ?, updated_at = ? WHERE id = ?',
               (sid, urg, min(open_ref['due_date'] or due, due), now, open_ref['id']))
        rid = open_ref['id']
    else:
        rid = c.insert('INSERT INTO referrals (user_id, clinic_id, patient_id, screening_id, status, urgency, due_date, '
                       'created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)',
                       (u['id'], u['clinic_id'], patient_id, sid, 'pending', clinical.URGENCY[grade], due, now, now))
    return c.one('SELECT * FROM referrals WHERE id = ?', (rid,))


def list_screenings(c, u, q='', grade='', review='', limit=300):
    sql = (f'SELECT s.{SCREENING_COLS.replace(", ", ", s.")}, p.code AS patient_code, p.name AS patient_name, '
           'us.full_name AS screened_by_name, us.username AS screened_by_user '
           'FROM screenings s JOIN patients p ON p.id = s.patient_id LEFT JOIN users us ON us.id = s.user_id '
           'WHERE s.clinic_id = ?')
    params = [u['clinic_id']]
    q = (q or '').strip().lower()
    if q:
        sql += ' AND (LOWER(p.name) LIKE ? OR LOWER(p.code) LIKE ?)'
        params += [f'%{q}%', f'%{q}%']
    if grade == 'referable':
        sql += ' AND s.grade >= 2'
    elif grade == 'uncertain':
        sql += ' AND s.uncertain = 1'
    elif str(grade).isdigit():
        sql += ' AND s.grade = ?'
        params.append(int(grade))
    if review in ('pending', 'agree', 'disagree'):
        sql += ' AND s.review_status = ?'
        params.append(review)
    sql += ' ORDER BY s.created_at DESC, s.id DESC LIMIT ?'
    params.append(max(1, min(int(limit), 1000)))
    return [_public_screening(r) for r in c.all(sql, params)]


def review_queue(c, u):
    _need_review_rights(u)
    rows = list_screenings(c, u, review='pending', limit=500)
    for r in rows:
        r['priority'] = 3 if r['grade'] >= 3 else 2 if r['grade'] == 2 else 1 if r['uncertain'] else 0
    rows.sort(key=lambda r: (-r['priority'], r['created_at']))
    return rows


def get_screening(c, u, sid):
    s = c.one(f'SELECT {SCREENING_COLS}, analysis FROM screenings WHERE id = ? AND clinic_id = ?', (sid, u['clinic_id']))
    if s is None:
        raise _404('Screening')
    s = _public_screening(s)
    p = c.one('SELECT id, code, name, dob, age, gender, diabetes_years, hba1c FROM patients WHERE id = ?',
              (s['patient_id'],))
    p['age'] = age_from_dob(p.get('dob'), p.get('age'))
    s['patient'] = p
    s['screened_by'] = c.value('SELECT COALESCE(full_name, username) AS n FROM users WHERE id = ?', (s['user_id'],))
    s['referral'] = c.one('SELECT * FROM referrals WHERE screening_id = ? ORDER BY id DESC LIMIT 1', (sid,))
    s['uncertain_reasons'] = clinical.interpret(s['probs'])['uncertain_reasons'] if s['probs'] else []
    if s.get('analysis'):
        if s['analysis']['comparison']['level'] == 'mixed':
            s['uncertain_reasons'].append('The analysis methods disagree.')
        if s['analysis'].get('stability') and not s['analysis']['stability']['stable']:
            s['uncertain_reasons'].append('The AI result changed when the photo was slightly altered.')
    s['evidence'] = clinical.evidence_for(s['final_grade'])
    s['references'] = clinical.REFERENCES
    s['has_annotated'] = bool(c.value('SELECT CASE WHEN annot_img IS NULL THEN 0 ELSE 1 END AS x FROM screenings '
                                      'WHERE id = ?', (sid,)))
    s['can_review'] = u.get('role') in ('doctor', 'admin')
    return s


def get_image(c, u, sid, kind):
    col = {'original': 'orig_img', 'heatmap': 'heat_img', 'annotated': 'annot_img'}.get(kind)
    if col is None:
        raise _404('Image')
    row = c.one(f'SELECT {col} AS img FROM screenings WHERE id = ? AND clinic_id = ?', (sid, u['clinic_id']))
    if row is None or row['img'] is None:
        raise _404('Image')
    data = row['img']
    return data, ('image/png' if data[:4] == b'\x89PNG' else 'image/jpeg')


def review_screening(c, u, sid, body, reviewer_default):
    _need_review_rights(u)
    get_screening(c, u, sid)
    grade = body.grade if body.status == 'disagree' else None
    if body.status == 'disagree' and grade is None:
        raise ServiceError(400, 'Choose the grade the clinician assigned.')
    final = grade if grade is not None else c.value('SELECT grade FROM screenings WHERE id = ?', (sid,))
    c.exec('UPDATE screenings SET review_status = ?, review_grade = ?, review_note = ?, reviewed_by = ?, '
           'reviewed_at = ?, next_due = ? WHERE id = ? AND clinic_id = ?',
           (body.status, grade, body.note.strip(), body.reviewer.strip() or reviewer_default, utcnow(),
            days_from_now(clinical.RESCREEN_DAYS[final]), sid, u['clinic_id']))
    s = get_screening(c, u, sid)
    if s['final_grade'] >= 2 and not c.one("SELECT id FROM referrals WHERE patient_id = ? AND clinic_id = ? "
                                           "AND status IN ('pending', 'referred')", (s['patient_id'], u['clinic_id'])):
        now = utcnow()
        c.insert('INSERT INTO referrals (user_id, clinic_id, patient_id, screening_id, status, urgency, due_date, notes, '
                 'created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)',
                 (u['id'], u['clinic_id'], s['patient_id'], sid, 'pending', clinical.URGENCY[s['final_grade']],
                  days_from_now(clinical.REFERRAL_DAYS[s['final_grade']]), 'Created after clinician review.', now, now))
        s = get_screening(c, u, sid)
    return s


def delete_screening(c, u, sid):
    _need_review_rights(u)
    get_screening(c, u, sid)
    c.exec('DELETE FROM referrals WHERE screening_id = ? AND clinic_id = ?', (sid, u['clinic_id']))
    c.exec('DELETE FROM screenings WHERE id = ? AND clinic_id = ?', (sid, u['clinic_id']))


# ================================================================ referrals
def list_referrals(c, u, status=''):
    sql = ('SELECT r.*, p.code AS patient_code, p.name AS patient_name, p.phone AS patient_phone, '
           'p.address AS patient_address, COALESCE(s.review_grade, s.grade) AS grade, s.severity, s.eye FROM referrals r '
           'JOIN patients p ON p.id = r.patient_id LEFT JOIN screenings s ON s.id = r.screening_id '
           'WHERE r.clinic_id = ?')
    params = [u['clinic_id']]
    if status == 'open':
        sql += " AND r.status IN ('pending', 'referred')"
    elif status in ('pending', 'referred', 'attended', 'closed'):
        sql += ' AND r.status = ?'
        params.append(status)
    rows = c.all(sql + ' ORDER BY r.due_date, r.id DESC LIMIT 1000', params)
    t = today().isoformat()
    for r in rows:
        r['overdue'] = r['status'] in ('pending', 'referred') and bool(r['due_date']) and r['due_date'] < t
    return rows


def update_referral(c, u, rid, body):
    if c.one('SELECT id FROM referrals WHERE id = ? AND clinic_id = ?', (rid, u['clinic_id'])) is None:
        raise _404('Referral')
    d = {k: (v.strip() if isinstance(v, str) else v) for k, v in body.model_dump(exclude_unset=True).items()}
    if d:
        sets = ', '.join(f'{k} = ?' for k in d)
        c.exec(f'UPDATE referrals SET {sets}, updated_at = ? WHERE id = ? AND clinic_id = ?',
               list(d.values()) + [utcnow(), rid, u['clinic_id']])
    return c.one('SELECT * FROM referrals WHERE id = ?', (rid,))


# ================================================================ follow-up reminders
MESSAGES = {
    ('rescreen', 'en'): ('Namaste {name}, this is {clinic} (DRisight). Your diabetic eye screening is due on {date}. '
                         'Please visit the clinic for a quick retina check. Regular checks protect your eyesight.'),
    ('rescreen', 'hi'): ('नमस्ते {name}, यह {clinic} (DRisight) की ओर से संदेश है। आपकी मधुमेह की आँखों की जाँच {date} को होनी है। '
                         'कृपया रेटिना की जाँच के लिए क्लिनिक आएँ। नियमित जाँच से आँखों की रोशनी सुरक्षित रहती है।'),
    ('referral', 'en'): ('Namaste {name}, this is {clinic} (DRisight). Your eye screening found changes that need an eye '
                         'specialist. Please visit {facility} by {date}. Treatment at this stage can save your sight.'),
    ('referral', 'hi'): ('नमस्ते {name}, यह {clinic} (DRisight) की ओर से संदेश है। आपकी आँखों की जाँच में ऐसे बदलाव मिले हैं '
                         'जिनके लिए नेत्र विशेषज्ञ को दिखाना ज़रूरी है। कृपया {date} तक {facility} जाएँ। समय पर इलाज से आँखों की रोशनी बचाई जा सकती है।'),
}


def _phone(p):
    digits = ''.join(ch for ch in (p or '') if ch.isdigit())
    if len(digits) == 10:
        digits = '91' + digits
    elif len(digits) == 11 and digits.startswith('0'):
        digits = '91' + digits[1:]
    return digits if len(digits) >= 11 else None


def _fmt_day(s):
    try:
        return date.fromisoformat(s).strftime('%d %b %Y')
    except (TypeError, ValueError):
        return s or 'soon'


def due_reminders(c, u, days=7):
    clinic = c.value('SELECT name FROM clinics WHERE id = ?', (u['clinic_id'],)) or 'your clinic'
    horizon = (today() + timedelta(days=days)).isoformat()
    t = today().isoformat()
    items = []
    for p in list_patients(c, u):
        if p['n_screenings'] and p['next_due'] and p['next_due'] <= horizon:
            items.append({'kind': 'rescreen', 'patient_id': p['id'], 'name': p['name'], 'code': p['code'],
                          'phone': p['phone'], 'due': p['next_due'], 'overdue': p['next_due'] < t,
                          'grade': p['last_grade'], 'facility': None})
    for r in list_referrals(c, u, 'open'):
        if r['due_date'] and r['due_date'] <= horizon:
            items.append({'kind': 'referral', 'patient_id': r['patient_id'], 'name': r['patient_name'],
                          'code': r['patient_code'], 'phone': r['patient_phone'], 'due': r['due_date'],
                          'overdue': r['due_date'] < t, 'grade': r['grade'], 'facility': r['facility'],
                          'urgency': r['urgency']})
    for it in items:
        num = _phone(it['phone'])
        it['phone_ok'] = bool(num)
        it['messages'] = {}
        for lang in ('en', 'hi'):
            fac = it['facility'] or ('an eye hospital' if lang == 'en' else 'नेत्र अस्पताल')
            text = MESSAGES[(it['kind'], lang)].format(name=it['name'].split(' ')[0], clinic=clinic,
                                                       date=_fmt_day(it['due']), facility=fac)
            it['messages'][lang] = {'text': text,
                                    'whatsapp': f'https://wa.me/{num}?text={quote(text)}' if num else None,
                                    'sms': f'sms:+{num}?body={quote(text)}' if num else None}
        last = c.one('SELECT channel, created_at FROM reminders WHERE patient_id = ? AND kind = ? ORDER BY id DESC LIMIT 1',
                     (it['patient_id'], it['kind']))
        it['last_reminder'] = last
    items.sort(key=lambda x: (not x['overdue'], x['due']))
    return items


def log_reminder(c, u, body):
    _patient_row(c, u, body.patient_id)
    c.insert('INSERT INTO reminders (clinic_id, patient_id, user_id, channel, language, kind, created_at) '
             'VALUES (?,?,?,?,?,?,?)', (u['clinic_id'], body.patient_id, u['id'], body.channel, body.language,
                                        body.kind, utcnow()))
    return {'ok': True}


# ================================================================ dashboard
def stats(c, u):
    rows = c.all('SELECT grade, review_grade, uncertain, review_status, created_at FROM screenings WHERE clinic_id = ?',
                 (u['clinic_id'],))
    counts = [0] * 5
    for r in rows:
        g = r['review_grade'] if r['review_grade'] is not None else r['grade']
        if g is not None:
            counts[g] += 1
    t = today()
    monday = t - timedelta(days=t.weekday())
    weeks = [(monday - timedelta(weeks=i)) for i in range(7, -1, -1)]
    per_week = [0] * 8
    for r in rows:
        try:
            d = date.fromisoformat(r['created_at'][:10])
        except (TypeError, ValueError):
            continue
        for i in range(7, -1, -1):
            if d >= weeks[i]:
                if d < weeks[i] + timedelta(days=7):
                    per_week[i] += 1
                break
    refs = list_referrals(c, u, 'open')
    patients = list_patients(c, u)
    return {
        'screenings': len(rows), 'patients': len(patients), 'referable': sum(counts[2:]), 'counts': counts,
        'labels': clinical.LABELS,
        'awaiting_review': sum(1 for r in rows if r['review_status'] == 'pending'
                               and ((r['grade'] or 0) >= 2 or r['uncertain'])),
        'pending_reviews': sum(1 for r in rows if r['review_status'] == 'pending'),
        'uncertain': sum(1 for r in rows if r['uncertain']),
        'open_referrals': len(refs), 'overdue_referrals': sum(1 for r in refs if r['overdue']),
        'due_rescreening': sum(1 for p in patients if p['overdue']),
        'reminders_due': len(due_reminders(c, u)),
        'weeks': [w.isoformat() for w in weeks], 'per_week': per_week,
    }


def library():
    """Knowledge base: grades, reference images and sources."""
    return {'grades': [{'grade': i, 'label': clinical.LABELS[i], 'full': clinical.FULL_LABELS[i],
                        'plain': clinical.PLAIN[i], 'advice': clinical.ADVICE[i],
                        'evidence': clinical.PROGRESSION[i]} for i in range(5)],
            'references': clinical.REFERENCES, 'modifiable': clinical.MODIFIABLE,
            'sources': [dict(v, key=k) for k, v in clinical.SOURCES.items()]}
