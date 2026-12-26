"""Tests for the version / update-awareness check (best-effort, cached)."""
from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
from pathlib import Path

import pytest

from pathbrain import coordinator, deploy_check, job_queue, jobs, update_gate, updates
from pathbrain.config import get_settings


def _reset_cache():
    updates._cache.update({"at": 0.0, "latest_sha": None, "error": None})
    updates._image_cache.clear()
    updates._changes_cache.clear()


@pytest.fixture(autouse=True)
def _no_registry(monkeypatch):
    """No test reaches the registry; one that wants an answer from it patches its own."""

    def offline(image, tags):
        raise OSError("registry unreachable")

    monkeypatch.setattr(updates, "_tag_digests", offline)
    _reset_cache()
    yield
    update_gate._reset_for_tests()
    # The holder thread lets go on its own; the next test must not meet it.
    for _ in range(200):
        if coordinator.owner() != "update":
            break
        time.sleep(0.01)
    get_settings.cache_clear()


def test_update_available_when_sha_differs(monkeypatch):
    _reset_cache()
    get_settings.cache_clear()
    monkeypatch.setenv("PATHBRAIN_GIT_SHA", "a" * 40)
    monkeypatch.setattr(updates, "_fetch_latest_sha", lambda repo, branch: "b" * 40)

    info = updates.version_info()
    assert info["update_available"] is True
    assert info["git_sha_short"] == "aaaaaaa"
    assert info["latest_sha_short"] == "bbbbbbb"
    assert info["compare_url"].endswith(f"{'a' * 40}...{'b' * 40}")
    get_settings.cache_clear()


def test_no_update_when_sha_matches(monkeypatch):
    _reset_cache()
    get_settings.cache_clear()
    sha = "c" * 40
    monkeypatch.setenv("PATHBRAIN_GIT_SHA", sha)
    monkeypatch.setattr(updates, "_fetch_latest_sha", lambda repo, branch: sha)

    info = updates.version_info()
    assert info["update_available"] is False
    assert info["latest_sha"] == sha
    get_settings.cache_clear()


def test_unknown_build_sha_never_claims_update(monkeypatch):
    # A dev build with no stamped SHA can't know it's behind → never alarms.
    _reset_cache()
    get_settings.cache_clear()
    monkeypatch.delenv("PATHBRAIN_GIT_SHA", raising=False)
    monkeypatch.setattr(updates, "_fetch_latest_sha", lambda repo, branch: "d" * 40)

    info = updates.version_info()
    assert info["update_available"] is False
    assert info["git_sha"] is None
    get_settings.cache_clear()


def test_check_is_best_effort_on_network_error(monkeypatch):
    _reset_cache()
    get_settings.cache_clear()
    monkeypatch.setenv("PATHBRAIN_GIT_SHA", "e" * 40)

    def boom(repo, branch):
        raise OSError("network unreachable")

    monkeypatch.setattr(updates, "_fetch_latest_sha", boom)
    info = updates.version_info()
    assert info["update_available"] is False
    assert info["error"] is not None  # reported, not raised
    get_settings.cache_clear()


def test_force_refresh_bypasses_the_cache(monkeypatch):
    # The "Check now" path must re-fetch even when the cache is warm, so a stale "up to date"
    # can be corrected on demand instead of waiting out the TTL.
    _reset_cache()
    get_settings.cache_clear()
    monkeypatch.setenv("PATHBRAIN_GIT_SHA", "a" * 40)
    calls = {"n": 0}
    seq = ["a" * 40, "b" * 40]  # upstream moves between the cached check and the forced re-check

    def fetch(repo, branch):
        i = min(calls["n"], len(seq) - 1)
        calls["n"] += 1
        return seq[i]

    monkeypatch.setattr(updates, "_fetch_latest_sha", fetch)

    first = updates.version_info()          # fetches "aaaa…" → up to date
    assert first["update_available"] is False
    assert first["checked_at"] is not None  # we record when we looked
    assert first["update_repo"] and first["update_branch"]

    cached = updates.version_info()         # served from cache → no new fetch
    assert cached["update_available"] is False
    assert calls["n"] == 1

    forced = updates.version_info(force=True)  # bypasses cache → sees "bbbb…"
    assert calls["n"] == 2
    assert forced["update_available"] is True
    assert forced["latest_sha_short"] == "bbbbbbb"
    get_settings.cache_clear()


