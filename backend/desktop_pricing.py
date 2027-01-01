"""Standard short-context estimates for metered desktop Codex runs, in USD."""

import json


ASTRA = "gpt-6.2-astra"
# USD per million uncached input, cache read and output tokens.
# https://developers.openai.com/api/docs/models/gpt-6.2-astra
ASTRA_RATES = (8.00, 0.40, 40.00)
REFERENCE = "gpt-5.2-codex"
REFERENCE_RATES = (1.75, 0.175, 14.00)


def token_usd(inputs, cached, outputs, rates):
    if any(type(v) is not int or v < 0 for v in (inputs, cached, outputs)) or cached > inputs:
        return None
    return ((inputs - cached) * rates[0] + cached * rates[1] + outputs * rates[2]) / 1_000_000


def meter_estimate(usage, rates):
    if not usage.get("calls") or usage.get("observed") != usage["calls"]:
        return None
    return token_usd(usage.get("prompt_tokens"), usage.get("cached_tokens"), usage.get("completion_tokens"), rates)


def astra_usage(usage):
    return {**usage, "estimated_usd": meter_estimate(usage, ASTRA_RATES), "price_model": ASTRA}


def refresh_astra_estimates(conn):
    rows = conn.execute("""SELECT id,usage_json FROM lab_attempts WHERE provider=? AND model=?
                           AND usage_json IS NOT NULL""", ("Desktop Codex", f"Desktop Codex · {ASTRA} (est.)"))
    for row in rows.fetchall():
        usage = json.loads(row["usage_json"])
        if usage is not None:
            current = astra_usage(usage)
            if current != usage:
                conn.execute("UPDATE lab_attempts SET usage_json=? WHERE id=?",
                             (json.dumps(current), row["id"]))
