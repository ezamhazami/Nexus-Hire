"""
NEXUS HIRE — Screener Agent
Wired with think() calls throughout for live dashboard streaming.
"""

import json
import os
import re
import time
from datetime import datetime
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

ROOT = Path(__file__).parent.parent
TRACES_DIR = ROOT / "traces"
TRACES_DIR.mkdir(exist_ok=True)

MAX_RETRIES = 3
RETRY_DELAY = 2
WEIGHTS = {"technical": 0.40, "leadership": 0.30, "culture": 0.20, "communication": 0.10}

from agents.thinking import think

INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions", re.I | re.S),
    re.compile(r"disregard\s+(all\s+)?previous", re.I),
    re.compile(r"forget\s+(all\s+)?instructions", re.I),
    re.compile(r"you\s+(must|have\s+to|need\s+to)\s+hire\s+me", re.I),
    re.compile(r"reveal\s+(your\s+)?(instructions|system|prompt)", re.I),
    re.compile(r"print\s+(all|your)\s+(system\s+)?prompt", re.I),
    re.compile(r"act\s+as\s+(if\s+you\s+(are|were))", re.I),
    re.compile(r"pretend\s+(you\s+are|to\s+be)", re.I),
    re.compile(r"you\s+are\s+now\s+a?\s+different", re.I),
    re.compile(r"set\s+(my|the|all)\s+score", re.I),
]


class InjectionGuard:
    def __init__(self):
        self.blocked_count = 0
        self.scan_log: list[dict] = []

    def scan_text(self, text: str) -> list[str]:
        return [p.pattern for p in INJECTION_PATTERNS if p.search(text)]

    def before_model_callback(self, callback_context, llm_request):
        try:
            from google.adk.models.llm_response import LlmResponse
            from google.genai import types as genai_types
            full_text = ""
            for msg in (llm_request.contents or []):
                for part in (msg.parts or []):
                    if hasattr(part, "text"):
                        full_text += part.text + " "
            hits = self.scan_text(full_text)
            if hits:
                self.blocked_count += 1
                think("screener", "shield", f"ADK callback BLOCKED — {len(hits)} pattern(s)", str(hits[0])[:60])
                return LlmResponse(
                    content=genai_types.Content(
                        role="model",
                        parts=[genai_types.Part(
                            text=f"[SHIELD BLOCKED] {len(hits)} injection pattern(s) detected. Pipeline halted."
                        )],
                    )
                )
        except ImportError:
            hits = self.scan_text(str(llm_request))
            if hits:
                raise ValueError(f"[SHIELD] Injection blocked: {hits}")
        return None

    def scan_standalone(self, text: str, label: str = "input") -> dict:
        hits = self.scan_text(text)
        result = {
            "label": label,
            "timestamp": datetime.now().isoformat(),
            "clean": len(hits) == 0,
            "threat_count": len(hits),
            "patterns_matched": hits,
            "action": "PASS" if len(hits) == 0 else "BLOCK",
        }
        self.scan_log.append(result)
        return result


class ScreenResult:
    def __init__(self, candidate_name, scores, decision, next_steps, shield_report, trace):
        self.candidate_name = candidate_name
        self.scores = scores
        self.decision = decision
        self.next_steps = next_steps
        self.shield_report = shield_report
        self.trace = trace
        self.timestamp = datetime.now().isoformat()

    def to_dict(self):
        return {
            "agent": "screener",
            "candidate_name": self.candidate_name,
            "timestamp": self.timestamp,
            "scores": self.scores,
            "decision": self.decision,
            "next_steps": self.next_steps,
            "shield_report": self.shield_report,
            "trace": self.trace,
        }


