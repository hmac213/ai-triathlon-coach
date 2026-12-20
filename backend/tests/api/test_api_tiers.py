"""M6-M10: what the tiered calendar and the diff menu get from the API."""

import datetime

import fastapi.testclient
import pytest

from coach.api import app as app_module
from coach.api import service as service_lib
from coach.storage import db
from tests import conftest

D = datetime.date
LOCK = "Lock the Saturday group ride on Jan 23, 3 hours."
PEAK = "Make my peak week 22 hours."


@pytest.fixture()
def service(tmp_path, tiered):
    store = db.Store(f"sqlite:///{tmp_path / 'test.db'}")
    return service_lib.CoachService(store, tiered)


@pytest.fixture()
def client(service, monkeypatch):
    monkeypatch.setenv("COACH_TODAY", "2026-12-28")
    app_module.app.dependency_overrides[app_module.get_service] = lambda: (
        service
    )
    yield fastapi.testclient.TestClient(app_module.app)
    app_module.app.dependency_overrides.clear()


def _season(client):
    made = client.post("/api/requests", json={"text": conftest.SEASON}).json()
    assert made["status"] == "pending"
    done = client.post(f"/api/proposals/{made['id']}/accept", json={})
    assert done.status_code == 200
    return client.get("/api/plan").json()


def _weeks(view):
    return {w["weekStart"]: w for w in view["weeks"]}


def test_calendar_shows_three_tiers(client):
    view = _season(client)
    weeks = _weeks(view)
    assert view["horizonStart"] == "2027-01-04"
    assert (view["detailWeeks"], view["targetWeeks"]) == (2, 6)
    assert [weeks[d]["tier"] for d in ("2027-01-04", "2027-01-11")] == [1, 1]
    assert weeks["2027-01-18"]["tier"] == 2
    assert weeks["2027-02-08"]["tier"] == 2
    assert weeks["2027-02-15"]["tier"] == 3

    row = weeks["2027-01-25"]
    assert row["target"]["tssTarget"] == row["tss"] > 0
    assert row["weekType"] == "load" and row["totalHours"] > 10
    chips = [c for d in row["days"] for c in d["workouts"]]
    sketches = [s for d in row["days"] for s in d["sketches"]]
    assert not chips and 2 <= len(sketches) <= 3
    assert all(s["title"] and s["intensity"] for s in sketches)

    thin = weeks["2027-06-14"]
    assert thin["tier"] == 3 and thin["target"] is None
    assert thin["blockName"] == "Summer build" and thin["tss"] == 0
    assert not [c for d in thin["days"] for c in d["workouts"]]


def test_calendar_flags_milestones(client):
    view = _season(client)
    weeks = _weeks(view)
    peak = weeks["2027-09-13"]["milestones"]
    assert [m["kind"] for m in peak] == ["peak_week"]
    ride = [
        m
        for d in weeks["2027-08-30"]["days"]
        for m in d["milestones"]
        if d["date"] == "2027-09-04"
    ]
    assert [m["title"] for m in ride] == ["100-mile ride"]
    assert len(view["milestones"]) == 12
    races = [m for m in view["milestones"] if m["raceName"]]
    assert len(races) == 4


def test_lock_shows_on_the_calendar_in_a_target_week(client):
    _season(client)
    made = client.post("/api/requests", json={"text": LOCK}).json()
    # Its own week, and the target weeks after it that build on it.
    assert made["weeks"][0]["weekStart"] == "2027-01-18"
    assert {w["tier"] for w in made["weeks"]} == {2}
    client.post(f"/api/proposals/{made['id']}/accept", json={})
    week = _weeks(client.get("/api/plan").json())["2027-01-18"]
    chips = [c for d in week["days"] for c in d["workouts"]]
    assert [(c["title"], c["locked"]) for c in chips] == [("Group ride", True)]
    assert week["target"] is not None


