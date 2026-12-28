"""
Tag model for PulseDesk.

This module defines organization-specific labels
used to categorize and filter tickets.
"""

import uuid

from sqlalchemy import ForeignKey, String, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class Tag(Base):
    """
    Represents a label used to categorize tickets within an organization.

    Each tag belongs to an organization and has a name. Tag names must
    be unique within the same organization, allowing different
    organizations to use the same tag names independently.
    """

    __tablename__ = "tags"

    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "name",
            name="uq_tag_organization_name",
        ),
        UniqueConstraint(
            "organization_id",
            "id",
            name="uq_tag_organization_id",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id"),
        nullable=False,
    )

    name: Mapped[str] = mapped_column(
        String,
        nullable=False,
    )
