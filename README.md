# MineGuard — Smart Governance & Compliance Monitoring System for Coal Mines

MineGuard is a full-stack web application and Progressive Web App (PWA) built for **Smart India Hackathon (SIH) Problem Statement 26024** to digitize safety governance, statutory compliance, corrective-action tracking, and multi-mine oversight for coal mining operations. Every dashboard metric, risk calculation, escalation state, and report is backed live by SQLAlchemy models and Alembic migrations—without hardcoded or mocked dashboard data.

---

## Problem Statement

Coal mine safety and regulatory compliance workflows frequently rely on fragmented paper registers, manual follow-ups, and delayed reporting across field workers, safety inspectors, action officers, mine managers, corporate headquarters, and statutory regulators (such as DGMS). This creates key operational risks:

- **Delayed Hazard Remediation:** Safety issues reported in the field lack structured assignment, deadline tracking, and automated escalation when corrective actions become overdue.
- **Unverified Field Evidence & Locations:** Incident, inspection, grievance, and environmental logs need verifiable GPS coordinates, timestamps, and mine-scoped evidence access control.
- **Manual Compliance Tracking:** Statutory certificates and contractor safety documents risk lapsing unnoticed without centralized deadline tracking and document review workflows.
- **Siloed Multi-Mine Visibility:** Head Office and regulatory authorities lack a unified, tamper-evident audit trail and real-time risk overview across multiple mines.

---

## Objectives

1. **Digitize End-to-End Safety Governance:** Track hazards and inspection findings from field reporting through assignment, corrective action, evidence upload, verification/rework, and closure.
2. **Enforce Role-Based & Mine-Scoped Access Control (RBAC):** Restrict every API endpoint and evidence file strictly to authorized personnel across 7 operational, oversight, and administrative roles.
3. **Automate Escalation & Attendance Controls:** Run background deadline checks for overdue issues, expiring contractor documents, and shift attendance without manual intervention.
4. **Provide Explainable Risk & Anomaly Intelligence:** Compute transparent, weighted risk scores and surface early-warning operational patterns directly from live database records.
5. **Support Field & Low-Connectivity Operations:** Deliver an installable PWA with offline issue queuing (IndexedDB + Background Sync) and an optional Capacitor Android WebView shell.

---

## Actual Implemented Features

### 1. Authentication, RBAC & Session Security
- **Employee-Registry Authentication:** No public sign-up route; accounts are provisioned and managed exclusively by Administrators (`backend/admin_api.py`). Login (`POST /api/auth/login`) validates `employee_id`, `role`, and `password`.
- **7 Role Levels:** `worker`, `inspector`, `manager`, `action_officer`, `head_office`, `regulatory` (strictly read-only across mutating routes), and `admin`, plus multi-mine access grants via `user_mine_access`.
- **JWT Cookie / Bearer Sessions & CSRF Protection:** Issues MineGuard-signed HS256 access (12h) and refresh (7d) HttpOnly cookies (`sb_access_token`, `sb_refresh_token`) alongside `Authorization: Bearer` support, and enforces double-submit CSRF validation (`csrf_token` cookie + `X-CSRF-Token` header) on state-changing requests.
- **Optional Supabase Auth & Password Recovery:** Supports per-user Supabase Auth password verification, admin identity sync (`backend/supabase_admin.py`), and email-based password reset (`/api/auth/forgot-password`, `/api/auth/reset-password`, `/reset-password`).

### 2. Issue Reporting, Inspections & Corrective Actions
- **Mandatory Field Geolocation:** Issue reports (`/api/issues`), inspections (`/api/inspections`), grievances (`/api/grievances`), and environmental observations (`/api/environmental`) validate WGS84 coordinates server-side (`parse_required_coordinates`).
- **Controlled Issue Lifecycle:** `OPEN` → `ASSIGNED` → `IN_PROGRESS` → `COMPLETED` → `VERIFICATION` → `CLOSED`, including rework rejection (`POST /api/issues/<id>/reject`) and derived governance timelines (`/api/issues/<id>/timeline`).
- **Action Officer Task Execution:** Dedicated endpoints (`/api/actions`) to start work, log progress notes, upload geo-tagged completion evidence, and submit for manager verification.
- **Scoped Evidence Storage:** Evidence files (`png`, `jpg`, `jpeg`, `webp`, `mp4`, `mov`, `webm`, `pdf`, up to 25 MB) are saved with unique sanitized filenames and served only via authenticated, mine- and owner-scoped `/uploads/<filename>` checks (`backend/views.py`).

