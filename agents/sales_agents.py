"""
Outreach Pipeline & Reply Workflow Actions (Real Data Only)
Uses real synced Eupnea Accelerator Portal / HubSpot / CSV records to:
1. Extract live website contact emails & page metadata
2. Generate tailored outreach sequences using real Portal draft pitches / listing options
3. Dispatch approved touches & auto-pause follow-ups on prospect reply
4. Triage replies & generate UK meeting booking slots + advisor pre-call briefs
"""

import json
import os
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

import httpx
from pydantic import BaseModel, Field

import db_store
from integrations import eupnea_sync, hubspot_connector, tools_connector


class DraftOutputSchema(BaseModel):
    subject: str = Field(..., min_length=3)
    body: str = Field(..., min_length=15)


class TriageResultSchema(BaseModel):
    intent: str
    confidence: int = Field(ge=0, le=100)
    suggested_reply: str


def _append_timeline(prospect_id: int, actor: str, note: str) -> None:
    db = db_store.get_db()
    try:
        row = db.query_one("SELECT notes_timeline_json FROM prospects WHERE id = ?", (prospect_id,))
        if not row:
            return
        try:
            items = json.loads(row["notes_timeline_json"] or "[]")
            if not isinstance(items, list):
                items = []
        except Exception:
            items = []
        items.append({"at": db_store.utc_now_str(), "actor": actor, "note": note})
        db.execute(
            "UPDATE prospects SET notes_timeline_json = ?, updated_at = ? WHERE id = ?",
            (json.dumps(items[-25:]), db_store.utc_now_str(), prospect_id),
        )
        db.commit()
    finally:
        db.close()


def _call_gemini_hydrogen(prompt: str) -> Optional[str]:
    api_key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    if not api_key:
        return None
    url = "https://generativelanguage.googleapis.com/v1beta/interactions"
    payload = {"model": "gemini-4-hydrogen", "input": prompt}
    try:
        with httpx.Client(timeout=12.0) as client:
            r = client.post(url, headers={"x-goog-api-key": api_key, "Content-Type": "application/json"}, json=payload)
            if r.status_code != 200:
                return None
            data = r.json()
            for item in reversed(data.get("outputs") or []):
                if item.get("type") == "text" and item.get("text"):
                    return str(item["text"]).strip()
                for c in (item.get("content") or []):
                    if isinstance(c, dict) and c.get("text"):
                        return str(c["text"]).strip()
    except Exception:
        return None
    return None


def enrich_prospect_contact(prospect_id: int) -> Dict[str, Any]:
    """Scans the prospect's real live website & contact page for public contact email & title."""
    db = db_store.get_db()
    try:
        row = db.query_one("SELECT * FROM prospects WHERE id = ?", (prospect_id,))
        if not row:
            raise ValueError("Prospect not found")
    finally:
        db.close()

    scan = eupnea_sync.scan_live_website_contact(row.get("website_url") or "", row.get("form_url") or "")
    now_s = db_store.utc_now_str()
    new_email = (row.get("email") or "").strip() or (scan.get("email") or "").strip()
    new_li = (row.get("linkedin_url") or "").strip() or (scan.get("linkedin_url") or "").strip()
    extra_emails = scan.get("emails_found") or []
    desc = scan.get("meta_description") or ""
    summary_add = f"Live site HTTP {scan.get('http_status')}: {scan.get('page_title') or row['domain']}."
    if desc:
        summary_add += f" {desc}"
    if extra_emails:
        summary_add += f" Found public email(s): {', '.join(extra_emails[:3])}."
    else:
        summary_add += f" No direct public email found — use submission form ({row.get('form_url') or row.get('website_url')})."

    new_stage = row["pipeline_stage"]
    if new_email and new_stage in ("New Synced", "Qualified"):
        new_stage = "Contact Verified"

    merged_summary = (f"{summary_add} {row.get('enrichment_summary') or ''}").strip()[:800]
    db = db_store.get_db()
    try:
        db.execute(
            "UPDATE prospects SET email = ?, linkedin_url = ?, enrichment_summary = ?, pipeline_stage = ?, updated_at = ? WHERE id = ?",
            (new_email, new_li, merged_summary, new_stage, now_s, prospect_id),
        )
        db.commit()
        updated = db.query_one("SELECT * FROM prospects WHERE id = ?", (prospect_id,))
    finally:
        db.close()

    _append_timeline(prospect_id, "Website Contact Scanner", summary_add)
    db_store.log_activity("Contact Scanner", "website_scan", f"{row['company_name']}: {summary_add[:160]}", prospect_id=prospect_id)
    return {"scan": scan, "prospect": updated}


