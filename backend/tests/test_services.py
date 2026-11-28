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
from drisight.schemas import (LoginIn, PasswordIn, PatientIn, PatientUpdate, ReferralUpdate,  # noqa: E402
                              RegisterIn, ReviewIn)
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


def _user(c, name='asha1', pw='secret123'):
    token = services.register(c, RegisterIn(username=name, password=pw, full_name='Asha Worker',
                                            facility='PHC Rampur'))
    return auth.user_for_token(c, token)


def _patient(c, uid, **kw):
    data = dict(name='Ramesh Kumar', age=58, sex='male', diabetes_years=9, hba1c=8.4, village='Rampur',
                phone='9876543210', diabetes_type='type2', on_insulin=True)
    data.update(kw)
    return services.create_patient(c, uid, PatientIn(**data))


def test_accounts():
    with db.connect() as c:
        u = _user(c, 'worker_a')
        assert u['username'] == 'worker_a' and u['facility'] == 'PHC Rampur'
        try:
            _user(c, 'Worker_A')
            raise AssertionError('duplicate username allowed')
        except ServiceError as e:
            assert e.status == 409
        t = services.login(c, LoginIn(username='WORKER_A', password='secret123'), '1.1.1.1')
        assert auth.user_for_token(c, t)['id'] == u['id']
        for _ in range(8):
            try:
                services.login(c, LoginIn(username='worker_a', password='nope'), '2.2.2.2')
            except ServiceError as e:
                assert e.status in (401, 429)
        try:
            services.login(c, LoginIn(username='worker_a', password='secret123'), '2.2.2.2')
            raise AssertionError('rate limit not applied')
        except ServiceError as e:
            assert e.status == 429
        services.change_password(c, u['id'], PasswordIn(old='secret123', new='newpass99'), keep_token=t)
        assert auth.user_for_token(c, t) is not None          # current device stays logged in
        services.login(c, LoginIn(username='worker_a', password='newpass99'), '3.3.3.3')
        auth.end_session(c, t)
        assert auth.user_for_token(c, t) is None


def test_invite_code():
    old = config.INVITE_CODE
    config.INVITE_CODE = 'SIH2026'
    try:
        with db.connect() as c:
            try:
                services.register(c, RegisterIn(username='stranger', password='secret123', invite='x'))
                raise AssertionError('invite not checked')
            except ServiceError as e:
                assert e.status == 403
            services.register(c, RegisterIn(username='invited', password='secret123', invite='SIH2026'))
    finally:
        config.INVITE_CODE = old


def test_patients_and_isolation():
    with db.connect() as c:
        a, b = _user(c, 'iso_a'), _user(c, 'iso_b')
        p = _patient(c, a['id'])
        assert p['code'] == 'P0001' and p['on_insulin'] is True
        p2 = _patient(c, a['id'], code='rmp-22', name='Sita Devi', sex='female')
        assert p2['code'] == 'RMP-22'
        try:
            _patient(c, a['id'], code='RMP-22')
            raise AssertionError('duplicate code allowed')
        except ServiceError as e:
            assert e.status == 409
        assert [x['name'] for x in services.list_patients(c, a['id'], 'sita')] == ['Sita Devi']
        assert len(services.list_patients(c, a['id'], 'rampur')) == 2
        assert services.list_patients(c, b['id']) == []
        try:
            services.get_patient(c, b['id'], p['id'])
            raise AssertionError('other user can read patient')
        except ServiceError as e:
            assert e.status == 404
        up = services.update_patient(c, a['id'], p['id'], PatientUpdate(hba1c=7.2, village='Sonpur'))
        assert up['hba1c'] == 7.2 and up['village'] == 'Sonpur' and up['name'] == 'Ramesh Kumar'


def test_quality_rejects_bad_images():
    with db.connect() as c:
        u = _user(c, 'q_user')
        p = _patient(c, u['id'])
        for kw, word in ((dict(blur=True), 'blurry'), (dict(dark=True), 'dark')):
            try:
                services.create_screening(c, u['id'], p['id'], 'left', fake_fundus(1, **kw))
                raise AssertionError('bad image accepted')
            except ServiceError as e:
                assert e.status == 422 and word in e.message, e.message
                assert e.quality['ok'] is False
        try:
            services.create_screening(c, u['id'], p['id'], 'left', b'not an image')
            raise AssertionError('garbage accepted')
        except ServiceError as e:
            assert e.status == 400


