#!/usr/bin/env python3
"""Refresh the desk scoreboard's market state from GitHub, with no laptop involved.

Reads the two ledgers committed in this repo, fetches a live spot price from OKX (the only
venue that answers GitHub's runners — Binance returns 451 from US IPs), and writes state.json:

  price, 24h change, where price sits against each desk's settle levels, how old each call is,
  and whether a grade is now overdue because the horizon passed while nobody was awake.

The record (ledger rows) still only grows when a desk actually runs. This file makes the page
honest about that gap instead of letting it look current.
"""
import json
import pathlib
import re
import sys
import urllib.request
from datetime import datetime, timezone

HERE = pathlib.Path(__file__).resolve().parent.parent
LEDGERS = {"milo3": HERE / "desk_milo3.jsonl", "milo4": HERE / "desk_milo4.jsonl"}
UA = {"User-Agent": "Mozilla/5.0 (desk-scoreboard)"}


def get(url, timeout=15):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def spot():
    """OKX first (works from US runners), Coinbase second."""
    try:
        d = get("https://www.okx.com/api/v5/market/ticker?instId=BTC-USDT")["data"][0]
        return float(d["last"]), float(d["open24h"]), "OKX"
    except Exception as e:
        print(f"okx failed: {e}", file=sys.stderr)
    try:
        d = get("https://api.coinbase.com/v2/prices/BTC-USD/spot")["data"]
        return float(d["amount"]), None, "Coinbase"
    except Exception as e:
        print(f"coinbase failed: {e}", file=sys.stderr)
    return None, None, None


def rows(p):
    if not p.exists():
        return []
    out = []
    for line in p.read_text().splitlines():
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return out


def levels_from(obj):
    """Settle levels differ by desk: milo4 has explicit fields, milo3 only prose."""
    up = obj.get("settle_level_up")
    down = obj.get("settle_level_down") or obj.get("settle_level")
    if up is None and down is None:
        text = (obj.get("desk") or {}).get("settles") or ""
        text = re.sub(r"\d{4}-\d{2}-\d{2}T[0-9:]+Z?", " ", text)
        nums = [float(n.replace(",", "")) for n in re.findall(r"\d[\d,]{4,}(?:\.\d+)?", text)]
        nums = [n for n in nums if 10000 <= n <= 10 ** 7]
        if len(nums) >= 2:
            up, down = nums[0], nums[1]
    return up, down


def desk_state(d, price):
    rs = rows(LEDGERS[d])
    if not rs:
        return None
    last = rs[-1]
    utc = last.get("utc") or last.get("ts") or last.get("snapshot")
    up, down = levels_from(last)
    grade = last.get("grade") or {}
    scored = grade.get("hit_24h") not in (None, "")
    age_h = None
    if utc:
        try:
            age_h = round((datetime.now(timezone.utc) - datetime.fromisoformat(
                utc.replace("Z", "+00:00"))).total_seconds() / 3600, 1)
        except Exception:
            age_h = None
    out = {
        "utc": utc, "spot": last.get("spot"), "age_hours": age_h,
        "up": up, "down": down, "graded": scored,
        "grade_overdue": bool(not scored and age_h is not None and age_h >= 26),
        "side": None, "to_up_pct": None, "to_down_pct": None,
    }
    if price:
        if up and price > up:
            out["side"] = "above"
        elif down and price < down:
            out["side"] = "below"
        elif up and down:
            out["side"] = "inside"
        if up:
            out["to_up_pct"] = round((up / price - 1) * 100, 2)
        if down:
            out["to_down_pct"] = round((down / price - 1) * 100, 2)
    return out


def main():
    price, open24h, src = spot()
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    state = {
        "asof": now,
        "price": price,
        "source": src,
        "change_24h_pct": round((price / open24h - 1) * 100, 2) if price and open24h else None,
        "desks": {d: desk_state(d, price) for d in LEDGERS},
    }
    out = HERE / "state.json"
    body = json.dumps(state, indent=1, sort_keys=True)
    if out.exists() and out.read_text() == body:
        print("state unchanged")
        return
    out.write_text(body)
    print(f"state written · price {price} ({src}) · " +
          " · ".join(f"{k} {v['side'] if v else 'n/a'}" for k, v in state["desks"].items()))


if __name__ == "__main__":
    main()
