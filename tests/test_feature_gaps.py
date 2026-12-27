import json
from datetime import datetime, timedelta, timezone
from io import BytesIO
from uuid import uuid4

import test_commerce
from test_commerce import create_user, place, preview, set_quantity

from app import checkout, genie_intent, meal_context

client = test_commerce.client


def test_guest_chat_adds_incrementally_through_mcp_once(client, monkeypatch):
    host, _ = create_user(client, default_budget=1500)
    token = client.post("/api/group-cart/link", headers=host).json()["token"]
    guest = {"X-Twiggy-Share": token}
    monkeypatch.setenv("GEMINI_API_KEY", "guest-test-key")

    def model(request, **kwargs):
        payload = json.loads(request.data)
        part = (
            {"functionCall": {"name": "add_to_cart", "args": {"dish_id": "D0001", "quantity": 2}}}
            if len(payload["contents"]) == 1
            else {"text": "Added two servings."}
        )
        return BytesIO(
            json.dumps({"candidates": [{"content": {"role": "model", "parts": [part]}}]}).encode()
        )

    monkeypatch.setattr(genie_intent, "urlopen", model)
    body = {"message": "add 2 D0001", "request_id": str(uuid4())}
    for _ in range(2):
        reply = client.post("/api/group-cart/chat", headers=guest, json=body).json()
        assert reply["mode"] == "gemini"
        assert reply["cart"]["items"][0]["quantity"] == 2
        assert any(t["tool"] == "add_to_cart" and t["transport"] == "mcp" for t in reply["trace"])
    # A new request adds servings instead of overwriting other guests' quantities.
    body["request_id"] = str(uuid4())
    reply = client.post("/api/group-cart/chat", headers=guest, json=body).json()
    assert reply["cart"]["items"][0]["quantity"] == 4
    body["request_id"] = str(uuid4())
    reply = client.post("/api/group-cart/chat", headers=guest, json=body).json()
    assert reply["cart"]["items"][0]["quantity"] == 4  # budget blocks six servings
    # Discovery does not grant a mutation even if the model asks for it.
    reply = client.post(
        "/api/group-cart/chat", headers=guest, json={"message": "find vegetarian dishes"}
    ).json()
    assert reply["cart"]["items"][0]["quantity"] == 4
    client.delete("/api/group-cart/link", headers=host)
    assert client.post("/api/group-cart/chat", headers=guest, json=body).status_code == 404


def test_guest_gemini_calls_scoped_mcp_and_cannot_preview(client, monkeypatch):
    host, _ = create_user(client)
    token = client.post("/api/group-cart/link", headers=host).json()["token"]
    guest = {"X-Twiggy-Share": token}
    monkeypatch.setenv("GEMINI_API_KEY", "guest-test-key")
    seen = []

    def provider(request, **kwargs):
        payload = json.loads(request.data)
        assert token not in str(payload) and "25 Demo Road" not in str(payload)
        tools = payload["tools"][0]["functionDeclarations"]
        assert {tool["name"] for tool in tools} == {"search_dishes", "view_cart", "add_to_cart"}
        if len(payload["contents"]) == 1:
            parts = [
                {"functionCall": {"name": name, "args": {}}}
                for name in ("preview_order", "place_order", "search_dishes")
            ]
        else:
            results = [
                part["functionResponse"]["response"] for part in payload["contents"][-1]["parts"]
            ]
            assert "error" in results[0] and "error" in results[1]
            assert results[2]["dishes"]
            parts = [{"text": "These choices fit your budget."}]
        seen.append(parts)
        return BytesIO(
            json.dumps({"candidates": [{"content": {"role": "model", "parts": parts}}]}).encode()
        )

    monkeypatch.setattr(genie_intent, "urlopen", provider)
    response = client.post(
        "/api/group-cart/chat", headers=guest, json={"message": "vegetarian dishes under 400"}
    ).json()
    assert response["mode"] == "gemini" and len(seen) == 2
    assert response["dishes"] and all(d["price"] <= 400 for d in response["dishes"])
    assert [(step["tool"], step["transport"]) for step in response["trace"]] == [
        ("view_cart", "mcp"),
        ("search_dishes", "mcp"),
    ]
    for command in ("checkout", "yes", "show my orders", "yes again"):
        result = client.post("/api/group-cart/chat", headers=guest, json={"message": command})
        assert result.json()["model_call"] is None
    assert len(seen) == 2


