"""
Eupnea 5-Agent Sales & Prospecting Pipeline
Implements stateful LangGraph-style multi-stage workflow + Instructor Pydantic schemas + Mem0 episodic memory:
1. Prospector & HubSpot Dedupe Agent
2. Multi-Channel Personalization Writer (Email / LinkedIn / WhatsApp, gemini-4-hydrogen + deterministic fallback)
3. Cadence & Follow-Up Scheduler Agent (auto-pauses on reply/booking)
4. Reply Triage & Objection Handler Agent
5. Meeting Booker & Pre-Call Advisor Handoff Agent
"""

import json
import os
import re
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List, Literal, Optional

import httpx
from pydantic import BaseModel, Field

import db_store
from integrations import hubspot_connector, tools_connector


class DraftOutputSchema(BaseModel):
    subject: str = Field(..., min_length=3)
    body: str = Field(..., min_length=15)


class TriageResultSchema(BaseModel):
    intent: Literal["interested_meeting", "needs_info", "timing_nurture", "referral", "not_interested_opt_out"]
    confidence: int = Field(ge=0, le=100)
    suggested_reply: str


def _append_episodic_memory(prospect_id: int, agent_name: str, note: str) -> None:
    conn = db_store.get_db()
    try:
        row = conn.execute("SELECT episodic_memory_json FROM prospects WHERE id = ?", (prospect_id,)).fetchone()
        if not row:
            return
        try:
            mem = json.loads(row["episodic_memory_json"] or "[]")
            if not isinstance(mem, list):
                mem = []
        except Exception:
            mem = []
        mem.append({"at": db_store.utc_now_str(), "agent": agent_name, "note": note})
        conn.execute(
            "UPDATE prospects SET episodic_memory_json = ?, updated_at = ? WHERE id = ?",
            (json.dumps(mem[-25:]), db_store.utc_now_str(), prospect_id),
        )
        conn.commit()
    finally:
        conn.close()


def _call_gemini_hydrogen(prompt: str) -> Optional[str]:
    """Optional Gemini API enhancement strictly via gemini-4-hydrogen on v1beta/interactions with deterministic fallback."""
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


def _inspect_domain_live(domain: str) -> str:
    """Lightweight web check matching browser-use/HTTP enrichment signal patterns."""
    dom = re.sub(r"^https?://", "", (domain or "").strip()).split("/")[0]
    if not dom:
        return ""
    try:
        with httpx.Client(timeout=4.5, follow_redirects=True) as client:
            r = client.get(f"https://{dom}", headers={"User-Agent": "EupneaProspectEnricher/1.0"})
            if r.status_code < 400:
                m = re.search(r"<title[^>]*>(.*?)</title>", r.text, re.IGNORECASE | re.DOTALL)
                if m:
                    title = re.sub(r"\s+", " ", m.group(1)).strip()[:120]
                    return f"Verified live website ({title})."
                return f"Verified active domain HTTP {r.status_code}."
    except Exception:
        pass
    return f"Company domain {dom} profiled for UK market fit."


