"""
Project 5 Portfolio Working Deck Core
Contains the 5 real cohort startups (A–E), 6-criterion 1–5 scoring rubric,
warm-introduction pathway generator, 6-step execution roadmap, and strict
External One-Pager generator (Centre Investor-Facing content ONLY; excludes
Right Internal Notes).
"""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any, Dict, List, Optional


INTEGRATIONS_DIR = Path(__file__).resolve().parent
CACHE_FILE = INTEGRATIONS_DIR / "investor_pool_cache.json"

DEFAULT_RUBRIC_WEIGHTS: Dict[str, int] = {
    "sector_overlap": 25,
    "stage_cheque_size": 20,
    "geography_access": 20,
    "business_model_familiarity": 15,
    "regulatory_domain": 10,
    "value_add": 10,
}

SIX_CRITERIA_RUBRIC: List[Dict[str, Any]] = [
    {
        "key": "sector_overlap",
        "number": 1,
        "name": "Sector and sub-sector overlap",
        "weight_default": 25,
        "score_5_definition": "Fund's stated thesis names this exact sub-sector and portfolio proves conviction.",
        "scale": "1 = No overlap · 3 = Broad tech / adjacent thesis · 5 = Exact sub-sector thesis & portfolio",
    },
    {
        "key": "stage_cheque_size",
        "number": 2,
        "name": "Stage versus cheque size",
        "weight_default": 20,
        "score_5_definition": "Typical cheque sits squarely inside the startup's round size and active stage.",
        "scale": "1 = Stage/cheque mismatch · 3 = Adjacent bridge or co-invest ticket · 5 = Exact round & stage fit",
    },
    {
        "key": "geography_access",
        "number": 3,
        "name": "Geography and market access",
        "weight_default": 20,
        "score_5_definition": "Fund has active portfolio and commercial network in the startup's target UK/corridor market.",
        "scale": "1 = Outside geography · 3 = UK/Europe generalist · 5 = Explicit target corridor & local UK access",
    },
    {
        "key": "business_model_familiarity",
        "number": 4,
        "name": "Business-model familiarity",
        "weight_default": 15,
        "score_5_definition": "Fund has backed the same commercial model (B2B SaaS, marketplace, consumer app, enterprise).",
        "scale": "1 = Unfamiliar model · 3 = General software/digital · 5 = Repeat backer of exact revenue model",
    },
    {
        "key": "regulatory_domain",
        "number": 5,
        "name": "Regulatory and domain expertise",
        "weight_default": 10,
        "score_5_definition": "Fund or its operating advisors understand the regulatory regime (GDPR, AI Act, HIPAA, FSA, Web3).",
        "scale": "1 = No domain depth · 3 = Moderate regulated exposure · 5 = Explicit compliance/regulated expertise",
    },
    {
        "key": "value_add",
        "number": 6,
        "name": "Value-add",
        "weight_default": 10,
        "score_5_definition": "Fund can open the specific commercial, enterprise, retail, or international doors the startup needs.",
        "scale": "1 = Capital-only passive · 3 = Standard portfolio support · 5 = Direct buyer/channel/corridor doors",
    },
]

ROADMAP_STEPS: List[Dict[str, str]] = [
    {"step": "01", "key": "criteria_confirmed", "title": "Confirm matching criteria and weightings"},
    {"step": "02", "key": "matching_run", "title": "Run the first matching cycle in the Investor Discovery AI platform"},
    {"step": "03", "key": "top20_validated", "title": "Validate the top-20 lists per startup"},
    {"step": "04", "key": "warm_intros_mapped", "title": "Map warm-introduction routes"},
    {"step": "05", "key": "one_pager_shared", "title": "Share the external one-pager deck with matched investors"},
    {"step": "06", "key": "speaking_slot_offered", "title": "Offer confirmed-interest investors a speaking slot in the program"},
]

