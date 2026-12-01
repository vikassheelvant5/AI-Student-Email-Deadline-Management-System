import hashlib
import itertools
import json
import logging
import math
import os
import re
import threading
import zlib
from collections import Counter
from datetime import datetime, timedelta, timezone

logger = logging.getLogger(__name__)

_STOP_WORDS = frozenset(
    {
        "the", "and", "for", "with", "this", "that", "from", "your", "you", "are",
        "was", "were", "will", "have", "has", "had", "been", "not", "but", "can",
        "could", "would", "should", "what", "when", "where", "which", "who", "how",
        "into", "about", "all", "any", "dear", "please", "kindly", "student",
        "students", "email", "emails", "mail", "regards", "thanks", "thank",
    }
)

_EMBEDDING_DIM = 192
_EMBEDDING_VERSION = 1

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
_WORD_RE = re.compile(r"\b[a-zA-Z]{3,}\b")
_TOKEN_RE = re.compile(r"[a-zA-Z0-9]{2,}")
_DATETIME_HINT_RE = re.compile(
    r"\b(\d{1,2}[:/.-]\d{1,2}|\d{4}|pm|am|tomorrow|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b",
    re.IGNORECASE,
)
_NL_CRLF_RE = re.compile(r"\r\n|\r")
_NL_MULTI_RE = re.compile(r"\n{3,}")
_WS_MULTI_RE = re.compile(r"[ \t]{2,}")
_TIME_PART = r"(?:(?:\s*(?:at|by|,)\s*|\s+)\d{1,2}(?::\d{2})?\s*(?:am|pm)|\s+at\s+\d{1,2}:\d{2}|\s+(?:by\s+)?(?:midnight|noon))?"
_MONTH_PART = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
)
_DATE_REGEX = re.compile(
    rf"\b(?:"
    rf"{_MONTH_PART}\s+\d{{1,2}}(?:st|nd|rd|th)?(?:\s*,?\s*\d{{2,4}})?{_TIME_PART}|"
    rf"\d{{1,2}}(?:st|nd|rd|th)?\s+{_MONTH_PART}(?:\s*,?\s*\d{{2,4}})?{_TIME_PART}|"
    rf"\d{{1,2}}[-/.]\d{{1,2}}[-/.]\d{{2,4}}{_TIME_PART}|"
    rf"\d{{4}}[-/.]\d{{1,2}}[-/.]\d{{1,2}}{_TIME_PART}|"
    rf"(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday){_TIME_PART}|"
    rf"tomorrow{_TIME_PART}|"
    rf"tonight|next\s+(?:week|month|Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)"
    rf")\b",
    re.IGNORECASE,
)
_EXPLICIT_TIME_RE = re.compile(
    r"\b(\d{1,2}(?::\d{2})?\s*(?:am|pm)|\d{2}:\d{2}|midnight|noon)\b",
    re.IGNORECASE,
)
_TITLE_WORD_RE = re.compile(r"\b[A-Z][a-zA-Z0-9]{2,}\b")
_SUBJECT_PREFIX_RE = re.compile(r"^(?:(?:re|fwd?|aw|sv)\s*:\s*|\[[^\]]{1,30}\]\s*)+", re.IGNORECASE)
_GROUP_TITLE_STOP = frozenset(
    {
        "the", "for", "and", "from", "with", "your", "you", "our", "this", "that",
        "are", "was", "were", "have", "has", "had", "dear", "notice", "update",
        "important", "urgent", "reminder", "fwd", "re", "fw", "info", "details",
        "email", "alert", "notification", "please", "kindly", "student", "students",
        "to", "in", "on", "at", "by", "of", "as", "is", "it", "be", "or", "an",
        "we", "us", "hi", "hello", "hey", "new", "step", "account", "shared",
        "appeared", "drive", "campus", "welcome",
    }
)
_SEMESTER_RE = re.compile(
    r"(?:(?:semester|sem)\s*(?:s|:|-|is|of)?\s*([1-8](?:\s*(?:,|/|and|to|-)\s*[1-8])*)|([1-8])(?:st|nd|rd|th)\s*(?:semester|sem))",
    re.IGNORECASE,
)
_COMPANY_RE = re.compile(
    r"\b(?:Hiring|Campus Drive(?:\s+at|\s+by|\s+for)?|Recruitment(?:\s+for|\s+by|\s+at)?|Drive at|Internship at|Opportunities at)\s+([A-Z][A-Za-z0-9&.\s]{1,40}?)(?:\s+[-|:]|\s+is|\s+announced|\s+for|\s+opportunity|\s+with|\n|,|$)",
    re.IGNORECASE,
)
_CGPA_RE = re.compile(
    r"(?:min(?:imum)?\s*cgpa|cgpa(?:\s*cutoff)?|cutoff|cut-off)\s*(?:of|is|:|-|>=)?\s*(\d(?:\.\d{1,2})?)",
    re.IGNORECASE,
)
_BACKLOG_ZERO_RE = re.compile(
    r"\b(?:no\s+(?:active\s+)?backlogs|0\s+backlogs|zero\s+backlogs|no\s+standing\s+arrears)\b",
    re.IGNORECASE,
)
_BACKLOG_NUM_RE = re.compile(
    r"\b(?:max(?:imum)?\s+)?backlogs\s*[:\-<=]*\s*(\d)\b",
    re.IGNORECASE,
)
_YEAR_RE = re.compile(
    r"\b(202[4-9])\s*(?:batch|passout|graduating|pass-out|graduates?)\b",
    re.IGNORECASE,
)
_ROLE_RE = re.compile(
    r"(?:role|designation|position|profile)\s*[:\-]\s*([A-Za-z0-9\s/&\-]+?)(?:\.|,|\n|$)",
    re.IGNORECASE,
)
_CTC_RE = re.compile(
    r"(?:ctc|package|stipend|salary|compensation)\s*[:\-]?\s*(?:rs\.?|inr|usd|\$)?\s*([A-Za-z0-9\s.,/\-₹$]+?(?:lpa|inr|per\s+month|/\s*month|pm|k\b|usd))",
    re.IGNORECASE,
)
_CURRENCY_AMT_RE = re.compile(
    r"(?:(?:rs\.?|inr|₹)\s*[\d,]+(?:\.\d+)?(?:\s*(?:lpa|per\s+month|/\s*month|per\s+annum|only))?|[\$][\d,]+(?:\.\d+)?|\d{1,3}\s*%\s*(?:tuition\s+)?(?:fee\s+)?waiver)",
    re.IGNORECASE,
)
_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_COURSE_CODE_RE = re.compile(r"\b([A-Z]{2,4}[-\s]?\d{3,4})\b")
_COURSE_SUBJECT_RE = re.compile(
    r"\b(Python|Java|Database(?:\s+Management\s+Systems)?|DBMS|Operating\s+Systems?|Computer\s+Networks?|Machine\s+Learning|Data\s+Structures?|Algorithms?|Cloud\s+Computing|Software\s+Engineering|Compiler\s+Design|Artificial\s+Intelligence)\b",
    re.IGNORECASE,
)
_VENUE_PLATFORM_RE = re.compile(
    r"\b(Moodle|LMS|Canvas|Gradescope|Google\s+Classroom|GitHub\s+Classroom|NPTEL|Unstop|HackerRank|Room\s+[A-Za-z0-9\-]+|Hall\s+[A-Za-z0-9\-]+|Seminar\s+Hall(?:\s+\d+)?|Auditorium|Online\s+Portal)\b",
    re.IGNORECASE,
)
_FEE_TYPE_RE = re.compile(
    r"\b(tuition\s+fee|semester\s+fee|exam(?:ination)?\s+fee|hostel\s+fee|mess\s+fee|bus\s+fee|library\s+fine|late\s+fee|challan)\b",
    re.IGNORECASE,
)
_BRANCH_PATTERNS = {
    b: re.compile(rf"\b{re.escape(b)}\b", re.IGNORECASE)
    for b in [
        "CSE",
        "ISE",
        "IT",
        "ECE",
        "EEE",
        "Mechanical",
        "Civil",
        "AI/DS",
        "CSBS",
        "BioTech",
    ]
}

_dateparser_mod = None
_dateparser_lock = threading.Lock()


def _get_dateparser():
    global _dateparser_mod
    if _dateparser_mod is None:
        with _dateparser_lock:
            if _dateparser_mod is None:
                import dateparser as _dp

                _dateparser_mod = _dp
    return _dateparser_mod


def _to_naive_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


# Category definitions
EMAIL_CATEGORIES = [
    "Assignments",
    "Examinations",
    "Placements",
    "Internships",
    "Scholarships",
    "College Announcements",
    "Events",
    "Fees",
    "General Notifications",
    "Personal",
]

# Category keyword fingerprints for hybrid classifier
CATEGORY_KEYWORDS = {
    "Assignments": [
        "assignment",
        "homework",
        "project submission",
        "project report",
        "lab record",
        "lab report",
        "problem set",
        "code submission",
        "lms",
        "moodle",
        "canvas",
        "gradescope",
        "turnitin",
        "github classroom",
        "submit your",
        "submission link",
    ],
    "Examinations": [
        "exam",
        "examination",
        "midterm",
        "mid-term",
        "end-term",
        "end-semester",
        "semester exam",
        "hall ticket",
        "admit card",
        "seating arrangement",
        "re-evaluation",
        "supplementary",
        "viva voce",
        "proctored",
        "quiz",
    ],
    "Placements": [
        "placement",
        "campus drive",
        "recruitment",
        "ctc",
        "package",
        "aptitude test",
        "technical round",
        "hr interview",
        "shortlist",
        "offer letter",
        "on-campus",
        "pool campus",
        "job opportunity",
        "hiring",
    ],
    "Internships": [
        "internship",
        "summer intern",
        "winter intern",
        "stipend",
        "intern",
        "research intern",
        "industry project",
        "trainee",
        "apprentice",
    ],
    "Scholarships": [
        "scholarship",
        "financial aid",
        "merit award",
        "fellowship",
        "grant",
        "tuition fee waiver",
        "fee concession",
        "nsp",
        "post-matric",
        "merit cum means",
    ],
    "Fees": [
        "tuition fee",
        "semester fee",
        "examination fee",
        "exam fee",
        "hostel fee",
        "mess fee",
        "fee payment",
        "fee deadline",
        "fee structure",
        "fee receipt",
        "challan",
        "late fee",
        "library fine",
        "pay your fees",
        "dues clearance",
    ],
    "Events": [
        "hackathon",
        "workshop",
        "bootcamp",
        "webinar",
        "seminar",
        "cultural fest",
        "tech fest",
        "annual day",
        "sports day",
        "club activity",
        "orientation",
        "convocation",
        "freshers",
        "farewell",
        "auditions",
        "ideathon",
        "coding contest",
        "conference",
        "tournament",
        "event",
    ],
    "College Announcements": [
        "college will remain closed",
        "public holiday",
        "holiday circular",
        "department circular",
        "administrative circular",
        "class rescheduled",
        "lecture rescheduled",
        "class cancelled",
        "timetable",
        "academic calendar",
        "syllabus",
        "curriculum",
        "attendance policy",
        "course registration",
        "elective allotment",
        "library hours",
        "hostel notice",
        "campus closed",
        "registrar",
        "principal notice",
    ],
    "General Notifications": [
        "notification",
        "system alert",
        "security alert",
        "verification code",
        "otp",
        "account update",
        "newsletter",
        "weekly digest",
        "automated message",
        "do not reply",
        "no-reply",
        "portal update",
        "password changed",
    ],
    "Personal": [
        "how are you",
        "let's meet",
        "catch up",
        "lunch",
        "coffee",
        "weekend",
        "birthday",
        "thank you so much",
        "best friend",
        "mom",
        "dad",
        "brother",
        "sister",
        "call me",
        "text me",
    ],
}