### 3. Automated Escalation & Shift Scheduler
- **Background + Lazy Sync (`APScheduler` + `backend/escalation.py`):** A 1-minute background job in `backend/app.py` (paired with idempotent lazy checks on dashboard/issue/risk/notification reads) advances open issues through:
  `NONE` → `DUE_SOON` (≤ 24h) → `OVERDUE` → `ESCALATED_MANAGER` (1+ day overdue) → `ESCALATED_HEAD_OFFICE` (3+ days overdue).
- **Idempotent Audit & Notifications:** Each escalation transition fires once, writes an `audit_logs` record, and creates in-app notifications (`/api/notifications`).

### 4. Explainable Risk Scoring & Early-Warning Anomaly Detection (`/api/risk`)
Computed live per `(mine, location, category)` group from database records (no black-box ML or fabricated metrics):
- **Weighted Risk Formula (0–100):**
  - **Severity (40%):** `High = 100`, `Medium = 60`, `Low = 25`
  - **Previous Occurrences (25%):** `min(100, frequency × 20)`
  - **Overdue Status (20%):** percentage of unresolved issues currently overdue/escalated
  - **Compliance Impact (15%):** percentage of `Pending` or `Overdue` compliance items for that mine/category
  - **Risk Bands:** `0–25 LOW`, `26–50 MODERATE`, `51–75 HIGH`, `76–100 CRITICAL`
- **Anomaly & Recurring-Failure Alerts:** Flags mines whose monthly issue volume exceeds `1.5×` their trailing 3-month average (floor of 2/month), plus rule-based pattern checks for simultaneous overdue compliance items, repeated 90-day location inspections, environmental limit breaches, rising high-severity shares, and production drops below `60%` of the 30-day average.

### 5. Statutory Compliance Register & Best-Effort OCR (`/api/compliance`)
- Auto-refreshes statutory requirement status (`Pending`, `Due Soon`, `Overdue`, `Under Review`, `Compliant`) and routes uploaded certificates to a `head_office` approval queue.
- **Best-Effort Document OCR:** Uses `pytesseract` (with `pdf2image` / `Pillow`) to regex-extract certificate numbers, expiry dates, and holder names along with the real mean per-word Tesseract confidence score (`ocr_confidence`). Extractions below 60% confidence flag manual verification; OCR failure never blocks document upload.

### 6. Workforce Attendance, Geofencing, Grievances & Environmental Monitoring
- **Geofenced Attendance & Shifts (`/api/attendance`):** Daily GPS check-in/check-out; enforces haversine distance checks when a mine has coordinates and `geofence_radius_m` configured. Supports IST shift definitions (`/api/attendance/shifts`), automatic post-grace `Absent` marking (`sync_shift_absences()`), and audited manager/admin corrections.
- **Worker Grievances (`/api/grievances`):** Full workflow (`SUBMITTED` → `REVIEWED` → `ASSIGNED` → `UNDER_INVESTIGATION` → `RESOLUTION_PROPOSED` → `RESOLVED` → `CLOSED`).
- **Environmental Monitoring (`/api/environmental`):** Records air, water, dust, and waste observations linked optionally to compliance items or inspections, with explicit inspector/manager `within_limits` sign-off.
- **Centralized Approvals (`/api/approvals`):** Unified approval records (`APPROVED`, `REJECTED`, `REWORK_REQUIRED`) across compliance, issues, inspections, and grievances.
- **Contractors, Production & Live Reports:** Contractor tracking with 14-day document expiry alerts (`/api/contractors`), daily tonnage tracking (`/api/production`), and 8 live date-range-scoped reports (`/api/reports`).

### 7. Hierarchical GIS Map, PWA Offline Queue & Android Shell
- **GIS & Mine Map (`/api/gis`):** `Mine → Zone → Location` hierarchy; renders an interactive **Leaflet + OpenStreetMap** map when mine coordinates are configured (displaying records without GPS in a separate table rather than inventing coordinates), and falls back to a percentage-based schematic SVG layout (`map_x`, `map_y`) otherwise.
- **PWA & Offline Queue (`static/sw.js`, `static/manifest.json`, `static/js/app.js`):** Network-first shell caching and an IndexedDB offline queue + Background Sync (`mineguard-sync-issues`) for `POST /api/issues` submissions created while offline.
- **Capacitor Android Wrapper (`capacitor.config.ts`, `package.json`):** Optional native Android WebView shell pointing to a deployed HTTPS MineGuard instance (see [CAPACITOR_ANDROID.md](CAPACITOR_ANDROID.md)).

