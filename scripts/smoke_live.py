"""Smoke test a running Twiggy deployment with a disposable account and Inspector."""

import argparse
import json
import shutil
import subprocess
from pathlib import Path
from secrets import token_urlsafe
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx

INSPECTOR = "@modelcontextprotocol/inspector@2.21.0"
CORE_TOOLS = {
    "list_orders",
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
}


class SmokeFailure(Exception):
    pass


def require(condition: object, message: str) -> None:
    if not condition:
        raise SmokeFailure(message)


def request(client: httpx.Client, method: str, path: str, status: int = 200, **kwargs):
    response = client.request(method, path, **kwargs)
    require(
        response.status_code == status, f"{method} {path} returned HTTP {response.status_code}."
    )
    return response


def inspector_call(npx: str, config: Path, method: str, name: str = "", **arguments) -> dict:
    command = [
        npx,
        "--yes",
        INSPECTOR,
        "--cli",
        "--config",
        str(config),
        "--server",
        "twiggy",
        "--method",
        method,
        "--format",
        "json",
    ]
    if name:
        command.extend(("--tool-name", name))
    for key, value in arguments.items():
        command.extend(("--tool-arg", f"{key}={value}"))
    result = subprocess.run(command, capture_output=True, text=True, timeout=90, check=False)
    action = name or method
    require(result.returncode == 0, f"MCP Inspector {action} exited with code {result.returncode}.")
    try:
        payload = json.loads(result.stdout)
        data = payload.get("result", payload)
    except (ValueError, AttributeError):
        raise SmokeFailure(f"MCP Inspector {action} returned unreadable output.") from None
    require(isinstance(data, dict), f"MCP Inspector {action} returned an unexpected response.")
    if name:
        require(not data.get("isError"), f"MCP tool {name} reported an error.")
        data = data.get("structuredContent")
        require(isinstance(data, dict), f"MCP tool {name} did not return structured content.")
    return data


def genie_checkout(client: httpx.Client) -> None:
    conversation_id = None

    def say(message: str) -> dict:
        nonlocal conversation_id
        payload = {"message": message}
        if conversation_id:
            payload["conversation_id"] = conversation_id
        reply = request(client, "POST", "/api/chat", json=payload).json()
        conversation_id = reply["conversation_id"]
        return reply

    added = say("add D0001")
    require(added["cart"]["total"] == 343 and not added["order"], "Genie failed to add D0001.")
    updated = say("make it two")
    require(
        updated["cart"]["total"] == 686 and not updated["order"], "Genie failed to edit quantity."
    )
    preview = say("checkout")
    require(
        preview["preview"] and not preview["order"] and "confirmation_id" not in preview["preview"],
        "Genie failed to show a safe order preview.",
    )
    completed = say("yes")
    require(completed["order"] and not completed["cart"]["items"], "Genie checkout failed.")
    require(completed["mode"] in {"local", "gemini"}, "Genie reported an unexpected mode.")
    history = request(client, "POST", "/api/chat", json={"message": "my previous orders"}).json()
    require(
        history["orders"] and history["orders"][0]["order_id"] == completed["order"]["order_id"],
        "Fresh conversation failed to find the account's order history.",
    )
    for phrase in ("what was the amount", "eta"):
        answer = request(client, "POST", "/api/chat", json={"message": phrase}).json()
        require(
            answer["order"]["order_id"] == completed["order"]["order_id"], "Order lookup failed."
        )
    light = request(client, "POST", "/api/chat", json={"message": "something light weight"}).json()
    require(light["suggestions"] and not light["order"], "Light-meal discovery failed.")
    print(f"PASS Genie preview, quantity edit and checkout ({completed['mode']})", flush=True)
    print(
        "PASS fresh-conversation history, order amount, ETA and light-meal suggestions", flush=True
    )


