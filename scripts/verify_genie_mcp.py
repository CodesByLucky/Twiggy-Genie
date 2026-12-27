"""Verify real Gemini function calls, MCP traces, approval stages and revocation."""

import argparse
import json
from pathlib import Path

import httpx

from scripts.smoke_live import base_address


def verify(base_url, quantities=(1, 7), require_llm=False):
    report = {"base_url": base_url, "flows": []}
    with httpx.Client(
        base_url=base_url, timeout=60, limits=httpx.Limits(max_keepalive_connections=0)
    ) as client:
        for quantity in quantities:
            response = client.post(
                "/api/eval/token",
                json={
                    "diet": "vegetarian",
                    "allergens": ["peanut"],
                    "city": "Bengaluru",
                    "budget": 3000,
                },
            )
            response.raise_for_status()
            client.headers["Authorization"] = f"Bearer {response.json()['token']}"
            flow = {"quantity": quantity, "turns": []}
            conversation = None

            def say(message, fresh=False):
                nonlocal conversation
                body = {"message": message}
                if conversation and not fresh:
                    body["conversation_id"] = conversation
                response = client.post("/api/chat", json=body)
                response.raise_for_status()
                reply = response.json()
                conversation = reply["conversation_id"]
                assert reply["trace"] and all(t["transport"] == "mcp" for t in reply["trace"]), (
                    reply
                )
                flow["turns"].append(
                    {
                        "message": message,
                        "mode": reply["mode"],
                        "trace": reply["trace"],
                        "model_call": reply["model_call"],
                    }
                )
                print(
                    f"PASS {quantity=} {message}: {[t['tool'] for t in reply['trace']]}", flush=True
                )
                return reply

            try:
                found = say("Find vegetarian food under 3000")
                assert found["suggestions"], {
                    "message": found["message"],
                    "model_call": found["model_call"],
                }
                added = say("add D0001")
                assert added["cart"]["total"] == 343 and not added["order"]
                if quantity > 1:
                    edited = say(f"make it {quantity}")
                    assert edited["cart"]["total"] == 343 * quantity
                preview = say("checkout")
                assert preview["preview"] and not preview["order"]
                assert preview["preview"]["requires_reconfirmation"] == (quantity > 1)
                assert "confirmation_id" not in preview["preview"]
                approved = say("yes")
                if quantity > 1:
                    assert (
                        not approved["order"]
                        and approved["preview"]["approval_stage"] == "reconfirm"
                    )
                    repeated = say("yes")
                    assert not repeated["order"]
                    approved = say("yes again")
                assert approved["order"]["cart"]["total"] == 343 * quantity
                order_id = approved["order"]["order_id"]
                assert say("track my order")["order"]["order_id"] == order_id
                assert say("my previous orders", fresh=True)["orders"][0]["order_id"] == order_id
                assert say("what was the amount", fresh=True)["order"]["order_id"] == order_id
                assert say("eta", fresh=True)["order"]["order_id"] == order_id
                flow["gemini_used_turns"] = sum(
                    bool(
                        t["model_call"]
                        and t["model_call"]["outcome"] == "used"
                        and t["model_call"]["function_calls"] > 0
                    )
                    for t in flow["turns"]
                )
                if require_llm:
                    assert flow["gemini_used_turns"] > 0, (
                        "Provider unavailable; MCP fallback completed the flow"
                    )
                flow["passed"] = True
            finally:
                client.post("/api/auth/logout").raise_for_status()
            assert client.post("/mcp", json={}).status_code == 401
            assert client.post("/api/chat", json={"message": "cart"}).status_code == 401
            flow["revoked_session_rejected"] = True
            report["flows"].append(flow)
    report["passed"] = True
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base_url", type=base_address)
    parser.add_argument("--json-out", type=Path, required=True)
    parser.add_argument("--quantity", type=int, choices=(1, 7), action="append")
    parser.add_argument("--require-llm", action="store_true")
    args = parser.parse_args()
    report = verify(args.base_url, args.quantity or (1, 7), args.require_llm)
    args.json_out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(
        "PASS all live MCP flow checks; Gemini used turns: "
        + str(sum(f["gemini_used_turns"] for f in report["flows"])),
        flush=True,
    )
