"""ORM models — the adapter-neutral schema.

All tables use TEXT primary keys (app-generated UUID4 hex) and timezone-aware
UTC timestamps. The enum-ish columns (``kind``/``status``/``role``/``mode``-like)
are TEXT with app-level validation so the enums can grow without migrations.
"""

from octave.db.models.auth import AuthSession
from octave.db.models.automations import Automation, AutomationRun
from octave.db.models.base import Base, utcnow
from octave.db.models.core import Agent, Participant, User, UserIdentity
from octave.db.models.files import SessionFile
from octave.db.models.inference import InferenceConfig, ModelTagDef
from octave.db.models.ingest import IngestCursor
from octave.db.models.margins import MarginNote
from octave.db.models.mcp import McpGlobalConfig, McpServer, McpToolTagDef
from octave.db.models.notebooks import Notebook, Sticky
from octave.db.models.runners import PairingCode, PiRunner
from octave.db.models.sessions import Event, Session, SessionParticipant
from octave.db.models.vault import VaultItem

__all__ = [
    "Agent",
    "Automation",
    "AutomationRun",
    "AuthSession",
    "Base",
    "Event",
    "InferenceConfig",
    "McpGlobalConfig",
    "McpServer",
    "McpToolTagDef",
    "ModelTagDef",
    "Notebook",
    "Participant",
    "IngestCursor",
    "PairingCode",
    "PiRunner",
    "Session",
    "SessionParticipant",
    "Sticky",
    "MarginNote",
    "SessionFile",
    "UserIdentity",
    "User",
    "VaultItem",
    "utcnow",
]
