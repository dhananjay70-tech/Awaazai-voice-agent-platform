from fastapi import APIRouter

from app.api.routes import agent_tests, agents, analytics, auth, integrations, telephony, conversations, knowledge, tools, users, voice_agent, voice_sessions, workflows, workspaces

api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(users.router)
api_router.include_router(agents.router)
api_router.include_router(voice_agent.router)
api_router.include_router(voice_sessions.router)
api_router.include_router(knowledge.router)
api_router.include_router(knowledge.agent_router)
api_router.include_router(tools.router)
api_router.include_router(tools.agent_router)
api_router.include_router(integrations.router)
api_router.include_router(workflows.router)
api_router.include_router(workflows.agent_router)
api_router.include_router(conversations.router)
api_router.include_router(workspaces.router)
api_router.include_router(workspaces.invitations_router)
api_router.include_router(agent_tests.router)
api_router.include_router(analytics.router)
api_router.include_router(telephony.router)
