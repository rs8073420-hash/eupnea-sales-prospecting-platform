"""
Project 5 Permanent Relational Database Layer
Uses PostgreSQL directly (dedicated isolated schema `sales_p5`) whenever DATABASE_URL
is configured so SQL data never resets across server restarts or deployments.
Automatically falls back to local SQLite only for offline local testing.
"""

import json
import os
import sqlite3
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence

try:
    import psycopg2
    import psycopg2.extras
    HAS_PSYCOPG2 = True
except Exception:
    HAS_PSYCOPG2 = False

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("SALES_DB_PATH") or os.path.join(BASE_DIR, "eupnea_sales_p5.db")
PG_SCHEMA = "sales_p5"


def utc_now_str() -> str:
    return datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")


def get_pg_dsn() -> str:
    for env_name in ("P5_DATABASE_URL", "DATABASE_URL", "POSTGRES_URL", "POSTGRESQL_URL", "NEON_DATABASE_URL", "SUPABASE_DB_URL"):
        dsn = (os.environ.get(env_name) or "").strip()
        if dsn:
            if dsn.startswith("postgres://"):
                dsn = "postgresql://" + dsn[len("postgres://"):]
            return dsn
    return ""


def is_postgres_active() -> bool:
    return bool(get_pg_dsn() and HAS_PSYCOPG2)


def get_storage_info() -> Dict[str, Any]:
    pg = is_postgres_active()
    return {
        "engine": "postgresql" if pg else "sqlite",
        "schema": PG_SCHEMA if pg else "main",
        "persistent": pg,
        "postgres_connected": pg,
    }


def mask_secret(val: str) -> str:
    s = (val or "").strip()
    if not s:
        return ""
    if len(s) <= 8:
        return "*" * len(s)
    return s[:4] + "*" * (len(s) - 8) + s[-4:]


class UnifiedDB:
    """Thin dual-backend SQL wrapper (PostgreSQL schema `sales_p5` or local SQLite)."""

    def __init__(self) -> None:
        self.pg_dsn = get_pg_dsn()
        self.is_pg = bool(self.pg_dsn and HAS_PSYCOPG2)
        if self.is_pg:
            self.conn = psycopg2.connect(self.pg_dsn, connect_timeout=10)
            with self.conn.cursor() as cur:
                cur.execute(f"CREATE SCHEMA IF NOT EXISTS {PG_SCHEMA};")
                cur.execute(f"SET search_path TO {PG_SCHEMA}, public;")
            self.conn.commit()
        else:
            self.conn = sqlite3.connect(DB_PATH, timeout=30.0)
            self.conn.row_factory = sqlite3.Row
            self.conn.execute("PRAGMA journal_mode=WAL;")
            self.conn.execute("PRAGMA foreign_keys=ON;")

    def _adapt(self, sql: str) -> str:
        return sql.replace("?", "%s") if self.is_pg else sql

    def execute(self, sql: str, params: Sequence[Any] = ()) -> None:
        q = self._adapt(sql)
        if self.is_pg:
            with self.conn.cursor() as cur:
                cur.execute(q, tuple(params))
        else:
            self.conn.execute(q, tuple(params))

    def insert(self, sql: str, params: Sequence[Any] = ()) -> int:
        if self.is_pg:
            q = self._adapt(sql).rstrip().rstrip(";") + " RETURNING id;"
            with self.conn.cursor() as cur:
                cur.execute(q, tuple(params))
                row = cur.fetchone()
                return int(row[0]) if row else 0
        cur = self.conn.execute(sql, tuple(params))
        return int(cur.lastrowid)

    def query_all(self, sql: str, params: Sequence[Any] = ()) -> List[Dict[str, Any]]:
        q = self._adapt(sql)
        if self.is_pg:
            with self.conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(q, tuple(params))
                return [dict(r) for r in cur.fetchall()]
        rows = self.conn.execute(q, tuple(params)).fetchall()
        return [dict(r) for r in rows]

    def query_one(self, sql: str, params: Sequence[Any] = ()) -> Optional[Dict[str, Any]]:
        rows = self.query_all(sql, params)
        return rows[0] if rows else None

    def commit(self) -> None:
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()


