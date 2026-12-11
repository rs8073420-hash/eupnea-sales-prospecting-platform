import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
os.environ["SKIP_STARTUP_SYNC"] = "1"

with tempfile.TemporaryDirectory() as tmpdir:
    os.environ["SALES_DB_PATH"] = os.path.join(tmpdir, "test_p5.db")
    os.environ.pop("P5_DATABASE_URL", None)
    os.environ.pop("DATABASE_URL", None)
    os.environ.pop("POSTGRES_URL", None)
    os.environ.pop("POSTGRESQL_URL", None)
    os.environ.pop("NEON_DATABASE_URL", None)
    os.environ.pop("SUPABASE_DB_URL", None)

    import db_store  # noqa: E402
    db_store.DB_PATH = os.environ["SALES_DB_PATH"]
    from fastapi.testclient import TestClient  # noqa: E402
    from app import app  # noqa: E402

    db_store.init_schema()
    c = TestClient(app)

    # 1. Overview & 5 startups
    r0 = c.get("/api/portfolio-deck")
    assert r0.status_code == 200, r0.text
    d0 = r0.json()
    assert len(d0["startups"]) == 5
    assert [s["code"] for s in d0["startups"]] == ["A", "B", "C", "D", "E"]
    assert len(d0["rubric"]) == 6
    assert len(d0["roadmap_steps"]) == 6
    assert d0["investor_pool_size"] >= 170

    # 2. All 5 startups produce Top 20 with 1-5 scores + warm intro routes + zero internal note leak on /one-pager/{code}
    forbidden = {
        "A": ["Romit Choudhury", "Pass – Intro Call", "Tracxn"],
        "B": ["Nick Reyes", "Intro call booked 30/11", "applicant-reported"],
        "C": ["Gabriel Duarte", "rating currently 0"],
        "D": ["paolo@airgoods.com", "+1 914-768-1289", "Aaron Farr"],
        "E": ["founder@serri.club", "+91 79832 45784", "Saad Jamal"],
    }
    for code in ("A", "B", "C", "D", "E"):
        rt = c.get(f"/api/portfolio-deck/{code}/top20")
        assert rt.status_code == 200, rt.text
        td = rt.json()
        assert td["top_count"] == 20, f"Expected Top 20 for {code}, got {td['top_count']}"
        for m in td["matches"]:
            assert len(m["criteria_scores"]) == 6
            assert all(1 <= v <= 5 for v in m["criteria_scores"].values())
            assert m["warm_intro_route_effective"]

        rp = c.get(f"/one-pager/{code}")
        assert rp.status_code == 200
        for s in forbidden[code]:
            assert s not in rp.text, f"Privacy leak in external /one-pager/{code}: {s}"

    # 3. Weights persistence & re-ranking
    rw = c.post("/api/portfolio-deck/D/weights", json={"weights": {"sector_overlap": 40, "stage_cheque_size": 20, "geography_access": 15, "business_model_familiarity": 15, "regulatory_domain": 5, "value_add": 5}})
    assert rw.status_code == 200 and rw.json()["weights"]["sector_overlap"] == 40

    # 4. Share External One-Pager -> Prospect + Outbox Queue (no internal note leaks!) + Speaking Slot persistence
    top_d = c.get("/api/portfolio-deck/D/top20").json()["matches"]
    first_inv = top_d[0]
    rs = c.post("/api/portfolio-deck/share-one-pager", json={"startup_code": "D", "investor_key": first_inv["investor_key"]})
    assert rs.status_code == 200, rs.text
    sd = rs.json()
    assert sd["prospect_id"] > 0
    assert sd["outreach_steps_created"] == 2

    ob = c.get("/api/outbox?status=pending_approval").json()
    email_step = next((x for x in ob["sequences"] if x["prospect_id"] == sd["prospect_id"] and x["channel"] == "email"), None)
    assert email_step is not None
    assert "/one-pager/D" in email_step["body"]
    assert "[Internal Warm-Intro Route Note" not in email_step["body"]
    for leaked in forbidden["D"]:
        assert leaked not in email_step["body"], f"Leaked internal detail into outbound email: {leaked}"

    ms = c.post("/api/portfolio-deck/match-state", json={
        "startup_code": "D",
        "investor_key": first_inv["investor_key"],
        "investor_name": first_inv["investor_name"],
        "validation_status": "validated",
        "warm_intro_override": "Intro via Eupnea UK Retail Advisory",
        "speaking_slot_status": "offered",
        "confirmed_interest": True,
    })
    assert ms.status_code == 200 and ms.json()["state"]["speaking_slot_status"] == "offered"

    # Verify UI shell serves Room 8 cleanly
    home = c.get("/")
    assert home.status_code == 200
    assert "room-portfolio" in home.text
    assert "Startups &amp; Top-20 Investors" in home.text

    print("ALL_PROJECT_5_WORKING_DECK_TESTS_PASSED")
