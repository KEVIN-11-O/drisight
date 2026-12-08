# DRisight v2.1

**Explainable AI screening for diabetic retinopathy in rural India** (Smart India Hackathon, problem SIH26038)

DRisight helps frontline health workers grade diabetic retinopathy from a fundus photo, see *why* the AI decided (Grad-CAM heatmap), and refer patients who need an ophthalmologist. Every screening is saved to a patient record, so changes can be tracked across visits.

> ⚠️ Student prototype. The model has not been clinically validated. Use public research images or test data only.

---

## What's in it

| Area | What it does |
|---|---|
| **Website** | Public landing page with an interactive explainability demo, login and registration, and a dashboard that works on phones. |
| **Patients** | Register patients (age, sex, diabetes type and duration, HbA1c, insulin, BP, earlier DR, village, phone). Search, edit, delete. |
| **Screening** | Upload a photo per eye. An **image quality gate** rejects blurry, dark or badly framed images. **5-grade classification** (EfficientNet-B0 via ONNX Runtime). The photo is resized on the phone before upload, for weak connections. |
| **Explainable AI** | Grad-CAM computed exactly in NumPy (no PyTorch on the server), saved as a transparent overlay with an adjustable strength slider. |
| **Safety flags** | Low confidence, or a hidden referable probability (an AI "No DR" that still puts ≥35% on grades 2–4), is flagged for clinician review. |
| **Clinician review** | A doctor confirms or regrades the result. A regrade updates the referral and the next screening date. |
| **Referrals** | Opened automatically for moderate DR or worse, with urgency (routine / urgent / immediate) and a due date. One open referral per patient, escalated if the patient gets worse. Overdue alerts. Tracks the specialist's findings. |
| **Progression** | Per-eye timeline, plus "worsened / improved / no change since last visit". |
| **Reports** | One-page PDF with the image, heatmap, probabilities, review, referral and history. |
| **Dashboard** | Totals, results by grade, screenings per week, and a "needs attention" list. |
| **Security** | PBKDF2 password hashing, hashed session tokens in HttpOnly cookies, session expiry, login rate limiting, an optional invite code, and per-user data isolation. |

## What's new in v2.1

| Module | What it does |
|---|---|
| **Roles** | Sign-up asks *Health worker* or *Doctor* (changeable in Account). Each account is private: it sees only its own patients. |
| **Doctor review queue** | Unreviewed results sorted by urgency (severe → referable → uncertain). Doctors review under their own name; health workers can record a doctor's review by entering the doctor's name. |
| **Second opinions** | Every photo is checked by (1) the AI model, (2) a stability re-test on 4 altered copies of the photo, (3) an independent lesion analysis (image processing, no AI). Disagreement flags the result for review. |
| **Explained images** | Three panels (photo, Grad-CAM heatmap, annotated findings with optic disc and macula labelled), colour key and a plain-language summary. Click to zoom. |
| **Evidence panel** | For each grade, figures from several published studies (ETDRS, UK EMR, DRCR Protocol AA, SMART-India, DCCT, UKPDS, WESDR) side by side, each with a clickable source link. |
| **Reference retinas** | The patient's photo next to public-domain photos of a healthy retina and proliferative DR (Wikimedia Commons / National Eye Institute). |
| **Personal risk calculator** | Points score from current stage, diabetes duration, HbA1c, blood pressure, insulin use and diabetes type, with cited reasons and what would lower the risk. Educational, not validated. |
| **Visit vitals** | HbA1c, blood sugar and blood pressure recorded at each visit and charted over time. |
| **Follow-up reminders** | Patients due for re-screening or a referral visit, with one-tap WhatsApp/SMS messages in English or Hindi; reminders are logged. |
| **Camera scan** | Live camera capture in the browser (for a smartphone fundus adapter or a USB fundus camera) with real-time focus, light and framing checks and optional auto-capture. Requires https. |
| **Multi-page PDF report** | Summary, explained images, reference comparison, evidence and risk profile, and the full visit history with observations, a trend chart and past photos. |
| **Patient details** | Date of birth (age is calculated), gender, address. |
| **Profile picture** | Optional; add at sign-up or in Account (cropped to a square, stored in the database). |
| **Account status** | Accounts are never deleted. *Deactivate* signs the user out and keeps every record; logging in again offers *Reactivate*. |

Upgrading: the backend upgrades the database automatically on start (schema v3). Existing accounts keep their patients and start with the Doctor role; `sex`/`village` are copied to `gender`/`address`.

