"""
NEXUS HIRE — Orchestrator
Boots swarm, wires think() events, handles retry/recovery, aggregates traces.
"""

import json
import os
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))
TRACES_DIR = ROOT / "traces"
TRACES_DIR.mkdir(exist_ok=True)

MAX_AGENT_RETRIES = 3

BANNER = """
╔══════════════════════════════════════════════════════════════╗
║                                                              ║
║   ███╗   ██╗███████╗██╗  ██╗██╗   ██╗███████╗              ║
║   ████╗  ██║██╔════╝╚██╗██╔╝██║   ██║██╔════╝              ║
║   ██╔██╗ ██║█████╗   ╚███╔╝ ██║   ██║███████╗              ║
║   ██║╚██╗██║██╔══╝   ██╔██╗ ██║   ██║╚════██║              ║
║   ██║ ╚████║███████╗██╔╝ ██╗╚██████╔╝███████║              ║
║   ╚═╝  ╚═══╝╚══════╝╚═╝  ╚═╝ ╚═════╝ ╚══════╝              ║
║                                                              ║
║         H I R E  v2  —  Researcher × Screener               ║
║         Agentic Hiring Swarm · Track C Operations Hub       ║
╚══════════════════════════════════════════════════════════════╝
"""


class Orchestrator:
    def __init__(self):
        self.session_id = f"NX2-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
        self.session_trace: list[dict] = []
        self.start_time = datetime.now()

    def _log(self, agent, event, detail="", status="ok"):
        entry = {"session_id": self.session_id, "timestamp": datetime.now().isoformat(),
                 "agent": agent, "event": event, "detail": detail, "status": status}
        self.session_trace.append(entry)
        icons = {"ok": "✓", "retry": "↻", "error": "✗", "info": "·", "dispatch": "→"}
        ts = datetime.now().strftime("%H:%M:%S")
        print(f"  [{ts}] [{agent:<12}] {icons.get(status,'·')}  {event}" + (f" — {detail}" if detail else ""))

    def _save_session_trace(self, final_report):
        from agents.thinking import think
        trace_path = TRACES_DIR / f"session_{self.session_id}.json"
        data = {
            "session_id": self.session_id,
            "started_at": self.start_time.isoformat(),
            "completed_at": datetime.now().isoformat(),
            "duration_seconds": round((datetime.now() - self.start_time).total_seconds(), 2),
            "orchestrator_trace": self.session_trace,
            "final_report": final_report,
        }
        trace_path.write_text(json.dumps(data, indent=2))
        think("orchestrator", "done", f"Session trace saved", f"traces/{trace_path.name}")
        print(f"\n  [TRACE]  traces/{trace_path.name}")
        return trace_path

    def _run_with_retry(self, agent_name, agent_fn, *args):
        from agents.thinking import think
        last_error = None
        for attempt in range(1, MAX_AGENT_RETRIES + 1):
            try:
                think("orchestrator", "a2a",
                      f"Dispatching {agent_name} (attempt {attempt}/{MAX_AGENT_RETRIES})")
                self._log("ORCH", f"Dispatching {agent_name}", f"attempt {attempt}/{MAX_AGENT_RETRIES}", status="dispatch")
                result = agent_fn(*args)
                self._log("ORCH", f"{agent_name} complete", status="ok")
                return result
            except Exception as e:
                last_error = e
                tb = traceback.format_exc()
                think("orchestrator", "retry",
                      f"{agent_name} failed (attempt {attempt}/{MAX_AGENT_RETRIES})",
                      str(e)[:100])
                self._log("ORCH", f"{agent_name} failed attempt {attempt}", str(e)[:120], status="retry")
                if attempt < MAX_AGENT_RETRIES:
                    wait = attempt * 2
                    think("orchestrator", "retry", f"Waiting {wait}s before retry...")
                    time.sleep(wait)
                else:
                    think("orchestrator", "error",
                          f"{agent_name} exhausted all {MAX_AGENT_RETRIES} retries",
                          str(last_error)[:100])
                    fail_path = TRACES_DIR / f"{agent_name.lower()}_FAILED_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
                    fail_path.write_text(tb)
                    raise RuntimeError(f"{agent_name} failed after {MAX_AGENT_RETRIES} attempts: {last_error}")

    def _print_final(self, screen_result):
        from agents.thinking import think
        d = screen_result.decision
        s = screen_result.scores
        icons = {"STRONG HIRE": "🟢", "HIRE": "✅", "HOLD": "🟡", "NO HIRE": "🔴", "BLOCKED": "🚨"}
        icon = icons.get(d.get("decision", ""), "·")
        think("orchestrator", "done",
              f"Pipeline complete — {d.get('decision')} ({d.get('weighted_score')}/100)",
              f"Duration: {round((datetime.now()-self.start_time).total_seconds(),1)}s")
        print("\n  ╔═══════════════════════════════════════════════════════════╗")
        print("  ║                NEXUS HIRE v2 — FINAL REPORT              ║")
        print(f"  ║  Session:  {self.session_id:<49}║")
        print("  ╠═══════════════════════════════════════════════════════════╣")
        print(f"  ║  Candidate:   {screen_result.candidate_name:<46}║")
        print("  ╠═══════════════════════════════════════════════════════════╣")
        print(f"  ║  {icon} DECISION:  {d.get('decision','?'):<49}║")
        print(f"  ║  Score:       {d.get('weighted_score',0)}/100{' '*43}║")
        print("  ╠═══════════════════════════════════════════════════════════╣")
        print(f"  ║  Technical:   {s.get('technical','?')}/100{' '*39}║")
        print(f"  ║  Leadership:  {s.get('leadership','?')}/100{' '*39}║")
        print(f"  ║  Culture:     {s.get('culture','?')}/100{' '*39}║")
        print(f"  ║  Communicat:  {s.get('communication','?')}/100{' '*39}║")
        print("  ╚═══════════════════════════════════════════════════════════╝\n")

    def run(self):
        from agents import thinking
        thinking.set_session(self.session_id)
        thinking.clear()

        print(BANNER)
        print(f"  Session ID:  {self.session_id}")
        print(f"  API key:     {'SET ✓' if os.getenv('GEMINI_API_KEY') else 'NOT SET — demo mode'}\n")

        from agents.thinking import think
        think("orchestrator", "boot", f"NEXUS HIRE v2 swarm booting", f"Session: {self.session_id}")
        think("orchestrator", "boot", "Registered agents: Researcher, Screener", "A2A protocol active")

        self._log("ORCH", "Swarm boot complete", self.session_id)

        from agents.researcher import ResearcherAgent
        research_result = self._run_with_retry("Researcher", lambda: ResearcherAgent().run())

        from agents.screener import ScreenerAgent
        think("orchestrator", "a2a",
              "Passing ResearchResult → Screener via A2A",
              f"Candidate: {research_result.candidate_name}")
        screen_result = self._run_with_retry("Screener", lambda r: ScreenerAgent().run(r), research_result)

        self._log("ORCH", "Aggregating results", status="ok")
        final_report = {
            "session_id": self.session_id,
            "candidate": screen_result.candidate_name,
            "decision": screen_result.decision,
            "scores": screen_result.scores,
            "shield_report": screen_result.shield_report,
            "next_steps": screen_result.next_steps,
            "researcher_analysis": research_result.gemini_analysis,
            "skill_match": research_result.skill_match,
            "agents_ran": ["researcher", "screener"],
            "researcher_trace": research_result.trace,
            "screener_trace": screen_result.trace,
        }

        (ROOT / "data").mkdir(exist_ok=True)
        (ROOT / "data" / "report.json").write_text(json.dumps(final_report, indent=2))
        self._save_session_trace(final_report)
        self._print_final(screen_result)

        duration = round((datetime.now() - self.start_time).total_seconds(), 1)
        print(f"  Pipeline complete in {duration}s\n")
        return final_report


def main():
    Orchestrator().run()

if __name__ == "__main__":
    main()
