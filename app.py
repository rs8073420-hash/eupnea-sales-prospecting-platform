"""
Project 5: Eupnea AI Sales, Prospecting & Meeting-Booking Platform
Covers end-to-end Accelerator & Commercial Sales prospecting until a meeting is booked,
with HubSpot CRM as the system of record and pluggable existing-tools integrations.
"""

import json
import os
import re
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, Response
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

import db_store
from agents import sales_agents
from integrations import hubspot_connector, tools_connector

BASE_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

app = FastAPI(
    title="Eupnea AI Sales, Prospecting & Meeting-Booking Platform",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def add_api_no_cache_headers(request: Request, call_next):
    resp = await call_next(request)
    if request.url.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        resp.headers["Pragma"] = "no-cache"
    return resp


@app.on_event("startup")
def startup_init():
    db_store.init_schema()
    restored = db_store.restore_snapshot_from_postgres()
    if not restored:
        db_store.seed_initial_workspace()
    else:
        db_store.seed_initial_workspace()


# Initialize synchronously at import as well for TestClient / fast startup
db_store.init_schema()
if not db_store.restore_snapshot_from_postgres():
    db_store.seed_initial_workspace()
else:
    db_store.seed_initial_workspace()


class DiscoverRequest(BaseModel):
    icp_query: str = "UK Seed SaaS & Enterprise Growth"
    team_track: str = "accelerator"
    target_count: int = Field(default=3, ge=1, le=10)


class AddProspectRequest(BaseModel):
    company_name: str
    domain: str
    contact_name: str
    contact_role: str = "Founder & CEO"
    email: str
    linkedin_url: str = ""
    location: str = "London, UK"
    sector: str = "B2B SaaS"
    team_track: str = "accelerator"
    icp_score: int = Field(default=85, ge=1, le=100)
    enrichment_summary: str = ""
    assigned_owner: str = "Panagiotis Dimitrelis"


class GenerateOutboxRequest(BaseModel):
    prospect_id: int
    channels: List[str] = ["email", "linkedin", "whatsapp"]


class UpdateSequenceRequest(BaseModel):
    sequence_id: int
    subject: Optional[str] = None
    body: Optional[str] = None


class ApproveSequenceRequest(BaseModel):
    sequence_ids: List[int]


class SimulateReplyRequest(BaseModel):
    prospect_id: int
    channel: str = "email"
    subject: str = "Re: Quick intro"
    reply_text: str


class SendReplyRequest(BaseModel):
    message_id: int
    reply_text: str


class BookMeetingRequest(BaseModel):
    prospect_id: int
    slot_start: str
    host_owner: Optional[str] = None
    notes: str = ""


class SaveIntegrationRequest(BaseModel):
    key: str
    provider_name: Optional[str] = None
    endpoint_url: Optional[str] = None
    secret_value: Optional[str] = None
    settings: Optional[Dict[str, Any]] = None


class BulkProspectActionRequest(BaseModel):
    prospect_ids: List[int]
    action: str  # "generate_sequences", "sync_hubspot", "pause", "resume"


def _render_html(template_name: str, request: Request, **ctx: Any) -> HTMLResponse:
    """Renders Jinja2 templates compatibly across Starlette 0.x and 1.0+."""
    html = templates.get_template(template_name).render({"request": request, **ctx})
    return HTMLResponse(html)


@app.get("/favicon.ico")
def favicon():
    return Response(status_code=204)


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    return _render_html("sales_platform.html", request)


@app.get("/book/{booking_token}", response_class=HTMLResponse)
def public_booking_page(request: Request, booking_token: str):
    conn = db_store.get_db()
    try:
        p = conn.execute("SELECT * FROM prospects WHERE booking_token = ?", (booking_token,)).fetchone()
    finally:
        conn.close()
    if not p:
        return HTMLResponse("<h2>Booking link not found or expired.</h2>", status_code=404)
    slots = tools_connector.generate_uk_booking_slots()
    return _render_html(
        "book_meeting.html",
        request,
        prospect=dict(p),
        slots=slots,
        token=booking_token,
    )


@app.post("/api/public/book/{booking_token}")
def submit_public_booking(booking_token: str, payload: Dict[str, Any]):
    slot_start = (payload.get("slot_start") or "").strip()
    notes = (payload.get("notes") or "").strip()
    if not slot_start:
        raise HTTPException(status_code=400, detail="Please select a meeting slot.")
    conn = db_store.get_db()
    try:
        p = conn.execute("SELECT * FROM prospects WHERE booking_token = ?", (booking_token,)).fetchone()
    finally:
        conn.close()
    if not p:
        raise HTTPException(status_code=404, detail="Invalid booking link.")
    res = sales_agents.run_meeting_booker_agent(p["id"], slot_start, host_owner=p["assigned_owner"], notes=notes)
    return {"status": "booked", "meeting": res["meeting"]}


@app.get("/api/overview")
def get_overview(team_track: str = Query("all")):
    conn = db_store.get_db()
    try:
        where = ""
        params: List[Any] = []
        if team_track in ("accelerator", "sales"):
            where = "WHERE team_track = ?"
            params.append(team_track)

        prospects = [dict(r) for r in conn.execute(f"SELECT * FROM prospects {where}", params).fetchall()]
        stage_counts: Dict[str, int] = {}
        for p in prospects:
            st = p["pipeline_stage"]
            stage_counts[st] = stage_counts.get(st, 0) + 1

        pending_approvals = conn.execute("SELECT COUNT(*) FROM outreach_sequences WHERE status = 'draft_pending_approval'").fetchone()[0]
        sent_outreach = conn.execute("SELECT COUNT(*) FROM outreach_sequences WHERE status = 'sent'").fetchone()[0]
        pending_replies = conn.execute("SELECT COUNT(*) FROM conversation_messages WHERE direction = 'inbound' AND status = 'pending_review'").fetchone()[0]
        meetings_booked = conn.execute("SELECT COUNT(*) FROM meetings WHERE status = 'scheduled'").fetchone()[0]
        hubspot_synced = sum(1 for p in prospects if (p.get("hubspot_contact_id") or "").strip())
        logs = [dict(r) for r in conn.execute("SELECT * FROM agent_activity_logs ORDER BY id DESC LIMIT 18").fetchall()]
        campaigns = [dict(r) for r in conn.execute("SELECT * FROM campaigns ORDER BY id").fetchall()]
    finally:
        conn.close()

    hs_conn = hubspot_connector.test_hubspot_connection()
    return {
        "metrics": {
            "total_prospects": len(prospects),
            "pending_approvals": pending_approvals,
            "sent_outreach": sent_outreach,
            "pending_replies": pending_replies,
            "meetings_booked": meetings_booked,
            "hubspot_synced": hubspot_synced,
        },
        "stage_counts": stage_counts,
        "hubspot_status": hs_conn,
        "postgres_connected": db_store.is_postgres_enabled(),
        "campaigns": campaigns,
        "activity_logs": logs,
    }


@app.get("/api/prospects")
def list_prospects(
    team_track: str = Query("all"),
    stage: str = Query("all"),
    search: str = Query(""),
):
    conn = db_store.get_db()
    try:
        q = "SELECT * FROM prospects WHERE 1=1"
        params: List[Any] = []
        if team_track in ("accelerator", "sales"):
            q += " AND team_track = ?"
            params.append(team_track)
        if stage and stage != "all":
            q += " AND pipeline_stage = ?"
            params.append(stage)
        if search.strip():
            s = f"%{search.strip()}%"
            q += " AND (company_name LIKE ? OR domain LIKE ? OR contact_name LIKE ? OR email LIKE ? OR sector LIKE ? OR assigned_owner LIKE ?)"
            params.extend([s, s, s, s, s, s])
        q += " ORDER BY icp_score DESC, id DESC"
        rows = [dict(r) for r in conn.execute(q, params).fetchall()]
        for r in rows:
            try:
                r["episodic_memory"] = json.loads(r.get("episodic_memory_json") or "[]")
            except Exception:
                r["episodic_memory"] = []
    finally:
        conn.close()
    return {"total": len(rows), "prospects": rows}


@app.post("/api/prospects/discover")
def discover_prospects(req: DiscoverRequest):
    return sales_agents.run_prospector_agent(req.icp_query, req.team_track, req.target_count)


@app.post("/api/prospects/add")
def add_prospect_manual(req: AddProspectRequest):
    dom = re.sub(r"^https?://", "", req.domain.strip()).replace("www.", "").split("/")[0]
    dup = hubspot_connector.check_duplicate_in_hubspot(req.email, dom)
    if dup.get("duplicate"):
        raise HTTPException(status_code=409, detail=f"Duplicate guarded: {dup.get('reason')}")

    live_enrich = req.enrichment_summary.strip() or sales_agents._inspect_domain_live(dom)
    now_s = db_store.utc_now_str()
    tok = uuid.uuid4().hex[:12]
    track = "sales" if req.team_track == "sales" else "accelerator"
    mem = json.dumps([{"at": now_s, "agent": "Manual Entry + Enricher", "note": f"Added manually & passed HubSpot dedupe check. {live_enrich}"}])

    conn = db_store.get_db()
    try:
        camp = conn.execute("SELECT id FROM campaigns WHERE team_track = ? ORDER BY id LIMIT 1", (track,)).fetchone()
        cur = conn.execute(
            """
            INSERT INTO prospects (
                campaign_id, company_name, domain, contact_name, contact_role, email,
                linkedin_url, location, sector, team_track, icp_score, enrichment_summary,
                episodic_memory_json, pipeline_stage, assigned_owner, hubspot_sync_status,
                booking_token, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Qualified & Enriched', ?, 'Deduped (New to HubSpot)', ?, ?, ?)
            """,
            (
                camp["id"] if camp else None,
                req.company_name.strip(),
                dom,
                req.contact_name.strip(),
                req.contact_role.strip(),
                req.email.strip(),
                req.linkedin_url.strip(),
                req.location.strip(),
                req.sector.strip(),
                track,
                req.icp_score,
                live_enrich,
                mem,
                req.assigned_owner.strip(),
                tok,
                now_s,
                now_s,
            ),
        )
        pid = cur.lastrowid
        created = dict(conn.execute("SELECT * FROM prospects WHERE id = ?", (pid,)).fetchone())
        conn.commit()
    finally:
        conn.close()

    db_store.log_agent_activity("Prospector Agent", "manual_add", f"Added & enriched {created['company_name']} (HubSpot deduped).", prospect_id=pid)
    db_store.sync_snapshot_to_postgres()
    return {"status": "success", "prospect": created}


@app.post("/api/prospects/bulk-action")
def bulk_prospect_action(req: BulkProspectActionRequest):
    if not req.prospect_ids:
        raise HTTPException(status_code=400, detail="Select at least one prospect.")
    results = []
    for pid in req.prospect_ids:
        if req.action == "generate_sequences":
            seqs = sales_agents.run_outreach_writer_agent(pid, ["email", "linkedin", "whatsapp"])
            results.append({"prospect_id": pid, "generated": len(seqs)})
        elif req.action == "sync_hubspot":
            conn = db_store.get_db()
            try:
                p = conn.execute("SELECT * FROM prospects WHERE id = ?", (pid,)).fetchone()
            finally:
                conn.close()
            if p:
                results.append(hubspot_connector.sync_prospect_to_hubspot(dict(p)))
        elif req.action in ("pause", "resume"):
            conn = db_store.get_db()
            try:
                conn.execute(
                    "UPDATE prospects SET outreach_paused = ?, pause_reason = ?, updated_at = ? WHERE id = ?",
                    (1 if req.action == "pause" else 0, "Manually paused" if req.action == "pause" else "", db_store.utc_now_str(), pid),
                )
                conn.commit()
            finally:
                conn.close()
            results.append({"prospect_id": pid, "action": req.action})
    db_store.sync_snapshot_to_postgres()
    return {"status": "success", "processed": len(results), "results": results}


@app.get("/api/outbox")
def list_outbox(status: str = Query("all")):
    conn = db_store.get_db()
    try:
        q = """
            SELECT s.*, p.company_name, p.contact_name, p.contact_role, p.email, p.sector, p.team_track, p.outreach_paused, p.booking_token
            FROM outreach_sequences s
            JOIN prospects p ON p.id = s.prospect_id
        """
        params: List[Any] = []
        if status and status != "all":
            q += " WHERE s.status = ?"
            params.append(status)
        q += " ORDER BY CASE s.status WHEN 'draft_pending_approval' THEN 0 WHEN 'scheduled_followup' THEN 1 WHEN 'sent' THEN 2 ELSE 3 END, s.step_number ASC, s.id DESC"
        rows = [dict(r) for r in conn.execute(q, params).fetchall()]
    finally:
        conn.close()
    return {"total": len(rows), "sequences": rows}


@app.post("/api/outbox/generate")
def generate_outbox(req: GenerateOutboxRequest):
    seqs = sales_agents.run_outreach_writer_agent(req.prospect_id, req.channels)
    return {"status": "success", "created_count": len(seqs), "sequences": seqs}


@app.post("/api/outbox/update")
def update_outbox_draft(req: UpdateSequenceRequest):
    conn = db_store.get_db()
    try:
        row = conn.execute("SELECT * FROM outreach_sequences WHERE id = ?", (req.sequence_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Sequence not found.")
        subj = row["subject"] if req.subject is None else req.subject.strip()
        body = row["body"] if req.body is None else req.body.strip()
        conn.execute("UPDATE outreach_sequences SET subject = ?, body = ? WHERE id = ?", (subj, body, req.sequence_id))
        conn.commit()
    finally:
        conn.close()
    db_store.sync_snapshot_to_postgres()
    return {"status": "success"}


@app.post("/api/outbox/approve-send")
def approve_and_send(req: ApproveSequenceRequest):
    if not req.sequence_ids:
        raise HTTPException(status_code=400, detail="No sequence IDs selected.")
    sent = []
    errors = []
    for sid in req.sequence_ids:
        try:
            sent.append(sales_agents.approve_and_send_sequence(sid))
        except Exception as exc:
            errors.append({"sequence_id": sid, "error": str(exc)})
    return {"status": "success", "sent_count": len(sent), "sent": sent, "errors": errors}


@app.get("/api/inbox")
def list_inbox():
    conn = db_store.get_db()
    try:
        rows = [
            dict(r)
            for r in conn.execute(
                """
                SELECT m.*, p.company_name, p.contact_name, p.email, p.team_track, p.pipeline_stage, p.booking_token, p.assigned_owner
                FROM conversation_messages m
                JOIN prospects p ON p.id = m.prospect_id
                ORDER BY m.id DESC
                """
            ).fetchall()
        ]
    finally:
        conn.close()
    return {"total": len(rows), "messages": rows}


@app.post("/api/inbox/simulate-reply")
def simulate_or_ingest_reply(req: SimulateReplyRequest):
    return sales_agents.run_reply_triage_agent(req.prospect_id, req.channel, req.reply_text, req.subject)


@app.post("/api/inbox/send-reply")
def send_triage_reply(req: SendReplyRequest):
    conn = db_store.get_db()
    try:
        msg = conn.execute("SELECT * FROM conversation_messages WHERE id = ?", (req.message_id,)).fetchone()
        if not msg:
            raise HTTPException(status_code=404, detail="Conversation message not found.")
        prospect = dict(conn.execute("SELECT * FROM prospects WHERE id = ?", (msg["prospect_id"],)).fetchone())
    finally:
        conn.close()

    dispatch_res = tools_connector.dispatch_outbound_message(prospect, msg["channel"], f"Re: {msg['subject']}", req.reply_text)
    now_s = db_store.utc_now_str()
    conn = db_store.get_db()
    try:
        conn.execute("UPDATE conversation_messages SET status = 'replied' WHERE id = ?", (req.message_id,))
        conn.execute(
            "INSERT INTO conversation_messages (prospect_id, direction, channel, sender_label, subject, body, ai_intent, status, created_at) VALUES (?, 'outbound', ?, ?, ?, ?, 'triage_reply', 'sent', ?)",
            (prospect["id"], msg["channel"], prospect["assigned_owner"], f"Re: {msg['subject']}", req.reply_text, now_s),
        )
        conn.commit()
    finally:
        conn.close()

    hubspot_connector.sync_prospect_to_hubspot(prospect)
    db_store.log_agent_activity("Reply Triage Agent", "send_reply", f"Sent AI-assisted reply to {prospect['company_name']} via {msg['channel']}.", prospect_id=prospect["id"])
    db_store.sync_snapshot_to_postgres()
    return {"status": "success", "dispatch": dispatch_res}


@app.get("/api/meetings")
def list_meetings():
    conn = db_store.get_db()
    try:
        rows = [dict(r) for r in conn.execute("SELECT * FROM meetings ORDER BY slot_start ASC, id DESC").fetchall()]
        prospects = [dict(r) for r in conn.execute("SELECT id, company_name, contact_name, email, assigned_owner, booking_token, pipeline_stage FROM prospects ORDER BY icp_score DESC").fetchall()]
    finally:
        conn.close()
    slots = tools_connector.generate_uk_booking_slots()
    return {"meetings": rows, "slots": slots, "prospects": prospects}


@app.post("/api/meetings/book")
def book_meeting(req: BookMeetingRequest):
    return sales_agents.run_meeting_booker_agent(req.prospect_id, req.slot_start, req.host_owner, req.notes)


@app.post("/api/agents/run-cycle")
def run_agent_cycle(team_track: str = Query("all")):
    return sales_agents.run_full_autonomous_cycle(team_track)


@app.get("/api/hubspot/status")
def get_hubspot_status():
    conn = db_store.get_db()
    try:
        synced_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT id, company_name, contact_name, email, team_track, pipeline_stage, hubspot_contact_id, hubspot_deal_id, hubspot_sync_status, hubspot_last_synced_at FROM prospects ORDER BY updated_at DESC"
            ).fetchall()
        ]
    finally:
        conn.close()
    return {"connection": hubspot_connector.test_hubspot_connection(), "records": synced_rows}


@app.post("/api/hubspot/sync-all")
def sync_all_hubspot():
    conn = db_store.get_db()
    try:
        prospects = [dict(r) for r in conn.execute("SELECT * FROM prospects").fetchall()]
    finally:
        conn.close()
    results = [hubspot_connector.sync_prospect_to_hubspot(p) for p in prospects]
    db_store.sync_snapshot_to_postgres()
    return {"status": "success", "synced_count": len(results)}


@app.get("/api/integrations")
def list_integrations():
    conn = db_store.get_db()
    try:
        rows = []
        for r in conn.execute("SELECT key, label, category, provider_name, status, endpoint_url, secret_masked, settings_json, last_tested_at, updated_at FROM integrations_config ORDER BY key").fetchall():
            d = dict(r)
            try:
                d["settings"] = json.loads(d.get("settings_json") or "{}")
            except Exception:
                d["settings"] = {}
            rows.append(d)
    finally:
        conn.close()
    return {"integrations": rows}


@app.post("/api/integrations/save")
def save_integration(req: SaveIntegrationRequest):
    conn = db_store.get_db()
    try:
        row = conn.execute("SELECT * FROM integrations_config WHERE key = ?", (req.key,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Integration key not found.")
        curr = dict(row)
        prov = curr["provider_name"] if req.provider_name is None else req.provider_name.strip()
        ep = curr["endpoint_url"] if req.endpoint_url is None else req.endpoint_url.strip()
        sec_val = curr["secret_value"]
        sec_mask = curr["secret_masked"]
        if req.secret_value is not None and req.secret_value.strip():
            sec_val = req.secret_value.strip()
            sec_mask = db_store.mask_secret(sec_val)
        settings = json.loads(curr.get("settings_json") or "{}")
        if req.settings:
            settings.update(req.settings)
        new_status = "configured" if sec_val else curr["status"]
        now_s = db_store.utc_now_str()
        conn.execute(
            """
            UPDATE integrations_config
            SET provider_name = ?, endpoint_url = ?, secret_value = ?, secret_masked = ?,
                settings_json = ?, status = ?, last_tested_at = ?, updated_at = ?
            WHERE key = ?
            """,
            (prov, ep, sec_val, sec_mask, json.dumps(settings), new_status, now_s, now_s, req.key),
        )
        conn.commit()
    finally:
        conn.close()

    if req.key == "hubspot":
        test_res = hubspot_connector.test_hubspot_connection()
        conn = db_store.get_db()
        try:
            conn.execute(
                "UPDATE integrations_config SET status = ? WHERE key = 'hubspot'",
                ("connected_live" if test_res.get("connected") else ("sandbox_ready" if test_res.get("mode") == "sandbox_preview" else "auth_error"),),
            )
            conn.commit()
        finally:
            conn.close()
    db_store.sync_snapshot_to_postgres()
    return {"status": "success"}
