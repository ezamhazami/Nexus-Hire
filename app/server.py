"""
NEXUS HIRE v2 — FastAPI Backend
Key addition: GET /api/think → SSE stream of agent thinking events in real time.
"""

import json
import os
import re
import sys
import uuid
import time
import asyncio
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, UploadFile, File, Form
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

app = FastAPI(title="NEXUS HIRE v2", version="2.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

APP_DIR   = Path(__file__).parent
DATA_DIR  = ROOT / "data"
TOOLS_DIR = ROOT / "tools"
UPLOAD_DIR = ROOT / "uploads"
for d in [DATA_DIR, UPLOAD_DIR]:
    d.mkdir(exist_ok=True)

app.mount("/static", StaticFiles(directory=str(APP_DIR)), name="static")

@app.get("/")
def root():
    return FileResponse(str(APP_DIR / "index.html"))

@app.get("/health")
def health():
    return {"status": "online", "version": "2.0.0", "ts": datetime.now().isoformat()}


# ── SSE: stream agent thinking events ─────────────────────────────────────────

@app.get("/api/think")
async def stream_thinking():
    """
    Server-Sent Events endpoint.
    The pipeline runs in a background thread; this endpoint
    drains the thinking queue and pushes events to the browser.
    """
    from agents import thinking as T

    async def generator():
        # Keep streaming until we get a 'done' event from orchestrator
        seen_done = False
        idle_ticks = 0
        max_idle = 60  # 60 × 0.5s = 30s timeout

        while not seen_done and idle_ticks < max_idle:
            events = T.get_events()
            if events:
                idle_ticks = 0
                for ev in events:
                    data = json.dumps(ev)
                    yield f"data: {data}\n\n"
                    if ev.get("agent") == "orchestrator" and ev.get("kind") == "done" and "Pipeline complete" in ev.get("message",""):
                        seen_done = True
                        break
            else:
                idle_ticks += 1
                await asyncio.sleep(0.5)

        yield "data: {\"kind\":\"stream_end\"}\n\n"

    return StreamingResponse(generator(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ── Helpers ───────────────────────────────────────────────────────────────────

def pdf_to_text(path: Path) -> str:
    try:
        from pypdf import PdfReader
        return "\n".join(p.extract_text() or "" for p in PdfReader(str(path)).pages)
    except Exception as e:
        return f"[PDF error: {e}]"

def parse_resume(text: str) -> dict:
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    name  = lines[0] if lines else "Candidate"
    email = re.search(r'[\w.+-]+@[\w-]+\.[a-z]{2,}', text, re.I)
    phone = re.search(r'[\+\(]?[\d\s\-\(\)]{8,15}', text)
    exp   = re.search(r'(\d+)\+?\s+years?\s+(?:of\s+)?experience', text, re.I)
    skills = [s for s in [
        "python","java","go","typescript","javascript","c++",
        "react","django","fastapi","flask","spring","node",
        "aws","gcp","azure","kubernetes","docker","terraform","kafka",
        "postgres","mongodb","redis","elasticsearch","sql",
        "pytorch","tensorflow","langchain","machine learning",
    ] if s in text.lower()]
    certs = [l for l in lines if any(c in l.lower() for c in
             ["aws","gcp","azure","cka","pmp","cissp","comptia"]) and len(l) < 100][:4]
    return {
        "candidate": {
            "name": name, "email": email.group(0) if email else "",
            "phone": phone.group(0).strip() if phone else "",
            "location": "", "current_role": "",
        },
        "raw_text": text[:5000],
        "skills": {"extracted": skills},
        "years_experience": int(exp.group(1)) if exp else 0,
        "certifications": certs,
        "experience": [], "red_flags": [],
    }

def jd_role(jd: str) -> str:
    for line in jd.splitlines():
        line = line.strip()
        for prefix in ["job title", "position", "role:"]:
            if line.lower().startswith(prefix):
                parts = re.split(r'[:\-–]', line, maxsplit=1)
                if len(parts) > 1:
                    return parts[1].strip()
    return "Software Engineer"


# ── Submit: runs pipeline in thread, SSE streams thoughts ─────────────────────

_pipeline_result: dict = {}

@app.post("/api/submit")
async def submit(
    resume: UploadFile = File(...),
    jd_text: str = Form(""),
    candidate_name: str = Form(""),
    role_title: str = Form(""),
):
    global _pipeline_result
    session_id = str(uuid.uuid4())[:8].upper()
    session_dir = UPLOAD_DIR / session_id
    session_dir.mkdir(exist_ok=True)

    # Parse resume
    suffix = Path(resume.filename).suffix.lower()
    resume_path = session_dir / f"resume{suffix}"
    content = await resume.read()
    resume_path.write_bytes(content)
    text = pdf_to_text(resume_path) if suffix == ".pdf" else content.decode("utf-8", errors="replace")
    resume_data = parse_resume(text)
    if candidate_name.strip():
        resume_data["candidate"]["name"] = candidate_name.strip()

    (TOOLS_DIR / "resume.json").write_text(json.dumps(resume_data, indent=2))

    jd = jd_text.strip() or (TOOLS_DIR / "job_description.txt").read_text()
    (TOOLS_DIR / "job_description.txt").write_text(jd)

    cand = resume_data["candidate"]["name"]
    role = role_title.strip() or jd_role(jd)

    # Clear thinking queue for new session
    from agents import thinking as T
    T.clear()
    T.set_session(session_id)

    # Run pipeline in background thread so SSE can stream concurrently
    import threading

    def run_pipeline():
        global _pipeline_result
        try:
            from agents.researcher import ResearcherAgent
            from agents.screener  import ScreenerAgent
            research = ResearcherAgent().run()
            screen   = ScreenerAgent().run(research)
            report = {
                "session_id": session_id, "candidate": cand, "role": role,
                "decision": screen.decision, "scores": screen.scores,
                "skill_match": research.skill_match,
                "shield_report": screen.shield_report,
                "next_steps": screen.next_steps,
                "researcher_analysis": research.gemini_analysis,
                "researcher_trace": research.trace,
                "screener_trace": screen.trace,
            }
            DATA_DIR.mkdir(exist_ok=True)
            (DATA_DIR / "report.json").write_text(json.dumps(report, indent=2))
            (session_dir / "report.json").write_text(json.dumps(report, indent=2))
            _pipeline_result = {"status": "complete", **report}
        except Exception as e:
            _pipeline_result = {"status": "error", "detail": str(e)}

    thread = threading.Thread(target=run_pipeline, daemon=True)
    thread.start()

    # Return immediately — client polls /api/report/latest or reads SSE
    return JSONResponse(content={
        "status": "started",
        "session_id": session_id,
        "candidate": cand,
        "role": role,
        "think_stream": "/api/think",
        "result_url": "/api/report/latest",
    })


@app.get("/api/report/latest")
def latest_report():
    global _pipeline_result
    if _pipeline_result:
        return JSONResponse(content=_pipeline_result)
    p = DATA_DIR / "report.json"
    if p.exists():
        return json.loads(p.read_text())
    return JSONResponse(status_code=202, content={"status": "pending"})


class ScanReq(BaseModel):
    text: str

@app.post("/api/shield/scan")
def shield_scan(req: ScanReq):
    from agents.screener import InjectionGuard
    return InjectionGuard().scan_standalone(req.text, "api_input")


if __name__ == "__main__":
    import uvicorn
    print("\n  NEXUS HIRE v2 → http://localhost:8000\n")
    uvicorn.run("server:app", host="0.0.0.0", port=8000, reload=True)