PORTFOLIO_STARTUPS: List[Dict[str, Any]] = [
    {
        "code": "A",
        "slug": "questa-ai",
        "name": "Questa AI",
        "sector_label": "AI / Data Privacy / Governance",
        "stage_summary": "Early-stage, revenue-generating",
        "traction_headline": "$6–7K MRR · $96K/yr · 3 paying customers · 30+ pipeline",
        "round_headline": "$1M sought",
        "corridor_headline": "EU (Lux/IE) -> US / UK",
        "target_stage": "Seed",
        "target_raise_gbp": 800000,
        "revenue_generating": True,
        "keywords": ["ai", "privacy", "governance", "security", "cyber", "enterprise", "b2b saas", "gdpr", "compliance", "healthcare", "legal", "us", "uk", "europe"],
        "business_model_tags": ["b2b saas", "enterprise software", "self-hosted", "usage-based"],
        "regulatory_tags": ["gdpr", "eu ai act", "hipaa", "dora", "nis2", "security", "compliance", "privacy", "healthcare", "legal"],
        "value_add_tags": ["ciso", "enterprise", "uk", "us", "cyber", "gtm", "b2b"],
        "left_matching_inputs": {
            "sector_overlap": "AI · Data privacy, on-prem LLM security & compliance middleware",
            "stage_cheque_size": "Early-stage, revenue-generating · $1M sought ($250K–$2M institutional & cyber seed funds)",
            "geography_access": "Luxembourg / Ireland HQ · Active EU + US commercial accounts · UK enterprise entry needed",
            "business_model_familiarity": "B2B SaaS ($100–$1,000+ / user / yr) + self-hosted enterprise licenses",
            "regulatory_domain": "GDPR, EU AI Act, DORA, NIS2, HIPAA · Regulated healthcare & legal buyers",
            "value_add": "Warm UK/US CISO, DPO & legal/compliance buyer intros + Seed lead/co-lead execution",
        },
        "centre_investor_facing": {
            "pitch": "On-premise AI governance & RAG privacy layer enabling regulated enterprises to deploy private LLMs across sensitive internal data without cloud leakage.",
            "snapshot": [
                {"label": "Run-Rate / MRR", "value": "$6–7K MRR ($96K/yr)", "provenance": "Company-reported"},
                {"label": "Paying Accounts", "value": "3 self-hosted enterprise customers · 6 dev accounts", "provenance": "Company-reported"},
                {"label": "Active Pipeline", "value": "30+ regulated prospects", "provenance": "Company-reported"},
                {"label": "Target Raise", "value": "$1M Seed ($250K–$2M investor cheque fit)", "provenance": "Confirmed"},
            ],
            "problem": "Regulated enterprises face unmanaged employee use of public AI models, risking GDPR, HIPAA, EU AI Act, and client confidentiality breaches.",
            "solution": "Self-hosted multi-LLM orchestrator and enterprise RAG engine combining automated PII/PHI redaction, RBAC controls, audit trails, and hallucination checks.",
            "business_model": "Dual-motion B2B SaaS: hosted per-seat tiers ($100–$1,000+/user/year) plus high-retention on-premise/VPC enterprise licenses.",
            "traction": "Three paying self-hosted customers alongside six active developer deployments and a 30+ customer enterprise pipeline across healthcare and legal workflows (company-reported).",
            "market": "Mandatory EU AI Act, DORA, NIS2, and UK GDPR compliance timelines compel regulated legal, financial, and clinical buyers to adopt sovereign AI middleware.",
            "team": "European headquarters (Luxembourg/Ireland confirmed) with engineering, applied AI security, and cross-Atlantic enterprise delivery capability.",
            "ideal_investor": "Cybersecurity, Enterprise AI, and DevTools Seed investors ($250K–$2M cheques) with UK and US CISO, DPO, and healthcare/legal buyer networks.",
        },
        "right_internal_notes": {
            "company": "Questa AI (Luxembourg / Ireland entity base)",
            "people": "Romit Choudhury (CEO & Founder), David Cooke (Co-Founder), Abhiroop Sharma",
            "contacts": "Direct F6S founder thread (personal contact emails kept internal until intro approval)",
            "source_status": "F6S · Pass – Intro Call",
            "funding_notes": "$500K+ and $200K bootstrapped figures reported by company; AI Market Watch lists 2024-01 seed; Tracxn lists unfunded — requires founder reconciliation before term sheet.",
            "revenue_notes": "$6–7K MRR / $96K/yr across 3 paying self-hosted customers indicates high early customer concentration.",
            "entity_footprint": "Luxembourg / Ireland operating base; EU + US commercial sales; UK entity / commercial hub to be supported.",
        },
    },
    {
        "code": "B",
        "slug": "sunrey-abraxas",
        "name": "SunRey Technology Inc. / Abraxas",
        "sector_label": "AI / FinTech / Blockchain",
        "stage_summary": "Pre-seed / MVP, pre-revenue",
        "traction_headline": "10 active users · 0 paying · Helios Engine",
        "round_headline": "To be announced",
        "corridor_headline": "US -> MENA / UK",
        "target_stage": "Pre-Seed",
        "target_raise_gbp": 250000,
        "revenue_generating": False,
        "keywords": ["ai", "fintech", "blockchain", "web3", "payments", "financial", "data", "infrastructure", "angel", "us", "uk", "mena", "global"],
        "business_model_tags": ["platform", "api", "fintech", "infrastructure", "b2b"],
        "regulatory_tags": ["fintech", "payments", "web3", "fca", "compliance", "financial"],
        "value_add_tags": ["fintech", "mena", "uk", "angel", "design partner", "pre-seed"],
        "left_matching_inputs": {
            "sector_overlap": "AI · FinTech · Tokenized asset & financial intelligence (Helios Engine)",
            "stage_cheque_size": "Pre-seed / MVP, pre-revenue · Round TBA ($25K–$500K angels & pre-seed funds)",
            "geography_access": "US HQ · Target markets: US, Saudi Arabia / MENA, UK",
            "business_model_familiarity": "B2B/Enterprise platform & intelligence infrastructure",
            "regulatory_domain": "Cross-border FinTech, institutional digital-asset & regulatory frameworks",
            "value_add": "US/UK/MENA FinTech angel intros + initial commercial design partners",
        },
        "centre_investor_facing": {
            "pitch": "AI-assisted FinTech and programmable financial intelligence platform (Helios Engine) architected for cross-border US, MENA, and UK market participation.",
            "snapshot": [
                {"label": "Product Stage", "value": "Helios Engine MVP · 10 active users", "provenance": "Company-reported"},
                {"label": "Paying Customers", "value": "0 paying customers (pre-revenue)", "provenance": "Company-reported"},
                {"label": "Target Raise", "value": "To be announced ($25K–$500K angel/pre-seed fit)", "provenance": "Not publicly disclosed"},
                {"label": "Team Size", "value": "6-person full-time team", "provenance": "Company-reported"},
            ],
            "problem": "Institutional and cross-border FinTech workflows across the US, MENA, and UK operate over fragmented analytics and manual infrastructure rails.",
            "solution": "Helios Engine unifying AI-driven asset intelligence with interoperable FinTech/blockchain workflow automation.",
            "business_model": "Enterprise platform licensing and transaction/API tiers currently in structured pilot design validation.",
            "traction": "MVP live with 10 active early users testing Helios Engine workflows prior to first commercial contracts (company-reported).",
            "market": "Cross-border AI FinTech corridor linking US technical engineering, Saudi/MENA capital initiatives, and London institutional finance.",
            "team": "Four co-founders operating within a six-person full-time US technical organisation (company-reported).",
            "ideal_investor": "FinTech & Frontier AI angel syndicates and pre-seed funds ($25K–$500K cheques) with UK/MENA financial ecosystem connectivity.",
        },
        "right_internal_notes": {
            "company": "SunRey Technology Inc. / Abraxas (US incorporated)",
            "people": "Nick Reyes and 3 co-founders (6 FT team reported)",
            "contacts": "Gust application contact thread (held internally)",
            "source_status": "Gust · Intro call booked 30/11",
            "funding_notes": "Round size, valuation cap, and historical capital raised not publicly disclosed.",
            "revenue_notes": "0 paying customers; pre-revenue stage verified with 10 active beta users (applicant-reported).",
            "entity_footprint": "CRITICAL AUDIT NOTE: No independent public corporate or third-party record located; all claims and Helios Engine metrics are strictly applicant-reported.",
        },
    },
    {
        "code": "C",
        "slug": "matilia",
        "name": "MatilIA",
        "sector_label": "Pet Care / AI / Digital Health",
        "stage_summary": "Launched, early commercial",
        "traction_headline": "Live on iOS (version 1.3) · traction figures n/d",
        "round_headline": "To be announced",
        "corridor_headline": "Brazil -> UK",
        "target_stage": "Pre-Seed",
        "target_raise_gbp": 350000,
        "revenue_generating": False,
        "keywords": ["pet", "consumer", "mobile", "app", "digital health", "healthtech", "health", "ai", "b2c", "brazil", "uk", "retail"],
        "business_model_tags": ["consumer", "b2c", "marketplace", "mobile", "subscription", "health"],
        "regulatory_tags": ["health", "digital health", "consumer", "privacy"],
        "value_add_tags": ["consumer", "uk", "retail", "health", "insurtech", "brand"],
        "left_matching_inputs": {
            "sector_overlap": "Consumer AI · Preventive Pet Care & Digital Health",
            "stage_cheque_size": "Launched iOS app, early commercial · Round TBA ($100K–$1M consumer pre-seed/seed)",
            "geography_access": "Brazil commercial launch -> UK expansion intended",
            "business_model_familiarity": "B2C mobile subscription + pet-ecosystem partner distribution",
            "regulatory_domain": "Consumer health guidance boundaries & veterinary partner compliance",
            "value_add": "UK consumer subscription growth, pet insurer/retail partnerships & Seed capital",
        },
        "centre_investor_facing": {
            "pitch": "Mobile-first AI pet-health companion helping pet owners monitor preventive wellness, triage symptoms, and access veterinary & partner care from one app.",
            "snapshot": [
                {"label": "Product Status", "value": "Live on Apple App Store (iOS v1.3)", "provenance": "Confirmed"},
                {"label": "Domain Launch", "value": "Active since March 2025", "provenance": "Confirmed"},
                {"label": "Traction & Revenue", "value": "Download & revenue figures not publicly disclosed", "provenance": "Not publicly disclosed"},
                {"label": "Target Raise", "value": "To be announced ($100K–$1M consumer seed fit)", "provenance": "Not publicly disclosed"},
            ],
            "problem": "Pet owners face uncertainty distinguishing routine wellness signals from urgent conditions and navigate disconnected local clinics and services.",
            "solution": "Live iOS application (version 1.3) offering AI wellness triage, longitudinal health logs, and partner-connected pet care.",
            "business_model": "Consumer subscription tiers paired with B2B2C distribution via insurers, clinics, and pet retailers.",
            "traction": "Production iOS version 1.3 published on the App Store; specific active-user and revenue metrics are withheld for investor calls (not publicly disclosed).",
            "market": "Expanding preventive pet-health demand across Brazil (R$81bn pet economy / 62.5M dogs, company-cited) and the high-spending UK companion-animal market.",
            "team": "Commercial growth and financial leadership driving international expansion from Brazil into the UK.",
            "ideal_investor": "Consumer Tech, Digital Health & PetTech Pre-Seed/Seed investors ($100K–$1M cheques) with UK retail, pet insurer, or mobile distribution links.",
        },
        "right_internal_notes": {
            "company": "MatilIA (naming variants noted in records: MatilIA / Matilia / Matilla)",
            "people": "Gabriel Duarte (CEO / Growth), Gilberto Verona (CFO)",
            "contacts": "F6S submission record (internal)",
            "source_status": "F6S",
            "funding_notes": "Target raise and prior capital raised not publicly disclosed.",
            "revenue_notes": "Specific MAU, conversion, and revenue numbers not disclosed; Apple App Store shows rating 0 currently.",
            "entity_footprint": "Domain registered March 2025 (confirmed). R$81bn Brazil pet economy / 62.5M dogs statistic is company-cited.",
        },
    },
    {
        "code": "D",
        "slug": "airgoods",
        "name": "Airgoods",
        "sector_label": "Retail / B2B Marketplace",
        "stage_summary": "Pre-seed, revenue-generating",
        "traction_headline": "~$900K est. revenue · 11-person team · YC-backed",
        "round_headline": "Pre-seed closed",
        "corridor_headline": "US -> UK",
        "target_stage": "Seed",
        "target_raise_gbp": 1200000,
        "revenue_generating": True,
        "keywords": ["marketplace", "marketplaces", "retail", "b2b", "ecommerce", "e-commerce", "commerce", "food", "wholesale", "us", "uk", "supply chain"],
        "business_model_tags": ["marketplace", "marketplaces", "b2b", "ecommerce", "e-commerce", "retail"],
        "regulatory_tags": ["retail", "supply chain", "commerce", "food"],
        "value_add_tags": ["marketplace", "uk", "retail", "commerce", "us", "scale"],
        "left_matching_inputs": {
            "sector_overlap": "Retail Tech · B2B Specialty Food & Beverage Wholesale Marketplace",
            "stage_cheque_size": "Pre-seed closed, revenue-generating (~$900K est.) · $250K–$3M commerce/marketplace funds",
            "geography_access": "US HQ -> UK specialty wholesale expansion",
            "business_model_familiarity": "B2B wholesale marketplace (take-rate, curated buyer discovery, net terms)",
            "regulatory_domain": "Cross-border FMCG/specialty wholesale trade & supplier onboarding",
            "value_add": "UK independent grocery & hospitality chain intros + Transatlantic Seed investors",
        },
        "centre_investor_facing": {
            "pitch": "B2B wholesale marketplace connecting independent specialty food & beverage makers directly with boutique grocers, cafés, and retail buyers.",
            "snapshot": [
                {"label": "Estimated Revenue", "value": "~$900K estimated annual revenue (GetLatka)", "provenance": "Company-reported"},
                {"label": "Operating Team", "value": "11-person team (up from 6 in Jun 2024)", "provenance": "Confirmed"},
                {"label": "Existing Backers", "value": "Y Combinator · Initialized Capital · Great Wave Ventures", "provenance": "Confirmed"},
                {"label": "Target Cheque Fit", "value": "Pre-seed closed · $250K–$3M commerce/marketplace investors", "provenance": "Confirmed"},
            ],
            "problem": "Independent specialty brands lose margin and speed through legacy distributors while retailers lack transparent digital wholesale discovery.",
            "solution": "Curated B2B marketplace streamlining supplier discovery, digital ordering, invoice automation, and high-frequency wholesale replenishment.",
            "business_model": "Marketplace transaction take-rate combined with workflow automation for wholesale brands and independent stockists.",
            "traction": "Scaled into an 11-person organization backed by Y Combinator, Initialized Capital, and Great Wave Ventures with ~$900K third-party estimated revenue.",
            "market": "Specialty food and independent retail modernization spanning US metro hubs and UK high-street/fine-food retailers.",
            "team": "Eleven-person engineering and marketplace GTM team scaling merchant and retailer density.",
            "ideal_investor": "UK & transatlantic Commerce, Marketplace, and Consumer-Infra VCs ($250K–$3M cheques) with UK specialty grocery and hospitality connections.",
        },
        "right_internal_notes": {
            "company": "Airgoods (US corporate parent; no public UK entity found)",
            "people": "Aaron Farr (CEO), Paolo Antici Carroll (CTO), Elian Haddock",
            "contacts": "paolo@airgoods.com · +1 914-768-1289 (STRICTLY INTERNAL)",
            "source_status": "Internal application · Outreach",
            "funding_notes": "Conflicting public records to reconcile: PitchBook/Crustdata/Upround list $500K (Aug 2023); PitchBook FAQ & hiring post cite $7M total raised; Simplify lists $130K.",
            "revenue_notes": "~$900K revenue figure comes from third-party GetLatka estimate (verify audited GMV vs net take-rate revenue on partner call).",
            "entity_footprint": "Team headcount grew from 6 (Jun 2024) to 11. Y Combinator / Initialized Capital / Great Wave Ventures confirmed.",
        },
    },
    {
        "code": "E",
        "slug": "serri-tech-labs",
        "name": "Serri Tech Labs Private Limited",
        "sector_label": "AI CRM / MarTech",
        "stage_summary": "Scaling, profitable",
        "traction_headline": "~$2M ARR · 100+ enterprise clients · 75M+ end-users/mo · 30% net margin",
        "round_headline": "~$200K raised · Strategic round open",
        "corridor_headline": "India + Gulf -> UK / EU",
        "target_stage": "Seed",
        "target_raise_gbp": 2000000,
        "revenue_generating": True,
        "keywords": ["ai", "crm", "martech", "b2b saas", "saas", "enterprise", "software", "whatsapp", "nlp", "india", "uk", "europe"],
        "business_model_tags": ["b2b saas", "enterprise software", "profitable", "saas"],
        "regulatory_tags": ["gdpr", "enterprise", "data", "ai", "compliance"],
        "value_add_tags": ["uk", "europe", "india", "enterprise", "b2b", "growth", "series a"],
        "left_matching_inputs": {
            "sector_overlap": "AI CRM · Conversational MarTech (WhatsApp-first NLP automation)",
            "stage_cheque_size": "Scaling & profitable ($2M ARR) · Strategic round open ($1M–$10M Seed/Series A)",
            "geography_access": "India & Gulf commercial base -> UK / EU enterprise expansion",
            "business_model_familiarity": "Profitable B2B SaaS (50% gross margin, 30% net margin, 100+ enterprise clients)",
            "regulatory_domain": "Meta Tech Partner · UK GDPR / PECR & enterprise CRM data compliance",
            "value_add": "India–UK corridor Seed/Series A leads + UK/EU enterprise buyer & agency introductions",
        },
        "centre_investor_facing": {
            "pitch": "WhatsApp-first AI CRM enabling enterprise marketing and revenue teams to run intelligent conversational journeys via simple natural-language prompts.",
            "snapshot": [
                {"label": "Scale & Revenue", "value": "~$2M ARR · ₹2.25 crore/mo · 30% net / 50% gross margin", "provenance": "Company-reported"},
                {"label": "Enterprise Footprint", "value": "100+ enterprise customers · 75M+ monthly end-users", "provenance": "Company-reported"},
                {"label": "Partner Status", "value": "Official Meta Tech Partner · India + Gulf active", "provenance": "Confirmed"},
                {"label": "Capital Position", "value": "~$200K prior raised · Strategic Seed/Series A open ($1M–$10M)", "provenance": "Company-reported"},
            ],
            "problem": "Traditional email-first CRMs suffer falling engagement and rigid campaign builders while enterprises lack NLP-native conversational automation.",
            "solution": "Prompt-driven conversational CRM native to WhatsApp Business APIs powering acquisition, lifecycle campaigns, and automated customer conversion.",
            "business_model": "Capital-efficient B2B SaaS + enterprise messaging volume delivering 50% gross margin and 30% net profitability (company-reported).",
            "traction": "Scaled to ~$2M ARR across 100+ enterprise clients reaching 75M+ monthly end-users in India and Gulf with verified Meta Tech Partner status.",
            "market": "Explosive shift toward conversational commerce in India/Gulf now opening UK and European D2C, financial services, and education enterprise budgets.",
            "team": "Profitable, execution-led 12-person product and commercial team operating out of India.",
            "ideal_investor": "India–UK cross-border SaaS Seed & Series A funds ($1M–$10M cheques) accelerating UK/EU enterprise go-to-market and channel partnerships.",
        },
        "right_internal_notes": {
            "company": "Serri Tech Labs Private Limited (India entity confirmed; UK entity not yet established)",
            "people": "Saad Jamal (Founder & CEO), Mohammad Wasil, Shubham Raj",
            "contacts": "founder@serri.club · +91 79832 45784 (STRICTLY INTERNAL)",
            "source_status": "Internal application dated 12/15/2025",
            "funding_notes": "~$200K raised to date; Strategic round open for UK/EU commercial scale ($1M–$10M target bracket).",
            "revenue_notes": "~$2M ARR, ₹2.25 crore/mo, 30% net margin, 50% gross margin, 100+ customers, 75M+ end-users/mo are company-reported.",
            "entity_footprint": "12-person India team & corporate entity confirmed; Meta Tech Partner confirmed; UK entity incorporation pending.",
        },
    },
]


