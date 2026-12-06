"""End-to-end tests of the service layer on a temporary SQLite database.

Run from the backend folder:   python -m pytest tests      (or: python tests/test_services.py)
"""
import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
TMP = tempfile.mkdtemp()
os.environ['SQLITE_PATH'] = os.path.join(TMP, 'test.db')
os.environ.pop('DATABASE_URL', None)

from drisight import auth, config, db, model, reports, services  # noqa: E402
from drisight.schemas import (LoginIn, MemberUpdate, PasswordIn, PatientIn, PatientUpdate,  # noqa: E402
                              ReferralUpdate, RegisterIn, ReminderIn, ReviewIn)
from drisight.services import ServiceError  # noqa: E402


def fake_fundus(seed=0, size=800, blur=False, dark=False):
    """A synthetic fundus-like photo: orange disc, optic disc, vessels, a few spots."""
    rng = np.random.default_rng(seed)
    img = np.zeros((size, size, 3), np.uint8)
    c = size // 2
    yy, xx = np.mgrid[:size, :size]
    r = np.sqrt((xx - c) ** 2 + (yy - c) ** 2) / (size * 0.46)
    inside = r < 1
    base = np.clip(1 - 0.5 * r, 0, 1)
    img[..., 2] = (inside * (60 + 150 * base)).astype(np.uint8)
    img[..., 1] = (inside * (25 + 70 * base)).astype(np.uint8)
    img[..., 0] = (inside * (10 + 25 * base)).astype(np.uint8)
    od = (int(c * 1.35), c)
    cv2.circle(img, od, size // 14, (150, 220, 250), -1)
    for _ in range(14):
        ang = rng.uniform(0, 2 * np.pi)
        pts = [od]
        for k in range(1, 8):
            pts.append((int(od[0] + np.cos(ang + rng.normal(0, .15) * k) * k * size / 18),
                        int(od[1] + np.sin(ang + rng.normal(0, .15) * k) * k * size / 18)))
        cv2.polylines(img, [np.array(pts)], False, (20, 20, 110), int(rng.integers(2, 6)))
    for _ in range(int(rng.integers(0, 25))):
        p = (int(rng.integers(c - 250, c + 250)), int(rng.integers(c - 250, c + 250)))
        cv2.circle(img, p, int(rng.integers(2, 7)), (30, 30, 160) if rng.random() < .5 else (140, 230, 240), -1)
    img = (img.astype(np.int16) + rng.normal(0, 3, img.shape)).clip(0, 255).astype(np.uint8)
    img[~inside] = 0
    if blur:
        img = cv2.GaussianBlur(img, (0, 0), 12)
    if dark:
        img = (img * 0.08).astype(np.uint8)
    return cv2.imencode('.jpg', img)[1].tobytes()


def setup_module(_=None):
    db.init_db()


def _clinic(c, name='asha1', pw='secret123'):
    """Create a clinic; returns the admin user."""
    token = services.register(c, RegisterIn(username=name, password=pw, full_name='Asha Admin', facility='PHC Rampur',
                                            clinic_name='PHC Rampur'))
    return auth.user_for_token(c, token)


def _join(c, admin, name, role='health_worker'):
    code = c.value('SELECT join_code FROM clinics WHERE id = ?', (admin['clinic_id'],))
    tok = services.register(c, RegisterIn(username=name, password='secret123', full_name=name.title(), mode='join',
                                          join_code=code.lower()))
    u = auth.user_for_token(c, tok)
    if role != 'health_worker':
        services.set_member_role(c, admin, u['id'], MemberUpdate(role=role))
        u = auth.user_for_token(c, tok)
    return u


def _patient(c, u, **kw):
    data = dict(name='Ramesh Kumar', dob='1968-03-15', gender='male', diabetes_years=9, hba1c=8.4,
                address='12 Main Road, Rampur', district='Sitapur', phone='9876543210', diabetes_type='type2',
                on_insulin=True)
    data.update(kw)
    return services.create_patient(c, u, PatientIn(**data))


def _err(fn, status):
    try:
        fn()
    except ServiceError as e:
        assert e.status == status, (e.status, e.message)
        return e
    raise AssertionError(f'expected error {status}')


def test_accounts_and_clinics():
    with db.connect() as c:
        a = _clinic(c, 'admin_a')
        assert a['role'] == 'admin' and a['clinic_name'] == 'PHC Rampur' and len(a['join_code']) == 6
        _err(lambda: _clinic(c, 'Admin_A'), 409)
        w = _join(c, a, 'worker_a')
        assert w['clinic_id'] == a['clinic_id'] and w['role'] == 'health_worker' and 'join_code' not in w
        _err(lambda: services.register(c, RegisterIn(username='lost', password='secret123', mode='join',
                                                      join_code='ZZZZZZ')), 400)
        t = services.login(c, LoginIn(username='WORKER_A', password='secret123'), '1.1.1.1')
        assert auth.user_for_token(c, t)['id'] == w['id']
        for _ in range(8):
            try:
                services.login(c, LoginIn(username='worker_a', password='nope'), '2.2.2.2')
            except ServiceError:
                pass
        _err(lambda: services.login(c, LoginIn(username='worker_a', password='secret123'), '2.2.2.2'), 429)
        services.change_password(c, w, PasswordIn(old='secret123', new='newpass99'), keep_token=t)
        assert auth.user_for_token(c, t) is not None
        # members: worker cannot manage, admin can; last admin protected
        _err(lambda: services.set_member_role(c, w, a['id'], MemberUpdate(role='health_worker')), 403)
        _err(lambda: services.set_member_role(c, a, a['id'], MemberUpdate(role='doctor')), 400)
        cl = services.regenerate_code(c, a)
        assert len(cl['members']) == 2
        services.remove_member(c, a, w['id'])
        assert auth.user_for_token(c, t) is None
        _err(lambda: services.login(c, LoginIn(username='worker_a', password='newpass99'), '3.3.3.3'), 403)


def test_invite_code():
    old = config.INVITE_CODE
    config.INVITE_CODE = 'SIH2026'
    try:
        with db.connect() as c:
            _err(lambda: services.register(c, RegisterIn(username='stranger', password='secret123', invite='x')), 403)
            services.register(c, RegisterIn(username='invited', password='secret123', invite='SIH2026'))
    finally:
        config.INVITE_CODE = old


def test_patients_shared_in_clinic_and_isolated():
    with db.connect() as c:
        a = _clinic(c, 'iso_a')
        w = _join(c, a, 'iso_worker')
        other = _clinic(c, 'iso_other')
        p = _patient(c, w)
        assert p['code'] == 'P0001' and p['on_insulin'] is True and p['gender'] == 'male'
        assert p['address'].startswith('12 Main') and p['age'] >= 57
        assert services.get_patient(c, a, p['id'])['name'] == 'Ramesh Kumar'          # shared in clinic
        _err(lambda: services.get_patient(c, other, p['id']), 404)                    # isolated across clinics
        assert services.list_patients(c, other) == []
        p2 = _patient(c, a, code='rmp-22', name='Sita Devi', gender='female', address='Ward 4, Sonpur')
        assert p2['code'] == 'RMP-22'
        _err(lambda: _patient(c, w, code='RMP-22'), 409)
        _err(lambda: _patient(c, w, dob='2999-01-01'), 400)
        assert [x['name'] for x in services.list_patients(c, w, 'sonpur')] == ['Sita Devi']
        up = services.update_patient(c, w, p['id'], PatientUpdate(hba1c=7.2, dob='1970-01-01'))
        assert up['hba1c'] == 7.2 and up['dob'] == '1970-01-01'
        _err(lambda: services.delete_patient(c, w, p['id']), 403)                      # workers cannot delete
        services.delete_patient(c, a, p2['id'])


def test_quality_rejects_bad_images():
    with db.connect() as c:
        u = _clinic(c, 'q_user')
        p = _patient(c, u)
        for kw, word in ((dict(blur=True), 'blurry'), (dict(dark=True), 'dark')):
            e = _err(lambda: services.create_screening(c, u, p['id'], 'left', fake_fundus(1, **kw)), 422)
            assert word in e.message and e.quality['ok'] is False
        _err(lambda: services.create_screening(c, u, p['id'], 'left', b'not an image'), 400)
        _err(lambda: services.create_screening(c, u, p['id'], 'left', fake_fundus(1), vitals={'hba1c': '55'}), 400)


def test_screening_analysis_review_report():
    with db.connect() as c:
        a = _clinic(c, 'flow_admin')
        w = _join(c, a, 'flow_worker')
        doc = _join(c, a, 'flow_doctor', 'doctor')
        p = _patient(c, w)
        results = []
        for seed in range(4):
            s = services.create_screening(c, w, p['id'], 'left' if seed % 2 else 'right', fake_fundus(seed),
                                          symptoms='Blurred vision',
                                          vitals={'hba1c': str(8.6 - seed * 0.3), 'bp_sys': '148', 'bp_dia': '92', 'rbs': '210'})
            assert len(s['probs']) == 5 and abs(sum(s['probs']) - 100) < 1.5
            an = s['analysis']
            assert an['stability']['total'] == 5 and len(an['stability']['rows']) == 5
            assert an['lesions'] is not None and set(an['lesions']['quadrants']) == {
                'superior-temporal', 'superior-nasal', 'inferior-temporal', 'inferior-nasal'}
            assert len(an['comparison']['methods']) == 4 and an['comparison']['agreement']
            assert any('What this grade means' in x for x in an['explanation']) and len(an['how_to_read']) == 3
            assert s['evidence']['rows'] and all(r['source']['url'].startswith('https://') for r in s['evidence']['rows'])
            assert len(s['references']) == 2 and s['has_annotated']
            data, mime = services.get_image(c, w, s['id'], 'annotated')
            assert mime == 'image/jpeg' and len(data) > 5000
            assert abs(s['hba1c'] - (8.6 - seed * 0.3)) < 0.01 and s['bp_sys'] == 148 and s['screened_by'] == 'flow_worker'.title()
            results.append(s)
        print('grades on synthetic images:', [r['grade'] for r in results],
              'lesions:', [(r['analysis']['lesions']['red'], r['analysis']['lesions']['bright']) for r in results])
        full = services.get_patient(c, w, p['id'])
        assert len(full['vitals']) == 4 and abs(full['hba1c'] - 7.7) < 0.01
        assert full['risk']['level'] in ('Low', 'Moderate', 'High', 'Very high') and full['risk']['factors']
        assert any(f['factor'] == 'Blood pressure' for f in full['risk']['factors'])

        # worker cannot review; doctor can, and a regrade opens a referral
        _err(lambda: services.review_screening(c, w, results[0]['id'], ReviewIn(status='agree'), 'x'), 403)
        _err(lambda: services.review_queue(c, w), 403)
        q = services.review_queue(c, doc)
        assert len(q) == 4
        rv = services.review_screening(c, doc, results[0]['id'], ReviewIn(status='disagree', grade=3,
                                                                          note='Many haemorrhages'), 'Dr. Rao')
        assert rv['final_grade'] == 3 and rv['evidence']['grade'] == 3
        refs = services.list_referrals(c, w, 'open')
        assert len(refs) == 1
        services.update_referral(c, w, refs[0]['id'], ReferralUpdate(status='referred', due_date='2020-01-01',
                                                                     facility='District Hospital Eye OPD'))
        st = services.stats(c, w)
        assert st['screenings'] == 4 and st['overdue_referrals'] == 1 and st['pending_reviews'] == 3

        # reminders: overdue referral is listed with WhatsApp/SMS links in English and Hindi
        rem = services.due_reminders(c, w)
        ref_items = [x for x in rem if x['kind'] == 'referral']
        assert ref_items and ref_items[0]['overdue'] and ref_items[0]['phone_ok']
        assert ref_items[0]['messages']['en']['whatsapp'].startswith('https://wa.me/919876543210?text=')
        assert 'नमस्ते' in ref_items[0]['messages']['hi']['text']
        services.log_reminder(c, w, ReminderIn(patient_id=p['id'], channel='whatsapp', language='hi', kind='referral'))
        assert services.due_reminders(c, w)[0]['last_reminder']['channel'] == 'whatsapp'

        pdf = reports.report_for(c, w, results[-1]['id'])
        assert pdf[:5] == b'%PDF-' and len(pdf) > 40_000
        Path(TMP, 'sample_report.pdf').write_bytes(pdf)

        _err(lambda: services.delete_screening(c, w, results[-1]['id']), 403)
        services.delete_screening(c, doc, results[-1]['id'])
        services.delete_patient(c, a, p['id'])
        assert c.value('SELECT COUNT(*) AS n FROM screenings WHERE clinic_id = ?', (a['clinic_id'],)) == 0


def test_ai_referral_escalation():
    real = model.predict

    def fake(probs):
        return lambda bgr: (np.array(probs, float), real(bgr)[1])
    try:
        with db.connect() as c:
            u = _clinic(c, 'ref_user')
            p = _patient(c, u)
            model.predict = fake([.05, .1, .7, .1, .05])
            s1 = services.create_screening(c, u, p['id'], 'left', fake_fundus(3))
            assert s1['grade'] == 2 and s1['referral']['urgency'] == 'routine'
            model.predict = fake([.02, .03, .1, .8, .05])
            s2 = services.create_screening(c, u, p['id'], 'left', fake_fundus(4))
            assert s2['change_type'] == 'worse'
            assert s2['referral']['id'] == s1['referral']['id'] and s2['referral']['urgency'] == 'urgent'
            model.predict = fake([.45, .2, .2, .1, .05])
            s3 = services.create_screening(c, u, p['id'], 'right', fake_fundus(5))
            assert s3['grade'] == 0 and s3['uncertain'] and len(s3['uncertain_reasons']) >= 2
    finally:
        model.predict = real


def test_upgrade_from_v2():
    """The live v2 database (accounts without clinics, sex/village columns) is upgraded in place."""
    path = os.path.join(TMP, 'v2.db')
    con = sqlite3.connect(path)
    con.executescript('''
      CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
      INSERT INTO meta VALUES ('schema_version', '2');
      CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL,
        full_name TEXT, facility TEXT, created_at TEXT);
      CREATE TABLE sessions (token_hash TEXT PRIMARY KEY, user_id INTEGER, created_at TEXT, expires_at TEXT);
      CREATE TABLE patients (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, code TEXT NOT NULL, name TEXT NOT NULL,
        age INTEGER, sex TEXT, phone TEXT, village TEXT, district TEXT, diabetes_type TEXT, diabetes_years REAL, hba1c REAL,
        on_insulin INTEGER DEFAULT 0, hypertension INTEGER DEFAULT 0, prev_dr TEXT, notes TEXT, created_at TEXT, updated_at TEXT,
        UNIQUE (user_id, code));
      CREATE TABLE screenings (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, patient_id INTEGER NOT NULL,
        created_at TEXT, eye TEXT, grade INTEGER, severity TEXT, confidence REAL, probs TEXT, referable_prob REAL,
        uncertain INTEGER DEFAULT 0, advice TEXT, next_due TEXT, quality TEXT, symptoms TEXT, notes TEXT, orig_img BLOB,
        heat_img BLOB, heat_kind TEXT, review_status TEXT DEFAULT 'pending', review_grade INTEGER, review_note TEXT,
        reviewed_by TEXT, reviewed_at TEXT);
      CREATE TABLE referrals (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, patient_id INTEGER NOT NULL,
        screening_id INTEGER, status TEXT DEFAULT 'pending', urgency TEXT, facility TEXT, due_date TEXT, notes TEXT,
        outcome TEXT, created_at TEXT, updated_at TEXT);''')
    con.execute("INSERT INTO users (username, password_hash, full_name, facility) VALUES ('kev', ?, 'Kevin', 'PHC Kev')",
                (auth.hash_pw('oldpass1'),))
    con.execute("INSERT INTO patients (user_id, code, name, age, sex, village, diabetes_years, created_at, updated_at) "
                "VALUES (1, 'P0001', 'Old Patient', 61, 'female', 'Rampur', 7, '2026-11-28T10:00:00Z', '2026-11-28T10:00:00Z')")
    con.execute("INSERT INTO screenings (user_id, patient_id, created_at, eye, grade, severity, confidence, probs, next_due) "
                "VALUES (1, 1, '2026-11-28T10:00:00Z', 'left', 1, 'Mild', 77, '[10,77,8,3,2]', '2027-05-27')")
    con.commit()
    con.close()
    old = config.SQLITE_PATH
    config.SQLITE_PATH = path
    try:
        db.init_db()
        db.init_db()
        with db.connect() as c:
            assert c.value("SELECT value FROM meta WHERE key = 'schema_version'") == '3'
            tok = services.login(c, LoginIn(username='kev', password='oldpass1'), '9.9.9.9')
            u = auth.user_for_token(c, tok)
            assert u['role'] == 'admin' and u['clinic_name'] == 'PHC Kev'
            ps = services.list_patients(c, u)
            assert len(ps) == 1 and ps[0]['gender'] == 'female' and ps[0]['address'] == 'Rampur' and ps[0]['age'] == 61
            pat = services.get_patient(c, u, ps[0]['id'])
            assert len(pat['screenings']) == 1 and pat['screenings'][0]['final_grade'] == 1
            assert reports.report_for(c, u, pat['screenings'][0]['id'])[:4] == b'%PDF'
            p2 = _patient(c, u, name='New One')
            assert p2['code'] == 'P0002'
    finally:
        config.SQLITE_PATH = old


def test_legacy_upgrade():
    """A database from DRisight v1 is upgraded and its data imported."""
    path = os.path.join(TMP, 'legacy.db')
    con = sqlite3.connect(path)
    con.executescript('''
      CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE, password_hash TEXT, created_at TEXT);
      CREATE TABLE sessions (token TEXT PRIMARY KEY, user_id INTEGER, created_at TEXT);
      CREATE TABLE screenings (id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT, name TEXT, age INTEGER,
        diabetes_years REAL, severity TEXT, grade INTEGER, confidence REAL, advice TEXT, patient_id TEXT,
        probs TEXT, user_id INTEGER, orig_png BLOB, heat_png BLOB);''')
    con.execute('INSERT INTO users (username, password_hash, created_at) VALUES (?,?,?)',
                ('olduser', auth.hash_pw('oldpass1'), '2026-01-01 10:00'))
    png = cv2.imencode('.png', np.zeros((50, 50, 3), np.uint8))[1].tobytes()
    for i, (pid, g) in enumerate([('P001', 1), ('P001', 2), ('P002', 0)]):
        con.execute('INSERT INTO screenings (created_at, name, age, diabetes_years, severity, grade, confidence, '
                    'advice, patient_id, probs, user_id, orig_png, heat_png) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (f'2026-0{i + 1}-10 09:30', 'Old ' + pid, 60, 5, services.clinical.LABELS[g], g, 80.0, 'x',
                     pid, json.dumps([10, 10, 60, 10, 10]), 1, png, png))
    con.commit()
    con.close()
    old = config.SQLITE_PATH
    config.SQLITE_PATH = path
    try:
        db.init_db()
        db.init_db()                                           # running twice is safe
        with db.connect() as c:
            assert c.table_exists('legacy_screenings')
            tok = services.login(c, LoginIn(username='olduser', password='oldpass1'), '9.9.9.9')
            uu = auth.user_for_token(c, tok)
            ps = services.list_patients(c, uu)
            assert sorted(p['code'] for p in ps) == ['P001', 'P002']
            p1 = next(p for p in ps if p['code'] == 'P001')
            assert p1['n_screenings'] == 2 and p1['last_grade'] == 2 and p1['open_referrals'] == 1
            s = services.get_patient(c, uu, p1['id'])['screenings'][0]
            assert s['heat_kind'] == 'blended' and s['created_at'] == '2026-01-10T09:30:00Z'
            assert reports.report_for(c, uu, s['id'])[:4] == b'%PDF'
    finally:
        config.SQLITE_PATH = old


if __name__ == '__main__':
    setup_module()
    tests = [v for k, v in sorted(globals().items()) if k.startswith('test_')]
    for t in tests:
        t()
        print('PASS', t.__name__)
    print(f'all {len(tests)} tests passed · sample PDF: {TMP}/sample_report.pdf')
