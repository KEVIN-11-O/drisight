"""Database layer. Works with SQLite (local) and PostgreSQL (online) using the same SQL.

Write queries with '?' placeholders; they are converted to '%s' for Postgres.
Use it like:

    with connect() as c:
        rows = c.all('SELECT * FROM patients WHERE user_id = ?', (uid,))

Everything inside one `with connect()` block is one transaction: it is committed
at the end, or rolled back if an error happens.
"""
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from . import config

if config.USE_PG:
    import psycopg
    from psycopg.rows import dict_row
    try:
        from psycopg_pool import ConnectionPool
    except ImportError:          # pool is optional
        ConnectionPool = None
else:
    psycopg = None
    ConnectionPool = None

_pool = None
SCHEMA_VERSION = 3


# ---------------------------------------------------------------- time helpers
def utcnow():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def today():
    return datetime.now(timezone.utc).date()


def days_from_now(days):
    return (today() + timedelta(days=days)).isoformat()


# ---------------------------------------------------------------- connection
def _fix(v):
    return bytes(v) if isinstance(v, memoryview) else v


class Conn:
    def __init__(self, raw, pg):
        self.raw = raw
        self.pg = pg

    def _sql(self, sql):
        return sql.replace('?', '%s') if self.pg else sql

    def _cur(self, sql, params):
        return self.raw.execute(self._sql(sql), tuple(params))

    def all(self, sql, params=()):
        return [{k: _fix(v) for k, v in dict(r).items()} for r in self._cur(sql, params).fetchall()]

    def one(self, sql, params=()):
        r = self._cur(sql, params).fetchone()
        return {k: _fix(v) for k, v in dict(r).items()} if r else None

    def value(self, sql, params=()):
        r = self.one(sql, params)
        return next(iter(r.values())) if r else None

    def exec(self, sql, params=()):
        return self._cur(sql, params).rowcount

    def insert(self, sql, params=()):
        """Run an INSERT and return the new row id."""
        return self.one(sql + ' RETURNING id', params)['id']

    # schema introspection
    def table_exists(self, name):
        if self.pg:
            sql = ('SELECT table_name FROM information_schema.tables '
                   'WHERE table_schema = current_schema() AND table_name = ?')
        else:
            sql = "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?"
        return self.one(sql, (name,)) is not None

    def columns(self, table):
        if self.pg:
            rows = self.all('SELECT column_name AS name FROM information_schema.columns '
                            'WHERE table_schema = current_schema() AND table_name = ?', (table,))
        else:
            rows = self.all(f'PRAGMA table_info({table})')
        return {r['name'] for r in rows}


def _get_pool():
    global _pool
    if _pool is None:
        _pool = ConnectionPool(
            config.DATABASE_URL, min_size=0, max_size=5, open=True,
            # prepare_threshold=None keeps it working behind PgBouncer (Neon's pooled URL)
            kwargs={'row_factory': dict_row, 'prepare_threshold': None},
            check=ConnectionPool.check_connection,
        )
    return _pool


@contextmanager
def connect():
    if config.USE_PG:
        if ConnectionPool is not None:
            with _get_pool().connection() as raw:        # commits / rolls back for us
                yield Conn(raw, True)
        else:
            with psycopg.connect(config.DATABASE_URL, row_factory=dict_row,
                                 prepare_threshold=None) as raw:
                yield Conn(raw, True)
        return

    raw = sqlite3.connect(config.SQLITE_PATH, timeout=15, check_same_thread=False)
    raw.row_factory = sqlite3.Row
    raw.execute('PRAGMA foreign_keys = ON')
    try:
        yield Conn(raw, False)
        raw.commit()
    except Exception:
        raw.rollback()
        raise
    finally:
        raw.close()