def get_startup_by_code(code: str) -> Optional[Dict[str, Any]]:
    norm = (code or "").strip().upper()
    for s in PORTFOLIO_STARTUPS:
        if s["code"] == norm or s["slug"].upper() == norm:
            return s
    return None


def load_verified_investor_pool() -> List[Dict[str, Any]]:
    if CACHE_FILE.exists():
        try:
            data = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data
        except Exception:
            pass
    return []


def normalize_weights(custom_weights: Optional[Dict[str, Any]]) -> Dict[str, int]:
    w = dict(DEFAULT_RUBRIC_WEIGHTS)
    if isinstance(custom_weights, dict):
        for k in w:
            if k in custom_weights:
                try:
                    w[k] = max(0, min(100, int(custom_weights[k])))
                except (TypeError, ValueError):
                    pass
    if sum(w.values()) <= 0:
        w = dict(DEFAULT_RUBRIC_WEIGHTS)
    return w


def _build_warm_intro_route(inv: Dict[str, Any]) -> Dict[str, str]:
    dm = (inv.get("decision_makers") or [{}])[0]
    contact_name = (dm.get("name") or "").strip()
    contact_title = (dm.get("title") or "").strip()
    email = (dm.get("email") or "").strip()
    linkedin = (dm.get("linkedin") or "").strip()
    access = (inv.get("access_route") or "").strip()
    portfolio = inv.get("portfolio") or []
    cat = (inv.get("category") or "").lower()

    if "direct" in access.lower() or email:
        if portfolio:
            route_summary = f"1st-Degree Email/Warm Intro to {contact_name or 'Lead Partner'} ({contact_title or inv.get('category')}) via Eupnea Advisory + {portfolio[0]} syndicate network"
        else:
            route_summary = f"Direct Programme Intro to {contact_name or inv.get('fund_or_network_name')} ({access or 'Direct Partner Desk'})"
        channel = "Direct Partner Email / Warm Advisory Intro"
    elif "institutional vc" in cat and portfolio:
        route_summary = f"Portfolio-Founder / Co-Investor Intro via {portfolio[0]} founders or LinkedIn -> {contact_name or 'Partner'}"
        channel = "Portfolio Co-Investor / Partner LinkedIn"
    elif access:
        route_summary = f"{access} ({contact_name or inv.get('fund_or_network_name')}) with Eupnea Mentor Endorsement"
        channel = "Syndicate / Network Portal + Mentor Endorsement"
    else:
        route_summary = f"Eupnea Accelerator Programme Partner / LinkedIn Warm Bridge to {contact_name or inv.get('fund_or_network_name')}"
        channel = "Eupnea Programme Network"

    return {
        "route_summary": route_summary,
        "recommended_channel": channel,
        "target_contact": contact_name or inv.get("fund_or_network_name", ""),
        "target_role": contact_title or inv.get("category", ""),
        "contact_email": email,
        "linkedin_url": linkedin,
    }


