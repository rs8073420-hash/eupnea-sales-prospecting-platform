"""
Project 5: Eupnea Growth & Partnerships Desk
Connects directly to Eupnea Accelerator Portal, Investor Discovery, and HubSpot CRM
with permanent PostgreSQL SQL storage, multi-facet search/filters, real contact extraction,
outreach queue, reply triage, and UK meeting scheduling (/book/<token>).
"""

import csv
import io
import json
import os
import re
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, Response
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

import db_store
from agents import sales_agents
from integrations import eupnea_sync, hubspot_connector, tools_connector

BASE_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

app = FastAPI(
    title="Eupnea Growth & Partnerships Desk",
    version="2.0.0",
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


def _startup_bootstrap() -> None:
    db_store.init_schema()
    db_store.ensure_default_campaigns_and_integrations()
    if os.environ.get("SKIP_STARTUP_SYNC") == "1":
        return
    db = db_store.get_db()
    try:
        cnt = int((db.query_one("SELECT COUNT(*) AS c FROM prospects") or {}).get("c") or 0)
    finally:
        db.close()
    if cnt == 0:
        def _bg_initial_portal_sync():
            try:
                eupnea_sync.sync_from_eupnea_portal(qualification_filter="Qualified", limit=50, min_score=0)
                eupnea_sync.sync_from_eupnea_portal(qualification_filter="all", limit=50, min_score=75)
            except Exception as exc:
                db_store.log_activity("Startup Sync", "portal_sync", f"Initial sync deferred: {str(exc)[:100]}", status="warning")

        threading.Thread(target=_bg_initial_portal_sync, daemon=True).start()


@app.on_event("startup")
def on_startup():
    _startup_bootstrap()


_startup_bootstrap()


def _render_html(template_name: str, request: Request, **ctx: Any) -> HTMLResponse:
    html = templates.get_template(template_name).render({"request": request, **ctx})
    return HTMLResponse(html)


class PortalSyncRequest(BaseModel):
    qualification_filter: str = "all"
    limit: int = Field(default=100, ge=1, le=250)
    min_score: int = Field(default=50, ge=0, le=100)
    only_created_profiles: bool = False


class AddProspectRequest(BaseModel):
    company_name: str
    domain: str
    contact_name: str = ""
    contact_role: str = "Founder & CEO"
    email: str = ""
    linkedin_url: str = ""
    location: str = "UK / Global"
    sector: str = "B2B SaaS"
    team_track: str = "sales"
    fit_score: int = Field(default=85, ge=0, le=100)
    enrichment_summary: str = ""
    assigned_owner: str = "Panagiotis Dimitrelis"
    listing_method: str = "Email enquiry"


class CsvImportRequest(BaseModel):
    csv_text: str
    team_track: str = "sales"
    assigned_owner: str = "Panagiotis Dimitrelis"


class GenerateOutboxRequest(BaseModel):
    prospect_id: int
    channels: List[str] = ["email", "linkedin"]


class UpdateSequenceRequest(BaseModel):
    sequence_id: int
    subject: Optional[str] = None
    body: Optional[str] = None


class ApproveSequenceRequest(BaseModel):
    sequence_ids: List[int]


class LogReplyRequest(BaseModel):
    prospect_id: int
    channel: str = "email"
    subject: str = "Re: Intro"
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
    action: str  # "generate_sequences", "scan_contacts", "sync_hubspot", "pause", "resume"


class UpdateProspectRequest(BaseModel):
    contact_name: Optional[str] = None
    contact_role: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    linkedin_url: Optional[str] = None
    assigned_owner: Optional[str] = None
    team_track: Optional[str] = None
    pipeline_stage: Optional[str] = None
    enrichment_summary: Optional[str] = None
    listing_method: Optional[str] = None
    outreach_paused: Optional[bool] = None
    pause_reason: Optional[str] = None


class SaveCampaignRequest(BaseModel):
    id: Optional[int] = None
    name: str
    team_track: str = "accelerator"
    icp_description: str = ""
    approval_mode: str = "human_approval"
    daily_limit: int = Field(default=50, ge=5, le=250)
    sender_name: str = "Panagiotis Dimitrelis"
    sender_email: str = ""
    follow_up_cadence: str = "Day 0 Intro · Day 2 LinkedIn · Day 5 Follow-up · Day 9 Final Check-in"
    channels: List[str] = ["email", "linkedin", "whatsapp"]
    auto_pause_on_reply: bool = True
    playbook_notes: str = ""
    status: str = "active"


class RedraftSequenceRequest(BaseModel):
    sequence_id: int
    tone: str = "consultative"
    custom_angle: str = ""


class RunPipelineRequest(BaseModel):
    channels: List[str] = ["email", "linkedin", "whatsapp"]


@app.get("/favicon.ico")
def favicon():
    return Response(status_code=204)


@app.api_route("/", methods=["GET", "HEAD"], response_class=HTMLResponse)
def index(request: Request):
    return _render_html("sales_platform.html", request)


@app.get("/book/{booking_token}", response_class=HTMLResponse)
def public_booking_page(request: Request, booking_token: str):
    db = db_store.get_db()
    try:
        p = db.query_one("SELECT * FROM prospects WHERE booking_token = ?", (booking_token,))
    finally:
        db.close()
    if not p:
        return HTMLResponse("<h2>Booking link not found or expired.</h2>", status_code=404)
    slots = tools_connector.generate_uk_booking_slots()
    return _render_html("book_meeting.html", request, prospect=p, slots=slots, token=booking_token)


@app.post("/api/public/book/{booking_token}")
def submit_public_booking(booking_token: str, payload: Dict[str, Any]):
    slot_start = (payload.get("slot_start") or "").strip()
    notes = (payload.get("notes") or "").strip()
    if not slot_start:
        raise HTTPException(status_code=400, detail="Please choose a meeting slot.")
    db = db_store.get_db()
    try:
        p = db.query_one("SELECT * FROM prospects WHERE booking_token = ?", (booking_token,))
    finally:
        db.close()
    if not p:
        raise HTTPException(status_code=404, detail="Invalid booking link.")
    res = sales_agents.book_meeting(p["id"], slot_start, host_owner=p["assigned_owner"], notes=notes)
    return {"status": "booked", "meeting": res["meeting"]}


@app.get("/api/system/storage")
def storage_status():
    return db_store.get_storage_info()


@app.get("/api/overview")
def get_overview(team_track: str = Query("all")):
    db = db_store.get_db()
    try:
        where = ""
        params: List[Any] = []
        if team_track in ("accelerator", "sales"):
            where = "WHERE team_track = ?"
            params.append(team_track)
        prospects = db.query_all(
            f"SELECT id, company_name, domain, team_track, pipeline_stage, portal_qualification_status, source_system, email, fit_score, assigned_owner, hubspot_contact_id FROM prospects {where}",
            params,
        )
        all_prospects = db.query_all("SELECT id, team_track, pipeline_stage, portal_qualification_status, email, hubspot_contact_id FROM prospects")

        stage_counts: Dict[str, int] = {}
        qual_counts: Dict[str, int] = {}
        source_counts: Dict[str, int] = {}
        for p in prospects:
            st = p["pipeline_stage"]
            stage_counts[st] = stage_counts.get(st, 0) + 1
            ql = p["portal_qualification_status"] or "Under Review"
            qual_counts[ql] = qual_counts.get(ql, 0) + 1
            sr = p["source_system"] or "manual"
            source_counts[sr] = source_counts.get(sr, 0) + 1

        def _track_stats(tr: str) -> Dict[str, int]:
            sub = [r for r in all_prospects if r.get("team_track") == tr]
            return {
                "total": len(sub),
                "qualified": sum(1 for r in sub if r.get("portal_qualification_status") == "Qualified"),
                "with_email": sum(1 for r in sub if (r.get("email") or "").strip()),
                "active_outreach": sum(1 for r in sub if r.get("pipeline_stage") in ("Outreach Drafted", "Outreach Active")),
                "replied": sum(1 for r in sub if r.get("pipeline_stage") == "Replied"),
                "booked": sum(1 for r in sub if r.get("pipeline_stage") == "Meeting Booked"),
                "hubspot_synced": sum(1 for r in sub if (r.get("hubspot_contact_id") or "").strip()),
            }

        track_breakdown = {
            "accelerator": _track_stats("accelerator"),
            "sales": _track_stats("sales"),
        }

        all_seqs = db.query_all("SELECT id, prospect_id, status FROM outreach_sequences")
        seq_pids = {int(s["prospect_id"]) for s in all_seqs}
        pending_drafts_rows = db.query_all(
            """
            SELECT s.id, s.prospect_id, s.channel, s.step_number, s.subject, p.company_name, p.email
            FROM outreach_sequences s
            JOIN prospects p ON p.id = s.prospect_id
            WHERE s.status IN ('draft_pending_approval', 'scheduled_followup')
            ORDER BY s.id DESC LIMIT 6
            """
        )
        pending_replies_rows = db.query_all(
            """
            SELECT m.id, m.prospect_id, m.channel, m.reply_intent, m.intent_confidence, p.company_name
            FROM conversation_messages m
            JOIN prospects p ON p.id = m.prospect_id
            WHERE m.direction = 'inbound' AND m.status = 'pending_review'
            ORDER BY m.id DESC LIMIT 6
            """
        )
        upcoming_meetings_rows = db.query_all(
            "SELECT id, prospect_id, company_name, slot_start, host_owner, meeting_link FROM meetings WHERE status = 'scheduled' ORDER BY slot_start ASC LIMIT 6"
        )

        ready_to_draft = [
            {"id": p["id"], "company_name": p["company_name"], "domain": p["domain"], "fit_score": p["fit_score"], "email": p["email"]}
            for p in prospects
            if p.get("portal_qualification_status") == "Qualified" and int(p["id"]) not in seq_pids
        ][:6]
        missing_email_qualified = [
            {"id": p["id"], "company_name": p["company_name"], "domain": p["domain"], "fit_score": p["fit_score"]}
            for p in prospects
            if p.get("portal_qualification_status") == "Qualified" and not (p.get("email") or "").strip()
        ][:6]

        pending_approvals = int((db.query_one("SELECT COUNT(*) AS c FROM outreach_sequences WHERE status = 'draft_pending_approval'") or {}).get("c") or 0)
        scheduled_followups = int((db.query_one("SELECT COUNT(*) AS c FROM outreach_sequences WHERE status = 'scheduled_followup'") or {}).get("c") or 0)
        sent_outreach = int((db.query_one("SELECT COUNT(*) AS c FROM outreach_sequences WHERE status = 'sent'") or {}).get("c") or 0)
        pending_replies = int((db.query_one("SELECT COUNT(*) AS c FROM conversation_messages WHERE direction = 'inbound' AND status = 'pending_review'") or {}).get("c") or 0)
        total_replies = int((db.query_one("SELECT COUNT(*) AS c FROM conversation_messages WHERE direction = 'inbound'") or {}).get("c") or 0)
        meetings_booked = int((db.query_one("SELECT COUNT(*) AS c FROM meetings WHERE status = 'scheduled'") or {}).get("c") or 0)
        campaigns_count = int((db.query_one("SELECT COUNT(*) AS c FROM campaigns WHERE status = 'active'") or {}).get("c") or 0)
        integrations_summary = db.query_all("SELECT key, label, provider_name, status FROM integrations_config ORDER BY key")
        hubspot_synced = sum(1 for p in prospects if (p.get("hubspot_contact_id") or "").strip())
        with_email = sum(1 for p in prospects if (p.get("email") or "").strip())
        logs = db.query_all("SELECT * FROM activity_logs ORDER BY id DESC LIMIT 25")
    finally:
        db.close()

    return {
        "metrics": {
            "total_prospects": len(prospects),
            "qualified_count": qual_counts.get("Qualified", 0),
            "with_email": with_email,
            "pending_approvals": pending_approvals,
            "scheduled_followups": scheduled_followups,
            "sent_outreach": sent_outreach,
            "pending_replies": pending_replies,
            "total_replies": total_replies,
            "meetings_booked": meetings_booked,
            "hubspot_synced": hubspot_synced,
            "active_campaigns": campaigns_count,
        },
        "stage_counts": stage_counts,
        "qualification_counts": qual_counts,
        "source_counts": source_counts,
        "track_breakdown": track_breakdown,
        "action_queue": {
            "pending_drafts": pending_drafts_rows,
            "pending_replies": pending_replies_rows,
            "upcoming_meetings": upcoming_meetings_rows,
            "ready_to_draft": ready_to_draft,
            "missing_email_qualified": missing_email_qualified,
        },
        "integrations_summary": integrations_summary,
        "hubspot_status": hubspot_connector.test_hubspot_connection(),
        "storage": db_store.get_storage_info(),
        "activity_logs": logs,
    }


@app.get("/api/prospects")
def list_prospects(
    search: str = Query(""),
    source_system: str = Query("all"),
    team_track: str = Query("all"),
    portal_qualification: str = Query("all"),
    stage: str = Query("all"),
    listing_method: str = Query("all"),
    owner: str = Query("all"),
    contact_ready: str = Query("all"),
    min_score: int = Query(0),
    sort_by: str = Query("score_desc"),
    page: int = Query(1, ge=1),
    limit: int = Query(25, ge=1, le=250),
):
    db = db_store.get_db()
    try:
        all_rows = db.query_all("SELECT * FROM prospects")
        seq_rows = db.query_all("SELECT prospect_id, status FROM outreach_sequences")
        msg_rows = db.query_all("SELECT prospect_id, direction FROM conversation_messages")
        mtg_rows = db.query_all("SELECT prospect_id, status FROM meetings")
    finally:
        db.close()

    seq_stats: Dict[int, Dict[str, int]] = {}
    for s in seq_rows:
        pid = int(s["prospect_id"])
        st = seq_stats.setdefault(pid, {"total": 0, "pending": 0, "sent": 0})
        st["total"] += 1
        if s["status"] in ("draft_pending_approval", "scheduled_followup"):
            st["pending"] += 1
        elif s["status"] == "sent":
            st["sent"] += 1

    msg_stats: Dict[int, int] = {}
    for m in msg_rows:
        if m.get("direction") == "inbound":
            pid = int(m["prospect_id"])
            msg_stats[pid] = msg_stats.get(pid, 0) + 1

    mtg_stats: Dict[int, int] = {}
    for mt in mtg_rows:
        if mt.get("status") == "scheduled":
            pid = int(mt["prospect_id"])
            mtg_stats[pid] = mtg_stats.get(pid, 0) + 1

    # Compute facet counts across full dataset first
    facets = {
        "total_all": len(all_rows),
        "sources": {},
        "qualifications": {},
        "stages": {},
        "owners": sorted({(r.get("assigned_owner") or "").strip() for r in all_rows if (r.get("assigned_owner") or "").strip()}),
        "listing_methods": sorted({(r.get("listing_method") or "").strip() for r in all_rows if (r.get("listing_method") or "").strip()}),
    }
    for r in all_rows:
        sr = r.get("source_system") or "manual"
        facets["sources"][sr] = facets["sources"].get(sr, 0) + 1
        ql = r.get("portal_qualification_status") or "Under Review"
        facets["qualifications"][ql] = facets["qualifications"].get(ql, 0) + 1
        st = r.get("pipeline_stage") or "New Synced"
        facets["stages"][st] = facets["stages"].get(st, 0) + 1

    # Filter & rank cleanly
    q_low = search.strip().lower()
    filtered = []
    for r in all_rows:
        if source_system != "all" and r.get("source_system") != source_system:
            continue
        if team_track in ("accelerator", "sales") and r.get("team_track") != team_track:
            continue
        if portal_qualification != "all" and (r.get("portal_qualification_status") or "Under Review") != portal_qualification:
            continue
        if stage != "all" and r.get("pipeline_stage") != stage:
            continue
        if listing_method != "all" and (r.get("listing_method") or "") != listing_method:
            continue
        if owner == "__unassigned__" and (r.get("assigned_owner") or "").strip() != "":
            continue
        elif owner not in ("all", "__unassigned__") and (r.get("assigned_owner") or "").strip() != owner:
            continue
        if contact_ready == "has_email" and not (r.get("email") or "").strip():
            continue
        elif contact_ready == "form_only" and (r.get("email") or "").strip():
            continue
        elif contact_ready == "hubspot_synced" and not (r.get("hubspot_contact_id") or "").strip():
            continue
        elif contact_ready == "not_synced" and (r.get("hubspot_contact_id") or "").strip():
            continue
        if int(r.get("fit_score") or 0) < min_score:
            continue

        rel = 0
        if q_low:
            name_l = (r.get("company_name") or "").lower()
            dom_l = (r.get("domain") or "").lower()
            hay = " ".join([
                name_l, dom_l, (r.get("contact_name") or "").lower(), (r.get("email") or "").lower(),
                (r.get("sector") or "").lower(), (r.get("assigned_owner") or "").lower(),
                (r.get("enrichment_summary") or "").lower(), (r.get("hubspot_contact_id") or "").lower(),
                (r.get("external_id") or "").lower(),
            ])
            tokens = [t for t in q_low.split() if t]
            if not all(t in hay for t in tokens):
                continue
            if name_l.startswith(q_low) or dom_l.startswith(q_low):
                rel = 3
            elif q_low in name_l or q_low in dom_l:
                rel = 2
            else:
                rel = 1
        r_copy = dict(r)
        r_copy["_rel"] = rel
        try:
            r_copy["timeline"] = json.loads(r.get("notes_timeline_json") or "[]")
        except Exception:
            r_copy["timeline"] = []
        filtered.append(r_copy)

    if q_low:
        filtered.sort(key=lambda x: (-x["_rel"], -int(x.get("fit_score") or 0), -int(x["id"])))
    elif sort_by == "name_asc":
        filtered.sort(key=lambda x: (x.get("company_name") or "").lower())
    elif sort_by == "updated_desc":
        filtered.sort(key=lambda x: (x.get("updated_at") or "", int(x["id"])), reverse=True)
    elif sort_by == "newest_desc":
        filtered.sort(key=lambda x: int(x["id"]), reverse=True)
    else:
        filtered.sort(key=lambda x: (-int(x.get("fit_score") or 0), -int(x["id"])))

    total = len(filtered)
    start = (page - 1) * limit
    page_items = filtered[start:start + limit]
    for it in page_items:
        it.pop("_rel", None)
        pid = int(it["id"])
        sst = seq_stats.get(pid, {"total": 0, "pending": 0, "sent": 0})
        it["seq_total"] = sst["total"]
        it["seq_pending"] = sst["pending"]
        it["seq_sent"] = sst["sent"]
        it["inbound_replies_count"] = msg_stats.get(pid, 0)
        it["meetings_count"] = mtg_stats.get(pid, 0)

    return {
        "total": total,
        "page": page,
        "limit": limit,
        "total_pages": max(1, (total + limit - 1) // limit),
        "facets": facets,
        "prospects": page_items,
    }


@app.post("/api/sync/eupnea-portal")
def sync_portal_endpoint(req: PortalSyncRequest):
    try:
        return eupnea_sync.sync_from_eupnea_portal(
            qualification_filter=req.qualification_filter,
            limit=req.limit,
            min_score=req.min_score,
            only_created_profiles=req.only_created_profiles,
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Could not reach Eupnea Accelerator Portal: {exc}")


@app.post("/api/sync/investor-discovery")
def sync_investor_endpoint(limit: int = Query(40, ge=1, le=100)):
    try:
        return eupnea_sync.sync_from_investor_discovery(limit=limit)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Could not reach Investor Discovery: {exc}")


@app.post("/api/sync/hubspot-pull")
def sync_hubspot_pull():
    return hubspot_connector.pull_contacts_from_hubspot(limit=30)


@app.get("/api/prospects/{prospect_id}/full")
def get_prospect_full(prospect_id: int):
    db = db_store.get_db()
    try:
        prospect = db.query_one("SELECT * FROM prospects WHERE id = ?", (prospect_id,))
        if not prospect:
            raise HTTPException(status_code=404, detail="Prospect not found")
        sequences = db.query_all("SELECT * FROM outreach_sequences WHERE prospect_id = ? ORDER BY step_number ASC, id DESC", (prospect_id,))
        messages = db.query_all("SELECT * FROM conversation_messages WHERE prospect_id = ? ORDER BY id DESC", (prospect_id,))
        meetings = db.query_all("SELECT * FROM meetings WHERE prospect_id = ? ORDER BY slot_start ASC", (prospect_id,))
    finally:
        db.close()
    try:
        prospect["timeline"] = json.loads(prospect.get("notes_timeline_json") or "[]")
    except Exception:
        prospect["timeline"] = []
    return {
        "prospect": prospect,
        "sequences": sequences,
        "messages": messages,
        "meetings": meetings,
        "slots": tools_connector.generate_uk_booking_slots()[:8],
    }


@app.post("/api/prospects/{prospect_id}/update")
def update_prospect_endpoint(prospect_id: int, req: UpdateProspectRequest):
    try:
        updated = sales_agents.update_prospect_details(prospect_id, req.model_dump(exclude_unset=True))
        return {"status": "success", "prospect": updated}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.post("/api/prospects/bulk-scan")
def bulk_scan_missing_contacts(limit: int = Query(8, ge=1, le=15)):
    db = db_store.get_db()
    try:
        rows = db.query_all(
            "SELECT id FROM prospects WHERE COALESCE(email, '') = '' ORDER BY fit_score DESC, id ASC LIMIT ?",
            (limit,),
        )
    finally:
        db.close()
    pids = [int(r["id"]) for r in rows]
    if not pids:
        return {"scanned": 0, "emails_found": 0}
    results = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(sales_agents.enrich_prospect_contact, pids))
    found = sum(1 for res in results if (res.get("scan") or {}).get("email"))
    return {"scanned": len(results), "emails_found": found}


@app.post("/api/prospects/{prospect_id}/scan-contact")
def scan_prospect_contact(prospect_id: int):
    try:
        return sales_agents.enrich_prospect_contact(prospect_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.post("/api/prospects/add")
def add_prospect_manual(req: AddProspectRequest):
    dom = re.sub(r"^https?://", "", req.domain.strip()).replace("www.", "").split("/")[0]
    dup = hubspot_connector.check_duplicate_in_hubspot(req.email, dom)
    if dup.get("duplicate"):
        raise HTTPException(status_code=409, detail=f"Duplicate guarded: {dup.get('reason')}")

    website_url = f"https://{dom}"
    scan = eupnea_sync.scan_live_website_contact(website_url) if not req.enrichment_summary.strip() else {}
    real_email = req.email.strip() or (scan.get("email") or "").strip()
    enrich = req.enrichment_summary.strip() or (f"Live site HTTP {scan.get('http_status')}: {scan.get('page_title') or dom}" if scan else "")
    now_s = db_store.utc_now_str()
    tok = uuid.uuid4().hex[:12]
    track = "sales" if req.team_track == "sales" else "accelerator"
    timeline = json.dumps([{"at": now_s, "actor": "Manual Entry", "note": f"Added directly & checked against HubSpot duplicates."}])

    db = db_store.get_db()
    try:
        camp = db.query_one("SELECT id FROM campaigns WHERE team_track = ? ORDER BY id LIMIT 1", (track,))
        pid = db.insert(
            """
            INSERT INTO prospects (
                source_system, campaign_id, company_name, domain, website_url, form_url,
                contact_name, contact_role, email, linkedin_url, location, sector,
                team_track, fit_score, portal_qualification_status, listing_method,
                enrichment_summary, notes_timeline_json, pipeline_stage, assigned_owner,
                hubspot_sync_status, booking_token, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "manual", camp["id"] if camp else None, req.company_name.strip(), dom, website_url, website_url,
                req.contact_name.strip(), req.contact_role.strip(), real_email, req.linkedin_url.strip(),
                req.location.strip(), req.sector.strip(), track, req.fit_score, "Qualified", req.listing_method.strip(),
                enrich, timeline, "Contact Verified" if real_email else "Qualified", req.assigned_owner.strip(),
                "Not Synced", tok, now_s, now_s,
            ),
        )
        created = db.query_one("SELECT * FROM prospects WHERE id = ?", (pid,))
        db.commit()
    finally:
        db.close()

    db_store.log_activity("Manual Entry", "manual_add", f"Added {created['company_name']} ({dom}).", prospect_id=pid)
    return {"status": "success", "prospect": created}


@app.post("/api/prospects/import-csv")
def import_prospects_csv(req: CsvImportRequest):
    reader = csv.DictReader(io.StringIO(req.csv_text.strip()))
    added = 0
    skipped = 0
    now_s = db_store.utc_now_str()
    track = "sales" if req.team_track == "sales" else "accelerator"
    db = db_store.get_db()
    try:
        camp = db.query_one("SELECT id FROM campaigns WHERE team_track = ? ORDER BY id LIMIT 1", (track,))
        camp_id = camp["id"] if camp else None
        for row in reader:
            norm = {str(k).strip().lower(): str(v or "").strip() for k, v in row.items()}
            comp = norm.get("company") or norm.get("company_name") or norm.get("name") or ""
            dom = re.sub(r"^https?://", "", (norm.get("domain") or norm.get("website") or "")).replace("www.", "").split("/")[0]
            email = norm.get("email") or ""
            if not dom and "@" in email:
                dom = email.split("@")[-1].lower()
            if not comp or not dom:
                skipped += 1
                continue
            dup = hubspot_connector.check_duplicate_in_hubspot(email, dom)
            if dup.get("duplicate"):
                skipped += 1
                continue
            tok = uuid.uuid4().hex[:12]
            db.insert(
                """
                INSERT INTO prospects (
                    source_system, campaign_id, company_name, domain, website_url, form_url,
                    contact_name, contact_role, email, sector, team_track, fit_score,
                    portal_qualification_status, listing_method, pipeline_stage, assigned_owner,
                    hubspot_sync_status, booking_token, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "csv_import", camp_id, comp, dom, f"https://{dom}", f"https://{dom}",
                    norm.get("contact") or norm.get("contact_name") or "", norm.get("role") or "Decision Maker",
                    email, norm.get("sector") or "B2B", track, 82, "Qualified", "Email enquiry",
                    "Contact Verified" if email else "Qualified", norm.get("owner") or req.assigned_owner,
                    "Not Synced", tok, now_s, now_s,
                ),
            )
            added += 1
        db.commit()
    finally:
        db.close()
    db_store.log_activity("CSV Import", "csv_import", f"Imported {added} CSV prospects (skipped {skipped} duplicates/incomplete rows).")
    return {"added": added, "skipped": skipped}


@app.post("/api/prospects/bulk-action")
def bulk_prospect_action(req: BulkProspectActionRequest):
    if not req.prospect_ids:
        raise HTTPException(status_code=400, detail="Select at least one organization.")
    results = []
    for pid in req.prospect_ids:
        if req.action == "generate_sequences":
            seqs = sales_agents.generate_outreach_sequence(pid, ["email", "linkedin"])
            results.append({"prospect_id": pid, "generated": len(seqs)})
        elif req.action == "scan_contacts":
            results.append(sales_agents.enrich_prospect_contact(pid))
        elif req.action == "sync_hubspot":
            db = db_store.get_db()
            try:
                p = db.query_one("SELECT * FROM prospects WHERE id = ?", (pid,))
            finally:
                db.close()
            if p:
                results.append(hubspot_connector.sync_prospect_to_hubspot(p))
        elif req.action in ("pause", "resume"):
            db = db_store.get_db()
            try:
                db.execute(
                    "UPDATE prospects SET outreach_paused = ?, pause_reason = ?, updated_at = ? WHERE id = ?",
                    (1 if req.action == "pause" else 0, "Paused by team" if req.action == "pause" else "", db_store.utc_now_str(), pid),
                )
                db.commit()
            finally:
                db.close()
            results.append({"prospect_id": pid, "action": req.action})
    return {"status": "success", "processed": len(results)}


@app.get("/api/outbox")
def list_outbox(status: str = Query("all"), channel: str = Query("all"), search: str = Query("")):
    db = db_store.get_db()
    try:
        rows = db.query_all(
            """
            SELECT s.*, p.company_name, p.contact_name, p.email, p.form_url, p.website_url,
                   p.sector, p.team_track, p.outreach_paused, p.booking_token
            FROM outreach_sequences s
            JOIN prospects p ON p.id = s.prospect_id
            ORDER BY CASE s.status WHEN 'draft_pending_approval' THEN 0 WHEN 'scheduled_followup' THEN 1 WHEN 'sent' THEN 2 ELSE 3 END, s.step_number ASC, s.id DESC
            """
        )
    finally:
        db.close()

    q_low = search.strip().lower()
    out = []
    for r in rows:
        if status != "all" and r.get("status") != status:
            continue
        if channel != "all" and r.get("channel") != channel:
            continue
        if q_low:
            hay = f"{r.get('company_name','')} {r.get('email','')} {r.get('subject','')} {r.get('body','')}".lower()
            if q_low not in hay:
                continue
        out.append(r)
    return {"total": len(out), "sequences": out}


@app.post("/api/outbox/generate")
def generate_outbox(req: GenerateOutboxRequest):
    seqs = sales_agents.generate_outreach_sequence(req.prospect_id, req.channels)
    return {"status": "success", "created_count": len(seqs), "sequences": seqs}


@app.post("/api/outbox/update")
def update_outbox_draft(req: UpdateSequenceRequest):
    db = db_store.get_db()
    try:
        row = db.query_one("SELECT * FROM outreach_sequences WHERE id = ?", (req.sequence_id,))
        if not row:
            raise HTTPException(status_code=404, detail="Sequence not found.")
        subj = row["subject"] if req.subject is None else req.subject.strip()
        body = row["body"] if req.body is None else req.body.strip()
        db.execute("UPDATE outreach_sequences SET subject = ?, body = ? WHERE id = ?", (subj, body, req.sequence_id))
        db.commit()
    finally:
        db.close()
    return {"status": "success"}


@app.post("/api/outbox/approve-send")
def approve_and_send(req: ApproveSequenceRequest):
    if not req.sequence_ids:
        raise HTTPException(status_code=400, detail="Select at least one step.")
    sent, errors = [], []
    for sid in req.sequence_ids:
        try:
            sent.append(sales_agents.approve_and_send_sequence(sid))
        except Exception as exc:
            errors.append({"sequence_id": sid, "error": str(exc)})
    return {"status": "success", "sent_count": len(sent), "sent": sent, "errors": errors}


@app.get("/api/inbox")
def list_inbox(search: str = Query(""), intent: str = Query("all"), channel: str = Query("all")):
    db = db_store.get_db()
    try:
        rows = db.query_all(
            """
            SELECT m.*, p.company_name, p.contact_name, p.email, p.team_track, p.pipeline_stage, p.booking_token, p.assigned_owner
            FROM conversation_messages m
            JOIN prospects p ON p.id = m.prospect_id
            ORDER BY m.id DESC
            """
        )
    finally:
        db.close()

    q_low = search.strip().lower()
    out = []
    for r in rows:
        if intent != "all" and (r.get("reply_intent") or "") != intent:
            continue
        if channel != "all" and r.get("channel") != channel:
            continue
        if q_low:
            hay = f"{r.get('company_name','')} {r.get('sender_label','')} {r.get('subject','')} {r.get('body','')}".lower()
            if q_low not in hay:
                continue
        out.append(r)
    return {"total": len(out), "messages": out}


@app.post("/api/inbox/log-reply")
def log_reply(req: LogReplyRequest):
    return sales_agents.log_and_triage_reply(req.prospect_id, req.channel, req.reply_text, req.subject)


@app.post("/api/inbox/send-reply")
def send_reply(req: SendReplyRequest):
    db = db_store.get_db()
    try:
        msg = db.query_one("SELECT * FROM conversation_messages WHERE id = ?", (req.message_id,))
        if not msg:
            raise HTTPException(status_code=404, detail="Conversation not found.")
        prospect = db.query_one("SELECT * FROM prospects WHERE id = ?", (msg["prospect_id"],))
    finally:
        db.close()

    dispatch_res = tools_connector.dispatch_outbound_message(prospect, msg["channel"], f"Re: {msg['subject']}", req.reply_text)
    now_s = db_store.utc_now_str()
    db = db_store.get_db()
    try:
        db.execute("UPDATE conversation_messages SET status = 'replied' WHERE id = ?", (req.message_id,))
        db.execute(
            "INSERT INTO conversation_messages (prospect_id, direction, channel, sender_label, subject, body, reply_intent, status, created_at) VALUES (?, 'outbound', ?, ?, ?, ?, 'team_reply', 'sent', ?)",
            (prospect["id"], msg["channel"], prospect["assigned_owner"] or "Eupnea Team", f"Re: {msg['subject']}", req.reply_text, now_s),
        )
        db.commit()
    finally:
        db.close()

    hubspot_connector.sync_prospect_to_hubspot(prospect)
    db_store.log_activity("Inbox Reply", "send_reply", f"Sent reply to {prospect['company_name']} via {msg['channel']}.", prospect_id=prospect["id"])
    return {"status": "success", "dispatch": dispatch_res}


@app.get("/api/meetings")
def list_meetings(search: str = Query(""), host_owner: str = Query("all")):
    db = db_store.get_db()
    try:
        rows = db.query_all("SELECT * FROM meetings ORDER BY slot_start ASC, id DESC")
        prospects = db.query_all("SELECT id, company_name, contact_name, email, assigned_owner, booking_token, pipeline_stage FROM prospects ORDER BY fit_score DESC LIMIT 100")
    finally:
        db.close()

    q_low = search.strip().lower()
    out = []
    for m in rows:
        if host_owner != "all" and m.get("host_owner") != host_owner:
            continue
        if q_low and q_low not in f"{m.get('company_name','')} {m.get('prospect_name','')} {m.get('host_owner','')}".lower():
            continue
        out.append(m)

    slots = tools_connector.generate_uk_booking_slots()
    return {"meetings": out, "slots": slots, "prospects": prospects}


@app.post("/api/meetings/book")
def book_meeting_endpoint(req: BookMeetingRequest):
    return sales_agents.book_meeting(req.prospect_id, req.slot_start, req.host_owner, req.notes)


@app.post("/api/sync/daily-run")
def daily_sync_run(team_track: str = Query("all")):
    return sales_agents.run_daily_sync_and_queue(team_track)


@app.get("/api/hubspot/status")
def get_hubspot_status():
    db = db_store.get_db()
    try:
        records = db.query_all(
            "SELECT id, company_name, contact_name, email, team_track, pipeline_stage, hubspot_contact_id, hubspot_deal_id, hubspot_sync_status, hubspot_last_synced_at FROM prospects ORDER BY updated_at DESC LIMIT 100"
        )
    finally:
        db.close()
    return {"connection": hubspot_connector.test_hubspot_connection(), "records": records}


@app.post("/api/hubspot/sync-all")
def sync_all_hubspot():
    db = db_store.get_db()
    try:
        prospects = db.query_all("SELECT * FROM prospects LIMIT 100")
    finally:
        db.close()
    results = [hubspot_connector.sync_prospect_to_hubspot(p) for p in prospects]
    return {"status": "success", "synced_count": len(results)}


@app.get("/api/integrations")
def list_integrations():
    db = db_store.get_db()
    try:
        rows = db.query_all("SELECT key, label, category, provider_name, status, endpoint_url, secret_masked, settings_json, last_tested_at, updated_at FROM integrations_config ORDER BY key")
    finally:
        db.close()
    for d in rows:
        try:
            d["settings"] = json.loads(d.get("settings_json") or "{}")
        except Exception:
            d["settings"] = {}
    return {"integrations": rows}


@app.post("/api/integrations/save")
def save_integration(req: SaveIntegrationRequest):
    db = db_store.get_db()
    try:
        curr = db.query_one("SELECT * FROM integrations_config WHERE key = ?", (req.key,))
        if not curr:
            raise HTTPException(status_code=404, detail="Integration key not found.")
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
        db.execute(
            """
            UPDATE integrations_config
            SET provider_name = ?, endpoint_url = ?, secret_value = ?, secret_masked = ?,
                settings_json = ?, status = ?, last_tested_at = ?, updated_at = ?
            WHERE key = ?
            """,
            (prov, ep, sec_val, sec_mask, json.dumps(settings), new_status, now_s, now_s, req.key),
        )
        db.commit()
    finally:
        db.close()

    if req.key == "hubspot":
        test_res = hubspot_connector.test_hubspot_connection()
        db = db_store.get_db()
        try:
            db.execute(
                "UPDATE integrations_config SET status = ? WHERE key = 'hubspot'",
                ("connected_live" if test_res.get("connected") else ("ready_to_connect" if test_res.get("mode") == "awaiting_token" else "auth_error"),),
            )
            db.commit()
        finally:
            db.close()
    return {"status": "success"}


@app.get("/api/agents")
def list_agents(team_track: str = Query("all")):
    return sales_agents.get_ai_agents_dashboard(team_track)


@app.post("/api/agents/{agent_key}/run")
def run_agent_action(agent_key: str, team_track: str = Query("all")):
    if agent_key == "prospecting":
        res = eupnea_sync.sync_from_eupnea_portal(qualification_filter="all", limit=100, min_score=65)
        return {"agent": agent_key, "summary": f"Synced +{res.get('inserted', 0)} new, {res.get('updated', 0)} updated from Portal.", "detail": res}
    if agent_key == "enrichment":
        res = bulk_scan_missing_contacts(limit=8)
        return {"agent": agent_key, "summary": f"Scanned {res['scanned']} site(s), extracted {res['emails_found']} verified email(s).", "detail": res}
    if agent_key == "outreach_writer":
        res = sales_agents.run_daily_sync_and_queue(team_track)
        return {"agent": agent_key, "summary": f"Drafted sequences for {len(res['drafted_for'])} Qualified organization(s).", "detail": res}
    if agent_key == "followup_cadence":
        res = sales_agents.process_followup_queue(team_track)
        return {"agent": agent_key, "summary": f"Checked {res['checked']} active record(s); queued {res['promoted_followups']} follow-up step(s).", "detail": res}
    if agent_key == "meeting_handoff":
        res = sync_all_hubspot()
        return {"agent": agent_key, "summary": f"Synchronized {res['synced_count']} records against HubSpot CRM.", "detail": res}
    raise HTTPException(status_code=400, detail=f"Unsupported runnable agent key: {agent_key}")


@app.get("/api/campaigns")
def list_campaigns():
    db = db_store.get_db()
    try:
        rows = db.query_all("SELECT * FROM campaigns ORDER BY id ASC")
    finally:
        db.close()
    for r in rows:
        try:
            r["channels"] = json.loads(r.get("channels_json") or '["email","linkedin"]')
        except Exception:
            r["channels"] = ["email", "linkedin"]
    return {"campaigns": rows}


@app.post("/api/campaigns/save")
def save_campaign(req: SaveCampaignRequest):
    now_s = db_store.utc_now_str()
    ch_json = json.dumps(req.channels or ["email", "linkedin"])
    track = "sales" if req.team_track == "sales" else "accelerator"
    db = db_store.get_db()
    try:
        if req.id:
            db.execute(
                """
                UPDATE campaigns
                SET name = ?, team_track = ?, icp_description = ?, approval_mode = ?,
                    daily_limit = ?, sender_name = ?, sender_email = ?,
                    follow_up_cadence = ?, channels_json = ?, auto_pause_on_reply = ?,
                    playbook_notes = ?, status = ?
                WHERE id = ?
                """,
                (
                    req.name.strip(), track, req.icp_description.strip(), req.approval_mode.strip(),
                    req.daily_limit, req.sender_name.strip(), req.sender_email.strip(),
                    req.follow_up_cadence.strip(), ch_json, 1 if req.auto_pause_on_reply else 0,
                    req.playbook_notes.strip(), req.status.strip(), req.id,
                ),
            )
            cid = req.id
        else:
            cid = db.insert(
                """
                INSERT INTO campaigns (
                    name, team_track, icp_description, approval_mode, daily_limit,
                    sender_name, sender_email, channels_json, follow_up_cadence,
                    auto_pause_on_reply, playbook_notes, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    req.name.strip(), track, req.icp_description.strip(), req.approval_mode.strip(),
                    req.daily_limit, req.sender_name.strip(), req.sender_email.strip(), ch_json,
                    req.follow_up_cadence.strip(), 1 if req.auto_pause_on_reply else 0,
                    req.playbook_notes.strip(), req.status.strip(), now_s,
                ),
            )
        row = db.query_one("SELECT * FROM campaigns WHERE id = ?", (cid,))
        db.commit()
    finally:
        db.close()
    db_store.log_activity("Playbook Manager", "save_campaign", f"Saved outreach playbook: {req.name.strip()} ({track}).")
    return {"status": "success", "campaign": row}


@app.post("/api/prospects/{prospect_id}/run-pipeline")
def run_prospect_pipeline(prospect_id: int, req: RunPipelineRequest):
    try:
        return sales_agents.run_agent_pipeline_for_prospect(prospect_id, req.channels)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.get("/api/prospects/export-csv")
def export_prospects_csv(team_track: str = Query("all"), portal_qualification: str = Query("all"), stage: str = Query("all")):
    db = db_store.get_db()
    try:
        rows = db.query_all("SELECT * FROM prospects ORDER BY fit_score DESC, id ASC")
    finally:
        db.close()
    filtered = [
        r for r in rows
        if (team_track == "all" or r.get("team_track") == team_track)
        and (portal_qualification == "all" or r.get("portal_qualification_status") == portal_qualification)
        and (stage == "all" or r.get("pipeline_stage") == stage)
    ]
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "ID", "Company", "Domain", "Track", "Source", "Qualification", "Fit Score",
        "Listing Method", "Email", "Website", "Pipeline Stage", "Owner", "HubSpot Sync", "Booking Path",
    ])
    for r in filtered:
        writer.writerow([
            r.get("id"), r.get("company_name"), r.get("domain"), r.get("team_track"),
            r.get("source_system"), r.get("portal_qualification_status"), r.get("fit_score"),
            r.get("listing_method"), r.get("email"), r.get("website_url"), r.get("pipeline_stage"),
            r.get("assigned_owner"), r.get("hubspot_sync_status"), f"/book/{r.get('booking_token')}",
        ])
    return Response(
        content=buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="eupnea-pre-meeting-pipeline.csv"'},
    )


@app.post("/api/outbox/redraft")
def redraft_outbox_step(req: RedraftSequenceRequest):
    try:
        updated = sales_agents.redraft_sequence_step(req.sequence_id, req.tone, req.custom_angle)
        return {"status": "success", "sequence": updated}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/outbox/process-followups")
def process_outbox_followups(team_track: str = Query("all")):
    return sales_agents.process_followup_queue(team_track)


@app.get("/api/meetings/{meeting_id}/ics")
def download_meeting_ics(meeting_id: int):
    db = db_store.get_db()
    try:
        mtg = db.query_one("SELECT * FROM meetings WHERE id = ?", (meeting_id,))
    finally:
        db.close()
    if not mtg:
        raise HTTPException(status_code=404, detail="Meeting not found")
    ics_text = tools_connector.generate_meeting_ics(mtg)
    return Response(
        content=ics_text,
        media_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="eupnea-meeting-{meeting_id}.ics"'},
    )


@app.get("/api/architecture")
def get_architecture_map():
    return {
        "hubspot_mapping": [
            {"local_field": "company_name / domain", "hubspot_object": "Company", "hubspot_property": "name, domain", "direction": "Two-Way Sync"},
            {"local_field": "email / contact_name / role / phone", "hubspot_object": "Contact", "hubspot_property": "email, firstname, lastname, jobtitle, phone", "direction": "Two-Way Sync & Dedupe"},
            {"local_field": "pipeline_stage / team_track", "hubspot_object": "Deal", "hubspot_property": "dealname, dealstage (mapped stages)", "direction": "Push on Stage Change"},
            {"local_field": "outreach_sequences + replies", "hubspot_object": "Engagement / Note", "hubspot_property": "hs_engagement_type, hs_timestamp", "direction": "Push on Dispatch / Reply"},
            {"local_field": "meetings (slot_start, handoff_brief)", "hubspot_object": "Meeting", "hubspot_property": "hs_meeting_title, hs_meeting_body, SCHEDULED", "direction": "Push Immediately on Booking"},
        ],
        "workflow_stages": [
            {"stage": "1. Prospecting", "owner": "Prospecting Agent", "sources": "Eupnea Accelerator Portal, Investor Discovery, HubSpot, CSV", "guardrail": "Domain + Email HubSpot Duplicate Guard"},
            {"stage": "2. Contact & Research", "owner": "Website Intelligence Agent", "sources": "Live target website (/contact, /about)", "guardrail": "Public contacts & forms only — zero synthetic emails"},
            {"stage": "3. Initial Outreach", "owner": "Email & Messaging Agent", "sources": "Outlook/Gmail SMTP, LinkedIn, WhatsApp, Portal Forms", "guardrail": "Human review approval gate + unique /book link"},
            {"stage": "4. Follow-Up Cadence", "owner": "Follow-Up Cadence Agent", "sources": "Day 0 / Day 2 / Day 5 / Day 9 rules", "guardrail": "Auto-pauses immediately on any reply or opt-out"},
            {"stage": "5. Reply Triage", "owner": "Reply Triage Agent", "sources": "Email, LinkedIn & WhatsApp replies", "guardrail": "Intent scoring + suggested Europe/London slot reply"},
            {"stage": "6. Booking & Handoff", "owner": "Meeting Booker & HubSpot Agent", "sources": "Self-booking /book/<token>, .ics, HubSpot Deals & Meetings", "guardrail": "Pre-call brief + instant HubSpot pipeline handoff"},
        ],
    }


# ==============================================================================
# PORTFOLIO WORKING DECK (STARTUPS A–E · 1–5 RUBRIC · TOP 20 · EXTERNAL DECK)
# ==============================================================================
from fastapi import Body  # noqa: E402
from integrations import portfolio_deck_core, portfolio_store  # noqa: E402


class PortfolioShareOnePagerRequest(BaseModel):
    startup_code: str
    investor_key: str


@app.get("/one-pager/{code}", response_class=HTMLResponse)
def public_external_one_pager(code: str):
    """External Investor-Facing One-Pager Deck (strictly excludes Right Internal Notes)."""
    try:
        return HTMLResponse(content=portfolio_deck_core.build_external_one_pager_html(code))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.get("/api/portfolio-deck")
def api_portfolio_deck_overview():
    return portfolio_store.get_portfolio_overview()


@app.get("/api/portfolio-deck/{code}/top20")
@app.post("/api/portfolio-deck/{code}/top20")
def api_portfolio_deck_top20(code: str, payload: Dict[str, Any] = Body(default={})):
    try:
        weights_override = payload.get("weights") if isinstance(payload, dict) else None
        top_n = int(payload.get("top_n", 20) or 20) if isinstance(payload, dict) else 20
        return portfolio_store.get_startup_top20(code, weights_override=weights_override, top_n=top_n)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.post("/api/portfolio-deck/{code}/weights")
def api_portfolio_deck_save_weights(code: str, payload: Dict[str, Any] = Body(default={})):
    try:
        weights = payload.get("weights") if isinstance(payload, dict) else None
        return portfolio_store.save_weights(code, weights)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.post("/api/portfolio-deck/match-state")
def api_portfolio_deck_match_state(payload: Dict[str, Any] = Body(default={})):
    code = str(payload.get("startup_code", "")).strip().upper()
    inv_key = str(payload.get("investor_key", "")).strip()
    if not code or not inv_key:
        raise HTTPException(status_code=400, detail="startup_code and investor_key are required")
    try:
        saved = portfolio_store.upsert_match_state(
            startup_code=code,
            investor_key=inv_key,
            investor_name=str(payload.get("investor_name", "") or ""),
            validation_status=payload.get("validation_status"),
            warm_intro_override=payload.get("warm_intro_override"),
            one_pager_shared=payload.get("one_pager_shared"),
            confirmed_interest=payload.get("confirmed_interest"),
            speaking_slot_status=payload.get("speaking_slot_status"),
            review_notes=payload.get("review_notes"),
        )
        return {"status": "success", "state": saved}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/portfolio-deck/share-one-pager")
def api_portfolio_share_one_pager(request: Request, req: PortfolioShareOnePagerRequest):
    try:
        base_url = str(request.base_url).rstrip("/")
        return portfolio_store.queue_investor_one_pager_outreach(req.startup_code, req.investor_key, base_url=base_url)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.post("/api/portfolio-deck/sync-investors")
def api_portfolio_sync_investors():
    return portfolio_store.sync_live_investors_from_p2()