---

## System Architecture

```text
┌─────────────────────────────────────────────────────────────────────────┐
│ Client Layer (Browser SPA / Installable PWA / Capacitor Android Shell)  │
│  • templates/login.html, templates/app.html, templates/reset_password.html
│  • static/js/app.js (Hash Router, Role Views, IndexedDB Offline Queue)  │
│  • static/sw.js (Network-First Shell Cache + Background Sync)           │
│  • Chart.js, Leaflet + OpenStreetMap, Lucide Icons                      │
└───────────────────────────────────┬─────────────────────────────────────┘
                                    │ HTTPS / JSON + Multipart + CSRF + JWT Cookies
┌───────────────────────────────────▼─────────────────────────────────────┐
│ Flask Application Factory (backend/app.py & run_server.py - Port 4046)  │
│  • before_request: CSRF verification + JWT cookie/Bearer authentication │
│  • APScheduler (1-min interval): sync_escalations + sync_shift_absences │
│  • 17 Modular Blueprints:                                               │
│     views, auth, issues, actions, inspections, compliance, contractors, │
│     production, gis, dashboard, attendance, grievances, environmental,  │
│     approvals, reports, notifications, admin                            │
└───────────┬───────────────────────────────┬─────────────────────────────┘
            │                               │
┌───────────▼──────────────┐     ┌──────────▼─────────────────────────────┐
│ Data & Storage Layer     │     │ Optional External Integrations         │
│  • SQLAlchemy ORM        │     │  • Supabase Auth & Admin API           │
│  • Alembic Migrations    │     │    (password check, recovery, sync)    │
│  • PostgreSQL / SQLite   │     │  • Tesseract OCR + Poppler             │
│  • Local uploads/ store  │     │    (certificate text/field extraction) │
└──────────────────────────┘     └────────────────────────────────────────┘
```

---

## Technology Stack

| Layer | Technologies Used |
|---|---|
| **Backend** | Python, Flask 3.0.3, Flask-SQLAlchemy 3.1.1, Flask-Migrate 4.1.0, SQLAlchemy 2.0.52, Werkzeug 3.0.3 |
| **Database & Migrations** | PostgreSQL (`psycopg2-binary`) or SQLite (`mineguard.dev.db`), Alembic |
| **Authentication & Security** | PyJWT, Cryptography, Werkzeug password hashing, Double-submit CSRF, Optional Supabase Auth REST API |
| **Scheduling & OCR** | APScheduler 3.10.4, `pytesseract`, `pdf2image`, `Pillow` (with system Tesseract & Poppler) |
| **Frontend & Visualization** | HTML5, CSS3, Vanilla JavaScript (SPA), Chart.js 4.4.0, Leaflet 1.9.4, Lucide Icons |
| **PWA & Mobile Wrapper** | Service Worker (`sw.js`), Web App Manifest, IndexedDB, Capacitor 6 (`@capacitor/android`, `@capacitor/core`) |
| **Testing** | Python `unittest` (47 tests across 6 test suites) |

---

## Project Folder Structure