def get_db() -> UnifiedDB:
    return UnifiedDB()


def init_schema() -> None:
    db = get_db()
    pk = "SERIAL PRIMARY KEY" if db.is_pg else "INTEGER PRIMARY KEY AUTOINCREMENT"
    try:
        statements = [
            f"""
            CREATE TABLE IF NOT EXISTS campaigns (
                id {pk},
                name TEXT NOT NULL,
                team_track TEXT NOT NULL DEFAULT 'accelerator',
                icp_description TEXT DEFAULT '',
                approval_mode TEXT NOT NULL DEFAULT 'human_approval',
                daily_limit INTEGER NOT NULL DEFAULT 50,
                sender_name TEXT DEFAULT 'Panagiotis Dimitrelis',
                sender_email TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'active',
                created_at TEXT NOT NULL
            );
            """,
            f"""
            CREATE TABLE IF NOT EXISTS prospects (
                id {pk},
                source_system TEXT NOT NULL DEFAULT 'manual',
                external_id TEXT DEFAULT '',
                campaign_id INTEGER,
                company_name TEXT NOT NULL,
                domain TEXT NOT NULL,
                website_url TEXT DEFAULT '',
                form_url TEXT DEFAULT '',
                contact_name TEXT DEFAULT '',
                contact_role TEXT DEFAULT '',
                email TEXT DEFAULT '',
                linkedin_url TEXT DEFAULT '',
                phone TEXT DEFAULT '',
                location TEXT DEFAULT 'UK / Global',
                sector TEXT DEFAULT '',
                team_track TEXT NOT NULL DEFAULT 'accelerator',
                fit_score INTEGER NOT NULL DEFAULT 0,
                portal_qualification_status TEXT DEFAULT 'Under Review',
                portal_profile_status TEXT DEFAULT '',
                listing_method TEXT DEFAULT '',
                primary_benefit TEXT DEFAULT '',
                enrichment_summary TEXT DEFAULT '',
                draft_pitch_seed TEXT DEFAULT '',
                notes_timeline_json TEXT DEFAULT '[]',
                pipeline_stage TEXT NOT NULL DEFAULT 'New Synced',
                outreach_paused INTEGER NOT NULL DEFAULT 0,
                pause_reason TEXT DEFAULT '',
                assigned_owner TEXT DEFAULT '',
                hubspot_contact_id TEXT DEFAULT '',
                hubspot_deal_id TEXT DEFAULT '',
                hubspot_sync_status TEXT NOT NULL DEFAULT 'Not Synced',
                hubspot_last_synced_at TEXT DEFAULT '',
                booking_token TEXT UNIQUE,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """,
            f"""
            CREATE TABLE IF NOT EXISTS outreach_sequences (
                id {pk},
                prospect_id INTEGER NOT NULL REFERENCES prospects(id) ON DELETE CASCADE,
                step_number INTEGER NOT NULL DEFAULT 1,
                channel TEXT NOT NULL DEFAULT 'email',
                subject TEXT DEFAULT '',
                body TEXT NOT NULL,
                scheduled_for TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'draft_pending_approval',
                sent_at TEXT DEFAULT '',
                hubspot_engagement_id TEXT DEFAULT '',
                created_at TEXT NOT NULL
            );
            """,
            f"""
            CREATE TABLE IF NOT EXISTS conversation_messages (
                id {pk},
                prospect_id INTEGER NOT NULL REFERENCES prospects(id) ON DELETE CASCADE,
                direction TEXT NOT NULL DEFAULT 'inbound',
                channel TEXT NOT NULL DEFAULT 'email',
                sender_label TEXT DEFAULT '',
                subject TEXT DEFAULT '',
                body TEXT NOT NULL,
                reply_intent TEXT DEFAULT '',
                intent_confidence INTEGER DEFAULT 0,
                suggested_reply TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'pending_review',
                created_at TEXT NOT NULL
            );
            """,
            f"""
            CREATE TABLE IF NOT EXISTS meetings (
                id {pk},
                prospect_id INTEGER NOT NULL REFERENCES prospects(id) ON DELETE CASCADE,
                host_owner TEXT NOT NULL,
                prospect_name TEXT NOT NULL,
                prospect_email TEXT DEFAULT '',
                company_name TEXT NOT NULL,
                slot_start TEXT NOT NULL,
                slot_end TEXT NOT NULL,
                timezone TEXT NOT NULL DEFAULT 'Europe/London',
                calendar_provider TEXT NOT NULL DEFAULT 'HubSpot Meetings / Outlook',
                meeting_link TEXT NOT NULL,
                handoff_brief TEXT DEFAULT '',
                hubspot_meeting_id TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'scheduled',
                created_at TEXT NOT NULL
            );
            """,
            f"""
            CREATE TABLE IF NOT EXISTS integrations_config (
                key TEXT PRIMARY KEY,
                label TEXT NOT NULL,
                category TEXT NOT NULL,
                provider_name TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'not_connected',
                endpoint_url TEXT DEFAULT '',
                secret_masked TEXT DEFAULT '',
                secret_value TEXT DEFAULT '',
                settings_json TEXT DEFAULT '{{}}',
                last_tested_at TEXT DEFAULT '',
                updated_at TEXT NOT NULL
            );
            """,
            f"""
            CREATE TABLE IF NOT EXISTS activity_logs (
                id {pk},
                actor_name TEXT NOT NULL,
                action_type TEXT NOT NULL,
                prospect_id INTEGER DEFAULT 0,
                summary TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'success',
                created_at TEXT NOT NULL
            );
            """,
        ]
        for sql in statements:
            db.execute(sql)

        def _ensure_col(table: str, col: str, pg_type: str, sqlite_type: str) -> None:
            if db.is_pg:
                db.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {col} {pg_type};")
            else:
                cols = {r["name"] for r in db.query_all(f"PRAGMA table_info({table})")}
                if col not in cols:
                    db.execute(f"ALTER TABLE {table} ADD COLUMN {col} {sqlite_type};")

        _ensure_col("campaigns", "channels_json", "TEXT DEFAULT '[\"email\",\"linkedin\"]'", "TEXT DEFAULT '[\"email\",\"linkedin\"]'")
        _ensure_col("campaigns", "follow_up_cadence", "TEXT DEFAULT 'Day 0 Intro · Day 2 LinkedIn · Day 5 Follow-up · Day 9 Check-in'", "TEXT DEFAULT 'Day 0 Intro · Day 2 LinkedIn · Day 5 Follow-up · Day 9 Check-in'")
        _ensure_col("campaigns", "auto_pause_on_reply", "INTEGER DEFAULT 1", "INTEGER DEFAULT 1")
        _ensure_col("campaigns", "playbook_notes", "TEXT DEFAULT ''", "TEXT DEFAULT ''")
        db.commit()
    finally:
        db.close()