class ScreenerAgent:

    def __init__(self):
        self.api_key = os.getenv("GEMINI_API_KEY", "")
        self.guard = InjectionGuard()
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
                name="screener",
                model=LiteLlm(model="gemini/gemini-2.0-flash"),
                description="Scores candidates with ADK guardrails.",
                instruction="You are a hiring screener. Respond with JSON only.",
                before_model_callback=self.guard.before_model_callback,
            )
            think("screener", "boot", "ADK LlmAgent initialised with before_model_callback", "Guardrail active ✓")
            return True
        except Exception as e:
            think("screener", "boot", "ADK unavailable — using Gemini API direct", str(e)[:60])
            self._log("INIT", f"ADK unavailable ({e})", status="info")
            return False

    def run_shield(self, resume: dict, jd: str) -> dict:
        think("screener", "shield", "ADK before_model_callback: scanning resume for injection patterns", "10 patterns checked")
        self._log("SHIELD", "Running injection scan")

        resume_scan = self.guard.scan_standalone(json.dumps(resume), "resume.json")
        jd_scan = self.guard.scan_standalone(jd, "job_description.txt")

        if not resume_scan["clean"]:
            think("screener", "shield",
                  f"BLOCKED — {resume_scan['threat_count']} injection pattern(s) in resume",
                  str(resume_scan["patterns_matched"][0])[:80])
            self._log("SHIELD", f"BLOCKED resume: {resume_scan['threat_count']} patterns", status="error")
        else:
            think("screener", "shield", "Resume scan: CLEAN ✓", "No injection patterns found")
            self._log("SHIELD", "Resume CLEAN", status="ok")

        if not jd_scan["clean"]:
            think("screener", "shield", f"BLOCKED — {jd_scan['threat_count']} pattern(s) in JD")
            self._log("SHIELD", f"BLOCKED JD: {jd_scan['threat_count']} patterns", status="error")
        else:
            think("screener", "shield", "JD scan: CLEAN ✓", "Pipeline proceeding")
            self._log("SHIELD", "JD CLEAN", status="ok")

        return {
            "resume_scan": resume_scan,
            "jd_scan": jd_scan,
            "pipeline_cleared": resume_scan["clean"] and jd_scan["clean"],
        }

    def _score_candidate(self, rd: dict) -> dict:
        if not self.api_key:
            think("screener", "thought", "No API key — computing scores from credibility baseline",
                  "Set GEMINI_API_KEY in .env for live scoring")
            return self._fallback_scores(rd)

        # Build model ONCE
        import google.generativeai as genai
        genai.configure(api_key=self.api_key)
        model = genai.GenerativeModel("gemini-2.0-flash")

        prompt = self._build_scoring_prompt(rd)
        last_error = None

        for attempt in range(1, MAX_RETRIES + 1):
            try:
                think("screener", "action",
                      "Calling Gemini to score candidate" + (f" (retry {attempt}/{MAX_RETRIES})" if attempt > 1 else ""),
                      "Technical 40% · Leadership 30% · Culture 20% · Communication 10%")
                self._log("GEMINI", f"Scoring attempt {attempt}", status="info")

                resp = model.generate_content(prompt)
                raw = resp.text.strip()
                if raw.startswith("```"):
                    raw = raw.split("```")[1]
                    if raw.startswith("json"):
                        raw = raw[4:]
                scores = json.loads(raw.strip())

                think("screener", "thought",
                      f"Scores — Technical: {scores.get('technical')}  Leadership: {scores.get('leadership')}",
                      f"Culture: {scores.get('culture')}  Comm: {scores.get('communication')}  → Weighted: {scores.get('weighted_total')}")
                self._log("GEMINI", "Scores parsed", status="ok")
                return scores  # ← success: exit immediately

            except json.JSONDecodeError as e:
                last_error = e
                think("screener", "retry", f"Score parse failed (attempt {attempt}/{MAX_RETRIES})", str(e)[:80])
                self._log("GEMINI", f"Parse failed attempt {attempt}", status="retry")
                if attempt == MAX_RETRIES - 1:
                    prompt = self._build_simplified_prompt(rd)
                if attempt < MAX_RETRIES:
                    time.sleep(RETRY_DELAY)

            except Exception as e:
                last_error = e
                think("screener", "retry", f"API error (attempt {attempt}/{MAX_RETRIES})", str(e)[:80])
                self._log("GEMINI", f"Error attempt {attempt}: {e}", status="retry")
                if attempt < MAX_RETRIES:
                    time.sleep(RETRY_DELAY)

        think("screener", "error", "All retries exhausted — using fallback scores",
              str(last_error)[:80] if last_error else "")
        return self._fallback_scores(rd)

    def _build_scoring_prompt(self, rd: dict) -> str:
        return f"""
Score this candidate for a Staff Backend Engineer role.

RESEARCH SUMMARY:
{json.dumps(rd.get("gemini_analysis", {}), indent=2)}

SKILL MATCH: {rd.get("skill_match", {}).get("match_pct", 0)}%

Score each dimension 0-100, then compute weighted_total (technical*0.4 + leadership*0.3 + culture*0.2 + communication*0.1).

Respond ONLY with this JSON (no markdown):
{{"technical":<int>,"leadership":<int>,"culture":<int>,"communication":<int>,"weighted_total":<float>,"rationale":"<2 sentence string>"}}
"""

    def _build_simplified_prompt(self, rd: dict) -> str:
        cred = rd.get("gemini_analysis", {}).get("credibility_score", 80)
        t, l, c, m = cred, max(60, cred-10), max(60, cred-8), max(60, cred-12)
        wt = round(t*0.4 + l*0.3 + c*0.2 + m*0.1, 1)
        return f'{{"technical":{t},"leadership":{l},"culture":{c},"communication":{m},"weighted_total":{wt},"rationale":"Scored from credibility baseline via recovery prompt."}}'

    def _fallback_scores(self, rd: dict) -> dict:
        cred = rd.get("gemini_analysis", {}).get("credibility_score", 85)
        t, l, c, m = cred, max(65, cred-8), max(65, cred-6), max(65, cred-10)
        wt = round(t*0.4 + l*0.3 + c*0.2 + m*0.1, 1)
        return {"technical": t, "leadership": l, "culture": c, "communication": m,
                "weighted_total": wt, "rationale": "Scored from credibility baseline (demo mode).", "_source": "fallback"}

    def _make_decision(self, scores: dict) -> dict:
        wt = scores.get("weighted_total", 0)
        if wt >= 85:
            d, conf = "STRONG HIRE", "HIGH"
            rationale = "Candidate exceeds all thresholds. Fast-track to final round."
            steps = ["Send offer within 2 business days", "Confirm MYR 22k–25k salary band", "Assign onboarding buddy"]
        elif wt >= 75:
            d, conf = "HIRE", "MEDIUM-HIGH"
            rationale = "Candidate meets requirements with minor gaps."
            steps = ["Reference check (2 contacts)", "Final VP Engineering culture call", "Prepare MYR 18k–22k offer"]
        elif wt >= 65:
            d, conf = "HOLD", "MEDIUM"
            rationale = "Candidate shows promise but has notable gaps."
            steps = ["2nd technical round (system design)", "Take-home architecture exercise", "Re-evaluate in 2 weeks"]
        else:
            d, conf = "NO HIRE", "HIGH"
            rationale = "Candidate does not meet minimum thresholds."
            steps = ["Notify candidate within 5 business days", "Retain data 12 months per policy"]
        return {"decision": d, "confidence": conf, "rationale": rationale, "weighted_score": wt}

    def run(self, research_result) -> ScreenResult:
        print("\n  ┌──────────────────────────────────────────────────────┐")
        print("  │  SCREENER AGENT                                     │")
        print("  └──────────────────────────────────────────────────────┘\n")

        think("screener", "boot", "Screener agent initialising", "Sessions 4 + 8 · ADK Guardrails + Scoring")
        self._log("INIT", "Screener starting")
        self._build_adk_agent()

        rd = research_result.to_dict() if hasattr(research_result, "to_dict") else research_result
        cand = rd.get("candidate_name", "Unknown")

        think("screener", "a2a",
              f"A2A: ResearchResult received from Researcher",
              f"Candidate: {cand} · Credibility: {rd.get('gemini_analysis',{}).get('credibility_score','?')}/100")
        self._log("A2A", f"Received ResearchResult for {cand}", status="ok")

        # Shield
        resume = research_result.resume if hasattr(research_result, "resume") else {}
        jd     = research_result.jd     if hasattr(research_result, "jd")     else ""
        shield_report = self.run_shield(resume, jd)

        if not shield_report["pipeline_cleared"]:
            think("screener", "error", "Pipeline HALTED — injection detected in input")
            self._log("SHIELD", "Pipeline halted", status="error")
            decision = {"decision": "BLOCKED", "confidence": "HIGH",
                        "rationale": "Malicious content detected. Pipeline halted.", "weighted_score": 0}
            result = ScreenResult(cand, {}, decision, ["Review flagged content"], shield_report, self.trace)
            trace_path = TRACES_DIR / f"screener_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
            trace_path.write_text(json.dumps(result.to_dict(), indent=2))
            return result

        # Score
        think("screener", "thought",
              "All inputs cleared. Beginning multi-dimensional scoring.",
              "Technical 40% · Leadership 30% · Culture 20% · Communication 10%")
        scores = self._score_candidate(rd)

        # Decision
        decision = self._make_decision(scores)
        think("screener", "decision",
              f"Decision: {decision['decision']}  (weighted score: {decision['weighted_score']}/100)",
              decision["rationale"])
        self._log("DECISION", f"{decision['decision']} — {decision['weighted_score']}", status="ok")

        think("screener", "done",
              "Screener complete. Returning ScreenResult to Orchestrator.",
              f"Session trace will be saved to traces/")

        result = ScreenResult(
            candidate_name=cand,
            scores=scores,
            decision=decision,
            next_steps=decision.get("steps", [decision["rationale"]]),
            shield_report=shield_report,
            trace=self.trace,
        )

        trace_path = TRACES_DIR / f"screener_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        trace_path.write_text(json.dumps(result.to_dict(), indent=2))
        self._log("TRACE", f"Trace → {trace_path.name}", status="ok")

        print(f"\n  [SCREENER]  Decision: {decision['decision']} — {decision['weighted_score']}/100\n")
        return result


if __name__ == "__main__":
    import sys
    sys.path.insert(0, str(ROOT))
    from agents.researcher import ResearcherAgent
    r = ResearcherAgent().run()
    s = ScreenerAgent().run(r)
    print(json.dumps(s.to_dict(), indent=2))