def test_roll_now_returns_a_proposal_for_the_diff_menu(
    client, service, monkeypatch
):
    _season(client)
    assert not client.get("/api/plan").json()["rollDue"]
    monkeypatch.setenv("COACH_TODAY", "2027-01-10")
    assert service.roll_due(datetime.datetime(2027, 1, 10, 18, 30))
    made = client.post("/api/roll").json()
    assert made["source"] == "weekly_roll" and made["status"] == "pending"
    assert made["summary"] and not made["hasFail"]
    assert [w["weekStart"] for w in made["weeks"]] == [
        "2027-01-18",
        "2027-02-15",
    ]
    first = made["weeks"][0]
    assert first["tier"] == 1 and first["targetBefore"] is not None
    assert {s["status"] for s in first["sessions"]} == {"added"}
    assert first["totalsBefore"]["tss"] == first["targetBefore"]["tssTarget"]
    assert made["weeks"][1]["targetAfter"]["keySessions"]

    assert client.get("/api/plan").json()["pendingProposalId"] == made["id"]
    again = client.get(f"/api/proposals/{made['id']}").json()
    assert again["weeks"] == made["weeks"]
    client.post(f"/api/proposals/{made['id']}/accept", json={})
    view = client.get("/api/plan").json()
    assert view["horizonStart"] == "2027-01-11"
    assert view["pendingProposalId"] is None
    assert _weeks(view)["2027-01-18"]["tier"] == 1
    assert client.get("/api/history").json()["patches"][0]["source"] == (
        "weekly_roll"
    )


def test_auto_roll_runs_once_when_due(client, service):
    _season(client)
    assert service.auto_roll(datetime.datetime(2027, 1, 9, 12)) is None
    made = service.auto_roll(datetime.datetime(2027, 1, 10, 18, 5))
    assert made is not None and made.source == "weekly_roll"
    assert service.auto_roll(datetime.datetime(2027, 1, 10, 19)) is None


def test_milestone_change_needs_its_check_mark_over_the_api(
    client, monkeypatch
):
    _season(client)
    monkeypatch.setenv("COACH_TODAY", "2027-01-05")
    made = client.post("/api/requests", json={"text": PEAK}).json()
    asked = [c for c in made["milestoneChanges"] if c["origin"] == "request"]
    assert len(asked) == 1 and asked[0]["needsCheck"]
    url = f"/api/proposals/{made['id']}/accept"
    refused = client.post(url, json={"overrideReason": "I want it"})
    assert refused.status_code == 400
    assert "own approval" in refused.json()["detail"]
    done = client.post(
        url,
        json={
            "overrideReason": "I want it",
            "approvedMilestoneChanges": [asked[0]["id"]],
        },
    )
    assert done.status_code == 200
    peak = next(
        m
        for m in client.get("/api/plan").json()["milestones"]
        if m["kind"] == "peak_week"
    )
    assert sum(peak["targets"]["hoursBySport"].values()) == 22


def test_stale_proposal_is_refused(client):
    _season(client)
    first = client.post("/api/requests", json={"text": LOCK}).json()
    second = client.post("/api/requests", json={"text": LOCK}).json()
    client.post(f"/api/proposals/{first['id']}/accept", json={})
    late = client.post(f"/api/proposals/{second['id']}/accept", json={})
    assert late.status_code == 400 and "changed" in late.json()["detail"]


def test_seed_plan_is_converted_to_tiers(client, monkeypatch):
    monkeypatch.setenv("COACH_TODAY", "2027-01-17")
    view = client.post("/api/reset", json={"seed": True}).json()
    weeks = _weeks(view)
    assert view["horizonStart"] == "2027-01-11"
    assert weeks["2027-01-18"]["tier"] == 1
    assert weeks["2027-01-25"]["tier"] == 2
    assert weeks["2027-01-25"]["target"]["tssTarget"] > 0
    assert not [c for d in weeks["2027-02-01"]["days"] for c in d["workouts"]]