def test_screening_flow_referral_review_pdf():
    with db.connect() as c:
        u = _user(c, 'flow_user')
        p = _patient(c, u['id'])
        results = []
        for seed in range(6):
            s = services.create_screening(c, u['id'], p['id'], 'left' if seed % 2 else 'right',
                                          fake_fundus(seed), symptoms='Blurred vision')
            assert len(s['probs']) == 5 and abs(sum(s['probs']) - 100) < 1.5
            assert s['severity'] == services.clinical.LABELS[s['grade']]
            assert s['quality']['ok'] and s['next_due']
            assert s['change_type'] in ('first', 'worse', 'better', 'same')
            assert (s['referral'] is not None) == (s['grade'] >= 2)
            data, mime = services.get_image(c, u['id'], s['id'], 'heatmap')
            assert mime == 'image/png'
            heat = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_UNCHANGED)
            assert heat.shape[2] == 4 and heat[..., 3].max() > 0
            data, mime = services.get_image(c, u['id'], s['id'], 'original')
            assert mime == 'image/jpeg' and len(data) < 200_000
            results.append(s)
        print('grades on synthetic images:', [r['grade'] for r in results])

        full = services.get_patient(c, u['id'], p['id'])
        assert len(full['screenings']) == 6
        open_refs = [r for r in full['referrals'] if r['status'] in ('pending', 'referred')]
        assert len(open_refs) <= 1                                # one open referral per patient

        # clinician disagrees and grades it Severe -> referral must exist
        s0 = results[0]
        rv = services.review_screening(c, u['id'], s0['id'], ReviewIn(status='disagree', grade=3,
                                                                       note='Many haemorrhages'), 'Dr. Rao')
        assert rv['final_grade'] == 3 and rv['reviewed_by'] == 'Dr. Rao'
        refs = services.list_referrals(c, u['id'], 'open')
        assert len(refs) == 1
        r = services.update_referral(c, u['id'], refs[0]['id'],
                                     ReferralUpdate(status='referred', facility='District Hospital Eye OPD',
                                                    due_date='2020-01-01'))
        assert r['status'] == 'referred'
        assert services.list_referrals(c, u['id'], 'open')[0]['overdue'] is True
        try:
            services.review_screening(c, u['id'], s0['id'], ReviewIn(status='disagree'), 'x')
            raise AssertionError('disagree without grade accepted')
        except ServiceError as e:
            assert e.status == 400

        st = services.stats(c, u['id'])
        assert st['screenings'] == 6 and st['patients'] == 1 and sum(st['per_week']) == 6
        assert st['overdue_referrals'] == 1 and sum(st['counts']) == 6

        assert len(services.list_screenings(c, u['id'], q='ramesh')) == 6
        assert all(x['grade'] >= 2 for x in services.list_screenings(c, u['id'], grade='referable'))
        assert len(services.list_screenings(c, u['id'], review='disagree')) == 1

        pdf = reports.report_for(c, u['id'], s0['id'], u)
        assert pdf[:5] == b'%PDF-' and len(pdf) > 20_000
        Path(TMP, 'sample_report.pdf').write_bytes(pdf)

        services.delete_screening(c, u['id'], results[-1]['id'])
        assert len(services.get_patient(c, u['id'], p['id'])['screenings']) == 5
        services.delete_patient(c, u['id'], p['id'])
        assert services.list_patients(c, u['id']) == []
        assert c.value('SELECT COUNT(*) AS n FROM screenings WHERE user_id = ?', (u['id'],)) == 0


def test_ai_referral_escalation():
    """Moderate result opens a routine referral; a later severe result escalates the same one."""
    real = model.predict

    def fake(probs):
        return lambda bgr: (np.array(probs, float), real(bgr)[1])
    try:
        with db.connect() as c:
            u = _user(c, 'ref_user')
            p = _patient(c, u['id'])
            model.predict = fake([.05, .1, .7, .1, .05])
            s1 = services.create_screening(c, u['id'], p['id'], 'left', fake_fundus(3))
            assert s1['grade'] == 2 and s1['referral']['urgency'] == 'routine'
            model.predict = fake([.02, .03, .1, .8, .05])
            s2 = services.create_screening(c, u['id'], p['id'], 'left', fake_fundus(4))
            assert s2['change_type'] == 'worse'
            assert s2['referral']['id'] == s1['referral']['id'] and s2['referral']['urgency'] == 'urgent'
            assert s2['referral']['due_date'] < s1['referral']['due_date']
            model.predict = fake([.45, .2, .2, .1, .05])          # unsure "No DR"
            s3 = services.create_screening(c, u['id'], p['id'], 'right', fake_fundus(5))
            assert s3['grade'] == 0 and s3['uncertain'] and len(s3['uncertain_reasons']) == 2
            assert services.stats(c, u['id'])['awaiting_review'] == 3
    finally:
        model.predict = real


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
            uid = auth.user_for_token(c, tok)['id']
            ps = services.list_patients(c, uid)
            assert sorted(p['code'] for p in ps) == ['P001', 'P002']
            p1 = next(p for p in ps if p['code'] == 'P001')
            assert p1['n_screenings'] == 2 and p1['last_grade'] == 2 and p1['open_referrals'] == 1
            s = services.get_patient(c, uid, p1['id'])['screenings'][0]
            assert s['heat_kind'] == 'blended' and s['created_at'] == '2026-01-10T09:30:00Z'
            assert reports.report_for(c, uid, s['id'], {'username': 'olduser'})[:4] == b'%PDF'
    finally:
        config.SQLITE_PATH = old


if __name__ == '__main__':
    setup_module()
    tests = [v for k, v in sorted(globals().items()) if k.startswith('test_')]
    for t in tests:
        t()
        print('PASS', t.__name__)
    print(f'all {len(tests)} tests passed · sample PDF: {TMP}/sample_report.pdf')
