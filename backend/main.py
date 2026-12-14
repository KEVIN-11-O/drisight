"""DRisight API server (FastAPI).

Run locally:   uvicorn main:app --reload --port 8000     → open http://localhost:8000
API docs:      http://localhost:8000/api/docs

All API routes live under /api. The same server also serves the website in ../frontend,
so locally one command runs everything. Online, the website is on Vercel and Vercel
forwards /api/* to this server (see frontend/vercel.json).
"""
import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, Query, Request, Response, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import BaseHTTPMiddleware

from drisight import __version__, auth, clinical, config, db, model, reports, services
from drisight.schemas import (LoginIn, PasswordConfirmIn, PasswordIn, PatientIn, PatientUpdate, ProfileIn,
                              ReferralUpdate, RegisterIn, ReminderIn, ReviewIn)
from drisight.services import ServiceError

log = logging.getLogger('drisight')
logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')

COOKIE = 'drisight_session'
CROSS_SITE = bool(config.CORS_ORIGINS)



@asynccontextmanager
async def lifespan(_app):
    db.init_db()
    t = time.time()
    model.load()
    log.info('DRisight %s ready (db=%s, model loaded in %.1fs)', __version__,
             'postgres' if config.USE_PG else 'sqlite', time.time() - t)
    yield


app = FastAPI(title='DRisight API', version=__version__, lifespan=lifespan,
              docs_url='/api/docs', redoc_url=None, openapi_url='/api/openapi.json',
              description='Explainable AI screening for diabetic retinopathy. Screening aid only.')
app.add_middleware(GZipMiddleware, minimum_size=1000)


class AlwaysFreshPages(BaseHTTPMiddleware):
    """Tell browsers to re-check website files on every visit (cheap: unchanged files return 304),
    so users always get the latest version right after a deploy."""
    async def dispatch(self, request, call_next):
        response = await call_next(request)
        if not request.url.path.startswith('/api/'):
            response.headers['Cache-Control'] = 'no-cache'
        return response


app.add_middleware(AlwaysFreshPages)
if CROSS_SITE:
    app.add_middleware(CORSMiddleware, allow_origins=config.CORS_ORIGINS, allow_credentials=True,
                       allow_methods=['*'], allow_headers=['*'])


# ---------------------------------------------------------------- errors
@app.exception_handler(ServiceError)
def service_error(_, e: ServiceError):
    body = {'detail': e.message}
    if getattr(e, 'code', None):
        body['code'] = e.code
    if getattr(e, 'quality', None):
        body['quality'] = e.quality
    return JSONResponse(body, status_code=e.status)


@app.exception_handler(RequestValidationError)
def validation_error(_, e: RequestValidationError):
    first = e.errors()[0] if e.errors() else {}
    field = '.'.join(str(x) for x in first.get('loc', [])[1:]) or 'input'
    msg = first.get('msg', 'Invalid input')
    return JSONResponse({'detail': f'{field.replace("_", " ").capitalize()}: {msg}', 'errors': e.errors()},
                        status_code=422)


# ---------------------------------------------------------------- auth helpers
def conn():
    with db.connect() as c:
        yield c


def current_user(request: Request, c=Depends(conn)):
    user = auth.user_for_token(c, request.cookies.get(COOKIE))
    if user is None:
        raise ServiceError(401, 'Please log in.')
    return user


def set_cookie(request: Request, response: Response, token: str):
    https = request.headers.get('x-forwarded-proto', request.url.scheme) == 'https'
    response.set_cookie(COOKIE, token, httponly=True, path='/',
                        samesite='none' if CROSS_SITE else 'lax', secure=https or CROSS_SITE,
                        max_age=60 * 60 * 24 * config.SESSION_DAYS)


def client_ip(request: Request):
    fwd = request.headers.get('x-forwarded-for', '')
    return fwd.split(',')[0].strip() if fwd else (request.client.host if request.client else '')


# ---------------------------------------------------------------- public
@app.get('/api/health', tags=['system'])
def health(c=Depends(conn)):
    c.value('SELECT 1 AS ok')
    return {'ok': True, 'version': __version__, 'db': 'postgres' if config.USE_PG else 'sqlite'}


@app.get('/api/config', tags=['system'])
def get_config():
    return {'invite_required': bool(config.INVITE_CODE), 'labels': clinical.LABELS,
            'symptoms': clinical.SYMPTOMS, 'max_upload_mb': config.MAX_UPLOAD_MB, 'version': __version__}


