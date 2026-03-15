"""
NEXUS HIRE — Thinking Event Bus

Agents call think() to emit a reasoning step.
The FastAPI server reads from the queue and streams via SSE.
Supports: thought, action, tool_call, tool_result, decision, retry, error, done
"""

import queue
import time
from datetime import datetime

# Global queue — shared between agents and the SSE endpoint
_q: queue.Queue = queue.Queue()

# Current session ID (set by orchestrator)
_session_id: str = ""

ICONS = {
    "thought":     "💭",
    "action":      "⚙️ ",
    "tool_call":   "🔧",
    "tool_result": "📦",
    "decision":    "⚖️ ",
    "retry":       "↻ ",
    "error":       "✗ ",
    "shield":      "🛡",
    "done":        "✅",
    "boot":        "⬡ ",
    "a2a":         "→ ",
}


def set_session(sid: str):
    global _session_id
    _session_id = sid


def think(agent: str, kind: str, message: str, detail: str = ""):
    """
    Emit a thinking step from an agent.

    agent:   'orchestrator' | 'researcher' | 'screener' | 'mcp'
    kind:    one of the ICONS keys above
    message: short headline
    detail:  optional extra info shown below headline
    """
    event = {
        "ts":      datetime.now().strftime("%H:%M:%S"),
        "agent":   agent,
        "kind":    kind,
        "icon":    ICONS.get(kind, "·"),
        "message": message,
        "detail":  detail,
        "session": _session_id,
    }
    _q.put(event)


def get_events(timeout: float = 0.1):
    """Drain all available events from the queue."""
    events = []
    while True:
        try:
            events.append(_q.get_nowait())
        except queue.Empty:
            break
    return events


def clear():
    """Clear the queue for a new session."""
    while not _q.empty():
        try:
            _q.get_nowait()
        except queue.Empty:
            break
