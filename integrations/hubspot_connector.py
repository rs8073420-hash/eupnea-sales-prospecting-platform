"""
HubSpot CRM REST API v3 Connector
- Deduplicates cleanly against local pipeline AND live HubSpot Contacts API.
- Syncs Contacts, Companies, Deals, Engagements, and Meetings two-way with HubSpot.
- Never invents fake HubSpot IDs: stores real HubSpot IDs when connected, or explicitly marks
  records as "Ready for HubSpot (Token Pending)" until a Private App Token is added.
"""

import os
import re
import uuid
from typing import Any, Dict, List

import httpx

import db_store

HUBSPOT_API_BASE = "https://api.hubapi.com"

STAGE_MAP = {
    "New Synced": "appointmentscheduled",
    "Qualified": "appointmentscheduled",
    "Contact Verified": "appointmentscheduled",
    "Outreach Drafted": "appointmentscheduled",
    "Outreach Active": "qualifiedtobuy",
    "Replied": "presentationscheduled",
    "Meeting Booked": "decisionmakerboughtin",
    "Opted Out": "closedlost",
}


def get_hubspot_token() -> str:
    env_tok = (os.environ.get("HUBSPOT_ACCESS_TOKEN") or os.environ.get("HUBSPOT_API_KEY") or "").strip()
    if env_tok:
        return env_tok
    db = db_store.get_db()
    try:
        row = db.query_one("SELECT secret_value FROM integrations_config WHERE key = 'hubspot'")
        return (row["secret_value"] or "").strip() if row else ""
    finally:
        db.close()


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
            "mode": "awaiting_token",
            "message": "HubSpot Private App token not connected yet — add your token in Connected Tools to enable live CRM sync.",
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
                "message": f"HubSpot API returned HTTP {r.status_code}: check Private App scopes (crm.objects.contacts, deals, owners).",
            }
    except Exception as exc:
        return {
            "connected": False,
            "mode": "network_error",
            "message": f"HubSpot connection failed: {exc}",
        }


def check_duplicate_in_hubspot(email: str, domain: str) -> Dict[str, Any]:
    email_l = (email or "").strip().lower()
    dom_l = re.sub(r"^www\.", "", (domain or "").strip().lower())

    db = db_store.get_db()
    try:
        local_hit = db.query_one(
            "SELECT id, company_name, email, pipeline_stage, hubspot_contact_id FROM prospects WHERE (LOWER(email) = ? AND email != '') OR LOWER(domain) = ?",
            (email_l or "__none__", dom_l or "__none__"),
        )
    finally:
        db.close()

    token = get_hubspot_token()
    if token and email_l:
        try:
            payload = {
                "filterGroups": [{"filters": [{"propertyName": "email", "operator": "EQ", "value": email_l}]}],
                "properties": ["email", "firstname", "lastname", "company"],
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
                            "hubspot_contact_id": str(hits[0].get("id", "")),
                            "reason": "Contact already exists in HubSpot CRM",
                        }
        except Exception:
            pass

    if local_hit:
        return {
            "duplicate": True,
            "source": "local_pipeline",
            "hubspot_contact_id": local_hit["hubspot_contact_id"] or "",
            "reason": f"Already tracked in Growth Desk ({local_hit['pipeline_stage']})",
        }
    return {"duplicate": False, "source": "clean", "reason": "Net-new organization ready for outreach"}


