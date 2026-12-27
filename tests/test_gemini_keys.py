import json
from datetime import datetime
from io import BytesIO
from urllib.error import HTTPError
from urllib.request import Request

import pytest

from app import gemini_keys, genie_intent


@pytest.fixture(autouse=True)
def isolated_pool(monkeypatch):
    for slot in ("GEMINI_API_KEY", "GEMINI_API_KEY_2", "GEMINI_API_KEY_3"):
        monkeypatch.delenv(slot, raising=False)
    monkeypatch.setattr(gemini_keys, "_cooldowns", {})
    monkeypatch.setattr(genie_intent, "sleep", lambda _: None)


def request():
    return Request(
        "https://generativelanguage.googleapis.com/v1beta/models/test:generateContent",
        data=b'{"contents":[]}',
        headers={"Content-Type": "application/json"},
        method="POST",
    )


def model_call():
    return genie_intent.ModelCall(requested_model="test", latency_ms=0, outcome="unavailable")


def limited(headers=None, body=None):
    return HTTPError(
        "https://generativelanguage.googleapis.com/",
        429,
        "limited",
        headers or {},
        BytesIO(json.dumps(body or {}).encode()),
    )


def test_rate_limit_fails_over_without_replaying_request_payload(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "first-secret")
    monkeypatch.setenv("GEMINI_API_KEY_2", "second-secret")
    sent = []

    def provider(req, timeout):
        sent.append(req)
        if req.get_header("X-goog-api-key") == "first-secret":
            raise limited({"Retry-After": "120"})
        return BytesIO(b'{"success":true}')

    monkeypatch.setattr(genie_intent, "urlopen", provider)
    call = model_call()
    assert genie_intent.request_gemini(request(), call) == {"success": True}
    assert [r.get_header("X-goog-api-key") for r in sent] == ["first-secret", "second-secret"]
    assert all(r.data == request().data for r in sent)
    assert call.attempts == 2 and call.key_failovers == 1
    assert call.key_slots_used == ["GEMINI_API_KEY", "GEMINI_API_KEY_2"]
    assert "secret" not in call.model_dump_json()
    # Later Gemini rounds/turns skip the project already cooling down.
    assert genie_intent.request_gemini(request(), model_call()) == {"success": True}
    assert len(sent) == 3 and sent[-1].get_header("X-goog-api-key") == "second-secret"


def test_three_exhausted_projects_stop_without_hammering_or_sleeping(monkeypatch):
    for index, slot in enumerate(("GEMINI_API_KEY", "GEMINI_API_KEY_2", "GEMINI_API_KEY_3")):
        monkeypatch.setenv(slot, f"secret-{index}")
    sent = []

    def provider(req, timeout):
        sent.append(req)
        raise limited()

    monkeypatch.setattr(genie_intent, "urlopen", provider)
    monkeypatch.setattr(
        genie_intent, "sleep", lambda _: pytest.fail("Should fail over immediately")
    )
    call = model_call()
    with pytest.raises(HTTPError) as caught:
        genie_intent.request_gemini(request(), call)
    assert caught.value.code == 429 and len(sent) == 3 and call.key_failovers == 2
    assert call.retry_after_seconds >= 60
    next_call = model_call()
    with pytest.raises(HTTPError):
        genie_intent.request_gemini(request(), next_call)
    assert next_call.attempts == 0 and len(sent) == 3


def test_cooldown_expiry_and_duplicate_keys(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "same-secret")
    monkeypatch.setenv("GEMINI_API_KEY_2", "same-secret")
    monkeypatch.setenv("GEMINI_API_KEY_3", "third-secret")
    clock = [100.0]
    monkeypatch.setattr(gemini_keys, "monotonic", lambda: clock[0])
    credentials = gemini_keys.configured_keys()
    assert len(credentials) == 2 and "same-secret" not in repr(credentials)
    gemini_keys.cool_down(credentials[0], 60)
    assert [k.slot for k in gemini_keys.available_keys()[0]] == ["GEMINI_API_KEY_3"]
    clock[0] = 161
    assert len(gemini_keys.available_keys()[0]) == 2


def test_secondary_key_can_be_used_without_primary(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY_2", "secondary-only")
    monkeypatch.setattr(
        genie_intent,
        "urlopen",
        lambda req, **_: (
            BytesIO(b"{}") if req.get_header("X-goog-api-key") == "secondary-only" else None
        ),
    )
    call = model_call()
    assert genie_intent.request_gemini(request(), call) == {}
    assert call.key_slots_used == ["GEMINI_API_KEY_2"]


@pytest.mark.parametrize("status", [400, 401, 402, 403])
def test_non_rate_errors_do_not_rotate_credentials(monkeypatch, status):
    monkeypatch.setenv("GEMINI_API_KEY", "primary")
    monkeypatch.setenv("GEMINI_API_KEY_2", "secondary")
    sent = []

    def provider(req, timeout):
        sent.append(req)
        raise HTTPError(req.full_url, status, "test", {}, None)

    monkeypatch.setattr(genie_intent, "urlopen", provider)
    with pytest.raises(HTTPError):
        genie_intent.request_gemini(request(), model_call())
    assert len(sent) == 1 and not gemini_keys._cooldowns


def test_google_retry_info_and_daily_quota_are_respected(monkeypatch):
    monkeypatch.setattr(gemini_keys, "seconds_until_daily_reset", lambda: 1800)
    error = limited(
        body={
            "error": {
                "details": [
                    {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "180.5s"}
                ]
            }
        }
    )
    assert gemini_keys.retry_delay(error) >= 181
    error = limited(
        body={
            "error": {
                "details": [
                    {
                        "@type": "type.googleapis.com/google.rpc.QuotaFailure",
                        "violations": [
                            {"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}
                        ],
                    }
                ]
            }
        }
    )
    assert gemini_keys.retry_delay(error) == 1801


@pytest.mark.parametrize("stamp", ["2026-12-27T07:30:00+00:00", "2026-08-01T06:30:00+00:00"])
def test_daily_reset_uses_pacific_midnight_in_winter_and_summer(stamp):
    assert gemini_keys.seconds_until_daily_reset(datetime.fromisoformat(stamp)) == 1801


def test_request_budget_stops_retries(monkeypatch):
    from urllib.error import URLError

    monkeypatch.setenv("GEMINI_API_KEY", "budget-key")
    sent = []

    def provider(req, timeout):
        sent.append(req)
        raise HTTPError(req.full_url, 503, "busy", {}, None)

    monkeypatch.setattr(genie_intent, "urlopen", provider)
    call = model_call()
    call.request_limit = 1
    with pytest.raises(URLError):
        genie_intent.request_gemini(request(), call)
    assert len(sent) == call.attempts == 1
    assert "request_limit" not in call.model_dump()