def test_guest_chat_is_scoped_and_done_does_not_checkout(client):
    host, _ = create_user(client, default_budget=1000)
    token = client.post("/api/group-cart/link", headers=host).json()["token"]
    guest = {"X-Twiggy-Share": token}
    chat = "/api/group-cart/chat"
    ask = {"message": "Find vegetarian meals under 350"}
    assert client.post(chat, json=ask).status_code == 404
    result = client.post(chat, headers=guest, json=ask).json()
    assert result["dishes"] and all(
        d["price"] <= 350 and d["veg_type"] == "veg" and d["restaurant_name"]
        for d in result["dishes"]
    )
    for message in ("checkout", "show my orders", "yes"):
        reply = client.post(chat, headers=guest, json={"message": message}).json()
        assert not reply["cart"]["items"] and "orders" not in reply
    assert client.get("/api/group-cart/status", headers=guest).status_code == 401
    body = {"request_id": str(uuid4())}
    for _ in range(2):
        assert client.post("/api/group-cart/done", headers=guest, json=body).status_code == 204
    assert client.get("/api/group-cart/status", headers=host).json()["finished"] == 1
    client.delete("/api/group-cart/link", headers=host)
    assert client.post(chat, headers=guest, json=ask).status_code == 404
    assert client.post("/api/group-cart/done", headers=guest, json=body).status_code == 404


def test_ui_cart_shortcuts_use_mcp_without_model(client, monkeypatch):
    host, _ = create_user(client, default_budget=1000)
    monkeypatch.setenv("GEMINI_API_KEY", "fake-test-key")

    def unexpected(*args, **kwargs):
        raise AssertionError("Button actions should not wait for generation")

    monkeypatch.setattr(genie_intent, "request_gemini", unexpected)
    for command in ["add to cart D0001", "make D0001 2", "checkout", "remove D0001"]:
        response = client.post(
            "/api/chat",
            headers=host,
            json={
                "message": command,
                "provider_request_limit": 0,
            },
        ).json()
        assert all(step["transport"] == "mcp" for step in response["trace"])
        assert response["order"] is None
        if command == "checkout":
            assert response["preview"]["cart"]["items"][0]["quantity"] == 2
    assert not response["cart"]["items"]


def _events(response):
    frames = []
    for block in response.text.split("\n\n"):
        if block.startswith("event: "):
            label, data = block.split("\n", 1)
            frames.append((label[7:], json.loads(data[6:])))
    return frames


def test_stream_emits_gemini_deltas_and_mcp_events(client, monkeypatch):
    headers, _ = create_user(client)
    monkeypatch.setenv("GEMINI_API_KEY", "fake-streaming-regression-key")

    def model(request, **kwargs):
        assert ":streamGenerateContent?alt=sse" in request.full_url
        payload = json.loads(request.data)
        if len(payload["contents"]) == 1:
            parts = [
                {
                    "functionCall": {"name": "search_dishes", "args": {}},
                    "thoughtSignature": "opaque",
                }
            ]
        else:
            assert payload["contents"][1]["parts"][0]["thoughtSignature"] == "opaque"
            parts = [{"text": "Here are "}, {"text": "your picks."}]
        frames = [{"candidates": [{"content": {"parts": [part]}}]} for part in parts]
        frames.append({"candidates": [{"finishReason": "STOP"}]})
        return BytesIO(b"".join(b"data: " + json.dumps(f).encode() + b"\n\n" for f in frames))

    monkeypatch.setattr(genie_intent, "urlopen", model)
    reply = client.post(
        "/api/chat/stream", headers=headers, json={"message": "find vegetarian dishes"}
    )
    assert reply.status_code == 200
    events = _events(reply)
    assert events[0][0] == "ready" and events[-1][0] == "done"
    assert [data["delta"] for name, data in events if name == "text"] == [
        "Here are ",
        "your picks.",
    ]
    assert any(
        label == "tool" and data.get("transport") == "mcp" and data["tool"] == "search_dishes"
        for label, data in events
    )
    assert events[-1][1]["suggestions"]


def test_milder_swap_credits_original_line(client, monkeypatch):
    headers, _ = create_user(client, default_budget=343)
    assert set_quantity(client, headers, "D0462").status_code == 200
    monkeypatch.setenv("GEMINI_API_KEY", "fake-swap-key")

    def model(request, **kwargs):
        contents = json.loads(request.data)["contents"]
        if len(contents) == 1:
            part = {
                "functionCall": {
                    "name": "search_dishes",
                    "args": {
                        "restaurant_id": "R019",
                        "q": "paneer",
                        "max_spice_level": 3,
                    },
                }
            }
        elif len(contents) == 3:
            result = contents[-1]["parts"][0]["functionResponse"]["response"]
            assert "D0458" in {dish["id"] for dish in result["dishes"]}
            part = {
                "functionCall": {"name": "add_to_cart", "args": {"dish_id": "D0458", "quantity": 1}}
            }
        else:
            part = {"text": "Swapped your paneer."}
        return BytesIO(
            json.dumps({"candidates": [{"content": {"role": "model", "parts": [part]}}]}).encode()
        )

    monkeypatch.setattr(genie_intent, "urlopen", model)
    reply = client.post(
        "/api/chat", headers=headers, json={"message": "swap the paneer for something less spicy"}
    ).json()
    assert reply["mode"] == "gemini" and reply["cart"]["total"] == 286
    assert reply["cart"]["items"][0]["dish_id"] == "D0458" and reply["order"] is None