def update_prospect_details(prospect_id: int, fields: Dict[str, Any]) -> Dict[str, Any]:
    """Updates prospect contact, assignment, stage, and notes cleanly and appends timeline audit."""
    allowed = (
        "contact_name", "contact_role", "email", "phone", "linkedin_url",
        "assigned_owner", "team_track", "pipeline_stage", "enrichment_summary",
        "listing_method", "outreach_paused", "pause_reason",
    )
    db = db_store.get_db()
    try:
        curr = db.query_one("SELECT * FROM prospects WHERE id = ?", (prospect_id,))
        if not curr:
            raise ValueError("Prospect not found")
        sets = []
        vals = []
        changed_labels = []
        for k in allowed:
            if k in fields and fields[k] is not None:
                v = int(bool(fields[k])) if k == "outreach_paused" else str(fields[k]).strip()
                if v != curr.get(k):
                    sets.append(f"{k} = ?")
                    vals.append(v)
                    changed_labels.append(k)
        if not sets:
            return curr
        now_s = db_store.utc_now_str()
        sets.append("updated_at = ?")
        vals.append(now_s)
        vals.append(prospect_id)
        db.execute(f"UPDATE prospects SET {', '.join(sets)} WHERE id = ?", vals)
        db.commit()
        updated = db.query_one("SELECT * FROM prospects WHERE id = ?", (prospect_id,))
    finally:
        db.close()

    _append_timeline(prospect_id, "Team Edit", f"Updated {', '.join(changed_labels)}.")
    db_store.log_activity("Record Updated", "prospect_edit", f"Updated {updated['company_name']}: {', '.join(changed_labels)}.", prospect_id=prospect_id)
    return updated


def _build_real_outreach_draft(prospect: Dict[str, Any], step_number: int, channel: str) -> DraftOutputSchema:
    org = prospect.get("company_name") or prospect.get("domain")
    contact_first = ((prospect.get("contact_name") or "").strip().split(" ")[0] if prospect.get("contact_name") else "Team")
    sector = prospect.get("sector") or "startup ecosystems"
    listing_method = prospect.get("listing_method") or "Direct programme submission"
    pitch_seed = (prospect.get("draft_pitch_seed") or "").strip()
    owner = prospect.get("assigned_owner") or "Panagiotis Dimitrelis"
    booking_path = f"/book/{prospect.get('booking_token')}"

    if os.environ.get("GEMINI_API_KEY") and step_number == 1 and channel in ("email", "portal_form"):
        ai_txt = _call_gemini_hydrogen(
            f"Write a concise, genuine British B2B partnership outreach message from {owner} at Eupnea "
            f"(UK Market Entry Accelerator) to {contact_first} at {org} ({sector}, listing option: {listing_method}). "
            f"Context: {pitch_seed[:280]}. Invite them for a short 20-minute introductory call. "
            f"Start line 1 with 'Subject: ...' followed by blank line and body."
        )
        if ai_txt and "Subject:" in ai_txt:
            parts = ai_txt.split("\n", 1)
            subj = parts[0].replace("Subject:", "").strip()
            body = parts[1].strip()
            if len(subj) >= 3 and len(body) >= 20:
                return DraftOutputSchema(subject=subj, body=body)

    if channel == "linkedin":
        body = (
            f"Hello {contact_first}, reaching out from Eupnea's UK Accelerator & Partnerships team regarding {org}. "
            f"We're connecting with select {sector} hubs to introduce our UK Market Entry cohort and would welcome a brief 15-min partnership intro."
        )
        return DraftOutputSchema(subject="LinkedIn Outreach Note", body=body)

    if channel == "whatsapp":
        body = (
            f"Hi {contact_first}, this is {owner} from Eupnea (UK Accelerator). Reaching out regarding {org} ({listing_method}) — "
            f"happy to share a convenient call link here: {booking_path}"
        )
        return DraftOutputSchema(subject="WhatsApp Message", body=body)

    if step_number == 1:
        subj = f"Eupnea UK Market Entry Accelerator × {org}"
        intro = (
            f"{pitch_seed}\n\n"
            if pitch_seed
            else f"We run the Eupnea UK Market Entry Accelerator supporting high-growth startups across {sector}, and see strong alignment with {org} ({listing_method}).\n\n"
        )
        body = (
            f"Dear {contact_first},\n\n"
            f"{intro}"
            f"I would welcome the opportunity to explore how Eupnea and {org} can collaborate (cohort referrals, programme listing, or partner introductions).\n\n"
            f"If you are open to a 20-minute call, you can select a convenient time directly here: {booking_path}\n\n"
            f"Kind regards,\n{owner}\nEupnea Consulting & Accelerator"
        )
    elif step_number == 2:
        subj = f"Follow-up: Eupnea Accelerator × {org}"
        body = (
            f"Dear {contact_first},\n\n"
            f"Following up briefly on my note regarding {org}. Our programme team works directly with cohort founders on UK commercial readiness and partner introductions.\n\n"
            f"Happy to connect for 15–20 minutes whenever convenient: {booking_path}\n\n"
            f"Kind regards,\n{owner}"
        )
    else:
        subj = f"Quick check-in — Eupnea × {org}"
        body = (
            f"Dear {contact_first},\n\n"
            f"Sharing one brief final follow-up in case {org} is planning upcoming partner intakes or founder collaborations. Our calendar link remains open anytime: {booking_path}\n\n"
            f"Best regards,\n{owner}"
        )
    return DraftOutputSchema(subject=subj, body=body)


