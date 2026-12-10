# Eupnea AI Sales, Prospecting & Meeting-Booking Platform (Project 5)

Autonomous pre-meeting sales and accelerator outreach platform covering the full funnel **from prospecting up to confirmed meeting booking**, with **HubSpot CRM** as the system of record and pluggable connectors for team email, messaging, and calendar tools.

## Key Modules
1. **AI Prospecting & Enrichment (`agents/sales_agents.py`)**: Discovers ICP-aligned founders and commercial targets, enriches domains, deduplicates against HubSpot before outreach, and tracks episodic memory per prospect.
2. **Multi-Channel Outreach & Cadence Outbox (`Email`, `LinkedIn`, `WhatsApp`)**: Generates tailored 3-to-4-step sequences with optional human-approval review or automated dispatch, auto-pausing immediately on reply or booking.
3. **Unified Inbox & AI Reply Triage**: Classifies replies (*Interested / Meeting*, *Needs Info*, *Timing Nurture*, *Referral*, *Opt-Out*) and drafts slot-ready replies.
4. **Meeting Booker & Advisor Handoff (`/book/{token}`)**: Interactive self-booking calendar link + advisor booking + auto-generated Pre-Call Handoff Brief.
5. **HubSpot CRM API v3 Connector (`integrations/hubspot_connector.py`)**: Two-way Contact, Company, Deal, Engagement, and Meeting sync (runs safely in Sandbox Preview until a live Private App token is supplied).
6. **Storage (`db_store.py`)**: SQLite locally with automatic PostgreSQL (`DATABASE_URL`) snapshot sync and restore.
