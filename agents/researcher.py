"""
NEXUS HIRE — Researcher Agent
Wired with think() calls so every reasoning step streams to the dashboard live.
"""

import json
import os
import subprocess
import time
import threading
from datetime import datetime
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

ROOT = Path(__file__).parent.parent
TRACES_DIR = ROOT / "traces"
TRACES_DIR.mkdir(exist_ok=True)

MAX_RETRIES = 3
RETRY_DELAY = 2

from agents.thinking import think


# ── MCP Client ────────────────────────────────────────────────────────────────

class MCPClient:
    def __init__(self):
        self._proc = None
        self._req_id = 0
        self._lock = threading.Lock()

    def start(self):
        mcp_path = str(ROOT / "tools" / "mcp_server.py")
        self._proc = subprocess.Popen(
            ["python3", mcp_path],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, bufsize=1,
        )
        self._call("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "nexus-hire-researcher", "version": "1.0"},
        })

    def stop(self):
        if self._proc:
            self._proc.terminate()

    def _call(self, method: str, params: dict) -> dict:
        with self._lock:
            self._req_id += 1
            req = {"jsonrpc": "2.0", "id": self._req_id, "method": method, "params": params}
            self._proc.stdin.write(json.dumps(req) + "\n")
            self._proc.stdin.flush()
            raw = self._proc.stdout.readline()
            resp = json.loads(raw)
            if "error" in resp:
                raise RuntimeError(f"MCP error: {resp['error']}")
            return resp.get("result", {})

    def call_tool(self, name: str, args: dict = None) -> str:
        result = self._call("tools/call", {"name": name, "arguments": args or {}})
        content = result.get("content", [])
        return content[0]["text"] if content else ""

    def list_resources(self) -> list:
        return self._call("resources/list", {}).get("resources", [])


# ── Result ────────────────────────────────────────────────────────────────────

class ResearchResult:
    def __init__(self, candidate_name, resume, jd, skill_match, gemini_analysis, trace):
        self.candidate_name = candidate_name
        self.resume = resume
        self.jd = jd
        self.skill_match = skill_match
        self.gemini_analysis = gemini_analysis
        self.trace = trace
        self.timestamp = datetime.now().isoformat()

    def to_dict(self):
        return {
            "agent": "researcher",
            "candidate_name": self.candidate_name,
            "timestamp": self.timestamp,
            "skill_match": self.skill_match,
            "gemini_analysis": self.gemini_analysis,
            "trace": self.trace,
        }


# ── Agent ─────────────────────────────────────────────────────────────────────

