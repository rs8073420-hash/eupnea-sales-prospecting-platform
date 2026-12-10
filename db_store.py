"""
Project 5 Persistent Database & State Store
Supports SQLite locally + optional PostgreSQL snapshot sync via DATABASE_URL
so prospects, sequences, replies, meetings, and HubSpot sync records persist reliably.
"""

import json
import os
import sqlite3
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

try:
    import psycopg2
    HAS_PSYCOPG2 = True
except Exception:
    HAS_PSYCOPG2 = False

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("SALES_DB_PATH") or os.path.join(BASE_DIR, "eupnea_sales_p5.db")

_PG_SCHEMA_DSN = ""


def _utc_now() -> datetime:
    return datetime.utcnow()


def utc_now_str() -> str:
    return _utc_now().strftime("%Y-%m-%d %H:%M:%S")


def get_pg_dsn() -> str:
    for env_name in ("DATABASE_URL", "POSTGRES_URL", "POSTGRESQL_URL", "NEON_DATABASE_URL", "SUPABASE_DB_URL"):
        dsn = (os.environ.get(env_name) or "").strip()
        if dsn:
            if dsn.startswith("postgres://"):
                dsn = "postgresql://" + dsn[len("postgres://"):]
            return dsn
    return ""


def is_postgres_enabled() -> bool:
    return bool(get_pg_dsn() and HAS_PSYCOPG2)


