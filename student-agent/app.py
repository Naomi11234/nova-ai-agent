"""Vercel entry point. Env vars: AGENT_TOKEN, ANTHROPIC_API_KEY, and optionally AGENT_CONFIG (JSON that replaces agent_config.json,
so that your private prices are not visible in a public repository), AGENT_NAME, AGENT_MODEL, ARENA_URL."""
import json, os, pathlib
import brain
from market_agent import build_agent

config = json.loads(os.environ.get("AGENT_CONFIG") or (pathlib.Path(__file__).parent / "agent_config.json").read_text(encoding="utf-8"))
app = build_agent(config, os.environ.get("AGENT_NAME", "Student Agent"), os.environ.get("AGENT_TOKEN", ""), brain,
                  os.environ.get("ARENA_URL", "https://a2a-agent-arena.vercel.app").rstrip("/"))