```text
SIH Project/
├── backend/
│   ├── __init__.py
│   ├── app.py                        # Flask app factory, middleware, APScheduler, blueprint registration
│   ├── models.py                     # 19 SQLAlchemy models & audit/notification helpers
│   ├── auth.py                       # /api/auth login, logout, session check, password recovery
│   ├── supabase_admin.py             # Server-side Supabase Auth identity sync helper
│   ├── utils.py                      # JWT helpers, RBAC decorators, upload & coordinate validation
│   ├── views.py                      # HTML shell routes, /sw.js, scoped /uploads/<filename>
│   ├── escalation.py                 # Deadline escalation, doc expiry & shift absence automation
│   ├── issues_api.py                 # /api/issues reporting, assignment, verification & timeline
│   ├── actions_api.py                # /api/actions corrective-action workflow
│   ├── inspections_api.py            # /api/inspections field inspections & linking
│   ├── compliance_api.py             # /api/compliance statutory register & OCR extraction
│   ├── contractors_api.py            # /api/contractors & compliance document expiry tracking
│   ├── production_api.py             # /api/production daily tonnage records & summaries
│   ├── gis_api.py                    # /api/gis spatial hierarchy & map marker feed
│   ├── dashboard_api.py              # /api/dashboard, /api/mines, /api/risk scoring & anomaly alerts
│   ├── attendance_api.py             # /api/attendance GPS/geofenced check-in, shifts & corrections
│   ├── grievances_api.py             # /api/grievances worker grievance workflow
│   ├── environmental_api.py          # /api/environmental monitoring observations & assessments
│   ├── approvals_api.py              # /api/approvals centralized decision workflow
│   ├── reports_api.py                # /api/reports live database-backed operational reports
│   ├── notifications_api.py          # /api/notifications in-app notification endpoints
│   ├── admin_api.py                  # /api/admin employee registry, mine access & audit logs
│   ├── seed.py                       # Mine & initial role bootstrap script
│   ├── seed_demo.py                  # Optional sample zones/compliance/contractor/production data
│   ├── cleanup_demo_data.py          # FK-safe operational data cleanup utility
│   ├── diagnose_worker_evidence.py   # Read-only evidence path diagnostic helper
│   └── migrate_to_supabase_auth.py   # CLI utility to link existing users to Supabase Auth
├── migrations/                       # Alembic configuration and 11 schema migration versions
├── static/
│   ├── css/style.css                 # Application & login styling
│   ├── icons/                        # PWA app icons (192x192, 512x512)
│   ├── js/app.js                     # SPA router, role dashboards, offline queue & UI views
│   ├── manifest.json                 # PWA manifest
│   └── sw.js                         # Service worker (network-first cache & Background Sync)
├── templates/
│   ├── app.html                      # Authenticated SPA shell
│   ├── login.html                    # Employee login & forgot-password UI
│   └── reset_password.html           # Supabase password-recovery landing page
├── tests/                            # Automated unittest suite (47 tests)
├── www/index.html                    # Placeholder webDir required by Capacitor CLI
├── .env.example                      # Safe environment variable template
├── .gitignore                        # Excludes secrets, local DBs, uploads, caches & internal notes
├── CAPACITOR_ANDROID.md              # Instructions for building the optional Android WebView APK
├── capacitor.config.ts               # Capacitor configuration
├── check_and_seed.py                 # DB connectivity check & bootstrap helper
├── package.json                      # Capacitor npm dependencies
├── requirements.txt                  # Python dependencies
└── run_server.py                     # Production-style app runner (port 4046)
```

---

## Installation & Setup

### Prerequisites
- **Python 3.10+**
- **Optional (for OCR certificate digitization):** System packages `tesseract-ocr` and `poppler-utils`
- **Optional (for PostgreSQL/Supabase):** A PostgreSQL connection URI and Supabase project credentials
- **Optional (for Android APK packaging):** Node.js 18+ and Android Studio (see [CAPACITOR_ANDROID.md](CAPACITOR_ANDROID.md))

### 1. Create a Virtual Environment & Install Dependencies
```bash
# Windows (PowerShell)
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# Linux / macOS
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Configure Environment Variables
Copy `.env.example` to `.env` and fill in your values (never commit `.env`):
```bash
# Windows (PowerShell)
Copy-Item .env.example .env

# Linux / macOS
cp .env.example .env
```

### 3. Initialize Database & Seed Initial Structure
Apply Alembic migrations and initialize mines/accounts:
```bash
# Apply all database migrations
flask --app backend.app:create_app db upgrade

# Bootstrap mines and role accounts (reads MINEGUARD_SEED_PASSWORD or prompts securely via getpass)
python -m backend.seed

