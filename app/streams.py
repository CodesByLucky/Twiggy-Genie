import json

SSE_HEADERS = {"Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no"}


def event(kind, data):
    return f"event: {kind}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def read_gemini(response, emit):
    """Collect one model turn while forwarding public text deltas."""
    emit("reset_text", {})
    parts = []
    metadata = {}
    finished = False
    had_call = False
    for line in response:
        if not line.startswith(b"data:"):
            continue
        raw = line.removeprefix(b"data:").strip()
        if not raw or raw == b"[DONE]":
            continue
        frame = json.loads(raw)
        for key in ("modelVersion", "usageMetadata"):
            if key in frame:
                metadata[key] = frame[key]
        candidates = frame.get("candidates", [])
        if not candidates:
            continue
        candidate = candidates[0]
        finished |= bool(candidate.get("finishReason"))
        for part in candidate.get("content", {}).get("parts", []):
            parts.append(part)
            had_call |= "functionCall" in part
            if part.get("text") and not part.get("thought") and not had_call:
                emit("text", {"delta": part["text"]})
    if not finished:
        raise OSError("Incomplete Gemini stream")
    return metadata | {"candidates": [{"content": {"role": "model", "parts": parts}}]}
