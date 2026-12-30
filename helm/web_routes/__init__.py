"""
helm/web_routes/ — FastAPI app and route handlers (modularized).

This package replaces the monolithic web_routes.py file with organized sub-modules:
- app.py — FastAPI app creation, CORS, middleware, health endpoint
- auth_routes.py — Login, logout, PIN setup, setup wizard routes
- session_routes.py — Session browser, integration status, model discovery
- chat_ws.py — WebSocket endpoint, web command dispatcher
- history_routes.py — History list, search, export, rename endpoints
- settings_routes.py — Settings CRUD, model endpoints, webhook
- file_routes.py — Generated files, diagnostics export
- helpers.py — Model fetching utilities

The `app` object is importable as: `from helm.web_routes import app`
"""

from .app import app
from .auth_routes import router as auth_router
from .session_routes import router as session_router
from .chat_ws import router as chat_ws_router
from .history_routes import router as history_router
from .settings_routes import router as settings_router
from .file_routes import router as file_router
from .voice_routes import router as voice_router
from .usage_routes import router as usage_router
from .pipeline_routes import router as pipeline_router
from .approval_routes import router as approval_router
from .plugins_routes import router as plugins_router
from .mcp_routes import router as mcp_router
from .context_routes import router as context_router
from .packages_routes import router as packages_router
from .memory_routes import router as memory_router
from .backup_routes import router as backup_router
from .update_routes import router as update_router
from .agent_routes import router as agent_router
from .agent_generate_routes import router as agent_generate_router
from .council_routes import router as council_router
from .groupchat_routes import router as groupchat_router
from .whatsapp_routes import router as whatsapp_router
from .routing_routes import router as routing_router
from .safety_routes import router as safety_router
from .playbook_routes import router as playbook_router
from .bakeoff_routes import router as bakeoff_router
from .recap_routes import router as recap_router
from .push_routes import router as push_router
from .acp_routes import router as acp_router
from .cloud_routes import router as cloud_router
from .learning_routes import router as learning_router
from .demo_routes import router as demo_router
from .brief_routes import router as brief_router
from .agent_hook_routes import router as agent_hook_router
from .turn_routes import router as turn_router
from .git_routes import router as git_router

# Include all routers in the app
app.include_router(auth_router)
app.include_router(session_router)
app.include_router(chat_ws_router)
app.include_router(history_router)
app.include_router(settings_router)
app.include_router(file_router)
app.include_router(voice_router)
app.include_router(usage_router)
app.include_router(pipeline_router)
app.include_router(approval_router)
app.include_router(plugins_router)
app.include_router(mcp_router)
app.include_router(context_router)
app.include_router(packages_router)
app.include_router(memory_router)
app.include_router(backup_router)
app.include_router(update_router)
app.include_router(agent_router)
app.include_router(agent_generate_router)
app.include_router(council_router)
app.include_router(groupchat_router)
app.include_router(whatsapp_router)
app.include_router(routing_router)
app.include_router(safety_router)
app.include_router(playbook_router)
app.include_router(bakeoff_router)
app.include_router(recap_router)
app.include_router(push_router)
app.include_router(acp_router)
app.include_router(cloud_router)
app.include_router(learning_router)
app.include_router(demo_router)
app.include_router(brief_router)
app.include_router(agent_hook_router)
app.include_router(turn_router)
app.include_router(git_router)

# Re-export model fetchers so they can be imported as: from helm.web_routes import _fetch_claude_models
from .helpers import (
    _fetch_claude_models, _fetch_ollama_models,
    _fetch_gemini_models, _fetch_openai_models,
)

# Re-export app so it can be imported as: from helm.web_routes import app
__all__ = [
    "app",
    "_fetch_claude_models", "_fetch_ollama_models",
    "_fetch_gemini_models", "_fetch_openai_models",
]
