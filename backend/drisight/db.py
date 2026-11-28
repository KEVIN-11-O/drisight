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
SCHEMA_VERSION = 2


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
    '''CREATE TABLE IF NOT EXISTS users (
        id {pk},
        username TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        full_name TEXT,
        facility TEXT,
        created_at TEXT)''',
    '''CREATE TABLE IF NOT EXISTS sessions (
        token_hash TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        created_at TEXT,
        expires_at TEXT)''',
    '''CREATE TABLE IF NOT EXISTS patients (
        id {pk},
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        code TEXT NOT NULL,
        name TEXT NOT NULL,
        age INTEGER,
        sex TEXT,
        phone TEXT,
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
        updated_at TEXT,
        UNIQUE (user_id, code))''',
    '''CREATE TABLE IF NOT EXISTS screenings (
        id {pk},
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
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
        orig_img {blob},
        heat_img {blob},
        heat_kind TEXT,
        review_status TEXT DEFAULT 'pending',
        review_grade INTEGER,
        review_note TEXT,
        reviewed_by TEXT,
        reviewed_at TEXT)''',
    '''CREATE TABLE IF NOT EXISTS referrals (
        id {pk},
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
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
    'CREATE INDEX IF NOT EXISTS idx_patients_user ON patients(user_id)',
    'CREATE INDEX IF NOT EXISTS idx_screenings_user ON screenings(user_id, created_at)',
    'CREATE INDEX IF NOT EXISTS idx_screenings_patient ON screenings(patient_id)',
    'CREATE INDEX IF NOT EXISTS idx_referrals_user ON referrals(user_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id)',
]


def schema_sql(pg):
    t = ({'pk': 'SERIAL PRIMARY KEY', 'blob': 'BYTEA', 'real': 'DOUBLE PRECISION'} if pg else
         {'pk': 'INTEGER PRIMARY KEY AUTOINCREMENT', 'blob': 'BLOB', 'real': 'REAL'})
    return [s.format(**t) for s in SCHEMA]


def init_db():
    """Create tables, and upgrade a database made by the first DRisight version."""
    with connect() as c:
        legacy = c.table_exists('screenings') and 'name' in c.columns('screenings')
        if legacy:
            c.exec('ALTER TABLE screenings RENAME TO legacy_screenings')
        if c.table_exists('sessions') and 'token_hash' not in c.columns('sessions'):
            c.exec('DROP TABLE sessions')          # old sessions: everyone logs in again
        if c.table_exists('users'):
            cols = c.columns('users')
            for col in ('full_name', 'facility'):
                if col not in cols:
                    c.exec(f'ALTER TABLE users ADD COLUMN {col} TEXT')
        for stmt in schema_sql(c.pg):
            c.exec(stmt)
        if legacy:
            _import_legacy(c)
        if c.one("SELECT value FROM meta WHERE key = 'schema_version'") is None:
            c.exec("INSERT INTO meta (key, value) VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))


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
