"""Pricing: load backend/ccc/data/pricing.json and compute cost estimates (USD)."""
from __future__ import annotations
import json, re
from pathlib import Path

_DATED = re.compile(r"-\d{8}$")


def normalize_model(model: str | None) -> str:
    return _DATED.sub("", model or "unknown")


def family_of(model: str | None) -> str:
    m = (model or "").lower()
    for f in ("opus", "sonnet", "haiku", "fable", "mythos"):
        if f in m: return f
    return "other"


class Pricing:
    def __init__(self, data: dict):
        self.data = data
        self.version = data.get("version", "unknown")
        self.models = data.get("models", {})
        self.web_search = float(data.get("web_search_per_request", 0.01))
        self.us_mult = float(data.get("us_geo_multiplier", 1.1))

    @classmethod
    def load(cls, path) -> "Pricing":
        return cls(json.loads(Path(path).read_text()))

    def entry(self, model: str | None):
        return self.models.get(normalize_model(model))

    def display_name(self, model: str | None) -> str:
        e = self.entry(model)
        return (e or {}).get("display_name") or (model or "unknown")

    def cost_for(self, u: dict, model: str | None, ts=None) -> float | None:
        """u keys: input, output, cache_read, cache_write_5m, cache_write_1h, cache_write_other,
        web_search, speed, inference_geo. Returns None for unpriced models."""
        e = self.entry(model)
        if e is None: return None
        inp, out = u.get("input", 0) or 0, u.get("output", 0) or 0
        cr = u.get("cache_read", 0) or 0
        w5 = (u.get("cache_write_5m", 0) or 0) + (u.get("cache_write_other", 0) or 0)  # other priced as 5m
        w1 = u.get("cache_write_1h", 0) or 0
        r = e
        fast = u.get("speed") == "fast" and "fast" in e
        lc = e.get("long_context")
        if fast:
            ip, op = e["fast"]["input"], e["fast"]["output"]
            r = {"input": ip, "output": op, "cache_write_5m": ip * 1.25, "cache_write_1h": ip * 2.0,
                 "cache_read": ip * (e["cache_read"] / e["input"])}
        elif lc and (inp + cr + w5 + w1) > lc["threshold_tokens"]:
            r = lc
        cost = (inp * r["input"] + out * r["output"] + cr * r["cache_read"]
                + w5 * r["cache_write_5m"] + w1 * r["cache_write_1h"]) / 1e6
        if u.get("inference_geo") == "us":
            cost *= self.us_mult
        cost += (u.get("web_search", 0) or 0) * self.web_search
        return cost

    def input_price(self, model: str | None) -> float | None:
        e = self.entry(model)
        return None if e is None else e["input"]
