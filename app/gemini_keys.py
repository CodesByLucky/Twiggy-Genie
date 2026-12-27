"""Server-side credentials and per-worker cooldowns for independent projects."""

import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta, timezone
from email.utils import parsedate_to_datetime
from hashlib import sha256
from threading import Lock
from time import monotonic
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


@dataclass(frozen=True)
class Credential:
    slot: str
    secret: str = field(repr=False)

    @property
    def fingerprint(self):
        return sha256(self.secret.encode()).hexdigest()


_lock = Lock()
_cooldowns: dict[str, float] = {}


def configured_keys() -> list[Credential]:
    credentials, seen = [], set()
    for slot in ("GEMINI_API_KEY", "GEMINI_API_KEY_2", "GEMINI_API_KEY_3"):
        secret = os.getenv(slot, "").strip()
        if secret and secret not in seen:
            credentials.append(Credential(slot, secret))
            seen.add(secret)
    return credentials


def available_keys() -> tuple[list[Credential], int]:
    now = monotonic()
    credentials = configured_keys()
    with _lock:
        ready = [key for key in credentials if _cooldowns.get(key.fingerprint, 0) <= now]
        waits = [
            _cooldowns[key.fingerprint] - now
            for key in credentials
            if _cooldowns.get(key.fingerprint, 0) > now
        ]
    return ready, max(1, int(min(waits)) + 1) if waits else 0


def cool_down(credential: Credential, seconds: int) -> None:
    with _lock:
        fingerprint = credential.fingerprint
        _cooldowns[fingerprint] = max(_cooldowns.get(fingerprint, 0), monotonic() + seconds)


def seconds_until_daily_reset(now=None) -> int:
    now = now or datetime.now(timezone.utc)
    try:
        pacific = ZoneInfo("America/Los_Angeles")
    except ZoneInfoNotFoundError:
        return 86_400
    date = now.astimezone(pacific).date() + timedelta(days=1)
    reset = datetime.combine(date, time.min, pacific).astimezone(timezone.utc)
    return max(1, int((reset - now).total_seconds()) + 1)


def retry_delay(error) -> int:
    """Read retry hints without exposing provider messages or credential data."""
    delays = [60.0]
    value = (error.headers or {}).get("Retry-After")
    if value:
        try:
            delays.append(float(value))
        except ValueError:
            try:
                when = parsedate_to_datetime(value)
                if when.tzinfo is None:
                    when = when.replace(tzinfo=timezone.utc)
                delays.append((when - datetime.now(timezone.utc)).total_seconds())
            except (TypeError, ValueError, OverflowError):
                pass
    try:
        body = json.loads(error.read(65_536))
        details = body.get("error", {}).get("details", [])
        for detail in details:
            if str(detail.get("@type", "")).endswith("google.rpc.RetryInfo"):
                match = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)s", str(detail.get("retryDelay", "")))
                if match:
                    delays.append(float(match[1]))
        # Daily quota hints apply to the project; do not keep probing it every minute.
        quota = re.sub(r"[^a-z]", "", json.dumps(body).casefold())
        if "perday" in quota or "dailyquota" in quota:
            delays.append(float(seconds_until_daily_reset()))
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return max(60, min(90_000, int(max(delays)) + 1))
