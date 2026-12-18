"""M1 and M4: the API the calendar renders, accept, reject, undo."""

import datetime

import fastapi.testclient
import pytest

from coach.api import app as app_module
from coach.api import service as service_lib
from coach.storage import db

D = datetime.date
SHUFFLE = "Traveling Sat Jan 23. Drop Monday, move Tue–Sat up a day."


@pytest.fixture()
def client(tmp_path, deps, monkeypatch):
    monkeypatch.setenv("COACH_TODAY", "2027-01-17")
    store = db.Store(f"sqlite:///{tmp_path / 'test.db'}")
    service = service_lib.CoachService(store, deps)
    app_module.app.dependency_overrides[app_module.get_service] = lambda: (
        service
    )
    yield fastapi.testclient.TestClient(app_module.app)
    app_module.app.dependency_overrides.clear()


def test_empty_plan_scrolls_january_to_october(client):
    view = client.get("/api/plan").json()
    starts = [w["weekStart"] for w in view["weeks"]]
    assert starts[0] <= "2027-01-04" and starts[-1] >= "2027-10-25"
    assert all(len(w["days"]) == 7 for w in view["weeks"])
    assert sum(w["isCurrent"] for w in view["weeks"]) == 1
    races = [r for w in view["weeks"] for d in w["days"] for r in d["races"]]
    assert {r["priority"] for r in races} == {"A", "B", "C"}
    assert not view["canUndo"]


def test_every_seed_workout_shows_resolved_targets(client):
    view = client.post("/api/reset", json={"seed": True}).json()
    chips = [c for w in view["weeks"] for d in w["days"] for c in d["workouts"]]
    assert len(chips) > 80
    units = ("W", "/mi", "/100m", "RPE", "Rest")
    for chip in chips:
        detail = client.get(f"/api/workouts/{chip['id']}").json()
        assert detail["workout"]["purpose"]
        assert detail["workout"]["description"]
        assert detail["bars"]
        lines = [s for s in detail["steps"] if not s["isRepeat"]]
        assert lines
        for line in lines:
            assert line["target"].endswith(units) or "RPE" in line["target"]
            assert line["length"]
    week = next(w for w in view["weeks"] if w["weekStart"] == "2027-01-25")
    assert week["blockName"] == "VO2 block" and week["pattern"] == "load"
    assert week["ctl"] and week["tsb"] is not None and week["tss"] > 500


def test_request_accept_undo_cycle(client):
    client.post("/api/reset", json={"seed": True})
    made = client.post("/api/requests", json={"text": SHUFFLE}).json()
    assert made["status"] == "pending"
    assert len(made["diff"]["removed"]) == 1
    assert all("moved -1 day" in c["what"] for c in made["diff"]["changed"])
    assert made["diff"]["weeklyTss"]

    def saturday():
        view = client.get("/api/plan").json()
        week = next(w for w in view["weeks"] if w["weekStart"] == "2027-01-18")
        return week["days"][5]["workouts"], view["canUndo"]

    assert saturday()[0]
    accepted = client.post(
        f"/api/proposals/{made['id']}/accept", json={}
    ).json()
    assert accepted["status"] == "accepted"
    assert saturday() == ([], True)
    history = client.get("/api/history").json()["patches"]
    assert history[0]["request"] == SHUFFLE and not history[0]["undone"]
    assert client.post("/api/undo").status_code == 200
    workouts, can_undo = saturday()
    assert workouts and not can_undo
    assert client.get("/api/history").json()["patches"][0]["undone"]
    assert client.post("/api/undo").status_code == 400


def test_failed_proposal_needs_override_and_logs_it(client):
    client.post("/api/reset", json={"seed": True})
    text = "Add a hard run and a 6th VO2 ride to week 2."
    made = client.post("/api/requests", json={"text": text}).json()
    assert made["status"] == "failed"
    url = f"/api/proposals/{made['id']}/accept"
    assert client.post(url, json={}).status_code == 400
    done = client.post(url, json={"overrideReason": "my call"}).json()
    assert done["status"] == "accepted"
    patch = client.get("/api/history").json()["patches"][0]
    assert patch["overridden"] and patch["overrideReason"] == "my call"
    assert any(r["overridden"] for r in patch["rulings"])


def test_reject_leaves_plan_unchanged(client):
    client.post("/api/reset", json={"seed": True})
    before = client.get("/api/plan").json()["weeks"]
    made = client.post("/api/requests", json={"text": SHUFFLE}).json()
    rejected = client.post(f"/api/proposals/{made['id']}/reject").json()
    assert rejected["status"] == "rejected"
    assert client.get("/api/plan").json()["weeks"] == before


def test_errors(client):
    assert client.get("/api/workouts/nope").status_code == 404
    assert client.post("/api/requests", json={"text": " "}).status_code == 400
    unknown = client.post("/api/requests", json={"text": "make me fast"})
    assert unknown.status_code == 503
    assert "ANTHROPIC_API_KEY" in unknown.json()["detail"]
