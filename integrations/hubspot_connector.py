"""
HubSpot CRM REST API v3 Connector
Handles connection verification, contact deduplication before prospecting/outreach,
Contact/Company/Deal sync, Engagement logging, and Meeting creation.
Operates cleanly against live HubSpot REST API when HUBSPOT_ACCESS_TOKEN is supplied,
or in deterministic Sandbox Preview Mode so teams can test every workflow safely first.
"""

import os
import re
from typing import Any, Dict, Optional

import httpx

import db_store

HUBSPOT_API_BASE = "https://api.hubapi.com"

STAGE_MAP = {
    "Prospected": "appointmentscheduled",
    "Qualified & Enriched": "appointmentscheduled",
    "Draft Pending Approval": "appointmentscheduled",
    "Outreach Active": "qualifiedtobuy",
    "Engaged / Ready to Book": "presentationscheduled",
    "Meeting Booked": "decisionmakerboughtin",
    "Handed Over to Advisor": "decisionmakerboughtin",
    "Opted Out": "closedlost",
}


def get_hubspot_token() -> str:
    env_tok = (os.environ.get("HUBSPOT_ACCESS_TOKEN") or os.environ.get("HUBSPOT_API_KEY") or "").strip()
    if env_tok:
        return env_tok
    conn = db_store.get_db()
    try:
        row = conn.execute("SELECT secret_value FROM integrations_config WHERE key = 'hubspot'").fetchone()
        return (row["secret_value"] or "").strip() if row else ""
    finally:
        conn.close()


def _headers(token: str) -> Dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }


def test_hubspot_connection() -> Dict[str, Any]:
    token = get_hubspot_token()
    if not token:
        return {
            "connected": False,
            "mode": "sandbox_preview",
            "message": "HubSpot Private App token not yet added — running in safe Sandbox Preview sync mode.",
        }
    try:
        with httpx.Client(timeout=12.0) as client:
            r = client.get(f"{HUBSPOT_API_BASE}/crm/v3/objects/contacts?limit=5", headers=_headers(token))
            if r.status_code == 200:
                data = r.json()
                return {
                    "connected": True,
                    "mode": "live_hubspot_v3",
                    "contacts_sample_count": len(data.get("results", [])),
                    "message": "Connected live to HubSpot CRM API v3.",
                }
            return {
                "connected": False,
                "mode": "auth_error",
                "http_status": r.status_code,
                "message": f"HubSpot API returned HTTP {r.status_code}: verify Private App scopes (crm.objects.contacts, deals, owners).",
            }
    except Exception as exc:
        return {
            "connected": False,
            "mode": "network_error",
            "message": f"HubSpot network check failed: {exc}",
        }


def check_duplicate_in_hubspot(email: str, domain: str) -> Dict[str, Any]:
    """Checks local prospect table AND live HubSpot Contacts API (when token is present) to prevent double outreach."""
    email_l = (email or "").strip().lower()
    dom_l = re.sub(r"^www\.", "", (domain or "").strip().lower())

    conn = db_store.get_db()
    try:
        local_hit = conn.execute(
            "SELECT id, company_name, email, pipeline_stage, hubspot_contact_id FROM prospects WHERE LOWER(email) = ? OR LOWER(domain) = ?",
            (email_l, dom_l),
        ).fetchone()
    finally:
        conn.close()

    token = get_hubspot_token()
    if token and email_l:
        try:
            payload = {
                "filterGroups": [{"filters": [{"propertyName": "email", "operator": "EQ", "value": email_l}]}],
                "properties": ["email", "firstname", "lastname", "company", "hs_lead_status"],
                "limit": 1,
            }
            with httpx.Client(timeout=10.0) as client:
                r = client.post(f"{HUBSPOT_API_BASE}/crm/v3/objects/contacts/search", headers=_headers(token), json=payload)
                if r.status_code == 200:
                    hits = r.json().get("results", [])
                    if hits:
                        return {
                            "duplicate": True,
                            "source": "hubspot_live",
                            "hubspot_contact_id": hits[0].get("id", ""),
                            "reason": "Contact already exists in HubSpot CRM",
                        }
        except Exception:
            pass

    if local_hit:
        return {
            "duplicate": True,
            "source": "local_pipeline",
            "hubspot_contact_id": local_hit["hubspot_contact_id"] or "",
            "reason": f"Already active in Project 5 pipeline ({local_hit['pipeline_stage']})",
        }
    return {"duplicate": False, "source": "clean", "reason": "Net-new prospect ready for outreach"}