New API routes: `/api/auth/avatar` (GET/POST/DELETE), `/api/auth/deactivate`, `/api/auth/reactivate`, `/api/review-queue`, `/api/patients/{id}/risk`, `/api/reminders`, `/api/library`, `/api/screenings/{id}/image/annotated`. Registration takes `role: "health_worker" | "doctor"`.

## Architecture (all free tiers)

```
  Browser (phone / laptop)
        │  https://your-site.vercel.app
        ▼
  ┌──────────────┐  /api/* is forwarded (same domain, so cookies just work)
  │   Vercel     │ ─────────────────────────────────────────┐
  │ static site  │                                          ▼
  │ frontend/    │                              ┌──────────────────────┐
  └──────────────┘                              │  Render (free)       │
                                                │  FastAPI + ONNX      │
                                                │  backend/            │
                                                └──────────┬───────────┘
                                                           │ DATABASE_URL
                                                           ▼
                                                ┌──────────────────────┐
                                                │  Neon Postgres (free)│
                                                └──────────────────────┘
```

Why this split: Vercel serves the website fast and for free, but a Python ML API doesn't fit well in its serverless functions (package size, cold starts, read-only disk). Render runs the API as a normal server. Neon keeps the data, because Render's free disk is wiped on every restart and Render's free Postgres expires after 30 days.

## Project structure

```
drisight/
├── frontend/              ← deploy to Vercel (Root Directory = frontend)
│   ├── index.html         landing page
│   ├── login.html         log in / create account
│   ├── app.html           dashboard (single-page app, no build step)
│   ├── assets/            base.css, app.css, api.js, app.js, favicon.svg
│   └── vercel.json        ← put your Render URL here
├── backend/               ← deploy to Render (Root Directory = backend)
│   ├── main.py            FastAPI routes (all under /api)
│   ├── drisight/
│   │   ├── config.py      settings from environment variables
│   │   ├── db.py          SQLite/Postgres layer, schema, v1 → v2 upgrade
│   │   ├── model.py       quality check, ONNX inference, Grad-CAM
│   │   ├── clinical.py    grade names, advice, follow-up and referral rules
│   │   ├── services.py    business logic (patients, screenings, referrals…)
│   │   ├── auth.py        passwords, sessions, rate limiting
│   │   ├── reports.py     PDF report
│   │   └── schemas.py     request validation
│   ├── model/             dr_features.onnx, dr_head.npz
│   ├── tests/             end-to-end tests of the service layer
│   ├── requirements.txt
│   └── Dockerfile         alternative deploy (HF Spaces, Railway, Fly…)
├── render.yaml            one-click Render blueprint
└── README.md
```

---

## Run it on your laptop

You need Python 3.10 or newer.

```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate      macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
uvicorn main:app --reload --port 8000
```

Open **http://localhost:8000**. Locally, the backend also serves the website, and data goes into `backend/drisight.db` (SQLite). Interactive API docs are at **http://localhost:8000/api/docs**.

Run the tests:

```bash
cd backend
python tests/test_services.py        # or: pip install pytest && pytest tests
```

---

## Deploy it online (about 20 minutes, no credit card)

### 1. Put the code on GitHub
Create a new repository and push this whole folder (`frontend/`, `backend/`, `render.yaml`…). The model file is about 14 MB, which is fine for GitHub.

```bash
git init && git add . && git commit -m "DRisight v2"
git branch -M main
git remote add origin https://github.com/<you>/drisight.git
git push -u origin main
```

### 2. Create the database on Neon
1. Sign up at **neon.com**, then create a project. Pick the region closest to India (e.g. *AWS Asia Pacific – Singapore*).
2. Click **Connect** and copy the connection string. Prefer the **pooled** one (its host contains `-pooler`). It looks like
   `postgresql://user:pass@ep-xxx-pooler.ap-southeast-1.aws.neon.tech/neondb?sslmode=require`

You don't need to create tables: the backend creates them on its first start.

### 3. Deploy the API on Render
1. Sign up at **render.com** with GitHub.
2. Click **New + → Blueprint**, pick your repository, and Render reads `render.yaml`.
   (Manual alternative: **New + → Web Service**. Root Directory `backend`, Build `pip install -r requirements.txt`, Start `uvicorn main:app --host 0.0.0.0 --port $PORT --proxy-headers --forwarded-allow-ips='*'`, Instance type **Free**.)
