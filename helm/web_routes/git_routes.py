"""helm/web_routes/git_routes.py — commit, push and pull request from a chat; separate copies."""

import asyncio

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel

import helm.project_git as pg
import helm.state as _st
from helm.config import logger

router = APIRouter()


class Publish(BaseModel):
    files: list[str] = []
    message: str = ""
    new_branch: str = ""
    push: bool = False
    pr: bool = False


async def _answer(sid: str, work):
    sess = _st.sessions.get(sid)
    if not sess:
        return JSONResponse({"error": "That session is closed."}, status_code=404)
    try:
        return await work(sess)
    except pg.GitError as exc:
        return JSONResponse({"error": str(exc)}, status_code=409)
    except Exception as exc:
        logger.warning("Git action failed in %s: %s", sess["cwd"], exc, exc_info=True)
        return JSONResponse({"error": f"That didn't work: {exc}"}, status_code=500)


@router.get("/sessions/{sid}/git")
async def git_overview(sid: str):
    return await _answer(sid, lambda sess: asyncio.to_thread(pg.overview, sess))


@router.post("/sessions/{sid}/git")
async def git_publish(sid: str, body: Publish):
    return await _answer(sid, lambda sess: pg.publish(sess, body.files, body.message, body.new_branch,
                                                      body.push, body.pr))


@router.post("/sessions/{sid}/git/add-to-project")
async def git_add_to_project(sid: str):
    async def work(sess):
        return {"files": await pg.bring_in(sess)}
    return await _answer(sid, work)