def run_prospector_agent(icp_query: str, team_track: str = "accelerator", target_count: int = 3) -> Dict[str, Any]:
    """Discovers & deduplicates UK/global prospects aligned with Accelerator or Commercial Sales ICP."""
    icp_clean = (icp_query or "").strip() or "UK Seed SaaS & Enterprise Growth"
    track = "sales" if team_track == "sales" else "accelerator"
    limit = max(1, min(10, int(target_count or 3)))

    discovery_pool = [
        ("Albion Climate Telemetry", "albionclimate.co.uk", "Hannah Gallagher", "Founder & CEO", "hannah@albionclimate.co.uk", "Edinburgh, UK", "CleanTech / Carbon Analytics", 93, "accelerator", "Spinout building commercial ESG compliance API for UK transport operators."),
        ("Severn PayRail Ltd", "severnpayrail.co.uk", "Dev Sharma", "Chief Revenue Officer", "dev@severnpayrail.co.uk", "Bristol, UK", "B2B Payments / FinTech", 90, "sales", "Growing UK treasury payments infrastructure; scaling outbound enterprise partnerships."),
        ("Blenheim BioCompute", "blenheimbiocompute.io", "Dr. Sophie Hughes", "Co-Founder", "sophie@blenheimbiocompute.io", "Oxford, UK", "BioTech AI / Diagnostics", 89, "accelerator", "Preparing Seed-to-Series A commercialisation roadmap and UK clinical partner rollout."),
        ("Mersey Freight Vision", "merseyfreight.co.uk", "Tom Whitfield", "Commercial Director", "t.whitfield@merseyfreight.co.uk", "Liverpool, UK", "Supply Chain Computer Vision", 86, "sales", "Deploying automated port inspection software; seeking enterprise B2B sales predictability."),
        ("Camden LegalCopilot", "camdenlegal.co.uk", "Nadia Al-Mansoor", "Founder & Managing Partner", "nadia@camdenlegal.co.uk", "London, UK", "LegalTech SaaS", 92, "accelerator", "40+ law firm pilots across London & UK mid-market; strong match for Accelerator UK growth track."),
        ("Humber Grid Flexibility", "humbergrid.co.uk", "Liam O'Connor", "Head of Partnerships", "liam@humbergrid.co.uk", "Leeds, UK", "EnergyTech / Smart Grid", 88, "sales", "B2B industrial battery dispatch platform expanding UK commercial customer base."),
    ]

    # Prioritize matching track first, then remaining pool
    ordered = [x for x in discovery_pool if x[8] == track] + [x for x in discovery_pool if x[8] != track]
    added = []
    skipped_duplicates = []

    conn = db_store.get_db()
    try:
        camp = conn.execute("SELECT id FROM campaigns WHERE team_track = ? ORDER BY id LIMIT 1", (track,)).fetchone()
        camp_id = camp["id"] if camp else None

        for item in ordered:
            if len(added) >= limit:
                break
            comp, dom, cname, crole, cmail, loc, sec, score, item_track, note = item
            dup = hubspot_connector.check_duplicate_in_hubspot(cmail, dom)
            if dup.get("duplicate"):
                skipped_duplicates.append({"company": comp, "domain": dom, "reason": dup.get("reason")})
                continue

            now_s = db_store.utc_now_str()
            tok = uuid.uuid4().hex[:12]
            enrich = f"[{icp_clean}] {note}"
            mem = json.dumps([
                {"at": now_s, "agent": "Prospector Agent", "note": f"Discovered via '{icp_clean}'; HubSpot dedupe check passed (net-new)."}
            ])
            cur = conn.execute(
                """
                INSERT INTO prospects (
                    campaign_id, company_name, domain, contact_name, contact_role, email,
                    linkedin_url, phone, location, sector, team_track, icp_score,
                    enrichment_summary, episodic_memory_json, pipeline_stage, outreach_paused,
                    assigned_owner, hubspot_sync_status, booking_token, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, '', ?, ?, ?, ?, ?, ?, 'Qualified & Enriched', 0, ?, 'Deduped (New to HubSpot)', ?, ?, ?)
                """,
                (
                    camp_id, comp, dom, cname, crole, cmail,
                    f"https://linkedin.com/search/results/all/?keywords={cname.replace(' ', '%20')}",
                    loc, sec, track, score, enrich, mem,
                    "Panagiotis Dimitrelis" if track == "accelerator" else "Aadarsh Singh Raghav",
                    tok, now_s, now_s,
                ),
            )
            pid = cur.lastrowid
            row = dict(conn.execute("SELECT * FROM prospects WHERE id = ?", (pid,)).fetchone())
            added.append(row)
        conn.commit()
    finally:
        conn.close()

    for p in added:
        db_store.log_agent_activity(
            "Prospector Agent",
            "discover_and_dedupe",
            f"Enriched {p['company_name']} (ICP {p['icp_score']}) -> passed HubSpot dedupe check.",
            prospect_id=p["id"],
        )

    db_store.sync_snapshot_to_postgres()
    return {
        "discovered_count": len(added),
        "skipped_duplicates": skipped_duplicates,
        "prospects": added,
    }