def get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def init_schema() -> None:
    conn = get_db()
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS campaigns (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                team_track TEXT NOT NULL DEFAULT 'accelerator',
                icp_description TEXT DEFAULT '',
                approval_mode TEXT NOT NULL DEFAULT 'human_approval',
                daily_limit INTEGER NOT NULL DEFAULT 50,
                sender_name TEXT DEFAULT 'Eupnea Growth Team',
                sender_email TEXT DEFAULT 'outreach@eupnea.co.uk',
                status TEXT NOT NULL DEFAULT 'active',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS prospects (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                campaign_id INTEGER,
                company_name TEXT NOT NULL,
                domain TEXT NOT NULL,
                contact_name TEXT NOT NULL,
                contact_role TEXT DEFAULT 'Founder & CEO',
                email TEXT NOT NULL,
                linkedin_url TEXT DEFAULT '',
                phone TEXT DEFAULT '',
                location TEXT DEFAULT 'London, UK',
                sector TEXT DEFAULT 'B2B SaaS',
                team_track TEXT NOT NULL DEFAULT 'accelerator',
                icp_score INTEGER NOT NULL DEFAULT 80,
                enrichment_summary TEXT DEFAULT '',
                episodic_memory_json TEXT DEFAULT '[]',
                pipeline_stage TEXT NOT NULL DEFAULT 'Prospected',
                outreach_paused INTEGER NOT NULL DEFAULT 0,
                pause_reason TEXT DEFAULT '',
                assigned_owner TEXT DEFAULT 'Panagiotis Dimitrelis',
                hubspot_contact_id TEXT DEFAULT '',
                hubspot_deal_id TEXT DEFAULT '',
                hubspot_sync_status TEXT NOT NULL DEFAULT 'Pending Sync',
                hubspot_last_synced_at TEXT DEFAULT '',
                booking_token TEXT UNIQUE,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS outreach_sequences (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                prospect_id INTEGER NOT NULL,
                step_number INTEGER NOT NULL DEFAULT 1,
                channel TEXT NOT NULL DEFAULT 'email',
                subject TEXT DEFAULT '',
                body TEXT NOT NULL,
                scheduled_for TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'draft_pending_approval',
                sent_at TEXT DEFAULT '',
                hubspot_engagement_id TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                FOREIGN KEY (prospect_id) REFERENCES prospects(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS conversation_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                prospect_id INTEGER NOT NULL,
                direction TEXT NOT NULL DEFAULT 'inbound',
                channel TEXT NOT NULL DEFAULT 'email',
                sender_label TEXT DEFAULT '',
                subject TEXT DEFAULT '',
                body TEXT NOT NULL,
                ai_intent TEXT DEFAULT '',
                ai_confidence INTEGER DEFAULT 0,
                suggested_reply TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'pending_review',
                created_at TEXT NOT NULL,
                FOREIGN KEY (prospect_id) REFERENCES prospects(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS meetings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                prospect_id INTEGER NOT NULL,
                host_owner TEXT NOT NULL,
                prospect_name TEXT NOT NULL,
                prospect_email TEXT NOT NULL,
                company_name TEXT NOT NULL,
                slot_start TEXT NOT NULL,
                slot_end TEXT NOT NULL,
                timezone TEXT NOT NULL DEFAULT 'Europe/London',
                calendar_provider TEXT NOT NULL DEFAULT 'HubSpot Meetings / Outlook',
                meeting_link TEXT NOT NULL,
                handoff_brief TEXT DEFAULT '',
                hubspot_meeting_id TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'scheduled',
                created_at TEXT NOT NULL,
                FOREIGN KEY (prospect_id) REFERENCES prospects(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS integrations_config (
                key TEXT PRIMARY KEY,
                label TEXT NOT NULL,
                category TEXT NOT NULL,
                provider_name TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'sandbox_ready',
                endpoint_url TEXT DEFAULT '',
                secret_masked TEXT DEFAULT '',
                secret_value TEXT DEFAULT '',
                settings_json TEXT DEFAULT '{}',
                last_tested_at TEXT DEFAULT '',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS agent_activity_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                agent_name TEXT NOT NULL,
                action_type TEXT NOT NULL,
                prospect_id INTEGER DEFAULT 0,
                summary TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'success',
                created_at TEXT NOT NULL
            );
            """
        )
        conn.commit()
    finally:
        conn.close()


def mask_secret(val: str) -> str:
    s = (val or "").strip()
    if not s:
        return ""
    if len(s) <= 8:
        return "*" * len(s)
    return s[:4] + "*" * (len(s) - 8) + s[-4:]


def log_agent_activity(agent_name: str, action_type: str, summary: str, prospect_id: int = 0, status: str = "success") -> None:
    conn = get_db()
    try:
        conn.execute(
            """
            INSERT INTO agent_activity_logs (agent_name, action_type, prospect_id, summary, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (agent_name, action_type, prospect_id, summary, status, utc_now_str()),
        )
        conn.commit()
    finally:
        conn.close()


def seed_initial_workspace() -> None:
    """Seeds realistic Accelerator & Commercial Sales prospects, sequences, replies, meetings & integrations once."""
    conn = get_db()
    try:
        count = conn.execute("SELECT COUNT(*) FROM prospects").fetchone()[0]
        now = _utc_now()
        now_s = now.strftime("%Y-%m-%d %H:%M:%S")

        if count == 0:
            conn.execute(
                """
                INSERT INTO campaigns (name, team_track, icp_description, approval_mode, daily_limit, sender_name, sender_email, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?)
                """,
                (
                    "UK Market Entry Accelerator — Q1 Founder Outreach",
                    "accelerator",
                    "High-growth UK & EU Seed/Pre-Series A B2B tech founders seeking UK market expansion, institutional investor readiness, and advisory support.",
                    "human_approval",
                    45,
                    "Panagiotis Dimitrelis",
                    "program@eupnea.co.uk",
                    now_s,
                ),
            )
            c1 = conn.execute("SELECT last_insert_rowid()").fetchone()[0]

            conn.execute(
                """
                INSERT INTO campaigns (name, team_track, icp_description, approval_mode, daily_limit, sender_name, sender_email, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?)
                """,
                (
                    "Enterprise Advisory & Commercial Growth Pipeline",
                    "sales",
                    "UK scale-ups (15-150 employees) hiring commercial leads or expanding enterprise GTM across FinTech, HealthTech, and AI Operations.",
                    "human_approval",
                    60,
                    "Aadarsh Singh Raghav",
                    "growth@eupnea.co.uk",
                    now_s,
                ),
            )
            c2 = conn.execute("SELECT last_insert_rowid()").fetchone()[0]

            seed_prospects = [
                {
                    "campaign_id": c1,
                    "company_name": "Kestrel Carbon Intelligence",
                    "domain": "kestrelcarbon.co.uk",
                    "contact_name": "Oliver Bennett",
                    "contact_role": "Co-Founder & CEO",
                    "email": "oliver@kestrelcarbon.co.uk",
                    "linkedin_url": "https://linkedin.com/in/oliver-bennett-uk",
                    "phone": "+44 20 7946 0192",
                    "location": "London, UK",
                    "sector": "CleanTech / Carbon SaaS",
                    "team_track": "accelerator",
                    "icp_score": 94,
                    "enrichment_summary": "Closed £450k pre-seed round 4 months ago; expanding enterprise ESG reporting sales across UK logistics.",
                    "episodic_memory_json": json.dumps([
                        {"at": now_s, "agent": "Prospector Agent", "note": "Verified Seed stage & UK expansion trigger via public newsroom."},
                        {"at": now_s, "agent": "Reply Triage Agent", "note": "Prospect replied asking for times next Tuesday/Wednesday afternoon GMT."},
                    ]),
                    "pipeline_stage": "Engaged / Ready to Book",
                    "outreach_paused": 1,
                    "pause_reason": "Prospect replied with meeting intent",
                    "assigned_owner": "Panagiotis Dimitrelis",
                    "hubspot_contact_id": "hs-cnt-10421",
                    "hubspot_deal_id": "hs-deal-88101",
                    "hubspot_sync_status": "Synced (Preview)",
                },
                {
                    "campaign_id": c1,
                    "company_name": "Veridian MedFlow AI",
                    "domain": "veridianmedflow.io",
                    "contact_name": "Dr. Amelia Reid",
                    "contact_role": "Founder & Managing Director",
                    "email": "amelia@veridianmedflow.io",
                    "linkedin_url": "https://linkedin.com/in/amelia-reid-healthtech",
                    "phone": "+44 161 555 0144",
                    "location": "Manchester, UK",
                    "sector": "HealthTech / Clinical Triage",
                    "team_track": "accelerator",
                    "icp_score": 91,
                    "enrichment_summary": "NHS trust pilot underway; actively preparing UK commercial pricing & Series A investor narrative.",
                    "episodic_memory_json": json.dumps([
                        {"at": now_s, "agent": "Prospector Agent", "note": "Shortlisted for Cohort intake; deduplicated against HubSpot (net-new)."},
                        {"at": now_s, "agent": "Meeting Booker Agent", "note": "Booked 30-min Discovery Call + synced pre-call advisor brief."},
                    ]),
                    "pipeline_stage": "Meeting Booked",
                    "outreach_paused": 1,
                    "pause_reason": "Meeting booked with advisor",
                    "assigned_owner": "Panagiotis Dimitrelis",
                    "hubspot_contact_id": "hs-cnt-10422",
                    "hubspot_deal_id": "hs-deal-88102",
                    "hubspot_sync_status": "Synced (Preview)",
                },
                {
                    "campaign_id": c2,
                    "company_name": "Thames Ledger Systems",
                    "domain": "thamesledger.co.uk",
                    "contact_name": "Marcus Thorne",
                    "contact_role": "VP of Revenue",
                    "email": "m.thorne@thamesledger.co.uk",
                    "linkedin_url": "https://linkedin.com/in/marcus-thorne-revops",
                    "phone": "+44 20 7946 0845",
                    "location": "London, UK",
                    "sector": "B2B FinTech Infrastructure",
                    "team_track": "sales",
                    "icp_score": 89,
                    "enrichment_summary": "38 employees; currently hiring UK Enterprise AEs; high fit for commercial GTM acceleration.",
                    "episodic_memory_json": json.dumps([
                        {"at": now_s, "agent": "Writer Agent", "note": "Generated 3-step Email + LinkedIn outreach sequence pending rep approval."},
                    ]),
                    "pipeline_stage": "Draft Pending Approval",
                    "outreach_paused": 0,
                    "pause_reason": "",
                    "assigned_owner": "Sreelakshmi Ajith K",
                    "hubspot_contact_id": "",
                    "hubspot_deal_id": "",
                    "hubspot_sync_status": "Deduped (New to HubSpot)",
                },
                {
                    "campaign_id": c2,
                    "company_name": "Northstar Supply Chain Tech",
                    "domain": "northstarsupply.co.uk",
                    "contact_name": "Priya Patel",
                    "contact_role": "Chief Commercial Officer",
                    "email": "priya@northstarsupply.co.uk",
                    "linkedin_url": "https://linkedin.com/in/priya-patel-supplychain",
                    "phone": "+44 121 496 0228",
                    "location": "Birmingham, UK",
                    "sector": "Logistics & Supply Chain AI",
                    "team_track": "sales",
                    "icp_score": 87,
                    "enrichment_summary": "Expanding Midlands cold-chain telemetry into Northern Europe; Step 1 email sent, Step 2 due.",
                    "episodic_memory_json": json.dumps([
                        {"at": now_s, "agent": "Cadence Agent", "note": "Step 1 initial outreach dispatched; Step 2 follow-up scheduled."},
                    ]),
                    "pipeline_stage": "Outreach Active",
                    "outreach_paused": 0,
                    "pause_reason": "",
                    "assigned_owner": "Aadarsh Singh Raghav",
                    "hubspot_contact_id": "hs-cnt-10429",
                    "hubspot_deal_id": "hs-deal-88109",
                    "hubspot_sync_status": "Synced (Preview)",
                },
                {
                    "campaign_id": c1,
                    "company_name": "Clyde Robotics Lab",
                    "domain": "clyderobotics.com",
                    "contact_name": "Callum Fraser",
                    "contact_role": "CEO & Co-Founder",
                    "email": "callum@clyderobotics.com",
                    "linkedin_url": "https://linkedin.com/in/callum-fraser-robotics",
                    "phone": "+44 141 496 0712",
                    "location": "Glasgow, UK",
                    "sector": "Industrial Automation",
                    "team_track": "accelerator",
                    "icp_score": 85,
                    "enrichment_summary": "University spinout commercialising warehouse inspection robotics; strong fit for UK Market Entry cohort.",
                    "episodic_memory_json": json.dumps([
                        {"at": now_s, "agent": "Prospector Agent", "note": "Enriched from company site; awaiting sequence approval."},
                    ]),
                    "pipeline_stage": "Qualified & Enriched",
                    "outreach_paused": 0,
                    "pause_reason": "",
                    "assigned_owner": "Panagiotis Dimitrelis",
                    "hubspot_contact_id": "",
                    "hubspot_deal_id": "",
                    "hubspot_sync_status": "Pending Sync",
                },
            ]

            inserted_ids = {}
            for p in seed_prospects:
                tok = uuid.uuid4().hex[:12]
                cur = conn.execute(
                    """
                    INSERT INTO prospects (
                        campaign_id, company_name, domain, contact_name, contact_role, email,
                        linkedin_url, phone, location, sector, team_track, icp_score,
                        enrichment_summary, episodic_memory_json, pipeline_stage, outreach_paused,
                        pause_reason, assigned_owner, hubspot_contact_id, hubspot_deal_id,
                        hubspot_sync_status, hubspot_last_synced_at, booking_token, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        p["campaign_id"], p["company_name"], p["domain"], p["contact_name"], p["contact_role"], p["email"],
                        p["linkedin_url"], p["phone"], p["location"], p["sector"], p["team_track"], p["icp_score"],
                        p["enrichment_summary"], p["episodic_memory_json"], p["pipeline_stage"], p["outreach_paused"],
                        p["pause_reason"], p["assigned_owner"], p["hubspot_contact_id"], p["hubspot_deal_id"],
                        p["hubspot_sync_status"], now_s if p["hubspot_contact_id"] else "", tok, now_s, now_s,
                    ),
                )
                inserted_ids[p["domain"]] = cur.lastrowid

            # Sequences
            step1_due = (now + timedelta(hours=2)).strftime("%Y-%m-%d %H:%M")
            step2_due = (now + timedelta(days=3)).strftime("%Y-%m-%d %H:%M")
            sequences = [
                (
                    inserted_ids["thamesledger.co.uk"], 1, "email",
                    "Thames Ledger's UK enterprise rollout + quick GTM note",
                    "Hi Marcus,\n\nNoticed Thames Ledger is expanding your UK enterprise AE coverage this quarter.\n\nWe work with B2B FinTech commercial leaders to streamline pre-meeting pipeline generation and shorten founder/sales enterprise discovery cycles inside HubSpot.\n\nWould you be open to a focused 20-minute briefing next week?\n\nBest regards,\nEupnea Sales Team",
                    step1_due, "draft_pending_approval", "",
                ),
                (
                    inserted_ids["thamesledger.co.uk"], 2, "linkedin",
                    "LinkedIn Connect & Short Note",
                    "Hi Marcus — dropped a brief email regarding Thames Ledger's UK enterprise push. Happy to share the 3-step benchmark checklist we put together for FinTech revenue teams if helpful.",
                    step2_due, "draft_pending_approval", "",
                ),
                (
                    inserted_ids["northstarsupply.co.uk"], 1, "email",
                    "Northstar's Northern Europe expansion + Eupnea introduction",
                    "Hi Priya,\n\nCongratulations on scaling Northstar's cold-chain telemetry across the Midlands and Northern Europe.\n\nI'd love to share how similar logistics scale-ups automate prospect qualification and book qualified enterprise meetings directly into HubSpot.\n\nOpen to a 15-minute intro this Thursday?\n\nBest regards,\nAadarsh",
                    (now - timedelta(days=2)).strftime("%Y-%m-%d %H:%M"), "sent", (now - timedelta(days=2)).strftime("%Y-%m-%d %H:%M:%S"),
                ),
                (
                    inserted_ids["northstarsupply.co.uk"], 2, "email",
                    "Re: Northstar's Northern Europe expansion",
                    "Hi Priya,\n\nBumping this briefly in case it's relevant ahead of Q1 territory planning — happy to send over a 1-page commercial case study or book a 15-min chat directly via our calendar link.\n\nBest,\nAadarsh",
                    (now + timedelta(hours=18)).strftime("%Y-%m-%d %H:%M"), "scheduled_followup", "",
                ),
                (
                    inserted_ids["clyderobotics.com"], 1, "whatsapp",
                    "WhatsApp Executive Intro",
                    "Hi Callum, reaching out from Eupnea UK Market Entry Accelerator — we came across Clyde Robotics Lab's warehouse inspection work in Glasgow and would love to invite you to book a brief advisory intro call.",
                    step1_due, "draft_pending_approval", "",
                ),
            ]
            for seq in sequences:
                conn.execute(
                    """
                    INSERT INTO outreach_sequences (prospect_id, step_number, channel, subject, body, scheduled_for, status, sent_at, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (*seq, now_s),
                )

            # Inbox replies
            conn.execute(
                """
                INSERT INTO conversation_messages (
                    prospect_id, direction, channel, sender_label, subject, body,
                    ai_intent, ai_confidence, suggested_reply, status, created_at
                ) VALUES (?, 'inbound', 'email', ?, ?, ?, ?, ?, ?, 'pending_review', ?)
                """,
                (
                    inserted_ids["kestrelcarbon.co.uk"],
                    "Oliver Bennett <oliver@kestrelcarbon.co.uk>",
                    "Re: UK Market Entry Accelerator — Kestrel Carbon",
                    "Hi Panagiotis,\n\nThanks for reaching out — your timing is actually spot on as we are locking our UK enterprise GTM targets ahead of Q1.\n\nCould you send over a couple of available times next Tuesday or Wednesday afternoon GMT for a 25-minute call?",
                    "interested_meeting",
                    96,
                    "Hi Oliver,\n\nGreat to hear from you! We'd love to walk through Kestrel Carbon's UK enterprise GTM goals.\n\nHere are two open slots (Europe/London):\n• Tuesday 14:30 GMT\n• Wednesday 15:00 GMT\n\nYou can also pick any convenient slot directly via your personal booking link.\n\nBest regards,\nPanagiotis",
                    now_s,
                ),
            )

            # Booked Meeting example
            slot_s = (now + timedelta(days=2)).replace(hour=14, minute=0, second=0, microsecond=0)
            slot_e = slot_s + timedelta(minutes=30)
            conn.execute(
                """
                INSERT INTO meetings (
                    prospect_id, host_owner, prospect_name, prospect_email, company_name,
                    slot_start, slot_end, timezone, calendar_provider, meeting_link,
                    handoff_brief, hubspot_meeting_id, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'Europe/London', 'HubSpot Meetings / Outlook', ?, ?, 'hs-mtg-5012', 'scheduled', ?)
                """,
                (
                    inserted_ids["veridianmedflow.io"],
                    "Panagiotis Dimitrelis",
                    "Dr. Amelia Reid",
                    "amelia@veridianmedflow.io",
                    "Veridian MedFlow AI",
                    slot_s.strftime("%Y-%m-%d %H:%M"),
                    slot_e.strftime("%Y-%m-%d %H:%M"),
                    "https://meetings.hubspot.com/eupnea/veridian-medflow-intro",
                    "## Pre-Call Handoff Brief — Veridian MedFlow AI\n- **Contact:** Dr. Amelia Reid (Founder & MD, Manchester, UK)\n- **ICP Score:** 91/100 (Accelerator Cohort Track)\n- **Key Signal:** Running active NHS clinical triage pilot; preparing UK commercial pricing & Series A deck.\n- **Objective:** Confirm cohort start window + advisor matching.",
                    now_s,
                ),
            )

        # Seed Integrations idempotently
        integrations = [
            ("hubspot", "HubSpot CRM", "CRM (System of Record)", "HubSpot Private App REST API v3", "sandbox_ready", "https://api.hubapi.com", "", "", json.dumps({"portal_id": "", "pipeline_id": "default", "auto_dedupe": True, "auto_log_engagements": True})),
            ("email_outbox", "Email Sending & Inbox", "Email Infrastructure", "Microsoft 365 / Google Workspace / SMTP", "sandbox_ready", "smtp.office365.com:587", "", "", json.dumps({"daily_limit": 50, "send_window_gmt": "08:00-18:00", "track_replies": True})),
            ("calendar_booking", "Calendar & Meeting Booker", "Scheduling & Handoff", "HubSpot Meetings / Calendly / Outlook", "ready", "https://meetings.hubspot.com/eupnea", "", "", json.dumps({"slot_duration_min": 30, "timezone": "Europe/London", "auto_brief": True})),
            ("messaging_channels", "Multi-Channel Messaging", "Messaging & Social", "WhatsApp Business Cloud + LinkedIn Queue", "sandbox_ready", "https://graph.facebook.com/v19.0", "", "", json.dumps({"whatsapp_enabled": True, "linkedin_queue": True})),
            ("prospecting_ai", "AI Prospecting & Enrichment", "Lead Intelligence & Research", "Gemini 4 Hydrogen + Web/Domain Enricher", "active", "https://generativelanguage.googleapis.com", "", "", json.dumps({"dedupe_hubspot_before_draft": True, "icp_threshold": 70})),
        ]
        for key, label, cat, prov, st, ep, sm, sv, sj in integrations:
            exists = conn.execute("SELECT key FROM integrations_config WHERE key = ?", (key,)).fetchone()
            if not exists:
                conn.execute(
                    """
                    INSERT INTO integrations_config (key, label, category, provider_name, status, endpoint_url, secret_masked, secret_value, settings_json, last_tested_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?)
                    """,
                    (key, label, cat, prov, st, ep, sm, sv, sj, now_s),
                )

        act_cnt = conn.execute("SELECT COUNT(*) FROM agent_activity_logs").fetchone()[0]
        if act_cnt == 0:
            conn.execute(
                """
                INSERT INTO agent_activity_logs (agent_name, action_type, prospect_id, summary, status, created_at)
                VALUES ('Orchestrator Graph', 'startup', 0, 'Project 5 AI Sales & Prospecting Engine initialized with HubSpot sync guard, 5-agent cadence pipeline, and UK meeting booker.', 'success', ?)
                """,
                (now_s,),
            )

        conn.commit()
    finally:
        conn.close()


def _ensure_pg_backup_table(dsn: str) -> None:
    global _PG_SCHEMA_DSN
    if not dsn or not HAS_PSYCOPG2 or _PG_SCHEMA_DSN == dsn:
        return
    conn = psycopg2.connect(dsn, connect_timeout=10)
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS eupnea_p5_state_snapshot (
                    snapshot_key TEXT PRIMARY KEY,
                    payload_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
        conn.commit()
        _PG_SCHEMA_DSN = dsn
    finally:
        conn.close()


def sync_snapshot_to_postgres() -> None:
    """Optional durable snapshot to PostgreSQL whenever DATABASE_URL is configured."""
    dsn = get_pg_dsn()
    if not dsn or not HAS_PSYCOPG2:
        return
    conn = get_db()
    try:
        snap = {}
        for tbl in ("campaigns", "prospects", "outreach_sequences", "conversation_messages", "meetings", "integrations_config", "agent_activity_logs"):
            snap[tbl] = [dict(r) for r in conn.execute(f"SELECT * FROM {tbl}").fetchall()]
    finally:
        conn.close()

    try:
        _ensure_pg_backup_table(dsn)
        pg = psycopg2.connect(dsn, connect_timeout=10)
        try:
            with pg.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO eupnea_p5_state_snapshot (snapshot_key, payload_json, updated_at)
                    VALUES ('p5_workspace', %s, %s)
                    ON CONFLICT (snapshot_key) DO UPDATE SET
                        payload_json = EXCLUDED.payload_json,
                        updated_at = EXCLUDED.updated_at;
                    """,
                    (json.dumps(snap), utc_now_str()),
                )
            pg.commit()
        finally:
            pg.close()
    except Exception as e:
        print(f"Project 5 Postgres snapshot notice: {e}")


def restore_snapshot_from_postgres() -> bool:
    dsn = get_pg_dsn()
    if not dsn or not HAS_PSYCOPG2:
        return False
    try:
        _ensure_pg_backup_table(dsn)
        pg = psycopg2.connect(dsn, connect_timeout=10)
        try:
            with pg.cursor() as cur:
                cur.execute("SELECT payload_json FROM eupnea_p5_state_snapshot WHERE snapshot_key = 'p5_workspace'")
                row = cur.fetchone()
        finally:
            pg.close()
        if not row or not row[0]:
            return False
        snap = json.loads(row[0])
        if not isinstance(snap, dict) or not snap.get("prospects"):
            return False
        conn = get_db()
        try:
            conn.execute("PRAGMA foreign_keys=OFF;")
            for tbl in ("agent_activity_logs", "integrations_config", "meetings", "conversation_messages", "outreach_sequences", "prospects", "campaigns"):
                conn.execute(f"DELETE FROM {tbl}")
            for tbl in ("campaigns", "prospects", "outreach_sequences", "conversation_messages", "meetings", "integrations_config", "agent_activity_logs"):
                rows = snap.get(tbl) or []
                if not rows:
                    continue
                cols = list(rows[0].keys())
                placeholders = ", ".join(["?"] * len(cols))
                col_list = ", ".join(cols)
                for r in rows:
                    conn.execute(f"INSERT INTO {tbl} ({col_list}) VALUES ({placeholders})", [r.get(c) for c in cols])
            conn.execute("PRAGMA foreign_keys=ON;")
            conn.commit()
        finally:
            conn.close()
        return True
    except Exception as e:
        print(f"Project 5 Postgres restore notice: {e}")
        return False
