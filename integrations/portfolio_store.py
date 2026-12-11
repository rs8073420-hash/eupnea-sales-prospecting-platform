"""
Project 5 Portfolio Store (PostgreSQL / SQLite Persistent Engine)
Persists custom 1-5 criterion weights, Top-20 validation status, warm-intro
route overrides, external one-pager shares, confirmed interest flags,
speaking-slot offers (Step 06), and direct Outreach + HubSpot queueing.
"""

from __future__ import annotations

import json
import re
import uuid
from typing import Any, Dict, List, Optional

import httpx

import db_store
from integrations import hubspot_connector
from integrations import portfolio_deck_core as core


INVESTOR_DISCOVERY_BASE = "https://eupnea-investor-discovery.onrender.com"


def _norm_key(val: str) -> str:
    clean = re.sub(r"[^a-z0-9]+", "_", (val or "").strip().lower()).strip("_")
    return clean or "investor_unknown"


def _clean_domain(url_or_email: str, fallback_name: str) -> str:
    txt = (url_or_email or "").strip().lower()
    if "@" in txt and not txt.startswith("http"):
        dom = txt.split("@", 1)[-1]
    else:
        dom = re.sub(r"^https?://", "", txt).split("/")[0]
    dom = re.sub(r"^www\.", "", dom).strip()
    if not dom or "." not in dom:
        slug = re.sub(r"[^a-z0-9]+", "", (fallback_name or "investor").lower())[:28] or "investor"
        return f"{slug}.vc"
    return dom