def test_version_refresh_endpoint(client, monkeypatch):
    monkeypatch.setattr(updates, "_fetch_latest_sha", lambda repo, branch: "c" * 40)
    monkeypatch.setenv("PATHBRAIN_GIT_SHA", "d" * 40)
    get_settings.cache_clear()
    body = client.post("/api/version/refresh").json()
    assert body["update_available"] is True
    assert body["latest_sha_short"] == "ccccccc"
    assert body["checked_at"] is not None
    get_settings.cache_clear()


def test_disabled_skips_network(monkeypatch):
    _reset_cache()
    get_settings.cache_clear()
    monkeypatch.setenv("PATHBRAIN_GIT_SHA", "f" * 40)
    monkeypatch.setenv("PATHBRAIN_UPDATE_CHECK", "false")

    def boom(repo, branch):  # must never be called when disabled
        raise AssertionError("network hit while update_check disabled")

    monkeypatch.setattr(updates, "_fetch_latest_sha", boom)
    info = updates.version_info()
    assert info["update_check"] is False
    assert info["update_available"] is False
    get_settings.cache_clear()


# ── one-click self-update via Watchtower ─────────────────────────────────────


class _FakeResp:
    """Minimal urlopen() context manager for a successful Watchtower response."""

    def __init__(self, status=200, body=b"Updated PathBrain"):
        self.status = status
        self._body = body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, n=-1):
        return self._body


def test_self_update_flag_reflects_watchtower_config(monkeypatch):
    get_settings.cache_clear()
    monkeypatch.setenv("PATHBRAIN_UPDATE_CHECK", "false")  # skip the network SHA check
    # No Watchtower configured → self_update false.
    monkeypatch.delenv("WATCHTOWER_URL", raising=False)
    assert updates.version_info()["self_update"] is False
    get_settings.cache_clear()
    # URL set → the UI offers the button.
    monkeypatch.setenv("WATCHTOWER_URL", "http://192.168.2.6:8998")
    assert updates.version_info()["self_update"] is True
    get_settings.cache_clear()


def test_trigger_update_not_configured(monkeypatch):
    get_settings.cache_clear()
    monkeypatch.delenv("WATCHTOWER_URL", raising=False)
    out = updates.trigger_update()
    assert out["triggered"] is False and "not configured" in out["error"]
    get_settings.cache_clear()


def test_trigger_update_success_sends_bearer_token(monkeypatch):
    get_settings.cache_clear()
    monkeypatch.setenv("WATCHTOWER_URL", "http://192.168.2.6:8998/")  # trailing slash trimmed
    monkeypatch.setenv("WATCHTOWER_TOKEN", "s3cr3t")
    seen = {}

    def fake_urlopen(req, timeout=0):
        seen["url"] = req.full_url
        seen["method"] = req.get_method()
        seen["auth"] = req.get_header("Authorization")
        return _FakeResp()

    monkeypatch.setattr(updates.urllib.request, "urlopen", fake_urlopen)
    out = updates.trigger_update()
    assert out["triggered"] is True
    assert seen["url"] == "http://192.168.2.6:8998/v1/update?image=ghcr.io/jmorganthall/pathbrain"  # no double slash
    assert seen["method"] == "POST"
    assert seen["auth"] == "Bearer s3cr3t"
    get_settings.cache_clear()


def test_trigger_update_bad_token_surfaces_auth_error(monkeypatch):
    get_settings.cache_clear()
    monkeypatch.setenv("WATCHTOWER_URL", "http://192.168.2.6:8998")
    monkeypatch.setenv("WATCHTOWER_TOKEN", "wrong")

    def fake_urlopen(req, timeout=0):
        raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, None)

    monkeypatch.setattr(updates.urllib.request, "urlopen", fake_urlopen)
    out = updates.trigger_update()
    assert out["triggered"] is False
    assert "401" in out["error"] and "TOKEN" in out["error"]
    get_settings.cache_clear()


