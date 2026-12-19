from __future__ import annotations

import uuid
from datetime import datetime
from enum import Enum

from pydantic import BaseModel, ConfigDict

from app import clock

# Single user today. Every row carries this so lifting to multi-tenant later is a no-op.
SINGLE_USER_ID = "00000000-0000-0000-0000-000000000001"


def new_id() -> str:
    return str(uuid.uuid4())


def utcnow() -> datetime:
    return clock.now()


class Base(BaseModel):
    """Shared config for all domain models."""

    model_config = ConfigDict(validate_assignment=True)


class Discipline(str, Enum):
    strength = "strength"
    running = "running"
    cycling = "cycling"
    mobility = "mobility"
    hybrid = "hybrid"
