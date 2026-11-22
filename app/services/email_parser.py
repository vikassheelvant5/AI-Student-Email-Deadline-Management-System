import csv
import email
import io
import re
from datetime import datetime
from email import policy

import dateparser


class EmailParser:
    """
    Parses emails from:
    - Manual text paste
    - .txt files
    - .eml files
    - .csv bulk records
    """

    ALLOWED_EXTENSIONS = {"txt", "eml", "csv"}

    @classmethod
    def allowed_file(cls, filename):
        return (
            "." in filename
            and filename.rsplit(".", 1)[1].lower() in cls.ALLOWED_EXTENSIONS
        )

    @classmethod
    def parse_pasted_text(
        cls, text, default_subject=None, default_sender="unknown@institution.edu"
    ):
        """Parses manually pasted text into structured email fields."""
        lines = text.strip().split("\n")
        subject = default_subject
        sender = default_sender
        body_lines = []

        in_header = True
        for line in lines:
            if in_header:
                sub_match = re.match(
                    r"^(?:subject|re|fw):\s*(.*)$", line, re.IGNORECASE
                )
                from_match = re.match(r"^(?:from|sender):\s*(.*)$", line, re.IGNORECASE)

                if sub_match and not subject:
                    subject = sub_match.group(1).strip()
                    continue
                elif from_match:
                    sender = from_match.group(1).strip()
                    continue
                elif line.strip() == "":
                    in_header = False
                    continue
            body_lines.append(line)

        body = "\n".join(body_lines).strip()
        if not body:
            body = text.strip()

        if not subject:
            # First line as subject if short
            first_line = lines[0].strip() if lines else "Student Notification"
            subject = (
                first_line[:80] if len(first_line) < 100 else "Student Notification"
            )

        return [
            {
                "subject": subject,
                "sender": sender,
                "body": body,
                "received_date": datetime.utcnow(),
            }
        ]

    @classmethod
    def parse_txt_file(cls, file_content_str, filename="email.txt"):
        """Parses a .txt email file."""
        return cls.parse_pasted_text(
            file_content_str, default_subject=filename.rsplit(".", 1)[0]
        )

    @classmethod
    def parse_eml_file(cls, file_bytes):
        """Parses an RFC 822 .eml file."""
        msg = email.message_from_bytes(file_bytes, policy=policy.default)

        subject = msg.get("Subject", "No Subject")
        sender = msg.get("From", "unknown@campus.edu")

        # Parse date
        date_header = msg.get("Date")
        received_date = datetime.utcnow()
        if date_header:
            parsed = dateparser.parse(date_header)
            if parsed:
                received_date = parsed

        # Extract plain text body
        body = ""
        if msg.is_multipart():
            for part in msg.walk():
                content_type = part.get_content_type()
                content_disposition = str(part.get_content_disposition())
                if (
                    content_type == "text/plain"
                    and "attachment" not in content_disposition
                ):
                    try:
                        body += part.get_payload(decode=True).decode(
                            part.get_content_charset() or "utf-8", errors="replace"
                        )
                    except Exception:
                        pass
            if not body:  # fallback to html if no plain text
                for part in msg.walk():
                    if part.get_content_type() == "text/html":
                        try:
                            html = part.get_payload(decode=True).decode(
                                part.get_content_charset() or "utf-8", errors="replace"
                            )
                            body = re.sub(r"<[^>]+>", " ", html)
                        except Exception:
                            pass
        else:
            try:
                body = msg.get_payload(decode=True).decode(
                    msg.get_content_charset() or "utf-8", errors="replace"
                )
            except Exception:
                body = str(msg.get_payload())

        return [
            {
                "subject": subject.strip(),
                "sender": sender.strip(),
                "body": body.strip() or "No content found in email.",
                "received_date": received_date,
            }
        ]

    @classmethod
    def parse_csv_file(cls, csv_text):
        """Parses CSV with columns like subject, sender, body, date."""
        reader = csv.DictReader(io.StringIO(csv_text))
        emails = []

        for row in reader:
            # Map case-insensitively
            row_lower = {k.strip().lower(): v.strip() for k, v in row.items() if k}

            subject = (
                row_lower.get("subject") or row_lower.get("title") or "CSV Notification"
            )
            sender = (
                row_lower.get("sender") or row_lower.get("from") or "admin@college.edu"
            )
            body = (
                row_lower.get("body")
                or row_lower.get("content")
                or row_lower.get("message")
                or ""
            )
            date_str = row_lower.get("date") or row_lower.get("received_date") or None

            rec_date = datetime.utcnow()
            if date_str:
                p = dateparser.parse(date_str)
                if p:
                    rec_date = p

            if body or subject:
                emails.append(
                    {
                        "subject": subject,
                        "sender": sender,
                        "body": body or subject,
                        "received_date": rec_date,
                    }
                )

        return emails

    @classmethod
    def fetch_from_gmail(cls, gmail_address, app_password, limit=10):
        """
        Connects to Gmail via IMAP over SSL using a Google App Password
        and fetches the latest emails from INBOX.
        """
        import imaplib

        cleaned_user = gmail_address.strip()
        cleaned_pass = app_password.strip().replace(" ", "")

        try:
            mail = imaplib.IMAP4_SSL("imap.gmail.com", 993)
            mail.login(cleaned_user, cleaned_pass)
        except Exception as err:
            raise ValueError(
                f"Could not connect to Gmail: {err}. Ensure 2-Step Verification "
                "is enabled on your Google account and you use a 16-character App Password."
            ) from err

        fetched_emails = []
        try:
            status, _ = mail.select("INBOX", readonly=True)
            if status != "OK":
                raise ValueError("Could not open Gmail INBOX.")

            status, search_data = mail.search(None, "ALL")
            if status != "OK" or not search_data or not search_data[0]:
                return []

            msg_ids = search_data[0].split()
            count = min(limit, len(msg_ids))
            target_ids = msg_ids[-count:]
            target_ids.reverse()

            for m_id in target_ids:
                res, data = mail.fetch(m_id, "(RFC822)")
                if res != "OK":
                    continue
                for part in data:
                    if isinstance(part, tuple) and len(part) > 1:
                        parsed = cls.parse_eml_file(part[1])
                        if parsed:
                            fetched_emails.extend(parsed)
        finally:
            try:
                mail.close()
            except Exception:
                pass
            try:
                mail.logout()
            except Exception:
                pass

        return fetched_emails