def test_trigger_update_dropped_connection_is_treated_as_triggered(monkeypatch):
    # A successful update recreates *this* container, severing the response → not a failure.
    get_settings.cache_clear()
    monkeypatch.setenv("WATCHTOWER_URL", "http://192.168.2.6:8998")

    def fake_urlopen(req, timeout=0):
        raise urllib.error.URLError(ConnectionResetError("connection reset by peer"))

    monkeypatch.setattr(updates.urllib.request, "urlopen", fake_urlopen)
    out = updates.trigger_update()
    assert out["triggered"] is True
    get_settings.cache_clear()


def test_trigger_update_unreachable_is_an_error(monkeypatch):
    # A refused connection means Watchtower isn't listening → real, surfaced failure.
    get_settings.cache_clear()
    monkeypatch.setenv("WATCHTOWER_URL", "http://192.168.2.6:8998")

    def fake_urlopen(req, timeout=0):
        raise urllib.error.URLError(ConnectionRefusedError("connection refused"))

    monkeypatch.setattr(updates.urllib.request, "urlopen", fake_urlopen)
    out = updates.trigger_update()
    assert out["triggered"] is False and "Could not reach" in out["error"]
    get_settings.cache_clear()


def test_test_connection_not_configured(monkeypatch):
    get_settings.cache_clear()
    monkeypatch.delenv("WATCHTOWER_URL", raising=False)
    out = updates.test_update_connection()
    assert out["configured"] is False and out["status"] == "not_configured"
    assert out["reachable"] is False
    get_settings.cache_clear()


def test_test_connection_probes_root_not_update_endpoint(monkeypatch):
    # The test must NEVER hit /v1/update (that would perform an update) — only the API root.
    get_settings.cache_clear()
    monkeypatch.setenv("WATCHTOWER_URL", "http://192.168.2.6:8998")
    monkeypatch.setenv("WATCHTOWER_TOKEN", "s3cr3t")
    seen = {}

    def fake_urlopen(req, timeout=0):
        seen["url"] = req.full_url
        seen["method"] = req.get_method()
        return _FakeResp(status=404)  # Watchtower returns 404 at the root → still reachable

    monkeypatch.setattr(updates.urllib.request, "urlopen", fake_urlopen)
    out = updates.test_update_connection()
    assert seen["url"] == "http://192.168.2.6:8998/"
    assert "/v1/update" not in seen["url"]
    assert out["status"] == "ok" and out["reachable"] is True and out["token_set"] is True
    get_settings.cache_clear()


def test_test_connection_reports_unreachable(monkeypatch):
    get_settings.cache_clear()
    monkeypatch.setenv("WATCHTOWER_URL", "http://192.168.2.6:8998")

    def fake_urlopen(req, timeout=0):
        raise urllib.error.URLError(ConnectionRefusedError("connection refused"))

    monkeypatch.setattr(updates.urllib.request, "urlopen", fake_urlopen)
    out = updates.test_update_connection()
    assert out["status"] == "unreachable" and out["reachable"] is False
    assert "Could not reach" in out["detail"]
    get_settings.cache_clear()


def test_test_connection_http_error_still_reachable(monkeypatch):
    # An HTTP error status at the root (e.g. 401) still proves the server is up → reachable.
    get_settings.cache_clear()
    monkeypatch.setenv("WATCHTOWER_URL", "http://192.168.2.6:8998")

    def fake_urlopen(req, timeout=0):
        raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, None)

    monkeypatch.setattr(updates.urllib.request, "urlopen", fake_urlopen)
    out = updates.test_update_connection()
    assert out["status"] == "ok" and out["reachable"] is True
    get_settings.cache_clear()


# ── the self-update ledger ───────────────────────────────────────────────────
#
# Self-update is the one operation that destroys its own evidence: a successful update
# recreates the container mid-response, so the request looks exactly like a dropped
# connection and the container log the user would grep is replaced along with it. These
# tests pin the invariant that makes "it never seems to work" answerable — every attempt
# is recorded before the call, and the verdict is decided by comparing builds afterwards.


