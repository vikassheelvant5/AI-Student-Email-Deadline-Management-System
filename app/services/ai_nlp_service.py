import logging
import re
from datetime import datetime, timedelta

import dateparser

logger = logging.getLogger(__name__)

# Category definitions
EMAIL_CATEGORIES = [
    "Academics",
    "Assignments",
    "Examinations",
    "Placements",
    "Internships",
    "Scholarships",
    "Workshops",
    "Hackathons",
    "College Events",
    "Certifications",
    "General Announcements",
    "Others",
]

# Category keyword fingerprints for hybrid classifier
CATEGORY_KEYWORDS = {
    "Assignments": [
        "assignment",
        "homework",
        "submission",
        "project report",
        "lab record",
        "problem set",
        "code submission",
        "lms",
        "moodle",
        "canvas",
        "gradescope",
        "turnitin",
        "github classroom",
        "submit by",
    ],
    "Examinations": [
        "exam",
        "examination",
        "midterm",
        "mid-term",
        "end-term",
        "semester exam",
        "hall ticket",
        "admit card",
        "timetable",
        "seating arrangement",
        "re-evaluation",
        "supplementary",
        "viva voce",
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
        "fee concession",
        "merit award",
        "stipend scholarship",
        "fellowship",
        "grant",
        "tuition fee waiver",
        "nsp",
        "post-matric",
    ],
    "Workshops": [
        "workshop",
        "hands-on",
        "bootcamp",
        "masterclass",
        "training program",
        "seminar",
        "guest lecture",
        "webinar",
        "faculty development",
    ],
    "Hackathons": [
        "hackathon",
        "coding contest",
        "ideathon",
        "makeathon",
        "codefest",
        "prize pool",
        "devpost",
        "smart india hackathon",
        "sih",
        "team registration",
    ],
    "College Events": [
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
    ],
    "Certifications": [
        "certification",
        "nptel",
        "coursera",
        "swayam",
        "edx",
        "certificate of completion",
        "exam voucher",
        "credential",
        "proctored exam",
    ],
    "Academics": [
        "lecture notes",
        "syllabus",
        "curriculum",
        "attendance",
        "course registration",
        "elective",
        "faculty advisor",
        "class cancelled",
        "rescheduled class",
        "department circular",
    ],
    "General Announcements": [
        "circular",
        "holiday",
        "campus closed",
        "library hours",
        "hostel notice",
        "mess food",
        "maintenance",
        "bus schedule",
        "id card",
        "administrative office",
    ],
}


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
        self._classifier_model = None
        self._tfidf_vectorizer = None
        self._models_loaded = False
        self._init_classifier()

    def _init_classifier(self):
        """Train a lightweight TF-IDF classifier on typical college email templates."""
        try:
            from sklearn.feature_extraction.text import TfidfVectorizer
            from sklearn.linear_model import LogisticRegression

            # Synthetic seed corpus for college domains
            seed_data = [
                (
                    "Assignment 3 for CS301 Database Systems is due this Friday on LMS. Submit SQL queries.",
                    "Assignments",
                ),
                (
                    "Submit your machine learning lab report before midnight on Sunday.",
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
                    "State Government Post-Matric Fee concession scheme. Apply on scholarship portal.",
                    "Scholarships",
                ),
                (
                    "Hands-on Workshop on Generative AI and Large Language Models in Computer Lab 3.",
                    "Workshops",
                ),
                (
                    "Two-day hands-on bootcamp on Docker and Kubernetes with industry certificate.",
                    "Workshops",
                ),
                (
                    "Register for Smart India Hackathon internal college hackathon. Cash prize 50,000 INR.",
                    "Hackathons",
                ),
                (
                    "Annual 36-hour Hackathon registrations open. Form teams of 3 to 4 members.",
                    "Hackathons",
                ),
                (
                    "College Annual Cultural Fest 'Aura 2026' auditions for music and dance club.",
                    "College Events",
                ),
                (
                    "Inter-department sports tournament football and cricket match schedule.",
                    "College Events",
                ),
                (
                    "NPTEL Swayam examination registration and fee payment deadline.",
                    "Certifications",
                ),
                (
                    "AWS Cloud Practitioner certification voucher code and registration details.",
                    "Certifications",
                ),
                (
                    "Class rescheduled: Data Structures lecture moved from Room 201 to Seminar Hall 1.",
                    "Academics",
                ),
                (
                    "Elective course allotment list for upcoming 6th semester. Check your registered courses.",
                    "Academics",
                ),
                (
                    "College will remain closed tomorrow on account of public holiday circular.",
                    "General Announcements",
                ),
                (
                    "Hostel mess committee meeting and fee payment notice for hostel residents.",
                    "General Announcements",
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
    # 1. EMAIL SUMMARIZATION
    # =========================================================================
    def summarize_email(self, text, subject="", sender=""):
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

        # Extract Action Items
        action_items = self.extract_action_items(clean_text)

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
        # Only attempt remote download if explicitly enabled in environment
        import os

        if os.environ.get("USE_TRANSFORMERS", "false").lower() not in ["true", "1"]:
            return False
        try:
            import importlib

            importlib.import_module("torch")
            importlib.import_module("transformers")
            return True
        except ImportError:
            return False

    def _run_hf_summarizer(self, text):
        try:
            from transformers import pipeline

            if self._summarizer_pipeline is None:
                # Attempt fast load with local_files_only if available
                self._summarizer_pipeline = pipeline(
                    "summarization", model="sshleifer/distilbart-cnn-12-6", device=-1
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
        parts = re.split(r"(?<=[.!?])\s+", text)
        return [p.strip() for p in parts if len(p.strip()) > 10]

    def _score_sentences(self, sentences, subject=""):
        """Scores sentences based on keyword cues, position, and subject overlap."""
        if not sentences:
            return []

        subject_words = set(re.findall(r"\b[a-zA-Z]{3,}\b", subject.lower()))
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
            s_words = set(re.findall(r"\b[a-zA-Z]{3,}\b", s_lower))

            score = 0.0
            # Position bias: early sentences often contain core purpose
            if idx == 0:
                score += 1.5
            elif idx == 1:
                score += 1.0

            # Subject match
            overlap = len(subject_words.intersection(s_words))
            score += overlap * 1.2

            # Urgency & action words
            for cue in urgent_cues:
                if cue in s_lower:
                    score += 1.3

            # Has date / time mentions
            if re.search(
                r"\b(\d{1,2}[:/.-]\d{1,2}|\d{4}|pm|am|tomorrow|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b",
                s_lower,
            ):
                score += 1.4

            scores.append((s, score))

        scores.sort(key=lambda x: x[1], reverse=True)
        return scores

    def _extract_key_points(self, sentences, subject=""):
        points = []
        for s in sentences:
            s_clean = s.strip()
            # Look for imperative or informative patterns
            if any(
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
                if len(s_clean) < 220:
                    points.append(s_clean)

        if not points and sentences:
            points = sentences[:3]
        return points[:5]

    # =========================================================================
    # 2. EMAIL CLASSIFICATION
    # =========================================================================
    def classify_email(self, text, subject=""):
        """Classifies email into one of the 12 categories using hybrid ML + Rules."""
        combined = f"{subject} {text}".lower()

        # Rule-based score accumulator
        scores = {cat: 0 for cat in EMAIL_CATEGORIES}

        # Check keyword matches
        for cat, keywords in CATEGORY_KEYWORDS.items():
            for kw in keywords:
                if kw in combined:
                    scores[cat] += 2 if kw in subject.lower() else 1

        best_rule_cat = max(scores, key=scores.get)
        rule_score = scores[best_rule_cat]

        # ML model prediction
        ml_cat = None
        if self._classifier_model and self._tfidf_vectorizer:
            try:
                vec = self._tfidf_vectorizer.transform([f"{subject} {text}"])
                ml_cat = self._classifier_model.predict(vec)[0]
            except Exception:
                pass

        if rule_score >= 2:
            return best_rule_cat
        elif ml_cat:
            return ml_cat
        elif rule_score > 0:
            return best_rule_cat
        else:
            return "General Announcements"

    # =========================================================================
    # 3. PRIORITY DETECTION & EXPLAINABILITY
    # =========================================================================
    def detect_priority(self, text, subject="", category="Others", deadlines=None):
        """
        Determines priority: Critical, High, Medium, Low.
        Provides an honest, context-aware explanation.
        """
        combined = f"{subject} {text}".lower()
        now = datetime.utcnow()

        # Signals
        has_immediate_deadline = False
        deadline_str = ""
        if deadlines:
            for d in deadlines:
                date_val = d.get("parsed_date")
                if date_val:
                    try:
                        dt = datetime.fromisoformat(date_val)
                        diff = (dt - now).total_seconds() / 3600
                        if 0 <= diff <= 48:
                            has_immediate_deadline = True
                            deadline_str = f"Deadline within {int(diff)} hours"
                            break
                        elif 0 <= diff <= 120:
                            deadline_str = f"Deadline within {int(diff / 24)} days"
                    except Exception:
                        pass

        # Keywords
        urgent_tokens = [
            "urgent",
            "immediate",
            "strictly",
            "mandatory",
            "final warning",
            "penalty",
            "cancelled",
            "disqualified",
            "action required",
        ]
        action_tokens = [
            "submit",
            "register",
            "fill",
            "apply",
            "attend",
            "upload",
            "verify",
        ]

        urgent_count = sum(1 for t in urgent_tokens if t in combined)
        action_count = sum(1 for t in action_tokens if t in combined)

        # High-stakes categories
        high_stakes = category in ["Placements", "Examinations", "Scholarships"]

        # Determine Priority
        if has_immediate_deadline and (urgent_count >= 1 or high_stakes):
            priority = "Critical"
            reason = f"Urgent action required: {deadline_str} and involves critical academic/career consequences ({category})."
        elif has_immediate_deadline:
            priority = "High"
            reason = f"High priority because {deadline_str}."
        elif high_stakes and (action_count >= 1 or urgent_count >= 1):
            priority = "High"
            reason = f"High priority: Crucial {category} update requiring action ({action_count} actionable steps detected)."
        elif urgent_count >= 2 and action_count >= 1:
            priority = "High"
            reason = "High priority: Urgent instructions detected requiring direct student action."
        elif action_count >= 1 or deadline_str != "":
            priority = "Medium"
            reason = f"Medium priority: Contains actionable tasks or an upcoming schedule ({deadline_str or 'standard deadline'})."
        elif category in ["General Announcements", "College Events", "Others"]:
            priority = "Low"
            reason = f"Low priority: Informational announcement ({category}) with no immediate mandatory individual action."
        else:
            priority = "Medium"
            reason = f"Standard priority academic notification in category {category}."

        return priority, reason

    # =========================================================================
    # 4. DEADLINE AND ACTION ITEM EXTRACTION
    # =========================================================================
    def extract_deadlines(self, text, subject=""):
        """
        Extracts submission deadlines, event dates, registration dates, exam dates.
        Distinguishes event dates from actual submission deadlines.
        Flags ambiguous dates.
        """
        deadlines = []
        clean_text = self._clean_text(text)
        sentences = self._split_into_sentences(clean_text)
        if subject:
            sentences.insert(0, subject)

        seen_dates = set()

        # Comprehensive date pattern matching:
        # Handles:
        # - "November 29, 2026" / "Nov 29 2026" / "29th November 2026"
        # - "2026-11-29" / "29/11/2026" / "29-11-2026"
        # - "Friday by 5:00 PM" / "tomorrow 11:59 PM" / "next Monday"
        date_regex = re.compile(
            r"\b(?:"
            r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
            r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+\d{1,2}(?:st|nd|rd|th)?(?:\s*,?\s*\d{2,4})?(?:\s+at\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)?)?|"
            r"\d{1,2}(?:st|nd|rd|th)?\s+(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
            r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)(?:\s*,?\s*\d{2,4})?(?:\s+at\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)?)?|"
            r"\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}|"
            r"\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|"
            r"(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)(?:\s+at\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)?)?|"
            r"tomorrow(?:\s+at\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)?)?|"
            r"tonight|next\s+(?:week|month|Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)"
            r")\b",
            re.IGNORECASE,
        )

        for s in sentences:
            s_lower = s.lower()

            # Check for deadline / event / action cues
            is_submission = any(
                cue in s_lower
                for cue in [
                    "deadline",
                    "last date",
                    "due",
                    "submit",
                    "submission",
                    "closes",
                    "register by",
                    "register before",
                    "apply before",
                    "apply by",
                    "before",
                    "on or before",
                ]
            )
            is_event = any(
                cue in s_lower
                for cue in [
                    "exam",
                    "examination",
                    "test",
                    "interview",
                    "workshop",
                    "webinar",
                    "event",
                    "commences",
                    "held on",
                    "scheduled on",
                    "viva",
                ]
            )

            # Also catch if action words exist in sentence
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
                ]
            )

            if not (is_submission or is_event or has_action):
                continue

            date_matches = date_regex.findall(s)

            for match_str in date_matches:
                match_clean = match_str.strip()
                if match_clean.lower() in seen_dates:
                    continue

                # Parse with dateparser
                parsed_dt = dateparser.parse(
                    match_clean,
                    settings={
                        "PREFER_DATES_FROM": "future",
                        "RELATIVE_BASE": datetime.utcnow(),
                    },
                )

                if parsed_dt:
                    is_ambiguous = match_clean.lower() in [
                        "tomorrow",
                        "friday",
                        "monday",
                        "tonight",
                        "next week",
                    ]
                    event_type = (
                        "Submission Deadline"
                        if is_submission
                        else ("Event / Exam Date" if is_event else "Important Date")
                    )

                    deadlines.append(
                        {
                            "raw_text": match_clean,
                            "context": s.strip(),
                            "parsed_date": parsed_dt.isoformat(),
                            "formatted_date": parsed_dt.strftime("%b %d, %Y %I:%M %p"),
                            "type": event_type,
                            "is_ambiguous": is_ambiguous,
                        }
                    )
                    seen_dates.add(match_clean.lower())

        return deadlines

    def extract_action_items(self, text):
        """Extracts actionable tasks and imperative instructions."""
        clean_text = self._clean_text(text)
        sentences = self._split_into_sentences(clean_text)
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
        ]

        for s in sentences:
            s_clean = s.strip()
            first_words = s_clean.lower().split()[:4]

            # Check if sentence starts with imperative verb or has strong instruction
            is_imperative = any(w in action_verbs for w in first_words)
            has_must = any(
                phrase in s_clean.lower()
                for phrase in [
                    "students must",
                    "you are required to",
                    "please submit",
                    "please fill",
                    "make sure to",
                    "kindly register",
                    "ensure that you",
                    "all students should",
                ]
            )

            if (is_imperative or has_must) and 15 < len(s_clean) < 220:
                action_items.append(s_clean)

        return action_items[:6]

    # =========================================================================
    # 5. SEMANTIC SIMILARITY AND EMAIL GROUPING
    # =========================================================================
    def group_emails(self, emails_list):
        """
        Groups emails into cohesive clusters (e.g., 'TCS Placement Drive', 'Midterm Exams').
        Uses TF-IDF / Sentence Transformers cosine similarity.
        """
        if not emails_list or len(emails_list) < 2:
            return []

        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.metrics.pairwise import cosine_similarity

        # Prepare corpus
        corpus = [f"{e.subject} {e.sender} {e.body[:400]}" for e in emails_list]
        vectorizer = TfidfVectorizer(stop_words="english", max_features=500)
        tfidf_matrix = vectorizer.fit_transform(corpus)
        sim_matrix = cosine_similarity(tfidf_matrix)

        # Grouping with a similarity threshold of 0.28
        threshold = 0.25
        visited = set()
        groups = []

        for i in range(len(emails_list)):
            if i in visited:
                continue
            current_group = [emails_list[i]]
            visited.add(i)

            for j in range(i + 1, len(emails_list)):
                if j not in visited and sim_matrix[i, j] >= threshold:
                    current_group.append(emails_list[j])
                    visited.add(j)

            if len(current_group) > 1:
                # Synthesize a group title
                title = self._generate_group_title(current_group)
                groups.append(
                    {
                        "title": title,
                        "category": current_group[0].category,
                        "emails": current_group,
                        "summary": f"Grouped {len(current_group)} related correspondence items regarding {title}.",
                    }
                )

        return groups

    def _generate_group_title(self, emails):
        # Look for common proper nouns or subject tokens
        all_subjects = " ".join([e.subject for e in emails])
        words = re.findall(r"\b[A-Z][a-zA-Z0-9]{2,}\b", all_subjects)
        from collections import Counter

        counts = Counter(words)
        common = [
            w
            for w, c in counts.most_common(2)
            if w not in ["The", "For", "And", "From", "Notice", "Update", "Dear"]
        ]
        if common:
            return f"{' '.join(common)} Thread / Updates"
        return f"{emails[0].category}: {emails[0].subject[:40]}..."

    # =========================================================================
    # 6. RAG CHATBOT OVER STUDENT EMAILS
    # =========================================================================
    def answer_email_query(self, query, user_emails, user_tasks=None):
        """
        RAG Q&A grounded strictly in the student's emails.
        Returns answer, citations/sources, and confidence.
        """
        if not user_emails:
            return {
                "answer": "You don't have any emails uploaded yet. Please paste or upload your emails first, and I will be happy to answer questions about them!",
                "sources": [],
            }

        q_lower = query.lower().strip()

        # Handle specific common intents directly
        if (
            "upcoming deadline" in q_lower
            or "due this week" in q_lower
            or "deadlines" in q_lower
        ):
            return self._answer_deadlines_query(user_emails, user_tasks)

        if "pending task" in q_lower or "what tasks" in q_lower:
            return self._answer_tasks_query(user_tasks)

        if "placement" in q_lower:
            placement_emails = [
                e
                for e in user_emails
                if e.category == "Placements" or "placement" in e.subject.lower()
            ]
            if placement_emails:
                ans = (
                    f"Found **{len(placement_emails)} placement-related email(s)**:\n\n"
                )
                sources = []
                for pe in placement_emails[:4]:
                    ans += f"- **{pe.subject}** (Sender: `{pe.sender}`)\n  Priority: `{pe.priority}` | Deadlines: {pe.deadlines or 'Check email'}\n"
                    sources.append(
                        {"id": pe.id, "subject": pe.subject, "sender": pe.sender}
                    )
                return {"answer": ans, "sources": sources}

        # Vector / TF-IDF Retrieval over all emails
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.metrics.pairwise import cosine_similarity

        docs = []
        email_map = []
        for e in user_emails:
            doc_text = f"Subject: {e.subject}\nSender: {e.sender}\nCategory: {e.category}\nPriority: {e.priority}\nBody: {e.body}"
            docs.append(doc_text)
            email_map.append(e)

        try:
            vectorizer = TfidfVectorizer(stop_words="english")
            tfidf = vectorizer.fit_transform(docs)
            q_vec = vectorizer.transform([query])
            sims = cosine_similarity(q_vec, tfidf)[0]

            # Rank documents
            ranked_indices = sims.argsort()[::-1]
            top_matches = [
                (email_map[idx], sims[idx])
                for idx in ranked_indices
                if sims[idx] > 0.08
            ][:3]

            if not top_matches:
                return {
                    "answer": f'I could not find any specific emails answering your query: *"{query}"*. Please check if the relevant email has been uploaded.',
                    "sources": [],
                }

            # Generate grounded response from top matches
            ans_lines = [
                f'Based on your emails, here is the information regarding **"{query}"**:\n'
            ]
            sources = []

            for email_item, score in top_matches:
                summary_snippet = (
                    email_item.summaries[0].short_summary
                    if email_item.summaries
                    else email_item.body[:250]
                )
                ans_lines.append(
                    f"### 📧 [{email_item.subject}](#email-{email_item.id})"
                )
                ans_lines.append(
                    f"- **From**: `{email_item.sender}` | **Category**: `{email_item.category}`"
                )
                ans_lines.append(f"- **Summary**: {summary_snippet}")

                # Check for specific extracted deadlines
                d_list = email_item.get_deadlines_list()
                if d_list:
                    ans_lines.append(
                        f"- **Deadlines**: {', '.join([d.get('formatted_date', d.get('raw_text', '')) for d in d_list])}"
                    )

                a_list = email_item.get_action_items_list()
                if a_list:
                    ans_lines.append(f"- **Required Action**: {a_list[0]}")

                ans_lines.append("")
                sources.append(
                    {
                        "id": email_item.id,
                        "subject": email_item.subject,
                        "sender": email_item.sender,
                    }
                )

            return {"answer": "\n".join(ans_lines), "sources": sources}

        except Exception as e:
            logger.error(f"Error in RAG answer engine: {e}")
            return {
                "answer": "An error occurred while analyzing your emails for this query.",
                "sources": [],
            }

    def _answer_deadlines_query(self, user_emails, user_tasks):
        sources = []
        deadlines_found = []

        if user_tasks:
            for t in user_tasks:
                if t.due_date and t.status != "Completed":
                    deadlines_found.append(
                        {
                            "title": t.title,
                            "date": t.due_date.strftime("%b %d, %Y %I:%M %p"),
                            "priority": t.priority,
                            "source": f"Task #{t.id}",
                        }
                    )

        for e in user_emails:
            d_list = e.get_deadlines_list()
            for d in d_list:
                deadlines_found.append(
                    {
                        "title": f"{e.subject} ({d.get('type', 'Deadline')})",
                        "date": d.get("formatted_date", d.get("raw_text", "")),
                        "priority": e.priority,
                        "source": e.subject,
                    }
                )
                sources.append({"id": e.id, "subject": e.subject, "sender": e.sender})

        if not deadlines_found:
            return {
                "answer": "You currently have no upcoming deadlines recorded in your emails or task list.",
                "sources": [],
            }

        ans = "Here are your upcoming deadlines and action milestones:\n\n"
        for item in deadlines_found[:6]:
            ans += f"- **{item['title']}**\n  🗓️ Due: **{item['date']}** | Priority: `{item['priority']}`\n"

        return {"answer": ans, "sources": sources[:4]}

    def _answer_tasks_query(self, user_tasks):
        if not user_tasks:
            return {"answer": "You have no active tasks at the moment.", "sources": []}
        pending = [
            t for t in user_tasks if t.status in ["Pending", "In Progress", "Overdue"]
        ]
        if not pending:
            return {
                "answer": "🎉 Great job! You have no pending tasks. All tasks are completed.",
                "sources": [],
            }
        ans = f"You have **{len(pending)} pending task(s)**:\n\n"
        for t in pending[:6]:
            due_str = (
                t.due_date.strftime("%b %d, %Y") if t.due_date else "No deadline set"
            )
            status_emoji = (
                "🔴"
                if t.status == "Overdue"
                else ("🟡" if t.status == "In Progress" else "⚪")
            )
            ans += f"{status_emoji} **{t.title}** ({t.category})\n   Due: {due_str} | Priority: `{t.priority}` | Status: `{t.status}`\n"
        return {"answer": ans, "sources": []}

    # =========================================================================
    # 7. PLACEMENT ELIGIBILITY CHECKER
    # =========================================================================
    def parse_placement_requirements(self, text, subject=""):
        """Extracts eligibility requirements from placement emails."""
        clean = f"{subject}\n{text}"

        # Company name
        company_match = re.search(
            r"\b(?:Hiring|Campus Drive|Recruitment for|Drive at)\s+([A-Za-z0-9\s&]+?)(?:\s+-\s+|\s+is|\s+announced|\n|$)",
            clean,
            re.IGNORECASE,
        )
        company = (
            company_match.group(1).strip() if company_match else "Company Campus Drive"
        )

        # Minimum CGPA
        cgpa_match = re.search(
            r"(?:min(?:imum)?\s*cgpa|cgpa|cutoff|cut-off)\s*[:\-]?\s*(\d(?:\.\d{1,2})?)",
            clean,
            re.IGNORECASE,
        )
        min_cgpa = float(cgpa_match.group(1)) if cgpa_match else 7.0

        # Branches
        branches = []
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
        ]:
            if re.search(rf"\b{b}\b", clean, re.IGNORECASE):
                branches.append(b)
        eligible_branches = ", ".join(branches) if branches else "CSE, ISE, ECE, IT"

        # Max backlogs
        backlog_match = re.search(
            r"(?:no active backlogs|0 backlogs|zero backlogs|no standing arrears|backlogs\s*[:\-]?\s*(\d))",
            clean,
            re.IGNORECASE,
        )
        max_backlogs = 0
        if backlog_match and backlog_match.group(1):
            max_backlogs = int(backlog_match.group(1))

        # Graduation year
        year_match = re.search(
            r"\b(202[5-9])\s*(?:batch|passout|graduating|pass-out)",
            clean,
            re.IGNORECASE,
        )
        grad_year = year_match.group(1) if year_match else "2028"

        # Job Role
        role_match = re.search(
            r"(?:role|designation|profile)\s*[:\-]?\s*([A-Za-z\s/]+)",
            clean,
            re.IGNORECASE,
        )
        role = (
            role_match.group(1).strip() if role_match else "Software Engineer Trainee"
        )

        # Package / CTC
        ctc_match = re.search(
            r"(?:ctc|package|stipend)\s*[:\-]?\s*([A-Za-z0-9\s.,/\-]+(?:lpa|inr|per month|k))",
            clean,
            re.IGNORECASE,
        )
        ctc = ctc_match.group(1).strip() if ctc_match else None

        return {
            "company_name": company[:120],
            "job_role": role[:120],
            "min_cgpa": min_cgpa,
            "eligible_branches": eligible_branches,
            "max_backlogs": max_backlogs,
            "graduation_years": grad_year,
            "package_details": ctc,
        }

    def check_placement_eligibility(self, student_profile, requirement):
        """
        Compares student profile with company requirements.
        Returns: Eligible, Not Eligible, Needs Verification with clear explanations.
        """
        if not student_profile:
            return {
                "status": "Needs Verification",
                "reason": "Student profile is incomplete. Please update your CGPA, Branch, and Graduation year in your Profile.",
                "matched": {},
            }

        reasons = []
        is_eligible = True
        matched = {}

        # 1. CGPA check
        student_cgpa = student_profile.cgpa or 0.0
        req_cgpa = requirement.min_cgpa or 0.0
        if student_cgpa >= req_cgpa:
            matched["cgpa"] = {
                "pass": True,
                "msg": f"CGPA {student_cgpa} meets cutoff {req_cgpa}",
            }
        else:
            is_eligible = False
            matched["cgpa"] = {
                "pass": False,
                "msg": f"CGPA {student_cgpa} is below minimum requirement of {req_cgpa}",
            }
            reasons.append(f"CGPA {student_cgpa} is below required {req_cgpa}")

        # 2. Backlogs check
        student_backlogs = student_profile.backlogs or 0
        req_backlogs = requirement.max_backlogs or 0
        if student_backlogs <= req_backlogs:
            matched["backlogs"] = {
                "pass": True,
                "msg": f"{student_backlogs} active backlogs (Max allowed: {req_backlogs})",
            }
        else:
            is_eligible = False
            matched["backlogs"] = {
                "pass": False,
                "msg": f"Active backlogs ({student_backlogs}) exceed allowed maximum ({req_backlogs})",
            }
            reasons.append(
                f"{student_backlogs} backlogs exceeds limit of {req_backlogs}"
            )

        # 3. Branch check with abbreviation expansion
        BRANCH_ALIASES = {
            "CSE": ["COMPUTER SCIENCE", "CSE", "CS"],
            "ISE": ["INFORMATION SCIENCE", "ISE", "IS"],
            "IT": ["INFORMATION TECHNOLOGY", "IT"],
            "ECE": ["ELECTRONICS AND COMMUNICATION", "ECE", "ELECTRONICS"],
            "EEE": ["ELECTRICAL AND ELECTRONICS", "EEE", "ELECTRICAL"],
            "ME": ["MECHANICAL", "ME", "MECHANICAL ENGINEERING"],
            "CE": ["CIVIL", "CE", "CIVIL ENGINEERING"],
            "AI/DS": [
                "ARTIFICIAL INTELLIGENCE",
                "DATA SCIENCE",
                "AI",
                "DS",
                "AI/DS",
                "AIDS",
            ],
        }

        student_branch = (student_profile.branch or "").upper()
        req_branches = [
            b.strip().upper() for b in requirement.eligible_branches.split(",")
        ]

        branch_matches = False
        if "ALL" in req_branches:
            branch_matches = True
        else:
            for rb in req_branches:
                # Direct substring match
                if rb in student_branch or student_branch in rb:
                    branch_matches = True
                    break
                # Check alias match
                aliases = BRANCH_ALIASES.get(rb, [rb])
                if any(alias in student_branch for alias in aliases):
                    branch_matches = True
                    break

        if branch_matches:
            matched["branch"] = {
                "pass": True,
                "msg": f"Branch '{student_profile.branch}' is eligible",
            }
        else:
            is_eligible = False
            matched["branch"] = {
                "pass": False,
                "msg": f"Branch '{student_profile.branch}' not listed in eligible branches: {requirement.eligible_branches}",
            }
            reasons.append(
                f"Branch '{student_profile.branch}' is not in eligible branches ({requirement.eligible_branches})"
            )

        # 4. Graduation year check
        student_year = str(student_profile.graduation_year or "")
        req_years = str(requirement.graduation_years or "")
        if student_year and (student_year in req_years or req_years == ""):
            matched["grad_year"] = {
                "pass": True,
                "msg": f"Graduation year {student_year} matches batch {req_years}",
            }
        else:
            is_eligible = False
            matched["grad_year"] = {
                "pass": False,
                "msg": f"Graduation year {student_year} does not match eligible batch {req_years}",
            }
            reasons.append(f"Graduation year {student_year} does not match {req_years}")

        if is_eligible:
            return {
                "status": "Eligible",
                "reason": "You satisfy all company criteria (CGPA, Branch, Backlogs, and Batch)!",
                "matched": matched,
            }
        else:
            return {
                "status": "Not Eligible",
                "reason": "; ".join(reasons),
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
    def plan_study_schedule(self, tasks_list):
        """
        Generates daily & weekly recommended schedule slots.
        Prioritizes by deadline proximity and priority level.
        """
        if not tasks_list:
            return {"summary": "No tasks available to schedule.", "schedule": []}

        # Filter active tasks
        active = [t for t in tasks_list if t.status != "Completed"]
        if not active:
            return {
                "summary": "All tasks are completed! Enjoy your free time.",
                "schedule": [],
            }

        # Sort: Critical first, then by earliest due date
        def task_sort_key(t):
            prio_order = {"Critical": 0, "High": 1, "Medium": 2, "Low": 3}
            p_val = prio_order.get(t.priority, 2)
            d_val = t.due_date if t.due_date else datetime.max
            return (p_val, d_val)

        sorted_tasks = sorted(active, key=task_sort_key)

        # Slots: Morning (09:00 - 11:30), Afternoon (14:00 - 16:30), Evening (18:00 - 20:30)
        time_slots = [
            ("09:00 AM - 11:30 AM", "Morning Focus Session"),
            ("02:00 PM - 04:30 PM", "Afternoon Productive Slot"),
            ("06:30 PM - 08:30 PM", "Evening Review & Practice"),
        ]

        schedule = []
        today = datetime.utcnow().date()

        for idx, task in enumerate(sorted_tasks[:7]):
            day_offset = idx // 3
            slot_idx = idx % 3
            slot_time, slot_name = time_slots[slot_idx]
            plan_day = today + timedelta(days=day_offset)

            schedule.append(
                {
                    "day": plan_day.strftime("%A, %b %d"),
                    "time_slot": slot_time,
                    "session_name": slot_name,
                    "task_id": task.id,
                    "task_title": task.title,
                    "category": task.category,
                    "priority": task.priority,
                    "estimated_hours": task.estimated_hours or 2.0,
                    "due_date": task.due_date.strftime("%b %d")
                    if task.due_date
                    else "Flexible",
                    "recommendation_reason": f"Priority is {task.priority}. Deadline: {task.due_date.strftime('%b %d') if task.due_date else 'Flexible'}.",
                }
            )

        summary = f"Generated optimal study schedule across {len(schedule)} sessions covering your highest-priority deadlines."
        return {"summary": summary, "schedule": schedule}

    # =========================================================================
    # Helpers
    # =========================================================================
    def _clean_text(self, text):
        if not text:
            return ""
        # Remove repeated carriage returns and excess whitespace
        text = re.sub(r"\r\n|\r", "\n", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        text = re.sub(r"[ \t]{2,}", " ", text)
        return text.strip()


# Singleton engine instance
ai_engine = StudentAIEngine()