3. When asked for environment variables:
   - `DATABASE_URL` = the Neon string from step 2
   - `INVITE_CODE` = a code your team shares (e.g. `SIH2026-TEAM`). This stops strangers creating accounts. Leave it empty to allow anyone.
4. Wait for the deploy to finish (the first build takes a few minutes). Open `https://<your-service>.onrender.com/api/health`. You should see `{"ok":true,…,"db":"postgres"}`.

### 4. Deploy the website on Vercel
1. Open `frontend/vercel.json` and replace `YOUR-BACKEND-NAME.onrender.com` with your Render address. Commit and push.
2. Sign up at **vercel.com** with GitHub, then **Add New → Project** and import the repository.
3. Set **Root Directory = `frontend`**, Framework Preset = **Other**, and leave the build command empty. Deploy.
4. Open `https://<your-project>.vercel.app`, create an account (with the invite code) and run a screening. 🎉

### 5. (Optional) Keep it awake for your demo
Render's free service sleeps after 15 minutes without traffic, and the first request after that takes about a minute. The website shows a "Starting the server" banner while this happens. Before judging, open the site a minute early. Or use a free monitor such as **cron-job.org** or **UptimeRobot** to call `https://<your-service>.onrender.com/api/health` every 10 minutes. A single service running all month stays within Render's 750 free hours.

### Alternative: one server for everything
The backend also serves the website, so the Render URL alone is a complete site (`https://<your-service>.onrender.com`). Vercel just makes the pages load faster and gives you a nicer address.

To use **Hugging Face Spaces** instead of Render (more RAM and CPU for the model): create a *Docker* Space, add this repo's files, move `backend/Dockerfile` to the repository root, and set `PORT=7860` and `DATABASE_URL` as Space secrets.

---

## Upgrading from DRisight v1

If your database already has tables from the first version (`users`, `sessions`, `screenings` with a `name` column), the new backend upgrades it automatically on first start:
- accounts are kept (everyone just logs in again),
- old screenings are copied into the new `patients` / `screenings` / `referrals` tables,
- the old table is kept as `legacy_screenings`. Drop it once you've checked the import.

## API overview

All routes are under `/api` and need the login cookie, except the first two. Full interactive docs are at `/api/docs`.

| Method | Path | Purpose |
|---|---|---|
| GET | `/health`, `/config` | status, labels, settings |
| POST | `/auth/register`, `/auth/login`, `/auth/logout` | accounts |
| GET / PATCH | `/auth/me` | profile |
| POST | `/auth/password`, `/auth/delete-account` | security |
| GET / POST | `/patients` | list (`?q=`, `?due=1`) / create |
| GET / PATCH / DELETE | `/patients/{id}` | record with screenings and referrals |
| POST | `/screenings` | multipart: `file`, `patient_id`, `eye`, `symptoms`, `notes` → AI result |
| GET | `/screenings` | list (`?q=`, `?grade=0-4/referable/uncertain`, `?review=`) |
| GET / DELETE | `/screenings/{id}` | one result |
| GET | `/screenings/{id}/image/original` or `/image/heatmap` | images |
| GET | `/screenings/{id}/report.pdf` | PDF report |
| POST | `/screenings/{id}/review` | `{status: agree/disagree, grade, note, reviewer}` |
| GET / PATCH | `/referrals`, `/referrals/{id}` | track referrals |
| GET | `/stats` | dashboard numbers |

## Database tables

`users` · `sessions` (only SHA-256 hashes of the tokens are stored) · `patients` · `screenings` (results, JPEG image, PNG heatmap, review) · `referrals` · `meta`

## Things to do before calling this production-ready

- **Validate the model** on a held-out dataset (e.g. APTOS / Messidor-2 / IDRiD) and report sensitivity and specificity for *referable DR*. Put those numbers in the pitch.
- Have the team's healthcare lead check the timings in `backend/drisight/clinical.py` against the guideline you follow.
- Shared workspaces (a PHC team and a reviewing ophthalmologist seeing the same patients) and roles. Right now each account sees only its own data.
- Offline capture with later sync (a PWA) for camps without a network.
- Hindi and other regional languages in the interface.

## Credits

Built by the DRisight team for SIH 2026. Model: EfficientNet-B0, fine-tuned for 5-class DR grading and exported to ONNX (`dr_features.onnx` + `dr_head.npz`).