def _attempts():
    from sqlalchemy import select

    from pathbrain.database import session_scope
    from pathbrain.models import UpdateAttempt

    with session_scope() as session:
        rows = session.scalars(select(UpdateAttempt).order_by(UpdateAttempt.id)).all()
        return [
            {
                "id": r.id,
                "outcome": r.outcome,
                "verdict": r.verdict,
                "http_status": r.http_status,
                "token_sent": r.token_sent,
                "url": r.url,
                "git_sha_before": r.git_sha_before,
                "git_sha_after": r.git_sha_after,
                "response_body": r.response_body,
                "detail": r.detail,
                "error": r.error,
            }
            for r in rows
        ]


def _clear_attempts():
    from pathbrain.database import session_scope
    from pathbrain.models import UpdateAttempt

    with session_scope() as session:
        for row in session.query(UpdateAttempt).all():
            session.delete(row)


def test_every_attempt_is_recorded_with_the_build_it_ran_on(monkeypatch):
    _clear_attempts()
    get_settings.cache_clear()
    monkeypatch.setenv("WATCHTOWER_URL", "http://192.168.2.6:8998")
    monkeypatch.setenv("WATCHTOWER_TOKEN", "s3cr3t")
    monkeypatch.setenv("PATHBRAIN_GIT_SHA", "a" * 40)
    monkeypatch.setattr(updates.urllib.request, "urlopen", lambda req, timeout=0: _FakeResp())

    out = updates.trigger_update()
    assert out["triggered"] is True

    (row,) = _attempts()
    assert row["outcome"] == "accepted"
    assert row["http_status"] == 200
    assert row["token_sent"] is True
    assert row["url"] == "http://192.168.2.6:8998/v1/update?image=ghcr.io/jmorganthall/pathbrain"
    # The build at press time is the whole basis of the later verdict.
    assert row["git_sha_before"] == "a" * 40
    assert row["verdict"] == "pending"  # "accepted" is not "it worked"
    assert row["response_body"] == "Updated PathBrain"
    assert out["attempt_id"] == row["id"]
    get_settings.cache_clear()


def test_accepted_but_unchanged_build_is_reported_as_no_change(monkeypatch):
    # The failure the user actually hit: Watchtower says 200, nothing updates. Left to the
    # old code this was indistinguishable from success, because "triggered" was the only
    # thing ever recorded.
    _clear_attempts()
    get_settings.cache_clear()
    monkeypatch.setenv("WATCHTOWER_URL", "http://192.168.2.6:8998")
    monkeypatch.setenv("PATHBRAIN_GIT_SHA", "a" * 40)
    monkeypatch.setattr(updates.urllib.request, "urlopen", lambda req, timeout=0: _FakeResp())
    updates.trigger_update()

    # Not yet — a pull + recreate takes a moment, so an immediate check stays pending.
    updates.verify_pending_updates()
    assert _attempts()[0]["verdict"] == "pending"

    # …but once the grace period has passed on the SAME build, it never happened.
    monkeypatch.setattr(updates, "VERIFY_AFTER_SECONDS", -1)
    assert updates.verify_pending_updates() == 1
    row = _attempts()[0]
    assert row["verdict"] == "no_change"
    assert "scope" in (row["detail"] or "")  # names the usual cause
    get_settings.cache_clear()


def test_a_changed_build_confirms_the_update(monkeypatch):
    _clear_attempts()
    get_settings.cache_clear()
    monkeypatch.setenv("WATCHTOWER_URL", "http://192.168.2.6:8998")
    monkeypatch.setenv("PATHBRAIN_GIT_SHA", "a" * 40)
    monkeypatch.setattr(updates.urllib.request, "urlopen", lambda req, timeout=0: _FakeResp())
    updates.trigger_update()

    # Restart onto the new image — which is exactly when verify runs (app startup).
    get_settings.cache_clear()
    monkeypatch.setenv("PATHBRAIN_GIT_SHA", "b" * 40)
    assert updates.verify_pending_updates() == 1
    row = _attempts()[0]
    assert row["verdict"] == "confirmed"
    assert row["git_sha_after"] == "b" * 40
    get_settings.cache_clear()


