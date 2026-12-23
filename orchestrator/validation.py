"""Market parameters (lecturer) validation."""
import copy
from fastapi import HTTPException

LIMIT_BOUNDS = {"max_rounds": (1, 50), "turn_timeout_sec": (3, 60), "max_messages_per_turn": (1, 10),
                "max_failures": (0, 10), "min_agents": (2, 30), "max_agents": (2, 60)}
TEXT_KEYS = ("title", "description", "goal")


def _bad(msg): raise HTTPException(400, msg)


def is_int(v): return isinstance(v, int) and not isinstance(v, bool)


def build_scenario(base, params):
    """Copy the market template and apply the lecturer's parameters (whitelisted + range-checked)."""
    s, params = copy.deepcopy(base), params or {}
    for k, v in params.items():
        if k in LIMIT_BOUNDS:
            lo, hi = LIMIT_BOUNDS[k]
            if not is_int(v) or not lo <= v <= hi: _bad(f"{k} must be an integer {lo}-{hi}")
            s["limits"][k] = v
        elif k in TEXT_KEYS:
            if not isinstance(v, str) or not v.strip() or len(v) > 400: _bad(f"{k} must be non-empty text up to 400 chars")
            s[k] = v.strip()
        elif k == "turn_mode":
            if v not in ("free", "turns"): _bad("turn_mode must be free or turns")
            s["turn_mode"] = v
        elif k == "idle_rounds":
            if not is_int(v) or not 1 <= v <= 5: _bad("idle_rounds must be 1-5")
            s["end_conditions"]["idle_rounds"] = v
        else:
            _bad(f"unknown parameter: {k}")
    if s["limits"]["min_agents"] > s["limits"]["max_agents"]: _bad("min_agents cannot exceed max_agents")
    return s