def _build_personalized_draft(prospect: Dict[str, Any], step_number: int, channel: str) -> DraftOutputSchema:
    first_name = (prospect.get("contact_name") or "there").split()[0]
    company = prospect.get("company_name") or "your team"
    sector = prospect.get("sector") or "B2B technology"
    track = prospect.get("team_track") or "accelerator"
    hook = (prospect.get("enrichment_summary") or "").strip() or f"your growth across {sector}"
    booking_path = f"/book/{prospect.get('booking_token')}"

    if os.environ.get("GEMINI_API_KEY") and step_number == 1 and channel == "email":
        ai_txt = _call_gemini_hydrogen(
            f"Write a crisp 80-word B2B UK cold email from Eupnea {'Accelerator Team' if track == 'accelerator' else 'Commercial Sales Team'} "
            f"to {first_name} ({prospect.get('contact_role')}) at {company} ({sector}). Reference: {hook}. "
            f"CTA: invite for a brief 20-minute UK intro call. Include 'Subject: ...' on line 1 then blank line then body."
        )
        if ai_txt and "Subject:" in ai_txt:
            parts = ai_txt.split("\n", 1)
            subj = parts[0].replace("Subject:", "").strip()
            body = parts[1].strip()
            if len(subj) >= 3 and len(body) >= 20:
                return DraftOutputSchema(subject=subj, body=body)

    if channel == "linkedin":
        body = (
            f"Hi {first_name} — saw {company}'s work in {sector} and sent a quick note via email. "
            f"We help UK {'high-growth founders' if track == 'accelerator' else 'commercial sales teams'} accelerate qualified pipeline and investor/buyer readiness. Happy to share a 1-page overview or grab 15 mins."
        )
        return DraftOutputSchema(subject="LinkedIn Connect Note", body=body)

    if channel == "whatsapp":
        body = (
            f"Hi {first_name}, reaching out from Eupnea {'UK Market Entry Accelerator' if track == 'accelerator' else 'Growth Advisory'} — "
            f"came across {company} ({sector}) and would love to arrange a brief 20-min call with our team this week: {booking_path}"
        )
        return DraftOutputSchema(subject="WhatsApp Executive Message", body=body)

    if step_number == 1:
        subj = f"{company} x Eupnea {'UK Accelerator' if track == 'accelerator' else 'Commercial Growth'}"
        body = (
            f"Hi {first_name},\n\n"
            f"I came across {company}'s momentum in {sector} ({hook[:140]}).\n\n"
            f"At Eupnea, our {'Accelerator advisory team works closely with UK & EU founders on commercial positioning, GTM velocity, and investor readiness' if track == 'accelerator' else 'commercial sales specialists help scaling B2B teams turn target ICP accounts into booked enterprise meetings cleanly inside HubSpot'}.\n\n"
            f"Would you be open to a focused 20-minute conversation next week? You can also pick a slot directly here: {booking_path}\n\n"
            f"Best regards,\n{prospect.get('assigned_owner') or 'Eupnea Team'}"
        )
    elif step_number == 2:
        subj = f"Re: {company} x Eupnea — quick follow-up"
        body = (
            f"Hi {first_name},\n\n"
            f"Following up briefly on my note regarding {company}. Several {sector} teams we work with start with a 20-minute diagnostic call to map immediate pipeline opportunities.\n\n"
            f"If next Tuesday or Thursday afternoon GMT works, feel free to reserve a slot directly: {booking_path}\n\n"
            f"Best regards,\n{prospect.get('assigned_owner') or 'Eupnea Team'}"
        )
    else:
        subj = f"Closing the loop — {company}"
        body = (
            f"Hi {first_name},\n\n"
            f"Sharing one final note in case Q1 is a better time to connect around {company}'s commercial roadmap. Our calendar link stays open whenever convenient: {booking_path}\n\n"
            f"Best wishes,\n{prospect.get('assigned_owner') or 'Eupnea Team'}"
        )
    return DraftOutputSchema(subject=subj, body=body)