def mcp_checkout(npx: str, base_url: str, token: str) -> None:
    with TemporaryDirectory(prefix="twiggy-inspector-") as directory:
        config = Path(directory) / "mcp.json"
        config.write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "twiggy": {
                            "type": "http",
                            "url": f"{base_url}/mcp",
                            "headers": {"Authorization": f"Bearer {token}"},
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        tools = inspector_call(npx, config, "tools/list")["tools"]
        require(CORE_TOOLS <= {tool["name"] for tool in tools}, "MCP core tools are missing.")
        require(
            all(tool.get("inputSchema") and tool.get("outputSchema") for tool in tools),
            "MCP tool schemas are incomplete.",
        )
        menu = inspector_call(npx, config, "tools/call", "get_menu", restaurant_id="R001")
        require(
            menu["dishes"][0]["id"] == "D0001" and "description" not in menu["restaurant"],
            "MCP returned an unexpected menu.",
        )
        cart = inspector_call(npx, config, "tools/call", "add_to_cart", dish_id="D0001", quantity=1)
        candidates = inspector_call(
            npx, config, "tools/call", "search_dishes", max_price=357, limit=100
        )["dishes"]
        second = next(dish for dish in candidates if dish["restaurant_id"] != "R001")
        cart = inspector_call(
            npx, config, "tools/call", "add_to_cart", dish_id=second["id"], quantity=1
        )
        require(len(cart["items"]) == 2 and cart["restaurant_id"] is None, "Mixed cart failed.")
        preview = inspector_call(npx, config, "tools/call", "preview_order")
        require(
            preview["cart"]["total"] == 343 + second["price"], "MCP preview total is incorrect."
        )
        require(len(preview["deliveries"]) == 2, "Per-restaurant delivery estimates missing.")
        require(
            preview["eta_minutes"] == max(d["eta_minutes"] for d in preview["deliveries"]),
            "Combined delivery estimate is incorrect.",
        )
        order = inspector_call(
            npx,
            config,
            "tools/call",
            "place_order",
            confirmation_id=UUID(preview["confirmation_id"]),
        )
        tracked = inspector_call(
            npx, config, "tools/call", "track_order", order_id=UUID(order["order_id"])
        )
        require(tracked["order_id"] == order["order_id"], "MCP failed to track the placed order.")
        require(tracked["deliveries"] == preview["deliveries"], "Delivery snapshot changed.")
    print("PASS MCP Inspector tool schemas, menu, preview, checkout and tracking", flush=True)


def smoke(npx: str, base_url: str) -> None:
    with httpx.Client(base_url=base_url, timeout=35) as client:
        require(request(client, "GET", "/health").json().get("status") == "ok", "Health failed.")
        require("Twiggy" in request(client, "GET", "/").text, "The web application is unavailable.")
        request(client, "POST", "/mcp", status=401, json={})
        print("PASS health, web application and anonymous MCP rejection", flush=True)

        signup = request(
            client,
            "POST",
            "/api/auth/signup",
            status=201,
            json={"email": f"smoke-{uuid4().hex}@example.com", "password": token_urlsafe(24)},
        )
        token = signup.json()["access_token"]
        client.headers["Authorization"] = f"Bearer {token}"
        try:
            request(
                client,
                "PUT",
                "/api/profile",
                json={
                    "city": "Bengaluru",
                    "address": "Test delivery address, Bengaluru",
                    "lat": 13.04221,
                    "lng": 77.61355,
                    "diet": "veg",
                    "allergens": ["peanut"],
                    "default_budget": 700,
                },
            )
            genie_checkout(client)
            mcp_checkout(npx, base_url, token)
        finally:
            request(client, "POST", "/api/auth/logout", status=204)
        request(client, "POST", "/mcp", status=401, json={})
    print("PASS MCP token revocation", flush=True)


def base_address(value: str) -> str:
    try:
        parsed = urlsplit(value)
        _ = parsed.port
    except ValueError:
        raise argparse.ArgumentTypeError("Provide a valid service origin.") from None
    valid_scheme = parsed.scheme == "https" or (
        parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    )
    if (
        not valid_scheme
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        raise argparse.ArgumentTypeError("Provide the HTTPS service origin or a local HTTP origin.")
    return value.rstrip("/")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base_url", type=base_address, help="Public service origin, without a path")
    args = parser.parse_args()
    npx = shutil.which("npx")
    if not npx:
        parser.exit(1, "FAIL Node.js with npx is required to run MCP Inspector.\n")
    try:
        smoke(npx, args.base_url)
    except SmokeFailure as error:
        parser.exit(1, f"FAIL {error}\n")
    except (httpx.HTTPError, subprocess.TimeoutExpired, OSError, ValueError, KeyError, TypeError):
        parser.exit(1, "FAIL A request, Inspector run or response check could not complete.\n")


if __name__ == "__main__":
    main()