# ---------------------------------------------------------------- accounts
@app.post('/api/auth/register', tags=['auth'], status_code=201)
def register(body: RegisterIn, request: Request, response: Response, c=Depends(conn)):
    set_cookie(request, response, services.register(c, body))
    return {'ok': True}


@app.post('/api/auth/login', tags=['auth'])
def login(body: LoginIn, request: Request, response: Response, c=Depends(conn)):
    set_cookie(request, response, services.login(c, body, client_ip(request)))
    return {'ok': True}


@app.post('/api/auth/logout', tags=['auth'])
def logout(request: Request, response: Response, c=Depends(conn)):
    auth.end_session(c, request.cookies.get(COOKIE))
    response.delete_cookie(COOKIE, path='/')
    return {'ok': True}


@app.get('/api/auth/me', tags=['auth'])
def me(user=Depends(current_user)):
    return user


@app.patch('/api/auth/me', tags=['auth'])
def update_me(body: ProfileIn, user=Depends(current_user), c=Depends(conn)):
    return services.update_profile(c, user, body)


@app.post('/api/auth/password', tags=['auth'])
def change_password(body: PasswordIn, request: Request, user=Depends(current_user), c=Depends(conn)):
    services.change_password(c, user, body, keep_token=request.cookies.get(COOKIE))
    return {'ok': True}


@app.post('/api/auth/reactivate', tags=['auth'])
def reactivate(body: LoginIn, request: Request, response: Response, c=Depends(conn)):
    set_cookie(request, response, services.reactivate(c, body, client_ip(request)))
    return {'ok': True}


@app.post('/api/auth/deactivate', tags=['auth'])
def deactivate(body: PasswordConfirmIn, response: Response, user=Depends(current_user), c=Depends(conn)):
    services.deactivate(c, user, body.password)
    response.delete_cookie(COOKIE, path='/')
    return {'ok': True}


@app.get('/api/auth/avatar', tags=['auth'])
def get_avatar(user=Depends(current_user), c=Depends(conn)):
    return Response(services.get_avatar(c, user), media_type='image/jpeg',
                    headers={'Cache-Control': 'private, max-age=31536000'})


@app.post('/api/auth/avatar', tags=['auth'])
def set_avatar(file: UploadFile = File(...), user=Depends(current_user), c=Depends(conn)):
    services.set_avatar(c, user, file.file.read(services.AVATAR_MAX_MB * 1024 * 1024 + 1))
    return auth.user_for_token_by_id(c, user['id'])


@app.delete('/api/auth/avatar', tags=['auth'])
def remove_avatar(user=Depends(current_user), c=Depends(conn)):
    services.remove_avatar(c, user)
    return auth.user_for_token_by_id(c, user['id'])


# ---------------------------------------------------------------- patients
@app.get('/api/patients', tags=['patients'])
def list_patients(q: str = '', due: bool = False, user=Depends(current_user), c=Depends(conn)):
    return services.list_patients(c, user, q, due)


@app.post('/api/patients', tags=['patients'], status_code=201)
def create_patient(body: PatientIn, user=Depends(current_user), c=Depends(conn)):
    return services.create_patient(c, user, body)


@app.get('/api/patients/{pid}', tags=['patients'])
def get_patient(pid: int, user=Depends(current_user), c=Depends(conn)):
    return services.get_patient(c, user, pid)


@app.get('/api/patients/{pid}/risk', tags=['patients'])
def patient_risk(pid: int, user=Depends(current_user), c=Depends(conn)):
    return services.patient_risk(c, user, pid)


@app.patch('/api/patients/{pid}', tags=['patients'])
def update_patient(pid: int, body: PatientUpdate, user=Depends(current_user), c=Depends(conn)):
    return services.update_patient(c, user, pid, body)


@app.delete('/api/patients/{pid}', tags=['patients'])
def delete_patient(pid: int, user=Depends(current_user), c=Depends(conn)):
    services.delete_patient(c, user, pid)
    return {'ok': True}


