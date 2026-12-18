"""Capability-gated Subject dependencies shared by the admin routers.

Each alias names the `admin:*` capability its routes need; `admin:org` implies
all of them via `policy.expand`, so an owner passes every gate.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends

from app.api.deps import require_capability
from app.services import policy

UserAdmin = Annotated[policy.Subject, Depends(require_capability(policy.ADMIN_USERS))]
AccessAdmin = Annotated[policy.Subject, Depends(require_capability(policy.ADMIN_ACCESS))]
RoutingAdmin = Annotated[policy.Subject, Depends(require_capability(policy.ADMIN_ROUTING))]
AuditReader = Annotated[policy.Subject, Depends(require_capability(policy.ADMIN_AUDIT))]
ModelsAdmin = Annotated[policy.Subject, Depends(require_capability(policy.ADMIN_MODELS))]
#: Owner-level screens that read across every admin area (overview, reindex-all).
OrgAdmin = Annotated[policy.Subject, Depends(require_capability(policy.ADMIN_ORG))]
