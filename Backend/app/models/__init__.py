"""Import every model here so Base.metadata (and Alembic) sees all tables."""

from app.models.agent import Agent
from app.models.agent_test import AgentTest, AgentTestRun
from app.models.conversation import Conversation, ConversationMessage
from app.models.knowledge import AgentKnowledgeSource, KnowledgeChunk, KnowledgeSource
from app.models.rate_limit import RateLimit
from app.models.tool import AgentTool, IntegrationConnection, Tool, ToolExecution
from app.models.telephony import PhoneCall, PhoneNumber, TelephonyConnection, TelephonyNonce
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceInvitation, WorkspaceMember
from app.models.workflow import Workflow, WorkflowExecution, WorkflowStepExecution

__all__ = [
    "Agent", "AgentKnowledgeSource", "AgentTest", "AgentTestRun", "Conversation", "ConversationMessage", "AgentTool", "IntegrationConnection", "KnowledgeChunk", "KnowledgeSource",
    "RateLimit", "Tool", "ToolExecution", "User", "Workflow", "WorkflowExecution", "WorkflowStepExecution",
    "PhoneCall", "PhoneNumber", "TelephonyConnection", "TelephonyNonce",
    "Workspace", "WorkspaceInvitation", "WorkspaceMember",
]