# ---------------------------------------------------------------- schema
SCHEMA = [
    '''CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)''',
    '''CREATE TABLE IF NOT EXISTS clinics (
        id {pk},
        name TEXT NOT NULL,
        join_code TEXT UNIQUE NOT NULL,
        created_at TEXT)''',
    '''CREATE TABLE IF NOT EXISTS users (
        id {pk},
        username TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        full_name TEXT,
        facility TEXT,
        clinic_id INTEGER REFERENCES clinics(id),
        role TEXT DEFAULT 'admin',
        active INTEGER DEFAULT 1,
        status_changed_at TEXT,
        avatar {blob},
        avatar_updated TEXT,
        created_at TEXT)''',
    '''CREATE TABLE IF NOT EXISTS sessions (
        token_hash TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        created_at TEXT,
        expires_at TEXT)''',
    '''CREATE TABLE IF NOT EXISTS patients (
        id {pk},
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        clinic_id INTEGER REFERENCES clinics(id),
        code TEXT NOT NULL,
        name TEXT NOT NULL,
        dob TEXT,
        age INTEGER,
        gender TEXT,
        sex TEXT,
        phone TEXT,
        address TEXT,
        village TEXT,
        district TEXT,
        diabetes_type TEXT,
        diabetes_years {real},
        hba1c {real},
        on_insulin INTEGER DEFAULT 0,
        hypertension INTEGER DEFAULT 0,
        prev_dr TEXT,
        notes TEXT,
        created_at TEXT,
        updated_at TEXT)''',
    '''CREATE TABLE IF NOT EXISTS screenings (
        id {pk},
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        clinic_id INTEGER REFERENCES clinics(id),
        patient_id INTEGER NOT NULL REFERENCES patients(id) ON DELETE CASCADE,
        created_at TEXT,
        eye TEXT,
        grade INTEGER,
        severity TEXT,
        confidence {real},
        probs TEXT,
        referable_prob {real},
        uncertain INTEGER DEFAULT 0,
        advice TEXT,
        next_due TEXT,
        quality TEXT,
        symptoms TEXT,
        notes TEXT,
        hba1c {real},
        rbs {real},
        bp_sys INTEGER,
        bp_dia INTEGER,
        analysis TEXT,
        orig_img {blob},
        heat_img {blob},
        annot_img {blob},
        heat_kind TEXT,
        review_status TEXT DEFAULT 'pending',
        review_grade INTEGER,
        review_note TEXT,
        reviewed_by TEXT,
        reviewed_at TEXT)''',
    '''CREATE TABLE IF NOT EXISTS referrals (
        id {pk},
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        clinic_id INTEGER REFERENCES clinics(id),
        patient_id INTEGER NOT NULL REFERENCES patients(id) ON DELETE CASCADE,
        screening_id INTEGER REFERENCES screenings(id) ON DELETE CASCADE,
        status TEXT DEFAULT 'pending',
        urgency TEXT,
        facility TEXT,
        due_date TEXT,
        notes TEXT,
        outcome TEXT,
        created_at TEXT,
        updated_at TEXT)''',
    '''CREATE TABLE IF NOT EXISTS reminders (
        id {pk},
        clinic_id INTEGER REFERENCES clinics(id),
        patient_id INTEGER NOT NULL REFERENCES patients(id) ON DELETE CASCADE,
        user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        channel TEXT,
        language TEXT,
        kind TEXT,
        created_at TEXT)''',
]

INDEXES = [
    'CREATE INDEX IF NOT EXISTS idx_patients_clinic ON patients(clinic_id)',
    'CREATE INDEX IF NOT EXISTS idx_screenings_clinic ON screenings(clinic_id, created_at)',
    'CREATE INDEX IF NOT EXISTS idx_screenings_patient ON screenings(patient_id)',
    'CREATE INDEX IF NOT EXISTS idx_referrals_clinic ON referrals(clinic_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_reminders_patient ON reminders(patient_id)',
    'CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id)',
    'CREATE INDEX IF NOT EXISTS idx_users_clinic ON users(clinic_id)',
]

# columns added after a table first existed (v2 -> v3); added automatically if missing
ADDED_COLUMNS = {
    'users': {'full_name': 'TEXT', 'facility': 'TEXT', 'clinic_id': 'INTEGER', 'role': "TEXT DEFAULT 'admin'",
              'active': 'INTEGER DEFAULT 1', 'status_changed_at': 'TEXT', 'avatar': '{blob}', 'avatar_updated': 'TEXT'},
    'patients': {'clinic_id': 'INTEGER', 'dob': 'TEXT', 'gender': 'TEXT', 'address': 'TEXT'},
    'screenings': {'clinic_id': 'INTEGER', 'hba1c': '{real}', 'rbs': '{real}', 'bp_sys': 'INTEGER',
                   'bp_dia': 'INTEGER', 'analysis': 'TEXT', 'annot_img': '{blob}'},
    'referrals': {'clinic_id': 'INTEGER'},
}


def _types(pg):
    return ({'pk': 'SERIAL PRIMARY KEY', 'blob': 'BYTEA', 'real': 'DOUBLE PRECISION'} if pg else
            {'pk': 'INTEGER PRIMARY KEY AUTOINCREMENT', 'blob': 'BLOB', 'real': 'REAL'})


def schema_sql(pg):
    return [s.format(**_types(pg)) for s in SCHEMA]


def new_join_code(c):
    import secrets
    alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'
    while True:
        code = ''.join(secrets.choice(alphabet) for _ in range(6))
        if not c.one('SELECT id FROM clinics WHERE join_code = ?', (code,)):
            return code


