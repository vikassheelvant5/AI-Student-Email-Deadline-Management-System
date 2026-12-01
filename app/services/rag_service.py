"""
Hybrid RAG Engine for the AI Student Email & Deadline Management System.

Combines deterministic SQL queries (for recency, sorting, counts, overdue tasks,
and structured deadlines/placements) with cached semantic vector search +
per-user TF-IDF scoring over student emails, while supporting multi-turn
follow-ups and strict zero-hallucination citations.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)

_QUERY_TERM_RE = re.compile(r"[a-zA-Z0-9_]{2,}")
_COUNT_RE = re.compile(r"\b(?:latest|last|recent|top|newest|show)\s+(\d{1,2})\b", re.IGNORECASE)
_ORDINAL_PATTERNS = [
    (re.compile(r"\b(?:first|1st|#1)\b", re.IGNORECASE), 0),
    (re.compile(r"\b(?:second|2nd|#2)\b", re.IGNORECASE), 1),
    (re.compile(r"\b(?:third|3rd|#3)\b", re.IGNORECASE), 2),
    (re.compile(r"\b(?:fourth|4th|#4)\b", re.IGNORECASE), 3),
    (re.compile(r"\b(?:last\s+one|latest\s+one)\b", re.IGNORECASE), -1),
]
_FOLLOWUP_TRIGGER_RE = re.compile(
    r"\b(?:"
    r"it|its|them|they|those|these|that\s+(?:email|mail|one|drive|company|exam|assignment|scholarship|deadline|task)|"
    r"this\s+(?:email|mail|one|drive|company|exam|assignment|scholarship|deadline|task)|"
    r"first\s+one|second\s+one|third\s+one|last\s+one|1st|2nd|3rd|"
    r"tell\s+me\s+more|more\s+details?|full\s+(?:details|summary)|elaborate|explain\s+more|"
    r"who\s+sent\s+(?:it|that|this)|when\s+is\s+(?:it|that)\s+due|"
    r"what\s+documents|required\s+documents|how\s+(?:do\s+i|to)\s+apply|"
    r"am\s+i\s+eligible|can\s+i\s+apply|eligibility|"
    r"show\s+more|any\s+more"
    r")\b",
    re.IGNORECASE,
)
_CATEGORY_PIVOT_RE = re.compile(
    r"^(?:what\s+about|how\s+about|and\s+(?:for|about)|any\s+for)\s+(.+)$",
    re.IGNORECASE,
)

_RAG_STOP_WORDS = frozenset(
    {
        "the", "and", "for", "with", "this", "that", "from", "your", "you", "are",
        "was", "were", "will", "have", "has", "had", "been", "not", "but", "can",
        "could", "would", "should", "what", "when", "where", "which", "who", "how",
        "into", "about", "all", "any", "show", "find", "list", "give", "tell",
        "please", "latest", "recent", "newest", "last", "email", "emails", "mail",
        "mails", "related", "mention", "does", "did", "there", "more", "some",
    }
)

_SEMANTIC_SYNONYM_GROUPS: list[tuple[frozenset[str], str]] = [
    (
        frozenset({"scholarship", "scholarships", "financial", "aid", "fellowship", "grant", "bursary", "waiver", "merit", "funding"}),
        "scholarship financial aid fellowship grant merit income certificate welfare",
    ),
    (
        frozenset({"placement", "placements", "recruitment", "recruiting", "hiring", "campus", "drive", "company", "companies", "job", "jobs", "offer", "ctc", "lpa"}),
        "placement recruitment hiring campus drive company role package ctc career",
    ),
    (
        frozenset({"internship", "internships", "intern", "trainee", "stipend", "apprentice", "summer"}),
        "internship intern trainee stipend summer opportunity role",
    ),
    (
        frozenset({"exam", "exams", "examination", "examinations", "midterm", "endsem", "test", "quiz", "viva", "timetable", "hall", "ticket", "seating"}),
        "examination exam midterm endsem viva timetable hall ticket seating",
    ),
    (
        frozenset({"assignment", "assignments", "homework", "lab", "coursework", "project", "submission", "report", "moodle", "gradescope"}),
        "assignment homework lab coursework project submission submit report",
    ),
    (
        frozenset({"fee", "fees", "tuition", "challan", "payment", "pay", "dues", "fine", "hostel", "charges"}),
        "fee tuition challan payment dues finance accounts",
    ),
    (
        frozenset({"announcement", "announcements", "circular", "circulars", "notice", "notices", "holiday", "closed", "registrar", "dean"}),
        "announcement circular notice registrar holiday college closed",
    ),
    (
        frozenset({"event", "events", "workshop", "hackathon", "seminar", "webinar", "fest", "symposium", "auditorium"}),
        "event workshop hackathon seminar webinar symposium showcase",
    ),
    (
        frozenset({"deadline", "deadlines", "due", "closing", "expires", "urgent", "immediate", "attention", "reply"}),
        "deadline due closing submit urgent immediate attention response",
    ),
]


def _fmt_dt(dt: datetime | None, include_time: bool = True) -> str:
    if not dt:
        return "Date unknown"
    if not include_time:
        return dt.strftime("%b %d, %Y")
    return dt.strftime("%b %d, %Y, %I:%M %p")


def _safe_json_list(raw_val) -> list:
    if isinstance(raw_val, list):
        return raw_val
    if not raw_val:
        return []
    try:
        parsed = json.loads(raw_val)
        return parsed if isinstance(parsed, list) else []
    except Exception:
        return []


def _safe_json_dict(raw_val) -> dict:
    if isinstance(raw_val, dict):
        return raw_val
    if not raw_val:
        return {}
    try:
        parsed = json.loads(raw_val)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def _format_deadline_entry(d: dict) -> str:
    if not isinstance(d, dict):
        return str(d)
    date_str = d.get("date_str") or d.get("formatted_date") or d.get("raw_text") or ""
    time_str = d.get("time_str")
    if time_str and time_str not in date_str:
        return f"{date_str} at {time_str}".strip()
    return date_str or "Scheduled deadline"


def _parse_deadline_dt(d: dict) -> datetime | None:
    if not isinstance(d, dict):
        return None
    for key in ("parsed_date", "iso_date", "formatted_date", "date_str", "raw_text"):
        val = d.get(key)
        if not val or not isinstance(val, str):
            continue
        cleaned = val.strip()
        try:
            dt = datetime.fromisoformat(cleaned)
            return dt.replace(tzinfo=None) if dt.tzinfo else dt
        except ValueError:
            pass
        for fmt in (
            "%Y-%m-%d %H:%M",
            "%Y-%m-%d",
            "%d %B %Y at %I:%M %p",
            "%B %d, %Y at %I:%M %p",
            "%b %d, %Y %I:%M %p",
            "%b %d, %Y",
            "%d %B %Y",
            "%B %d, %Y",
        ):
            try:
                return datetime.strptime(cleaned, fmt)
            except ValueError:
                continue
    return None


def _email_to_dict(
    email_obj_or_row,
    summary_text: str | None = None,
    detailed_summary: str | None = None,
    key_points: list | None = None,
    vec: list[float] | None = None,
    body_snippet: str = "",
) -> dict:
    rec_dt = getattr(email_obj_or_row, "received_date", None)
    deadlines = _safe_json_list(getattr(email_obj_or_row, "deadlines", None))
    actions = _safe_json_list(getattr(email_obj_or_row, "action_items", None))
    insights = _safe_json_dict(getattr(email_obj_or_row, "ai_insights", None))

    short_sum = summary_text or ""
    if not short_sum and hasattr(email_obj_or_row, "summaries"):
        sums = getattr(email_obj_or_row, "summaries", None)
        if sums:
            first_s = sums[0]
            short_sum = first_s.short_summary or ""
            detailed_summary = detailed_summary or first_s.detailed_summary or ""
            if key_points is None and hasattr(first_s, "get_key_points"):
                key_points = first_s.get_key_points()

    if not body_snippet and hasattr(email_obj_or_row, "body"):
        raw_body = getattr(email_obj_or_row, "body", None) or ""
        body_snippet = raw_body[:380]

    insights_tokens = []
    if insights:
        plc = insights.get("placement_internship_info") or {}
        if plc.get("company"):
            insights_tokens.append(str(plc["company"]))
        if plc.get("role"):
            insights_tokens.append(str(plc["role"]))
        if plc.get("compensation"):
            insights_tokens.append(str(plc["compensation"]))
        sch = insights.get("scholarship_info") or {}
        if sch.get("benefit_amount"):
            insights_tokens.append(str(sch["benefit_amount"]))
        for doc in sch.get("required_documents") or []:
            insights_tokens.append(str(doc))
        exm = insights.get("exam_assignment_info") or {}
        if exm.get("course_or_subject"):
            insights_tokens.append(str(exm["course_or_subject"]))
        if exm.get("assessment_type"):
            insights_tokens.append(str(exm["assessment_type"]))
        for req_item in exm.get("requirements") or []:
            insights_tokens.append(str(req_item))

    subject = getattr(email_obj_or_row, "subject", None) or "(No Subject)"
    sender = getattr(email_obj_or_row, "sender", None) or ""
    category = getattr(email_obj_or_row, "category", None) or "General Notifications"
    priority = getattr(email_obj_or_row, "priority", None) or "Medium"

    search_text = " ".join(
        part
        for part in [
            subject,
            sender,
            category,
            short_sum,
            " ".join(insights_tokens),
            " ".join(str(a) for a in actions[:3]),
        ]
        if part
    ).lower()

    return {
        "id": email_obj_or_row.id,
        "subject": subject,
        "sender": sender,
        "received_date": rec_dt,
        "received_date_str": _fmt_dt(rec_dt, include_time=True),
        "received_date_short": _fmt_dt(rec_dt, include_time=False),
        "category": category,
        "priority": priority,
        "is_read": bool(getattr(email_obj_or_row, "is_read", False)),
        "is_important": bool(getattr(email_obj_or_row, "is_important", False)),
        "response_required": bool(getattr(email_obj_or_row, "response_required", False)),
        "response_reason": getattr(email_obj_or_row, "response_reason", None) or "",
        "deadlines": deadlines,
        "actions": [str(a) for a in actions],
        "summary": short_sum,
        "detailed_summary": detailed_summary or "",
        "key_points": key_points or [],
        "insights": insights,
        "body_snippet": body_snippet,
        "vec": vec,
        "search_text": search_text,
    }


def _task_to_dict(task_obj, email_map: dict[int, dict] | None = None) -> dict:
    linked = email_map.get(task_obj.email_id) if (email_map and task_obj.email_id) else None
    due_dt = getattr(task_obj, "due_date", None)
    return {
        "id": task_obj.id,
        "email_id": getattr(task_obj, "email_id", None),
        "title": getattr(task_obj, "title", "") or "Task",
        "category": getattr(task_obj, "category", "") or "General",
        "priority": getattr(task_obj, "priority", "") or "Medium",
        "status": getattr(task_obj, "status", "") or "Pending",
        "due_date": due_dt,
        "due_date_str": _fmt_dt(due_dt, include_time=True) if due_dt else "No due date set",
        "email_subject": linked["subject"] if linked else None,
        "email_received_date": linked["received_date_str"] if linked else None,
        "email_sender": linked["sender"] if linked else None,
        "email_dict": linked,
    }


def _make_source(email_dict: dict) -> dict:
    return {
        "id": email_dict["id"],
        "subject": email_dict["subject"],
        "sender": email_dict["sender"],
        "received_date": email_dict["received_date_str"],
        "received_date_short": email_dict["received_date_short"],
        "category": email_dict["category"],
        "priority": email_dict["priority"],
        "url": f"/emails/{email_dict['id']}",
    }


def _dedupe_sources(email_dicts: list[dict], limit: int = 10) -> list[dict]:
    seen: set[int] = set()
    sources: list[dict] = []
    for e in email_dicts:
        eid = e.get("id")
        if not eid or eid in seen:
            continue
        seen.add(eid)
        sources.append(_make_source(e))
        if len(sources) >= limit:
            break
    return sources


class StudentRAGService:
    """Fast, hybrid, zero-hallucination RAG Q&A service grounded in user records."""

    @staticmethod
    def extract_query_terms(query: str) -> list[str]:
        seen: set[str] = set()
        terms: list[str] = []
        for raw in _QUERY_TERM_RE.findall((query or "").lower()):
            if raw in _RAG_STOP_WORDS or len(raw) < 3 or raw in seen:
                continue
            seen.add(raw)
            terms.append(raw)
            if len(terms) >= 8:
                break
        return terms

    @staticmethod
    def expand_semantic_query(query: str) -> str:
        tokens = set(_QUERY_TERM_RE.findall((query or "").lower()))
        additions: list[str] = []
        for triggers, expansion in _SEMANTIC_SYNONYM_GROUPS:
            if tokens & triggers:
                additions.append(expansion)
        if not additions:
            return query
        return f"{query} " + " ".join(additions)

    @staticmethod
    def _is_followup_query(q_norm: str, prev_sources: list[dict]) -> bool:
        if not prev_sources or not q_norm:
            return False
        if _FOLLOWUP_TRIGGER_RE.search(q_norm):
            return True
        return bool(_CATEGORY_PIVOT_RE.match(q_norm))

    @staticmethod
    def _get_prev_context(conversation_history: list[dict] | None) -> tuple[str | None, list[dict]]:
        if not conversation_history:
            return None, []
        prev_user = None
        prev_sources: list[dict] = []
        for msg in reversed(conversation_history):
            sender = msg.get("sender")
            if not prev_sources and sender == "assistant" and msg.get("sources"):
                prev_sources = [s for s in msg["sources"] if isinstance(s, dict) and s.get("id")]
            elif prev_user is None and sender == "user" and msg.get("message"):
                prev_user = str(msg["message"]).strip()
            if prev_sources and prev_user:
                break
        return prev_user, prev_sources

    @staticmethod
    def classify_intent(q_norm: str) -> str:
        """Deterministic intent router ordering structured SQL intents before semantic search."""
        if re.search(r"\b(?:how many|total|count|summary of|mailbox stats)\b", q_norm) and any(
            w in q_norm for w in ("email", "emails", "mail", "mails", "task", "tasks", "unread")
        ):
            return "stats"

        if re.search(r"\b(overdue|past due|missed deadline|missed due)\b", q_norm):
            return "overdue_tasks"

        if any(
            phrase in q_norm
            for phrase in (
                "complete this week",
                "do this week",
                "tasks this week",
                "due this week",
                "deadlines this week",
                "this week",
            )
        ):
            return "this_week"

        if any(
            phrase in q_norm
            for phrase in (
                "which companies",
                "what companies",
                "companies have announced",
                "companies hiring",
                "announced recruitment",
                "recruiting companies",
            )
        ):
            return "companies_list"

        if any(
            phrase in q_norm
            for phrase in (
                "immediate attention",
                "require attention",
                "needs attention",
                "urgent email",
                "urgent mail",
                "require reply",
                "need reply",
                "response required",
                "respond to",
            )
        ):
            return "immediate_attention"

        if any(w in q_norm for w in ("scholarship", "scholarships", "financial aid", "fellowship", "bursary")):
            return "scholarships"

        if any(w in q_norm for w in ("internship", "internships", "intern ", "summer intern", "intern opening")):
            return "internships"

        if any(w in q_norm for w in ("placement", "placements", "campus drive", "recruitment", "am i eligible")):
            return "placements"

        if any(
            w in q_norm
            for w in ("next exam", "examination", "examinations", "exam schedule", "midterm", "endsem", "viva", "hall ticket")
        ):
            return "examinations"

        if any(
            phrase in q_norm
            for phrase in (
                "college announcement",
                "college announcements",
                "summarize announcements",
                "latest announcements",
                "campus notice",
                "circulars",
                "announcements",
            )
        ):
            return "announcements"

        if any(
            phrase in q_norm
            for phrase in (
                "pending assignment",
                "assignments are pending",
                "which assignment",
                "my assignments",
                "homework pending",
            )
        ) or ("assignment" in q_norm and "pending" in q_norm):
            return "pending_assignments"

        if "pending task" in q_norm or "what tasks" in q_norm or "my tasks" in q_norm:
            return "pending_tasks"

        if (
            "upcoming deadline" in q_norm
            or "deadlines" in q_norm
            or "my deadline" in q_norm
        ):
            return "deadlines"

        if re.search(r"\b(?:latest|recent|newest|last)\b", q_norm) and re.search(
            r"\b(?:email|emails|mail|mails|messages)\b", q_norm
        ):
            return "latest_emails"

        return "semantic_rag"

    @staticmethod
    def _parse_requested_count(q_norm: str, default: int = 10, max_limit: int = 25) -> int:
        m = _COUNT_RE.search(q_norm)
        if not m:
            m = re.search(r"\b(\d{1,2})\b", q_norm)
        if m:
            try:
                return max(1, min(max_limit, int(m.group(1))))
            except ValueError:
                pass
        return default

    # =========================================================================
    # PUBLIC ENTRYPOINTS (DB-BACKED & IN-MEMORY TEST-COMPATIBLE)
    # =========================================================================
    def answer_user_query(
        self,
        engine,
        user_id: int,
        query: str,
        conversation_history: list[dict] | None = None,
    ) -> dict:
        """
        High-speed, hybrid RAG Q&A over a student's SQL database.
        Reuses persisted embeddings without recomputation and caches per-revision results.
        """
        from app import get_engine_cache_id
        from app.models import Email, db
        from app.services.cache_service import app_cache

        eng_id = get_engine_cache_id()
        rev_email = app_cache.get_revision(eng_id, user_id, "email")
        rev_task = app_cache.get_revision(eng_id, user_id, "task")
        q_norm = re.sub(r"\s+", " ", (query or "").lower().strip())

        prev_user, prev_sources = self._get_prev_context(conversation_history)
        is_followup = self._is_followup_query(q_norm, prev_sources)

        if is_followup:
            src_sig = ",".join(str(s["id"]) for s in prev_sources[:8])
            ctx_hash = hashlib.md5(f"{prev_user or ''}|{src_sig}".encode()).hexdigest()[:12]
            cache_key = (eng_id, user_id, rev_email, rev_task, q_norm, ctx_hash)
        else:
            cache_key = (eng_id, user_id, rev_email, rev_task, q_norm)

        cached = app_cache.chat_reply_cache.get(cache_key)
        if cached is not None:
            return cached

        if is_followup:
            pivot = _CATEGORY_PIVOT_RE.match(q_norm)
            if pivot:
                pivoted_query = pivot.group(1).strip()
                res = self._dispatch_db_intent(
                    engine, user_id, pivoted_query, pivoted_query.lower(), eng_id, rev_email
                )
            else:
                res = self._answer_db_followup(engine, user_id, query, q_norm, prev_sources)
            rev_email = app_cache.get_revision(eng_id, user_id, "email")
            cache_key = (eng_id, user_id, rev_email, rev_task, q_norm, ctx_hash)
            app_cache.chat_reply_cache.set(cache_key, res, ttl=60.0)
            return res

        # Quick check if user has zero records at all cleanly before returning empty-state guidance
        intent = self.classify_intent(q_norm)
        res = self._dispatch_db_intent(engine, user_id, query, q_norm, eng_id, rev_email, intent=intent)

        # Ensure consistent empty mailbox explanation when user has no emails and no tasks yet
        if not res.get("sources") and res.get("_check_empty_mailbox"):
            has_any_email = db.session.query(Email.id).filter_by(user_id=user_id).first() is not None
            if not has_any_email:
                res = {
                    "answer": (
                        "You don't have any imported emails yet. Please import emails via "
                        "Gmail Inbox or upload an email first, and I will answer your questions strictly from them."
                    ),
                    "sources": [],
                    "intent": intent,
                }

        res.pop("_check_empty_mailbox", None)
        res.setdefault("intent", intent)
        # Re-read revision in case lazy embedding computation committed during this request
        rev_email = app_cache.get_revision(eng_id, user_id, "email")
        cache_key = (eng_id, user_id, rev_email, rev_task, q_norm)
        app_cache.chat_reply_cache.set(cache_key, res, ttl=60.0)
        return res

    def answer_email_query(
        self,
        engine,
        query: str,
        user_emails,
        user_tasks=None,
        conversation_history: list[dict] | None = None,
        user_profile=None,
    ) -> dict:
        """
        Hybrid RAG Q&A grounded strictly in supplied in-memory email/task objects.
        Shares the same intent router, semantic ranker, and response formatters.
        """
        if not user_emails and not user_tasks:
            return {
                "answer": "You don't have any emails uploaded yet. Please paste or upload your emails first, and I will be happy to answer questions about them!",
                "sources": [],
                "intent": "empty",
            }

        email_dicts: list[dict] = []
        email_by_id: dict[int, dict] = {}
        for e in (user_emails or []):
            vec = engine.get_or_compute_email_embedding(e)
            ed = _email_to_dict(e, vec=vec)
            email_dicts.append(ed)
            if ed["id"] is not None:
                email_by_id[ed["id"]] = ed

        task_dicts = [_task_to_dict(t, email_by_id) for t in (user_tasks or [])]
        q_norm = re.sub(r"\s+", " ", (query or "").lower().strip())

        _prev_user, prev_sources = self._get_prev_context(conversation_history)
        if self._is_followup_query(q_norm, prev_sources):
            pivot = _CATEGORY_PIVOT_RE.match(q_norm)
            if pivot:
                pq = pivot.group(1).strip()
                q_norm = pq.lower()
                query = pq
            else:
                target_ids = self._select_followup_ids(q_norm, prev_sources)
                targets = [email_by_id[tid] for tid in target_ids if tid in email_by_id]
                return self._format_followup_answer(
                    engine, query, q_norm, targets, task_dicts, user_profile
                )

        intent = self.classify_intent(q_norm)
        now = datetime.utcnow()

        if intent == "latest_emails":
            limit_n = self._parse_requested_count(q_norm, default=10)
            ordered = sorted(
                email_dicts,
                key=lambda e: e["received_date"] or datetime.min,
                reverse=True,
            )[:limit_n]
            return self._format_latest_emails_answer(ordered, limit_n, len(email_dicts))

        if intent == "overdue_tasks":
            overdue = [
                t for t in task_dicts
                if t["status"] != "Completed" and (t["status"] == "Overdue" or (t["due_date"] and t["due_date"] < now))
            ]
            overdue.sort(key=lambda t: t["due_date"] or datetime.max)
            return self._format_overdue_tasks_answer(overdue, now)

        if intent == "this_week":
            return self._format_this_week_answer(task_dicts, email_dicts, now)

        if intent == "pending_tasks":
            active = [t for t in task_dicts if t["status"] in ("Pending", "In Progress", "Overdue")]
            active.sort(key=lambda t: t["due_date"] or datetime.max)
            return self._format_tasks_answer(active)

        if intent == "pending_assignments":
            assign_tasks = [
                t for t in task_dicts
                if t["status"] != "Completed"
                and ("assignment" in t["category"].lower() or "assignment" in t["title"].lower() or "homework" in t["title"].lower())
            ]
            assign_emails = [
                e for e in email_dicts
                if e["category"] in ("Assignments",) or "assignment" in e["subject"].lower()
            ]
            assign_emails.sort(key=lambda e: e["received_date"] or datetime.min, reverse=True)
            return self._format_assignments_answer(assign_tasks, assign_emails)

        if intent == "deadlines":
            active_tasks = [t for t in task_dicts if t["status"] != "Completed" and t["due_date"] is not None]
            active_tasks.sort(key=lambda t: t["due_date"])
            dl_emails = [e for e in email_dicts if e["deadlines"]]
            dl_emails.sort(key=lambda e: e["received_date"] or datetime.min, reverse=True)
            return self._format_deadlines_answer(dl_emails, active_tasks, now)

        if intent == "companies_list":
            plc_emails = [
                e for e in email_dicts
                if e["category"] in ("Placements", "Placement Updates", "Internships")
                or any(k in e["search_text"] for k in ("placement", "recruitment", "hiring", "campus drive", "internship"))
            ]
            return self._format_companies_answer(engine, plc_emails, user_profile)

        if intent == "placements":
            plc_emails = [
                e for e in email_dicts
                if e["category"] in ("Placements", "Placement Updates")
                or any(k in e["search_text"] for k in ("placement", "campus drive", "recruitment"))
            ]
            plc_emails.sort(key=lambda e: e["received_date"] or datetime.min, reverse=True)
            return self._format_placements_answer(engine, plc_emails, q_norm, user_profile)

        if intent == "internships":
            int_emails = [
                e for e in email_dicts
                if e["category"] == "Internships" or "intern" in e["search_text"]
            ]
            int_emails.sort(key=lambda e: e["received_date"] or datetime.min, reverse=True)
            return self._format_internships_answer(engine, int_emails)

        if intent == "scholarships":
            sch_emails = [
                e for e in email_dicts
                if e["category"] in ("Scholarships", "Scholarships & Aid")
                or any(k in e["search_text"] for k in ("scholarship", "financial aid", "fellowship", "stipend"))
            ]
            sch_emails.sort(key=lambda e: e["received_date"] or datetime.min, reverse=True)
            return self._format_scholarships_answer(sch_emails)

        if intent == "examinations":
            exam_emails = [
                e for e in email_dicts
                if e["category"] == "Examinations"
                or any(k in e["search_text"] for k in ("exam", "examination", "midterm", "endsem", "viva", "hall ticket"))
            ]
            return self._format_examinations_answer(exam_emails, now)

        if intent == "immediate_attention":
            return self._format_immediate_attention_answer(email_dicts, now)

        if intent == "announcements":
            ann = [
                e for e in email_dicts
                if e["category"] in ("College Announcements", "General Announcements")
                or any(k in e["search_text"] for k in ("announcement", "circular", "notice", "holiday"))
            ]
            ann.sort(key=lambda e: e["received_date"] or datetime.min, reverse=True)
            return self._format_announcements_answer(ann)

        if intent == "stats":
            unread_cnt = sum(1 for e in email_dicts if not e["is_read"])
            reply_cnt = sum(1 for e in email_dicts if e["response_required"])
            high_cnt = sum(1 for e in email_dicts if e["priority"] in ("High", "Critical"))
            pending_cnt = sum(1 for t in task_dicts if t["status"] in ("Pending", "In Progress", "Overdue"))
            overdue_cnt = sum(1 for t in task_dicts if t["status"] == "Overdue")
            return self._format_stats_answer(
                len(email_dicts), unread_cnt, reply_cnt, high_cnt, pending_cnt, overdue_cnt
            )

        # Hybrid semantic search over in-memory emails
        tfidf_bundle = self._build_tfidf_index(email_dicts)
        top_matches = self._rank_candidates(engine, query, email_dicts, tfidf_bundle=tfidf_bundle)
        return self._format_semantic_answer(query, top_matches, len(email_dicts))

    # =========================================================================
    # DB INTENT DISPATCHERS (SQL QUERIES + INDEXED CACHED VECTOR RETRIEVAL)
    # =========================================================================
    def _dispatch_db_intent(
        self,
        engine,
        user_id: int,
        query: str,
        q_norm: str,
        eng_id: int,
        rev_email: int,
        intent: str | None = None,
    ) -> dict:
        from sqlalchemy import func, or_
        from sqlalchemy.orm import load_only

        from app.models import (
            Email,
            EmailSummary,
            PlacementRequirement,
            Task,
            UserProfile,
            db,
        )

        intent = intent or self.classify_intent(q_norm)
        now = datetime.utcnow()

        if intent == "latest_emails":
            limit_n = self._parse_requested_count(q_norm, default=10)
            total_count = db.session.query(Email.id).filter_by(user_id=user_id).count()
            if total_count == 0:
                return {"answer": "", "sources": [], "_check_empty_mailbox": True, "intent": intent}
            rows = (
                db.session.query(Email, EmailSummary.short_summary)
                .outerjoin(EmailSummary, EmailSummary.email_id == Email.id)
                .filter(Email.user_id == user_id)
                .order_by(Email.received_date.desc())
                .limit(limit_n)
                .all()
            )
            emails = [_email_to_dict(e, summary_text=short_sum) for e, short_sum in rows]
            res = self._format_latest_emails_answer(emails, limit_n, total_count)
            res["intent"] = intent
            return res

        if intent == "stats":
            total_emails = db.session.query(func.count(Email.id)).filter(Email.user_id == user_id).scalar() or 0
            unread_emails = db.session.query(func.count(Email.id)).filter(Email.user_id == user_id, Email.is_read.is_(False)).scalar() or 0
            reply_emails = db.session.query(func.count(Email.id)).filter(Email.user_id == user_id, Email.response_required.is_(True)).scalar() or 0
            high_emails = db.session.query(func.count(Email.id)).filter(Email.user_id == user_id, Email.priority.in_(["High", "Critical"])).scalar() or 0
            pending_tasks = db.session.query(func.count(Task.id)).filter(Task.user_id == user_id, Task.status.in_(["Pending", "In Progress", "Overdue"])).scalar() or 0
            overdue_tasks = db.session.query(func.count(Task.id)).filter(Task.user_id == user_id, Task.status != "Completed", or_(Task.status == "Overdue", Task.due_date < now)).scalar() or 0
            res = self._format_stats_answer(total_emails, unread_emails, reply_emails, high_emails, pending_tasks, overdue_tasks)
            res["intent"] = intent
            return res

        if intent == "overdue_tasks":
            tasks = (
                Task.query.filter(
                    Task.user_id == user_id,
                    Task.status != "Completed",
                    or_(Task.status == "Overdue", Task.due_date < now),
                )
                .options(load_only(Task.id, Task.email_id, Task.title, Task.category, Task.priority, Task.status, Task.due_date))
                .order_by(Task.due_date.asc().nullslast())
                .limit(20)
                .all()
            )
            email_map = self._fetch_linked_emails_map(user_id, [t.email_id for t in tasks if t.email_id])
            res = self._format_overdue_tasks_answer([_task_to_dict(t, email_map) for t in tasks], now)
            res["intent"] = intent
            return res

        if intent == "pending_tasks":
            tasks = (
                Task.query.filter(
                    Task.user_id == user_id,
                    Task.status.in_(["Pending", "In Progress", "Overdue"]),
                )
                .options(load_only(Task.id, Task.email_id, Task.title, Task.category, Task.priority, Task.status, Task.due_date))
                .order_by(Task.due_date.asc().nullslast())
                .limit(15)
                .all()
            )
            email_map = self._fetch_linked_emails_map(user_id, [t.email_id for t in tasks if t.email_id])
            res = self._format_tasks_answer([_task_to_dict(t, email_map) for t in tasks])
            res["intent"] = intent
            return res

        if intent == "this_week":
            week_end = now + timedelta(days=7)
            tasks = (
                Task.query.filter(
                    Task.user_id == user_id,
                    Task.status != "Completed",
                    Task.due_date.isnot(None),
                    Task.due_date <= week_end,
                )
                .options(load_only(Task.id, Task.email_id, Task.title, Task.category, Task.priority, Task.status, Task.due_date))
                .order_by(Task.due_date.asc())
                .limit(20)
                .all()
            )
            dl_rows = (
                db.session.query(Email, EmailSummary.short_summary)
                .outerjoin(EmailSummary, EmailSummary.email_id == Email.id)
                .filter(Email.user_id == user_id, Email.deadlines.isnot(None), Email.deadlines != "[]")
                .order_by(Email.received_date.desc())
                .limit(30)
                .all()
            )
            dl_emails = [_email_to_dict(e, summary_text=ss) for e, ss in dl_rows]
            email_map = self._fetch_linked_emails_map(user_id, [t.email_id for t in tasks if t.email_id])
            res = self._format_this_week_answer([_task_to_dict(t, email_map) for t in tasks], dl_emails, now)
            res["_check_empty_mailbox"] = not res["sources"]
            res["intent"] = intent
            return res

        if intent == "pending_assignments":
            tasks = (
                Task.query.filter(
                    Task.user_id == user_id,
                    Task.status != "Completed",
                    or_(
                        Task.category.ilike("%assignment%"),
                        Task.title.ilike("%assignment%"),
                        Task.title.ilike("%homework%"),
                    ),
                )
                .options(load_only(Task.id, Task.email_id, Task.title, Task.category, Task.priority, Task.status, Task.due_date))
                .order_by(Task.due_date.asc().nullslast())
                .limit(15)
                .all()
            )
            rows = (
                db.session.query(Email, EmailSummary.short_summary)
                .outerjoin(EmailSummary, EmailSummary.email_id == Email.id)
                .filter(
                    Email.user_id == user_id,
                    or_(
                        Email.category == "Assignments",
                        Email.subject.ilike("%assignment%"),
                        Email.subject.ilike("%homework%"),
                    ),
                )
                .order_by(Email.received_date.desc())
                .limit(15)
                .all()
            )
            email_map = self._fetch_linked_emails_map(user_id, [t.email_id for t in tasks if t.email_id])
            res = self._format_assignments_answer(
                [_task_to_dict(t, email_map) for t in tasks],
                [_email_to_dict(e, summary_text=ss) for e, ss in rows],
            )
            res["_check_empty_mailbox"] = not res["sources"]
            res["intent"] = intent
            return res

        if intent == "deadlines":
            tasks = (
                Task.query.filter(
                    Task.user_id == user_id,
                    Task.status != "Completed",
                    Task.due_date.isnot(None),
                )
                .options(load_only(Task.id, Task.email_id, Task.title, Task.category, Task.priority, Task.status, Task.due_date))
                .order_by(Task.due_date.asc())
                .limit(15)
                .all()
            )
            rows = (
                db.session.query(Email, EmailSummary.short_summary)
                .outerjoin(EmailSummary, EmailSummary.email_id == Email.id)
                .filter(Email.user_id == user_id, Email.deadlines.isnot(None), Email.deadlines != "[]")
                .order_by(Email.received_date.desc())
                .limit(20)
                .all()
            )
            email_map = self._fetch_linked_emails_map(user_id, [t.email_id for t in tasks if t.email_id])
            res = self._format_deadlines_answer(
                [_email_to_dict(e, summary_text=ss) for e, ss in rows],
                [_task_to_dict(t, email_map) for t in tasks],
                now,
            )
            res["_check_empty_mailbox"] = not res["sources"] and not tasks
            res["intent"] = intent
            return res

        if intent in ("companies_list", "placements"):
            cats = ["Placements", "Placement Updates"]
            if intent == "companies_list":
                cats.append("Internships")
            rows = (
                db.session.query(Email, EmailSummary.short_summary, PlacementRequirement)
                .outerjoin(EmailSummary, EmailSummary.email_id == Email.id)
                .outerjoin(PlacementRequirement, PlacementRequirement.email_id == Email.id)
                .filter(
                    Email.user_id == user_id,
                    or_(
                        Email.category.in_(cats),
                        Email.subject.ilike("%placement%"),
                        Email.subject.ilike("%recruitment%"),
                        Email.subject.ilike("%campus drive%"),
                        PlacementRequirement.id.isnot(None),
                    ),
                )
                .order_by(Email.received_date.desc())
                .limit(20)
                .all()
            )
            profile = UserProfile.query.filter_by(user_id=user_id).first()
            plc_emails = []
            seen_ids: set[int] = set()
            for e, ss, pr in rows:
                if e.id in seen_ids:
                    continue
                seen_ids.add(e.id)
                ed = _email_to_dict(e, summary_text=ss)
                if pr:
                    ed["placement_req"] = pr
                plc_emails.append(ed)
            if not plc_emails:
                # Hybrid fallback check in cached semantic index before declaring empty
                plc_emails = self._semantic_category_fallback(
                    engine, user_id, eng_id, rev_email, query, ("Placements", "Internships")
                )
            if intent == "companies_list":
                res = self._format_companies_answer(engine, plc_emails, profile)
            else:
                res = self._format_placements_answer(engine, plc_emails, q_norm, profile)
            res["_check_empty_mailbox"] = not res["sources"]
            res["intent"] = intent
            return res

        if intent == "internships":
            rows = (
                db.session.query(Email, EmailSummary.short_summary)
                .outerjoin(EmailSummary, EmailSummary.email_id == Email.id)
                .filter(
                    Email.user_id == user_id,
                    or_(
                        Email.category == "Internships",
                        Email.subject.ilike("%intern%"),
                        Email.ai_insights.ilike('%"opportunity_type": "Internship"%'),
                    ),
                )
                .order_by(Email.received_date.desc())
                .limit(15)
                .all()
            )
            int_emails = [_email_to_dict(e, summary_text=ss) for e, ss in rows]
            if not int_emails:
                int_emails = self._semantic_category_fallback(
                    engine, user_id, eng_id, rev_email, query, ("Internships",)
                )
            res = self._format_internships_answer(engine, int_emails)
            res["_check_empty_mailbox"] = not res["sources"]
            res["intent"] = intent
            return res

        if intent == "scholarships":
            rows = (
                db.session.query(Email, EmailSummary.short_summary)
                .outerjoin(EmailSummary, EmailSummary.email_id == Email.id)
                .filter(
                    Email.user_id == user_id,
                    or_(
                        Email.category.in_(["Scholarships", "Scholarships & Aid"]),
                        Email.subject.ilike("%scholarship%"),
                        Email.subject.ilike("%financial aid%"),
                        Email.subject.ilike("%fellowship%"),
                    ),
                )
                .order_by(Email.received_date.desc())
                .limit(15)
                .all()
            )
            sch_emails = [_email_to_dict(e, summary_text=ss) for e, ss in rows]
            if not sch_emails:
                sch_emails = self._semantic_category_fallback(
                    engine, user_id, eng_id, rev_email, query, ("Scholarships",)
                )
            res = self._format_scholarships_answer(sch_emails)
            res["_check_empty_mailbox"] = not res["sources"]
            res["intent"] = intent
            return res

        if intent == "examinations":
            rows = (
                db.session.query(Email, EmailSummary.short_summary)
                .outerjoin(EmailSummary, EmailSummary.email_id == Email.id)
                .filter(
                    Email.user_id == user_id,
                    or_(
                        Email.category == "Examinations",
                        Email.subject.ilike("%exam%"),
                        Email.subject.ilike("%midterm%"),
                        Email.subject.ilike("%endsem%"),
                        Email.subject.ilike("%viva%"),
                    ),
                )
                .order_by(Email.received_date.desc())
                .limit(15)
                .all()
            )
            exam_emails = [_email_to_dict(e, summary_text=ss) for e, ss in rows]
            if not exam_emails:
                exam_emails = self._semantic_category_fallback(
                    engine, user_id, eng_id, rev_email, query, ("Examinations",)
                )
            res = self._format_examinations_answer(exam_emails, now)
            res["_check_empty_mailbox"] = not res["sources"]
            res["intent"] = intent
            return res

        if intent == "immediate_attention":
            rows = (
                db.session.query(Email, EmailSummary.short_summary)
                .outerjoin(EmailSummary, EmailSummary.email_id == Email.id)
                .filter(
                    Email.user_id == user_id,
                    or_(
                        Email.response_required.is_(True),
                        Email.priority.in_(["High", "Critical"]),
                        Email.is_important.is_(True),
                    ),
                )
                .order_by(Email.received_date.desc())
                .limit(25)
                .all()
            )
            emails = [_email_to_dict(e, summary_text=ss) for e, ss in rows]
            res = self._format_immediate_attention_answer(emails, now)
            res["_check_empty_mailbox"] = not res["sources"]
            res["intent"] = intent
            return res

        if intent == "announcements":
            rows = (
                db.session.query(Email, EmailSummary.short_summary, EmailSummary.key_points)
                .outerjoin(EmailSummary, EmailSummary.email_id == Email.id)
                .filter(
                    Email.user_id == user_id,
                    or_(
                        Email.category.in_(["College Announcements", "General Announcements"]),
                        Email.subject.ilike("%announcement%"),
                        Email.subject.ilike("%circular%"),
                        Email.subject.ilike("%notice%"),
                    ),
                )
                .order_by(Email.received_date.desc())
                .limit(10)
                .all()
            )
            ann_emails = [
                _email_to_dict(e, summary_text=ss, key_points=_safe_json_list(kp))
                for e, ss, kp in rows
            ]
            res = self._format_announcements_answer(ann_emails)
            res["_check_empty_mailbox"] = not res["sources"]
            res["intent"] = intent
            return res

        # General Hybrid Semantic + SQL RAG query
        return self._run_db_semantic_rag(engine, user_id, query, eng_id, rev_email)

    def _fetch_linked_emails_map(self, user_id: int, email_ids: list[int]) -> dict[int, dict]:
        if not email_ids:
            return {}
        from sqlalchemy.orm import load_only

        from app.models import Email

        unique_ids = list({eid for eid in email_ids if eid})
        rows = (
            Email.query.filter(Email.user_id == user_id, Email.id.in_(unique_ids))
            .options(
                load_only(
                    Email.id,
                    Email.subject,
                    Email.sender,
                    Email.received_date,
                    Email.category,
                    Email.priority,
                )
            )
            .all()
        )
        return {e.id: _email_to_dict(e) for e in rows}

    # =========================================================================
    # FOLLOW-UP CONTEXTUAL ENGINE
    # =========================================================================
    @staticmethod
    def _select_followup_ids(q_norm: str, prev_sources: list[dict]) -> list[int]:
        for pat, idx in _ORDINAL_PATTERNS:
            if pat.search(q_norm):
                try:
                    return [prev_sources[idx]["id"]]
                except IndexError:
                    break
        return [s["id"] for s in prev_sources[:5] if s.get("id")]

    def _answer_db_followup(
        self, engine, user_id: int, query: str, q_norm: str, prev_sources: list[dict]
    ) -> dict:
        from app.models import Email, EmailSummary, PlacementRequirement, Task, UserProfile, db

        target_ids = self._select_followup_ids(q_norm, prev_sources)
        if not target_ids:
            return {
                "answer": "I don't have a specific previous email in context yet. Please name the subject or ask a question first.",
                "sources": [],
                "intent": "followup",
            }

        rows = (
            db.session.query(Email, EmailSummary.short_summary, EmailSummary.detailed_summary, EmailSummary.key_points, PlacementRequirement)
            .outerjoin(EmailSummary, EmailSummary.email_id == Email.id)
            .outerjoin(PlacementRequirement, PlacementRequirement.email_id == Email.id)
            .filter(Email.user_id == user_id, Email.id.in_(target_ids))
            .all()
        )
        email_dicts: list[dict] = []
        seen: set[int] = set()
        for e, ss, ds, kp, pr in rows:
            if e.id in seen:
                continue
            seen.add(e.id)
            ed = _email_to_dict(
                e,
                summary_text=ss,
                detailed_summary=ds,
                key_points=_safe_json_list(kp),
                body_snippet=(e.body or "")[:1200],
            )
            if pr:
                ed["placement_req"] = pr
            email_dicts.append(ed)

        # Preserve order of target_ids cleanly
        by_id = {e["id"]: e for e in email_dicts}
        ordered_targets = [by_id[tid] for tid in target_ids if tid in by_id]

        tasks = Task.query.filter(Task.user_id == user_id, Task.email_id.in_(target_ids)).all()
        task_dicts = [_task_to_dict(t, by_id) for t in tasks]
        profile = UserProfile.query.filter_by(user_id=user_id).first()

        res = self._format_followup_answer(engine, query, q_norm, ordered_targets, task_dicts, profile)
        res["intent"] = "followup"
        return res

    def _format_followup_answer(
        self,
        engine,
        query: str,
        q_norm: str,
        targets: list[dict],
        task_dicts: list[dict],
        profile=None,
    ) -> dict:
        if not targets:
            return {
                "answer": "I could not locate the referenced email in your mailbox (it may have been deleted).",
                "sources": [],
                "intent": "followup",
            }

        lines = [f'Follow-up answer for **"{query}"** based on the referenced email(s):\n']

        if any(w in q_norm for w in ("eligible", "eligibility", "can i apply")):
            for e in targets:
                pr = e.get("placement_req") or engine.parse_placement_requirements(e["body_snippet"], e["subject"])
                if profile is not None:
                    ev = engine.check_placement_eligibility(profile, pr)
                    status = ev.get("status", "Needs Verification")
                    reasons = ev.get("reasons", [])
                else:
                    status = "Profile incomplete"
                    reasons = ["Set your CGPA, branch, and batch in Profile & Academic to verify eligibility."]
                lines.append(f"- **[{e['subject']}](/emails/{e['id']})** (`{e['received_date_short']}`)")
                lines.append(f"  Eligibility Status: **{status}**")
                if reasons:
                    lines.append(f"  Criteria check: {'; '.join(reasons[:3])}")
            return {"answer": "\n".join(lines), "sources": _dedupe_sources(targets), "intent": "followup"}

        if any(w in q_norm for w in ("deadline", "when", "due", "last date")):
            for e in targets:
                lines.append(f"- **[{e['subject']}](/emails/{e['id']})** (Received: `{e['received_date_str']}`)")
                if e["deadlines"]:
                    dl_txt = ", ".join(_format_deadline_entry(d) for d in e["deadlines"])
                    lines.append(f"  Deadline: **{dl_txt}**")
                else:
                    matching_t = [t for t in task_dicts if t.get("email_id") == e["id"] and t.get("due_date")]
                    if matching_t:
                        lines.append(f"  Linked Task Due: **{matching_t[0]['due_date_str']}**")
                    else:
                        lines.append("  Deadline: **No deadline date was mentioned in this email.**")
            return {"answer": "\n".join(lines), "sources": _dedupe_sources(targets), "intent": "followup"}

        if any(w in q_norm for w in ("document", "documents", "requirements", "bring", "how to apply")):
            for e in targets:
                lines.append(f"- **[{e['subject']}](/emails/{e['id']})** (`{e['received_date_short']}`)")
                sch = e["insights"].get("scholarship_info") or {}
                exm = e["insights"].get("exam_assignment_info") or {}
                docs = (sch.get("required_documents") or []) + (exm.get("requirements") or [])
                if docs:
                    lines.append(f"  Required items: {', '.join(docs)}")
                elif e["actions"]:
                    lines.append(f"  Action steps: {'; '.join(e['actions'][:3])}")
                elif e["body_snippet"]:
                    lines.append(f"  Details: {e['body_snippet'][:240]}")
                else:
                    lines.append("  No specific document requirements were listed in this email.")
            return {"answer": "\n".join(lines), "sources": _dedupe_sources(targets), "intent": "followup"}

        # Default rich drill-down / summary on referenced email(s)
        for e in targets[:3]:
            lines.append(f"### [{e['subject']}](/emails/{e['id']})")
            lines.append(f"- **From:** `{e['sender']}` | **Received:** `{e['received_date_str']}` | **Priority:** `{e['priority']}`")
            detail_txt = e["detailed_summary"] or e["summary"] or e["body_snippet"]
            if detail_txt:
                lines.append(f"- **Summary:** {detail_txt}")
            if e["key_points"]:
                lines.append("- **Key Points:** " + " ; ".join(str(kp) for kp in e["key_points"][:4]))
            if e["deadlines"]:
                lines.append("- **Deadlines:** " + ", ".join(_format_deadline_entry(d) for d in e["deadlines"]))
            if e["actions"]:
                lines.append("- **Actions:** " + "; ".join(e["actions"][:3]))
            if e["response_required"]:
                lines.append(f"- **Reply Needed:** Yes ({e['response_reason'] or 'Response expected'})")
            lines.append("")
        return {"answer": "\n".join(lines), "sources": _dedupe_sources(targets), "intent": "followup"}

    # =========================================================================
    # HYBRID SEMANTIC + SQL INDEX ENGINE
    # =========================================================================
    def _build_or_get_db_index(self, engine, user_id: int, eng_id: int, rev_email: int) -> dict | None:
        from sqlalchemy.orm import load_only

        from app.models import Email, EmailSummary, db
        from app.services.cache_service import app_cache

        index_key = (eng_id, user_id, rev_email, "rag_hybrid_index_v2")
        cached = app_cache.rag_cache.get(index_key)
        if cached is not None:
            return cached

        total_emails = db.session.query(Email.id).filter_by(user_id=user_id).count()
        if total_emails == 0:
            return {"total": 0, "entries": [], "tfidf_bundle": None}

        rows = (
            db.session.query(
                Email.id,
                Email.subject,
                Email.sender,
                Email.received_date,
                Email.category,
                Email.priority,
                Email.is_read,
                Email.is_important,
                Email.response_required,
                Email.response_reason,
                Email.deadlines,
                Email.action_items,
                Email.ai_insights,
                Email.content_hash,
                Email.embedding_vector,
                EmailSummary.short_summary,
            )
            .outerjoin(EmailSummary, EmailSummary.email_id == Email.id)
            .filter(Email.user_id == user_id)
            .order_by(Email.received_date.desc())
            .limit(200)
            .all()
        )

        # Lazily compute persisted vectors ONLY for records missing embedding_vector
        missing_ids = [r.id for r in rows if not r.embedding_vector][:50]
        computed_by_id: dict[int, list[float]] = {}
        if missing_ids:
            missing_objs = (
                Email.query.filter(Email.id.in_(missing_ids))
                .options(
                    load_only(
                        Email.id,
                        Email.subject,
                        Email.sender,
                        Email.body,
                        Email.content_hash,
                        Email.embedding_vector,
                    )
                )
                .all()
            )
            for obj in missing_objs:
                computed_by_id[obj.id] = engine.get_or_compute_email_embedding(
                    obj, db_session=db.session
                )
            try:
                db.session.commit()
                rev_email = app_cache.get_revision(eng_id, user_id, "email")
                index_key = (eng_id, user_id, rev_email, "rag_hybrid_index_v2")
            except Exception:
                db.session.rollback()

        entries: list[dict] = []
        for r in rows:
            vec = engine.deserialize_embedding(r.embedding_vector)
            if vec is None:
                vec = computed_by_id.get(r.id)
            if vec is None:
                vec = engine._compute_hash192_vector(r.subject or "", r.sender or "", r.short_summary or "")
            entries.append(_email_to_dict(r, summary_text=r.short_summary, vec=vec))

        tfidf_bundle = self._build_tfidf_index(entries)
        bundle = {"total": total_emails, "entries": entries, "tfidf_bundle": tfidf_bundle}
        app_cache.rag_cache.set(index_key, bundle, ttl=120.0)
        return bundle

    @staticmethod
    def _build_tfidf_index(entries: list[dict]) -> dict | None:
        if not entries:
            return None
        try:
            from sklearn.feature_extraction.text import TfidfVectorizer

            docs = [e["search_text"] or e["subject"] or "email" for e in entries]
            vec = TfidfVectorizer(ngram_range=(1, 2), max_features=3500, sublinear_tf=True)
            mat = vec.fit_transform(docs)
            return {"vectorizer": vec, "matrix": mat}
        except Exception as err:
            logger.debug("TF-IDF index build fallback: %s", err)
            return None

    def _rank_candidates(
        self,
        engine,
        query: str,
        entries: list[dict],
        tfidf_bundle: dict | None = None,
        extra_tfidf_entries_idx: int = 0,
        limit: int = 4,
    ) -> list[tuple[dict, float]]:
        if not entries:
            return []

        terms = self.extract_query_terms(query)
        expanded_query = self.expand_semantic_query(query)
        q_vec_raw = engine.compute_embedding_vector(query, "", query)
        q_vec_exp = (
            engine.compute_embedding_vector(expanded_query, "", expanded_query)
            if expanded_query != query
            else q_vec_raw
        )

        tfidf_scores = None
        if tfidf_bundle is not None:
            try:
                from sklearn.metrics.pairwise import linear_kernel

                q_mat = tfidf_bundle["vectorizer"].transform([expanded_query.lower()])
                tfidf_scores = linear_kernel(q_mat, tfidf_bundle["matrix"]).flatten()
            except Exception:
                tfidf_scores = None

        scored: list[tuple[dict, float]] = []
        base_len = extra_tfidf_entries_idx or (len(tfidf_scores) if tfidf_scores is not None else 0)

        for idx, entry in enumerate(entries):
            vec = entry.get("vec")
            cos_raw = engine._cosine_dot(q_vec_raw, vec) if vec else 0.0
            cos_exp = engine._cosine_dot(q_vec_exp, vec) if vec else 0.0
            vec_score = max(cos_raw, 0.90 * cos_exp)

            tfidf_score = float(tfidf_scores[idx]) if (tfidf_scores is not None and idx < base_len) else 0.0

            subj_lc = (entry.get("subject") or "").lower()
            haystack = f"{entry.get('search_text', '')} {(entry.get('body_snippet') or '').lower()}"
            subj_hits = sum(1 for t in terms if t in subj_lc)
            exact_hits = sum(1 for t in terms if t in haystack)

            lex_score = min(0.45, (subj_hits * 0.16) + (exact_hits * 0.10))
            hybrid = (0.48 * vec_score) + (0.34 * tfidf_score) + lex_score

            # Grounding threshold rejects random out-of-domain queries cleanly
            if exact_hits > 0 and (vec_score >= 0.05 or tfidf_score >= 0.06 or subj_hits > 0) or hybrid >= 0.17:
                scored.append((entry, hybrid))

        scored.sort(key=lambda pair: pair[1], reverse=True)
        return scored[:limit]

    def _semantic_category_fallback(
        self,
        engine,
        user_id: int,
        eng_id: int,
        rev_email: int,
        query: str,
        target_categories: tuple[str, ...],
    ) -> list[dict]:
        bundle = self._build_or_get_db_index(engine, user_id, eng_id, rev_email)
        if not bundle or not bundle["entries"]:
            return []
        ranked = self._rank_candidates(
            engine, query, bundle["entries"], tfidf_bundle=bundle["tfidf_bundle"], limit=6
        )
        return [
            e
            for e, sc in ranked
            if sc >= 0.18 or e.get("category") in target_categories
        ]

    def _run_db_semantic_rag(
        self, engine, user_id: int, query: str, eng_id: int, rev_email: int
    ) -> dict:
        from sqlalchemy import or_
        from sqlalchemy.orm import load_only

        from app.models import Email, EmailSummary, db

        bundle = self._build_or_get_db_index(engine, user_id, eng_id, rev_email)
        if not bundle or bundle["total"] == 0:
            return {"answer": "", "sources": [], "_check_empty_mailbox": True, "intent": "semantic_rag"}

        entries = list(bundle["entries"])
        total_emails = bundle["total"]
        tfidf_bundle = bundle["tfidf_bundle"]
        base_len = len(entries)
        entry_by_id = {e["id"]: e for e in entries}

        terms = self.extract_query_terms(query)
        # Augment candidates cleanly if mailbox > 200 OR query contains rare identifier terms (e.g., token/code)
        if terms and (total_emails > 200 or any("_" in t or any(c.isdigit() for c in t) for t in terms)):
            kw_filters = []
            for t in terms[:4]:
                pat = f"%{t}%"
                kw_filters.extend(
                    [
                        Email.subject.ilike(pat),
                        Email.sender.ilike(pat),
                        Email.category.ilike(pat),
                        Email.body.ilike(pat),
                    ]
                )
            if kw_filters:
                extra_rows = (
                    db.session.query(Email, EmailSummary.short_summary)
                    .outerjoin(EmailSummary, EmailSummary.email_id == Email.id)
                    .filter(Email.user_id == user_id, or_(*kw_filters))
                    .order_by(Email.received_date.desc())
                    .limit(25)
                    .all()
                )
                for e, ss in extra_rows:
                    snippet = (e.body or "")[:360]
                    if e.id in entry_by_id:
                        if not entry_by_id[e.id]["body_snippet"]:
                            entry_by_id[e.id]["body_snippet"] = snippet
                        continue
                    vec = engine.deserialize_embedding(e.embedding_vector) or engine._compute_hash192_vector(
                        e.subject or "", e.sender or "", ss or (e.body or "")[:800]
                    )
                    new_entry = _email_to_dict(e, summary_text=ss, vec=vec, body_snippet=snippet)
                    entry_by_id[e.id] = new_entry
                    entries.append(new_entry)

        top_matches = self._rank_candidates(
            engine,
            query,
            entries,
            tfidf_bundle=tfidf_bundle,
            extra_tfidf_entries_idx=base_len,
            limit=4,
        )

        if not top_matches:
            return {
                "answer": (
                    f'I searched your {total_emails} imported email(s) and found no matching emails for **"{query}"**.\n\n'
                    "Try asking about your latest emails, upcoming deadlines, pending assignments, placement drives, internships, scholarships, or examinations."
                ),
                "sources": [],
                "intent": "semantic_rag",
            }

        # Lazily load short body snippet ONLY for top <=4 matches when summary missing
        need_body_ids = [m[0]["id"] for m in top_matches if not m[0]["summary"] and not m[0]["body_snippet"]]
        if need_body_ids:
            for e_id, bdy in (
                db.session.query(Email.id, Email.body)
                .filter(Email.user_id == user_id, Email.id.in_(need_body_ids))
                .options(load_only(Email.id, Email.body))
                .all()
            ):
                for m_entry, _ in top_matches:
                    if m_entry["id"] == e_id:
                        m_entry["body_snippet"] = (bdy or "")[:320]

        res = self._format_semantic_answer(query, top_matches, total_emails)
        res["intent"] = "semantic_rag"
        return res

    # =========================================================================
    # SHARED ZERO-HALLUCINATION ANSWER FORMATTERS
    # =========================================================================
    @staticmethod
    def _format_latest_emails_answer(emails: list[dict], requested_n: int, total_count: int) -> dict:
        if not emails:
            return {
                "answer": "You do not have any imported emails yet.",
                "sources": [],
                "intent": "latest_emails",
            }

        actual_n = len(emails)
        note = f" (showing all {actual_n} available out of requested {requested_n})" if actual_n < requested_n else ""
        lines = [f"Here are your **latest {actual_n} email(s)** ordered newest first{note} (out of {total_count} total):\n"]

        for idx, e in enumerate(emails, 1):
            flags = []
            if not e["is_read"]:
                flags.append("Unread")
            if e["response_required"]:
                flags.append("Reply Needed")
            flag_str = f" | {' · '.join(flags)}" if flags else ""
            lines.append(f"{idx}. **[{e['subject']}](/emails/{e['id']})**")
            lines.append(
                f"   Received: `{e['received_date_str']}` | From: `{e['sender']}` | `{e['category']}` (`{e['priority']}`){flag_str}"
            )
            snippet = e["summary"] or e["body_snippet"]
            if snippet:
                lines.append(f"   Summary: {snippet[:180]}")

        return {
            "answer": "\n".join(lines),
            "sources": _dedupe_sources(emails, limit=12),
            "intent": "latest_emails",
        }

    @staticmethod
    def _format_stats_answer(
        total_emails: int,
        unread_emails: int,
        reply_emails: int,
        high_emails: int,
        pending_tasks: int,
        overdue_tasks: int,
    ) -> dict:
        if total_emails == 0 and pending_tasks == 0:
            return {
                "answer": "Your mailbox is currently empty (0 emails and 0 tasks).",
                "sources": [],
                "intent": "stats",
            }
        ans = (
            "Here is your live mailbox & task count:\n\n"
            f"- **Total Emails:** `{total_emails}`\n"
            f"- **Unread Emails:** `{unread_emails}`\n"
            f"- **Require Reply:** `{reply_emails}`\n"
            f"- **High-Priority Emails:** `{high_emails}`\n"
            f"- **Pending / Active Tasks:** `{pending_tasks}`\n"
            f"- **Overdue Tasks:** `{overdue_tasks}`"
        )
        return {"answer": ans, "sources": [], "intent": "stats"}

    @staticmethod
    def _format_overdue_tasks_answer(overdue_tasks: list[dict], now: datetime) -> dict:
        if not overdue_tasks:
            return {
                "answer": "You currently have **no overdue tasks**.",
                "sources": [],
                "intent": "overdue_tasks",
            }
        lines = [f"You have **{len(overdue_tasks)} overdue task(s)**:\n"]
        source_emails: list[dict] = []
        for idx, t in enumerate(overdue_tasks[:10], 1):
            days_late = ""
            if t["due_date"]:
                delta = (now - t["due_date"]).days
                if delta >= 1:
                    days_late = f" ({delta} day{'s' if delta != 1 else ''} overdue)"
            lines.append(f"{idx}. **{t['title']}** (`{t['category']}` | Priority: `{t['priority']}`)")
            lines.append(f"   Due: `{t['due_date_str']}`{days_late} | Status: `{t['status']}`")
            if t.get("email_dict"):
                ed = t["email_dict"]
                lines.append(f"   Source: **[{ed['subject']}](/emails/{ed['id']})** (Received: `{ed['received_date_short']}`)")
                source_emails.append(ed)
        return {
            "answer": "\n".join(lines),
            "sources": _dedupe_sources(source_emails),
            "intent": "overdue_tasks",
        }

    @staticmethod
    def _format_this_week_answer(tasks: list[dict], dl_emails: list[dict], now: datetime) -> dict:
        week_end = now + timedelta(days=7)
        urgent_overdue: list[dict] = []
        due_this_week: list[dict] = []
        for t in tasks:
            if not t["due_date"]:
                continue
            if t["due_date"] < now or t["status"] == "Overdue":
                urgent_overdue.append(t)
            elif t["due_date"] <= week_end:
                due_this_week.append(t)

        email_week_items: list[tuple[datetime, dict, dict]] = []
        for e in dl_emails:
            for d in e.get("deadlines") or []:
                dt = _parse_deadline_dt(d)
                if dt and now - timedelta(days=1) <= dt <= week_end:
                    email_week_items.append((dt, e, d))

        if not urgent_overdue and not due_this_week and not email_week_items:
            return {
                "answer": "You have **no tasks or email deadlines due in the next 7 days**.",
                "sources": [],
                "intent": "this_week",
            }

        lines = ["Here is what you should complete **this week**:\n"]
        source_emails: list[dict] = []

        if urgent_overdue:
            lines.append("### Overdue (Complete First)")
            for t in urgent_overdue[:5]:
                src = ""
                if t.get("email_dict"):
                    ed = t["email_dict"]
                    src = f" — from [{ed['subject']}](/emails/{ed['id']}) (`{ed['received_date_short']}`)"
                    source_emails.append(ed)
                lines.append(f"- **{t['title']}** (`{t['priority']}`) — Due: `{t['due_date_str']}`{src}")
            lines.append("")

        if due_this_week or email_week_items:
            lines.append("### Due Within Next 7 Days")
            for t in due_this_week[:8]:
                src = ""
                if t.get("email_dict"):
                    ed = t["email_dict"]
                    src = f" — from [{ed['subject']}](/emails/{ed['id']}) (`{ed['received_date_short']}`)"
                    source_emails.append(ed)
                lines.append(f"- **{t['title']}** (`{t['category']}` | `{t['priority']}`) — Due: `{t['due_date_str']}`{src}")

            seen_eids = {t.get("email_id") for t in due_this_week if t.get("email_id")}
            for _dt, e, d in sorted(email_week_items, key=lambda x: x[0]):
                if e["id"] in seen_eids:
                    continue
                seen_eids.add(e["id"])
                source_emails.append(e)
                lines.append(
                    f"- **[{e['subject']}](/emails/{e['id']})** (Received: `{e['received_date_short']}`) — Due: `{_format_deadline_entry(d)}`"
                )

        return {
            "answer": "\n".join(lines),
            "sources": _dedupe_sources(source_emails),
            "intent": "this_week",
        }

    @staticmethod
    def _format_assignments_answer(assign_tasks: list[dict], assign_emails: list[dict]) -> dict:
        if not assign_tasks and not assign_emails:
            return {
                "answer": "No pending assignments or assignment emails were found in your records.",
                "sources": [],
                "intent": "pending_assignments",
            }

        lines = []
        source_emails: list[dict] = []
        shown_email_ids: set[int] = set()

        if assign_tasks:
            lines.append(f"You have **{len(assign_tasks)} pending assignment task(s)**:\n")
            for idx, t in enumerate(assign_tasks[:8], 1):
                lines.append(f"{idx}. **{t['title']}** (`{t['status']}` | Priority: `{t['priority']}`)")
                lines.append(f"   Due: `{t['due_date_str']}`")
                if t.get("email_dict"):
                    ed = t["email_dict"]
                    shown_email_ids.add(ed["id"])
                    source_emails.append(ed)
                    lines.append(f"   Source: **[{ed['subject']}](/emails/{ed['id']})** (Received: `{ed['received_date_short']}`)")
            lines.append("")

        extra_emails = [e for e in assign_emails if e["id"] not in shown_email_ids]
        if extra_emails:
            header = "### Assignment Emails" if assign_tasks else f"Found **{len(assign_emails)} assignment email(s)**:"
            lines.append(header)
            for e in extra_emails[:6]:
                source_emails.append(e)
                dl = ", ".join(_format_deadline_entry(d) for d in e["deadlines"]) if e["deadlines"] else "Check email details"
                lines.append(
                    f"- **[{e['subject']}](/emails/{e['id']})** (Received: `{e['received_date_short']}` | Deadline: `{dl}`)"
                )

        return {
            "answer": "\n".join(lines),
            "sources": _dedupe_sources(source_emails),
            "intent": "pending_assignments",
        }

    @staticmethod
    def _format_tasks_answer(active_tasks: list[dict]) -> dict:
        if not active_tasks:
            return {
                "answer": "You have **no pending tasks** at the moment.",
                "sources": [],
                "intent": "pending_tasks",
            }
        lines = [f"You have **{len(active_tasks)} pending task(s)**:\n"]
        source_emails: list[dict] = []
        for t in active_tasks[:8]:
            src = ""
            if t.get("email_dict"):
                ed = t["email_dict"]
                source_emails.append(ed)
                src = f" | Source: [{ed['subject']}](/emails/{ed['id']}) (`{ed['received_date_short']}`)"
            lines.append(
                f"- **{t['title']}** (`{t['category']}` | `{t['status']}` | Priority: `{t['priority']}`)\n  Due: `{t['due_date_str']}`{src}"
            )
        return {
            "answer": "\n".join(lines),
            "sources": _dedupe_sources(source_emails),
            "intent": "pending_tasks",
        }

    @staticmethod
    def _format_deadlines_answer(dl_emails: list[dict], pending_tasks: list[dict], now: datetime) -> dict:
        entries: list[tuple[datetime, str, dict | None]] = []
        seen_eids: set[int] = set()

        for t in pending_tasks:
            if not t["due_date"]:
                continue
            ed = t.get("email_dict")
            if ed:
                seen_eids.add(ed["id"])
            src_txt = f" — Source: [{ed['subject']}](/emails/{ed['id']}) (`{ed['received_date_short']}`)" if ed else ""
            line = f"- **{t['title']}** — Due: **{t['due_date_str']}** (`{t['priority']}` | `{t['status']}`){src_txt}"
            entries.append((t["due_date"], line, ed))

        for e in dl_emails:
            if e["id"] in seen_eids and any(t.get("email_id") == e["id"] for t in pending_tasks):
                continue
            for d in e.get("deadlines") or []:
                dt = _parse_deadline_dt(d) or datetime.max
                dl_txt = _format_deadline_entry(d)
                line = (
                    f"- **[{e['subject']}](/emails/{e['id']})** (Received: `{e['received_date_short']}`) — "
                    f"Due: **{dl_txt}** (`{e['priority']}`)"
                )
                entries.append((dt, line, e))
                break

        if not entries:
            return {
                "answer": "You currently have **no upcoming deadlines** recorded in your emails or tasks.",
                "sources": [],
                "intent": "deadlines",
            }

        # Sort upcoming/nearest first
        entries.sort(key=lambda item: (item[0] < now, item[0]))
        lines = [f"Here are your **{min(10, len(entries))} upcoming deadline(s)** (nearest first):\n"]
        source_emails: list[dict] = []
        for _dt, line, ed in entries[:10]:
            lines.append(line)
            if ed:
                source_emails.append(ed)

        return {
            "answer": "\n".join(lines),
            "sources": _dedupe_sources(source_emails),
            "intent": "deadlines",
        }

    @staticmethod
    def _extract_company_snapshot(engine, email_dict: dict) -> dict:
        pr = email_dict.get("placement_req")
        plc_ins = email_dict["insights"].get("placement_internship_info") or {}
        if pr:
            return {
                "company": pr.company_name,
                "type": plc_ins.get("opportunity_type") or ("Internship" if email_dict["category"] == "Internships" else "Placement"),
                "role": plc_ins.get("role") or pr.job_role,
                "compensation": plc_ins.get("compensation") or pr.package_details,
                "min_cgpa": pr.min_cgpa,
                "branches": pr.eligible_branches,
                "batch": pr.graduation_years,
                "req_obj": pr,
            }
        if plc_ins.get("company"):
            return {
                "company": plc_ins["company"],
                "type": plc_ins.get("opportunity_type") or "Placement",
                "role": plc_ins.get("role"),
                "compensation": plc_ins.get("compensation"),
                "min_cgpa": plc_ins.get("min_cgpa"),
                "branches": ", ".join(plc_ins["eligible_branches"]) if isinstance(plc_ins.get("eligible_branches"), list) else plc_ins.get("eligible_branches"),
                "batch": ", ".join(plc_ins["graduation_years"]) if isinstance(plc_ins.get("graduation_years"), list) else plc_ins.get("graduation_years"),
                "req_obj": None,
            }
        parsed = engine.parse_placement_requirements(email_dict.get("body_snippet", ""), email_dict["subject"])
        return {
            "company": parsed.get("company_name"),
            "type": "Internship" if email_dict["category"] == "Internships" else "Placement",
            "role": parsed.get("job_role"),
            "compensation": parsed.get("package_details"),
            "min_cgpa": parsed.get("min_cgpa"),
            "branches": parsed.get("eligible_branches"),
            "batch": parsed.get("graduation_years"),
            "req_obj": parsed,
        }

    def _format_companies_answer(self, engine, emails: list[dict], profile=None) -> dict:
        if not emails:
            return {
                "answer": "No placement or recruitment emails announcing hiring companies were found in your mailbox.",
                "sources": [],
                "intent": "companies_list",
            }

        company_entries: list[tuple[str, dict, dict]] = []
        for e in emails:
            snap = self._extract_company_snapshot(engine, e)
            comp = snap.get("company")
            if comp and comp.lower() != "unknown company":
                company_entries.append((comp, snap, e))

        if not company_entries:
            return {
                "answer": (
                    f"Found {len(emails)} placement/recruitment email(s), though none named a specific company clearly. "
                    "You can inspect the cited emails below:"
                ),
                "sources": _dedupe_sources(emails),
                "intent": "companies_list",
            }

        lines = [f"Found **{len(company_entries)} recruitment announcement(s)** naming companies:\n"]
        source_emails: list[dict] = []
        for idx, (comp, snap, e) in enumerate(company_entries[:10], 1):
            source_emails.append(e)
            parts = [f"Type: `{snap['type']}`"]
            if snap.get("role"):
                parts.append(f"Role: `{snap['role']}`")
            if snap.get("compensation"):
                parts.append(f"Package/Stipend: `{snap['compensation']}`")
            if snap.get("min_cgpa") is not None:
                parts.append(f"Min CGPA: `{snap['min_cgpa']}`")
            if snap.get("branches"):
                parts.append(f"Branches: `{snap['branches']}`")
            if e["deadlines"]:
                parts.append(f"Apply before: **{_format_deadline_entry(e['deadlines'][0])}**")
            lines.append(f"{idx}. **{comp}** — {' | '.join(parts)}")
            lines.append(f"   Source: **[{e['subject']}](/emails/{e['id']})** (Received: `{e['received_date_short']}`)")

        return {
            "answer": "\n".join(lines),
            "sources": _dedupe_sources(source_emails),
            "intent": "companies_list",
        }

    def _format_placements_answer(self, engine, emails: list[dict], q_norm: str, profile=None) -> dict:
        if not emails:
            return {
                "answer": "No placement drive announcements were found in your imported emails.",
                "sources": [],
                "intent": "placements",
            }

        ask_elig = "eligib" in q_norm
        lines = [f"Found **{len(emails)} placement drive announcement(s)**:\n"]
        source_emails: list[dict] = []
        for e in emails[:8]:
            source_emails.append(e)
            snap = self._extract_company_snapshot(engine, e)
            meta = []
            if snap.get("company") and snap["company"].lower() != "unknown company":
                meta.append(f"Company: **{snap['company']}**")
            if snap.get("compensation"):
                meta.append(f"Package: `{snap['compensation']}`")
            if snap.get("min_cgpa") is not None:
                meta.append(f"Min CGPA: `{snap['min_cgpa']}`")
            if e["deadlines"]:
                meta.append(f"Deadline: **{_format_deadline_entry(e['deadlines'][0])}**")
            if ask_elig and profile is not None and snap.get("req_obj"):
                ev = engine.check_placement_eligibility(profile, snap["req_obj"])
                meta.append(f"Eligibility: `{ev.get('status')}`")

            lines.append(f"- **[{e['subject']}](/emails/{e['id']})** (`{e['received_date_short']}` | From: `{e['sender']}`)")
            if meta:
                lines.append("  " + " | ".join(meta))
            if e["summary"]:
                lines.append(f"  Summary: {e['summary'][:170]}")

        return {
            "answer": "\n".join(lines),
            "sources": _dedupe_sources(source_emails),
            "intent": "placements",
        }

    def _format_internships_answer(self, engine, emails: list[dict]) -> dict:
        if not emails:
            return {
                "answer": "No internship opportunity emails were found in your imported emails.",
                "sources": [],
                "intent": "internships",
            }
        lines = [f"Found **{len(emails)} internship opportunity email(s)**:\n"]
        source_emails: list[dict] = []
        for e in emails[:8]:
            source_emails.append(e)
            snap = self._extract_company_snapshot(engine, e)
            meta = []
            if snap.get("company") and snap["company"].lower() != "unknown company":
                meta.append(f"Company: **{snap['company']}**")
            if snap.get("role"):
                meta.append(f"Role: `{snap['role']}`")
            if snap.get("compensation"):
                meta.append(f"Stipend: `{snap['compensation']}`")
            if e["deadlines"]:
                meta.append(f"Deadline: **{_format_deadline_entry(e['deadlines'][0])}**")

            lines.append(f"- **[{e['subject']}](/emails/{e['id']})** (`{e['received_date_short']}` | From: `{e['sender']}`)")
            if meta:
                lines.append("  " + " | ".join(meta))
            if e["summary"] or e["body_snippet"]:
                lines.append(f"  Details: {(e['summary'] or e['body_snippet'])[:170]}")

        return {
            "answer": "\n".join(lines),
            "sources": _dedupe_sources(source_emails),
            "intent": "internships",
        }

    @staticmethod
    def _format_scholarships_answer(emails: list[dict]) -> dict:
        if not emails:
            return {
                "answer": "No scholarship or financial-aid emails were found in your imported emails.",
                "sources": [],
                "intent": "scholarships",
            }
        lines = [f"Found **{len(emails)} scholarship-related email(s)**:\n"]
        source_emails: list[dict] = []
        for e in emails[:8]:
            source_emails.append(e)
            sch = e["insights"].get("scholarship_info") or {}
            meta = []
            if sch.get("benefit_amount"):
                meta.append(f"Benefit: `{sch['benefit_amount']}`")
            if sch.get("required_documents"):
                meta.append(f"Docs: {', '.join(sch['required_documents'][:3])}")
            if e["deadlines"]:
                meta.append(f"Deadline: **{_format_deadline_entry(e['deadlines'][0])}**")
            lines.append(f"- **[{e['subject']}](/emails/{e['id']})** (`{e['received_date_short']}` | From: `{e['sender']}`)")
            if meta:
                lines.append("  " + " | ".join(meta))
            if e["summary"] or e["body_snippet"]:
                lines.append(f"  Summary: {(e['summary'] or e['body_snippet'])[:170]}")

        return {
            "answer": "\n".join(lines),
            "sources": _dedupe_sources(source_emails),
            "intent": "scholarships",
        }

    @staticmethod
    def _format_examinations_answer(emails: list[dict], now: datetime) -> dict:
        if not emails:
            return {
                "answer": "No examination schedules or exam notices were found in your imported emails.",
                "sources": [],
                "intent": "examinations",
            }

        parsed_items: list[tuple[datetime, dict, str | None]] = []
        for e in emails:
            best_dt: datetime | None = None
            best_label: str | None = None
            for d in e.get("deadlines") or []:
                dt = _parse_deadline_dt(d)
                lbl = _format_deadline_entry(d)
                if dt and (best_dt is None or dt < best_dt):
                    best_dt = dt
                    best_label = lbl
                elif best_label is None and lbl:
                    best_label = lbl
            parsed_items.append((best_dt or datetime.max, e, best_label))

        # Sort upcoming dated exams first, nearest date at top
        parsed_items.sort(key=lambda item: (item[0] < now, item[0], -(item[1]["received_date"].timestamp() if item[1]["received_date"] else 0.0)))

        lines = [f"Found **{len(parsed_items)} examination notice(s)** (nearest scheduled exam first):\n"]
        source_emails: list[dict] = []
        for idx, (dt, e, lbl) in enumerate(parsed_items[:6], 1):
            source_emails.append(e)
            exm = e["insights"].get("exam_assignment_info") or {}
            prefix = "Next Exam" if (idx == 1 and dt != datetime.max and dt >= now) else f"Exam #{idx}"
            meta = []
            if lbl:
                meta.append(f"Date/Time: **{lbl}**")
            if exm.get("course_or_subject"):
                meta.append(f"Course: `{exm['course_or_subject']}`")
            if exm.get("requirements"):
                meta.append(f"Requirements: {', '.join(exm['requirements'][:3])}")
            lines.append(f"- **{prefix}:** **[{e['subject']}](/emails/{e['id']})** (Received: `{e['received_date_short']}`)")
            if meta:
                lines.append("  " + " | ".join(meta))
            if e["summary"] or e["body_snippet"]:
                lines.append(f"  Summary: {(e['summary'] or e['body_snippet'])[:160]}")

        return {
            "answer": "\n".join(lines),
            "sources": _dedupe_sources(source_emails),
            "intent": "examinations",
        }

    @staticmethod
    def _format_immediate_attention_answer(emails: list[dict], now: datetime) -> dict:
        urgent: list[tuple[int, dict, list[str]]] = []
        for e in emails:
            score = 0
            reasons: list[str] = []
            if e["response_required"]:
                score += 4
                reasons.append(f"Reply Needed ({e['response_reason']})" if e["response_reason"] else "Reply Needed")
            if e["priority"] in ("High", "Critical"):
                score += 3
                reasons.append(f"{e['priority']} Priority")
            if e["deadlines"]:
                score += 2
                reasons.append(f"Deadline: {_format_deadline_entry(e['deadlines'][0])}")
            if not e["is_read"]:
                score += 1
                reasons.append("Unread")
            if e["is_important"]:
                score += 1
            if score >= 3:
                urgent.append((score, e, reasons))

        if not urgent:
            return {
                "answer": "No emails currently flagged for immediate attention or urgent reply.",
                "sources": [],
                "intent": "immediate_attention",
            }

        urgent.sort(
            key=lambda item: (item[0], item[1]["received_date"] or datetime.min),
            reverse=True,
        )
        top = urgent[:8]
        lines = [f"Found **{len(urgent)} email(s)** requiring immediate attention:\n"]
        source_emails: list[dict] = []
        for idx, (_sc, e, reasons) in enumerate(top, 1):
            source_emails.append(e)
            lines.append(f"{idx}. **[{e['subject']}](/emails/{e['id']})** (`{e['received_date_str']}` | From: `{e['sender']}`)")
            lines.append(f"   Why: `{' · '.join(reasons)}`")
            if e["summary"]:
                lines.append(f"   Summary: {e['summary'][:150]}")

        return {
            "answer": "\n".join(lines),
            "sources": _dedupe_sources(source_emails),
            "intent": "immediate_attention",
        }

    @staticmethod
    def _format_announcements_answer(emails: list[dict]) -> dict:
        if not emails:
            return {
                "answer": "No college announcements or circulars were found in your imported emails.",
                "sources": [],
                "intent": "announcements",
            }
        top = emails[:6]
        lines = [f"Summary of your **latest {len(top)} college announcement(s)** (newest first):\n"]
        source_emails: list[dict] = []
        for idx, e in enumerate(top, 1):
            source_emails.append(e)
            takeaway = e["summary"] or (e["key_points"][0] if e["key_points"] else e["body_snippet"][:180])
            lines.append(f"{idx}. **[{e['subject']}](/emails/{e['id']})** — `{e['received_date_short']}` (`{e['sender']}`)")
            if takeaway:
                lines.append(f"   Takeaway: {takeaway}")
            if e["deadlines"]:
                lines.append(f"   Key Date: **{_format_deadline_entry(e['deadlines'][0])}**")

        return {
            "answer": "\n".join(lines),
            "sources": _dedupe_sources(source_emails),
            "intent": "announcements",
        }

    @staticmethod
    def _format_semantic_answer(query: str, top_matches: list[tuple[dict, float]], total_emails: int) -> dict:
        if not top_matches:
            return {
                "answer": (
                    f'I searched your {total_emails} imported email(s) and found no matching emails for **"{query}"**.\n\n'
                    "Try rephrasing or checking whether that email has been imported."
                ),
                "sources": [],
                "intent": "semantic_rag",
            }

        lines = [f'Based on your emails, here is what I found for **"{query}"**:\n']
        source_emails: list[dict] = []
        for entry, _score in top_matches:
            source_emails.append(entry)
            summary_snippet = entry["summary"] or entry["body_snippet"]
            lines.append(f"### [{entry['subject']}](/emails/{entry['id']})")
            lines.append(
                f"- **From:** `{entry['sender']}` | **Received:** `{entry['received_date_str']}` | **Category:** `{entry['category']}` (`{entry['priority']}`)"
            )
            if summary_snippet:
                lines.append(f"- **Summary:** {summary_snippet}")
            if entry["deadlines"]:
                lines.append(
                    "- **Deadlines:** " + ", ".join(_format_deadline_entry(d) for d in entry["deadlines"])
                )
            if entry["actions"]:
                lines.append(f"- **Required Action:** {entry['actions'][0]}")
            lines.append("")

        return {
            "answer": "\n".join(lines),
            "sources": _dedupe_sources(source_emails),
            "intent": "semantic_rag",
        }


rag_service = StudentRAGService()