def ensure_portfolio_tables(db: Optional[db_store.UnifiedDB] = None) -> None:
    own = db is None
    conn = db or db_store.get_db()
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS portfolio_weights (
                startup_code TEXT PRIMARY KEY,
                weights_json TEXT NOT NULL,
                updated_at TEXT DEFAULT ''
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS portfolio_match_state (
                state_key TEXT PRIMARY KEY,
                startup_code TEXT NOT NULL,
                investor_key TEXT NOT NULL,
                investor_name TEXT DEFAULT '',
                validation_status TEXT DEFAULT 'pending',
                warm_intro_override TEXT DEFAULT '',
                one_pager_shared INTEGER DEFAULT 0,
                one_pager_shared_at TEXT DEFAULT '',
                confirmed_interest INTEGER DEFAULT 0,
                speaking_slot_status TEXT DEFAULT 'none',
                outreach_prospect_id INTEGER DEFAULT NULL,
                review_notes TEXT DEFAULT '',
                updated_at TEXT DEFAULT ''
            )
            """
        )
        conn.commit()
    finally:
        if own:
            conn.close()


def _get_weights_map() -> Dict[str, Dict[str, int]]:
    db = db_store.get_db()
    try:
        ensure_portfolio_tables(db)
        rows = db.query_all("SELECT startup_code, weights_json FROM portfolio_weights")
        out: Dict[str, Dict[str, int]] = {}
        for r in rows:
            try:
                out[r["startup_code"].upper()] = json.loads(r["weights_json"])
            except Exception:
                pass
        return out
    finally:
        db.close()


def _get_match_states(startup_code: str) -> Dict[str, Dict[str, Any]]:
    db = db_store.get_db()
    try:
        ensure_portfolio_tables(db)
        rows = db.query_all(
            "SELECT * FROM portfolio_match_state WHERE startup_code = ?",
            (startup_code.strip().upper(),),
        )
        out: Dict[str, Dict[str, Any]] = {}
        for r in rows:
            out[r["investor_key"]] = r
            out[_norm_key(r["investor_key"])] = r
        return out
    finally:
        db.close()


def get_portfolio_overview() -> Dict[str, Any]:
    weights_map = _get_weights_map()
    startups_out = []
    db = db_store.get_db()
    try:
        ensure_portfolio_tables(db)
        all_states = db.query_all("SELECT * FROM portfolio_match_state")
    finally:
        db.close()

    by_code: Dict[str, List[Dict[str, Any]]] = {}
    for row in all_states:
        by_code.setdefault((row.get("startup_code") or "").upper(), []).append(row)

    for s in core.PORTFOLIO_STARTUPS:
        code = s["code"]
        rows = by_code.get(code, [])
        startups_out.append({
            **s,
            "weights": weights_map.get(code, dict(core.DEFAULT_RUBRIC_WEIGHTS)),
            "roadmap_metrics": {
                "validated_count": sum(1 for r in rows if r.get("validation_status") == "validated"),
                "shared_count": sum(1 for r in rows if int(r.get("one_pager_shared") or 0) > 0),
                "confirmed_interest_count": sum(1 for r in rows if int(r.get("confirmed_interest") or 0) > 0),
                "speaking_slots_count": sum(1 for r in rows if r.get("speaking_slot_status") in ("offered", "confirmed")),
            },
        })

    return {
        "status": "success",
        "startups": startups_out,
        "rubric": core.SIX_CRITERIA_RUBRIC,
        "default_weights": core.DEFAULT_RUBRIC_WEIGHTS,
        "roadmap_steps": core.ROADMAP_STEPS,
        "investor_pool_size": len(core.load_verified_investor_pool()),
    }


def get_startup_top20(
    startup_code: str,
    weights_override: Optional[Dict[str, int]] = None,
    top_n: int = 20,
) -> Dict[str, Any]:
    weights_map = _get_weights_map()
    code = startup_code.strip().upper()
    weights = weights_override if isinstance(weights_override, dict) else weights_map.get(code)
    scored = core.score_top20_for_startup(code, custom_weights=weights, top_n=top_n)
    states = _get_match_states(code)

    db = db_store.get_db()
    try:
        prospects = db.query_all(
            "SELECT id, company_name, email, pipeline_stage, hubspot_sync_status FROM prospects WHERE source_system = 'investor_discovery'"
        )
    finally:
        db.close()

    by_id = {int(p["id"]): p for p in prospects if p.get("id")}
    by_name = {(p.get("company_name") or "").strip().lower(): p for p in prospects}

    enriched = []
    for m in scored["matches"]:
        norm_k = _norm_key(m.get("investor_key") or m.get("investor_name", ""))
        st = states.get(norm_k) or states.get(m.get("investor_key", ""), {})
        pid = st.get("outreach_prospect_id")
        prow = (pid and by_id.get(int(pid))) or by_name.get(m.get("investor_name", "").strip().lower())
        enriched.append({
            **m,
            "validation_status": st.get("validation_status", "pending"),
            "warm_intro_route_effective": (st.get("warm_intro_override") or "").strip() or m.get("warm_intro_route", ""),
            "warm_intro_override": st.get("warm_intro_override", ""),
            "one_pager_shared": bool(int(st.get("one_pager_shared") or 0)),
            "one_pager_shared_at": st.get("one_pager_shared_at", ""),
            "confirmed_interest": bool(int(st.get("confirmed_interest") or 0)),
            "speaking_slot_status": st.get("speaking_slot_status", "none"),
            "outreach_prospect_id": int(prow["id"]) if prow else pid,
            "pipeline_stage": prow.get("pipeline_stage", "") if prow else "",
            "hubspot_sync_status": prow.get("hubspot_sync_status", "") if prow else "",
            "review_notes": st.get("review_notes", ""),
        })

    scored["matches"] = enriched
    return {"status": "success", **scored}


def save_weights(startup_code: str, custom_weights: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    startup = core.get_startup_by_code(startup_code)
    if not startup:
        raise ValueError(f"Unknown startup '{startup_code}'")
    norm_w = core.normalize_weights(custom_weights)
    now_s = db_store.utc_now_str()
    db = db_store.get_db()
    try:
        ensure_portfolio_tables(db)
        row = db.query_one("SELECT startup_code FROM portfolio_weights WHERE startup_code = ?", (startup["code"],))
        if row:
            db.execute(
                "UPDATE portfolio_weights SET weights_json = ?, updated_at = ? WHERE startup_code = ?",
                (json.dumps(norm_w), now_s, startup["code"]),
            )
        else:
            db.execute(
                "INSERT INTO portfolio_weights (startup_code, weights_json, updated_at) VALUES (?, ?, ?)",
                (startup["code"], json.dumps(norm_w), now_s),
            )
        db.commit()
    finally:
        db.close()
    db_store.log_activity("Portfolio Rubric", "save_weights", f"Updated 1-5 criterion weights for Startup {startup['code']} ({startup['name']}).")
    return {"status": "success", "startup_code": startup["code"], "weights": norm_w}


def upsert_match_state(
    startup_code: str,
    investor_key: str,
    investor_name: str = "",
    validation_status: Optional[str] = None,
    warm_intro_override: Optional[str] = None,
    one_pager_shared: Optional[bool] = None,
    confirmed_interest: Optional[bool] = None,
    speaking_slot_status: Optional[str] = None,
    outreach_prospect_id: Optional[int] = None,
    review_notes: Optional[str] = None,
) -> Dict[str, Any]:
    startup = core.get_startup_by_code(startup_code)
    if not startup:
        raise ValueError(f"Unknown startup '{startup_code}'")
    code = startup["code"]
    inv_norm = _norm_key(investor_key or investor_name)
    state_key = f"{code}::{inv_norm}"
    now_s = db_store.utc_now_str()

    db = db_store.get_db()
    try:
        ensure_portfolio_tables(db)
        row = db.query_one("SELECT * FROM portfolio_match_state WHERE state_key = ?", (state_key,))
        curr = dict(row) if row else {
            "state_key": state_key,
            "startup_code": code,
            "investor_key": inv_norm,
            "investor_name": investor_name,
            "validation_status": "pending",
            "warm_intro_override": "",
            "one_pager_shared": 0,
            "one_pager_shared_at": "",
            "confirmed_interest": 0,
            "speaking_slot_status": "none",
            "outreach_prospect_id": None,
            "review_notes": "",
            "updated_at": now_s,
        }
        if investor_name:
            curr["investor_name"] = investor_name.strip()
        if validation_status is not None and validation_status in ("pending", "validated", "hold"):
            curr["validation_status"] = validation_status
        if warm_intro_override is not None:
            curr["warm_intro_override"] = warm_intro_override.strip()
        if one_pager_shared is not None:
            curr["one_pager_shared"] = 1 if one_pager_shared else 0
            if one_pager_shared and not curr.get("one_pager_shared_at"):
                curr["one_pager_shared_at"] = now_s
        if confirmed_interest is not None:
            curr["confirmed_interest"] = 1 if confirmed_interest else 0
        if speaking_slot_status is not None and speaking_slot_status in ("none", "offered", "confirmed"):
            curr["speaking_slot_status"] = speaking_slot_status
            if speaking_slot_status != "none":
                curr["confirmed_interest"] = 1
        if outreach_prospect_id is not None:
            curr["outreach_prospect_id"] = int(outreach_prospect_id)
        if review_notes is not None:
            curr["review_notes"] = review_notes.strip()
        curr["updated_at"] = now_s

        if row:
            db.execute(
                """
                UPDATE portfolio_match_state
                SET investor_name = ?, validation_status = ?, warm_intro_override = ?,
                    one_pager_shared = ?, one_pager_shared_at = ?, confirmed_interest = ?,
                    speaking_slot_status = ?, outreach_prospect_id = ?, review_notes = ?, updated_at = ?
                WHERE state_key = ?
                """,
                (
                    curr["investor_name"], curr["validation_status"], curr["warm_intro_override"],
                    int(curr["one_pager_shared"]), curr["one_pager_shared_at"], int(curr["confirmed_interest"]),
                    curr["speaking_slot_status"], curr["outreach_prospect_id"], curr["review_notes"], curr["updated_at"],
                    state_key,
                ),
            )
        else:
            db.execute(
                """
                INSERT INTO portfolio_match_state (
                    state_key, startup_code, investor_key, investor_name, validation_status,
                    warm_intro_override, one_pager_shared, one_pager_shared_at,
                    confirmed_interest, speaking_slot_status, outreach_prospect_id, review_notes, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    curr["state_key"], curr["startup_code"], curr["investor_key"], curr["investor_name"],
                    curr["validation_status"], curr["warm_intro_override"], int(curr["one_pager_shared"]),
                    curr["one_pager_shared_at"], int(curr["confirmed_interest"]),
                    curr["speaking_slot_status"], curr["outreach_prospect_id"], curr["review_notes"], curr["updated_at"],
                ),
            )
        db.commit()
    finally:
        db.close()

    if speaking_slot_status in ("offered", "confirmed"):
        db_store.log_activity(
            "Speaking Slot Coordinator",
            "speaking_slot_offered",
            f"Startup {code}: Speaking slot '{speaking_slot_status}' for confirmed-interest investor {curr['investor_name']}.",
            prospect_id=curr.get("outreach_prospect_id"),
        )
    return {
        **curr,
        "one_pager_shared": bool(int(curr["one_pager_shared"] or 0)),
        "confirmed_interest": bool(int(curr["confirmed_interest"] or 0)),
    }