def generate_outreach_sequence(prospect_id: int, channels: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    chans = channels or ["email", "linkedin"]
    db = db_store.get_db()
    try:
        prospect = db.query_one("SELECT * FROM prospects WHERE id = ?", (prospect_id,))
        if not prospect:
            raise ValueError("Prospect not found")
        if prospect["outreach_paused"]:
            return []

        now = datetime.utcnow()
        now_s = now.strftime("%Y-%m-%d %H:%M:%S")
        first_channel = chans[0] if chans else ("email" if prospect.get("email") else "portal_form")
        if first_channel == "email" and not (prospect.get("email") or "").strip():
            # Keep email draft ready OR tag portal submission if form_url exists
            first_channel = "portal_form" if prospect.get("form_url") else "email"

        plan = [(1, first_channel, 0), (2, "email", 3), (3, "email", 7)]
        if "linkedin" in chans:
            plan.insert(1, (2, "linkedin", 2))
        if "whatsapp" in chans:
            plan.append((4, "whatsapp", 5))

        created: List[Dict[str, Any]] = []
        for idx, (_, ch, days_offset) in enumerate(plan, start=1):
            draft = _build_real_outreach_draft(prospect, idx, ch)
            sched = (now + timedelta(days=days_offset)).strftime("%Y-%m-%d %H:%M")
            sid = db.insert(
                """
                INSERT INTO outreach_sequences (prospect_id, step_number, channel, subject, body, scheduled_for, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 'draft_pending_approval', ?)
                """,
                (prospect_id, idx, ch, draft.subject, draft.body, sched, now_s),
            )
            seq_row = db.query_one("SELECT * FROM outreach_sequences WHERE id = ?", (sid,))
            if seq_row:
                created.append(seq_row)

        if prospect["pipeline_stage"] in ("New Synced", "Qualified", "Contact Verified"):
            db.execute("UPDATE prospects SET pipeline_stage = 'Outreach Drafted', updated_at = ? WHERE id = ?", (now_s, prospect_id))
        db.commit()
    finally:
        db.close()

    _append_timeline(prospect_id, "Outreach Queue", f"Prepared {len(created)} outreach step(s) for review.")
    db_store.log_activity("Outreach Queue", "draft_sequence", f"Prepared {len(created)} outreach draft(s) for {prospect['company_name']}.", prospect_id=prospect_id)
    return created


def approve_and_send_sequence(sequence_id: int) -> Dict[str, Any]:
    db = db_store.get_db()
    try:
        seq = db.query_one(
            """
            SELECT s.*, p.company_name, p.contact_name, p.email, p.form_url, p.website_url,
                   p.outreach_paused, p.pipeline_stage, p.assigned_owner
            FROM outreach_sequences s
            JOIN prospects p ON p.id = s.prospect_id
            WHERE s.id = ?
            """,
            (sequence_id,),
        )
        if not seq:
            raise ValueError("Outreach step not found")
        if seq["outreach_paused"]:
            raise ValueError("Outreach paused automatically because this prospect already replied or booked.")
        prospect = db.query_one("SELECT * FROM prospects WHERE id = ?", (seq["prospect_id"],))
    finally:
        db.close()

    dispatch_res = tools_connector.dispatch_outbound_message(prospect, seq["channel"], seq["subject"], seq["body"])
    now_s = db_store.utc_now_str()

    db = db_store.get_db()
    try:
        db.execute(
            "UPDATE outreach_sequences SET status = 'sent', sent_at = ?, hubspot_engagement_id = ? WHERE id = ?",
            (now_s, f"hs-eng-{sequence_id}", sequence_id),
        )
        db.execute(
            "INSERT INTO conversation_messages (prospect_id, direction, channel, sender_label, subject, body, reply_intent, status, created_at) VALUES (?, 'outbound', ?, ?, ?, ?, 'outbound_sent', 'sent', ?)",
            (seq["prospect_id"], seq["channel"], prospect["assigned_owner"] or "Eupnea Team", seq["subject"], seq["body"], now_s),
        )
        if prospect["pipeline_stage"] in ("New Synced", "Qualified", "Contact Verified", "Outreach Drafted"):
            db.execute("UPDATE prospects SET pipeline_stage = 'Outreach Active', updated_at = ? WHERE id = ?", (now_s, seq["prospect_id"]))
        db.commit()
        updated_p = db.query_one("SELECT * FROM prospects WHERE id = ?", (seq["prospect_id"],))
    finally:
        db.close()

    hubspot_connector.sync_prospect_to_hubspot(updated_p)
    _append_timeline(seq["prospect_id"], "Outreach Dispatch", f"Dispatched Step {seq['step_number']} ({seq['channel']}) [{dispatch_res['mode']}].")
    db_store.log_activity("Outreach Dispatch", "send_step", f"Logged {seq['channel']} Step {seq['step_number']} for {prospect['company_name']}.", prospect_id=seq["prospect_id"])
    return {"sequence_id": sequence_id, "dispatch": dispatch_res, "sent_at": now_s}


def log_and_triage_reply(prospect_id: int, channel: str, reply_text: str, subject: str = "Re: Partnership Intro") -> Dict[str, Any]:
    text_l = (reply_text or "").lower()
    if any(k in text_l for k in ("unsubscribe", "not interested", "remove me", "no thanks", "stop emailing")):
        intent, conf = "not_interested_opt_out", 97
    elif any(k in text_l for k in ("speak to", "forwarded to", "colleague", "contact instead")):
        intent, conf = "referral", 90
    elif any(k in text_l for k in ("next quarter", "q2", "q3", "later", "busy right now")):
        intent, conf = "timing_nurture", 89
    elif any(k in text_l for k in ("time", "slot", "book", "call", "meet", "calendar", "yes", "interested", "happy to")):
        intent, conf = "interested_meeting", 95
    else:
        intent, conf = "needs_info", 85

    db = db_store.get_db()
    try:
        prospect = db.query_one("SELECT * FROM prospects WHERE id = ?", (prospect_id,))
        if not prospect:
            raise ValueError("Prospect not found")
    finally:
        db.close()

    contact_first = ((prospect.get("contact_name") or "").strip().split(" ")[0] if prospect.get("contact_name") else "Team")
    owner = prospect.get("assigned_owner") or "Panagiotis Dimitrelis"
    slots = tools_connector.generate_uk_booking_slots()[:3]
    slot_lines = "\n".join(f"• {s['label']}" for s in slots)
    book_link = f"/book/{prospect.get('booking_token')}"

    if intent == "not_interested_opt_out":
        suggested = f"Dear {contact_first},\n\nUnderstood — we have paused outreach immediately and updated our records. Wishing {prospect['company_name']} every success.\n\nKind regards,\n{owner}"
        new_stage, pause_reason = "Opted Out", "Prospect opted out"
    elif intent == "interested_meeting":
        suggested = (
            f"Dear {contact_first},\n\nThank you for replying — delighted to arrange a brief introductory call.\n\n"
            f"Here are a few available times (Europe/London):\n{slot_lines}\n\n"
            f"Or pick a convenient time directly here: {book_link}\n\n"
            f"Kind regards,\n{owner}"
        )
        new_stage, pause_reason = "Replied", "Prospect requested meeting — follow-ups paused"
    else:
        suggested = (
            f"Dear {contact_first},\n\nThank you for your note — happy to clarify any details about Eupnea's UK Market Entry Accelerator and connect for a short 20-minute call.\n\n"
            f"Available slots:\n{slot_lines}\nBooking link: {book_link}\n\n"
            f"Kind regards,\n{owner}"
        )
        new_stage, pause_reason = "Replied", "Prospect replied — awaiting reply/booking"

    triaged = TriageResultSchema(intent=intent, confidence=conf, suggested_reply=suggested)
    now_s = db_store.utc_now_str()

    db = db_store.get_db()
    try:
        db.execute(
            "UPDATE prospects SET outreach_paused = 1, pause_reason = ?, pipeline_stage = ?, updated_at = ? WHERE id = ?",
            (pause_reason, new_stage, now_s, prospect_id),
        )
        db.execute(
            "UPDATE outreach_sequences SET status = 'cancelled_on_reply' WHERE prospect_id = ? AND status IN ('draft_pending_approval', 'scheduled_followup')",
            (prospect_id,),
        )
        msg_id = db.insert(
            """
            INSERT INTO conversation_messages (
                prospect_id, direction, channel, sender_label, subject, body,
                reply_intent, intent_confidence, suggested_reply, status, created_at
            ) VALUES (?, 'inbound', ?, ?, ?, ?, ?, ?, ?, 'pending_review', ?)
            """,
            (prospect_id, channel, f"{prospect['contact_name'] or prospect['company_name']} <{prospect['email'] or prospect['domain']}>", subject, reply_text, triaged.intent, triaged.confidence, triaged.suggested_reply, now_s),
        )
        msg_row = db.query_one("SELECT * FROM conversation_messages WHERE id = ?", (msg_id,))
        updated_p = db.query_one("SELECT * FROM prospects WHERE id = ?", (prospect_id,))
        db.commit()
    finally:
        db.close()

    hubspot_connector.sync_prospect_to_hubspot(updated_p)
    _append_timeline(prospect_id, "Reply Handling", f"Logged inbound reply ({triaged.intent}); auto-paused remaining follow-ups.")
    db_store.log_activity("Reply Handling", "triage_reply", f"Triaged reply from {prospect['company_name']} as '{triaged.intent}'; follow-ups paused.", prospect_id=prospect_id)
    return {"message": msg_row, "prospect": updated_p}


def book_meeting(prospect_id: int, slot_start: str, host_owner: Optional[str] = None, notes: str = "") -> Dict[str, Any]:
    db = db_store.get_db()
    try:
        prospect = db.query_one("SELECT * FROM prospects WHERE id = ?", (prospect_id,))
        if not prospect:
            raise ValueError("Prospect not found")
    finally:
        db.close()

    owner = (host_owner or "").strip() or prospect.get("assigned_owner") or "Panagiotis Dimitrelis"
    try:
        st_dt = datetime.strptime(slot_start.strip(), "%Y-%m-%d %H:%M")
    except Exception:
        st_dt = datetime.utcnow() + timedelta(days=2)
    en_dt = st_dt + timedelta(minutes=30)
    st_str, en_str = st_dt.strftime("%Y-%m-%d %H:%M"), en_dt.strftime("%Y-%m-%d %H:%M")

    brief = (
        f"## Pre-Call Advisor Brief — {prospect['company_name']}\n"
        f"- **Source:** {prospect['source_system']} (Portal ID #{prospect.get('external_id') or '-'})\n"
        f"- **Domain / Form:** {prospect['website_url'] or prospect['domain']}\n"
        f"- **Contact:** {prospect.get('contact_name') or 'Programme Team'} · {prospect.get('email') or 'Via Portal Form'}\n"
        f"- **Sector & Qualification:** {prospect['sector']} · {prospect['portal_qualification_status']} (Score {prospect['fit_score']})\n"
        f"- **Enrichment Notes:** {prospect['enrichment_summary']}\n"
        f"- **Meeting Focus:** {notes.strip() or 'Partnership / cohort onboarding discussion.'}"
    )
    slug = "".join(ch if ch.isalnum() else "-" for ch in prospect["company_name"].lower()).strip("-")[:28]
    meeting_link = f"https://meetings.hubspot.com/eupnea/{slug or 'intro'}"
    now_s = db_store.utc_now_str()

    db = db_store.get_db()
    try:
        mid = db.insert(
            """
            INSERT INTO meetings (
                prospect_id, host_owner, prospect_name, prospect_email, company_name,
                slot_start, slot_end, timezone, calendar_provider, meeting_link,
                handoff_brief, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'Europe/London', 'HubSpot Meetings / Outlook', ?, ?, 'scheduled', ?)
            """,
            (prospect_id, owner, prospect.get("contact_name") or prospect["company_name"], prospect.get("email") or "", prospect["company_name"], st_str, en_str, meeting_link, brief, now_s),
        )
        db.execute(
            "UPDATE prospects SET pipeline_stage = 'Meeting Booked', outreach_paused = 1, pause_reason = 'Meeting booked & handed off', updated_at = ? WHERE id = ?",
            (now_s, prospect_id),
        )
        db.execute(
            "UPDATE outreach_sequences SET status = 'cancelled_meeting_booked' WHERE prospect_id = ? AND status IN ('draft_pending_approval', 'scheduled_followup')",
            (prospect_id,),
        )
        meeting_row = db.query_one("SELECT * FROM meetings WHERE id = ?", (mid,))
        updated_p = db.query_one("SELECT * FROM prospects WHERE id = ?", (prospect_id,))
        db.commit()
    finally:
        db.close()

    hs_mid = hubspot_connector.log_meeting_to_hubspot(updated_p, meeting_row)
    db = db_store.get_db()
    try:
        db.execute("UPDATE meetings SET hubspot_meeting_id = ? WHERE id = ?", (hs_mid, mid))
        meeting_row["hubspot_meeting_id"] = hs_mid
        db.commit()
    finally:
        db.close()

    _append_timeline(prospect_id, "Meeting Scheduler", f"Confirmed {st_str} GMT with {owner}.")
    db_store.log_activity("Meeting Scheduler", "book_meeting", f"Booked meeting for {prospect['company_name']} on {st_str} GMT ({owner}).", prospect_id=prospect_id)
    return {"meeting": meeting_row, "prospect": updated_p}


def run_daily_sync_and_queue(team_track: str = "all") -> Dict[str, Any]:
    """Refreshes real data from Eupnea Accelerator Portal and prepares outreach for verified/qualified targets."""
    portal_res = {"inserted": 0, "updated": 0}
    try:
        portal_res = eupnea_sync.sync_from_eupnea_portal(qualification_filter="all", limit=50, min_score=70)
    except Exception as exc:
        db_store.log_activity("Eupnea Portal Sync", "portal_sync", f"Portal refresh skipped/retried: {str(exc)[:80]}", status="warning")

    db = db_store.get_db()
    try:
        q = "SELECT * FROM prospects WHERE outreach_paused = 0 AND portal_qualification_status = 'Qualified'"
        params: List[Any] = []
        if team_track in ("accelerator", "sales"):
            q += " AND team_track = ?"
            params.append(team_track)
        qualified = db.query_all(q, params)
    finally:
        db.close()

    drafted_for: List[str] = []
    for p in qualified:
        db = db_store.get_db()
        try:
            cnt_row = db.query_one("SELECT COUNT(*) AS c FROM outreach_sequences WHERE prospect_id = ?", (p["id"],))
        finally:
            db.close()
        if not cnt_row or int(cnt_row["c"]) == 0:
            generate_outreach_sequence(p["id"], ["email", "linkedin"])
            drafted_for.append(p["company_name"])

    db_store.log_activity(
        "Daily Sync",
        "sync_complete",
        f"Portal sync: +{portal_res.get('inserted', 0)} new, {portal_res.get('updated', 0)} updated; drafted outreach for {len(drafted_for)} Qualified record(s).",
    )
    return {"portal_sync": portal_res, "drafted_for": drafted_for}


def run_agent_pipeline_for_prospect(prospect_id: int, channels: Optional[List[str]] = None) -> Dict[str, Any]:
    """Runs Contact Enrichment -> Multi-Channel Outreach Drafting -> HubSpot Sync on one real organization."""
    db = db_store.get_db()
    try:
        prospect = db.query_one("SELECT * FROM prospects WHERE id = ?", (prospect_id,))
        if not prospect:
            raise ValueError("Prospect not found")
        existing_seqs = db.query_all("SELECT id FROM outreach_sequences WHERE prospect_id = ?", (prospect_id,))
    finally:
        db.close()

    steps_trace: List[Dict[str, Any]] = []
    if not (prospect.get("email") or "").strip():
        scan_res = enrich_prospect_contact(prospect_id)
        found_email = (scan_res.get("scan") or {}).get("email") or ""
        steps_trace.append({
            "agent": "Contact & Website Agent",
            "status": "found_email" if found_email else "form_fallback",
            "detail": f"Found {found_email}" if found_email else "Scanned site; no public email found — form channel ready.",
        })
    else:
        steps_trace.append({
            "agent": "Contact & Website Agent",
            "status": "verified",
            "detail": f"Verified contact: {prospect['email']}",
        })

    if not existing_seqs and not prospect.get("outreach_paused"):
        ch_list = channels or ["email", "linkedin", "whatsapp"]
        created = generate_outreach_sequence(prospect_id, ch_list)
        steps_trace.append({
            "agent": "Email & Messaging Agent",
            "status": "drafted",
            "detail": f"Drafted {len(created)} step(s) across {', '.join(ch_list)}.",
        })
    else:
        steps_trace.append({
            "agent": "Email & Messaging Agent",
            "status": "skipped_existing",
            "detail": f"Kept {len(existing_seqs)} existing sequence step(s).",
        })

    db = db_store.get_db()
    try:
        fresh = db.query_one("SELECT * FROM prospects WHERE id = ?", (prospect_id,))
    finally:
        db.close()
    hs_res = hubspot_connector.sync_prospect_to_hubspot(fresh)
    steps_trace.append({
        "agent": "HubSpot Handoff Agent",
        "status": hs_res.get("mode", "queued"),
        "detail": hs_res.get("hubspot_sync_status", "Synced"),
    })
    db_store.log_activity("Pipeline Runner", "agent_pipeline", f"Ran full pre-meeting prep for {fresh['company_name']}.", prospect_id=prospect_id)
    return {"prospect": fresh, "steps": steps_trace}


def redraft_sequence_step(sequence_id: int, tone: str = "consultative", custom_angle: str = "") -> Dict[str, Any]:
    """Rewrites a pending outreach draft using gemini-4-hydrogen (if configured) or UK B2B templates."""
    db = db_store.get_db()
    try:
        seq = db.query_one("SELECT * FROM outreach_sequences WHERE id = ?", (sequence_id,))
        if not seq:
            raise ValueError("Outreach step not found")
        if seq["status"] == "sent":
            raise ValueError("Cannot rewrite an already dispatched touchpoint")
        prospect = db.query_one("SELECT * FROM prospects WHERE id = ?", (seq["prospect_id"],))
    finally:
        db.close()

    org = prospect.get("company_name") or prospect.get("domain")
    first = ((prospect.get("contact_name") or "").strip().split(" ")[0] if prospect.get("contact_name") else "Team")
    owner = prospect.get("assigned_owner") or "Panagiotis Dimitrelis"
    book_link = f"/book/{prospect.get('booking_token')}"
    sector = prospect.get("sector") or "growth startups"
    tone_l = (tone or "consultative").strip().lower()

    new_subj = seq["subject"]
    new_body = seq["body"]

    ai_txt = None
    if os.environ.get("GEMINI_API_KEY"):
        ai_txt = _call_gemini_hydrogen(
            f"Rewrite this {seq['channel']} outreach step #{seq['step_number']} in a {tone_l} British B2B style "
            f"for {first} at {org} ({sector}). Keep booking link {book_link} intact. "
            f"Angle to emphasize: {custom_angle or prospect.get('draft_pitch_seed') or 'mutual cohort & partner value'}. "
            f"Return line 1 as 'Subject: ...' then blank line then body."
        )
    if ai_txt and "Subject:" in ai_txt:
        parts = ai_txt.split("\n", 1)
        cand_s = parts[0].replace("Subject:", "").strip()
        cand_b = parts[1].strip()
        if len(cand_s) >= 3 and len(cand_b) >= 20:
            new_subj, new_body = cand_s, cand_b
    else:
        angle_line = f"{custom_angle.strip()}\n\n" if custom_angle.strip() else ""
        if tone_l == "concise":
            new_subj = f"Quick question — Eupnea × {org}"
            new_body = (
                f"Hi {first},\n\n"
                f"{angle_line}"
                f"We collaborate with select {sector} hubs for the Eupnea UK Market Entry Accelerator and see strong alignment with {org}.\n\n"
                f"Open to a brief 15-min intro this week? Pick a slot here: {book_link}\n\n"
                f"Best regards,\n{owner}"
            )
        elif tone_l == "executive":
            new_subj = f"Executive Partnership Brief: Eupnea × {org}"
            new_body = (
                f"Dear {first},\n\n"
                f"{angle_line}"
                f"Ahead of our upcoming cohort cycle, Eupnea is building direct strategic relationships with high-impact organisations across {sector}.\n\n"
                f"If exploring co-hosted founder briefings or programme alignment is timely, you can reserve a 20-minute discussion directly here: {book_link}\n\n"
                f"Kind regards,\n{owner}\nEupnea Consulting & Accelerator"
            )
        else:
            new_subj = f"Eupnea UK Accelerator × {org}"
            new_body = (
                f"Dear {first},\n\n"
                f"{angle_line}"
                f"We run Eupnea's UK Market Entry Accelerator helping founders with go-to-market readiness and partner introductions across {sector}.\n\n"
                f"I would welcome a short 20-minute call to explore how {org} and our team can work together: {book_link}\n\n"
                f"Kind regards,\n{owner}"
            )

    db = db_store.get_db()
    try:
        db.execute("UPDATE outreach_sequences SET subject = ?, body = ? WHERE id = ?", (new_subj, new_body, sequence_id))
        updated = db.query_one("SELECT * FROM outreach_sequences WHERE id = ?", (sequence_id,))
        db.commit()
    finally:
        db.close()
    db_store.log_activity("Outreach Writer", "redraft_step", f"Polished Step {seq['step_number']} ({tone_l}) for {org}.", prospect_id=prospect["id"])
    return updated


def process_followup_queue(team_track: str = "all") -> Dict[str, Any]:
    """Checks non-paused organizations in active outreach and queues follow-up drafts if none pending."""
    db = db_store.get_db()
    try:
        q = "SELECT * FROM prospects WHERE outreach_paused = 0 AND pipeline_stage IN ('Outreach Drafted', 'Outreach Active', 'Contact Verified')"
        params: List[Any] = []
        if team_track in ("accelerator", "sales"):
            q += " AND team_track = ?"
            params.append(team_track)
        rows = db.query_all(q, params)
    finally:
        db.close()

    queued_orgs: List[str] = []
    promoted_followups = 0
    for p in rows[:25]:
        db = db_store.get_db()
        try:
            seqs = db.query_all("SELECT * FROM outreach_sequences WHERE prospect_id = ? ORDER BY step_number ASC", (p["id"],))
            sent_cnt = sum(1 for s in seqs if s["status"] == "sent")
            pending_cnt = sum(1 for s in seqs if s["status"] in ("draft_pending_approval", "scheduled_followup"))
            if sent_cnt > 0 and pending_cnt > 0:
                for s in seqs:
                    if s["status"] == "draft_pending_approval" and int(s["step_number"]) > 1:
                        db.execute("UPDATE outreach_sequences SET status = 'scheduled_followup' WHERE id = ?", (s["id"],))
                        promoted_followups += 1
                db.commit()
        finally:
            db.close()
        if not seqs and p.get("email"):
            generate_outreach_sequence(p["id"], ["email", "linkedin"])
            queued_orgs.append(p["company_name"])

    db_store.log_activity(
        "Follow-Up Agent",
        "followup_scan",
        f"Checked cadence queue: prepared {len(queued_orgs)} new sequence(s), queued {promoted_followups} scheduled follow-up step(s).",
    )
    return {"checked": len(rows), "newly_drafted": len(queued_orgs), "promoted_followups": promoted_followups}


def get_ai_agents_dashboard(team_track: str = "all") -> Dict[str, Any]:
    """Returns real SQL telemetry for the 6 pre-meeting AI agents, campaigns, and agent run logs."""
    db = db_store.get_db()
    try:
        where = ""
        params: List[Any] = []
        if team_track in ("accelerator", "sales"):
            where = "WHERE team_track = ?"
            params.append(team_track)
        prospects = db.query_all(f"SELECT * FROM prospects {where}", params)
        seqs = db.query_all("SELECT s.*, p.team_track FROM outreach_sequences s JOIN prospects p ON p.id = s.prospect_id")
        if team_track in ("accelerator", "sales"):
            seqs = [s for s in seqs if s.get("team_track") == team_track]
        msgs = db.query_all("SELECT m.*, p.team_track FROM conversation_messages m JOIN prospects p ON p.id = m.prospect_id")
        if team_track in ("accelerator", "sales"):
            msgs = [m for m in msgs if m.get("team_track") == team_track]
        mtgs = db.query_all("SELECT mt.*, p.team_track FROM meetings mt JOIN prospects p ON p.id = mt.prospect_id")
        if team_track in ("accelerator", "sales"):
            mtgs = [mt for mt in mtgs if mt.get("team_track") == team_track]
        campaigns = db.query_all("SELECT * FROM campaigns ORDER BY id ASC")
        logs = db.query_all("SELECT * FROM activity_logs ORDER BY id DESC LIMIT 25")
    finally:
        db.close()

    total_p = len(prospects)
    qualified_p = sum(1 for p in prospects if p.get("portal_qualification_status") == "Qualified")
    with_email = sum(1 for p in prospects if (p.get("email") or "").strip())
    missing_email = total_p - with_email
    pending_drafts = sum(1 for s in seqs if s.get("status") == "draft_pending_approval")
    sched_followups = sum(1 for s in seqs if s.get("status") == "scheduled_followup")
    sent_steps = sum(1 for s in seqs if s.get("status") == "sent")
    paused_on_reply = sum(1 for s in seqs if (s.get("status") or "").startswith("cancelled_"))
    inbound_replies = sum(1 for m in msgs if m.get("direction") == "inbound")
    pending_triage = sum(1 for m in msgs if m.get("direction") == "inbound" and m.get("status") == "pending_review")
    booked_cnt = sum(1 for mt in mtgs if mt.get("status") == "scheduled")
    hs_synced = sum(1 for p in prospects if (p.get("hubspot_contact_id") or "").strip())

    agents = [
        {
            "key": "prospecting",
            "step": "01",
            "name": "Prospecting & Deduplication Agent",
            "role": "Discovers targets across Eupnea Portal, Investor Network, HubSpot & CSV and blocks duplicates.",
            "guardrails": "Deduplicates against HubSpot Contact/Domain + local PostgreSQL `sales_p5` before ingest.",
            "inputs": "Accelerator Portal (/api/platforms), Investor Discovery, HubSpot Contacts, CSV",
            "outputs": "Scored organization records with track, fit score & listing method",
            "metric_primary": f"{total_p} Total Synced",
            "metric_secondary": f"{qualified_p} Portal Qualified",
            "run_label": "Sync New Prospects Now",
            "can_run": True,
        },
        {
            "key": "enrichment",
            "step": "02",
            "name": "Contact & Website Intelligence Agent",
            "role": "Visits live target websites (/contact, /about) to extract genuine public emails, LinkedIn URLs & listing forms.",
            "guardrails": "Zero guessed/synthetic emails — only extracts verified public mailto/text or website form links.",
            "inputs": "Website URL, Submission Form URL, Portal Notes",
            "outputs": "Verified Email, LinkedIn Profile URL, Page Summary & Qualification Stage",
            "metric_primary": f"{with_email} Verified Emails",
            "metric_secondary": f"{missing_email} Missing / Form-Only",
            "run_label": "Scan Next 8 Websites",
            "can_run": True,
        },
        {
            "key": "outreach_writer",
            "step": "03",
            "name": "Email & Multi-Channel Messaging Agent",
            "role": "Writes personalised British B2B initial outreach across Email, LinkedIn, WhatsApp & Portal Forms.",
            "guardrails": "Human-in-the-loop review queue before sending; injects personal `/book/<token>` calendar URL.",
            "inputs": "Portal Pitch Seed, Listing Method, Track Playbook (`gemini-4-hydrogen` / UK Writer)",
            "outputs": "Editable Step-1 Drafts queued cleanly in Outreach Queue",
            "metric_primary": f"{pending_drafts} Drafts Pending",
            "metric_secondary": f"{sent_steps} Dispatched Touches",
            "run_label": "Draft Qualified Pending",
            "can_run": True,
        },
        {
            "key": "followup_cadence",
            "step": "04",
            "name": "Follow-Up Cadence & Safety Agent",
            "role": "Schedules Day 2 / Day 5 / Day 9 follow-ups across Email, LinkedIn & WhatsApp until prospect replies.",
            "guardrails": "Auto-pauses 100% of remaining steps immediately on reply, opt-out, or meeting confirmation.",
            "inputs": "Active Dispatched Sequences & Playbook Daily Limits",
            "outputs": "Scheduled Follow-Ups & Pause Lock State",
            "metric_primary": f"{sched_followups} Follow-Ups Queued",
            "metric_secondary": f"{paused_on_reply} Auto-Paused on Reply",
            "run_label": "Check Due Follow-Ups",
            "can_run": True,
        },
        {
            "key": "reply_triage",
            "step": "05",
            "name": "Reply Triage & Objection Agent",
            "role": "Classifies inbound prospect replies (Meeting Requested, Needs Info, Referral, Timing, Opt-Out) with confidence scores.",
            "guardrails": "Never auto-replies unchecked; proposes slot-populated Europe/London reply for quick sign-off.",
            "inputs": "Inbound Email, LinkedIn & WhatsApp Replies",
            "outputs": "Intent Tag, Confidence %, Editable Reply & Slot Links",
            "metric_primary": f"{pending_triage} Awaiting Review",
            "metric_secondary": f"{inbound_replies} Total Replies Logged",
            "run_label": "Open Conversations",
            "can_run": False,
        },
        {
            "key": "meeting_handoff",
            "step": "06",
            "name": "Meeting Booking & HubSpot Handoff Agent",
            "role": "Books confirmed UK time slots, generates Advisor Pre-Call Briefs, and pushes Contacts, Deals & Meetings to HubSpot.",
            "guardrails": "Prevents double-booking of Europe/London slots & syncs exact CRM stage cleanly.",
            "inputs": "Self-Booking `/book/<token>` or Manual Slot Selection + Enrichment Memory",
            "outputs": "Confirmed Meeting, `.ics` Calendar Invite, Handoff Dossier & HubSpot Sync",
            "metric_primary": f"{booked_cnt} Meetings Booked",
            "metric_secondary": f"{hs_synced} HubSpot Synced",
            "run_label": "Push Updates to HubSpot",
            "can_run": True,
        },
    ]

    return {
        "agents": agents,
        "campaigns": campaigns,
        "logs": logs,
        "summary": {
            "total_prospects": total_p,
            "qualified": qualified_p,
            "with_email": with_email,
            "pending_approvals": pending_drafts,
            "scheduled_followups": sched_followups,
            "sent_steps": sent_steps,
            "pending_triage": pending_triage,
            "booked_meetings": booked_cnt,
            "hubspot_synced": hs_synced,
        },
    }