# ---------------------------------------------------------------- screenings
@app.post('/api/screenings', tags=['screenings'], status_code=201)
def create_screening(file: UploadFile = File(...), patient_id: int = Form(...),
                     eye: str = Form('unspecified'), symptoms: str = Form(''), notes: str = Form(''),
                     hba1c: str = Form(''), rbs: str = Form(''), bp_sys: str = Form(''), bp_dia: str = Form(''),
                     user=Depends(current_user), c=Depends(conn)):
    # plain `def` so the model runs in a worker thread and doesn't block other requests
    data = file.file.read(int(config.MAX_UPLOAD_MB * 1024 * 1024) + 1)
    vitals = {'hba1c': hba1c, 'rbs': rbs, 'bp_sys': bp_sys, 'bp_dia': bp_dia}
    return services.create_screening(c, user, patient_id, eye, data, symptoms, notes, vitals)


@app.get('/api/screenings', tags=['screenings'])
def list_screenings(q: str = '', grade: str = '', review: str = '', limit: int = Query(300, le=1000),
                    user=Depends(current_user), c=Depends(conn)):
    return services.list_screenings(c, user, q, grade, review, limit)


@app.get('/api/review-queue', tags=['screenings'])
def review_queue(user=Depends(current_user), c=Depends(conn)):
    return services.review_queue(c, user)


@app.get('/api/screenings/{sid}', tags=['screenings'])
def get_screening(sid: int, user=Depends(current_user), c=Depends(conn)):
    return services.get_screening(c, user, sid)


@app.get('/api/screenings/{sid}/image/{kind}', tags=['screenings'])
def get_image(sid: int, kind: str, user=Depends(current_user), c=Depends(conn)):
    data, mime = services.get_image(c, user, sid, kind)
    return Response(data, media_type=mime, headers={'Cache-Control': 'private, max-age=86400'})


@app.get('/api/screenings/{sid}/report.pdf', tags=['screenings'])
def get_report(sid: int, user=Depends(current_user), c=Depends(conn)):
    pdf = reports.report_for(c, user, sid)
    return Response(pdf, media_type='application/pdf',
                    headers={'Content-Disposition': f'inline; filename="DRisight_report_{sid}.pdf"'})


@app.post('/api/screenings/{sid}/review', tags=['screenings'])
def review(sid: int, body: ReviewIn, user=Depends(current_user), c=Depends(conn)):
    return services.review_screening(c, user, sid, body, user.get('full_name') or user['username'])


@app.delete('/api/screenings/{sid}', tags=['screenings'])
def delete_screening(sid: int, user=Depends(current_user), c=Depends(conn)):
    services.delete_screening(c, user, sid)
    return {'ok': True}


# ---------------------------------------------------------------- referrals, reminders, dashboard
@app.get('/api/referrals', tags=['referrals'])
def list_referrals(status: str = 'open', user=Depends(current_user), c=Depends(conn)):
    return services.list_referrals(c, user, status)


@app.patch('/api/referrals/{rid}', tags=['referrals'])
def update_referral(rid: int, body: ReferralUpdate, user=Depends(current_user), c=Depends(conn)):
    return services.update_referral(c, user, rid, body)


@app.get('/api/reminders', tags=['reminders'])
def due_reminders(days: int = Query(7, ge=0, le=60), user=Depends(current_user), c=Depends(conn)):
    return services.due_reminders(c, user, days)


@app.post('/api/reminders', tags=['reminders'], status_code=201)
def log_reminder(body: ReminderIn, user=Depends(current_user), c=Depends(conn)):
    return services.log_reminder(c, user, body)


@app.get('/api/stats', tags=['dashboard'])
def stats(user=Depends(current_user), c=Depends(conn)):
    return services.stats(c, user)


@app.get('/api/library', tags=['knowledge'])
def library():
    return services.library()


# ---------------------------------------------------------------- website (local / single-server mode)
FRONT = Path(config.FRONTEND_DIR) if config.FRONTEND_DIR else None
if FRONT and FRONT.is_dir():
    @app.get('/', include_in_schema=False)
    def home():
        return FileResponse(FRONT / 'index.html')

    @app.get('/login', include_in_schema=False)
    def login_page():
        return FileResponse(FRONT / 'login.html')

    @app.get('/app', include_in_schema=False)
    def app_page():
        return FileResponse(FRONT / 'app.html')

    app.mount('/', StaticFiles(directory=FRONT, html=True), name='site')
else:
    @app.get('/', include_in_schema=False)
    def root():
        return RedirectResponse('/api/docs')
