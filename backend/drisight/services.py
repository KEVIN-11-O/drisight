"""Business logic. Each function takes an open connection `c` and the user's id.

Kept separate from the web layer (main.py) so it can be tested without a server.
Every query is filtered by user_id: a user only ever sees their own patients.
"""
import hmac
import json
from datetime import date, timedelta

from . import auth, clinical, config, model
from .db import days_from_now, today, utcnow


class ServiceError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def _404(what='Record'):
    return ServiceError(404, f'{what} not found.')


# ================================================================ accounts
def register(c, body):
    if config.INVITE_CODE and not hmac.compare_digest(body.invite.strip(), config.INVITE_CODE):
        raise ServiceError(403, 'A valid invite code is needed to create an account.')
    username = body.username.strip().lower()
    if not username.replace('_', '').replace('.', '').replace('-', '').isalnum():
        raise ServiceError(400, 'Username can use letters, numbers, dot, dash and underscore only.')
    if not 3 <= len(username) <= 30:
        raise ServiceError(400, 'Username must be 3 to 30 characters.')
    if c.one('SELECT id FROM users WHERE username = ?', (username,)):
        raise ServiceError(409, 'That username is already taken.')
    uid = c.insert('INSERT INTO users (username, password_hash, full_name, facility, created_at) '
                   'VALUES (?,?,?,?,?)', (username, auth.hash_pw(body.password),
                                          body.full_name.strip(), body.facility.strip(), utcnow()))
    return auth.create_session(c, uid)


def login(c, body, ip=''):
    username = body.username.strip().lower()
    key = f'{ip}|{username}'
    if auth.login_limiter.blocked(key):
        raise ServiceError(429, 'Too many failed attempts. Please wait 10 minutes and try again.')
    row = c.one('SELECT id, password_hash FROM users WHERE username = ?', (username,))
    if row is None or not auth.check_pw(body.password, row['password_hash']):
        auth.login_limiter.fail(key)
        raise ServiceError(401, 'Wrong username or password.')
    auth.login_limiter.reset(key)
    return auth.create_session(c, row['id'])


def update_profile(c, uid, body):
    c.exec('UPDATE users SET full_name = ?, facility = ? WHERE id = ?',
           (body.full_name.strip(), body.facility.strip(), uid))
    return c.one('SELECT id, username, full_name, facility, created_at FROM users WHERE id = ?', (uid,))


def change_password(c, uid, body, keep_token=None):
    row = c.one('SELECT password_hash FROM users WHERE id = ?', (uid,))
    if not auth.check_pw(body.old, row['password_hash']):
        raise ServiceError(400, 'Current password is wrong.')
    c.exec('UPDATE users SET password_hash = ? WHERE id = ?', (auth.hash_pw(body.new), uid))
    # log out every other device
    if keep_token:
        c.exec('DELETE FROM sessions WHERE user_id = ? AND token_hash <> ?',
               (uid, auth._token_hash(keep_token)))


def delete_account(c, uid, password):
    row = c.one('SELECT password_hash FROM users WHERE id = ?', (uid,))
    if not auth.check_pw(password, row['password_hash']):
        raise ServiceError(400, 'Password is wrong.')
    for t in ('referrals', 'screenings', 'patients', 'sessions'):
        c.exec(f'DELETE FROM {t} WHERE user_id = ?', (uid,))
    c.exec('DELETE FROM users WHERE id = ?', (uid,))


# ================================================================ patients
PATIENT_FIELDS = ('name', 'age', 'sex', 'phone', 'village', 'district', 'diabetes_type',
                  'diabetes_years', 'hba1c', 'on_insulin', 'hypertension', 'prev_dr', 'notes')

PATIENT_LIST_SQL = '''
SELECT p.id, p.code, p.name, p.age, p.sex, p.village, p.district, p.diabetes_years, p.hba1c,
       p.created_at, p.updated_at,
       (SELECT COUNT(*) FROM screenings s WHERE s.patient_id = p.id) AS n_screenings,
       (SELECT COALESCE(s.review_grade, s.grade) FROM screenings s WHERE s.patient_id = p.id
           ORDER BY s.created_at DESC, s.id DESC LIMIT 1) AS last_grade,
       (SELECT MAX(s.created_at) FROM screenings s WHERE s.patient_id = p.id) AS last_screened,
       (SELECT MIN(s.next_due) FROM screenings s WHERE s.patient_id = p.id AND s.id IN
           (SELECT MAX(s3.id) FROM screenings s3 WHERE s3.patient_id = p.id GROUP BY s3.eye)) AS next_due,
       (SELECT COUNT(*) FROM referrals r WHERE r.patient_id = p.id
           AND r.status IN ('pending', 'referred')) AS open_referrals
FROM patients p WHERE p.user_id = ?'''