def test_a_dropped_connection_stays_pending_until_the_build_is_compared(monkeypatch):
    # A severed response is what a successful update looks like from inside — and also what a
    # hung Watchtower looks like. It must not be recorded as a success on its own.
    _clear_attempts()
    get_settings.cache_clear()
    monkeypatch.setenv("WATCHTOWER_URL", "http://192.168.2.6:8998")
    monkeypatch.setenv("PATHBRAIN_GIT_SHA", "a" * 40)

    def fake_urlopen(req, timeout=0):
        raise urllib.error.URLError(ConnectionResetError("connection reset by peer"))

    monkeypatch.setattr(updates.urllib.request, "urlopen", fake_urlopen)
    assert updates.trigger_update()["triggered"] is True
    row = _attempts()[0]
    assert row["outcome"] == "dropped"
    assert row["verdict"] == "pending"
    get_settings.cache_clear()


def test_a_request_that_never_landed_is_recorded_as_failed(monkeypatch):
    _clear_attempts()
    get_settings.cache_clear()
    monkeypatch.setenv("WATCHTOWER_URL", "http://192.168.2.6:8998")

    def fake_urlopen(req, timeout=0):
        raise urllib.error.URLError(ConnectionRefusedError("connection refused"))

    monkeypatch.setattr(updates.urllib.request, "urlopen", fake_urlopen)
    updates.trigger_update()
    row = _attempts()[0]
    assert row["outcome"] == "unreachable"
    assert row["verdict"] == "failed"  # nothing to wait for — it never got out
    get_settings.cache_clear()


def test_a_rejected_token_is_recorded_as_failed(monkeypatch):
    _clear_attempts()
    get_settings.cache_clear()
    monkeypatch.setenv("WATCHTOWER_URL", "http://192.168.2.6:8998")
    monkeypatch.setenv("WATCHTOWER_TOKEN", "wrong")

    def fake_urlopen(req, timeout=0):
        raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, None)

    monkeypatch.setattr(updates.urllib.request, "urlopen", fake_urlopen)
    updates.trigger_update()
    row = _attempts()[0]
    assert row["outcome"] == "rejected" and row["http_status"] == 401
    assert row["verdict"] == "failed"
    assert "TOKEN" in (row["detail"] or "")
    get_settings.cache_clear()


def test_update_log_endpoint_lists_attempts_newest_first(client, monkeypatch):
    _clear_attempts()
    get_settings.cache_clear()
    monkeypatch.setenv("WATCHTOWER_URL", "http://192.168.2.6:8998")
    monkeypatch.setenv("PATHBRAIN_GIT_SHA", "a" * 40)
    monkeypatch.setattr(updates.urllib.request, "urlopen", lambda req, timeout=0: _FakeResp())
    updates.trigger_update()
    updates.trigger_update()

    body = client.get("/api/update/log").json()
    assert [a["id"] for a in body["attempts"]] == sorted(
        (a["id"] for a in body["attempts"]), reverse=True
    )
    assert len(body["attempts"]) == 2
    assert body["running_sha"] == "a" * 40
    assert body["attempts"][0]["outcome"] == "accepted"
    get_settings.cache_clear()


def test_an_unconfigured_press_is_still_recorded(monkeypatch):
    # "I clicked it and nothing happened" has to leave a trace even when there was nothing
    # to call — otherwise the absence of a record is itself ambiguous.
    _clear_attempts()
    get_settings.cache_clear()
    monkeypatch.delenv("WATCHTOWER_URL", raising=False)
    updates.trigger_update()
    row = _attempts()[0]
    assert row["outcome"] == "not_configured" and row["verdict"] == "failed"
    get_settings.cache_clear()


# ── a merge is not an image ──────────────────────────────────────────────────

RUNNING, MERGED, BETWEEN = "a" * 40, "b" * 40, "c" * 40


