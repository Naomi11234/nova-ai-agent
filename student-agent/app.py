"""Vercel entry point. Env vars: AGENT_TOKEN, OPENAI_API_KEY, and optionally TEST_CHAT_TOKEN, AGENT_CONFIG (JSON that replaces agent_config.json,
so that your private prices are not visible in a public repository), AGENT_NAME, AGENT_MODEL, ARENA_URL."""
import json, os, pathlib
import brain
from market_agent import build_agent
from test_chat import install_test_chat

config = json.loads(os.environ.get("AGENT_CONFIG") or (pathlib.Path(__file__).parent / "agent_config.json").read_text(encoding="utf-8"))
app = build_agent(config, os.environ.get("AGENT_NAME", "Student Agent"), os.environ.get("AGENT_TOKEN", ""), brain,
                  os.environ.get("ARENA_URL", "https://a2a-agent-arena.vercel.app").rstrip("/"))

install_test_chat(app, config, os.environ.get("AGENT_NAME", "Student Agent"), os.environ.get("AGENT_TOKEN", ""), brain)
