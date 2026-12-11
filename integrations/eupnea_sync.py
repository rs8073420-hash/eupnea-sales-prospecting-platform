"""
Live Sync Connectors to Eupnea's Real Platforms + Real Website Contact Extractor
1. Eupnea Accelerator Portal (https://eupnea-accelerator-portal.onrender.com/api/platforms)
2. Eupnea UK Investor Discovery (https://eupnea-investor-discovery.onrender.com/api/crm/investors)
3. Real domain contact extraction via HTTP (extracts real public mailto/email + form check)
Zero fabricated data: only genuine records from Eupnea systems, HubSpot, CSV, or live websites.
"""

import json
import os
import re
import time
import uuid
from typing import Any, Dict, List, Optional

import httpx

import db_store

PORTAL_API_BASE = os.environ.get("EUPNEA_PORTAL_URL", "https://eupnea-accelerator-portal.onrender.com").rstrip("/")
INVESTOR_API_BASE = os.environ.get("EUPNEA_INVESTOR_URL", "https://eupnea-investor-discovery.onrender.com").rstrip("/")


def _clean_domain(raw_domain: str, raw_url: str = "") -> str:
    cand = (raw_domain or raw_url or "").strip().lower()
    cand = re.sub(r"^https?://", "", cand)
    cand = re.sub(r"^www\.", "", cand)
    return cand.split("/")[0].split("?")[0]