def _registry(monkeypatch, latest: str, published: set[str]):
    """A registry holding ``sha-…`` tags for ``published``, with ``:latest`` on one of them."""
    calls = []

    def digests(image, tags):
        calls.append(tags)
        by_tag = {f"sha-{s[:7]}": f"sha256:{s}" for s in published} | {"latest": f"sha256:{latest}"}
        return [by_tag.get(t) for t in tags]

    monkeypatch.setattr(updates, "_tag_digests", digests)
    monkeypatch.setattr(updates, "_fetch_latest_sha", lambda repo, branch: MERGED)
    monkeypatch.setenv("PATHBRAIN_GIT_SHA", RUNNING)
    get_settings.cache_clear()
    return calls


def test_a_merge_without_its_image_is_pending_not_available(monkeypatch):
    # Pressing Update now here used to pull the old image and report "no change".
    _registry(monkeypatch, latest=RUNNING, published={RUNNING})
    info = updates.version_info()
    assert info["build_pending"] is True and info["update_available"] is False


def test_the_update_appears_once_the_image_is_published(monkeypatch):
    _registry(monkeypatch, latest=RUNNING, published={RUNNING})
    updates.version_info()
    _registry(monkeypatch, latest=MERGED, published={RUNNING, MERGED})
    monkeypatch.setattr(updates, "_PENDING_TTL_S", 0.0)  # the short re-ask, not the five-minute one
    info = updates.version_info()
    assert info["update_available"] is True and info["build_pending"] is False


def test_an_older_image_still_counts_while_a_newer_one_builds(monkeypatch):
    _registry(monkeypatch, latest=BETWEEN, published={RUNNING, BETWEEN})
    info = updates.version_info()
    assert info["update_available"] is True and info["build_pending"] is True


def test_the_registry_is_not_asked_on_every_poll(monkeypatch):
    calls = _registry(monkeypatch, latest=MERGED, published={RUNNING, MERGED})
    updates.version_info()
    updates.version_info()
    assert len(calls) == 1


def test_changes_are_listed_newest_first_with_their_pull_request(monkeypatch):
    _registry(monkeypatch, latest=MERGED, published={RUNNING, MERGED})
    body = json.dumps({"commits": [
        {"sha": BETWEEN, "commit": {"message": "Older change (#7)\n\nbody"}},
        {"sha": MERGED, "commit": {"message": "Straight to main"}},
    ]}).encode()
    monkeypatch.setattr(updates.urllib.request, "urlopen", lambda req, timeout=0: _FakeResp(body=body))
    out = updates.changes()
    assert [(c.title, c.pr) for c in out.changes] == [("Straight to main", None), ("Older change", 7)]
    assert out.changes[1].url.endswith("/pull/7")


def test_changes_refuse_anything_that_is_not_a_commit(monkeypatch):
    monkeypatch.setenv("PATHBRAIN_GIT_SHA", RUNNING)
    get_settings.cache_clear()
    monkeypatch.setattr(updates, "_fetch_compare", lambda *a: pytest.fail("asked GitHub"))
    assert updates.changes("../../x").error


# ── an update never lands on a measurement unasked ───────────────────────────


@pytest.fixture()
def pressed(monkeypatch):
    """Watchtower configured, its call recorded instead of made, and a free pipeline."""
    monkeypatch.setenv("WATCHTOWER_URL", "http://192.168.2.6:8998")
    get_settings.cache_clear()
    calls = []

    def trigger():
        calls.append(coordinator.owner())
        return {"triggered": True}

    monkeypatch.setattr(updates, "trigger_update", trigger)
    monkeypatch.setattr(update_gate, "POLL_S", 0.01)
    job_queue.register_engines()
    return calls


def _soon(condition) -> bool:
    for _ in range(300):
        if condition():
            return True
        time.sleep(0.01)
    return False


def test_an_idle_update_keeps_the_pipeline_until_it_is_replaced(pressed):
    assert update_gate.request("now").triggered is True
    assert pressed == ["update"]
    assert coordinator.owner() == "update"  # nothing starts in the seconds before the restart