def _next_code(c, uid):
    n = c.value('SELECT COUNT(*) AS n FROM patients WHERE user_id = ?', (uid,)) or 0
    while True:
        n += 1
        code = f'P{n:04d}'
        if not c.one('SELECT id FROM patients WHERE user_id = ? AND code = ?', (uid, code)):
            return code


def list_patients(c, uid, q='', due_only=False):
    sql, params = PATIENT_LIST_SQL, [uid]
    q = (q or '').strip().lower()
    if q:
        like = f'%{q}%'
        sql += (" AND (LOWER(p.name) LIKE ? OR LOWER(p.code) LIKE ? OR LOWER(COALESCE(p.village, '')) LIKE ?"
                " OR COALESCE(p.phone, '') LIKE ?)")
        params += [like, like, like, like]
    rows = c.all(sql + ' ORDER BY p.updated_at DESC LIMIT 1000', params)
    for r in rows:
        r['last_severity'] = clinical.LABELS[r['last_grade']] if r['last_grade'] is not None else None
        r['overdue'] = bool(r['next_due'] and r['next_due'] <= today().isoformat())
    if due_only:
        rows = [r for r in rows if r['overdue'] or r['n_screenings'] == 0]
    return rows


def create_patient(c, uid, body):
    code = body.code.strip().upper() or _next_code(c, uid)
    if c.one('SELECT id FROM patients WHERE user_id = ? AND code = ?', (uid, code)):
        raise ServiceError(409, f'A patient with ID {code} already exists.')
    d = body.model_dump()
    now = utcnow()
    pid = c.insert(
        f'INSERT INTO patients (user_id, code, {", ".join(PATIENT_FIELDS)}, created_at, updated_at) '
        f'VALUES (?, ?, {", ".join("?" * len(PATIENT_FIELDS))}, ?, ?)',
        [uid, code] + [_clean(d[f]) for f in PATIENT_FIELDS] + [now, now])
    return get_patient(c, uid, pid)


def _clean(v):
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, str):
        return v.strip()
    return v


def _patient_row(c, uid, pid):
    p = c.one('SELECT * FROM patients WHERE id = ? AND user_id = ?', (pid, uid))
    if p is None:
        raise _404('Patient')
    return p


def get_patient(c, uid, pid):
    p = _patient_row(c, uid, pid)
    p['on_insulin'] = bool(p['on_insulin'])
    p['hypertension'] = bool(p['hypertension'])
    p['screenings'] = [_public_screening(s) for s in c.all(
        f'SELECT {SCREENING_COLS} FROM screenings WHERE patient_id = ? AND user_id = ? ORDER BY created_at, id',
        (pid, uid))]
    p['referrals'] = c.all('SELECT * FROM referrals WHERE patient_id = ? AND user_id = ? ORDER BY id DESC',
                           (pid, uid))
    return p


def update_patient(c, uid, pid, body):
    _patient_row(c, uid, pid)
    d = {k: _clean(v) for k, v in body.model_dump(exclude_unset=True).items() if k in PATIENT_FIELDS}
    if d:
        sets = ', '.join(f'{k} = ?' for k in d)
        c.exec(f'UPDATE patients SET {sets}, updated_at = ? WHERE id = ? AND user_id = ?',
               list(d.values()) + [utcnow(), pid, uid])
    return get_patient(c, uid, pid)


def delete_patient(c, uid, pid):
    _patient_row(c, uid, pid)
    c.exec('DELETE FROM referrals WHERE patient_id = ? AND user_id = ?', (pid, uid))
    c.exec('DELETE FROM screenings WHERE patient_id = ? AND user_id = ?', (pid, uid))
    c.exec('DELETE FROM patients WHERE id = ? AND user_id = ?', (pid, uid))


# ================================================================ screenings
SCREENING_COLS = ('id, patient_id, created_at, eye, grade, severity, confidence, probs, referable_prob, '
                  'uncertain, advice, next_due, quality, symptoms, notes, heat_kind, review_status, '
                  'review_grade, review_note, reviewed_by, reviewed_at')
EYES = ('left', 'right', 'unspecified')


def _public_screening(s):
    s = dict(s)
    s['probs'] = json.loads(s['probs']) if s.get('probs') else None
    s['quality'] = json.loads(s['quality']) if s.get('quality') else None
    s['uncertain'] = bool(s.get('uncertain'))
    s['refer'] = (s['grade'] or 0) >= 2
    s['final_grade'] = s['review_grade'] if s.get('review_grade') is not None else s['grade']
    s['final_severity'] = clinical.LABELS[s['final_grade']] if s['final_grade'] is not None else None
    s['image_url'] = f"/api/screenings/{s['id']}/image/original"
    s['heatmap_url'] = f"/api/screenings/{s['id']}/image/heatmap"
    s['report_url'] = f"/api/screenings/{s['id']}/report.pdf"
    return s


