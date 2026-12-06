"""All settings come from environment variables so the same code runs locally and online.

Local laptop:  nothing to set. SQLite file drisight.db is used.
Online:        set DATABASE_URL to a Postgres connection string (e.g. from Neon).
"""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent          # backend/


def _env(name, default=''):
    return os.environ.get(name, default).strip()


DATABASE_URL = _env('DATABASE_URL')
USE_PG = DATABASE_URL.startswith(('postgres://', 'postgresql://'))
SQLITE_PATH = _env('SQLITE_PATH', str(BASE_DIR / 'drisight.db'))

# If set, people need this code to create an account (stops strangers signing up).
INVITE_CODE = _env('INVITE_CODE')

SESSION_DAYS = int(_env('SESSION_DAYS', '7'))
MAX_UPLOAD_MB = float(_env('MAX_UPLOAD_MB', '10'))

MODEL_DIR = Path(_env('MODEL_DIR', str(BASE_DIR / 'model')))

# Folder with the website files. The backend serves them too, so one
# `uvicorn main:app` gives you the whole site locally. Set to '' to disable.
FRONTEND_DIR = _env('FRONTEND_DIR', str(BASE_DIR.parent / 'frontend'))

# Only needed if the frontend calls the backend on a different domain directly
# (not needed with the Vercel rewrite proxy). Comma separated, e.g.
# CORS_ORIGINS=https://drisight.vercel.app
CORS_ORIGINS = [o.strip() for o in _env('CORS_ORIGINS').split(',') if o.strip()]