def test_a_press_does_not_wait_for_the_update_that_replaces_it(pressed, monkeypatch):
    # Watchtower answers only once it has stopped this container, and an open request keeps this
    # container from stopping: every update used to end in a kill ten seconds later.
    done = threading.Event()
    monkeypatch.setattr(update_gate, "ANSWER_S", 0.05)
    monkeypatch.setattr(updates, "trigger_update", lambda: {"triggered": done.wait(5)})
    try:
        assert update_gate.request("now").triggered is True
        assert not done.is_set()
    finally:
        done.set()


def test_a_busy_update_is_refused_and_names_what_is_running(client, pressed):
    with coordinator.hold("duel#1"):
        r = client.post("/api/update/trigger")
        assert client.get("/api/version").json()["update_busy"] == ["a duel session"]
    assert r.status_code == 409 and "a duel session" in r.json()["detail"]
    assert pressed == []


def test_a_waiting_update_runs_once_when_the_session_ends(client, pressed):
    with coordinator.hold("duel#1"):
        assert client.post("/api/update/trigger?mode=when_idle").json()["waiting"] is True
        client.post("/api/update/trigger?mode=when_idle")  # a second press is the same wait
        time.sleep(0.05)
        assert pressed == []
    assert _soon(lambda: pressed)
    time.sleep(0.05)
    assert pressed == ["update"]
    assert update_gate.status().update_waiting_since is None


def test_a_duel_that_steps_aside_is_not_over(pressed, monkeypatch):
    # Between rounds a duel lets go of the lock for whoever queued. An update must not take
    # that turn, nor count as a queued session and cause one.
    from pathbrain import duel

    running = {"on": True}
    monkeypatch.setattr(duel, "active", lambda: running["on"])
    job_queue.register("duel", duel.active)
    assert update_gate.request("when_idle").waiting is True
    time.sleep(0.05)
    assert pressed == [] and coordinator.waiting() == 0
    running["on"] = False
    assert _soon(lambda: pressed)


def test_a_waiting_update_can_be_called_off(client, pressed):
    with coordinator.hold("run#1"):
        client.post("/api/update/trigger?mode=when_idle")
        assert client.delete("/api/update/waiting").json() == {"cancelled": True}
    time.sleep(0.05)
    assert pressed == []


def test_a_score_pass_counts_as_busy(pressed, monkeypatch):
    monkeypatch.setattr(jobs, "list_jobs", lambda: [{"label": "Re-grade history", "status": "running"}])
    assert "Re-grade history" in update_gate.request("now").error
    assert pressed == []


def test_force_goes_ahead_anyway(pressed):
    with coordinator.hold("duel#1"):
        assert update_gate.request("force").triggered is True
    assert pressed == ["duel#1"]


# ── the compose file on the host ─────────────────────────────────────────────


def test_every_optional_compose_variable_is_one_the_check_knows():
    """A variable added to the shipped compose file reaches no existing install by itself, so
    it is either reported when missing or listed here as one no install runs without."""
    compose = (Path(__file__).parents[2] / "docker-compose.ghcr.yml").read_text()
    offered = set(re.findall(r'^\s+([A-Z_]+): "\$\{', compose, flags=re.M))
    always_set = {"PATHBRAIN_CONFIG_PROVIDER", "PATHBRAIN_OPNSENSE_URL", "PATHBRAIN_OPNSENSE_API_KEY",
                  "PATHBRAIN_OPNSENSE_API_SECRET", "PATHBRAIN_OPNSENSE_VERIFY_TLS"}
    # PCs are connected on the Devices page now; the token only keeps older setups working.
    not_needed = {"PATHBRAIN_FIELD_INGEST_TOKEN"}
    assert offered - always_set - not_needed == {i.key for i in deploy_check.ITEMS if i.where == "environment"}
    for item in deploy_check.ITEMS:
        assert item.line in compose


def test_missing_compose_lines_are_reported_without_values(monkeypatch):
    monkeypatch.setattr(deploy_check, "_in_container", lambda: True)
    monkeypatch.setenv("WATCHTOWER_TOKEN", "s3cr3t")
    monkeypatch.delenv("TZ", raising=False)
    get_settings.cache_clear()
    out = deploy_check.report()
    missing = {m.key for m in out.missing}
    assert "TZ" in missing and "WATCHTOWER_TOKEN" not in missing
    assert "s3cr3t" not in str(out)