def create_screening(c, uid, patient_id, eye, image_bytes, symptoms='', notes=''):
    patient = _patient_row(c, uid, patient_id)
    eye = (eye or 'unspecified').lower()
    if eye not in EYES:
        raise ServiceError(400, 'Eye must be left, right or unspecified.')
    if not image_bytes:
        raise ServiceError(400, 'Please choose a retinal image.')
    if len(image_bytes) > config.MAX_UPLOAD_MB * 1024 * 1024:
        raise ServiceError(413, f'Image is larger than {config.MAX_UPLOAD_MB:g} MB.')
    try:
        out = model.analyze(image_bytes)
    except ValueError as e:
        raise ServiceError(400, str(e))
    if 'probs' not in out:
        q = out['quality']
        err = ServiceError(422, 'Poor image quality: ' + ', '.join(q['issues']) +
                           '. Please capture another image.')
        err.quality = q
        raise err

    r = clinical.interpret(out['probs'])
    now = utcnow()
    previous = c.one(f'SELECT {SCREENING_COLS} FROM screenings WHERE patient_id = ? AND user_id = ? '
                     'AND eye = ? ORDER BY created_at DESC, id DESC LIMIT 1', (patient_id, uid, eye))
    next_due = days_from_now(r['rescreen_days'])
    sid = c.insert(
        'INSERT INTO screenings (user_id, patient_id, created_at, eye, grade, severity, confidence, probs, '
        'referable_prob, uncertain, advice, next_due, quality, symptoms, notes, orig_img, heat_img, '
        "heat_kind, review_status) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'alpha','pending')",
        (uid, patient_id, now, eye, r['grade'], r['severity'], r['confidence'], json.dumps(out['probs']),
         r['referable_prob'], int(r['uncertain']), r['advice'], next_due, json.dumps(out['quality']),
         (symptoms or '').strip()[:500], (notes or '').strip()[:1000], out['orig_img'], out['heat_img']))
    c.exec('UPDATE patients SET updated_at = ? WHERE id = ?', (now, patient_id))

    referral = None
    if r['refer']:
        open_ref = c.one("SELECT id FROM referrals WHERE patient_id = ? AND user_id = ? "
                         "AND status IN ('pending', 'referred') ORDER BY id DESC LIMIT 1", (patient_id, uid))
        due = days_from_now(clinical.REFERRAL_DAYS[r['grade']])
        if open_ref:   # keep one open referral per patient; escalate it if needed
            old = c.one('SELECT urgency, due_date FROM referrals WHERE id = ?', (open_ref['id'],))
            rank = ['routine', 'urgent', 'immediate']
            urg = max(old['urgency'] or 'routine', clinical.URGENCY[r['grade']], key=rank.index)
            c.exec('UPDATE referrals SET screening_id = ?, urgency = ?, due_date = ?, updated_at = ? WHERE id = ?',
                   (sid, urg, min(old['due_date'] or due, due), now, open_ref['id']))
            rid = open_ref['id']
        else:
            rid = c.insert('INSERT INTO referrals (user_id, patient_id, screening_id, status, urgency, due_date, '
                           'created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)',
                           (uid, patient_id, sid, 'pending', clinical.URGENCY[r['grade']], due, now, now))
        referral = c.one('SELECT * FROM referrals WHERE id = ?', (rid,))

    if previous is None:
        change, change_type = f'First screening recorded for the {eye} eye.' if eye != 'unspecified' \
            else 'First screening recorded for this patient.', 'first'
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

    s = get_screening(c, uid, sid)
    s.update(change=change, change_type=change_type, uncertain_reasons=r['uncertain_reasons'],
             referral=referral, patient={'id': patient['id'], 'code': patient['code'], 'name': patient['name']})
    return s


def list_screenings(c, uid, q='', grade='', review='', limit=300):
    sql = (f'SELECT s.{SCREENING_COLS.replace(", ", ", s.")}, p.code AS patient_code, p.name AS patient_name, '
           'p.age AS patient_age FROM screenings s JOIN patients p ON p.id = s.patient_id WHERE s.user_id = ?')
    params = [uid]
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


def get_screening(c, uid, sid):
    s = c.one(f'SELECT {SCREENING_COLS} FROM screenings WHERE id = ? AND user_id = ?', (sid, uid))
    if s is None:
        raise _404('Screening')
    s = _public_screening(s)
    p = c.one('SELECT id, code, name, age, sex, diabetes_years, hba1c FROM patients WHERE id = ?',
              (s['patient_id'],))
    s['patient'] = p
    s['referral'] = c.one('SELECT * FROM referrals WHERE screening_id = ? ORDER BY id DESC LIMIT 1', (sid,))
    s['uncertain_reasons'] = clinical.interpret(s['probs'])['uncertain_reasons'] if s['probs'] else []
    return s