def log_activity(actor_name: str, action_type: str, summary: str, prospect_id: int = 0, status: str = "success") -> None:
    db = get_db()
    try:
        db.execute(
            "INSERT INTO activity_logs (actor_name, action_type, prospect_id, summary, status, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (actor_name, action_type, prospect_id, summary, status, utc_now_str()),
        )
        db.commit()
    finally:
        db.close()


def ensure_default_campaigns_and_integrations() -> None:
    """Creates clean default campaign tracks & integration slots ONLY — zero fake prospects, replies, or meetings."""
    db = get_db()
    now_s = utc_now_str()
    try:
        cnt_c = db.query_one("SELECT COUNT(*) AS c FROM campaigns")
        if not cnt_c or int(cnt_c["c"]) == 0:
            db.execute(
                """
                INSERT INTO campaigns (
                    name, team_track, icp_description, approval_mode, daily_limit,
                    sender_name, sender_email, channels_json, follow_up_cadence,
                    auto_pause_on_reply, playbook_notes, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "UK Accelerator & Ecosystem Partnerships",
                    "accelerator",
                    "Qualified hubs, directories, founder networks, and institutional partners synced from Eupnea Accelerator Portal.",
                    "human_approval",
                    50,
                    "Panagiotis Dimitrelis",
                    "",
                    json.dumps(["email", "portal_form", "linkedin"]),
                    "Day 0 Intro · Day 2 LinkedIn · Day 5 Follow-up · Day 9 Final Check-in",
                    1,
                    "Focus on co-referral partnerships, programme directory placement, and partner briefings before booking a 20-min call.",
                    "active",
                    now_s,
                ),
            )
            db.execute(
                """
                INSERT INTO campaigns (
                    name, team_track, icp_description, approval_mode, daily_limit,
                    sender_name, sender_email, channels_json, follow_up_cadence,
                    auto_pause_on_reply, playbook_notes, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "Commercial Sales & Founder Outreach",
                    "sales",
                    "B2B startups, enterprise partners, investors, and HubSpot-qualified sales targets up to booked meeting.",
                    "human_approval",
                    60,
                    "Sreelakshmi Ajith K",
                    "",
                    json.dumps(["email", "linkedin", "whatsapp"]),
                    "Day 0 Value Note · Day 2 LinkedIn · Day 4 WhatsApp · Day 7 Follow-up",
                    1,
                    "High-intent founder/investor qualification ending at a booked 30-min advisor call & HubSpot deal handoff.",
                    "active",
                    now_s,
                ),
            )

        integrations = [
            ("eupnea_portal", "Eupnea Accelerator Portal", "Live Ecosystem Source", "https://eupnea-accelerator-portal.onrender.com", "connected", "https://eupnea-accelerator-portal.onrender.com/api/platforms", "", "", json.dumps({"sync_mode": "live_api", "default_filter": "all_qualified_and_active"})),
            ("eupnea_investor", "Eupnea Investor Discovery", "Live Investor Network Source", "https://eupnea-investor-discovery.onrender.com", "ready", "https://eupnea-investor-discovery.onrender.com/api/crm/investors", "", "", json.dumps({"sync_mode": "on_demand"})),
            ("hubspot", "HubSpot CRM", "CRM (System of Record)", "HubSpot Private App REST API v3", "ready_to_connect", "https://api.hubapi.com", "", "", json.dumps({"auto_dedupe": True, "auto_sync_meetings": True})),
            ("email_outbox", "Email Dispatch & Inbox", "Team Mailbox (Outlook / Gmail / SMTP)", "Microsoft 365 / Google Workspace SMTP", "ready_to_connect", "smtp.office365.com:587", "", "", json.dumps({"daily_limit": 50, "send_window_gmt": "08:00-18:00"})),
            ("calendar_booking", "Calendar & Meeting Booking", "Scheduling & Handoff", "HubSpot Meetings / Outlook / Calendly", "ready", "https://meetings.hubspot.com", "", "", json.dumps({"slot_duration_min": 30, "timezone": "Europe/London"})),
            ("messaging_channels", "WhatsApp & LinkedIn", "Direct Messaging Channels", "WhatsApp Business Cloud / LinkedIn Queue", "ready_to_connect", "https://graph.facebook.com/v19.0", "", "", json.dumps({"linkedin_assist": True, "whatsapp_enabled": True})),
        ]
        for key, label, cat, prov, st, ep, sm, sv, sj in integrations:
            exists = db.query_one("SELECT key FROM integrations_config WHERE key = ?", (key,))
            if not exists:
                db.execute(
                    "INSERT INTO integrations_config (key, label, category, provider_name, status, endpoint_url, secret_masked, secret_value, settings_json, last_tested_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (key, label, cat, prov, st, ep, sm, sv, sj, now_s, now_s),
                )
        db.commit()
    finally:
        db.close()