def queue_investor_one_pager_outreach(
    startup_code: str,
    investor_key: str,
    base_url: str = "",
) -> Dict[str, Any]:
    """
    Step 05 Execution:
      1. Locates the scored investor match for startup_code.
      2. Inserts or updates the investor in `prospects` (zero duplicates).
      3. Drafts bespoke Email + LinkedIn outreach using ONLY Centre Investor-Facing content
         and linking the external one-pager `/one-pager/{code}` (never internal notes!).
      4. Marks `one_pager_shared = True` and syncs to HubSpot CRM.
    """
    data = get_startup_top20(startup_code, top_n=0)
    startup = data["startup"]
    norm_target = _norm_key(investor_key)
    match = next(
        (m for m in data["matches"] if _norm_key(m.get("investor_key") or "") == norm_target or m.get("investor_key") == investor_key),
        None,
    )
    if not match:
        raise ValueError(f"Investor '{investor_key}' not found for Startup {startup_code}")

    centre = startup["centre_investor_facing"]
    clean_base = (base_url or "").rstrip("/")
    one_pager_url = f"{clean_base}/one-pager/{startup['code']}" if clean_base else f"/one-pager/{startup['code']}"
    inv_name = match["investor_name"]
    contact_email = (match.get("contact_email") or "").strip()
    contact_name = (match.get("contact_name") or inv_name).strip()
    domain = _clean_domain(match.get("website") or contact_email, inv_name)
    now_s = db_store.utc_now_str()

    db = db_store.get_db()
    try:
        camp = db.query_one("SELECT id FROM campaigns WHERE team_track = 'sales' ORDER BY id LIMIT 1")
        camp_id = camp["id"] if camp else None

        existing = db.query_one(
            "SELECT * FROM prospects WHERE (LOWER(email) = ? AND email != '') OR LOWER(company_name) = ?",
            (contact_email.lower() or "__none__", inv_name.lower()),
        )
        if existing:
            pid = int(existing["id"])
            tok = existing.get("booking_token") or uuid.uuid4().hex[:12]
            db.execute(
                """
                UPDATE prospects
                SET pipeline_stage = 'Outreach Drafted', fit_score = ?, enrichment_summary = ?,
                    draft_pitch_seed = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    int(round(match["weighted_score"])),
                    f"Cohort {startup['code']} ({startup['name']}) · Score {match['weighted_score']}% ({match['raw_score_30']}/30): {match['matching_rationale']}",
                    match["warm_intro_route_effective"],
                    now_s,
                    pid,
                ),
            )
        else:
            tok = uuid.uuid4().hex[:12]
            pid = db.insert(
                """
                INSERT INTO prospects (
                    source_system, external_id, campaign_id, company_name, domain, website_url,
                    contact_name, contact_role, email, linkedin_url, location, sector, team_track,
                    fit_score, portal_qualification_status, portal_profile_status, listing_method,
                    primary_benefit, enrichment_summary, draft_pitch_seed, notes_timeline_json,
                    pipeline_stage, assigned_owner, hubspot_sync_status, booking_token, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "investor_discovery",
                    f"{startup['code']}_{match['investor_key']}",
                    camp_id,
                    inv_name,
                    domain,
                    match.get("website") or f"https://{domain}",
                    contact_name,
                    match.get("contact_role") or match.get("category"),
                    contact_email,
                    match.get("linkedin_url") or "",
                    match.get("hq_location") or "UK",
                    ", ".join(match.get("sectors") or [])[:120] or startup["sector_label"],
                    "sales",
                    int(round(match["weighted_score"])),
                    "Qualified",
                    "Top-20 Matched",
                    match.get("warm_intro_channel") or "Warm Advisory Intro",
                    f"Startup {startup['code']} ({startup['name']}) External One-Pager",
                    f"Weighted {match['weighted_score']}% ({match['raw_score_30']}/30): {match['matching_rationale']}",
                    match["warm_intro_route_effective"],
                    json.dumps([{"ts": now_s, "note": f"Matched to Cohort Startup {startup['code']} ({startup['name']})"}]),
                    "Outreach Drafted",
                    "Panagiotis Dimitrelis",
                    "Pending Sync",
                    tok,
                    now_s,
                    now_s,
                ),
            )

        booking_url = f"{clean_base}/book/{tok}" if clean_base else f"/book/{tok}"
        first_name = contact_name.split()[0] if contact_name else "there"

        # Strictly Centre Investor-Facing summary (NO Right Internal Notes!)
        snap_bullets = "\n".join(f"- {it['label']}: {it['value']} ({it['provenance']})" for it in centre["snapshot"])
        email_subject = f"Warm Intro ({startup['name']} · {startup['sector_label']}): {startup['corridor_headline']}"
        email_body = (
            f"Hi {first_name},\n\n"
            f"Through Eupnea's UK Market Entry Accelerator, we matched {inv_name} as a Top-{match['rank']} fit "
            f"({match['weighted_score']}% alignment) for {startup['name']} ({startup['sector_label']}).\n\n"
            f"Why {startup['name']} fits your thesis:\n"
            f"{centre['pitch']}\n\n"
            f"Verified Snapshot:\n{snap_bullets}\n\n"
            f"Ideal Investor Focus: {centre['ideal_investor']}\n\n"
            f"External One-Pager Deck: {one_pager_url}\n"
            f"Intro Call Booking Link: {booking_url}\n\n"
            f"Best regards,\nEupnea Capital & Accelerator Team"
        )
        li_subject = f"LinkedIn Note · {startup['name']} x {inv_name}"
        li_body = (
            f"Hi {first_name}, Eupnea's UK Accelerator matched {inv_name} cleanly for {startup['name']} "
            f"({startup['sector_label']}, {startup['corridor_headline']}). External one-pager: {one_pager_url} — open to a 20-min intro?"
        )[:295]

        # Avoid duplicate pending Step 1 drafts for the same startup+investor subject
        existing_step = db.query_one(
            "SELECT id FROM outreach_sequences WHERE prospect_id = ? AND channel = 'email' AND subject = ?",
            (pid, email_subject),
        )
        created_seq = 0
        if not existing_step:
            db.execute(
                """
                INSERT INTO outreach_sequences (prospect_id, step_number, channel, subject, body, scheduled_for, status, created_at)
                VALUES (?, 1, 'email', ?, ?, 'Immediate (Approval Gate)', 'pending_approval', ?)
                """,
                (pid, email_subject, email_body, now_s),
            )
            db.execute(
                """
                INSERT INTO outreach_sequences (prospect_id, step_number, channel, subject, body, scheduled_for, status, created_at)
                VALUES (?, 1, 'linkedin', ?, ?, 'Immediate (Approval Gate)', 'pending_approval', ?)
                """,
                (pid, li_subject, li_body, now_s),
            )
            created_seq = 2

        prospect_row = db.query_one("SELECT * FROM prospects WHERE id = ?", (pid,))
        db.commit()
    finally:
        db.close()

    next_val = "validated" if match.get("validation_status") in ("pending", "") else match.get("validation_status")
    state = upsert_match_state(
        startup_code=startup["code"],
        investor_key=match["investor_key"],
        investor_name=inv_name,
        validation_status=next_val,
        one_pager_shared=True,
        outreach_prospect_id=pid,
    )
    hs_res = hubspot_connector.sync_prospect_to_hubspot(prospect_row)
    db_store.log_activity(
        "External One-Pager Dispatcher",
        "share_one_pager",
        f"Queued External One-Pager ({startup['name']}) for Top-{match['rank']} matched investor {inv_name}.",
        prospect_id=pid,
    )
    return {
        "status": "success",
        "prospect_id": pid,
        "one_pager_url": one_pager_url,
        "outreach_steps_created": created_seq,
        "hubspot": hs_res,
        "state": state,
    }


