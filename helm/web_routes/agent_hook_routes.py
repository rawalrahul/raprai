"""helm/web_routes/agent_hook_routes.py — terminal Claude Code and Codex sessions ask here.

/agent-hooks/... is called by the hooks helm/agent_hooks.py installs (localhost and the hook
key only, see app.py). /api/agent-hooks is the Settings page's switch.
"""

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel

from helm import agent_hooks

router = APIRouter()


async def _event(request: Request):
    try:
        return await request.json()
    except Exception:
        return None


@router.post("/agent-hooks/{agent}/permission")
async def hook_permission(agent: str, request: Request):
    """A terminal session's permission prompt. An empty answer leaves the decision to the terminal."""
    if agent not in agent_hooks.AGENTS:
        return Response(status_code=404)
    answer = await agent_hooks.ask(agent, await _event(request), gone=request.is_disconnected)
    if answer is None:
        return Response(status_code=200, content=b"")
    return JSONResponse(answer)


@router.post("/agent-hooks/{agent}/continued")
async def hook_continued(agent: str, request: Request):
    """The terminal session went on (a tool ran, the turn ended, you typed): withdraw its prompts."""
    if agent not in agent_hooks.AGENTS:
        return Response(status_code=404)
    agent_hooks.continued(agent, await _event(request))
    return Response(status_code=200, content=b"")


@router.get("/api/agent-hooks")
async def hooks_status():
    return JSONResponse(agent_hooks.status())


class HookSwitch(BaseModel):
    agent: str
    installed: bool


@router.post("/api/agent-hooks")
async def hooks_switch(body: HookSwitch):
    err = agent_hooks.set_installed(body.agent, body.installed)
    if err:
        return JSONResponse({"error": err, **agent_hooks.status()}, status_code=400)
    return JSONResponse(agent_hooks.status())
