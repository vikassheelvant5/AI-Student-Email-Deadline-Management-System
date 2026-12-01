# 🎓 AI-Powered Student Email and Deadline Management System

[![Python](https://img.shields.io/badge/Python-3.11%20%7C%203.12%20%7C%203.14-blue.svg)](https://www.python.org/)
[![Flask](https://img.shields.io/badge/Framework-Flask%203.1-black.svg)](https://flask.palletsprojects.com/)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![AI/ML](https://img.shields.io/badge/AI%2FNLP-HuggingFace%20%7C%20Scikit--Learn-orange.svg)](https://huggingface.co/)
[![Database](https://img.shields.io/badge/Database-SQLite%20%7C%20MySQL%20%7C%20PostgreSQL-blueviolet.svg)](https://www.sqlalchemy.org/)

An intelligent, full-stack student productivity platform designed for college and university students. **StudentAI** combines Artificial Intelligence (AI), Machine Learning (ML), Natural Language Processing (NLP), Retrieval-Augmented Generation (RAG), and official Gmail/Supabase integrations to turn unstructured campus emails into actionable summaries, calendar deadlines, reminders, email groups, placement eligibility checks, and personalized study schedules.

---

## 🌟 Main Features

1. **Central Student Command Dashboard**
   - Displays live database metrics: total emails, unread emails, important emails, pending tasks, completed tasks, upcoming deadlines, overdue tasks, and recent notifications.
   - Features an interactive **3D Neural Core** visualization alongside quick actions and live Charts.

2. **Smart Email Management Engine**
   - Supports manual text pasting, `.txt` and `.eml` RFC-822 file uploads, bulk `.csv` imports, and official Gmail API synchronization.
   - Real-time search and filtering across **10 academic categories** and 4 priority tiers (`Critical`, `High`, `Medium`, `Low`).
   - Side-by-side display of original email content and AI-generated structured summaries.

3. **Multi-Format AI Email Summarization**
   - Produces **Short Summary**, **Detailed Summary**, **Important Points**, and **Action Items** for every processed email.
   - Supports Hugging Face Transformers (`facebook/bart-large-cnn`) with a fast extractive NLP fallback engine (`USE_TRANSFORMERS=false` by default).

4. **Intelligent Email Classification (10 Academic Categories)**
   - Automatically classifies emails into: `Assignments`, `Examinations`, `Placements`, `Internships`, `Scholarships`, `College Announcements`, `Events`, `Fees`, `General Notifications`, and `Personal`.
   - Hybrid architecture combining TF-IDF + Logistic Regression with domain keyword rules and manual override support.

5. **Context-Aware Priority Detection & Deadline Extraction**
   - Scores urgency using deadline proximity, consequences of missed deadlines, category importance, and required action items with explainability reasons.
   - Extracts submission deadlines, exam dates, registration cutoffs, and natural-language time expressions using `dateparser` and structured rules.

6. **Smart Kanban & Task Management**
   - Interactive Kanban board with `Pending`, `In Progress`, `Completed`, and `Overdue` columns, search/filtering, one-click task creation from extracted action items, and automatic overdue tracking.

7. **Interactive Deadline Calendar & Automated Reminders**
   - Integrated `FullCalendar.js` calendar with month, week, and list/day views linked directly to source tasks and emails.
   - Persistent `APScheduler` background jobs trigger **7-day**, **3-day**, **1-day**, **same-day**, and **overdue** notifications plus optional SMTP email alerts.

8. **Semantic & Thread-Based Email Grouping**
   - Groups related emails (e.g., *Infosys Placement Drive*, *Python Assignments*, *Semester Examination*, *Scholarship Notifications*) using Gmail `threadId`, subject similarity, sender matching, and semantic embedding similarity.
   - Displays group names, email counts, latest activity timestamps, and opens all emails belonging to each group.

9. **Grounded RAG AI Email Assistant**
   - Answers natural language student queries grounded strictly in the logged-in user's own emails, including latest email queries, with clickable source email citations.

10. **Placement Eligibility Checker**
    - Uses the student's academic profile (**CGPA**, **Branch**, **Graduation Year**, **Current Semester**, and **Active Backlogs**) to evaluate extracted criteria from placement emails.
    - Reports **Eligible**, **Not Eligible**, or **Needs Verification** with transparent criteria breakdowns without fabricating missing requirements.

11. **Smart Study & Task Planner**
    - Allows students to manage subjects and topics, track topic completion, view upcoming exams and assignment deadlines, create daily study plans, set targets, and generate or edit AI-suggested study schedules.

12. **Analytics, Profile & Application Settings**
    - **Analytics:** Interactive Chart.js dashboards for emails by category, priority distribution, weekly email activity, completed vs. pending tasks, upcoming vs. overdue deadlines, placement/internship opportunities, and scholarship notifications.
    - **Profile & Settings:** Manage personal/academic profile details, notification intervals, Gmail sync preferences, and account settings.

13. **Supabase Auth & Official Read-Only Gmail Integration**
    - Optional one-click **Sign in with Google** via Supabase Auth (PKCE OAuth 2.0) reconciled cleanly with local `User` accounts.
    - Separate read-only Gmail API OAuth 2.0 (`https://www.googleapis.com/auth/gmail.readonly`) with Fernet token encryption at rest, full mailbox pagination, resumable background sync jobs (`GmailSyncJob`), and `(user_id, gmail_message_id)` duplicate prevention.

14. **Smart Reply Drafter**
    - Generates editable contextual reply drafts (`Formal`, `Polite`, `Short & Professional`) without automatically sending emails.

---

## 🛠️ Technology Stack

| Layer | Technologies |
| :--- | :--- |
| **Backend** | Python 3.11+, Flask 3.1, Flask-SQLAlchemy, Flask-Login, Flask-WTF, Gunicorn |
| **Frontend** | HTML5, CSS3, JavaScript (ES6+), Bootstrap 5.3, Chart.js 4.4, FullCalendar.js 6.1, Three.js |
| **Database** | SQLite (Development & Local Default), MySQL / PostgreSQL via SQLAlchemy |
| **AI / NLP** | Hugging Face Transformers (`BART`), Sentence-Transformers, Scikit-Learn (`TF-IDF`, `LogisticRegression`), `dateparser` |
| **Auth & Cloud APIs** | Supabase Auth (PKCE OAuth 2.0), Google Gmail API (`google-api-python-client`), Fernet (`cryptography`) |
| **Scheduling & Testing** | APScheduler, `unittest` / `pytest`, Ruff, Flake8 |

---

## 📂 Project Folder Structure

```text
AI_Student_Email_System/
├── app/
│   ├── __init__.py                   # Flask app factory, extensions, and blueprint registration
│   ├── config.py                     # Development, Testing, and Production configuration
│   ├── models/
│   │   └── __init__.py               # SQLAlchemy models (User, Email, Task, Group, StudyPlan, GmailConnection, etc.)
│   ├── routes/
│   │   ├── __init__.py               # Route package marker
│   │   ├── analytics.py              # Analytics charts & metrics
│   │   ├── api.py                    # JSON API endpoints
│   │   ├── auth.py                   # Login, registration, password reset, Supabase callback, profile
│   │   ├── calendar.py               # Deadline calendar endpoints
│   │   ├── chat.py                   # Grounded RAG AI assistant routes
│   │   ├── dashboard.py              # Central dashboard view & live stats
│   │   ├── emails.py                 # Email upload, list, detail, summaries & reply drafts
│   │   ├── gmail.py                  # Google Gmail OAuth 2.0 & sync routes
│   │   ├── groups.py                 # Email grouping routes
│   │   ├── jobs.py                   # Background sync job status polling
│   │   ├── placement.py              # Placement eligibility checker routes
│   │   ├── planner.py                # Study planner subjects, topics & AI schedules
│   │   ├── reminders.py              # Notifications & reminder center
│   │   ├── settings.py               # Account, notification & app settings
│   │   └── tasks.py                  # Kanban board & task CRUD
│   ├── services/
│   │   ├── ai_nlp_service.py         # Summarization, 10-class classification, priority & criteria NLP
│   │   ├── background_jobs.py        # Background job executor for sync & processing
│   │   ├── cache_service.py          # Lightweight response/metrics caching
│   │   ├── crypto_service.py         # Fernet encryption for stored OAuth tokens
│   │   ├── email_parser.py           # .txt, .eml, .csv & raw email parser
│   │   ├── email_pipeline.py         # End-to-end email AI processing pipeline
│   │   ├── gmail_service.py          # Gmail API OAuth, full/incremental sync & pagination
│   │   ├── rag_service.py            # Grounded retrieval-augmented email QA
│   │   ├── scheduler_service.py      # APScheduler reminder & background sync jobs
│   │   ├── supabase_auth_service.py  # Supabase Auth PKCE Google Sign-In helper
│   │   └── task_maintenance.py       # Overdue detection & deadline maintenance
│   ├── static/
│   │   ├── css/style.css             # Application styling & design tokens
│   │   └── js/
│   │       ├── ai-brain-3d.js        # Three.js interactive 3D neural core stage
│   │       └── main.js               # Client UI helpers, charts & toast notifications
│   └── templates/                    # Jinja2 HTML views for all modules
├── docs/
│   └── dribbble-components.md        # UI design token & component reference
├── scripts/
│   ├── migrate_db.py                 # Safe schema migration helper
│   └── seed_data.py                  # Sample student dataset generator
├── tests/                            # Unit, integration, AI, RAG, sync & performance suites
├── uploads/
│   └── .gitkeep                      # Upload directory placeholder (user uploads ignored by Git)
├── .env.example                      # Safe placeholder environment template
├── .flake8                           # Flake8 configuration
├── .gitignore                        # Excludes .env, DBs, tokens, caches & venvs
├── pyproject.toml                    # Ruff & Python project configuration
├── requirements.txt                  # Python dependencies (including Gunicorn)
├── run.py                            # Local Flask entry point & Gunicorn target (`run:app`)
└── README.md                         # Project documentation
```

---

## 🚀 Installation Instructions

### 1. Prerequisites
- Python 3.11+ installed ([python.org](https://www.python.org/downloads/))
- Git installed

### 2. Clone the Repository
```bash
git clone https://github.com/<your-username>/AI-Student-Email-Deadline-Management-System.git
cd AI-Student-Email-Deadline-Management-System
```

### 3. Create & Activate a Virtual Environment

**Windows (PowerShell):**
```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
```

**macOS / Linux:**
```bash
python3 -m venv venv
source venv/bin/activate
```

### 4. Install Dependencies
```bash
pip install -r requirements.txt
```

---

## ⚙️ Environment Variable Setup

Copy `.env.example` to `.env` and fill in your own values (**never commit `.env` or credential JSON files**):

```powershell
Copy-Item .env.example .env
```

```env
# Flask Core Settings
SECRET_KEY=<your-random-secret-key>
FLASK_ENV=development
HOST=127.0.0.1
PORT=5000
FLASK_DEBUG=true

# Database (SQLite default; or set PostgreSQL/MySQL URL)
DATABASE_URL=sqlite:///student_email_system.db

# Background Scheduler & Optional SMTP Email Alerts
SCHEDULER_API_ENABLED=false
MAIL_SERVER=smtp.gmail.com
MAIL_PORT=587
MAIL_USE_TLS=true
MAIL_USERNAME=<your-smtp-email@example.com>
MAIL_PASSWORD=<your-smtp-app-password>
MAIL_DEFAULT_SENDER=StudentAI Notifications <notifications@example.com>

# AI / NLP Configuration (lightweight mode enabled by default)
USE_TRANSFORMERS=false
SUMMARIZATION_MODEL=facebook/bart-large-cnn
EMBEDDING_MODEL=all-MiniLM-L6-v2

# Official Google Gmail API OAuth 2.0 (Read-Only Mailbox Sync)
GOOGLE_CLIENT_ID=<your-google-oauth-client-id.apps.googleusercontent.com>
GOOGLE_CLIENT_SECRET=<your-google-oauth-client-secret>
GOOGLE_REDIRECT_URI=http://127.0.0.1:5000/gmail/callback
GOOGLE_CLIENT_SECRETS_FILE=client_secret.json

# Supabase Auth (Optional Sign in with Google Identity)
SUPABASE_URL=https://<your-project-ref>.supabase.co
SUPABASE_ANON_KEY=<your-supabase-anon-key>
SUPABASE_JWT_SECRET=<your-supabase-jwt-secret>
SUPABASE_REDIRECT_URI=http://127.0.0.1:5000/auth/supabase/callback

# Dedicated Fernet Key for OAuth Token Encryption at Rest
# Generate with: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
TOKEN_ENCRYPTION_KEY=<your-base64-fernet-key>
```

---

## 💻 Local Execution Instructions

1. **Initialize / Migrate the Local Database:**
   ```bash
   python scripts/migrate_db.py
   ```
2. *(Optional)* **Seed Sample Academic Data:**
   ```bash
   python scripts/seed_data.py
   ```
3. **Start the Development Server:**
   ```bash
   python run.py
   ```
   Open **[http://127.0.0.1:5000](http://127.0.0.1:5000)** in your browser.
4. **Production WSGI Command (Gunicorn):**
   ```bash
   gunicorn --bind 0.0.0.0:${PORT:-5000} run:app
   ```

---

## 🧪 Running Tests & Linters

```bash
# Run test suite
pytest tests/

# Run linters
ruff check .
flake8 app tests scripts run.py
```

---

## 📸 Screenshots

> *Add screenshots after capturing your local or deployed UI screens.*

| Module | Preview |
| :--- | :--- |
| **Student Command Dashboard & 3D Neural Core** | `![Dashboard Screenshot](docs/screenshots/dashboard-placeholder.png)` |
| **Gmail Sync & AI Email Summaries** | `![Email Summaries Screenshot](docs/screenshots/emails-placeholder.png)` |
| **Smart Kanban Tasks & Deadline Calendar** | `![Calendar & Tasks Screenshot](docs/screenshots/calendar-tasks-placeholder.png)` |
| **Placement Eligibility & Study Planner** | `![Placement & Planner Screenshot](docs/screenshots/placement-planner-placeholder.png)` |
| **Grounded RAG Assistant & Analytics Charts** | `![RAG & Analytics Screenshot](docs/screenshots/rag-analytics-placeholder.png)` |

---

## 🔒 Security & Data Isolation
- **Strict User-Level Isolation:** Queries filter by authenticated `user_id` so users can only access their own emails, tasks, study plans, reminders, and Gmail connections.
- **Read-Only Gmail Scope:** Uses `https://www.googleapis.com/auth/gmail.readonly` strictly after user consent.
- **Encrypted OAuth Tokens:** Access and refresh tokens are encrypted at rest via `cryptography` Fernet encryption.
- **Git Safety:** `.env`, `client_secret*.json`, `token*.json`, local SQLite databases (`*.db`, `*.sqlite*`), `instance/`, caches, and user uploads are excluded via `.gitignore`.

---

## 📄 License
This project is released under the MIT License.