def sync_live_investors_from_p2() -> Dict[str, Any]:
    """Refreshes cached real investors from Project 2 live service when awake, preserving existing pool on timeout."""
    pool = core.load_verified_investor_pool()
    fetched = 0
    try:
        with httpx.Client(timeout=25.0) as client:
            ra = client.get(f"{INVESTOR_DISCOVERY_BASE}/api/angels")
            rv = client.get(f"{INVESTOR_DISCOVERY_BASE}/api/investors")
            items: List[Dict[str, Any]] = []
            if rv.status_code == 200:
                for vc in (rv.json().get("investors") or rv.json().get("matches") or []):
                    items.append({
                        "id": vc.get("id") or vc.get("fund_name"),
                        "fund_or_network_name": vc.get("fund_name", "Venture Fund"),
                        "category": "Institutional VC",
                        "hq_location": vc.get("location", "London, UK"),
                        "website": vc.get("website", ""),
                        "stages": vc.get("stages", ["Pre-Seed", "Seed"]),
                        "sectors": vc.get("sectors", []),
                        "cheque_min_gbp": int(vc.get("check_size_min_gbp", 0) or 0),
                        "cheque_max_gbp": int(vc.get("check_size_max_gbp", 1000000) or 1000000),
                        "portfolio": vc.get("portfolio", []),
                        "thesis": vc.get("thesis", ""),
                        "is_seis_eis": False,
                        "decision_makers": [{"name": vc.get("lead_partner", ""), "title": vc.get("partner_title", "Partner"), "email": vc.get("partner_email", ""), "linkedin": vc.get("partner_linkedin", "")}],
                        "access_route": "Partner Warm Intro / Direct Email",
                    })
            if ra.status_code == 200:
                for ang in (ra.json().get("angels") or ra.json().get("investors") or []):
                    items.append({
                        "id": ang.get("id") or ang.get("name"),
                        "fund_or_network_name": ang.get("name", "UK Angel"),
                        "category": ang.get("category", "Angel Network"),
                        "hq_location": ang.get("location", "UK Wide"),
                        "website": ang.get("website", ""),
                        "stages": ang.get("stages", ["Pre-Seed", "Seed"]),
                        "sectors": ang.get("sectors", []),
                        "cheque_min_gbp": int(ang.get("cheque_min_gbp", 25000) or 25000),
                        "cheque_max_gbp": int(ang.get("cheque_max_gbp", 250000) or 250000),
                        "portfolio": ang.get("portfolio", []),
                        "thesis": ang.get("thesis", ""),
                        "is_seis_eis": bool(ang.get("is_seis_eis", True)),
                        "decision_makers": [{"name": ang.get("lead_contact", ""), "title": ang.get("contact_role", "Angel Lead"), "email": ang.get("contact_email", ""), "linkedin": ang.get("linkedin", "")}],
                        "access_route": ang.get("access_route", "Direct Intro"),
                    })
            if len(items) >= len(pool):
                core.CACHE_FILE.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
                fetched = len(items)
                pool = items
    except Exception as exc:
        return {"status": "cached_fallback", "pool_count": len(pool), "notice": str(exc)}
    return {"status": "synced_live", "fetched": fetched, "pool_count": len(pool)}
