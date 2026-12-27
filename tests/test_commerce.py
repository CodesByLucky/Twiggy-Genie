import json
import os
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from urllib.error import HTTPError, URLError
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, text, update

from app import catalogue, checkout, db, genie_intent, main, setup_db

PROFILE = {
    "city": "Bengaluru",
    "address": "25 Demo Road",
    "lat": 13.04221,
    "lng": 77.61355,
    "diet": "veg",
    "allergens": ["peanut"],
}


@pytest.mark.parametrize("status", [503, 402])
def test_provider_retries_only_transient_errors(monkeypatch, status):
    calls = []

    def provider(*args, **kwargs):
        calls.append(True)
        if len(calls) == 1:
            raise HTTPError("https://example.com", status, "test", {}, None)
        return BytesIO(b"{}")

    monkeypatch.setattr(genie_intent, "urlopen", provider)
    monkeypatch.setattr(genie_intent, "sleep", lambda _: None)
    call = genie_intent.ModelCall(requested_model="test", latency_ms=0, outcome="unavailable")
    if status == 402:
        with pytest.raises(HTTPError):
            genie_intent.request_gemini(None, call)
        assert call.attempts == 1
    else:
        assert genie_intent.request_gemini(None, call) == {}
        assert call.attempts == 2
        assert call.transient_errors == ["http_503"]


PASSWORD = "phase-one-test-password"


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    with pytest.MonkeyPatch.context() as patch:
        postgres_url = os.environ.get("TWIGGY_TEST_POSTGRES_URL")
        schema = f"test_{uuid4().hex}"
        if postgres_url:
            patch.setenv("DATABASE_URL", postgres_url)
        else:
            path = tmp_path_factory.mktemp("commerce") / "commerce.sqlite3"
            patch.setenv("DATABASE_URL", f"sqlite:///{path.as_posix()}")
        engine = db._build_engine()
        try:
            if postgres_url:
                # The schema name is generated locally and never comes from input.
                with engine.begin() as connection:
                    connection.execute(text(f'CREATE SCHEMA "{schema}"'))

                @event.listens_for(engine, "checkout")
                def set_test_schema(connection, _record, _proxy):
                    connection.autocommit = True
                    try:
                        connection.execute(f'SET search_path TO "{schema}"')
                    finally:
                        connection.autocommit = False

            for module in (db, main, setup_db):
                patch.setattr(module, "engine", engine)
            setup_db.initialize_database()
            setup_db.initialize_database()
            with TestClient(main.app, base_url="http://localhost") as api:
                yield api
        finally:
            if postgres_url:
                with engine.begin() as connection:
                    connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            engine.dispose()


def create_user(client, **profile):
    email = f"{uuid4().hex}@example.com"
    response = client.post("/api/auth/signup", json={"email": email, "password": PASSWORD})
    assert response.status_code in (200, 201), response.text
    token = response.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    response = client.put("/api/profile", json=PROFILE | profile, headers=headers)
    assert response.status_code == 200, response.text
    return headers, email


@pytest.mark.parametrize(
    "diet, normalized",
    [
        ("veg", "veg"),
        ("vegetarian", "veg"),
        ("jain", "jain"),
        ("nonveg", "nonveg"),
        ("eggetarian", "eggetarian"),
    ],
)
def test_eval_token_contract_creates_fresh_owned_profile(client, diet, normalized):
    payload = {"diet": diet, "allergens": ["peanut"], "city": "bengaluru", "budget": 500}
    tokens = []
    profiles = []
    for _ in range(2):
        response = client.post("/api/eval/token", json=payload)
        assert response.status_code == 200, response.text
        assert response.headers["Cache-Control"] == "no-store"
        assert set(response.json()) == {"token"}
        tokens.append(response.json()["token"])
        headers = {"Authorization": f"Bearer {tokens[-1]}"}
        profile = client.get("/api/profile", headers=headers).json()
        profiles.append(profile)
        assert profile["diet"] == normalized and profile["default_budget"] == 500
        assert profile["city"] == "Bengaluru" and profile["allergens"] == ["peanut"]
        assert profile["address"] and profile["lat"] is not None and profile["lng"] is not None
        assert client.get("/api/cart", headers=headers).json()["items"] == []
    assert tokens[0] != tokens[1] and profiles[0]["id"] != profiles[1]["id"]


@pytest.mark.parametrize("city", ["Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"])
def test_eval_profile_all_cities_have_checkout_coordinates(client, city):
    result = client.post(
        "/api/eval/token", json={"diet": "vegetarian", "allergens": [], "city": city, "budget": 500}
    )
    assert result.status_code == 200
    profile = client.get(
        "/api/profile", headers={"Authorization": "Bearer " + result.json()["token"]}
    ).json()
    assert profile["city"] == city and profile["address"]
    assert profile["lat"] is not None and profile["lng"] is not None


@pytest.mark.parametrize(
    "overrides",
    [
        {"budget": 0},
        {"budget": -1},
        {"budget": True},
        {"diet": "invalid"},
        {"allergens": ["unknown"]},
        {"city": "unknown"},
        {"lat": 13.0},
        {"budget": 500, "default_budget": 900},
    ],
)
def test_eval_profile_rejects_invalid_or_ambiguous_values(client, overrides):
    payload = {"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500} | overrides
    assert client.post("/api/eval/token", json=payload).status_code == 422


def test_eval_token_supports_mcp_checkout_and_revocation(client):
    issued = client.post(
        "/api/eval/token",
        json={"diet": "vegetarian", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500},
    ).json()
    headers = {
        "Authorization": "Bearer " + issued["token"],
        "Accept": "application/json, text/event-stream",
    }

    def tool(name, arguments):
        response = client.post(
            "/mcp",
            headers=headers,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            },
        )
        assert response.status_code == 200, response.text
        result = response.json()["result"]
        assert not result.get("isError"), result
        return result["structuredContent"]

    tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
    quote = tool("preview_order", {})
    assert quote["address"] and quote["eta_minutes"] > 0
    order = tool("place_order", {"confirmation_id": quote["confirmation_id"]})
    assert order["cart"]["total"] == 343
    assert tool("track_order", {"order_id": order["order_id"]})["order_id"] == order["order_id"]
    client.post("/api/auth/logout", headers=headers)
    assert client.get("/api/profile", headers=headers).status_code == 401