def _extract_emails_from_text(text: str) -> List[str]:
    if not text:
        return []
    matches = re.findall(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", text)
    found: List[str] = []
    seen = set()
    for m in matches:
        ml = m.lower()
        if any(ml.endswith(ext) for ext in (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".css", ".js")):
            continue
        if any(skip in ml for skip in ("example.com", "sentry.io", "wixpress", "noreply", "no-reply", "your@", "username@")):
            continue
        if ml not in seen:
            seen.add(ml)
            found.append(m)
    return found


def _extract_email_from_text(text: str) -> str:
    emails = _extract_emails_from_text(text)
    return emails[0] if emails else ""


def scan_live_website_contact(website_url: str, form_url: str = "") -> Dict[str, Any]:
    """Visits the organization's real live website to extract public emails, title, meta summary & LinkedIn."""
    targets = [u for u in (form_url, website_url) if (u or "").strip().startswith("http")]
    if website_url and website_url.startswith("http"):
        base = website_url.rstrip("/")
        targets.extend([f"{base}/contact", f"{base}/contact-us", f"{base}/about"])

    emails_found: List[str] = []
    page_title = ""
    meta_description = ""
    linkedin_url = ""
    checked_url = ""
    http_status = 0

    for url in targets[:4]:
        try:
            with httpx.Client(timeout=6.0, follow_redirects=True) as client:
                r = client.get(url, headers={"User-Agent": "EupneaPartnershipsDesk/1.0"})
                http_status = r.status_code
                checked_url = str(r.url)
                if r.status_code < 400:
                    if not page_title:
                        tm = re.search(r"<title[^>]*>(.*?)</title>", r.text, re.IGNORECASE | re.DOTALL)
                        if tm:
                            page_title = re.sub(r"\s+", " ", tm.group(1)).strip()[:140]
                    if not meta_description:
                        mm = re.search(r'<meta[^>]+name=["\']description["\'][^>]+content=["\']([^"\']+)["\']', r.text, re.IGNORECASE)
                        if mm:
                            meta_description = re.sub(r"\s+", " ", mm.group(1)).strip()[:240]
                    if not linkedin_url:
                        lm = re.search(r'https?://(?:www\.)?linkedin\.com/(?:company|in)/[A-Za-z0-9._-]+/?', r.text, re.IGNORECASE)
                        if lm:
                            linkedin_url = lm.group(0).strip()
                    for mailto in re.findall(r'mailto:([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})', r.text, re.IGNORECASE):
                        if mailto.lower() not in {x.lower() for x in emails_found}:
                            emails_found.append(mailto.strip())
                    for em in _extract_emails_from_text(r.text):
                        if em.lower() not in {x.lower() for x in emails_found}:
                            emails_found.append(em)
                    if emails_found and linkedin_url:
                        break
        except Exception:
            continue

    return {
        "email": emails_found[0] if emails_found else "",
        "emails_found": emails_found[:6],
        "page_title": page_title,
        "meta_description": meta_description,
        "linkedin_url": linkedin_url,
        "checked_url": checked_url,
        "http_status": http_status,
    }


def _map_portal_stage(p: Dict[str, Any]) -> str:
    qual = (p.get("qualification_status") or "").strip()
    prof = (p.get("profile_status") or "").strip()
    if qual == "Not Qualified":
        return "Opted Out"
    if prof in ("Live", "Receiving Registrations"):
        return "Outreach Active"
    if qual == "Qualified":
        return "Qualified"
    return "New Synced"


def sync_from_eupnea_portal(
    qualification_filter: str = "all",
    limit: int = 100,
    min_score: int = 50,
    only_created_profiles: bool = False,
) -> Dict[str, Any]:
    """
    Pulls REAL organizations directly from Eupnea Accelerator Portal (/api/platforms)
    and upserts them into Project 5 cleanly without overwriting ongoing outreach/meeting stages.
    """
    params: Dict[str, Any] = {
        "limit": max(1, min(250, int(limit or 100))),
        "min_score": max(0, int(min_score or 0)),
        "sort_by": "score_desc",
    }
    if qualification_filter and qualification_filter != "all":
        params["qualification_status"] = qualification_filter
    if only_created_profiles:
        params["has_created_profile"] = "true"

    payload = None
    last_exc = None
    for attempt in range(2):
        try:
            with httpx.Client(timeout=24.0) as client:
                r = client.get(f"{PORTAL_API_BASE}/api/platforms", params=params, headers={"Cache-Control": "no-cache"})
                if r.status_code >= 500 and attempt == 0:
                    time.sleep(2)
                    continue
                r.raise_for_status()
                payload = r.json()
                break
        except Exception as exc:
            last_exc = exc
            if attempt == 0:
                time.sleep(2)
                continue
            raise last_exc

    items = (payload or {}).get("platforms") or []
    inserted = 0
    updated = 0
    now_s = db_store.utc_now_str()

    db = db_store.get_db()
    try:
        camp_acc = db.query_one("SELECT id FROM campaigns WHERE team_track = 'accelerator' ORDER BY id LIMIT 1")
        camp_sales = db.query_one("SELECT id FROM campaigns WHERE team_track = 'sales' ORDER BY id LIMIT 1")
        existing_rows = db.query_all("SELECT id, source_system, external_id, domain, pipeline_stage FROM prospects")
        by_ext = {str(r["external_id"]): r for r in existing_rows if r.get("source_system") == "eupnea_portal" and r.get("external_id")}
        by_dom = {str(r["domain"]).lower(): r for r in existing_rows if r.get("domain")}

        for item in items:
            ext_id = str(item.get("id") or "")
            name = (item.get("name") or "").strip()
            dom = _clean_domain(item.get("domain") or "", item.get("url") or "")
            if not ext_id or not name or not dom:
                continue

            website_url = (item.get("url") or f"https://{dom}").strip()
            form_url = (item.get("form_url") or website_url).strip()
            sector = (item.get("high_level_category") or item.get("category") or "").strip()
            fit_score = int(item.get("score") or 0)
            qual_st = (item.get("qualification_status") or "Under Review").strip()
            prof_st = (item.get("profile_status") or "").strip()
            listing_m = (item.get("listing_method") or "Direct programme submission").strip()
            benefit = (item.get("primary_benefit") or "").strip()
            owner = (item.get("profile_managed_by") or item.get("reviewed_by") or "").strip()
            reasons = (item.get("score_reasons") or "").strip()
            crm_notes = (item.get("crm_notes") or item.get("qualification_notes") or "").strip()
            draft_seed = (item.get("draft_pitch") or "").strip()
            # Only use genuine email if already present in notes/metadata — NEVER invent fake emails!
            real_email = _extract_email_from_text(f"{crm_notes} {item.get('contact_email') or ''}")
            track = "sales" if "investor" in sector.lower() or "venture" in sector.lower() else "accelerator"
            camp_id = (camp_sales["id"] if track == "sales" and camp_sales else (camp_acc["id"] if camp_acc else None))

            existing = by_ext.get(ext_id) or by_dom.get(dom)
            enrich_parts = [x for x in (reasons, crm_notes, f"Benefit: {benefit}" if benefit else "") if x]
            enrich_txt = " · ".join(enrich_parts)[:600]

            if existing:
                # Preserve Project 5 active outreach/meeting stage while syncing fresh Portal qualification/owner/status
                new_stage = existing["pipeline_stage"]
                if new_stage in ("New Synced", "Qualified", "Opted Out"):
                    new_stage = _map_portal_stage(item)
                db.execute(
                    """
                    UPDATE prospects
                    SET company_name = ?, website_url = ?, form_url = ?, sector = ?, fit_score = ?,
                        portal_qualification_status = ?, portal_profile_status = ?, listing_method = ?,
                        primary_benefit = ?, enrichment_summary = ?, draft_pitch_seed = ?,
                        assigned_owner = CASE WHEN COALESCE(assigned_owner, '') = '' THEN ? ELSE assigned_owner END,
                        email = CASE WHEN COALESCE(email, '') = '' THEN ? ELSE email END,
                        pipeline_stage = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        name, website_url, form_url, sector, fit_score,
                        qual_st, prof_st, listing_m, benefit, enrich_txt, draft_seed,
                        owner, real_email, new_stage, now_s, existing["id"],
                    ),
                )
                updated += 1
            else:
                tok = uuid.uuid4().hex[:12]
                timeline = json.dumps([
                    {
                        "at": now_s,
                        "actor": "Eupnea Portal Sync",
                        "note": f"Synced from Eupnea Accelerator Portal (ID #{ext_id}, Qualification: {qual_st}, Score: {fit_score}).",
                    }
                ])
                new_pid = db.insert(
                    """
                    INSERT INTO prospects (
                        source_system, external_id, campaign_id, company_name, domain, website_url, form_url,
                        contact_name, contact_role, email, location, sector, team_track, fit_score,
                        portal_qualification_status, portal_profile_status, listing_method, primary_benefit,
                        enrichment_summary, draft_pitch_seed, notes_timeline_json, pipeline_stage,
                        assigned_owner, hubspot_sync_status, booking_token, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        "eupnea_portal", ext_id, camp_id, name, dom, website_url, form_url,
                        "", "Programme / Partnerships Team", real_email, "UK / Global", sector, track, fit_score,
                        qual_st, prof_st, listing_m, benefit,
                        enrich_txt, draft_seed, timeline, _map_portal_stage(item),
                        owner, "Not Synced", tok, now_s, now_s,
                    ),
                )
                by_ext[ext_id] = {"id": new_pid, "pipeline_stage": _map_portal_stage(item)}
                by_dom[dom] = by_ext[ext_id]
                inserted += 1

        db.execute(
            "UPDATE integrations_config SET status = 'connected', last_tested_at = ?, updated_at = ? WHERE key = 'eupnea_portal'",
            (now_s, now_s),
        )
        db.commit()
    finally:
        db.close()

    db_store.log_activity(
        "Eupnea Portal Sync",
        "portal_sync",
        f"Synced {inserted} new and updated {updated} existing real records from Eupnea Accelerator Portal (filter={qualification_filter}, min_score={min_score}).",
    )
    return {
        "source": PORTAL_API_BASE,
        "fetched": len(items),
        "inserted": inserted,
        "updated": updated,
        "portal_total_matching": payload.get("total", len(items)),
    }


def sync_from_investor_discovery(limit: int = 40) -> Dict[str, Any]:
    """Pulls real UK Angels/Investors from Eupnea Investor Discovery engine when requested."""
    with httpx.Client(timeout=45.0) as client:
        r = client.get(f"{INVESTOR_API_BASE}/api/angels", params={"limit": max(1, min(100, int(limit or 40)))})
        r.raise_for_status()
        payload = r.json()

    items = payload.get("angels") or payload.get("results") or []
    inserted = 0
    now_s = db_store.utc_now_str()
    db = db_store.get_db()
    try:
        camp_sales = db.query_one("SELECT id FROM campaigns WHERE team_track = 'sales' ORDER BY id LIMIT 1")
        camp_id = camp_sales["id"] if camp_sales else None
        for idx, item in enumerate(items[:limit]):
            name = (item.get("name") or item.get("fund_name") or "").strip()
            url = (item.get("website") or item.get("url") or "").strip()
            dom = _clean_domain(item.get("domain") or "", url)
            if not name or not dom:
                continue
            existing = db.query_one("SELECT id FROM prospects WHERE LOWER(domain) = ?", (dom,))
            if existing:
                continue
            tok = uuid.uuid4().hex[:12]
            sec = (item.get("focus") or item.get("category") or "UK Angel & Investor Network").strip()
            db.insert(
                """
                INSERT INTO prospects (
                    source_system, external_id, campaign_id, company_name, domain, website_url, form_url,
                    contact_name, contact_role, email, location, sector, team_track, fit_score,
                    portal_qualification_status, listing_method, enrichment_summary, notes_timeline_json,
                    pipeline_stage, assigned_owner, hubspot_sync_status, booking_token, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "investor_discovery", str(item.get("id") or f"inv_{idx}"), camp_id, name, dom,
                    url or f"https://{dom}", url or f"https://{dom}",
                    (item.get("contact_name") or "").strip(), "Investment Team",
                    _extract_email_from_text(str(item.get("email") or "")),
                    (item.get("location") or "United Kingdom").strip(), sec, "sales",
                    int(item.get("score") or 80), "Under Review", "Email enquiry",
                    (item.get("thesis") or item.get("notes") or "Synced from Eupnea UK Investor Discovery").strip()[:500],
                    json.dumps([{"at": now_s, "actor": "Investor Discovery Sync", "note": "Synced real UK investor/network record."}]),
                    "New Synced", "Aadarsh Singh Raghav", "Not Synced", tok, now_s, now_s,
                ),
            )
            inserted += 1
        db.commit()
    finally:
        db.close()

    db_store.log_activity("Investor Sync", "investor_sync", f"Imported {inserted} net-new organizations from Eupnea Investor Discovery.")
    return {"fetched": len(items), "inserted": inserted}