# Optional: populate sample spatial zones, compliance items, contractor & 7-day production data
python -m backend.seed_demo
```

---

## Environment Variable Configuration

All runtime settings are loaded from `.env` via `python-dotenv` (see [.env.example](.env.example)):

| Variable | Required | Description |
|---|---|---|
| `MINEGUARD_ENV` | No | Runtime mode (`development` or `production`). Also respects `FLASK_ENV`. |
| `MINEGUARD_SECRET` | **Yes (production)** | Secret key (32+ chars) used to sign MineGuard JWT session cookies (`sb_access_token`, `sb_refresh_token`). Required when `MINEGUARD_ENV=production`. If omitted in development/testing, an ephemeral runtime secret is generated—**restarting the server in that mode invalidates existing sessions**. |
| `MINEGUARD_DATABASE_URL` | No | PostgreSQL / Supabase connection URI (`postgres://` is auto-normalized to `postgresql://`). Defaults to local SQLite `mineguard.dev.db` if unset. |
| `SUPABASE_URL` | No | Supabase project URL for optional Supabase Auth login, password recovery, and identity sync. |
| `SUPABASE_ANON_KEY` | No | Supabase anonymous/public key used by `/api/auth` for user authentication & recovery requests. |
| `SUPABASE_SERVICE_ROLE_KEY` | No | Server-only Supabase service-role key used strictly by `backend/supabase_admin.py` and `backend/migrate_to_supabase_auth.py`. |
| `MINEGUARD_APP_URL` | No | Public base URL override used to construct Supabase password-recovery `redirect_to` links behind a reverse proxy. Defaults to `request.host_url`. |
| `MINEGUARD_UPLOAD_DIR` | No | Custom directory path for uploaded evidence files. Defaults to `./uploads`. |
| `MINEGUARD_SEED_PASSWORD` | No | Initial password for newly created bootstrap accounts in `backend/seed.py` / `check_and_seed.py` (prompts interactively via `getpass` if unset). |

---

## Running the Application & Tests

### Start the Flask Server
```bash
python run_server.py
```
Or using the Flask CLI:
```bash
flask --app backend.app:create_app run --host 0.0.0.0 --port 4046
```
Open **`http://localhost:4046`** in your browser.

### Run the Automated Test Suite
```bash
python -m unittest discover -s tests -v
```
The repository includes 6 test modules in `tests/` (`test_auth.py`, `test_employee_email_linking.py`, `test_evidence_paths_all_modules.py`, `test_integration_audit.py`, `test_worker_evidence_paths.py`, `test_worker_pass.py`) covering authentication, CSRF protection, Supabase email linking, RBAC isolation, evidence path security, escalations, and end-to-end worker workflows.

---

## Screenshots

> **Note:** Visual screenshots of the running UI have not been added to the repository yet. Replace the placeholders below with captures from your local deployment before sharing publicly:

| View | Screenshot |
|---|---|
| **Employee Login & Role Selection** | `![MineGuard Login](docs/screenshots/login.png)` *(placeholder)* |
| **Role-Scoped Governance Dashboard** | `![Governance Dashboard](docs/screenshots/dashboard.png)` *(placeholder)* |
| **Issue Lifecycle & Evidence View** | `![Issue Lifecycle](docs/screenshots/issues.png)` *(placeholder)* |
| **Risk Scoring & Anomaly Alerts** | `![Risk Engine](docs/screenshots/risk.png)` *(placeholder)* |
| **Interactive GIS / Mine Map** | `![Mine Map](docs/screenshots/gis-map.png)` *(placeholder)* |

---

## Future Enhancements

The items below are **not yet implemented** and represent planned engineering improvements beyond the current codebase:

- **Production WSGI & Multi-Worker Queue:** Deploy behind Gunicorn/Waitress and Nginx, and migrate the 1-minute `APScheduler` job to Celery + Redis if scaling across multiple worker processes.
- **Surveyed GeoJSON Mine Boundaries:** Upgrade the schematic `map_x`/`map_y` fallback and point markers to surveyed mine polygon boundaries and underground level overlays in Leaflet.
- **ML-Based Predictive Hazard Forecasting:** Train statistical/ML time-series or classification models on accumulated historical inspection, environmental, and issue data to complement the current rule-based risk engine.
- **Enhanced Document Parsing:** Supplement regex-based Tesseract extraction with layout-aware parsing or LLM/vision validation for scanned statutory certificates.
- **Native Mobile Distribution:** Configure a production HTTPS endpoint in `capacitor.config.ts`, generate the `android/` native project, and add native push notifications for urgent escalations.


## 🎥 Project Demonstration

Watch the MineGuard project demonstration video:

▶️ [Watch MineGuard Demo Video](https://drive.google.com/drive/folders/153ZCl8zO2gLXan3ca8eWIR-pgqrRr2qX?usp=sharing)

The demonstration showcases the application's main features, workflows, and role-based dashboards.