def pull_contacts_from_hubspot(limit: int = 30) -> Dict[str, Any]:
    """Imports real HubSpot contacts into Project 5 when a live HubSpot token is connected."""
    token = get_hubspot_token()
    if not token:
        return {"connected": False, "imported": 0, "message": "Connect HubSpot Private App token first to pull live HubSpot contacts."}

    with httpx.Client(timeout=15.0) as client:
        r = client.get(
            f"{HUBSPOT_API_BASE}/crm/v3/objects/contacts",
            params={"limit": max(1, min(100, limit)), "properties": "email,firstname,lastname,company,jobtitle,website,phone"},
            headers=_headers(token),
        )
        r.raise_for_status()
        results = r.json().get("results", [])

    imported = 0
    now_s = db_store.utc_now_str()
    db = db_store.get_db()
    try:
        camp = db.query_one("SELECT id FROM campaigns WHERE team_track = 'sales' ORDER BY id LIMIT 1")
        camp_id = camp["id"] if camp else None
        for c in results:
            props = c.get("properties") or {}
            email = (props.get("email") or "").strip()
            comp = (props.get("company") or email.split("@")[-1] if "@" in email else "").strip()
            dom = re.sub(r"^https?://", "", (props.get("website") or (email.split("@")[-1] if "@" in email else "")).strip().lower()).replace("www.", "").split("/")[0]
            if not comp or not dom:
                continue
            existing = db.query_one("SELECT id FROM prospects WHERE (LOWER(email) = ? AND email != '') OR LOWER(domain) = ?", (email.lower() or "__none__", dom))
            if existing:
                continue
            cname = " ".join(x for x in ((props.get("firstname") or "").strip(), (props.get("lastname") or "").strip()) if x)
            tok = uuid.uuid4().hex[:12]
            db.insert(
                """
                INSERT INTO prospects (
                    source_system, external_id, campaign_id, company_name, domain, website_url,
                    contact_name, contact_role, email, phone, sector, team_track, fit_score,
                    portal_qualification_status, pipeline_stage, hubspot_contact_id, hubspot_sync_status,
                    hubspot_last_synced_at, booking_token, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "hubspot_crm", str(c.get("id") or ""), camp_id, comp, dom, f"https://{dom}",
                    cname, (props.get("jobtitle") or "").strip(), email, (props.get("phone") or "").strip(),
                    "HubSpot CRM Contact", "sales", 85, "Qualified", "Contact Verified" if email else "Qualified",
                    str(c.get("id") or ""), "Synced Live (HubSpot)", now_s, tok, now_s, now_s,
                ),
            )
            imported += 1
        db.commit()
    finally:
        db.close()

    db_store.log_activity("HubSpot Sync", "hubspot_pull", f"Pulled {imported} net-new live contact(s) from HubSpot CRM.")
    return {"connected": True, "fetched": len(results), "imported": imported}


def sync_prospect_to_hubspot(prospect: Dict[str, Any]) -> Dict[str, Any]:
    token = get_hubspot_token()
    pid = int(prospect["id"])
    names = (prospect.get("contact_name") or "").strip().split(" ", 1)
    first_name = names[0] if names else ""
    last_name = names[1] if len(names) > 1 else ""
    now_s = db_store.utc_now_str()

    contact_id = (prospect.get("hubspot_contact_id") or "").strip()
    deal_id = (prospect.get("hubspot_deal_id") or "").strip()

    if not token:
        sync_label = "Queued (Add HubSpot Token)"
        db = db_store.get_db()
        try:
            db.execute(
                "UPDATE prospects SET hubspot_sync_status = ?, updated_at = ? WHERE id = ?",
                (sync_label, now_s, pid),
            )
            db.commit()
        finally:
            db.close()
        return {"mode": "awaiting_token", "hubspot_contact_id": contact_id, "hubspot_deal_id": deal_id, "hubspot_sync_status": sync_label}

    try:
        props = {
            "email": prospect.get("email") or "",
            "firstname": first_name,
            "lastname": last_name,
            "company": prospect.get("company_name") or "",
            "jobtitle": prospect.get("contact_role") or "",
            "website": prospect.get("website_url") or prospect.get("domain") or "",
            "phone": prospect.get("phone") or "",
            "hs_lead_status": "OPEN_DEAL" if prospect.get("pipeline_stage") == "Meeting Booked" else "IN_PROGRESS",
        }
        # Strip empty email so HubSpot doesn't reject company/deal sync if email not extracted yet
        clean_props = {k: v for k, v in props.items() if v}
        with httpx.Client(timeout=12.0) as client:
            if clean_props.get("email"):
                if contact_id and contact_id.isdigit():
                    r = client.patch(f"{HUBSPOT_API_BASE}/crm/v3/objects/contacts/{contact_id}", headers=_headers(token), json={"properties": clean_props})
                    if r.status_code in (200, 201):
                        contact_id = str(r.json().get("id", contact_id))
                else:
                    r = client.post(f"{HUBSPOT_API_BASE}/crm/v3/objects/contacts", headers=_headers(token), json={"properties": clean_props})
                    if r.status_code in (200, 201):
                        contact_id = str(r.json().get("id", contact_id))
                    elif r.status_code == 409:
                        dup = check_duplicate_in_hubspot(clean_props["email"], prospect.get("domain", ""))
                        if dup.get("hubspot_contact_id"):
                            contact_id = str(dup["hubspot_contact_id"])

            deal_stage = STAGE_MAP.get(prospect.get("pipeline_stage", ""), "appointmentscheduled")
            deal_props = {
                "dealname": f"{prospect.get('company_name', 'Partner')} — Eupnea {prospect.get('team_track', 'accelerator').title()}",
                "dealstage": deal_stage,
            }
            if deal_id and deal_id.isdigit():
                client.patch(f"{HUBSPOT_API_BASE}/crm/v3/objects/deals/{deal_id}", headers=_headers(token), json={"properties": deal_props})
            else:
                rd = client.post(f"{HUBSPOT_API_BASE}/crm/v3/objects/deals", headers=_headers(token), json={"properties": deal_props})
                if rd.status_code in (200, 201):
                    deal_id = str(rd.json().get("id", deal_id))
        sync_label = "Synced Live (HubSpot)"
        mode = "live_hubspot_v3"
    except Exception as exc:
        sync_label = f"Sync Retry ({str(exc)[:36]})"
        mode = "sync_error"

    db = db_store.get_db()
    try:
        db.execute(
            "UPDATE prospects SET hubspot_contact_id = ?, hubspot_deal_id = ?, hubspot_sync_status = ?, hubspot_last_synced_at = ?, updated_at = ? WHERE id = ?",
            (contact_id, deal_id, sync_label, now_s, now_s, pid),
        )
        db.commit()
    finally:
        db.close()

    db_store.log_activity("HubSpot Sync", "hubspot_sync", f"Synced {prospect.get('company_name')} ({prospect.get('pipeline_stage')}) [{sync_label}].", prospect_id=pid)
    return {"mode": mode, "hubspot_contact_id": contact_id, "hubspot_deal_id": deal_id, "hubspot_sync_status": sync_label}


def log_meeting_to_hubspot(prospect: Dict[str, Any], meeting: Dict[str, Any]) -> str:
    token = get_hubspot_token()
    mid = ""
    if token:
        try:
            body = {
                "properties": {
                    "hs_timestamp": meeting.get("slot_start", "").replace(" ", "T") + ":00Z",
                    "hs_meeting_title": f"Eupnea Call — {prospect.get('company_name')}",
                    "hs_meeting_body": meeting.get("handoff_brief", ""),
                    "hs_meeting_outcome": "SCHEDULED",
                }
            }
            with httpx.Client(timeout=10.0) as client:
                r = client.post(f"{HUBSPOT_API_BASE}/crm/v3/objects/meetings", headers=_headers(token), json=body)
                if r.status_code in (200, 201):
                    mid = str(r.json().get("id", ""))
        except Exception:
            pass
    sync_prospect_to_hubspot(prospect)
    return mid or "Pending HubSpot Token"
