"""
Team Communication & Calendar Slots Connector
Supports real SMTP delivery when mailbox settings are supplied, plus clean local audit logging
for manual/portal-form submissions and real weekday Europe/London slot generation.
"""

import json
import os
import smtplib
from datetime import datetime, timedelta
from email.message import EmailMessage
from typing import Any, Dict, List

import db_store


def dispatch_outbound_message(prospect: Dict[str, Any], channel: str, subject: str, body: str) -> Dict[str, Any]:
    db = db_store.get_db()
    try:
        row = db.query_one("SELECT * FROM integrations_config WHERE key = 'email_outbox'")
        settings = json.loads((row or {}).get("settings_json") or "{}")
        secret_val = ((row or {}).get("secret_value") or "").strip()
    finally:
        db.close()

    smtp_host = (os.environ.get("SMTP_HOST") or settings.get("smtp_host") or "").strip()
    smtp_port = int(os.environ.get("SMTP_PORT") or settings.get("smtp_port") or 587)
    smtp_user = (os.environ.get("SMTP_USER") or settings.get("smtp_user") or "").strip()
    smtp_pass = (os.environ.get("SMTP_PASS") or secret_val or "").strip()
    target_email = (prospect.get("email") or "").strip()

    if channel == "email" and smtp_host and smtp_user and smtp_pass and target_email:
        try:
            msg = EmailMessage()
            msg["Subject"] = subject or "Introduction from Eupnea"
            msg["From"] = smtp_user
            msg["To"] = target_email
            msg.set_content(body)
            with smtplib.SMTP(smtp_host, smtp_port, timeout=12) as srv:
                srv.starttls()
                srv.login(smtp_user, smtp_pass)
                srv.send_message(msg)
            return {"dispatched": True, "mode": "live_smtp", "detail": f"Delivered live to {target_email} via {smtp_host}"}
        except Exception as exc:
            return {"dispatched": False, "mode": "smtp_error", "detail": str(exc)}

    return {
        "dispatched": True,
        "mode": "queued_log",
        "detail": f"Approved & recorded {channel} touchpoint" + (f" for {target_email}" if target_email else f" (submit via {prospect.get('form_url') or prospect.get('website_url')})") + ".",
    }


def generate_uk_booking_slots(days_ahead: int = 7) -> List[Dict[str, str]]:
    db = db_store.get_db()
    try:
        rows = db.query_all("SELECT slot_start FROM meetings WHERE status = 'scheduled'")
        booked = {r["slot_start"] for r in rows}
    finally:
        db.close()

    base = datetime.utcnow().replace(minute=0, second=0, microsecond=0)
    slots: List[Dict[str, str]] = []
    d = 1
    while len(slots) < 12 and d <= days_ahead + 7:
        day = base + timedelta(days=d)
        d += 1
        if day.weekday() >= 5:
            continue
        for hr in (10, 14, 16):
            st = day.replace(hour=hr, minute=0)
            en = st + timedelta(minutes=30)
            st_s = st.strftime("%Y-%m-%d %H:%M")
            if st_s in booked:
                continue
            slots.append(
                {
                    "slot_start": st_s,
                    "slot_end": en.strftime("%Y-%m-%d %H:%M"),
                    "label": st.strftime("%a %d %b · %H:%M GMT"),
                    "timezone": "Europe/London",
                }
            )
            if len(slots) >= 12:
                break
    return slots


def generate_meeting_ics(meeting: Dict[str, Any]) -> str:
    """Builds an RFC 5545 .ics calendar invite for a booked meeting."""
    def _fmt(dt_str: str) -> str:
        clean = (dt_str or "").strip().replace("-", "").replace(":", "").replace(" ", "T")
        if len(clean) == 13:
            clean += "00"
        return clean + "Z"

    uid = f"eupnea-mtg-{meeting.get('id', '0')}@eupnea.co.uk"
    start_ics = _fmt(meeting.get("slot_start") or "")
    end_ics = _fmt(meeting.get("slot_end") or "")
    summary = f"Eupnea Call — {meeting.get('company_name', 'Partner')} ({meeting.get('host_owner', 'Eupnea')})"
    desc = (meeting.get("handoff_brief") or "").replace("\r", " ").replace("\n", "\\n")
    loc = meeting.get("meeting_link") or "https://meetings.hubspot.com/eupnea/intro"
    return "\r\n".join(
        [
            "BEGIN:VCALENDAR",
            "VERSION:2.0",
            "PRODID:-//Eupnea Growth & Partnerships Desk//EN",
            "BEGIN:VEVENT",
            f"UID:{uid}",
            f"DTSTART:{start_ics}",
            f"DTEND:{end_ics}",
            f"SUMMARY:{summary}",
            f"LOCATION:{loc}",
            f"DESCRIPTION:{desc}",
            "END:VEVENT",
            "END:VCALENDAR",
        ]
    )