def test_usual_uses_repeat_orders_and_current_budget(client):
    headers, _ = create_user(client)
    for _ in range(2):
        assert set_quantity(client, headers).status_code == 200
        quote = preview(client, headers)
        assert place(client, headers, quote["confirmation_id"]).status_code == 201
    reply = client.post("/api/chat", headers=headers, json={"message": "Show my usual"}).json()
    assert reply["suggestions"][0]["id"] == "D0001"
    assert not reply["cart"]["items"] and reply["order"] is None
    cheaper = client.post(
        "/api/chat", headers=headers, json={"message": "Show my usual under 200"}
    ).json()
    assert not cheaper["suggestions"]


def test_guest_addition_is_idempotent_invalidates_preview_and_closes_at_checkout(client):
    host, _ = create_user(client, default_budget=1000)
    assert set_quantity(client, host).status_code == 200
    quote = preview(client, host)
    share = client.post("/api/group-cart/link", headers=host).json()["token"]
    guest = {"X-Twiggy-Share": share}
    view = client.get("/api/group-cart", headers=guest)
    assert view.status_code == 200 and set(view.json()) == {"city", "dishes", "cart"}
    allergy = client.post(
        "/api/group-cart/items",
        headers=guest,
        json={"dish_id": "D0010", "request_id": str(uuid4())},
    )
    assert allergy.status_code == 409
    body = {"dish_id": "D0001", "request_id": str(uuid4())}
    for _ in range(2):
        added = client.post("/api/group-cart/items", headers=guest, json=body)
        assert added.status_code == 200 and added.json()["items"][0]["quantity"] == 2
    assert (
        client.post(
            "/api/orders", headers=guest, json={"confirmation_id": quote["confirmation_id"]}
        ).status_code
        == 401
    )
    assert place(client, host, quote["confirmation_id"]).status_code == 409
    assert place(client, host, preview(client, host)["confirmation_id"]).status_code == 201
    assert client.get("/api/group-cart", headers=guest).status_code == 404


def test_tracking_pushes_transition_and_protects_order_ownership(client, monkeypatch):
    headers, _ = create_user(client)
    other, _ = create_user(client)
    assert set_quantity(client, headers).status_code == 200
    now = 1_800_000_000
    monkeypatch.setattr(checkout, "time", lambda: now)
    quote = preview(client, headers)
    order = place(client, headers, quote["confirmation_id"]).json()
    path = f"/api/orders/{order['order_id']}/events"
    assert client.get(path, headers=other).status_code == 404
    times = iter([now, now + 45])
    import app.tracking as tracking

    monkeypatch.setattr(tracking, "time", lambda: next(times))
    reply = client.get(path, headers=headers)
    assert [data["status"] for label, data in _events(reply) if label == "order"] == [
        "PLACED",
        "DELIVERED",
    ]


def test_contextual_recommendations_and_hinglish(client, monkeypatch):
    headers, _ = create_user(client)
    monkeypatch.setattr(meal_context, "current_weather", lambda *_: (34, 0))
    reply = client.post(
        "/api/chat", headers=headers, json={"message": "mausam ke hisaab se suggest karo"}
    ).json()
    assert "Open-Meteo" in reply["message"] and reply["order"] is None
    ist = timezone(timedelta(hours=5, minutes=30))
    assert (
        meal_context.recommendation("Bengaluru", "time", datetime(2026, 12, 27, 9, tzinfo=ist))[1]
        == "South Indian"
    )
    assert (
        meal_context.recommendation("Bengaluru", "time", datetime(2026, 12, 27, 20, tzinfo=ist))[1]
        == "North Indian"
    )
    intent = genie_intent.interpret_local(
        "300 rupaye ke andar shakahari bina moongphali dikhao", []
    )
    assert (intent.diet, intent.max_total, intent.allergens) == ("veg", 300, ["peanut"])
    assert genie_intent.interpret_local("isko do kar do", []).quantity == 2
