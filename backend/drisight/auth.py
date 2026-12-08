"""Passwords, sessions and a small login rate limiter."""
import hashlib
import hmac
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone

from . import config
from .db import utcnow

ITERATIONS = 200_000


def hash_pw(pw, salt=None):
    salt = salt or secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac('sha256', pw.encode(), bytes.fromhex(salt), ITERATIONS).hex()
    return f'{salt}${h}'


def check_pw(pw, stored):
    try:
        salt, h = stored.split('$')
    except (ValueError, AttributeError):
        return False
    return hmac.compare_digest(hash_pw(pw, salt).split('$')[1], h)


def _token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(c, user_id):
    """Store a new session and return the raw token (only its hash is stored)."""
    token = secrets.token_urlsafe(32)
    expires = (datetime.now(timezone.utc) + timedelta(days=config.SESSION_DAYS)).strftime('%Y-%m-%dT%H:%M:%SZ')
    c.exec('DELETE FROM sessions WHERE expires_at < ?', (utcnow(),))
    c.exec('INSERT INTO sessions (token_hash, user_id, created_at, expires_at) VALUES (?,?,?,?)',
           (_token_hash(token), user_id, utcnow(), expires))
    return token


def user_for_token(c, token):
    if not token:
        return None
    u = c.one('SELECT u.id, u.username, u.full_name, u.facility, u.created_at, u.clinic_id, u.role, '
              'u.status_changed_at, u.avatar_updated, CASE WHEN u.avatar IS NULL THEN 0 ELSE 1 END AS has_avatar '
              'FROM sessions s JOIN users u ON u.id = s.user_id '
              'WHERE s.token_hash = ? AND s.expires_at > ? AND COALESCE(u.active, 1) = 1',
              (_token_hash(token), utcnow()))
    if u is None:
        return None
    u['role'] = 'doctor' if (u.get('role') or 'admin') == 'admin' else u['role']   # v2 accounts -> doctor
    u['is_doctor'] = u['role'] == 'doctor'
    u['has_avatar'] = bool(u['has_avatar'])
    u['active'] = True
    return u


def user_for_token_by_id(c, uid):
    """Same shape as user_for_token, for returning the updated profile."""
    u = c.one('SELECT id, username, full_name, facility, created_at, clinic_id, role, status_changed_at, avatar_updated, '
              'CASE WHEN avatar IS NULL THEN 0 ELSE 1 END AS has_avatar FROM users WHERE id = ?', (uid,))
    u['role'] = 'doctor' if (u.get('role') or 'admin') == 'admin' else u['role']
    u['is_doctor'] = u['role'] == 'doctor'
    u['has_avatar'] = bool(u['has_avatar'])
    u['active'] = True
    return u


def end_session(c, token):
    if token:
        c.exec('DELETE FROM sessions WHERE token_hash = ?', (_token_hash(token),))


class RateLimiter:
    """Max `limit` failed attempts per key in `window` seconds (in memory, per server)."""

    def __init__(self, limit=8, window=600):
        self.limit, self.window = limit, window
        self.hits = {}
        self.lock = threading.Lock()

    def _clean(self, key, now):
        self.hits[key] = [t for t in self.hits.get(key, []) if now - t < self.window]

    def blocked(self, key):
        with self.lock:
            self._clean(key, time.time())
            return len(self.hits[key]) >= self.limit

    def fail(self, key):
        with self.lock:
            now = time.time()
            self._clean(key, now)
            self.hits[key].append(now)

    def reset(self, key):
        with self.lock:
            self.hits.pop(key, None)


login_limiter = RateLimiter()