class ResearcherAgent:

    def __init__(self):
        self.api_key = os.getenv("GEMINI_API_KEY", "")
        self.trace: list[dict] = []

    def _log(self, phase, message, data=None, status="ok"):
        entry = {"timestamp": datetime.now().isoformat(), "phase": phase,
                 "message": message, "status": status}
        if data:
            entry["data"] = data
        self.trace.append(entry)
        icon = {"ok": "✓", "retry": "↻", "error": "✗", "info": "·"}.get(status, "·")
        print(f"  [{phase:<10}] {icon}  {message}")

    def _build_adk_agent(self):
        try:
            from google.adk.agents import LlmAgent
            from google.adk.models.lite_llm import LiteLlm
            LlmAgent(
                name="researcher",
                model=LiteLlm(model="gemini/gemini-2.0-flash"),
                description="Researches job candidates.",
                instruction="You are a hiring researcher. Respond with JSON only.",
            )
            think("researcher", "boot", "ADK LlmAgent initialised", "google-adk ✓")
            return True
        except Exception as e:
            think("researcher", "boot", "ADK unavailable — using Gemini API direct", str(e)[:60])
            self._log("INIT", f"ADK unavailable ({e}), using direct Gemini API", status="info")
            return False

    def _call_gemini(self, prompt: str) -> dict:
        if not self.api_key:
            think("researcher", "thought", "No API key — running structured demo mode",
                  "Set GEMINI_API_KEY in .env for live analysis")
            self._log("GEMINI", "No API key — demo analysis", status="info")
            return self._demo_analysis()

        # Build model ONCE — not inside the retry loop
        import google.generativeai as genai
        genai.configure(api_key=self.api_key)
        model = genai.GenerativeModel("gemini-2.0-flash")

        last_error = None
        for attempt in range(1, MAX_RETRIES + 1):
            try:
                think("researcher", "action",
                      f"Calling Gemini 2.0 Flash" + (f" (retry {attempt}/{MAX_RETRIES})" if attempt > 1 else ""),
                      "Analysing resume against JD criteria...")
                self._log("GEMINI", f"Calling Gemini attempt {attempt}/{MAX_RETRIES}", status="info")

                response = model.generate_content(prompt)
                raw = response.text.strip()
                if raw.startswith("```"):
                    raw = raw.split("```")[1]
                    if raw.startswith("json"):
                        raw = raw[4:]
                result = json.loads(raw.strip())

                think("researcher", "thought",
                      f"Gemini responded — credibility: {result.get('credibility_score','?')}/100",
                      f"Leadership signal: {result.get('leadership_signal','?')}")
                self._log("GEMINI", "Response parsed", status="ok")
                return result  # ← success: exit immediately, no more calls

            except json.JSONDecodeError as e:
                last_error = e
                think("researcher", "retry", f"JSON parse failed (attempt {attempt}/{MAX_RETRIES})", str(e)[:80])
                self._log("GEMINI", f"Parse failed attempt {attempt}", status="retry")
                if attempt < MAX_RETRIES:
                    time.sleep(RETRY_DELAY)

            except Exception as e:
                last_error = e
                think("researcher", "retry", f"API error (attempt {attempt}/{MAX_RETRIES})", str(e)[:80])
                self._log("GEMINI", f"API error attempt {attempt}: {e}", status="retry")
                if attempt < MAX_RETRIES:
                    time.sleep(RETRY_DELAY)

        think("researcher", "error", "All retries exhausted — using structured fallback",
              str(last_error)[:80] if last_error else "")
        self._log("GEMINI", "Retries exhausted — fallback", status="error")
        return self._demo_analysis()

    def _demo_analysis(self):
        return {
            "credibility_score": 88,
            "strengths": [
                "8 years at top-tier SEA tech companies (Grab, Shopee)",
                "Proven distributed systems experience at scale",
                "Active certifications: AWS SAP + CKA",
                "Leadership: mentored 5 engineers",
            ],
            "gaps": [
                "No explicit staff/principal-level title documented",
                "Leadership scope meets but doesn't exceed minimum bar",
            ],
            "leadership_signal": "MEDIUM-HIGH",
            "summary": (
                "Candidate presents strong technical credibility with 8 years at scale-stage "
                "companies. Skills align well with the role. Minor leadership gap at staff level "
                "but shows clear growth trajectory."
            ),
            "_source": "fallback",
        }

    def _gather_via_mcp(self):
        mcp = MCPClient()
        try:
            think("researcher", "action", "Spawning MCP server subprocess", "tools/mcp_server.py → stdio")
            self._log("MCP", "Spawning MCP server")
            mcp.start()

            resources = mcp.list_resources()
            names = ", ".join(r["name"] for r in resources)
            think("researcher", "tool_result", f"MCP: {len(resources)} Ancient Scrolls discovered", names)
            self._log("MCP", f"Discovered {len(resources)} scrolls: {names}")

            think("researcher", "tool_call", "MCP tool → read_resume", "file://resume.json")
            self._log("MCP", "Calling read_resume")
            resume_raw = mcp.call_tool("read_resume")
            resume = json.loads(resume_raw)
            think("researcher", "tool_result",
                  f"Resume loaded: {resume['candidate']['name']}",
                  f"{resume.get('years_experience',0)} yrs exp · {len(resume.get('skills',{}).get('extracted',resume.get('skills',{}).get('languages',[])) )} skills")
            self._log("MCP", f"Resume loaded: {resume['candidate']['name']}", status="ok")

            think("researcher", "tool_call", "MCP tool → read_jd", "file://job_description.txt")
            self._log("MCP", "Calling read_jd")
            jd = mcp.call_tool("read_jd")
            jd_title = jd.splitlines()[0] if jd.splitlines() else "Unknown role"
            think("researcher", "tool_result", f"JD loaded: {len(jd.splitlines())} lines", jd_title)
            self._log("MCP", f"JD loaded: {len(jd.splitlines())} lines", status="ok")

            think("researcher", "tool_call", "MCP tool → match_skills", "Computing overlap between resume and JD")
            self._log("MCP", "Calling match_skills")
            match_raw = mcp.call_tool("match_skills")
            skill_match = json.loads(match_raw)
            matched = skill_match.get("matched", [])
            missing = skill_match.get("missing", [])
            think("researcher", "tool_result",
                  f"Skill match: {skill_match['match_pct']}%  ({len(matched)}/{skill_match['total_skills']} skills)",
                  f"Matched: {', '.join(matched[:5])}{'...' if len(matched)>5 else ''}")
            if missing:
                think("researcher", "thought",
                      f"Gap detected: {len(missing)} skills in JD not on resume",
                      f"Missing: {', '.join(missing[:4])}{'...' if len(missing)>4 else ''}")
            self._log("MCP", f"Skill match: {skill_match['match_pct']}%", data=skill_match, status="ok")

            return resume, jd, skill_match

        except Exception as e:
            think("researcher", "retry", f"MCP error — recovering via direct file read", str(e)[:80])
            self._log("MCP", f"MCP error: {e} — direct file fallback", status="retry")
            resume = json.loads((ROOT / "tools" / "resume.json").read_text())
            jd = (ROOT / "tools" / "job_description.txt").read_text()
            skill_match = {"match_pct": 70, "matched": [], "total_skills": 0, "_recovered": True}
            think("researcher", "tool_result", "Direct file read succeeded", "MCP recovery complete")
            self._log("MCP", "Direct file recovery succeeded", status="ok")
            return resume, jd, skill_match
        finally:
            mcp.stop()

    def run(self) -> ResearchResult:
        print("\n  ┌──────────────────────────────────────────────────────┐")
        print("  │  RESEARCHER AGENT                                   │")
        print("  └──────────────────────────────────────────────────────┘\n")

        think("researcher", "boot", "Researcher agent initialising", "Sessions 2 + 3 · ADK + MCP")
        self._log("INIT", "Researcher starting")
        self._build_adk_agent()

        # Thought loop
        thought_loop = [
            ("OBSERVE",    "Reading context: who is this candidate and what is the role?"),
            ("PLAN",       "I'll evaluate: technical depth, leadership signal, experience match, red flags."),
            ("ACT",        "Calling MCP tools to load resume + JD, then computing skill overlap."),
            ("REFLECT",    "Cross-referencing skills against JD requirements. Looking for gaps."),
            ("SYNTHESIZE", "Building credibility score and summary for Screener agent."),
        ]
        for phase, thought in thought_loop:
            think("researcher", "thought", f"[{phase}] {thought}")
            self._log(phase, thought, status="info")
            time.sleep(0.25)

        resume, jd, skill_match = self._gather_via_mcp()
        candidate_name = resume["candidate"]["name"]

        think("researcher", "thought",
              f"Candidate identified: {candidate_name}",
              f"Now sending resume + JD to Gemini for deep analysis...")

        prompt = f"""
You are a senior hiring researcher. Analyse this candidate for the role described.

CANDIDATE RESUME:
{json.dumps(resume, indent=2)}

JOB DESCRIPTION:
{jd}

SKILL MATCH ANALYSIS:
{json.dumps(skill_match, indent=2)}

Provide your analysis as JSON with these exact keys:
- credibility_score: integer 0-100
- strengths: list of strings (max 5)
- gaps: list of strings (max 3)
- leadership_signal: one of LOW, MEDIUM, MEDIUM-HIGH, HIGH
- summary: 2-3 sentence string

JSON only, no markdown:
"""
        analysis = self._call_gemini(prompt)

        think("researcher", "done",
              f"Research complete — credibility {analysis.get('credibility_score','?')}/100",
              f"Forwarding ResearchResult to Screener via A2A...")

        result = ResearchResult(
            candidate_name=candidate_name,
            resume=resume, jd=jd,
            skill_match=skill_match,
            gemini_analysis=analysis,
            trace=self.trace,
        )

        trace_path = TRACES_DIR / f"researcher_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        trace_path.write_text(json.dumps(result.to_dict(), indent=2))
        self._log("TRACE", f"Trace → {trace_path.name}", status="ok")

        print(f"\n  [RESEARCHER]  Done. Credibility: {analysis.get('credibility_score','?')}/100\n")
        return result


if __name__ == "__main__":
    agent = ResearcherAgent()
    result = agent.run()
    print(json.dumps(result.gemini_analysis, indent=2))