_CATEGORY_KEYWORD_PATTERNS = {
    cat: [re.compile(rf"\b{re.escape(kw)}\b") for kw in keywords]
    for cat, keywords in CATEGORY_KEYWORDS.items()
}

_ACTION_TOKEN_RE = re.compile(
    r"\b(?:submit|register|fill|apply|attend|upload|verify|pay|complete|confirm|reply|respond|bring|download|collect|appear)\b"
)
_NO_REPLY_STRIP_RE = re.compile(r"\b(?:do\s+not\s+reply|don't\s+reply|no-reply|noreply)\b")


class StudentAIEngine:
    """
    Core AI & NLP engine for:
    - Text Summarization (Hugging Face BART/T5 or fast multi-stage extractive fallback)
    - Email Classification (12 academic categories)
    - Context-Aware Priority Detection with Explainability
    - Deadline & Action Item Extraction
    - Semantic Similarity & Grouping
    - RAG Question Answering over student emails
    - Placement Eligibility Verification
    - Smart Reply Drafting
    - Study and Task Schedule Planning
    """

    def __init__(self):
        self._summarizer_pipeline = None
        self._sentence_transformer = None
        self._sentence_transformer_checked = False
        self._classifier_model = None
        self._tfidf_vectorizer = None
        self._models_loaded = False
        self._clf_lock = threading.RLock()
        self._st_lock = threading.Lock()
        self._hf_lock = threading.Lock()

    def _ensure_classifier(self):
        """Lazy thread-safe initialization of the TF-IDF + LogisticRegression classifier."""
        if self._classifier_model is not None and self._tfidf_vectorizer is not None:
            return True
        with self._clf_lock:
            if self._classifier_model is None or self._tfidf_vectorizer is None:
                self._init_classifier()
        return self._classifier_model is not None and self._tfidf_vectorizer is not None

    def _get_sentence_transformer(self):
        """Loads cached SentenceTransformer once safely without blocking offline requests."""
        if self._sentence_transformer_checked:
            return self._sentence_transformer
        with self._st_lock:
            if self._sentence_transformer_checked:
                return self._sentence_transformer
            self._sentence_transformer_checked = True
            try:
                model_name = os.environ.get("EMBEDDING_MODEL", "all-MiniLM-L6-v2")
                hub_dir = os.path.expanduser("~/.cache/huggingface/hub")
                if not os.path.exists(hub_dir):
                    return None
                from sentence_transformers import SentenceTransformer

                self._sentence_transformer = SentenceTransformer(
                    model_name, local_files_only=True
                )
            except Exception as err:
                logger.debug("Local SentenceTransformer not active: %s", err)
                self._sentence_transformer = None
        return self._sentence_transformer

    def _init_classifier(self):
        """Train a lightweight TF-IDF classifier on typical college email templates."""
        try:
            from sklearn.feature_extraction.text import TfidfVectorizer
            from sklearn.linear_model import LogisticRegression

            # Synthetic seed corpus covering all 10 student email categories
            seed_data = [
                (
                    "Assignment 3 for CS301 Database Systems is due this Friday on LMS. Submit SQL queries.",
                    "Assignments",
                ),
                (
                    "Submit your Python assignment before 5 December 2026 at 11:59 PM on Moodle.",
                    "Assignments",
                ),
                (
                    "Homework 2 has been posted on Gradescope. Late submissions will receive 10% penalty.",
                    "Assignments",
                ),
                (
                    "Final End-Semester Examination timetable released. Download your hall ticket from student portal.",
                    "Examinations",
                ),
                (
                    "Midterm seating arrangement and exam instructions for 5th semester students.",
                    "Examinations",
                ),
                (
                    "Viva voce schedule for Software Engineering lab scheduled for next Monday 9 AM.",
                    "Examinations",
                ),
                (
                    "TCS Campus Recruitment Drive 2028: Registration link open. CTC 7.5 LPA. Shortlist announced.",
                    "Placements",
                ),
                (
                    "Google Placement Drive eligibility list: Minimum CGPA 8.0, CSE and ISE branches only.",
                    "Placements",
                ),
                (
                    "Aptitude test round for Infosys recruitment scheduled for tomorrow 2 PM.",
                    "Placements",
                ),
                (
                    "Microsoft Summer Internship 2027 opportunity. Monthly stipend 80,000 INR.",
                    "Internships",
                ),
                (
                    "Summer Research Internship at IIT Bombay. Apply with CV and statement of purpose.",
                    "Internships",
                ),
                (
                    "National Merit Scholarship renewal form submission deadline. Submit income certificate.",
                    "Scholarships",
                ),
                (
                    "State Government Post-Matric Fee concession scheme and tuition fee waiver. Apply on scholarship portal.",
                    "Scholarships",
                ),
                (
                    "Hands-on Workshop on Generative AI and Large Language Models in Computer Lab 3.",
                    "Events",
                ),
                (
                    "Register for Smart India Hackathon 2026 internal college hackathon and coding contest.",
                    "Events",
                ),
                (
                    "College Annual Cultural Fest Aura 2026 auditions and inter-branch sports tournament.",
                    "Events",
                ),
                (
                    "Class rescheduled: Data Structures lecture moved from Room 201 to Seminar Hall 1.",
                    "College Announcements",
                ),
                (
                    "College will remain closed tomorrow on account of public holiday circular issued by Registrar.",
                    "College Announcements",
                ),
                (
                    "Semester tuition fee payment due before deadline. Download your challan from finance portal.",
                    "Fees",
                ),
                (
                    "Hostel mess fee and examination fee payment portal is now open. Avoid late fee penalty.",
                    "Fees",
                ),
                (
                    "Weekly campus portal digest and automated system alert notification.",
                    "General Notifications",
                ),
                (
                    "Verification OTP alert and student portal login security notification.",
                    "General Notifications",
                ),
                (
                    "Hey, how are you? Let's meet for coffee after class to discuss our notes.",
                    "Personal",
                ),
                (
                    "Happy birthday! Can you call me when you get free this evening?",
                    "Personal",
                ),
            ]

            texts = [item[0] for item in seed_data]
            labels = [item[1] for item in seed_data]

            self._tfidf_vectorizer = TfidfVectorizer(
                ngram_range=(1, 2), stop_words="english", min_df=1
            )
            X = self._tfidf_vectorizer.fit_transform(texts)
            self._classifier_model = LogisticRegression(max_iter=200, C=1.0)
            self._classifier_model.fit(X, labels)
            logger.info("Email classification ML model initialized successfully.")
        except Exception as e:
            logger.warning(f"Failed to initialize ML classifier: {e}")

    # =========================================================================
    # EMBEDDINGS & CONTENT DEDUPLICATION (REUSABLE + ZERO DUPLICATES)
    # =========================================================================
    @staticmethod
    def compute_content_hash(subject: str, sender: str, body: str) -> str:
        normalized = " ".join(
            f"{(subject or '').strip().lower()} {(sender or '').strip().lower()} {(body or '')[:4000].strip().lower()}".split()
        )
        return hashlib.sha256(normalized.encode("utf-8")).hexdigest()

    def compute_embedding_vector(
        self, subject: str, sender: str, body: str
    ) -> list[float]:
        """Generates a normalized semantic vector using cached ST model or fast hash192 projection."""
        st_model = self._get_sentence_transformer()
        if st_model is not None:
            try:
                snippet = f"{subject or ''} {sender or ''} {(body or '')[:1500]}".strip()
                vec = st_model.encode([snippet], normalize_embeddings=True)[0]
                return [round(float(x), 4) for x in vec]
            except Exception as err:
                logger.debug("SentenceTransformer encode fallback: %s", err)

        return self._compute_hash192_vector(subject, sender, body)

    @staticmethod
    def _compute_hash192_vector(
        subject: str, sender: str, body: str
    ) -> list[float]:
        """Deterministic pure-Python signed feature-hashing vector (192 dims, L2 normalized)."""
        subj_tokens = [
            t for t in _TOKEN_RE.findall((subject or "").lower()) if t not in _STOP_WORDS
        ]
        sender_tokens = [
            t for t in _TOKEN_RE.findall((sender or "").lower()) if t not in _STOP_WORDS
        ]
        body_tokens = [
            t
            for t in _TOKEN_RE.findall((body or "")[:2500].lower())
            if t not in _STOP_WORDS
        ]

        tf_counts: dict[str, float] = {}
        for tok in subj_tokens:
            tf_counts[tok] = tf_counts.get(tok, 0.0) + 2.5
        for tok in sender_tokens:
            tf_counts[tok] = tf_counts.get(tok, 0.0) + 1.5
        for tok in body_tokens:
            tf_counts[tok] = tf_counts.get(tok, 0.0) + 1.0

        # Add subject + leading body word bigrams for phrase discrimination
        for a, b in itertools.pairwise(subj_tokens):
            bg = f"{a}_{b}"
            tf_counts[bg] = tf_counts.get(bg, 0.0) + 2.0
        for a, b in itertools.pairwise(body_tokens[:61]):
            bg = f"{a}_{b}"
            tf_counts[bg] = tf_counts.get(bg, 0.0) + 0.8

        if not tf_counts:
            return [0.0] * _EMBEDDING_DIM

        vec = [0.0] * _EMBEDDING_DIM
        for feat, raw_tf in tf_counts.items():
            weight = 1.0 + math.log(raw_tf) if raw_tf > 1.0 else raw_tf
            h = zlib.crc32(feat.encode("utf-8"))
            idx = h % _EMBEDDING_DIM
            sign = 1.0 if ((h >> 8) & 1) == 0 else -1.0
            vec[idx] += sign * weight

        norm = math.sqrt(sum(v * v for v in vec))
        if norm <= 0.0:
            return vec
        inv = 1.0 / norm
        return [round(v * inv, 4) for v in vec]

    def serialize_embedding(
        self, subject: str, sender: str, body: str, content_hash: str | None = None
    ) -> tuple[str, str]:
        c_hash = content_hash or self.compute_content_hash(subject, sender, body)
        vec = self.compute_embedding_vector(subject, sender, body)
        mode = "st" if len(vec) != _EMBEDDING_DIM else "hash192"
        payload = json.dumps(
            {"v": _EMBEDDING_VERSION, "m": mode, "h": c_hash[:16], "vec": vec},
            separators=(",", ":"),
        )
        return c_hash, payload

    @staticmethod
    def deserialize_embedding(raw_value: str | None, expected_hash: str | None = None) -> list[float] | None:
        if not raw_value:
            return None
        try:
            data = json.loads(raw_value)
            if isinstance(data, dict) and data.get("v") == _EMBEDDING_VERSION:
                if expected_hash and data.get("h") != expected_hash[:16]:
                    return None
                vec = data.get("vec")
                return vec if isinstance(vec, list) else None
            if isinstance(data, list):
                return data
        except Exception:
            return None
        return None

    def get_or_compute_email_embedding(
        self, email_obj, db_session=None
    ) -> list[float]:
        """Returns cached/stored embedding vector, avoiding duplicate computation."""
        from app.services.cache_service import app_cache

        subj = email_obj.subject or ""
        snd = email_obj.sender or ""
        bdy = email_obj.body or ""
        c_hash = email_obj.content_hash or self.compute_content_hash(subj, snd, bdy)

        existing_vec = self.deserialize_embedding(
            getattr(email_obj, "embedding_vector", None), expected_hash=c_hash
        )
        if existing_vec is not None:
            return existing_vec

        cached_payload = app_cache.embedding_hash_cache.get(("emb", c_hash))
        if isinstance(cached_payload, tuple) and len(cached_payload) == 2:
            payload_str, vec = cached_payload
            if db_session is not None:
                email_obj.content_hash = c_hash
                email_obj.embedding_vector = payload_str
            return vec

        if db_session is not None and getattr(email_obj, "id", None) is not None:
            from app.models import Email

            dup_raw = (
                db_session.query(Email.embedding_vector)
                .filter(
                    Email.content_hash == c_hash,
                    Email.embedding_vector.isnot(None),
                )
                .first()
            )
            if dup_raw and dup_raw[0]:
                dup_vec = self.deserialize_embedding(dup_raw[0], expected_hash=c_hash)
                if dup_vec is not None:
                    app_cache.embedding_hash_cache.set(
                        ("emb", c_hash), (dup_raw[0], dup_vec)
                    )
                    email_obj.content_hash = c_hash
                    email_obj.embedding_vector = dup_raw[0]
                    return dup_vec

        _, payload_str = self.serialize_embedding(subj, snd, bdy, content_hash=c_hash)
        vec = self.deserialize_embedding(payload_str) or self._compute_hash192_vector(
            subj, snd, bdy
        )
        app_cache.embedding_hash_cache.set(("emb", c_hash), (payload_str, vec))
        if getattr(email_obj, "id", None) is not None:
            email_obj.content_hash = c_hash
            email_obj.embedding_vector = payload_str
        return vec

    @staticmethod
    def _cosine_dot(vec_a: list[float], vec_b: list[float]) -> float:
        if not vec_a or not vec_b or len(vec_a) != len(vec_b):
            return 0.0
        return sum(a * b for a, b in zip(vec_a, vec_b))

    # =========================================================================
    # 1. EMAIL SUMMARIZATION
    # =========================================================================
    def summarize_email(self, text, subject="", sender="", precomputed_actions=None):
        """
        Generates 4 summary formats:
        1. Short Summary (1-2 sentences)
        2. Detailed Summary
        3. Important Points
        4. Action Items
        """
        clean_text = self._clean_text(text)
        sentences = self._split_into_sentences(clean_text)

        # Try Hugging Face pipeline if available and reasonable length
        model_name = "Extractive-TextRank Engine"
        short_summary = ""
        detailed_summary = ""

        # Use intelligent sentence importance scoring
        scored_sentences = self._score_sentences(sentences, subject)

        # Build Short Summary
        if scored_sentences:
            top_sentences = [s for s, _ in scored_sentences[:2]]
            short_summary = " ".join(top_sentences)
        else:
            short_summary = clean_text[:200] + ("..." if len(clean_text) > 200 else "")

        # Build Detailed Summary
        if len(scored_sentences) > 2:
            detailed_sentences = [s for s, _ in scored_sentences[:4]]
            detailed_summary = " ".join(detailed_sentences)
        else:
            detailed_summary = short_summary

        # Extract Key Points
        key_points = self._extract_key_points(sentences, subject)

        # Extract Action Items (reuse precomputed if supplied by caller)
        action_items = (
            precomputed_actions
            if precomputed_actions is not None
            else self.extract_action_items(clean_text)
        )

        # Check if we should enrich with Transformer if available
        try:
            if len(clean_text) > 250 and self._can_use_transformer():
                transformer_short = self._run_hf_summarizer(clean_text[:1024])
                if transformer_short:
                    short_summary = transformer_short
                    model_name = "HuggingFace BART-Large-CNN"
        except Exception as e:
            logger.debug(f"HuggingFace summarizer skipped or unavailable: {e}")

        return {
            "short_summary": short_summary.strip(),
            "detailed_summary": detailed_summary.strip(),
            "key_points": key_points,
            "action_items": action_items,
            "model_used": model_name,
        }

    def _can_use_transformer(self):
        # Only attempt transformer if explicitly enabled in environment
        if os.environ.get("USE_TRANSFORMERS", "false").lower() not in ["true", "1"]:
            return False
        try:
            import importlib.util

            return (
                importlib.util.find_spec("torch") is not None
                and importlib.util.find_spec("transformers") is not None
            )
        except Exception:
            return False

    def _run_hf_summarizer(self, text):
        try:
            if self._summarizer_pipeline is None:
                with self._hf_lock:
                    if self._summarizer_pipeline is None:
                        from transformers import pipeline

                        model_id = os.environ.get(
                            "SUMMARIZATION_MODEL", "sshleifer/distilbart-cnn-12-6"
                        )
                        self._summarizer_pipeline = pipeline(
                            "summarization", model=model_id, device=-1
                        )
            res = self._summarizer_pipeline(
                text, max_length=130, min_length=30, do_sample=False
            )
            if res and len(res) > 0:
                return res[0].get("summary_text", "")
        except Exception as e:
            logger.debug(f"HuggingFace pipeline fallback: {e}")
            return None

    def _split_into_sentences(self, text):
        parts = _SENTENCE_SPLIT_RE.split(text)
        return [p.strip() for p in parts if len(p.strip()) > 10]

    def _score_sentences(self, sentences, subject=""):
        """Scores sentences based on keyword cues, position, and subject overlap."""
        if not sentences:
            return []

        subject_words = set(_WORD_RE.findall(subject.lower()))
        urgent_cues = {
            "deadline",
            "due",
            "submit",
            "important",
            "mandatory",
            "schedule",
            "register",
            "exam",
            "placement",
            "interview",
            "link",
            "date",
            "instructions",
        }

        scores = []
        for idx, s in enumerate(sentences):
            s_lower = s.lower()
            s_words = set(_WORD_RE.findall(s_lower))

            score = 0.0
            if idx == 0:
                score += 1.5
            elif idx == 1:
                score += 1.0

            overlap = len(subject_words.intersection(s_words))
            score += overlap * 1.2

            for cue in urgent_cues:
                if cue in s_lower:
                    score += 1.3

            if _DATETIME_HINT_RE.search(s_lower):
                score += 1.4

            scores.append((s, score))

        scores.sort(key=lambda x: x[1], reverse=True)
        return scores

    def _extract_key_points(self, sentences, subject=""):
        points = []
        for s in sentences:
            s_clean = s.strip()
            # Look for imperative or informative patterns
            if len(s_clean) < 220 and any(
                cue in s.lower()
                for cue in [
                    "must",
                    "required to",
                    "ensure",
                    "note that",
                    "schedule is",
                    "eligibility",
                    "venue",
                    "criteria",
                    "documents required",
                    "link to",
                    "guidelines",
                ]
            ):
                points.append(s_clean)

        if not points and sentences:
            points = sentences[:3]
        return points[:5]

    # =========================================================================
    # 2. EMAIL CLASSIFICATION
    # =========================================================================
    def classify_email(self, text, subject=""):
        """Classifies email into one of the 10 student categories using hybrid Rules + ML."""
        combined = f"{subject} {text}".lower()
        subj_lc = (subject or "").lower()

        scores = {cat: 0 for cat in EMAIL_CATEGORIES}

        for cat, patterns in _CATEGORY_KEYWORD_PATTERNS.items():
            for pat in patterns:
                if pat.search(combined):
                    scores[cat] += 2 if pat.search(subj_lc) else 1

        # Guard direct clear intents cleanly so single distinctive keywords win
        if "assignment" in combined or "homework" in combined:
            scores["Assignments"] += 2
        if "scholarship" in combined or "fellowship" in combined:
            scores["Scholarships"] += 2
        if "internship" in combined or "summer intern" in combined:
            scores["Internships"] += 2
        if any(
            ft in combined
            for ft in (
                "tuition fee",
                "semester fee",
                "hostel fee",
                "exam fee",
                "examination fee",
                "fee payment",
                "challan",
                "late fee",
            )
        ):
            scores["Fees"] += 3

        best_rule_cat = max(scores, key=scores.get)
        rule_score = scores[best_rule_cat]

        if rule_score >= 2:
            return best_rule_cat

        # ML model prediction (lazy-loaded once and reused safely)
        ml_cat = None
        if self._ensure_classifier():
            try:
                vec = self._tfidf_vectorizer.transform([f"{subject} {text}"])
                pred = self._classifier_model.predict(vec)[0]
                if pred in EMAIL_CATEGORIES:
                    ml_cat = pred
            except Exception:
                pass

        if ml_cat:
            return ml_cat
        if rule_score > 0:
            return best_rule_cat
        return "General Notifications"

    # =========================================================================
    # 3. PRIORITY DETECTION & EXPLAINABILITY (HIGH / MEDIUM / LOW)
    # =========================================================================
    def detect_priority(
        self,
        text,
        subject="",
        category="General Notifications",
        deadlines=None,
        response_required=False,
    ):
        """
        Determines priority strictly as High, Medium, or Low with honest reasoning.
        """
        combined = f"{subject} {text}".lower()
        now = datetime.utcnow()

        nearest_hours = None
        has_near_deadline = False
        has_any_deadline = bool(deadlines)
        deadline_str = ""

        if deadlines:
            for d in deadlines:
                date_val = d.get("parsed_date")
                if date_val:
                    try:
                        dt = _to_naive_utc(datetime.fromisoformat(date_val))
                        diff = (dt - now).total_seconds() / 3600
                        if nearest_hours is None or abs(diff) < abs(nearest_hours):
                            nearest_hours = diff
                        if -12 <= diff <= 168:  # Due within 7 days (or just due)
                            has_near_deadline = True
                            if diff <= 48:
                                deadline_str = f"Deadline within {max(0, int(diff))} hours"
                            else:
                                deadline_str = f"Deadline within {max(1, round(diff / 24))} days"
                            break
                        if diff > 168 and not deadline_str:
                            deadline_str = f"Upcoming deadline ({d.get('date_str') or d.get('formatted_date')})"
                    except Exception:
                        pass

        urgent_tokens = [
            "urgent",
            "immediately",
            "strictly",
            "mandatory",
            "final warning",
            "final notice",
            "last reminder",
            "penalty",
            "cancelled",
            "disqualified",
            "action required",
            "last date today",
            "due today",
            "overdue",
        ]
        urgent_count = sum(1 for t in urgent_tokens if t in combined)
        action_scan_text = _NO_REPLY_STRIP_RE.sub(" ", combined)
        action_count = len(_ACTION_TOKEN_RE.findall(action_scan_text))
        high_stakes = category in ["Placements", "Examinations", "Scholarships", "Fees", "Internships"]

        has_submission_or_fee = bool(
            deadlines
            and any(
                d.get("type") in ("Submission Deadline", "Exam Date", "Fee Deadline", "Registration Deadline", "Scholarship Deadline", "Placement / Drive Date")
                for d in deadlines
            )
        )

        is_non_urgent_category = category in (
            "Personal",
            "Events",
            "College Announcements",
            "General Notifications",
            "College Events",
            "General Announcements",
            "Others",
        )

        # High Priority: urgent deadline, near submission/action deadline, or urgent high-stakes action
        if has_near_deadline and (
            urgent_count >= 1
            or high_stakes
            or (
                not is_non_urgent_category
                and (action_count >= 1 or has_submission_or_fee)
            )
        ):
            priority = "High"
            reason = f"High priority: {deadline_str} and requires timely {category} action."
        elif has_any_deadline and category in ("Assignments", "Examinations", "Fees") and (action_count >= 1 or has_submission_or_fee):
            priority = "High"
            reason = f"High priority: {category} schedule or deliverable with explicit deadline ({deadline_str or 'dated'})."
        elif high_stakes and (action_count >= 1 or urgent_count >= 1):
            priority = "High"
            reason = f"High priority: Crucial {category} email requiring student action."
        elif urgent_count >= 1 and action_count >= 1:
            priority = "High"
            reason = "High priority: Urgent keywords paired with required student action."
        elif action_count >= 1 or has_submission_or_fee or response_required or (
            has_any_deadline
            and category in ("Assignments", "Examinations", "Placements", "Internships", "Scholarships", "Fees", "Events")
        ):
            priority = "Medium"
            reason = f"Medium priority: Contains an actionable request, response expectation, or scheduled date ({deadline_str or category})."
        elif category in ["College Announcements", "Events", "General Notifications", "Personal", "College Events", "General Announcements", "Others"]:
            priority = "Low"
            reason = f"Low priority: Informational {category} email with no deadline or mandatory action."
        else:
            priority = "Low"
            reason = f"Low priority: Informational update in category {category} with no urgent action required."

        return priority, reason

    # =========================================================================
    # 4. DEADLINE, IMPORTANT DATE & ACTION ITEM EXTRACTION
    # =========================================================================
    @staticmethod
    def _normalize_extracted_time(raw_time: str | None) -> str | None:
        if not raw_time:
            return None
        t = raw_time.strip()
        if not t:
            return None
        lc = t.lower()
        if lc == "midnight":
            return "11:59 PM"
        if lc == "noon":
            return "12:00 PM"
        dp = _get_dateparser()
        parsed_t = dp.parse(f"2026-01-01 {t}")
        if parsed_t:
            return parsed_t.strftime("%I:%M %p").lstrip("0")
        return t.upper()

    def extract_deadlines(self, text, subject=""):
        """
        Extracts submission deadlines, exam dates, fee due dates, and important dates
        strictly from explicit text (never invents dates or times).
        """
        deadlines = []
        clean_text = self._clean_text(text)
        sentences = self._split_into_sentences(clean_text)
        if subject:
            sentences.insert(0, subject)

        seen_dates = set()
        dp = _get_dateparser()
        rel_base = datetime.utcnow().replace(hour=9, minute=0, second=0, microsecond=0)

        for s in sentences:
            s_lower = s.lower()

            is_submission = any(
                cue in s_lower
                for cue in [
                    "deadline",
                    "last date",
                    "last day",
                    "due",
                    "submit",
                    "submission",
                    "closes",
                    "closing",
                    "register by",
                    "register before",
                    "apply before",
                    "apply by",
                    "pay by",
                    "pay before",
                    "before",
                    "until",
                    "valid till",
                    "on or before",
                ]
            )
            is_exam = any(
                cue in s_lower
                for cue in ["exam", "examination", "midterm", "mid-term", "end-term", "test", "quiz", "viva"]
            )
            is_fee = any(
                cue in s_lower
                for cue in ["fee", "tuition", "challan", "fine", "payment"]
            )
            is_event = any(
                cue in s_lower
                for cue in [
                    "interview",
                    "drive",
                    "workshop",
                    "webinar",
                    "hackathon",
                    "event",
                    "fest",
                    "seminar",
                    "commences",
                    "starts",
                    "held on",
                    "scheduled",
                    "opens on",
                    "holiday",
                ]
            )
            has_action = any(
                a in s_lower
                for a in [
                    "form",
                    "link",
                    "portal",
                    "upload",
                    "attend",
                    "send",
                    "report",
                    "complete",
                    "scholarship",
                    "fellowship",
                    "internship",
                    "assignment",
                ]
            )

            if not (is_submission or is_exam or is_fee or is_event or has_action):
                continue

            date_matches = _DATE_REGEX.findall(s)

            for match_str in date_matches:
                match_clean = match_str.strip(" ,.")
                if not match_clean or match_clean.lower() in seen_dates:
                    continue

                time_match = _EXPLICIT_TIME_RE.search(match_clean)
                time_str = self._normalize_extracted_time(time_match.group(1)) if time_match else None

                # Parse deterministically without leaking current wall-clock hour/minute when no time is given
                parsed_dt = _to_naive_utc(
                    dp.parse(
                        match_clean,
                        settings={
                            "PREFER_DATES_FROM": "future",
                            "RELATIVE_BASE": rel_base,
                        },
                    )
                )

                if parsed_dt:
                    if not time_str:
                        parsed_dt = parsed_dt.replace(hour=23, minute=59, second=0, microsecond=0)

                    date_str = f"{parsed_dt.day} {parsed_dt.strftime('%B %Y')}"
                    formatted_date = f"{date_str} at {time_str}" if time_str else date_str

                    is_ambiguous = match_clean.lower().split()[0] in {
                        "tomorrow",
                        "friday",
                        "monday",
                        "tuesday",
                        "wednesday",
                        "thursday",
                        "saturday",
                        "sunday",
                        "tonight",
                        "next",
                    }

                    if is_fee and (is_submission or "due" in s_lower):
                        event_type = "Fee Deadline"
                    elif is_exam and not is_submission:
                        event_type = "Exam Date"
                    elif "scholarship" in s_lower and is_submission:
                        event_type = "Scholarship Deadline"
                    elif ("placement" in s_lower or "drive" in s_lower or "interview" in s_lower):
                        event_type = "Placement / Drive Date"
                    elif is_submission:
                        event_type = "Submission Deadline"
                    elif is_event:
                        event_type = "Event Date"
                    else:
                        event_type = "Important Date"

                    deadlines.append(
                        {
                            "raw_text": match_clean,
                            "context": s.strip(),
                            "parsed_date": parsed_dt.isoformat(),
                            "date_str": date_str,
                            "time_str": time_str,
                            "has_explicit_time": bool(time_str),
                            "formatted_date": formatted_date,
                            "type": event_type,
                            "is_ambiguous": is_ambiguous,
                        }
                    )
                    seen_dates.add(match_clean.lower())

        return deadlines

    def identify_important_dates(self, text, subject="", deadlines=None):
        """Returns clean structured important dates (grounded strictly in email content)."""
        items = deadlines if deadlines is not None else self.extract_deadlines(text, subject)
        return [
            {
                "label": d.get("type", "Important Date"),
                "date": d.get("date_str") or d.get("formatted_date"),
                "time": d.get("time_str"),
                "raw_text": d.get("raw_text"),
                "parsed_date": d.get("parsed_date"),
                "context": d.get("context"),
                "is_ambiguous": bool(d.get("is_ambiguous")),
            }
            for d in items
        ]

    def extract_action_items(self, text, subject=""):
        """Extracts actionable tasks and imperative instructions."""
        clean_text = self._clean_text(text)
        sentences = self._split_into_sentences(clean_text)
        if not sentences and subject:
            sentences = [subject.strip()]
        action_items = []

        action_verbs = [
            "submit",
            "register",
            "fill",
            "complete",
            "upload",
            "send",
            "review",
            "attend",
            "bring",
            "verify",
            "apply",
            "confirm",
            "download",
            "prepare",
            "install",
            "pay",
            "reply",
            "respond",
            "collect",
            "check",
        ]

        for s in sentences:
            s_clean = s.strip()
            first_words = s_clean.lower().split()[:5]

            is_imperative = any(w.strip(",.:;") in action_verbs for w in first_words)
            has_must = any(
                phrase in s_clean.lower()
                for phrase in [
                    "students must",
                    "you are required to",
                    "please submit",
                    "please fill",
                    "please pay",
                    "please reply",
                    "please confirm",
                    "make sure to",
                    "kindly register",
                    "kindly submit",
                    "ensure that you",
                    "all students should",
                    "candidates must",
                ]
            )

            if (is_imperative or has_must) and 10 < len(s_clean) < 240:
                action_items.append(s_clean)

        return action_items[:6]

    @staticmethod
    def extract_task_title(action_items, subject="", text=""):
        """Derives a concise imperative task title (e.g. 'Submit Python assignment') from action text."""
        candidate = (action_items[0] if action_items else "") or ""
        if candidate:
            cleaned = candidate.strip().rstrip(".")
            cleaned = re.sub(
                r"^(?:dear\s+\w+,?\s*|please\s+|kindly\s+|students\s+must\s+|you\s+are\s+required\s+to\s+|all\s+students\s+should\s+|candidates\s+must\s+|make\s+sure\s+to\s+)",
                "",
                cleaned,
                flags=re.IGNORECASE,
            ).strip()
            # Strip trailing deadline/platform clause when creating concise task title
            cleaned = re.sub(
                r"\s+(?:on\s+or\s+before|before|by|until|latest\s+by|due\s+on|due\s+before)\s+(?:\d|Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec|Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday|tomorrow|tonight).*$",
                "",
                cleaned,
                flags=re.IGNORECASE,
            ).strip()
            # Remove possessive "your " immediately after leading verb (e.g. "Submit your Python assignment" -> "Submit Python assignment")
            cleaned = re.sub(r"^([A-Za-z]+)\s+your\s+", r"\1 ", cleaned, flags=re.IGNORECASE).strip()
            if 6 <= len(cleaned) <= 95:
                return cleaned[0].upper() + cleaned[1:]

        subj = (subject or "").strip()
        if subj:
            return subj[:85]
        return "Follow up on email"

    # =========================================================================
    # 5. SEMANTIC SIMILARITY AND EMAIL GROUPING
    # =========================================================================
    @staticmethod
    def _normalize_subject_for_grouping(subject: str | None) -> str:
        s = _SUBJECT_PREFIX_RE.sub("", (subject or "").strip())
        s = re.sub(r"[^a-zA-Z0-9\s]", " ", s)
        return re.sub(r"\s+", " ", s).strip().lower()

    @staticmethod
    def _subject_tokens(norm_subject: str) -> set[str]:
        return {
            t
            for t in norm_subject.split()
            if len(t) >= 3 and t not in _GROUP_TITLE_STOP and not t.isdigit()
        }

    @staticmethod
    def _extract_sender_key(sender: str | None) -> tuple[str, str]:
        raw = (sender or "").strip().lower()
        m = re.search(r"([a-z0-9._%+-]+)@([a-z0-9.-]+)", raw)
        if m:
            addr = f"{m.group(1)}@{m.group(2)}"
            return addr, m.group(2)
        return raw, ""

    def group_emails(self, emails_list, db_session=None):
        """
        Groups related emails using 4 complementary signals via Union-Find:
        1. Gmail thread ID (gmail_thread_id)
        2. Normalized subject match & subject token overlap
        3. Sender identity combined with shared category or topic tokens
        4. Cosine similarity over cached/computed semantic embeddings
        Reuses persisted/cached semantic vectors to avoid redundant re-computation.
        """
        n = len(emails_list) if emails_list else 0
        if n < 2:
            return []

        vectors = [
            self.get_or_compute_email_embedding(e, db_session=db_session)
            for e in emails_list
        ]
        norm_subjects = [
            self._normalize_subject_for_grouping(getattr(e, "subject", ""))
            for e in emails_list
        ]
        subj_tokens = [self._subject_tokens(ns) for ns in norm_subjects]
        senders = [self._extract_sender_key(getattr(e, "sender", "")) for e in emails_list]
        thread_ids = [
            (getattr(e, "gmail_thread_id", None) or "").strip() for e in emails_list
        ]
        categories = [(getattr(e, "category", None) or "") for e in emails_list]

        parent = list(range(n))

        def find(x: int) -> int:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a: int, b: int) -> None:
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra

        # Signal 1: Exact Gmail thread_id match (O(N))
        thread_buckets: dict[str, int] = {}
        for idx, tid in enumerate(thread_ids):
            if not tid:
                continue
            if tid in thread_buckets:
                union(thread_buckets[tid], idx)
            else:
                thread_buckets[tid] = idx

        # Signal 2: Exact normalized subject match (O(N))
        subj_buckets: dict[str, int] = {}
        for idx, ns in enumerate(norm_subjects):
            if len(ns) < 4:
                continue
            if ns in subj_buckets:
                union(subj_buckets[ns], idx)
            else:
                subj_buckets[ns] = idx

        generic_domains = {"gmail.com", "yahoo.com", "outlook.com", "hotmail.com"}

        # Signals 2b, 3, 4: Pairwise subject overlap, sender+topic, and semantic similarity
        for i in range(n):
            tok_i = subj_tokens[i]
            sender_i, dom_i = senders[i]
            cat_i = categories[i]
            vec_i = vectors[i]

            for j in range(i + 1, n):
                if find(i) == find(j):
                    continue

                tok_j = subj_tokens[j]
                shared_tokens = tok_i & tok_j
                union_tokens = tok_i | tok_j
                jaccard = (len(shared_tokens) / len(union_tokens)) if union_tokens else 0.0

                # Subject similarity: strong token overlap or 2+ specific topic words + same category
                same_cat = bool(cat_i and cat_i == categories[j])
                subj_similar = (
                    (len(shared_tokens) >= 2 and jaccard >= 0.45)
                    or (same_cat and len(shared_tokens) >= 2)
                    or (jaccard >= 0.6 and len(shared_tokens) >= 1)
                )

                # Sender similarity (same non-generic sender + same category or 1 shared topic token)
                sender_j, dom_j = senders[j]
                same_sender = bool(sender_i and sender_i == sender_j)
                same_org_domain = bool(
                    dom_i and dom_i == dom_j and dom_i not in generic_domains
                )
                sender_related = (
                    (same_sender and (same_cat or bool(shared_tokens)))
                    or (same_org_domain and same_cat and bool(shared_tokens))
                )

                # Semantic similarity over embeddings
                sim = self._cosine_dot(vec_i, vectors[j])
                semantic_similar = (same_cat and sim >= 0.34) or (sim >= 0.48)

                if subj_similar or sender_related or semantic_similar:
                    union(i, j)

        clusters_map: dict[int, list] = {}
        for idx in range(n):
            clusters_map.setdefault(find(idx), []).append(emails_list[idx])

        groups = []
        for members in clusters_map.values():
            if len(members) < 2:
                continue
            members.sort(key=lambda e: getattr(e, "received_date", None) or datetime.min)
            title = self._generate_group_title(members)
            cat_counts = Counter(
                getattr(e, "category", None) or "General Notifications" for e in members
            )
            primary_cat = cat_counts.most_common(1)[0][0]
            latest_dt = max(
                (getattr(e, "received_date", None) for e in members if getattr(e, "received_date", None)),
                default=None,
            )
            groups.append(
                {
                    "title": title,
                    "category": primary_cat,
                    "emails": members,
                    "latest_activity": latest_dt,
                    "summary": (
                        f"Grouped {len(members)} related {primary_cat.lower()} correspondence "
                        f"items around {title}."
                    ),
                }
            )

        groups.sort(
            key=lambda g: (len(g["emails"]), g.get("latest_activity") or datetime.min),
            reverse=True,
        )
        return groups

    def _generate_group_title(self, emails):
        cat_counts = Counter(
            getattr(e, "category", None) or "General Notifications" for e in emails
        )
        primary_cat = cat_counts.most_common(1)[0][0]

        # Collect meaningful subject tokens preserving readable capitalization
        clean_words: list[str] = []
        for e in emails:
            clean_subj = _SUBJECT_PREFIX_RE.sub("", getattr(e, "subject", "") or "")
            for tok in re.findall(r"\b[A-Za-z0-9]{2,}\b", clean_subj):
                if tok.lower() not in _GROUP_TITLE_STOP and not tok.isdigit():
                    clean_words.append(tok)

        freq = Counter(w.lower() for w in clean_words)
        # Map lowercase -> best capitalized form seen
        casing_map: dict[str, str] = {}
        for w in clean_words:
            lw = w.lower()
            if lw not in casing_map or (w[0].isupper() and not casing_map[lw][0].isupper()):
                casing_map[lw] = w if any(c.isupper() for c in w) else w.title()

        # Check company / course / topic hints for human-readable group names
        joined_subjects = " ".join(getattr(e, "subject", "") or "" for e in emails)
        if primary_cat == "Placements":
            co_m = _COMPANY_RE.search(joined_subjects) or re.search(
                r"\b([A-Z][A-Za-z0-9&.]{1,25})\s+(?:Placement|Campus|Recruitment|Drive)\b",
                joined_subjects,
            )
            if co_m:
                cand = co_m.group(1).strip(" .,-:")
                if cand.lower() not in _GROUP_TITLE_STOP and not cand.isdigit():
                    return f"{cand} Placement Drive"
        elif primary_cat == "Internships":
            top_topic = [
                casing_map[w]
                for w, _c in freq.most_common(3)
                if w not in {"internship", "internships", "opportunity", "opportunities"}
            ]
            if top_topic:
                return f"{top_topic[0]} Internship Opportunities"
            return "Internship Opportunities"
        elif primary_cat == "Scholarships":
            return "Scholarship Notifications"
        elif primary_cat == "Examinations":
            top_topic = [
                casing_map[w]
                for w, _c in freq.most_common(3)
                if w not in {"exam", "examination", "examinations", "schedule", "timetable"}
            ]
            if top_topic:
                return f"{top_topic[0]} Examination"
            return "Semester Examination"
        elif primary_cat == "Assignments":
            top_topic = [
                casing_map[w]
                for w, _c in freq.most_common(3)
                if w not in {"assignment", "assignments", "submission", "homework", "lab"}
            ]
            if top_topic:
                return f"{top_topic[0]} Assignments"
            return "Course Assignments"

        top_tokens = [casing_map[w] for w, _c in freq.most_common(3)]
        if top_tokens:
            return f"{' '.join(top_tokens[:2])} ({primary_cat})"
        first_subj = _SUBJECT_PREFIX_RE.sub("", getattr(emails[0], "subject", "") or "")
        return f"{primary_cat}: {first_subj[:45]}" if first_subj else f"{primary_cat} Thread"

    # =========================================================================
    # 6. RAG CHATBOT OVER STUDENT EMAILS (DELEGATED TO HYBRID RAG SERVICE)
    # =========================================================================
    @staticmethod
    def _extract_query_terms(query: str) -> list[str]:
        from app.services.rag_service import rag_service

        return rag_service.extract_query_terms(query)

    def answer_user_query(
        self,
        user_id: int,
        query: str,
        conversation_history: list[dict] | None = None,
    ) -> dict:
        """
        High-speed, hybrid RAG Q&A that avoids loading or vectorizing the
        entire email database for every question while supporting SQL intents and follow-ups.
        """
        from app.services.rag_service import rag_service

        return rag_service.answer_user_query(
            self, user_id=user_id, query=query, conversation_history=conversation_history
        )

    def answer_email_query(
        self,
        query,
        user_emails,
        user_tasks=None,
        conversation_history=None,
        user_profile=None,
    ):
        """
        Hybrid RAG Q&A grounded strictly in supplied email objects (used directly or in unit tests).
        """
        from app.services.rag_service import rag_service

        return rag_service.answer_email_query(
            self,
            query=query,
            user_emails=user_emails,
            user_tasks=user_tasks,
            conversation_history=conversation_history,
            user_profile=user_profile,
        )

    # =========================================================================
    # 7. PLACEMENT, INTERNSHIP, SCHOLARSHIP, EXAM/ASSIGNMENT & RESPONSE EXTRACTORS
    # =========================================================================
    def parse_placement_requirements(self, text, subject=""):
        """
        Extracts placement or internship criteria strictly present in the email text.
        Leaves unmentioned fields as None rather than inventing cutoffs or defaults.
        """
        clean = f"{subject}\n{text}"

        company_match = _COMPANY_RE.search(clean)
        company = company_match.group(1).strip(" .,-:") if company_match else None
        bad_companies = {
            "summer", "winter", "campus", "annual", "college", "on", "pool",
            "final", "company", "placement", "drive", "recruitment", "hiring",
        }
        if company and (company.isdigit() or company.lower() in bad_companies):
            company = None
        if not company:
            prefix_co = re.search(
                r"\b([A-Z][A-Za-z0-9&.]{1,30})\s+(?:Campus\s+Drive|Placement\s+Drive|Recruitment|Summer\s+Internship|Internship)\b",
                clean,
            )
            if prefix_co:
                cand = prefix_co.group(1).strip(" .,-:")
                if cand.lower() not in bad_companies and not cand.isdigit():
                    company = cand

        cgpa_match = _CGPA_RE.search(clean)
        min_cgpa = float(cgpa_match.group(1)) if cgpa_match else None

        branches = [b for b, pat in _BRANCH_PATTERNS.items() if pat.search(clean)]
        eligible_branches = ", ".join(branches) if branches else None

        max_backlogs = None
        if _BACKLOG_ZERO_RE.search(clean):
            max_backlogs = 0
        else:
            b_num = _BACKLOG_NUM_RE.search(clean)
            if b_num:
                max_backlogs = int(b_num.group(1))

        year_match = _YEAR_RE.search(clean)
        grad_year = year_match.group(1) if year_match else None

        sem_nums: list[str] = []
        for sm in _SEMESTER_RE.finditer(clean):
            raw_s = (sm.group(1) or sm.group(2) or "").strip()
            for num in re.findall(r"[1-8]", raw_s):
                if num not in sem_nums:
                    sem_nums.append(num)
        eligible_semesters = ", ".join(sem_nums) if sem_nums else None

        role_match = _ROLE_RE.search(clean)
        role = role_match.group(1).strip(" .,-:\r\n") if role_match else None
        if role:
            role = re.sub(r"\s+", " ", role).split("  ")[0].strip()
            if len(role) < 2:
                role = None

        ctc_match = _CTC_RE.search(clean)
        ctc = ctc_match.group(1).strip(" .,-:") if ctc_match else None

        return {
            "company_name": company[:120] if company else None,
            "job_role": role[:120] if role else None,
            "min_cgpa": min_cgpa,
            "eligible_branches": eligible_branches,
            "max_backlogs": max_backlogs,
            "graduation_years": grad_year,
            "eligible_semesters": eligible_semesters,
            "package_details": ctc,
        }

    def extract_placement_internship_info(
        self, text, subject="", category="", deadlines=None
    ):
        """Structured placement/internship extractor grounded strictly in email text."""
        if category not in ("Placements", "Internships") and not any(
            k in f"{subject} {text}".lower()
            for k in ("placement", "internship", "campus drive", "recruitment", "stipend", "ctc")
        ):
            return None

        req = self.parse_placement_requirements(text, subject)
        combined_lc = f"{subject} {text}".lower()
        mode = None
        for m_kw, m_label in (
            ("on-campus", "On-Campus"),
            ("virtual", "Virtual / Online"),
            ("online assessment", "Online Assessment"),
            ("remote", "Remote"),
            ("walk-in", "Walk-in"),
        ):
            if m_kw in combined_lc:
                mode = m_label
                break

        dl = deadlines[0] if deadlines else None
        return {
            "opportunity_type": (
                "Internship"
                if (category == "Internships" or "internship" in combined_lc or "stipend" in combined_lc)
                else "Placement"
            ),
            "company": req.get("company_name"),
            "role": req.get("job_role"),
            "compensation": req.get("package_details"),
            "min_cgpa": req.get("min_cgpa"),
            "eligible_branches": req.get("eligible_branches"),
            "max_backlogs": req.get("max_backlogs"),
            "graduation_batch": req.get("graduation_years"),
            "mode": mode,
            "deadline": dl.get("formatted_date") if dl else None,
        }

    def extract_scholarship_info(self, text, subject="", deadlines=None):
        """Extracts scholarship details (provider, award/amount, eligibility, docs, URL) cleanly."""
        clean = f"{subject}\n{text}"
        clean_lc = clean.lower()
        if not any(
            kw in clean_lc
            for kw in ("scholarship", "fellowship", "financial aid", "fee waiver", "fee concession", "merit award", "grant")
        ):
            return None

        title = subject.strip() if subject and any(k in subject.lower() for k in ("scholarship", "fellowship", "aid", "waiver", "grant")) else None
        if not title:
            s_match = re.search(
                r"\b([A-Z][A-Za-z0-9\s\-&]{3,60}(?:Scholarship|Fellowship|Grant|Fee Waiver|Financial Aid))\b",
                clean,
            )
            if s_match:
                title = s_match.group(1).strip()

        amt_match = _CURRENCY_AMT_RE.search(clean)
        amount = amt_match.group(0).strip() if amt_match else None

        doc_keywords = (
            "income certificate",
            "marksheet",
            "bonafide certificate",
            "caste certificate",
            "bank passbook",
            "aadhaar",
            "transcript",
            "recommendation letter",
            "statement of purpose",
        )
        docs = [d.title() for d in doc_keywords if d in clean_lc]

        eligibility_notes = []
        cgpa_m = _CGPA_RE.search(clean)
        if cgpa_m:
            eligibility_notes.append(f"Minimum CGPA {cgpa_m.group(1)}")
        inc_m = re.search(
            r"(?:family\s+income|annual\s+income)\s*(?:below|less\s+than|under|up\s+to|<=|<)\s*(?:rs\.?|inr|₹)?\s*([\d,.]+\s*(?:lakhs?|lpa|inr)?)",
            clean,
            re.IGNORECASE,
        )
        if inc_m:
            eligibility_notes.append(f"Income limit: {inc_m.group(1).strip()}")

        url_m = _URL_RE.search(clean)
        portal = url_m.group(0) if url_m else ("National Scholarship Portal (NSP)" if "nsp" in clean_lc else None)
        dl = deadlines[0] if deadlines else None

        return {
            "scholarship_name": title,
            "benefit_amount": amount,
            "eligibility": "; ".join(eligibility_notes) if eligibility_notes else None,
            "required_documents": docs,
            "portal": portal,
            "deadline": dl.get("formatted_date") if dl else None,
        }

    def extract_exam_assignment_info(
        self, text, subject="", category="", deadlines=None
    ):
        """Identifies examination & assignment details (course, platform/venue, date, requirements)."""
        clean = f"{subject}\n{text}"
        clean_lc = clean.lower()
        is_assign = category == "Assignments" or any(
            k in clean_lc for k in ("assignment", "homework", "lab report", "lab record", "project report", "gradescope")
        )
        is_exam = category == "Examinations" or any(
            k in clean_lc for k in ("exam", "examination", "midterm", "mid-term", "end-term", "quiz", "viva", "hall ticket", "admit card")
        )
        if not (is_assign or is_exam):
            return None

        course_code_m = _COURSE_CODE_RE.search(clean)
        subj_m = _COURSE_SUBJECT_RE.search(clean)
        course = None
        if course_code_m and subj_m:
            course = f"{course_code_m.group(1)} ({subj_m.group(1)})"
        elif course_code_m:
            course = course_code_m.group(1)
        elif subj_m:
            course = subj_m.group(1)

        vp_m = _VENUE_PLATFORM_RE.search(clean)
        platform_or_venue = vp_m.group(1).strip() if vp_m else None

        req_items = [
            item
            for item in ("Hall Ticket", "Admit Card", "ID Card", "Calculator", "Source Code", "PDF Report")
            if item.lower() in clean_lc
        ]

        dl = deadlines[0] if deadlines else None
        return {
            "assessment_type": (
                "Assignment & Examination"
                if (is_assign and is_exam)
                else ("Examination" if is_exam else "Assignment")
            ),
            "course_or_subject": course,
            "platform_or_venue": platform_or_venue,
            "requirements": req_items,
            "due_date": dl.get("date_str") if dl else None,
            "due_time": dl.get("time_str") if dl else None,
        }

    def detect_response_required(self, text, subject="", sender=""):
        """Detects whether the sender explicitly expects a reply, RSVP, confirmation, or acknowledgment."""
        combined = f"{subject}\n{text}".lower()
        sender_lc = (sender or "").lower()

        if any(
            na in combined or na in sender_lc
            for na in ("do not reply", "don't reply", "do-not-reply", "noreply", "no-reply", "automated message")
        ):
            return {
                "required": False,
                "response_type": None,
                "reason": "Automated notification sender (no reply expected).",
            }

        cues = [
            ("please reply", "Direct Reply"),
            ("kindly reply", "Direct Reply"),
            ("reply to this email", "Direct Reply"),
            ("reply with", "Direct Reply"),
            ("respond by", "Response Needed"),
            ("respond before", "Response Needed"),
            ("revert back", "Direct Reply"),
            ("let me know", "Confirmation / Inquiry"),
            ("rsvp", "RSVP"),
            ("confirm your attendance", "Attendance Confirmation"),
            ("confirm your participation", "Participation Confirmation"),
            ("acknowledge receipt", "Acknowledgment"),
            ("send your", "Information Requested"),
        ]
        for cue, r_type in cues:
            if cue in combined:
                return {
                    "required": True,
                    "response_type": r_type,
                    "reason": f"Sender requests {r_type.lower()} ('{cue}').",
                }

        # Catch explicit direct questions from people/instructors
        clean_t = self._clean_text(text)
        for s in self._split_into_sentences(clean_t):
            if "?" in s and any(
                pron in s.lower()
                for pron in ("can you", "could you", "would you", "will you", "are you", "have you", "please confirm")
            ):
                return {
                    "required": True,
                    "response_type": "Question / Confirmation",
                    "reason": "Email contains a direct question addressed to you.",
                }

        return {
            "required": False,
            "response_type": None,
            "reason": "No direct email reply requested.",
        }

    def analyze_email(
        self, text, subject="", sender="", precomputed_actions=None
    ):
        """
        Unified 10-capability AI email analyzer (Classification, Summarization, Priority,
        Deadlines, Action Items, Important Dates, Placement/Internship, Scholarship,
        Exam/Assignment, and Response-Required Detection) with zero fabricated information.
        """
        clean_subject = (subject or "").strip()
        clean_body = (text or "").strip()

        category = self.classify_email(clean_body, clean_subject)
        deadlines = self.extract_deadlines(clean_body, clean_subject)
        important_dates = self.identify_important_dates(
            clean_body, clean_subject, deadlines=deadlines
        )
        response_info = self.detect_response_required(
            clean_body, clean_subject, sender=sender
        )
        priority, priority_reason = self.detect_priority(
            clean_body,
            clean_subject,
            category=category,
            deadlines=deadlines,
            response_required=response_info["required"],
        )
        action_items = (
            precomputed_actions
            if precomputed_actions is not None
            else self.extract_action_items(clean_body, subject=clean_subject)
        )
        task_title = self.extract_task_title(
            action_items, subject=clean_subject, text=clean_body
        )
        summary = self.summarize_email(
            clean_body,
            clean_subject,
            sender=sender,
            precomputed_actions=action_items,
        )
        placement_info = self.extract_placement_internship_info(
            clean_body, clean_subject, category=category, deadlines=deadlines
        )
        scholarship_info = self.extract_scholarship_info(
            clean_body, clean_subject, deadlines=deadlines
        )
        assessment_info = self.extract_exam_assignment_info(
            clean_body, clean_subject, category=category, deadlines=deadlines
        )

        insights = {
            "important_dates": important_dates,
            "placement_internship_info": placement_info,
            "scholarship_info": scholarship_info,
            "exam_assignment_info": assessment_info,
            "response_required_detail": response_info,
        }

        return {
            "category": category,
            "priority": priority,
            "priority_reason": priority_reason,
            "deadlines": deadlines,
            "important_dates": important_dates,
            "action_items": action_items,
            "task_title": task_title,
            "summary": summary,
            "placement_internship_info": placement_info,
            "scholarship_info": scholarship_info,
            "exam_assignment_info": assessment_info,
            "response_required": bool(response_info["required"]),
            "response_reason": response_info["reason"],
            "ai_insights": insights,
        }

    def check_placement_eligibility(self, student_profile, requirement):
        """
        Compares student profile (CGPA, Branch, Graduation Year, Current Semester,
        and Active Backlogs) with company requirements safely.
        Reports 'Not specified in email' instead of inventing cutoffs when missing.
        """
        if not student_profile:
            return {
                "status": "Needs Verification",
                "reason": "Student profile is incomplete. Please update your CGPA, Branch, Graduation year, Semester, and Backlogs.",
                "matched": {},
            }

        reasons_fail = []
        reasons_verify = []
        reasons_pass = []
        is_eligible = True
        needs_verification = False
        matched = {}

        # 1. CGPA check
        student_cgpa = student_profile.cgpa
        req_cgpa = requirement.min_cgpa
        if req_cgpa is None:
            needs_verification = True
            matched["cgpa"] = {
                "pass": True,
                "status": "unknown",
                "msg": "Minimum CGPA not specified in email",
            }
            reasons_verify.append("Minimum CGPA not specified in email")
        elif student_cgpa is None:
            needs_verification = True
            matched["cgpa"] = {
                "pass": True,
                "status": "unknown",
                "msg": f"Required CGPA is {req_cgpa}; enter your CGPA in profile to verify",
            }
            reasons_verify.append("Your CGPA is missing from your academic profile")
        elif student_cgpa >= req_cgpa:
            msg = f"CGPA {student_cgpa} meets cutoff {req_cgpa}"
            matched["cgpa"] = {"pass": True, "status": "pass", "msg": msg}
            reasons_pass.append(msg)
        else:
            is_eligible = False
            msg = f"CGPA {student_cgpa} is below required {req_cgpa}"
            matched["cgpa"] = {"pass": False, "status": "fail", "msg": msg}
            reasons_fail.append(msg)

        # 2. Active Backlogs check
        student_backlogs = student_profile.backlogs
        req_backlogs = requirement.max_backlogs
        if req_backlogs is None:
            matched["backlogs"] = {
                "pass": True,
                "status": "unknown",
                "msg": "Max backlog limit not specified in email",
            }
        elif student_backlogs is None:
            needs_verification = True
            matched["backlogs"] = {
                "pass": True,
                "status": "unknown",
                "msg": f"Max allowed backlogs: {req_backlogs}; enter active backlogs in profile",
            }
            reasons_verify.append("Active backlogs count not set in profile")
        elif student_backlogs <= req_backlogs:
            msg = f"{student_backlogs} active backlogs (Max allowed: {req_backlogs})"
            matched["backlogs"] = {"pass": True, "status": "pass", "msg": msg}
            reasons_pass.append(msg)
        else:
            is_eligible = False
            msg = f"{student_backlogs} active backlog(s) exceeds allowed limit of {req_backlogs}"
            matched["backlogs"] = {"pass": False, "status": "fail", "msg": msg}
            reasons_fail.append(msg)

        # 3. Branch check with abbreviation expansion
        BRANCH_ALIASES = {
            "CSE": ["COMPUTER SCIENCE", "CSE", "CS"],
            "ISE": ["INFORMATION SCIENCE", "ISE", "IS"],
            "IT": ["INFORMATION TECHNOLOGY", "IT"],
            "ECE": ["ELECTRONICS AND COMMUNICATION", "ECE", "ELECTRONICS"],
            "EEE": ["ELECTRICAL AND ELECTRONICS", "EEE", "ELECTRICAL"],
            "ME": ["MECHANICAL", "ME", "MECHANICAL ENGINEERING"],
            "MECHANICAL": ["MECHANICAL", "ME", "MECHANICAL ENGINEERING"],
            "CE": ["CIVIL", "CE", "CIVIL ENGINEERING"],
            "CIVIL": ["CIVIL", "CE", "CIVIL ENGINEERING"],
            "AI/DS": [
                "ARTIFICIAL INTELLIGENCE",
                "DATA SCIENCE",
                "AI",
                "DS",
                "AI/DS",
                "AIDS",
            ],
            "CSBS": ["COMPUTER SCIENCE AND BUSINESS SYSTEMS", "CSBS"],
            "BIOTECH": ["BIOTECHNOLOGY", "BIOTECH", "BT"],
        }

        student_branch = (student_profile.branch or "").strip()
        student_branch_uc = student_branch.upper()
        if not requirement.eligible_branches:
            needs_verification = True
            matched["branch"] = {
                "pass": True,
                "status": "unknown",
                "msg": "Eligible branches not specified in email",
            }
            reasons_verify.append("Eligible branches not specified in email")
        elif not student_branch_uc:
            needs_verification = True
            matched["branch"] = {
                "pass": True,
                "status": "unknown",
                "msg": f"Eligible branches: {requirement.eligible_branches}; set your branch in profile",
            }
            reasons_verify.append("Your branch is missing from your profile")
        else:
            req_branches = [
                b.strip().upper()
                for b in requirement.eligible_branches.split(",")
                if b.strip()
            ]
            branch_matches = "ALL" in req_branches
            if not branch_matches:
                for rb in req_branches:
                    if rb in student_branch_uc or student_branch_uc in rb:
                        branch_matches = True
                        break
                    aliases = BRANCH_ALIASES.get(rb, [rb])
                    if any(alias in student_branch_uc for alias in aliases):
                        branch_matches = True
                        break

            if branch_matches:
                msg = f"Branch '{student_branch}' is eligible"
                matched["branch"] = {"pass": True, "status": "pass", "msg": msg}
                reasons_pass.append(msg)
            else:
                is_eligible = False
                msg = (
                    f"Branch '{student_branch}' is not in eligible branches "
                    f"({requirement.eligible_branches})"
                )
                matched["branch"] = {"pass": False, "status": "fail", "msg": msg}
                reasons_fail.append(msg)

        # 4. Graduation year check
        student_year = str(student_profile.graduation_year or "").strip()
        req_years = str(requirement.graduation_years or "").strip()
        if not req_years:
            matched["grad_year"] = {
                "pass": True,
                "status": "unknown",
                "msg": "Graduation batch not specified in email",
            }
        elif not student_year:
            needs_verification = True
            matched["grad_year"] = {
                "pass": True,
                "status": "unknown",
                "msg": f"Required batch: {req_years}; set your graduation year in profile",
            }
            reasons_verify.append("Graduation year missing in profile")
        elif student_year in req_years:
            msg = f"Graduation year {student_year} matches batch {req_years}"
            matched["grad_year"] = {"pass": True, "status": "pass", "msg": msg}
            reasons_pass.append(msg)
        else:
            is_eligible = False
            msg = f"Graduation year {student_year} does not match eligible batch {req_years}"
            matched["grad_year"] = {"pass": False, "status": "fail", "msg": msg}
            reasons_fail.append(msg)

        # 5. Current semester check (only enforced when email specifies semester eligibility)
        req_sems_raw = str(getattr(requirement, "eligible_semesters", None) or "").strip()
        student_sem = getattr(student_profile, "current_semester", None)
        if not req_sems_raw:
            matched["semester"] = {
                "pass": True,
                "status": "unknown",
                "msg": "Semester requirement not specified in email",
            }
        elif student_sem is None:
            needs_verification = True
            matched["semester"] = {
                "pass": True,
                "status": "unknown",
                "msg": f"Required semester(s): {req_sems_raw}; set current semester in profile",
            }
            reasons_verify.append(f"Current semester not set (drive specifies Sem {req_sems_raw})")
        else:
            req_sem_nums = set(re.findall(r"[1-8]", req_sems_raw))
            if str(student_sem) in req_sem_nums:
                msg = f"Current semester {student_sem} matches requirement (Sem {req_sems_raw})"
                matched["semester"] = {"pass": True, "status": "pass", "msg": msg}
                reasons_pass.append(msg)
            else:
                is_eligible = False
                msg = f"Current semester {student_sem} does not match required semester(s) {req_sems_raw}"
                matched["semester"] = {"pass": False, "status": "fail", "msg": msg}
                reasons_fail.append(msg)

        if not is_eligible:
            return {
                "status": "Not Eligible",
                "reason": "; ".join(reasons_fail),
                "matched": matched,
            }
        if needs_verification:
            verify_detail = "; ".join(reasons_verify)
            pass_note = f" Verified so far: {'; '.join(reasons_pass)}." if reasons_pass else ""
            return {
                "status": "Needs Verification",
                "reason": f"{verify_detail}.{pass_note}",
                "matched": matched,
            }
        return {
            "status": "Eligible",
            "reason": (
                "Eligible — all stated criteria satisfied: " + "; ".join(reasons_pass)
                if reasons_pass
                else "Eligible based on stated criteria."
            ),
            "matched": matched,
        }

    # =========================================================================
    # 8. SMART REPLY GENERATOR
    # =========================================================================
    def generate_reply_draft(
        self, email_subject, email_body, tone="Formal", intent="faculty"
    ):
        """
        Generates customized response drafts in Formal, Polite, or Short & Professional tones.
        """
        sender_preview = "Respected Professor / Sir / Ma'am"
        if intent == "placement":
            sender_preview = "Dear Placement Cell / Hiring Team"
        elif intent == "internship":
            sender_preview = "Dear Internship Coordinator"

        if tone == "Formal":
            draft = (
                f"{sender_preview},\n\n"
                f'Thank you for your email regarding "{email_subject}".\n\n'
                f"I have reviewed the details and instructions provided. I am writing to confirm that I have noted the required guidelines and am proceeding accordingly. Please find the requested details attached / updated as required.\n\n"
                f"Should you require any further information or documentation from my end, please feel free to inform me.\n\n"
                f"Thank you for your guidance and support.\n\n"
                f"Sincerely,\n[Your Name]\n[Student ID / Roll No.]\n[Department / Branch]"
            )
        elif tone == "Polite":
            draft = (
                f"{sender_preview},\n\n"
                f"I hope you are having a wonderful day.\n\n"
                f'Thank you very much for updating us regarding "{email_subject}". I truly appreciate the clear instructions provided. I have taken note of the schedule and deadlines, and I will ensure that all required submissions are completed on time.\n\n'
                f"If there are any additional prerequisites I should prepare beforehand, please let me know.\n\n"
                f"Warm regards,\n[Your Name]\n[Contact Information]"
            )
        else:  # Short and Professional
            draft = (
                f"{sender_preview},\n\n"
                f'Acknowledged with thanks regarding "{email_subject}".\n\n'
                f"I have noted the instructions and deadlines and will proceed as directed. Kindly let me know if any further clarification is required.\n\n"
                f"Best regards,\n[Your Name]\n[Roll Number]"
            )

        return draft

    # =========================================================================
    # 9. SMART STUDY AND TASK PLANNER
    # =========================================================================
    def plan_study_schedule(
        self,
        tasks_list,
        subjects=None,
        topics=None,
        upcoming_exams=None,
        daily_available_hours: float = 4.0,
    ):
        """
        Generates realistic daily study plan suggestions honoring available daily hours,
        combining pending Tasks (assignments/exams) and incomplete StudyTopics ordered by
        exam/deadline urgency and priority.
        """
        daily_cap = max(1.0, min(14.0, float(daily_available_hours or 4.0)))
        prio_order = {"Critical": 0, "High": 1, "Medium": 2, "Low": 3}

        work_items: list[dict] = []

        # 1. Incomplete Tasks (Assignments, Exams, etc.)
        for t in tasks_list or []:
            if getattr(t, "status", "") == "Completed":
                continue
            due_dt = getattr(t, "due_date", None)
            hrs = max(0.5, float(getattr(t, "estimated_hours", None) or 2.0))
            work_items.append(
                {
                    "kind": "task",
                    "source_id": t.id,
                    "title": t.title,
                    "category": getattr(t, "category", "Assignments") or "Assignments",
                    "priority": getattr(t, "priority", "Medium") or "Medium",
                    "due_dt": due_dt,
                    "hours": hrs,
                    "reason": (
                        f"Task ({t.priority} priority)"
                        + (f", due {due_dt.strftime('%b %d')}" if due_dt else ", flexible deadline")
                    ),
                }
            )

        # 2. Incomplete StudyTopics linked to Subjects
        subj_map = {s.id: s for s in (subjects or [])}
        for top in topics or []:
            if getattr(top, "is_completed", False):
                continue
            subj = subj_map.get(getattr(top, "subject_id", None))
            subj_name = subj.name if subj else "Study Topic"
            exam_dt = getattr(subj, "exam_date", None) if subj else None
            hrs = max(0.5, float(getattr(top, "estimated_hours", None) or 1.5))
            work_items.append(
                {
                    "kind": "topic",
                    "source_id": top.id,
                    "title": f"{subj_name}: {top.title}",
                    "category": "Exam Prep" if exam_dt else subj_name,
                    "priority": getattr(top, "priority", "Medium") or "Medium",
                    "due_dt": exam_dt,
                    "hours": hrs,
                    "reason": (
                        f"Subject topic for {subj_name}"
                        + (f" (Exam: {exam_dt.strftime('%b %d')})" if exam_dt else "")
                    ),
                }
            )

        # 3. Any upcoming exam dates not already covered by a StudySubject/Task
        existing_titles_lc = " ".join(w["title"].lower() for w in work_items)
        for ex in upcoming_exams or []:
            ex_title = (ex.get("title") or "").strip()
            ex_dt = ex.get("date_dt")
            if ex_title and ex_title.lower()[:18] not in existing_titles_lc:
                work_items.append(
                    {
                        "kind": "exam",
                        "source_id": None,
                        "title": f"Exam Prep: {ex_title[:90]}",
                        "category": "Examinations",
                        "priority": "High",
                        "due_dt": ex_dt,
                        "hours": 2.0,
                        "reason": (
                            f"Upcoming examination on {ex_dt.strftime('%b %d')}"
                            if ex_dt
                            else "Upcoming examination preparation"
                        ),
                    }
                )

        if not work_items:
            return {
                "summary": "All tasks and study topics are completed! Add new subjects/topics or import upcoming assignments.",
                "schedule": [],
            }

        work_items.sort(
            key=lambda w: (
                prio_order.get(w["priority"], 2),
                w["due_dt"] if w["due_dt"] else datetime.max,
            )
        )

        # Pack sessions cleanly across days respecting daily_cap
        day_windows = [
            ("09:00 AM - 11:00 AM", "Morning Deep Focus"),
            ("02:00 PM - 04:00 PM", "Afternoon Practice"),
            ("06:30 PM - 08:30 PM", "Evening Review"),
            ("09:00 PM - 10:30 PM", "Night Wrap-Up"),
        ]

        schedule = []
        today = datetime.utcnow().date()
        day_idx = 0
        day_used = 0.0
        slot_in_day = 0

        for item in work_items[:12]:
            remaining = item["hours"]
            part = 1
            while remaining > 0.05 and len(schedule) < 18:
                avail_today = daily_cap - day_used
                if avail_today < 0.5:
                    day_idx += 1
                    day_used = 0.0
                    slot_in_day = 0
                    avail_today = daily_cap

                block_hrs = round(min(remaining, avail_today, 2.5), 1)
                plan_day = today + timedelta(days=day_idx)
                slot_time, slot_name = day_windows[slot_in_day % len(day_windows)]
                title_suffix = f" (Part {part})" if item["hours"] > 2.5 else ""

                schedule.append(
                    {
                        "slot_id": len(schedule) + 1,
                        "day": plan_day.strftime("%A, %b %d"),
                        "day_iso": plan_day.isoformat(),
                        "time_slot": slot_time,
                        "session_name": slot_name,
                        "task_id": item["source_id"] if item["kind"] == "task" else None,
                        "topic_id": item["source_id"] if item["kind"] == "topic" else None,
                        "task_title": f"{item['title']}{title_suffix}",
                        "category": item["category"],
                        "priority": item["priority"],
                        "estimated_hours": block_hrs,
                        "due_date": (
                            item["due_dt"].strftime("%b %d") if item["due_dt"] else "Flexible"
                        ),
                        "recommendation_reason": item["reason"],
                        "completed": False,
                        "notes": "",
                    }
                )
                remaining = round(remaining - block_hrs, 2)
                day_used = round(day_used + block_hrs, 2)
                slot_in_day += 1
                part += 1

        days_span = day_idx + 1
        summary = (
            f"Generated {len(schedule)} realistic study block(s) across {days_span} day(s) "
            f"within your {daily_cap:.1f} hrs/day budget."
        )
        return {"summary": summary, "schedule": schedule}

    # =========================================================================
    # Helpers
    # =========================================================================
    def _clean_text(self, text):
        if not text:
            return ""
        text = _NL_CRLF_RE.sub("\n", text)
        text = _NL_MULTI_RE.sub("\n\n", text)
        text = _WS_MULTI_RE.sub(" ", text)
        return text.strip()


# Singleton engine instance
ai_engine = StudentAIEngine()