def get_image(c, uid, sid, kind):
    col = {'original': 'orig_img', 'heatmap': 'heat_img'}.get(kind)
    if col is None:
        raise _404('Image')
    row = c.one(f'SELECT {col} AS img, heat_kind FROM screenings WHERE id = ? AND user_id = ?', (sid, uid))
    if row is None or row['img'] is None:
        raise _404('Image')
    data = row['img']
    mime = 'image/png' if data[:4] == b'\x89PNG' else 'image/jpeg'
    return data, mime


def review_screening(c, uid, sid, body, reviewer_default):
    get_screening(c, uid, sid)
    grade = body.grade if body.status == 'disagree' else None
    if body.status == 'disagree' and grade is None:
        raise ServiceError(400, 'Choose the grade the clinician assigned.')
    final = grade if grade is not None else c.value('SELECT grade FROM screenings WHERE id = ?', (sid,))
    c.exec('UPDATE screenings SET review_status = ?, review_grade = ?, review_note = ?, reviewed_by = ?, '
           'reviewed_at = ?, next_due = ? WHERE id = ? AND user_id = ?',
           (body.status, grade, body.note.strip(), body.reviewer.strip() or reviewer_default, utcnow(),
            days_from_now(clinical.RESCREEN_DAYS[final]), sid, uid))
    s = get_screening(c, uid, sid)
    # clinician says referable but the AI did not refer: open a referral
    if s['final_grade'] >= 2 and not c.one("SELECT id FROM referrals WHERE patient_id = ? AND user_id = ? "
                                           "AND status IN ('pending', 'referred')", (s['patient_id'], uid)):
        now = utcnow()
        c.insert('INSERT INTO referrals (user_id, patient_id, screening_id, status, urgency, due_date, notes, '
                 'created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)',
                 (uid, s['patient_id'], sid, 'pending', clinical.URGENCY[s['final_grade']],
                  days_from_now(clinical.REFERRAL_DAYS[s['final_grade']]), 'Created after clinician review.',
                  now, now))
        s = get_screening(c, uid, sid)
    return s


def delete_screening(c, uid, sid):
    get_screening(c, uid, sid)
    c.exec('DELETE FROM referrals WHERE screening_id = ? AND user_id = ?', (sid, uid))
    c.exec('DELETE FROM screenings WHERE id = ? AND user_id = ?', (sid, uid))


# ================================================================ referrals
def list_referrals(c, uid, status=''):
    sql = ('SELECT r.*, p.code AS patient_code, p.name AS patient_name, p.phone AS patient_phone, '
           'p.village AS patient_village, s.grade, s.severity, s.eye FROM referrals r '
           'JOIN patients p ON p.id = r.patient_id LEFT JOIN screenings s ON s.id = r.screening_id '
           'WHERE r.user_id = ?')
    params = [uid]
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


def update_referral(c, uid, rid, body):
    if c.one('SELECT id FROM referrals WHERE id = ? AND user_id = ?', (rid, uid)) is None:
        raise _404('Referral')
    d = {k: (v.strip() if isinstance(v, str) else v) for k, v in body.model_dump(exclude_unset=True).items()}
    if d:
        sets = ', '.join(f'{k} = ?' for k in d)
        c.exec(f'UPDATE referrals SET {sets}, updated_at = ? WHERE id = ? AND user_id = ?',
               list(d.values()) + [utcnow(), rid, uid])
    return c.one('SELECT * FROM referrals WHERE id = ?', (rid,))


# ================================================================ dashboard
def stats(c, uid):
    rows = c.all('SELECT grade, review_grade, uncertain, review_status, created_at FROM screenings '
                 'WHERE user_id = ?', (uid,))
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
    refs = list_referrals(c, uid, 'open')
    patients = list_patients(c, uid)
    return {
        'screenings': len(rows),
        'patients': len(patients),
        'referable': sum(counts[2:]),
        'counts': counts,
        'labels': clinical.LABELS,
        'awaiting_review': sum(1 for r in rows if r['review_status'] == 'pending'
                               and ((r['grade'] or 0) >= 2 or r['uncertain'])),
        'uncertain': sum(1 for r in rows if r['uncertain']),
        'open_referrals': len(refs),
        'overdue_referrals': sum(1 for r in refs if r['overdue']),
        'due_rescreening': sum(1 for p in patients if p['overdue']),
        'weeks': [w.isoformat() for w in weeks],
        'per_week': per_week,
    }