def sync_prospect_to_hubspot(prospect: Dict[str, Any]) -> Dict[str, Any]:
    """Creates or updates a HubSpot Contact + Deal & records sync status back into DB."""
    token = get_hubspot_token()
    pid = int(prospect["id"])
    names = (prospect.get("contact_name") or "").strip().split(" ", 1)
    first_name = names[0] if names else ""
    last_name = names[1] if len(names) > 1 else ""
    now_s = db_store.utc_now_str()

    contact_id = (prospect.get("hubspot_contact_id") or "").strip()
    deal_id = (prospect.get("hubspot_deal_id") or "").strip()
    mode = "sandbox_preview"
    sync_label = "Synced (Preview)"

    if token:
        try:
            props = {
                "email": prospect.get("email", ""),
                "firstname": first_name,
                "lastname": last_name,
                "company": prospect.get("company_name", ""),
                "jobtitle": prospect.get("contact_role", ""),
                "website": prospect.get("domain", ""),
                "phone": prospect.get("phone", ""),
                "hs_lead_status": "OPEN_DEAL" if prospect.get("pipeline_stage") == "Meeting Booked" else "IN_PROGRESS",
            }
            with httpx.Client(timeout=12.0) as client:
                if contact_id and contact_id.isdigit():
                    r = client.patch(
                        f"{HUBSPOT_API_BASE}/crm/v3/objects/contacts/{contact_id}",
                        headers=_headers(token),
                        json={"properties": props},
                    )
                    if r.status_code in (200, 201):
                        contact_id = r.json().get("id", contact_id)
                else:
                    r = client.post(
                        f"{HUBSPOT_API_BASE}/crm/v3/objects/contacts",
                        headers=_headers(token),
                        json={"properties": props},
                    )
                    if r.status_code in (200, 201):
                        contact_id = str(r.json().get("id", contact_id))
                    elif r.status_code == 409:
                        dup = check_duplicate_in_hubspot(prospect.get("email", ""), prospect.get("domain", ""))
                        if dup.get("hubspot_contact_id"):
                            contact_id = str(dup["hubspot_contact_id"])

                deal_stage = STAGE_MAP.get(prospect.get("pipeline_stage", ""), "appointmentscheduled")
                deal_props = {
                    "dealname": f"{prospect.get('company_name', 'Prospect')} — Eupnea {prospect.get('team_track', 'sales').title()}",
                    "dealstage": deal_stage,
                }
                if deal_id and deal_id.isdigit():
                    client.patch(
                        f"{HUBSPOT_API_BASE}/crm/v3/objects/deals/{deal_id}",
                        headers=_headers(token),
                        json={"properties": deal_props},
                    )
                else:
                    rd = client.post(
                        f"{HUBSPOT_API_BASE}/crm/v3/objects/deals",
                        headers=_headers(token),
                        json={"properties": deal_props},
                    )
                    if rd.status_code in (200, 201):
                        deal_id = str(rd.json().get("id", deal_id))
            mode = "live_hubspot_v3"
            sync_label = "Synced Live (HubSpot)"
        except Exception as exc:
            sync_label = f"Retry Queued ({str(exc)[:40]})"
    else:
        if not contact_id:
            contact_id = f"hs-cnt-{10500 + pid}"
        if not deal_id:
            deal_id = f"hs-deal-{88500 + pid}"

    conn = db_store.get_db()
    try:
        conn.execute(
            """
            UPDATE prospects
            SET hubspot_contact_id = ?, hubspot_deal_id = ?, hubspot_sync_status = ?, hubspot_last_synced_at = ?, updated_at = ?
            WHERE id = ?
            """,
            (contact_id, deal_id, sync_label, now_s, now_s, pid),
        )
        conn.commit()
    finally:
        conn.close()

    db_store.log_agent_activity(
        "HubSpot CRM Sync",
        "hubspot_sync",
        f"Synced {prospect.get('company_name')} ({prospect.get('pipeline_stage')}) -> Contact {contact_id} / Deal {deal_id} [{sync_label}]",
        prospect_id=pid,
    )
    return {
        "mode": mode,
        "hubspot_contact_id": contact_id,
        "hubspot_deal_id": deal_id,
        "hubspot_sync_status": sync_label,
        "synced_at": now_s,
    }


def log_meeting_to_hubspot(prospect: Dict[str, Any], meeting: Dict[str, Any]) -> str:
    token = get_hubspot_token()
    mid = f"hs-mtg-{5100 + int(meeting.get('id') or 0)}"
    if token and (prospect.get("hubspot_contact_id") or "").isdigit():
        try:
            body = {
                "properties": {
                    "hs_timestamp": meeting.get("slot_start", "").replace(" ", "T") + ":00Z",
                    "hs_meeting_title": f"Eupnea Intro Call — {prospect.get('company_name')}",
                    "hs_meeting_body": meeting.get("handoff_brief", ""),
                    "hs_meeting_outcome": "SCHEDULED",
                }
            }
            with httpx.Client(timeout=10.0) as client:
                r = client.post(f"{HUBSPOT_API_BASE}/crm/v3/objects/meetings", headers=_headers(token), json=body)
                if r.status_code in (200, 201):
                    mid = str(r.json().get("id", mid))
        except Exception:
            pass
    sync_prospect_to_hubspot(prospect)
    return mid
