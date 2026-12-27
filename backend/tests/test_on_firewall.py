"""`GET /api/settings/on-firewall`: which profile the firewall is on, for the Dashboard to say
"your firewall is running it". While a test holds the firewall it names none."""
from __future__ import annotations

from pathbrain import coordinator
from pathbrain.api import routes_settings


def test_it_names_the_profile_the_firewall_is_on(client):
    got = client.get("/api/settings/on-firewall").json()
    assert got["testing"] is False
    assert got["fingerprint"] == routes_settings._current_fingerprint() and got["name"]
    assert got["is_sqm_off"] is False


def test_a_test_in_progress_is_not_taken_for_the_persons_settings(client, monkeypatch):
    """During a test the firewall is on the profile being tested. Naming it would read as the
    settings in use, so none is named, and the firewall isn't asked."""
    monkeypatch.setattr(coordinator, "busy", lambda: True)
    monkeypatch.setattr(routes_settings, "_current_fingerprint", lambda *_a: 1 / 0)
    assert client.get("/api/settings/on-firewall").json() == {
        "testing": True, "fingerprint": None, "name": None, "is_sqm_off": False}


def test_a_firewall_that_does_not_answer_names_none(client, monkeypatch):
    monkeypatch.setattr(routes_settings, "_current_fingerprint", lambda *_a: None)
    got = client.get("/api/settings/on-firewall").json()
    assert (got["testing"], got["fingerprint"], got["name"]) == (False, None, None)