def score_investor_6_criteria(
    inv: Dict[str, Any],
    startup: Dict[str, Any],
    weights: Optional[Dict[str, int]] = None,
) -> Dict[str, Any]:
    w = normalize_weights(weights)
    sectors_low = [str(s).lower() for s in (inv.get("sectors") or [])]
    stages_low = [str(s).lower() for s in (inv.get("stages") or [])]
    portfolio = [str(p) for p in (inv.get("portfolio") or [])]
    thesis_low = (inv.get("thesis") or "").lower()
    loc_low = (inv.get("hq_location") or inv.get("location") or "").lower()
    cat_low = (inv.get("category") or "").lower()
    cmin = int(inv.get("cheque_min_gbp", 0) or 0)
    cmax = int(inv.get("cheque_max_gbp", 1000000) or 1000000)
    corpus = " ".join(sectors_low + [thesis_low, cat_low] + [p.lower() for p in portfolio])

    # 1. Sector overlap (1..5)
    kw = startup.get("keywords") or []
    sec_hits = [k for k in kw if any(k in s for s in sectors_low)]
    corp_hits = [k for k in kw if k in corpus]
    is_gen = any(g in s for s in sectors_low for g in ("all sector", "general", "agnostic"))
    if len(sec_hits) >= 2 or (sec_hits and len(corp_hits) >= 3):
        s1, r1 = 5, f"Direct thesis & sub-sector overlap ({', '.join(sec_hits[:2])})"
    elif sec_hits:
        s1, r1 = 4, f"Strong core sector alignment ({sec_hits[0]})"
    elif corp_hits:
        s1, r1 = 3, f"Thesis/portfolio adjacency ({corp_hits[0]})"
    elif is_gen:
        s1, r1 = 3, "Generalist early-stage mandate"
    else:
        s1, r1 = 1, f"Low sector overlap ({', '.join((inv.get('sectors') or [])[:2]) or 'general'})"

    # 2. Stage vs cheque size (1..5)
    target_stg = (startup.get("target_stage") or "Seed").lower()
    target_raise = int(startup.get("target_raise_gbp") or 500000)
    stg_exact = any(target_stg == s or target_stg in s for s in stages_low)
    stg_adjacent = any("seed" in s for s in stages_low) and "seed" in target_stg
    cheque_ideal = (cmin <= target_raise <= cmax) or (cmax >= target_raise * 0.12 and cmin <= target_raise * 0.8)
    cheque_near = (cmax >= target_raise * 0.05 and cmin <= target_raise * 1.5)
    if stg_exact and cheque_ideal:
        s2, r2 = 5, f"Exact stage ({startup.get('target_stage')}) & cheque (£{cmin//1000}k–£{cmax//1000}k)"
    elif (stg_exact or stg_adjacent) and cheque_ideal:
        s2, r2 = 4, f"Cheque (£{cmin//1000}k–£{cmax//1000}k) fits {startup.get('target_stage')} round"
    elif stg_exact or cheque_near:
        s2, r2 = 3, f"Partial stage/ticket overlap (£{cmin//1000}k–£{cmax//1000}k)"
    else:
        s2, r2 = 2, f"Secondary ticket fit (£{cmin//1000}k–£{cmax//1000}k)"

    # 3. Geography & market access (1..5)
    corridor_terms = [k for k in kw if k in ("uk", "us", "europe", "india", "brazil", "mena", "global")]
    uk_nexus = any(t in loc_low or t in thesis_low for t in ("uk", "london", "oxford", "cambridge", "manchester", "edinburgh", "bristol")) or bool(inv.get("is_seis_eis"))
    corridor_hit = any(t in f"{loc_low} {thesis_low}" for t in corridor_terms if t != "uk")
    if uk_nexus and (corridor_hit or any(t in thesis_low for t in ("europe", "global", "international", "cross-border"))):
        s3, r3 = 5, f"Strong UK hub ({inv.get('hq_location')}) + cross-border corridor experience"
    elif uk_nexus:
        s3, r3 = 4, f"Active UK market access ({inv.get('hq_location')})"
    elif corridor_hit or "europe" in loc_low:
        s3, r3 = 3, f"Regional proximity ({inv.get('hq_location')})"
    else:
        s3, r3 = 2, f"Outside primary UK/corridor base ({inv.get('hq_location')})"

    # 4. Business-model familiarity (1..5)
    bm_tags = startup.get("business_model_tags") or []
    bm_hits = [b for b in bm_tags if b in corpus]
    if len(bm_hits) >= 2:
        s4, r4 = 5, f"Backed identical model ({', '.join(bm_hits[:2])})"
    elif bm_hits or ("b2b" in thesis_low and "b2b" in " ".join(bm_tags)):
        s4, r4 = 4, f"Familiar commercial model ({bm_hits[0] if bm_hits else 'B2B software'})"
    elif any(t in corpus for t in ("saas", "software", "platform", "digital", "commerce")):
        s4, r4 = 3, "Broad digital business-model experience"
    else:
        s4, r4 = 2, "Limited explicit business-model signal"

    # 5. Regulatory & domain expertise (1..5)
    reg_tags = startup.get("regulatory_tags") or []
    reg_hits = [r for r in reg_tags if r in corpus]
    if len(reg_hits) >= 2:
        s5, r5 = 5, f"Deep domain/compliance fit ({', '.join(reg_hits[:2])})"
    elif reg_hits:
        s5, r5 = 4, f"Domain/regulatory exposure ({reg_hits[0]})"
    elif bool(inv.get("is_seis_eis")) or "enterprise" in corpus:
        s5, r5 = 3, "UK governance / SEIS-EIS structuring familiarity"
    else:
        s5, r5 = 2, "General commercial diligence capability"

    # 6. Value-add (1..5)
    va_tags = startup.get("value_add_tags") or []
    va_hits = [v for v in va_tags if v in corpus]
    dm = (inv.get("decision_makers") or [{}])[0]
    has_direct = bool(dm.get("email") or "direct" in (inv.get("access_route") or "").lower())
    if len(va_hits) >= 2 and (len(portfolio) >= 3 or has_direct):
        s6, r6 = 5, f"High-leverage doors ({', '.join(va_hits[:2])}; {len(portfolio)} portfolio Cos)"
    elif va_hits or has_direct:
        s6, r6 = 4, f"Relevant commercial/syndicate network ({len(portfolio)} portfolio Cos)"
    elif portfolio:
        s6, r6 = 3, f"Network support via {len(portfolio)} portfolio companies"
    else:
        s6, r6 = 2, "Standard angel/fund capital participation"

    scores = {
        "sector_overlap": s1,
        "stage_cheque_size": s2,
        "geography_access": s3,
        "business_model_familiarity": s4,
        "regulatory_domain": s5,
        "value_add": s6,
    }
    raw_30 = sum(scores.values())
    total_w = sum(w.values())
    weighted_pct = round(sum((scores[k] / 5.0) * w[k] for k in scores) / total_w * 100.0, 1) if total_w > 0 else 0.0
    intro = _build_warm_intro_route(inv)
    rationale = "; ".join([r1, r2, r3, r6])

    return {
        "investor_key": str(inv.get("id") or inv.get("fund_or_network_name") or "").strip(),
        "investor_name": inv.get("fund_or_network_name", ""),
        "category": inv.get("category", ""),
        "hq_location": inv.get("hq_location", "UK"),
        "website": inv.get("website", ""),
        "typical_check_range": f"£{cmin//1000}k - £{cmax//1000}k",
        "stages": inv.get("stages", []),
        "sectors": inv.get("sectors", []),
        "portfolio_sample": portfolio[:4],
        "is_seis_eis": bool(inv.get("is_seis_eis")),
        "raw_score_30": raw_30,
        "weighted_score": weighted_pct,
        "criteria_scores": scores,
        "criteria_reasons": {
            "sector_overlap": r1,
            "stage_cheque_size": r2,
            "geography_access": r3,
            "business_model_familiarity": r4,
            "regulatory_domain": r5,
            "value_add": r6,
        },
        "matching_rationale": rationale,
        "warm_intro_route": intro["route_summary"],
        "warm_intro_channel": intro["recommended_channel"],
        "contact_name": intro["target_contact"],
        "contact_role": intro["target_role"],
        "contact_email": intro["contact_email"],
        "linkedin_url": intro["linkedin_url"],
    }