def init_db():
    """Create tables, and upgrade databases made by earlier DRisight versions (v1, v2)."""
    with connect() as c:
        legacy = c.table_exists('screenings') and 'name' in c.columns('screenings')
        if legacy:
            c.exec('ALTER TABLE screenings RENAME TO legacy_screenings')
        if c.table_exists('sessions') and 'token_hash' not in c.columns('sessions'):
            c.exec('DROP TABLE sessions')          # old sessions: everyone logs in again
        for stmt in schema_sql(c.pg):
            c.exec(stmt)
        t = _types(c.pg)
        for table, cols in ADDED_COLUMNS.items():
            have = c.columns(table)
            for col, typ in cols.items():
                if col not in have:
                    c.exec(f'ALTER TABLE {table} ADD COLUMN {col} {typ.format(**t)}')
        for stmt in INDEXES:
            c.exec(stmt)
        if legacy:
            _import_legacy(c)
        _backfill_v3(c)
        row = c.one("SELECT value FROM meta WHERE key = 'schema_version'")
        if row is None:
            c.exec("INSERT INTO meta (key, value) VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))
        elif row['value'] != str(SCHEMA_VERSION):
            c.exec("UPDATE meta SET value = ? WHERE key = 'schema_version'", (str(SCHEMA_VERSION),))


def _backfill_v3(c):
    """Give every pre-v3 account its own clinic (as admin) and move its records into it."""
    for u in c.all('SELECT id, username, full_name, facility FROM users WHERE clinic_id IS NULL'):
        name = u['username']
        cid = c.insert('INSERT INTO clinics (name, join_code, created_at) VALUES (?,?,?)',
                       (name, new_join_code(c), utcnow()))
        c.exec("UPDATE users SET clinic_id = ?, role = 'admin', active = 1 WHERE id = ?", (cid, u['id']))
    for table in ('patients', 'screenings', 'referrals'):
        c.exec(f'UPDATE {table} SET clinic_id = (SELECT clinic_id FROM users WHERE users.id = {table}.user_id) '
               'WHERE clinic_id IS NULL')
    c.exec('UPDATE patients SET gender = sex WHERE gender IS NULL AND sex IS NOT NULL')
    c.exec('UPDATE patients SET address = village WHERE address IS NULL AND village IS NOT NULL')
    c.exec("UPDATE users SET role = 'admin' WHERE role IS NULL")
    c.exec('UPDATE users SET active = 1 WHERE active IS NULL')


def _import_legacy(c):
    """Copy screenings from the v1 table (one row = patient + result) into the new tables."""
    from . import clinical
    rows = c.all('SELECT * FROM legacy_screenings ORDER BY id')
    user_ids = {r['id'] for r in c.all('SELECT id FROM users')}
    patients = {}
    for r in rows:
        uid = r.get('user_id')
        if uid not in user_ids:
            continue
        code = (r.get('patient_id') or f"LEGACY-{r['id']}").strip().upper()
        key = (uid, code)
        ts = _legacy_ts(r.get('created_at'))
        if key not in patients:
            existing = c.one('SELECT id FROM patients WHERE user_id = ? AND code = ?', key)
            patients[key] = existing['id'] if existing else c.insert(
                'INSERT INTO patients (user_id, code, name, age, diabetes_years, created_at, updated_at) '
                'VALUES (?,?,?,?,?,?,?)',
                (uid, code, r.get('name') or code, r.get('age'), r.get('diabetes_years'), ts, ts))
        pid = patients[key]
        c.exec('UPDATE patients SET name = ?, age = ?, diabetes_years = ?, updated_at = ? WHERE id = ?',
               (r.get('name') or code, r.get('age'), r.get('diabetes_years'), ts, pid))
        grade = int(r['grade']) if r.get('grade') is not None else 0
        probs = json.loads(r['probs']) if r.get('probs') else [0, 0, 0, 0, 0]
        ref_p = round(sum(probs[2:]), 1)
        sid = c.insert(
            'INSERT INTO screenings (user_id, patient_id, created_at, eye, grade, severity, confidence, '
            'probs, referable_prob, uncertain, advice, next_due, quality, orig_img, heat_img, heat_kind, '
            "review_status) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'pending')",
            (uid, pid, ts, 'unspecified', grade, clinical.LABELS[grade], r.get('confidence'),
             json.dumps(probs), ref_p, 0, clinical.ADVICE[grade],
             _plus_days(ts, clinical.RESCREEN_DAYS[grade]), None,
             r.get('orig_png'), r.get('heat_png'), 'blended'))
        if grade >= 2:
            c.exec('INSERT INTO referrals (user_id, patient_id, screening_id, status, urgency, due_date, '
                   'created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)',
                   (uid, pid, sid, 'pending', clinical.URGENCY[grade],
                    _plus_days(ts, clinical.REFERRAL_DAYS[grade]), ts, ts))


def _legacy_ts(s):
    try:
        return datetime.strptime(s, '%Y-%m-%d %H:%M').strftime('%Y-%m-%dT%H:%M:00Z')
    except (TypeError, ValueError):
        return utcnow()


def _plus_days(ts, days):
    return (datetime.strptime(ts[:10], '%Y-%m-%d').date() + timedelta(days=days)).isoformat()