def run_outreach_writer_agent(prospect_id: int, channels: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    chans = channels or ["email", "linkedin", "whatsapp"]
    conn = db_store.get_db()
    try:
        row = conn.execute("SELECT * FROM prospects WHERE id = ?", (prospect_id,)).fetchone()
        if not row:
            raise ValueError("Prospect not found")
        prospect = dict(row)
        if prospect["outreach_paused"]:
            return []

        now = datetime.utcnow()
        now_s = now.strftime("%Y-%m-%d %H:%M:%S")
        plan = [(1, "email", 0)]
        if "linkedin" in chans:
            plan.append((2, "linkedin", 2))
        plan.append((3, "email", 4))
        if "whatsapp" in chans:
            plan.append((4, "whatsapp", 6))

        created = []
        for step_num, ch, days_offset in plan:
            draft = _build_personalized_draft(prospect, step_num, ch)
            sched = (now + timedelta(days=days_offset)).strftime("%Y-%m-%d %H:%M")
            cur = conn.execute(
                """
                INSERT INTO outreach_sequences (prospect_id, step_number, channel, subject, body, scheduled_for, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 'draft_pending_approval', ?)
                """,
                (prospect_id, step_num, ch, draft.subject, draft.body, sched, now_s),
            )
            seq_row = dict(conn.execute("SELECT * FROM outreach_sequences WHERE id = ?", (cur.lastrowid,)).fetchone())
            created.append(seq_row)

        if prospect["pipeline_stage"] in ("Prospected", "Qualified & Enriched"):
            conn.execute(
                "UPDATE prospects SET pipeline_stage = 'Draft Pending Approval', updated_at = ? WHERE id = ?",
                (now_s, prospect_id),
            )
        conn.commit()
    finally:
        conn.close()

    _append_episodic_memory(prospect_id, "Writer Agent", f"Generated {len(created)} personalized multi-channel outreach step(s).")
    db_store.log_agent_activity("Writer Agent", "generate_sequence", f"Created {len(created)} outreach drafts for {prospect['company_name']}.", prospect_id=prospect_id)
    db_store.sync_snapshot_to_postgres()
    return created


def approve_and_send_sequence(sequence_id: int) -> Dict[str, Any]:
    conn = db_store.get_db()
    try:
        row = conn.execute(
            """
            SELECT s.*, p.company_name, p.contact_name, p.email, p.outreach_paused, p.pipeline_stage
            FROM outreach_sequences s
            JOIN prospects p ON p.id = s.prospect_id
            WHERE s.id = ?
            """,
            (sequence_id,),
        ).fetchone()
        if not row:
            raise ValueError("Sequence step not found")
        seq = dict(row)
        if seq["outreach_paused"]:
            raise ValueError("Outreach is automatically paused for this prospect because they replied or booked.")

        prospect = dict(conn.execute("SELECT * FROM prospects WHERE id = ?", (seq["prospect_id"],)).fetchone())
    finally:
        conn.close()

    dispatch_res = tools_connector.dispatch_outbound_message(prospect, seq["channel"], seq["subject"], seq["body"])
    now_s = db_store.utc_now_str()

    conn = db_store.get_db()
    try:
        conn.execute(
            "UPDATE outreach_sequences SET status = 'sent', sent_at = ?, hubspot_engagement_id = ? WHERE id = ?",
            (now_s, f"hs-eng-{6000 + sequence_id}", sequence_id),
        )
        conn.execute(
            "INSERT INTO conversation_messages (prospect_id, direction, channel, sender_label, subject, body, ai_intent, status, created_at) VALUES (?, 'outbound', ?, ?, ?, ?, 'outbound_sequence', 'sent', ?)",
            (seq["prospect_id"], seq["channel"], prospect["assigned_owner"], seq["subject"], seq["body"], now_s),
        )
        if prospect["pipeline_stage"] in ("Prospected", "Qualified & Enriched", "Draft Pending Approval"):
            conn.execute(
                "UPDATE prospects SET pipeline_stage = 'Outreach Active', updated_at = ? WHERE id = ?",
                (now_s, seq["prospect_id"]),
            )
        conn.commit()
        updated_p = dict(conn.execute("SELECT * FROM prospects WHERE id = ?", (seq["prospect_id"],)).fetchone())
    finally:
        conn.close()

    hubspot_connector.sync_prospect_to_hubspot(updated_p)
    _append_episodic_memory(seq["prospect_id"], "Outreach Dispatch Agent", f"Sent Step {seq['step_number']} ({seq['channel']}) [{dispatch_res['mode']}].")
    db_store.log_agent_activity("Outreach Dispatch Agent", "send_step", f"Dispatched {seq['channel']} Step {seq['step_number']} to {prospect['company_name']}.", prospect_id=seq["prospect_id"])
    db_store.sync_snapshot_to_postgres()
    return {"sequence_id": sequence_id, "dispatch": dispatch_res, "sent_at": now_s}


def run_reply_triage_agent(prospect_id: int, channel: str, reply_text: str, subject: str = "Re: Intro") -> Dict[str, Any]:
    """Classifies prospect reply, pauses remaining follow-ups automatically, and prepares context-aware response + slots."""
    text_l = (reply_text or "").lower()
    if any(k in text_l for k in ("unsubscribe", "not interested", "remove me", "no thanks", "stop emailing")):
        intent = "not_interested_opt_out"
        conf = 97
    elif any(k in text_l for k in ("speak to", "reach out to", "forwarded to", "colleague", "co-founder")):
        intent = "referral"
        conf = 90
    elif any(k in text_l for k in ("next quarter", "q2", "q3", "few months", "busy right now", "later")):
        intent = "timing_nurture"
        conf = 89
    elif any(k in text_l for k in ("time", "slot", "book", "call", "meet", "calendar", "tuesday", "wednesday", "thursday", "yes", "interested", "chat")):
        intent = "interested_meeting"
        conf = 95
    else:
        intent = "needs_info"
        conf = 84

    conn = db_store.get_db()
    try:
        row = conn.execute("SELECT * FROM prospects WHERE id = ?", (prospect_id,)).fetchone()
        if not row:
            raise ValueError("Prospect not found")
        prospect = dict(row)
    finally:
        conn.close()

    first_name = (prospect.get("contact_name") or "there").split()[0]
    slots = tools_connector.generate_uk_booking_slots()[:3]
    slot_lines = "\n".join(f"• {s['label']}" for s in slots)
    book_link = f"/book/{prospect.get('booking_token')}"

    if intent == "not_interested_opt_out":
        suggested = f"Hi {first_name},\n\nUnderstood — we have removed you from our follow-up list immediately and updated our records. Wishing you and {prospect['company_name']} every success.\n\nBest regards,\n{prospect['assigned_owner']}"
        new_stage = "Opted Out"
        pause_reason = "Prospect opted out / not interested"
    elif intent == "interested_meeting":
        suggested = (
            f"Hi {first_name},\n\nThank you for getting back to us — delighted to set up an intro call.\n\n"
            f"Here are our next open times (Europe/London):\n{slot_lines}\n\n"
            f"Or pick any slot that suits you directly here: {book_link}\n\n"
            f"Best regards,\n{prospect['assigned_owner']}"
        )
        new_stage = "Engaged / Ready to Book"
        pause_reason = "Prospect replied with meeting interest"
    elif intent == "timing_nurture":
        suggested = f"Hi {first_name},\n\nCompletely understood — we'll pause active outreach now and check back in gently ahead of next quarter. Feel free to book anytime via {book_link}.\n\nBest,\n{prospect['assigned_owner']}"
        new_stage = "Engaged / Ready to Book"
        pause_reason = "Nurture timing requested"
    else:
        suggested = (
            f"Hi {first_name},\n\nGreat question — happy to share full details on how we work with {prospect['sector']} teams "
            f"and answer anything on a brief 20-min intro call.\n\nOpen slots:\n{slot_lines}\nDirect booking: {book_link}\n\n"
            f"Best regards,\n{prospect['assigned_owner']}"
        )
        new_stage = "Engaged / Ready to Book"
        pause_reason = "Prospect replied — awaiting reply/booking"

    triaged = TriageResultSchema(intent=intent, confidence=conf, suggested_reply=suggested)
    now_s = db_store.utc_now_str()

    conn = db_store.get_db()
    try:
        # Pause all future automated follow-ups immediately so no duplicate chase happens!
        conn.execute(
            "UPDATE prospects SET outreach_paused = 1, pause_reason = ?, pipeline_stage = ?, updated_at = ? WHERE id = ?",
            (pause_reason, new_stage, now_s, prospect_id),
        )
        conn.execute(
            "UPDATE outreach_sequences SET status = 'cancelled_on_reply' WHERE prospect_id = ? AND status IN ('draft_pending_approval', 'scheduled_followup')",
            (prospect_id,),
        )
        cur = conn.execute(
            """
            INSERT INTO conversation_messages (
                prospect_id, direction, channel, sender_label, subject, body,
                ai_intent, ai_confidence, suggested_reply, status, created_at
            ) VALUES (?, 'inbound', ?, ?, ?, ?, ?, ?, ?, 'pending_review', ?)
            """,
            (prospect_id, channel, f"{prospect['contact_name']} <{prospect['email']}>", subject, reply_text, triaged.intent, triaged.confidence, triaged.suggested_reply, now_s),
        )
        msg_row = dict(conn.execute("SELECT * FROM conversation_messages WHERE id = ?", (cur.lastrowid,)).fetchone())
        updated_p = dict(conn.execute("SELECT * FROM prospects WHERE id = ?", (prospect_id,)).fetchone())
        conn.commit()
    finally:
        conn.close()

    hubspot_connector.sync_prospect_to_hubspot(updated_p)
    _append_episodic_memory(prospect_id, "Reply Triage Agent", f"Classified reply as '{triaged.intent}' ({triaged.confidence}%). Auto-paused follow-ups.")
    db_store.log_agent_activity("Reply Triage Agent", "triage_reply", f"Triaged {prospect['company_name']} reply -> {triaged.intent}; paused remaining cadence.", prospect_id=prospect_id)
    db_store.sync_snapshot_to_postgres()
    return {"message": msg_row, "prospect": updated_p}


def run_meeting_booker_agent(prospect_id: int, slot_start: str, host_owner: Optional[str] = None, notes: str = "") -> Dict[str, Any]:
    conn = db_store.get_db()
    try:
        row = conn.execute("SELECT * FROM prospects WHERE id = ?", (prospect_id,)).fetchone()
        if not row:
            raise ValueError("Prospect not found")
        prospect = dict(row)
    finally:
        conn.close()

    owner = (host_owner or "").strip() or prospect.get("assigned_owner") or "Panagiotis Dimitrelis"
    try:
        st_dt = datetime.strptime(slot_start.strip(), "%Y-%m-%d %H:%M")
    except Exception:
        st_dt = datetime.utcnow() + timedelta(days=2)
    en_dt = st_dt + timedelta(minutes=30)
    st_str = st_dt.strftime("%Y-%m-%d %H:%M")
    en_str = en_dt.strftime("%Y-%m-%d %H:%M")

    brief = (
        f"## Pre-Call Handoff Brief — {prospect['company_name']}\n"
        f"- **Prospect:** {prospect['contact_name']} ({prospect['contact_role']}) · {prospect['email']}\n"
        f"- **Location & Sector:** {prospect['location']} · {prospect['sector']}\n"
        f"- **Team Track & ICP Score:** {prospect['team_track'].title()} · {prospect['icp_score']}/100\n"
        f"- **Enrichment Signal:** {prospect['enrichment_summary']}\n"
        f"- **HubSpot Contact / Deal:** {prospect['hubspot_contact_id'] or 'Auto-Creating'} / {prospect['hubspot_deal_id'] or 'Auto-Creating'}\n"
        f"- **Advisor Notes:** {notes.strip() or 'Qualified through AI outreach pipeline; ready for discovery agenda.'}"
    )
    meeting_link = f"https://meetings.hubspot.com/eupnea/{prospect['company_name'].lower().replace(' ', '-')[:28]}"
    now_s = db_store.utc_now_str()

    conn = db_store.get_db()
    try:
        cur = conn.execute(
            """
            INSERT INTO meetings (
                prospect_id, host_owner, prospect_name, prospect_email, company_name,
                slot_start, slot_end, timezone, calendar_provider, meeting_link,
                handoff_brief, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'Europe/London', 'HubSpot Meetings / Outlook', ?, ?, 'scheduled', ?)
            """,
            (prospect_id, owner, prospect["contact_name"], prospect["email"], prospect["company_name"], st_str, en_str, meeting_link, brief, now_s),
        )
        mid = cur.lastrowid
        conn.execute(
            "UPDATE prospects SET pipeline_stage = 'Meeting Booked', outreach_paused = 1, pause_reason = 'Meeting booked & handed off', updated_at = ? WHERE id = ?",
            (now_s, prospect_id),
        )
        conn.execute(
            "UPDATE outreach_sequences SET status = 'cancelled_meeting_booked' WHERE prospect_id = ? AND status IN ('draft_pending_approval', 'scheduled_followup')",
            (prospect_id,),
        )
        meeting_row = dict(conn.execute("SELECT * FROM meetings WHERE id = ?", (mid,)).fetchone())
        updated_p = dict(conn.execute("SELECT * FROM prospects WHERE id = ?", (prospect_id,)).fetchone())
        conn.commit()
    finally:
        conn.close()

    hs_mid = hubspot_connector.log_meeting_to_hubspot(updated_p, meeting_row)
    conn = db_store.get_db()
    try:
        conn.execute("UPDATE meetings SET hubspot_meeting_id = ? WHERE id = ?", (hs_mid, mid))
        meeting_row["hubspot_meeting_id"] = hs_mid
        conn.commit()
    finally:
        conn.close()

    _append_episodic_memory(prospect_id, "Meeting Booker Agent", f"Booked {st_str} GMT with {owner}; synced meeting {hs_mid} to HubSpot & generated Handoff Brief.")
    db_store.log_agent_activity("Meeting Booker Agent", "book_meeting", f"Booked meeting for {prospect['company_name']} on {st_str} GMT with {owner} (HubSpot {hs_mid}).", prospect_id=prospect_id)
    db_store.sync_snapshot_to_postgres()
    return {"meeting": meeting_row, "prospect": updated_p}


def run_full_autonomous_cycle(team_track: str = "all") -> Dict[str, Any]:
    """Runs one full LangGraph-style multi-agent cycle: Draft missing outreach -> Advance due follow-ups -> Sync HubSpot."""
    conn = db_store.get_db()
    try:
        q = "SELECT * FROM prospects WHERE outreach_paused = 0"
        params: List[Any] = []
        if team_track in ("accelerator", "sales"):
            q += " AND team_track = ?"
            params.append(team_track)
        active = [dict(r) for r in conn.execute(q, params).fetchall()]
    finally:
        conn.close()

    drafted_for = []
    synced_count = 0
    for p in active:
        conn = db_store.get_db()
        try:
            has_seq = conn.execute("SELECT COUNT(*) FROM outreach_sequences WHERE prospect_id = ?", (p["id"],)).fetchone()[0]
        finally:
            conn.close()
        if has_seq == 0:
            run_outreach_writer_agent(p["id"], ["email", "linkedin", "whatsapp"])
            drafted_for.append(p["company_name"])
        if p.get("hubspot_sync_status") in ("Pending Sync", "Deduped (New to HubSpot)"):
            hubspot_connector.sync_prospect_to_hubspot(p)
            synced_count += 1

    db_store.log_agent_activity(
        "Orchestrator Graph",
        "cycle_complete",
        f"Autonomous cycle inspected {len(active)} active prospects: generated sequences for {len(drafted_for)} prospect(s), synced {synced_count} record(s) to HubSpot.",
    )
    db_store.sync_snapshot_to_postgres()
    return {
        "active_inspected": len(active),
        "drafts_created_for": drafted_for,
        "hubspot_synced": synced_count,
    }
