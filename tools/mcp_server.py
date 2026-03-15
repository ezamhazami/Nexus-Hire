"""
NEXUS HIRE — MCP Server
A real MCP server (stdio transport) that exposes resume.json and
job_description.txt as readable resources, plus two tools:
  - read_resume   → returns parsed resume JSON
  - read_jd       → returns job description text
  - match_skills  → computes skill overlap between resume and JD

Run standalone:
    python tools/mcp_server.py

The orchestrator spawns this as a subprocess and connects via stdio.
"""

import json
import sys
import asyncio
from pathlib import Path

# ── try real MCP SDK, fall back to a minimal stdio implementation ────────────
try:
    from mcp.server import Server
    from mcp.server.stdio import stdio_server
    from mcp import types as mcp_types
    HAS_MCP_SDK = True
except ImportError:
    HAS_MCP_SDK = False

TOOLS_DIR = Path(__file__).parent
RESUME_PATH = TOOLS_DIR / "resume.json"
JD_PATH = TOOLS_DIR / "job_description.txt"


# ── Resource readers ─────────────────────────────────────────────────────────

def load_resume() -> dict:
    return json.loads(RESUME_PATH.read_text())

def load_jd() -> str:
    return JD_PATH.read_text()

def compute_skill_match(resume: dict, jd_text: str) -> dict:
    all_skills = []
    for v in resume.get("skills", {}).values():
        all_skills.extend([s.lower() for s in v])
    jd_lower = jd_text.lower()
    matched = [s for s in all_skills if s in jd_lower]
    pct = round(len(matched) / len(all_skills) * 100, 1) if all_skills else 0
    return {
        "total_skills": len(all_skills),
        "matched": matched,
        "match_pct": pct,
        "missing": [s for s in all_skills if s not in jd_lower],
    }


# ── Real MCP SDK server ───────────────────────────────────────────────────────

async def run_mcp_server():
    server = Server("nexus-hire-mcp")

    @server.list_resources()
    async def list_resources():
        return [
            mcp_types.Resource(
                uri="file://resume.json",
                name="Candidate Resume",
                description="Ancient Scroll: candidate profile and work history",
                mimeType="application/json",
            ),
            mcp_types.Resource(
                uri="file://job_description.txt",
                name="Job Description",
                description="Ancient Scroll: role requirements and evaluation criteria",
                mimeType="text/plain",
            ),
        ]

    @server.read_resource()
    async def read_resource(uri: str):
        if uri == "file://resume.json":
            return mcp_types.ReadResourceResult(
                contents=[mcp_types.TextResourceContents(
                    uri=uri,
                    mimeType="application/json",
                    text=RESUME_PATH.read_text(),
                )]
            )
        if uri == "file://job_description.txt":
            return mcp_types.ReadResourceResult(
                contents=[mcp_types.TextResourceContents(
                    uri=uri,
                    mimeType="text/plain",
                    text=JD_PATH.read_text(),
                )]
            )
        raise ValueError(f"Unknown resource: {uri}")

    @server.list_tools()
    async def list_tools():
        return [
            mcp_types.Tool(
                name="read_resume",
                description="Read and return the candidate's full resume as structured JSON",
                inputSchema={"type": "object", "properties": {}, "required": []},
            ),
            mcp_types.Tool(
                name="read_jd",
                description="Read and return the job description text",
                inputSchema={"type": "object", "properties": {}, "required": []},
            ),
            mcp_types.Tool(
                name="match_skills",
                description="Compute skill overlap percentage between resume and JD",
                inputSchema={"type": "object", "properties": {}, "required": []},
            ),
        ]

    @server.call_tool()
    async def call_tool(name: str, arguments: dict):
        if name == "read_resume":
            return [mcp_types.TextContent(type="text", text=RESUME_PATH.read_text())]
        if name == "read_jd":
            return [mcp_types.TextContent(type="text", text=JD_PATH.read_text())]
        if name == "match_skills":
            resume = load_resume()
            jd = load_jd()
            result = compute_skill_match(resume, jd)
            return [mcp_types.TextContent(type="text", text=json.dumps(result, indent=2))]
        raise ValueError(f"Unknown tool: {name}")

    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


# ── Fallback: minimal JSON-RPC stdio if MCP SDK not installed ────────────────

class MinimalMCPServer:
    """
    Zero-dependency MCP-compatible stdio server.
    Speaks JSON-RPC 2.0 over stdin/stdout — same wire protocol as the real SDK.
    Used when `pip install mcp` hasn't been run yet.
    """

    def __init__(self):
        self.handlers = {
            "initialize":          self._handle_initialize,
            "resources/list":      self._handle_list_resources,
            "resources/read":      self._handle_read_resource,
            "tools/list":          self._handle_list_tools,
            "tools/call":          self._handle_call_tool,
        }

    def _send(self, obj: dict):
        line = json.dumps(obj)
        sys.stdout.write(line + "\n")
        sys.stdout.flush()

    def _respond(self, req_id, result):
        self._send({"jsonrpc": "2.0", "id": req_id, "result": result})

    def _error(self, req_id, code, msg):
        self._send({"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": msg}})

    def _handle_initialize(self, params):
        return {
            "protocolVersion": "2024-11-05",
            "capabilities": {"resources": {}, "tools": {}},
            "serverInfo": {"name": "nexus-hire-mcp", "version": "1.0.0"},
        }

    def _handle_list_resources(self, params):
        return {"resources": [
            {"uri": "file://resume.json",        "name": "Candidate Resume",   "mimeType": "application/json"},
            {"uri": "file://job_description.txt", "name": "Job Description",    "mimeType": "text/plain"},
        ]}

    def _handle_read_resource(self, params):
        uri = params.get("uri", "")
        if uri == "file://resume.json":
            return {"contents": [{"uri": uri, "mimeType": "application/json", "text": RESUME_PATH.read_text()}]}
        if uri == "file://job_description.txt":
            return {"contents": [{"uri": uri, "mimeType": "text/plain", "text": JD_PATH.read_text()}]}
        raise ValueError(f"Unknown resource: {uri}")

    def _handle_list_tools(self, params):
        return {"tools": [
            {"name": "read_resume",   "description": "Return candidate resume JSON"},
            {"name": "read_jd",       "description": "Return job description text"},
            {"name": "match_skills",  "description": "Compute skill match % between resume and JD"},
        ]}

    def _handle_call_tool(self, params):
        name = params.get("name", "")
        if name == "read_resume":
            return {"content": [{"type": "text", "text": RESUME_PATH.read_text()}]}
        if name == "read_jd":
            return {"content": [{"type": "text", "text": JD_PATH.read_text()}]}
        if name == "match_skills":
            result = compute_skill_match(load_resume(), load_jd())
            return {"content": [{"type": "text", "text": json.dumps(result, indent=2)}]}
        raise ValueError(f"Unknown tool: {name}")

    def run(self):
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
                method = req.get("method", "")
                req_id = req.get("id")
                params = req.get("params", {})
                handler = self.handlers.get(method)
                if handler:
                    result = handler(params)
                    if req_id is not None:
                        self._respond(req_id, result)
                # notifications (no id) are silently ignored
            except Exception as e:
                req_id = req.get("id") if "req" in dir() else None
                if req_id is not None:
                    self._error(req_id, -32603, str(e))


if __name__ == "__main__":
    if HAS_MCP_SDK:
        asyncio.run(run_mcp_server())
    else:
        MinimalMCPServer().run()