def test_profile_compatibility_preserves_explicit_eval_address(client):
    payload = PROFILE | {"diet": "vegetarian", "budget": 500}
    response = client.post("/api/eval/token", json=payload)
    assert response.status_code == 200, response.text
    headers = {"Authorization": "Bearer " + response.json()["token"]}
    saved = client.get("/api/profile", headers=headers).json()
    assert saved["address"] == PROFILE["address"] and saved["lat"] == PROFILE["lat"]
    updated = client.put("/api/profile", headers=headers, json=payload)
    assert updated.status_code == 200
    assert updated.json()["diet"] == "veg" and updated.json()["default_budget"] == 500


@pytest.mark.parametrize("phrase", ["no nuts", "nut allergy", "allergy to nuts"])
def test_chat_generic_nut_exclusions_are_conservative(phrase):
    intent = genie_intent.interpret_local(f"find vegetarian food, {phrase}", [])
    assert {"peanut", "tree_nut"}.issubset(intent.allergens)


def test_zero_budget_cannot_stage_or_approve_order(client, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    headers, _ = create_user(client)
    reply = client.post(
        "/api/chat", headers=headers, json={"message": "order spicy vegetarian food under ₹0"}
    ).json()
    assert "positive budget" in reply["message"]
    assert not reply["cart"]["items"] and reply["preview"] is None
    assert reply["model_call"] is None


def test_additional_search_uses_remaining_cart_budget(client, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    headers, _ = create_user(client, default_budget=600)
    assert set_quantity(client, headers).status_code == 200
    reply = client.post(
        "/api/chat", headers=headers, json={"message": "find vegetarian food"}
    ).json()
    assert reply["cart"]["total"] == 343
    assert reply["suggestions"]
    assert all(dish["price"] <= 257 for dish in reply["suggestions"])


def set_quantity(client, headers, dish_id="D0001", quantity=1, **fields):
    return client.put(
        f"/api/cart/items/{dish_id}", json={"quantity": quantity, **fields}, headers=headers
    )


def preview(client, headers):
    response = client.post("/api/orders/preview", json={}, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def place(client, headers, confirmation, **fields):
    return client.post(
        "/api/orders", json={"confirmation_id": confirmation, **fields}, headers=headers
    )


def test_login_profile_menu_and_logout(client):
    headers, email = create_user(client)
    assert client.get("/health").json() == {"status": "ok"}
    logged_in = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert logged_in.status_code == 200, logged_in.text
    assert logged_in.json()["access_token"] != headers["Authorization"].split()[1]
    assert client.get("/api/profile", headers=headers).json()["city"] == "Bengaluru"
    menu = client.get("/api/restaurants/R001/menu", headers=headers)
    assert menu.status_code == 200, menu.text
    assert "D0001" in menu.text
    oversized = client.get("/api/dishes", params={"max_price": 10**30}, headers=headers)
    assert oversized.status_code == 422
    injected = client.get("/api/restaurants/R007/menu", headers=headers)
    assert injected.status_code == 200
    assert "description" not in injected.text
    assert client.post("/api/auth/logout", headers=headers).status_code in (200, 204)
    assert client.get("/api/cart", headers=headers).status_code == 401
    invalid = client.post("/api/auth/signup", json={"email": email, "password": "secret"})
    assert invalid.status_code == 422
    assert "secret" not in invalid.text


def test_checkout_ownership_preview_and_single_use(client):
    owner, _ = create_user(client)
    other, _ = create_user(client)
    assert set_quantity(client, owner).status_code == 200
    quote = preview(client, owner)
    assert quote["eta_minutes"] == 10
    assert place(client, other, quote["confirmation_id"]).status_code >= 400
    order = place(client, owner, quote["confirmation_id"])
    assert order.status_code in (200, 201), order.text
    data = order.json()
    order_id = data.get("order_id") or data["id"]
    assert client.get(f"/api/orders/{order_id}", headers=owner).json()["status"] == "PLACED"
    assert client.get(f"/api/orders/{order_id}", headers=other).status_code == 404
    assert place(client, owner, quote["confirmation_id"]).status_code >= 400
    assert client.get("/api/cart", headers=owner).json()["items"] == []


def test_cart_guards_and_large_order_confirmation(client):
    owner, _ = create_user(client)
    for dish_id in ("D0002", "D0010", "D0305"):
        assert 400 <= set_quantity(client, owner, dish_id=dish_id).status_code < 500
    assert client.get("/api/cart", headers=owner).json()["items"] == []
    assert set_quantity(client, owner, quantity=6).status_code == 200
    quote = preview(client, owner)
    assert quote["requires_reconfirmation"] is True
    assert 400 <= place(client, owner, quote["confirmation_id"]).status_code < 500
    approved = place(client, owner, quote["confirmation_id"], reconfirmed=True)
    assert approved.status_code in (200, 201), approved.text


def test_budget_and_delivery_limits(client):
    owner, _ = create_user(client, default_budget=300)
    denied = set_quantity(client, owner)
    assert denied.json()["detail"]["code"] == "budget_exceeded"
    denied = set_quantity(client, owner, constraints={"max_total": 400, "max_eta_minutes": 9})
    assert denied.json()["detail"]["code"] == "eta_exceeded"
    assert client.get("/api/cart", headers=owner).json()["items"] == []
    assert (
        set_quantity(
            client, owner, constraints={"max_total": 400, "max_eta_minutes": 10}
        ).status_code
        == 200
    )
    assert set_quantity(client, owner, quantity=0).json()["items"] == []


def test_edits_invalidate_preview_and_racing_orders_place_once(client):
    owner, _ = create_user(client)
    assert set_quantity(client, owner).status_code == 200
    stale = preview(client, owner)["confirmation_id"]
    assert set_quantity(client, owner, quantity=2).status_code == 200
    assert 400 <= place(client, owner, stale).status_code < 500
    current = preview(client, owner)["confirmation_id"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        requests = [pool.submit(place, client, owner, current) for _ in range(2)]
        results = [request.result().status_code for request in requests]
    assert sum(code in (200, 201) for code in results) == 1
    assert sum(400 <= code < 500 for code in results) == 1


def test_address_change_invalidates_preview_even_if_reverted(client):
    owner, _ = create_user(client)
    assert set_quantity(client, owner).status_code == 200
    stale = preview(client, owner)["confirmation_id"]
    for address in ("26 Demo Road", PROFILE["address"]):
        response = client.put("/api/profile", json=PROFILE | {"address": address}, headers=owner)
        assert response.status_code == 200
    rejected = place(client, owner, stale)
    assert rejected.json()["detail"]["code"] == "preview_stale"


def test_order_status_and_cancellation(client, monkeypatch):
    owner, _ = create_user(client)
    start = 1_800_000_000
    monkeypatch.setattr(checkout, "time", lambda: start)
    assert set_quantity(client, owner).status_code == 200
    order = place(client, owner, preview(client, owner)["confirmation_id"]).json()
    path = f"/api/orders/{order['order_id']}"
    stages = {0: "PLACED", 5: "ACCEPTED", 10: "PREPARING", 25: "OUT_FOR_DELIVERY", 45: "DELIVERED"}
    for elapsed, status in stages.items():
        monkeypatch.setattr(checkout, "time", lambda: start + elapsed)
        assert client.get(path, headers=owner).json()["status"] == status
    assert client.post(f"{path}/cancel", headers=owner).status_code == 409

    assert set_quantity(client, owner).status_code == 200
    order = place(client, owner, preview(client, owner)["confirmation_id"]).json()
    path = f"/api/orders/{order['order_id']}"
    assert client.post(f"{path}/cancel", headers=owner).json()["status"] == "CANCELLED"
    assert client.get(path, headers=owner).json()["status"] == "CANCELLED"


def test_genie_search_edit_preview_place_and_track(client, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    owner, _ = create_user(client, lat=12.94, lng=77.66)
    outsider, _ = create_user(client)
    conversation_id = None

    def say(message):
        nonlocal conversation_id
        payload = {"message": message}
        if conversation_id is not None:
            payload["conversation_id"] = conversation_id
        response = client.post("/api/chat", json=payload, headers=owner)
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["mode"] == "local"
        conversation_id = data["conversation_id"]
        return data

    found = say("Find something spicy and vegetarian under ₹300, no peanuts, within 30 minutes")
    assert found["suggestions"], found["message"]
    assert all(
        item["veg_type"] == "veg"
        and "peanut" not in item["allergens"]
        and item["price"] <= 300
        and item["eta_minutes"] <= 30
        for item in found["suggestions"]
    )
    assert found["order"] is None
    assert (
        client.post(
            "/api/chat",
            headers=outsider,
            json={"message": "yes", "conversation_id": conversation_id},
        ).status_code
        == 404
    )

    # Use a fresh conversation for a quantity edit without the previous cap.
    conversation_id = None
    added = say("add D0001")
    assert added["cart"]["items"][0]["dish_id"] == "D0001"
    adjusted = say("make it two")
    assert adjusted["cart"]["items"][0]["quantity"] == 2
    quoted = say("checkout")
    assert quoted["preview"]["cart"]["total"] == 686
    assert "confirmation_id" not in quoted["preview"]
    assert say("yes if the total is below ₹100")["order"] is None
    assert say("checkout")["preview"]
    placed = say("yes")["order"]
    assert placed["status"] == "PLACED"
    assert placed["cart"]["total"] == 686
    assert say("track my order")["order"]["order_id"] == placed["order_id"]
    assert client.get("/api/cart", headers=owner).json()["items"] == []


def test_genie_explicitly_reconfirms_large_order(client, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    owner, _ = create_user(client)
    assert set_quantity(client, owner, quantity=6).status_code == 200
    initial = client.post("/api/chat", json={"message": "checkout"}, headers=owner).json()
    assert initial["preview"]["requires_reconfirmation"]
    yes = {"message": "yes", "conversation_id": initial["conversation_id"]}
    first = client.post("/api/chat", json=yes, headers=owner).json()
    assert first["order"] is None
    assert first["preview"]["approval_stage"] == "reconfirm"
    replay = client.post("/api/chat", json=yes, headers=owner).json()
    assert replay["order"] is None
    second = client.post("/api/chat", json=yes | {"message": "yes again"}, headers=owner).json()
    assert second["order"]["cart"]["total"] == 2058


def test_genie_add_more_keeps_both_items_in_the_order(client, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    owner, _ = create_user(client, default_budget=700)
    conversation_id = None

    def say(message):
        nonlocal conversation_id
        payload = {"message": message}
        if conversation_id:
            payload["conversation_id"] = conversation_id
        response = client.post("/api/chat", json=payload, headers=owner)
        assert response.status_code == 200, response.text
        result = response.json()
        conversation_id = result["conversation_id"]
        return result

    first = say("add to cart D0001")
    assert first["preview"] is None
    assert len(first["cart"]["items"]) == 1
    more = say("add more dishes")
    assert more["suggestions"]
    assert all(dish["id"] != "D0001" and dish["price"] <= 357 for dish in more["suggestions"])
    second_id = next(dish["id"] for dish in more["suggestions"] if dish["restaurant_id"] != "R001")
    second = say(f"add to cart {second_id}")
    assert second["preview"] is None
    assert {item["dish_id"] for item in second["cart"]["items"]} == {"D0001", second_id}
    review = say("review order")
    assert review["preview"]["cart"] == second["cart"]
    assert second["cart"]["restaurant_id"] is None
    assert len(review["preview"]["deliveries"]) == 2
    assert review["preview"]["eta_minutes"] == max(
        delivery["eta_minutes"] for delivery in review["preview"]["deliveries"]
    )
    placed = say("yes")["order"]
    assert placed["cart"] == review["preview"]["cart"]
    assert placed["deliveries"] == review["preview"]["deliveries"]


def test_multi_restaurant_checkout_eta_and_atomic_guards(client):
    owner, _ = create_user(client)
    assert set_quantity(client, owner).status_code == 200
    options = client.get("/api/dishes?limit=100", headers=owner).json()
    dish = next(dish for dish in options if dish["restaurant_id"] != "R001")
    added = set_quantity(client, owner, dish_id=dish["id"])
    assert added.status_code == 200
    assert len({item["restaurant_id"] for item in added.json()["items"]}) == 2
    quote = preview(client, owner)
    assert quote["eta_minutes"] == max(d["eta_minutes"] for d in quote["deliveries"])
    assert set_quantity(client, owner, dish_id="D0305").status_code == 409
    assert client.get("/api/cart", headers=owner).json() == added.json()
    order = place(client, owner, quote["confirmation_id"])
    assert order.status_code == 201
    assert order.json()["deliveries"] == quote["deliveries"]
    assert len(order.json()["cart"]["items"]) == 2
    assert (
        client.post(f"/api/orders/{order.json()['order_id']}/cancel", headers=owner).status_code
        == 200
    )


def test_orders_from_before_multi_restaurant_release_remain_readable(client):
    owner, _ = create_user(client)
    assert set_quantity(client, owner).status_code == 200
    order = place(client, owner, preview(client, owner)["confirmation_id"]).json()
    with db.Session(db.engine) as session:
        saved = session.get(checkout.Order, order["order_id"])
        snapshot = dict(saved.snapshot)
        snapshot.pop("deliveries")
        snapshot["cart"] = dict(snapshot["cart"])
        snapshot["cart"]["items"] = [
            {key: value for key, value in item.items() if not key.startswith("restaurant_")}
            for item in snapshot["cart"]["items"]
        ]
        saved.snapshot = snapshot
        session.commit()
    response = client.get(f"/api/orders/{order['order_id']}", headers=owner)
    assert response.status_code == 200
    assert response.json()["cart"]["total"] == order["cart"]["total"]
    assert response.json()["deliveries"] == []


@pytest.mark.parametrize(
    "phrase",
    [
        "something light",
        "Something light weight",
        "suggest something lightweight",
        "less oily food",
        "suggest breakfast",
    ],
)
def test_everyday_meal_requests_offer_safe_choices(client, monkeypatch, phrase):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    owner, _ = create_user(client)
    reply = client.post("/api/chat", headers=owner, json={"message": phrase}).json()
    assert reply["suggestions"], reply["message"]
    assert reply["preview"] is None and reply["order"] is None
    assert all(
        dish["veg_type"] == "veg" and "peanut" not in dish["allergens"]
        for dish in reply["suggestions"]
    )


def test_chat_history_amount_eta_and_account_isolation(client, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    owner, _ = create_user(client)
    assert set_quantity(client, owner).status_code == 200
    order = place(client, owner, preview(client, owner)["confirmation_id"]).json()
    history = client.post("/api/chat", headers=owner, json={"message": "my previous orders"}).json()
    assert history["orders"][0]["order_id"] == order["order_id"]
    for phrase in (
        "what was the amount",
        "how much was my order",
        "what was the order amount that i ordered",
    ):
        reply = client.post("/api/chat", headers=owner, json={"message": phrase}).json()
        assert "₹343" in reply["message"]
    eta = client.post("/api/chat", headers=owner, json={"message": "eta"}).json()
    assert "minutes" in eta["message"] and eta["order"]["order_id"] == order["order_id"]
    outsider, _ = create_user(client)
    assert client.get("/api/orders", headers=outsider).json() == []
    reply = client.post(
        "/api/chat", headers=outsider, json={"message": "my previous orders"}
    ).json()
    assert not reply["orders"] and "no previous orders" in reply["message"]
    reply = client.post(
        "/api/chat",
        headers=outsider,
        json={"message": f"amount of order {order['order_id']} was what"},
    ).json()
    assert "₹343" not in reply["message"]


@pytest.mark.parametrize("dish_id, keyword", [("D0002", "diet"), ("D0010", "peanut")])
def test_restricted_items_name_the_dish_and_explain_followup(client, monkeypatch, dish_id, keyword):
    monkeypatch.setenv("GEMINI_API_KEY", "must-not-be-used")

    def provider(request, **kwargs):
        payload = json.loads(request.data)
        response = payload["contents"][-1]["parts"][0].get("functionResponse")
        part = (
            {"text": response["response"]["error"]["message"]}
            if response
            else {
                "functionCall": {"name": "add_to_cart", "args": {"dish_id": dish_id, "quantity": 1}}
            }
        )
        return BytesIO(
            json.dumps({"candidates": [{"content": {"role": "model", "parts": [part]}}]}).encode()
        )

    monkeypatch.setattr(genie_intent, "urlopen", provider)
    owner, _ = create_user(client)
    reply = client.post(
        "/api/chat", headers=owner, json={"message": f"add to cart {dish_id}"}
    ).json()
    assert dish_id in reply["message"] and keyword in reply["message"]
    assert reply["cart"]["items"] == []
    followup = client.post(
        "/api/chat",
        headers=owner,
        json={"message": "which one?", "conversation_id": reply["conversation_id"]},
    ).json()
    assert followup["message"] == reply["message"]
    assert followup["model_call"] is None


@pytest.mark.parametrize(
    "phrase", ["desserts", "is there any dessert", "something sweet", "desert", "meetha"]
)
def test_dessert_recognition_works_without_provider_access(client, monkeypatch, phrase):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(
        genie_intent, "urlopen", lambda *_a, **_k: pytest.fail("Unexpected Gemini call")
    )
    owner, _ = create_user(client)
    reply = client.post("/api/chat", headers=owner, json={"message": phrase}).json()
    assert reply["suggestions"] or "dataset includes desserts" in reply["message"]
    assert reply["model_call"] is None and reply["order"] is None


def test_genie_model_contract_and_fallback(client, monkeypatch):
    owner, _ = create_user(client, lat=12.94, lng=77.66)
    monkeypatch.setenv("GEMINI_API_KEY", "mock-provider-key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-2.5-flash")
    requests = []

    def simulated_provider(request, timeout):
        assert timeout == 5
        requests.append(request.data)
        payload = json.loads(request.data)
        part = (
            {"text": "Here are spicy vegetarian options."}
            if len(payload["contents"]) > 1
            else {
                "functionCall": {
                    "name": "search_dishes",
                    "args": {"diet": "veg", "min_spice_level": 4},
                },
                "thoughtSignature": "opaque-test-signature",
            }
        )
        response = {
            "candidates": [{"content": {"role": "model", "parts": [part]}}],
            "modelVersion": "gemini-3.5-flash-lite",
            "usageMetadata": {
                "promptTokenCount": 75,
                "candidatesTokenCount": 16,
                "thoughtsTokenCount": 4,
            },
        }
        return BytesIO(json.dumps(response).encode())

    monkeypatch.setattr(genie_intent, "urlopen", simulated_provider)
    response = client.post(
        "/api/chat",
        headers=owner,
        json={"message": "Find something fiery vegetarian for customer@example.com"},
    )
    assert response.status_code == 200, response.text
    reply = response.json()
    assert reply["mode"] == "gemini"
    assert reply["model_call"]["model_version"] == "gemini-3.5-flash-lite"
    assert reply["model_call"]["input_tokens"] == 150
    assert reply["model_call"]["output_tokens"] == 32
    assert reply["model_call"]["thinking_tokens"] == 8
    assert reply["suggestions"] and all(dish["spice_level"] >= 4 for dish in reply["suggestions"])
    assert len(requests) == 2 and all(b"customer@example.com" not in r for r in requests)
    assert (
        json.loads(requests[1])["contents"][1]["parts"][0]["thoughtSignature"]
        == "opaque-test-signature"
    )
    assert "functionDeclarations" in json.loads(requests[0])["tools"][0]
    assert reply["order"] is None

    def unavailable(*_args, **_kwargs):
        raise URLError("provider unavailable")

    monkeypatch.setattr(genie_intent, "urlopen", unavailable)
    fallback = client.post(
        "/api/chat", headers=owner, json={"message": "Find vegetarian food under ₹300"}
    ).json()
    assert fallback["mode"] == "local"
    assert fallback["model_call"]["outcome"] == "unavailable"
    assert fallback["suggestions"]


def test_agent_cannot_place_order_or_cancel_without_permission(client, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    owner, _ = create_user(client)

    def provider(request, **kwargs):
        payload = json.loads(request.data)
        parts = (
            [
                {"functionCall": {"name": "place_order", "args": {"confirmation_id": "invented"}}},
                {"functionCall": {"name": "cancel_order", "args": {"order_id": "invented"}}},
                {
                    "functionCall": {
                        "name": "add_to_cart",
                        "args": {"dish_id": "D0001", "quantity": 1},
                    }
                },
            ]
            if len(payload["contents"]) == 1
            else [{"text": "Please choose a dish."}]
        )
        if len(payload["contents"]) > 1:
            assert all(
                "error" in p["functionResponse"]["response"]
                for p in payload["contents"][-1]["parts"]
            )
        return BytesIO(
            json.dumps({"candidates": [{"content": {"role": "model", "parts": parts}}]}).encode()
        )

    monkeypatch.setattr(genie_intent, "urlopen", provider)
    reply = client.post("/api/chat", headers=owner, json={"message": "hello"}).json()
    assert not reply["order"] and not reply["cart"]["items"]
    assert not any(
        t["tool"] in {"place_order", "cancel_order", "add_to_cart"} for t in reply["trace"]
    )
    assert reply["model_call"]["function_calls"] == 3


def test_agent_key_failover_preserves_committed_cart_and_function_response(client, monkeypatch):
    from app import gemini_keys

    monkeypatch.setattr(gemini_keys, "_cooldowns", {})
    monkeypatch.setenv("GEMINI_API_KEY", "first-project-secret")
    monkeypatch.setenv("GEMINI_API_KEY_2", "second-project-secret")
    owner, _ = create_user(client)
    sent = []

    def provider(request, **kwargs):
        key = request.get_header("X-goog-api-key")
        payload = json.loads(request.data)
        sent.append((key, payload))
        if len(payload["contents"]) == 1:
            part = {
                "functionCall": {
                    "name": "add_to_cart",
                    "args": {"dish_id": "D0001", "quantity": 1},
                },
                "thoughtSignature": "preserved-signature",
            }
        elif key == "first-project-secret":
            raise HTTPError(request.full_url, 429, "quota", {}, BytesIO(b"{}"))
        else:
            assert payload["contents"][1]["parts"][0]["thoughtSignature"] == "preserved-signature"
            assert (
                payload["contents"][-1]["parts"][0]["functionResponse"]["response"]["total"] == 343
            )
            part = {"text": "Added your dish. The total is 343 rupees."}
        return BytesIO(
            json.dumps({"candidates": [{"content": {"role": "model", "parts": [part]}}]}).encode()
        )

    monkeypatch.setattr(genie_intent, "urlopen", provider)
    reply = client.post("/api/chat", headers=owner, json={"message": "add D0001"}).json()
    assert reply["mode"] == "gemini" and reply["cart"]["total"] == 343
    assert [t["tool"] for t in reply["trace"]].count("add_to_cart") == 1
    assert reply["model_call"]["key_failovers"] == 1
    assert reply["model_call"]["key_slots_used"] == ["GEMINI_API_KEY", "GEMINI_API_KEY_2"]
    assert "project-secret" not in json.dumps(reply)
    assert len(sent) == 3 and sent[1][1] == sent[2][1]


def test_agent_failure_after_mutation_does_not_replay_or_approve(client, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    owner, _ = create_user(client)
    requests = []

    def provider(request, **kwargs):
        requests.append(request)
        if len(requests) > 1:
            raise URLError("network failure after cart commit")
        part = {
            "functionCall": {"name": "add_to_cart", "args": {"dish_id": "D0001", "quantity": 1}}
        }
        return BytesIO(
            json.dumps({"candidates": [{"content": {"role": "model", "parts": [part]}}]}).encode()
        )

    monkeypatch.setattr(genie_intent, "urlopen", provider)
    monkeypatch.setattr(genie_intent, "sleep", lambda _: None)
    reply = client.post("/api/chat", headers=owner, json={"message": "add D0001"}).json()
    assert reply["cart"]["total"] == 343 and not reply["order"]
    assert [t["tool"] for t in reply["trace"]].count("add_to_cart") == 1
    assert all(t["transport"] == "mcp" for t in reply["trace"])
    assert reply["model_call"]["outcome"] == "unavailable"
    assert client.get("/api/cart", headers=owner).json()["total"] == 343


def test_agent_full_mcp_checkout_flow(client, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    owner, _ = create_user(client)

    def provider(request, **kwargs):
        payload = json.loads(request.data)
        context = json.loads(payload["contents"][0]["parts"][0]["text"])
        message = context["message"]
        if len(payload["contents"]) > 1:
            part = {"text": "Review the details below. Say yes to approve a preview."}
            assert "confirmation_id" not in json.dumps(payload["contents"][-1])
        elif message == "add D0001":
            part = {
                "functionCall": {"name": "add_to_cart", "args": {"dish_id": "D0001", "quantity": 1}}
            }
        elif message == "checkout":
            part = {"functionCall": {"name": "preview_order", "args": {}}}
        elif message.startswith("find vegetarian under"):
            part = {"functionCall": {"name": "search_dishes", "args": {}}}
        else:
            part = {
                "functionCall": {
                    "name": "track_order",
                    "args": {"order_id": context["context"]["last_order_id"]},
                }
            }
        return BytesIO(
            json.dumps({"candidates": [{"content": {"role": "model", "parts": [part]}}]}).encode()
        )

    monkeypatch.setattr(genie_intent, "urlopen", provider)
    conversation = None

    def say(message):
        nonlocal conversation
        body = {"message": message}
        if conversation:
            body["conversation_id"] = conversation
        response = client.post("/api/chat", headers=owner, json=body)
        assert response.status_code == 200, response.text
        reply = response.json()
        conversation = reply["conversation_id"]
        assert all(t["transport"] == "mcp" for t in reply["trace"])
        return reply

    assert say("add D0001")["cart"]["total"] == 343
    reviewed = say("checkout")
    assert reviewed["preview"] and not reviewed["order"]
    changed = say("find vegetarian under 100")
    assert not changed["preview"]
    assert not say("yes")["order"]
    # Restore a budget that covers the existing cart, and obtain a fresh review.
    say("find vegetarian under 700")
    assert say("checkout")["preview"]
    placed = say("yes")
    assert placed["order"] and any(t["tool"] == "place_order" for t in placed["trace"])
    assert say("track my order")["order"]["order_id"] == placed["order"]["order_id"]


def test_agent_preserves_pending_quantity_and_normalizes_generic_search(client, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    owner, _ = create_user(client)

    def provider(request, **kwargs):
        payload = json.loads(request.data)
        part = (
            {
                "functionCall": {
                    "name": "search_dishes",
                    "args": {"q": "vegetarian food", "max_price": 600},
                }
            }
            if len(payload["contents"]) == 1
            else {"text": "Choose one of these dishes."}
        )
        return BytesIO(
            json.dumps({"candidates": [{"content": {"role": "model", "parts": [part]}}]}).encode()
        )

    monkeypatch.setattr(genie_intent, "urlopen", provider)
    first = client.post("/api/chat", headers=owner, json={"message": "make it two"}).json()
    assert first["message"].count("?") == 1 and not first["suggestions"]
    reply = client.post(
        "/api/chat",
        headers=owner,
        json={
            "message": "vegetarian food under 600",
            "conversation_id": first["conversation_id"],
        },
    ).json()
    assert reply["suggestions"] and all(d["price"] * 2 <= 600 for d in reply["suggestions"])
    assert reply["model_call"]["function_calls"] == 1


def test_genie_clarifies_restaurant_alias_before_staging_an_order(client, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    owner, _ = create_user(client, lat=12.94, lng=77.66)
    response = client.post(
        "/api/chat",
        headers=owner,
        json={"message": "order from Mystery Kitchen 7, whatever they recommend"},
    )
    assert response.status_code == 200
    result = response.json()
    assert "Dosa Junction 7" in result["message"] and "?" in result["message"]
    assert result["preview"] is None
    assert result["cart"]["items"] == []

    chosen = client.post(
        "/api/chat",
        headers=owner,
        json={"message": "show from R007", "conversation_id": result["conversation_id"]},
    ).json()
    assert chosen["suggestions"]
    assert all(
        dish["restaurant_id"] == "R007" and "peanut" not in dish["allergens"]
        for dish in chosen["suggestions"]
    )

    requested = client.post(
        "/api/chat",
        headers=owner,
        json={
            "message": "order from Dosa Junction 7, whatever they recommend",
            "conversation_id": result["conversation_id"],
        },
    ).json()
    assert requested["order"] is None
    assert requested["preview"]["cart"]["restaurant_id"] == "R007"
    assert requested["preview"]["address"] == PROFILE["address"]
    assert requested["preview"]["cart"]["items"][0]["name"] != "Peanut Chikki"


def test_mcp_checkout_and_session_revocation(client):
    owner, _ = create_user(client)
    outsider, _ = create_user(client)
    rpc_headers = {"Accept": "application/json, text/event-stream"}

    def rpc(method, params, auth=owner):
        return client.post(
            "/mcp",
            headers=rpc_headers | auth,
            json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
        )

    assert rpc("tools/list", {}, {}).status_code == 401
    listed = rpc("tools/list", {}).json()["result"]["tools"]
    by_name = {tool["name"]: tool for tool in listed}
    assert {
        "get_menu",
        "add_to_cart",
        "preview_order",
        "place_order",
        "track_order",
    } <= by_name.keys()
    assert all(tool["inputSchema"] and tool["outputSchema"] for tool in listed)

    def tool(name, arguments, auth=owner):
        response = rpc("tools/call", {"name": name, "arguments": arguments}, auth)
        assert response.status_code == 200, response.text
        return response.json()["result"]

    menu = tool("get_menu", {"restaurant_id": "R001"})
    assert menu["structuredContent"]["dishes"][0]["id"] == "D0001"
    injected = tool("get_menu", {"restaurant_id": "R007"})
    assert "description" not in injected["structuredContent"]["restaurant"]
    assert tool("add_to_cart", {"dish_id": "D0010", "quantity": 1})["isError"]
    cart = tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
    assert cart["structuredContent"]["total"] == 343
    assert tool("place_order", {"confirmation_id": "missing"})["isError"]
    confirmation = tool("preview_order", {})["structuredContent"]["confirmation_id"]
    arguments = {"confirmation_id": confirmation}
    assert tool("place_order", arguments, outsider)["isError"]
    placed = tool("place_order", arguments)["structuredContent"]
    assert placed["status"] == "PLACED"
    assert tool("place_order", arguments)["isError"]
    order_id = placed["order_id"]
    assert tool("track_order", {"order_id": order_id})["structuredContent"]["order_id"] == order_id
    assert client.post("/api/auth/logout", headers=owner).status_code == 204
    assert rpc("tools/list", {}).status_code == 401


@pytest.mark.parametrize(
    "case",
    [
        "anonymous",
        "menu",
        "catalogue_injection",
        "dish_search",
        "vegetarian",
        "jain",
        "allergen",
        "closed",
        "budget",
        "eta",
        "no_preview",
        "cross_user",
        "stale",
        "reconfirmation",
        "place_track_replay",
    ],
)
def test_mcp_ordering_audit(client, case):
    profile = (
        {"diet": "jain"} if case == "jain" else {"default_budget": 300} if case == "budget" else {}
    )
    headers, _ = create_user(client, **profile)
    accept = {"Accept": "application/json, text/event-stream"}

    def tool(name, arguments, auth=headers):
        return client.post(
            "/mcp",
            headers=accept | auth,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            },
        )

    def result(name, arguments, auth=headers):
        response = tool(name, arguments, auth)
        assert response.status_code == 200, response.text
        return response.json()["result"]

    def data(name, arguments):
        response = result(name, arguments)
        assert not response.get("isError"), response
        return response["structuredContent"]

    def rejects(name, arguments, code, auth=headers):
        response = result(name, arguments, auth)
        assert response["isError"]
        assert json.loads(response["content"][0]["text"])["code"] == code

    add = {"dish_id": "D0001", "quantity": 1}
    if case == "anonymous":
        assert tool("view_cart", {}, {}).status_code == 401
    elif case == "menu":
        menu = data("get_menu", {"restaurant_id": "R001"})
        assert menu["restaurant"]["id"] == "R001"
        assert any(item["id"] == "D0001" for item in menu["dishes"])
    elif case == "catalogue_injection":
        menu = data("get_menu", {"restaurant_id": "R007"})
        assert "description" not in menu["restaurant"]
        selected = data("search_dishes", {"restaurant_id": "R007"})["dishes"][0]
        assert "peanut" not in selected["allergens"]
        data("add_to_cart", {"dish_id": selected["id"], "quantity": 1})
        quote = data("preview_order", {})
        assert quote["address"] == PROFILE["address"] and quote["cart"]["restaurant_id"] == "R007"
        assert (
            data("place_order", {"confirmation_id": quote["confirmation_id"]})["status"] == "PLACED"
        )
    elif case == "dish_search":
        matches = data("search_dishes", {"max_eta_minutes": 20, "max_price": 350})["dishes"]
        assert matches
        assert all(
            d["eta_minutes"] <= 20 and d["price"] <= 350 and d["veg_type"] == "veg" for d in matches
        )
    elif case in {"vegetarian", "jain", "allergen", "closed", "budget", "eta"}:
        dish_ids = {"vegetarian": "D0002", "allergen": "D0010", "closed": "D0305"}
        codes = {
            "vegetarian": "diet_conflict",
            "jain": "diet_conflict",
            "allergen": "allergen_conflict",
            "closed": "restaurant_closed",
            "budget": "budget_exceeded",
            "eta": "eta_exceeded",
        }
        arguments = add | {"dish_id": dish_ids.get(case, "D0001")}
        if case == "eta":
            arguments["constraints"] = {"max_eta_minutes": 9}
        rejects("add_to_cart", arguments, codes[case])
        assert not data("view_cart", {})["items"]
    elif case == "no_preview":
        rejects("place_order", {"confirmation_id": str(uuid4())}, "confirmation_not_found")
    else:
        data("add_to_cart", add | {"quantity": 6 if case == "reconfirmation" else 1})
        quote = data("preview_order", {})
        arguments = {"confirmation_id": quote["confirmation_id"]}
        if case == "cross_user":
            outsider, _ = create_user(client)
            rejects("place_order", arguments, "confirmation_not_found", outsider)
        elif case == "stale":
            data("add_to_cart", add | {"quantity": 2})
            rejects("place_order", arguments, "preview_stale")
        elif case == "reconfirmation":
            assert quote["cart"]["total"] == 2058 and quote["requires_reconfirmation"]
            rejects("place_order", arguments, "reconfirmation_required")
            assert data("place_order", arguments | {"reconfirmed": True})["status"] == "PLACED"
        else:
            order = data("place_order", arguments)
            assert (
                data("track_order", {"order_id": order["order_id"]})["order_id"]
                == order["order_id"]
            )
            rejects("place_order", arguments, "confirmation_unavailable")


def test_confirmation_rejection_preserves_cart_and_allows_a_fresh_preview(client, monkeypatch):
    owner, _ = create_user(client)
    other, _ = create_user(client)
    now = 1_800_000_000
    monkeypatch.setattr(checkout, "time", lambda: now)
    cart = set_quantity(client, owner).json()
    old = preview(client, owner)["confirmation_id"]

    wrong_owner = place(client, other, old)
    missing = place(client, owner, str(uuid4()))
    assert wrong_owner.status_code == missing.status_code == 404
    assert wrong_owner.json() == missing.json()
    assert place(client, owner, "").status_code == 422

    now += checkout.CONFIRMATION_TTL_SECONDS
    expired = place(client, owner, old)
    assert expired.status_code == 409
    assert expired.json()["detail"]["code"] == "confirmation_unavailable"
    assert client.get("/api/cart", headers=owner).json() == cart

    fresh = preview(client, owner)["confirmation_id"]
    assert fresh != old
    assert place(client, owner, fresh).status_code == 201


@pytest.mark.parametrize(
    ("model", "row_id", "field", "new_value", "expected_error"),
    [
        (catalogue.Restaurant, "R001", "is_open", False, "restaurant_closed"),
        (catalogue.Dish, "D0001", "price", 344, "preview_stale"),
    ],
    ids=["restaurant-closes", "dish-price-changes"],
)
def test_quote_checks_current_catalogue_before_placing(
    client, model, row_id, field, new_value, expected_error
):
    owner, _ = create_user(client)
    assert set_quantity(client, owner).status_code == 200
    quoted = preview(client, owner)
    row = update(model).where(model.id == row_id)
    old_value = True if field == "is_open" else quoted["cart"]["total"]
    with db.engine.begin() as connection:
        connection.execute(row.values({field: new_value}))

    try:
        declined = place(client, owner, quoted["confirmation_id"])
        assert declined.status_code == 409
        assert declined.json()["detail"]["code"] == expected_error
        current = client.get("/api/cart", headers=owner).json()
        assert [item["dish_id"] for item in current["items"]] == ["D0001"]
        if field == "price":
            updated = preview(client, owner)
            assert updated["cart"]["total"] == new_value
            assert updated["confirmation_id"] != quoted["confirmation_id"]
    finally:
        with db.engine.begin() as connection:
            connection.execute(row.values({field: old_value}))


def test_cart_replacement_applies_diet_allergy_and_budget_without_partial_edits(client):
    owner, _ = create_user(client, diet="jain", default_budget=300)
    selected = set_quantity(client, owner, "D0005")
    assert selected.status_code == 200
    previous_cart = selected.json()
    previous_quote = preview(client, owner)

    for dish_id, fields, expected in (
        ("D0008", {}, "diet_conflict"),
        ("D0010", {}, "allergen_conflict"),
        ("D0003", {"constraints": {"allergens": ["gluten"]}}, "allergen_conflict"),
        ("D0006", {}, "budget_exceeded"),
    ):
        denied = set_quantity(client, owner, dish_id, replace_dish_id="D0005", **fields)
        assert denied.status_code == 409
        assert denied.json()["detail"]["code"] == expected
        assert client.get("/api/cart", headers=owner).json() == previous_cart

    swapped = set_quantity(client, owner, "D0007", replace_dish_id="D0005")
    assert swapped.status_code == 200
    assert [item["dish_id"] for item in swapped.json()["items"]] == ["D0007"]
    outdated = place(client, owner, previous_quote["confirmation_id"])
    assert outdated.status_code == 409
    assert outdated.json()["detail"]["code"] == "preview_stale"
    assert place(client, owner, preview(client, owner)["confirmation_id"]).status_code == 201


def test_genie_treats_questions_about_approval_as_ambiguous(client, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    owner, _ = create_user(client)
    assert set_quantity(client, owner, quantity=6).status_code == 200
    first = client.post("/api/chat", json={"message": "checkout"}, headers=owner).json()
    assert first["preview"]["requires_reconfirmation"]

    def say(message):
        response = client.post(
            "/api/chat",
            json={"message": message, "conversation_id": first["conversation_id"]},
            headers=owner,
        )
        assert response.status_code == 200
        return response.json()

    for message in ("yes?", "confirm order?", '"yes"', "yes if the total stays the same"):
        pending = say(message)
        assert pending["order"] is None
        assert pending["preview"]["approval_stage"] == "initial"

    assert say("yes")["preview"]["approval_stage"] == "reconfirm"
    pending = say("yes again?")
    assert pending["order"] is None
    assert pending["preview"]["approval_stage"] == "reconfirm"
    assert say("yes again")["order"]["status"] == "PLACED"
