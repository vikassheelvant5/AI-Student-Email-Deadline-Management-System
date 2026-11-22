# 🎓 AI-Powered Student Email and Deadline Management System

[![Python](https://img.shields.io/badge/Python-3.11%20%7C%203.12%20%7C%203.14-blue.svg)](https://www.python.org/)
[![Flask](https://img.shields.io/badge/Framework-Flask%203.1-black.svg)](https://flask.palletsprojects.com/)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![AI/ML](https://img.shields.io/badge/AI%2FNLP-HuggingFace%20%7C%20Scikit--Learn-orange.svg)](https://huggingface.co/)
[![Database](https://img.shields.io/badge/Database-MySQL%20%7C%20SQLite-blueviolet.svg)](https://www.sqlalchemy.org/)

An enterprise-grade, full-stack student productivity platform designed for college and university students. The application utilizes Artificial Intelligence (AI), Machine Learning (ML), and Natural Language Processing (NLP) to convert unstructured, overwhelming campus emails into actionable summaries, calendar events, deadline reminders, placement eligibility determinations, and study schedules.

---

## 🌟 Key Functional Modules

1. **Central Student Command Dashboard**
   - Live metrics: Total emails processed, unread items, high-priority alerts, pending tasks, overdue items, upcoming 7-day deadlines, active placement drives, and scholarship schemes.
   - Interactive Chart.js visualizations for category distribution and priority matrix.
   - Dynamic real-time productivity statistics and completion rate indicators.

2. **Smart Email Management Engine**
   - Supports manual text pasting, single and batch `.txt` and `.eml` RFC-822 file uploads, and bulk `.csv` imports.
   - Real-time search by subject, sender, and content.
   - Multi-parameter filtering by 12 academic categories and 4 priority tiers.
   - Side-by-side display of original raw email content and AI-generated multi-format summaries.

3. **Multi-Format AI Email Summarization**
   - Generates four distinct summary formats:
     1. **Short Summary:** 1–2 crisp sentences capturing core instructions.
     2. **Detailed Summary:** Comprehensive context with structured rationale.
     3. **Important Points:** Bulleted key guidelines, rules, and penalties.
     4. **Action Items:** Concrete, imperative steps required of the student.
   - Features Hugging Face Transformers (`BART-Large-CNN` / `DistilBART`) with an extractive TextRank fallback engine. Transparently displays model provenance.

4. **Intelligent Email Classification (12 Academic Categories)**
   - Automatically categorizes emails into: `Academics`, `Assignments`, `Examinations`, `Placements`, `Internships`, `Scholarships`, `Workshops`, `Hackathons`, `College Events`, `Certifications`, `General Announcements`, and `Others`.
   - Hybrid architecture combining TF-IDF + Logistic Regression with domain keyword heuristics.
   - Allows students to manually override and correct categories.

5. **Context-Aware Priority Detection with Explainability**
   - Classifies urgency into `Critical`, `High`, `Medium`, and `Low`.
   - Evaluates deadline proximity (under 48 hours boosts priority), consequence of missing deadlines, category stakes, and required action items.
   - **Explainability Badge:** Transparently explains *why* the priority was assigned (e.g., *"Deadline within 24 hours and involves critical placement test registration"*).

6. **Deadline & Action Item Extraction**
   - Identifies submission deadlines, exam dates, registration deadlines, and event sessions.
   - Distinguishes event/session dates from actual submission cutoff deadlines.
   - Resolves natural language date expressions (e.g., *"this Friday by 11:59 PM"*, *"tomorrow at 5 PM"*).
   - Flags ambiguous dates for student verification.

7. **Smart Kanban & Task Management**
   - Interactive Kanban board featuring 4 status columns: `Pending`, `In Progress`, `Completed`, and `Overdue`.
   - Drag-and-drop or one-click status transitions.
   - Automatic overdue status tracking.
   - One-click task conversion from extracted email action items.

8. **Automated Deadline Reminder Scheduler**
   - Persistent background monitoring using `APScheduler`.
   - Automated triggers for: **7-day**, **3-day**, **1-day (24h)**, **same-day (12h)**, and **overdue** alerts.
   - In-app notification center, unread polling badge, and optional SMTP email dispatch.

9. **Interactive Smart Deadline Calendar**
   - Integrated `FullCalendar.js` supporting month, week, and day grid views.
   - Category-coded color tags and interactive event modals with links to source emails.

10. **Semantic Related Email Grouping**
    - Clusters multi-message threads (e.g., *TCS Campus Drive Announcement* &rarr; *Eligibility List* &rarr; *Aptitude Test Link* &rarr; *Interview Schedule*).
    - Assembles chronological progression timelines, aggregate action items, and thread-level summaries.

11. **Grounded RAG AI Email Assistant**
    - Natural language question answering strictly grounded in the student's emails.
    - User-level data isolation guarantees privacy.
    - Cites source emails with direct navigation links.

12. **Placement Eligibility Checker**
    - Matches student profile (Degree, Branch, CGPA, Backlogs, Graduation Year) against extracted criteria from recruitment emails.
    - Outputs `Eligible`, `Not Eligible`, or `Needs Verification` with detailed reasons per criterion.

13. **Smart Study & Task Planner**
    - Generates balanced daily and weekly study sessions (Morning Focus, Afternoon Productive, Evening Review).
    - Allocates workload by deadline urgency and priority while preventing post-deadline scheduling.

14. **Smart Reply Drafter**
    - Generates contextual draft replies in `Formal`, `Polite`, or `Short & Professional` tones for faculty, placement officers, and coordinators.
    - Explicitly safeguards student privacy: drafts are editable and never dispatched without consent.

15. **Real Gmail Integration (Official Google OAuth 2.0 & Gmail API)**
    - **Zero-Password Authentication:** Students authorize access directly through Google's consent screen; the application never sees or stores Gmail passwords.
    - **Strict Read-Only Scope:** Requests exclusively `https://www.googleapis.com/auth/gmail.readonly` plus userinfo; never requests send, edit, or delete permissions.
    - **Interactive Inbox Browser:** Browse live Gmail messages with search, filter presets (All, Unread, Academic), and selection checkboxes.
    - **Selective & Incremental Sync:** Choose exactly which emails to import, or run one-click Quick Sync. Existing messages are tracked by `gmail_message_id` to prevent duplicate processing.
    - **Full AI Processing Pipeline:** Automatically runs imported emails through summarization, 12-class categorization, priority detection with explainability badges, deadline extraction, calendar sync, and task conversion.
    - **One-Click Disconnect:** Revokes OAuth access tokens with Google API and purges credentials.

---

## 🛠️ Technology Stack

| Layer | Technologies |
| :--- | :--- |
| **Backend** | Python 3.11+, Flask 3.1, Flask-SQLAlchemy, Flask-Login, Flask-WTF, Werkzeug |
| **Frontend** | HTML5, CSS3, JavaScript (ES6+), Bootstrap 5.3, Bootstrap Icons, Chart.js 4.4, FullCalendar.js 6.1 |
| **Database** | MySQL (Primary Production), SQLite (Development & Fallback) |
| **AI / NLP** | Hugging Face Transformers (`BART`), Scikit-Learn (`TF-IDF`, `LogisticRegression`), Dateparser, Regex NLP |
| **Scheduling** | APScheduler (Advanced Python Scheduler) |
| **Security** | PBKDF2 Password Hashing, Session Protection, CSRF Defense, User-Level Query Scoping |

---

## 🗄️ Relational Database Architecture

```mermaid
erDiagram
    USERS ||--o{ EMAILS : owns
    USERS ||--o{ TASKS : owns
    USERS ||--o{ NOTIFICATIONS : receives
    USERS ||--|| USER_PROFILES : has
    USERS ||--|| USER_SETTINGS : configures
    USERS ||--o{ EMAIL_GROUPS : organizes
    USERS ||--o| GMAIL_CONNECTIONS : links
    EMAILS ||--o{ EMAIL_SUMMARIES : has
    EMAILS ||--o{ TASKS : generates
    EMAILS ||--o{ PLACEMENT_REQUIREMENTS : extracts
    TASKS ||--o{ NOTIFICATIONS : triggers
    TASKS ||--o| CALENDAR_EVENTS : syncs
```

---

## 🚀 Quickstart & Windows Setup Guide

### 1. Prerequisites
- Python 3.10+ installed ([python.org](https://www.python.org/downloads/))
- Git installed

### 2. Clone Repository
```powershell
git clone https://github.com/your-username/AI_Student_Email_System.git
cd AI_Student_Email_System
```

### 3. Create and Activate Virtual Environment
```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
```

### 4. Install Dependencies
```powershell
pip install -r requirements.txt
```

### 5. Configure Environment Variables
Copy `.env.example` to `.env`:
```powershell
Copy-Item .env.example .env
```
*(The default configuration uses SQLite out of the box. To connect to MySQL, set `DATABASE_URL=mysql+pymysql://username:password@localhost:3306/student_email_db` in `.env`)*

### 6. Seed Demo Synthetic Dataset
Run the seed script to populate realistic college emails, placement drives, tasks, and notifications:
```powershell
python scripts/seed_data.py
```
> **Default Demo Login:**
> - **Username:** `student`
> - **Password:** `student123`

### 7. Run Application
```powershell
python run.py
```
Open your browser and navigate to: **[http://127.0.0.1:5000](http://127.0.0.1:5000)**

### 8. Configuring Official Google Gmail Integration (Optional)
To enable live synchronization with your real Gmail account via Google OAuth 2.0:

1. **Google Cloud Console Project Setup:**
   - Go to [Google Cloud Console](https://console.cloud.google.com/).
   - Create a new project (e.g., `Student-AI-Email-System`).
   - Navigate to **APIs & Services > Library**, search for **Gmail API**, and click **Enable**.

2. **Configure OAuth Consent Screen:**
   - Go to **APIs & Services > OAuth consent screen**.
   - Select User Type: **External** and click **Create**.
   - Fill in App Name (`Student AI Email`), User Support Email, and Developer Contact Email.
   - On the **Scopes** page, click **Add or Remove Scopes** and add:
     - `https://www.googleapis.com/auth/gmail.readonly`
     - `https://www.googleapis.com/auth/userinfo.email`
     - `openid`
   - On the **Test Users** page, add your Gmail address (e.g. `yourname@gmail.com`).

3. **Create OAuth 2.0 Client Credentials:**
   - Go to **APIs & Services > Credentials** > **Create Credentials** > **OAuth client ID**.
   - Application Type: **Web application**.
   - Name: `Student AI Web Client`.
   - **Authorized redirect URIs**: Add `http://127.0.0.1:5000/gmail/callback` (and `http://localhost:5000/gmail/callback`).
   - Click **Create**.

4. **Provide Credentials to Application:**
   - **Option A (.env file):** Set your client credentials in `.env`:
     ```env
     GOOGLE_CLIENT_ID=your_client_id.apps.googleusercontent.com
     GOOGLE_CLIENT_SECRET=your_client_secret
     GOOGLE_REDIRECT_URI=http://127.0.0.1:5000/gmail/callback
     ```
   - **Option B (client_secret.json):** Download the JSON credentials file from Google Cloud Console, rename it to `client_secret.json`, and place it in the project root directory.

5. **Connect & Sync in the Application:**
   - Log into Student AI and click **"Connect Gmail Account"** on the Dashboard or Sidebar.
   - Authorize access directly on Google's consent screen. Zero passwords are ever entered or stored in the app!
   - Browse your live Gmail messages, use search & filter presets, and click **"Import Selected with AI"** or **"Quick Sync"**.
   - All imported messages are run through the full AI summarization, categorization, priority, deadline, and task extraction pipelines automatically.

---

## 🧪 Testing and Empirical Evaluation

### Running Automated Test Suite
To run all 9 integration and unit test modules (authentication, email parsing, AI extractions, tasks, calendar, RAG, eligibility, notifications):
```powershell
python tests/test_all.py
```

### Running Model Benchmark Suite
To generate the quantitative classification, extraction, and summarization metrics:
```powershell
python tests/evaluate_models.py
```

### 📊 Measured Benchmark Results
*(Empirically measured from `tests/evaluation_report.md` on the labeled academic corpus)*

| Evaluation Metric | Measured Result |
| :--- | :--- |
| **Email Category Classification Accuracy** | **92.00%** |
| **Weighted Precision** | **94.00%** |
| **Weighted Recall** | **92.00%** |
| **Weighted F1-Score** | **91.24%** |
| **Deadline Extraction Accuracy** | **80.00%** |
| **Summarization Compression Ratio** | **68.7% reduction** |

---

## 📂 Project Directory Structure

```text
AI_Student_Email_System/
├── app/
│   ├── __init__.py               # Application factory & extension setup
│   ├── config.py                 # Configuration classes (Dev, Test, Prod)
│   ├── models/                   # Relational database models
│   │   └── __init__.py           # User, Email, Task, Notification, PlacementReq, etc.
│   ├── routes/                   # Blueprint route handlers
│   │   ├── auth.py               # Authentication, Profile, Password reset
│   │   ├── dashboard.py          # Central dashboard & metrics
│   │   ├── emails.py             # Email upload, parsing, detail, replies
│   │   ├── tasks.py              # Kanban & task management
│   │   ├── calendar.py           # FullCalendar.js event endpoints
│   │   ├── reminders.py          # Notifications & reminder settings
│   │   ├── groups.py             # Semantic email thread clustering
│   │   ├── chat.py               # Grounded RAG AI email assistant
│   │   ├── placement.py          # Eligibility verification engine
│   │   ├── planner.py            # AI study & task scheduler
│   │   ├── analytics.py          # Dynamic productivity insights
│   │   ├── gmail.py              # Official Google OAuth 2.0 & Gmail API routes
│   │   └── api.py                # REST JSON API endpoints
│   ├── services/                 # AI & NLP service layer
│   │   ├── ai_nlp_service.py     # Summarizer, Classifier, Priority, RAG engine
│   │   ├── email_parser.py       # .txt, .eml, .csv & paste parser
│   │   ├── gmail_service.py      # Google OAuth2 & Gmail inbox sync service
│   │   └── scheduler_service.py  # APScheduler deadline reminder job
│   ├── static/                   # Static assets
│   │   ├── css/style.css         # Modern card & SaaS UI styles
│   │   └── js/main.js            # Frontend interactivity
│   └── templates/                # Jinja2 HTML templates
│       ├── base.html             # Sleek sidebar layout & navigation
│       ├── auth/                 # Login, Register, Forgot Password
│       ├── dashboard/            # Central metric cards & charts
│       ├── emails/               # List, Detail (Side-by-side), Upload
│       ├── gmail/                # Connect landing, Setup guide & Inbox viewer
│       ├── tasks/                # Kanban board & table view
│       ├── calendar/             # FullCalendar view
│       ├── reminders/            # Notification history & preferences
│       ├── groups/               # Thread list & timeline progression
│       ├── chat/                 # RAG AI assistant with source pills
│       ├── placement/            # Placement criteria verification
│       ├── planner/              # Study schedule time slots
│       ├── analytics/            # Chart.js reports & AI insights
│       └── profile/              # Academic details & password change
├── scripts/
│   └── seed_data.py              # Realistic synthetic academic email generator
├── tests/
│   ├── test_all.py               # Full test suite covering all modules
│   ├── test_gmail.py             # Gmail OAuth, message parsing, and sync tests
│   ├── evaluate_models.py        # Quantitative model benchmark script
│   └── evaluation_report.md      # Auto-generated benchmark report
├── uploads/                      # Uploaded file attachments storage
├── .env.example                  # Environment variable configuration template
├── .gitignore                    # Git ignore file
├── requirements.txt              # Pinned Python package dependencies
├── run.py                        # Application entry point
└── README.md                     # Comprehensive documentation
```

---

## 🔒 Security & Data Isolation
- **Strict User-Level Scoping:** Every query enforces `user_id == current_user.id`. No student can access another student's emails, tasks, or Gmail connection.
- **Zero-Password Gmail Authorization:** Users authenticate strictly through Google's official OAuth 2.0 consent portal. No Google passwords are ever entered, handled, or stored by the application.
- **Minimum Privilege & Read-Only Guarantee:** Exclusively requests `https://www.googleapis.com/auth/gmail.readonly`. The system has zero capability to alter, send, archive, or delete messages in the user's Gmail inbox.
- **Untrusted Content Sanitization:** Email bodies are treated as raw data; prompt injection protections are enforced in RAG answering.
- **CSRF & Session Defense:** HTTPOnly and SameSite cookie policies prevent session hijacking and cross-site requests.
- **Password Hashing:** Werkzeug PBKDF2 with SHA-256 salts.

---

## 📄 License
This project is open-source under the MIT License. Developed for academic excellence and student productivity.