def score_top20_for_startup(
    startup_code: str,
    investors_pool: Optional[List[Dict[str, Any]]] = None,
    custom_weights: Optional[Dict[str, int]] = None,
    top_n: int = 20,
) -> Dict[str, Any]:
    startup = get_startup_by_code(startup_code)
    if not startup:
        raise ValueError(f"Unknown portfolio startup '{startup_code}'.")
    pool = investors_pool if investors_pool is not None else load_verified_investor_pool()
    weights = normalize_weights(custom_weights)
    scored = [score_investor_6_criteria(inv, startup, weights) for inv in pool]
    scored.sort(
        key=lambda x: (
            x["weighted_score"],
            x["raw_score_30"],
            1 if x["contact_email"] else 0,
            len(x["portfolio_sample"]),
        ),
        reverse=True,
    )
    limit = top_n if top_n and top_n > 0 else len(scored)
    ranked = []
    for idx, row in enumerate(scored[:limit], start=1):
        row["rank"] = idx
        ranked.append(row)
    return {
        "startup": startup,
        "weights": weights,
        "total_pool_evaluated": len(pool),
        "top_count": len(ranked),
        "matches": ranked,
    }


def build_external_one_pager_html(startup_code: str) -> str:
    """
    Renders the EXTERNAL One-Pager Deck (Step 05).
    Contains strictly `centre_investor_facing` + non-confidential metadata.
    Strictly excludes `right_internal_notes`.
    """
    startup = get_startup_by_code(startup_code)
    if not startup:
        raise ValueError(f"Unknown startup '{startup_code}'")
    c = startup["centre_investor_facing"]
    esc = html.escape

    def prov_badge(p: str) -> str:
        if p == "Confirmed":
            return '<span style="background:#dcfce7;color:#166534;border:1px solid #86efac;padding:2px 7px;border-radius:999px;font-size:10px;font-weight:700;">Confirmed</span>'
        if p == "Company-reported":
            return '<span style="background:#fef3c7;color:#92400e;border:1px solid #fcd34d;padding:2px 7px;border-radius:999px;font-size:10px;font-weight:700;">Company-reported</span>'
        return '<span style="background:#f1f5f9;color:#475569;border:1px solid #cbd5e1;padding:2px 7px;border-radius:999px;font-size:10px;font-weight:700;">Not publicly disclosed</span>'

    snap_cards = "".join(
        f'<div style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:10px;padding:12px;">'
        f'<div style="display:flex;justify-content:space-between;align-items:center;gap:6px;margin-bottom:4px;">'
        f'<span style="font-size:11px;text-transform:uppercase;letter-spacing:.05em;color:#64748b;font-weight:700;">{esc(item["label"])}</span>'
        f'{prov_badge(item["provenance"])}'
        f'</div>'
        f'<div style="font-size:13px;font-weight:700;color:#0f172a;">{esc(item["value"])}</div>'
        f'</div>'
        for item in c["snapshot"]
    )
    sections = [
        ("Problem", c["problem"]),
        ("Solution", c["solution"]),
        ("Business Model", c["business_model"]),
        ("Traction", c["traction"]),
        ("Market", c["market"]),
        ("Team Overview", c["team"]),
        ("Ideal Investor Profile", c["ideal_investor"]),
    ]
    section_blocks = "".join(
        f'<div style="background:#ffffff;border:1px solid #e2e8f0;border-radius:12px;padding:14px 16px;">'
        f'<div style="font-size:11px;font-weight:800;text-transform:uppercase;letter-spacing:.06em;color:#1e40af;margin-bottom:5px;">{esc(title)}</div>'
        f'<div style="font-size:13px;line-height:1.55;color:#1e293b;">{esc(body)}</div>'
        f'</div>'
        for title, body in sections
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{esc(startup['name'])} — Eupnea External Investor One-Pager</title>
  <style>
    @media print {{ .no-print {{ display:none !important; }} body {{ background:#fff !important; padding:0 !important; }} }}
    body {{ margin:0; font-family:'Segoe UI',system-ui,-apple-system,sans-serif; background:#f6f5f1; color:#18181b; padding:24px; }}
    .sheet {{ max-width:920px; margin:0 auto; background:#ffffff; border:1px solid #d6d3cd; border-radius:16px; overflow:hidden; box-shadow:0 12px 32px rgba(24,24,27,.07); }}
    .hero {{ background:#18181b; color:#ffffff; padding:28px 32px; display:flex; justify-content:space-between; align-items:flex-start; gap:20px; flex-wrap:wrap; }}
    .body {{ padding:24px 32px; }}
    .grid-snap {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(195px,1fr)); gap:12px; margin-bottom:20px; }}
    .grid-sec {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(260px,1fr)); gap:14px; }}
  </style>
</head>
<body>
  <div class="no-print" style="max-width:920px;margin:0 auto 12px;display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;">
    <span style="font-size:12px;color:#57534e;font-weight:600;">Eupnea External One-Pager · Investor-Facing Only (Internal Notes Excluded)</span>
    <button onclick="window.print()" style="background:#18181b;color:#fff;border:none;border-radius:8px;padding:8px 14px;font-size:12px;font-weight:700;cursor:pointer;">Print / Save PDF</button>
  </div>
  <div class="sheet">
    <div class="hero">
      <div>
        <div style="font-size:11px;letter-spacing:.1em;text-transform:uppercase;color:#93c5fd;font-weight:700;margin-bottom:6px;">
          EUPNEA UK MARKET ENTRY ACCELERATOR · COHORT STARTUP {esc(startup['code'])}
        </div>
        <h1 style="margin:0;font-size:28px;line-height:1.15;">{esc(startup['name'])}</h1>
        <p style="margin:8px 0 0;font-size:14px;color:#e4e4e7;max-width:620px;line-height:1.5;">{esc(c['pitch'])}</p>
      </div>
      <div style="text-align:right;font-size:12px;color:#f4f4f5;background:rgba(255,255,255,0.08);padding:12px 14px;border-radius:10px;border:1px solid rgba(255,255,255,0.16);">
        <div><strong>Sector:</strong> {esc(startup['sector_label'])}</div>
        <div style="margin-top:4px;"><strong>Stage:</strong> {esc(startup['stage_summary'])}</div>
        <div style="margin-top:4px;"><strong>Corridor:</strong> {esc(startup['corridor_headline'])}</div>
      </div>
    </div>
    <div class="body">
      <div class="grid-snap">{snap_cards}</div>
      <div class="grid-sec">{section_blocks}</div>
      <div style="margin-top:22px;padding-top:14px;border-top:1px solid #e4e4e7;display:flex;justify-content:space-between;flex-wrap:wrap;gap:10px;font-size:11px;color:#71717a;">
        <span>Eupnea Capital &amp; Accelerator Advisory Desk · Provenance labels reflect source verification at date of publication.</span>
        <span>All investor introductions managed via the Eupnea Program Team.</span>
      </div>
    </div>
  </div>
</body>
</html>
"""
