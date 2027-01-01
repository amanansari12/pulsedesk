"""Idempotent seed script for local development and demos.

Creates one demo organization, admin/agent/customer users, default SLA
policies, and sample tickets. Safe to run multiple times.

Usage:
    uv run python scripts/seed_data.py
"""

import asyncio
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

# Ensure the project root is importable when invoked as `python scripts/seed_data.py`.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.core.security import hash_password
from app.db.models import (
    Organization,
    OrganizationMember,
    OrganizationRole,
    SLAPolicy,
    Ticket,
    TicketEvent,
    TicketPriority,
    TicketStatus,
    User,
)
from app.db.session import async_session_factory, engine

DEMO_ORG_NAME = "PulseDesk Demo"
DEMO_ORG_SLUG = "pulsedesk-demo"
DEMO_PASSWORD = "demo1234"

DEMO_USERS = (
    ("admin@demo.com", "Demo Admin", OrganizationRole.ADMIN),
    ("agent@demo.com", "Demo Agent", OrganizationRole.AGENT),
    ("customer@demo.com", "Demo Customer", OrganizationRole.CUSTOMER),
)

DEFAULT_SLA_POLICIES = (
    (TicketPriority.HIGH, 30, 240),
    (TicketPriority.NORMAL, 120, 1440),
)

SAMPLE_TICKETS = (
    (
        "Payment deducted but order missing",
        "My payment succeeded but the order was not created.",
        TicketPriority.HIGH,
        TicketStatus.OPEN,
    ),
    (
        "Unable to update billing email",
        "Saving a new billing email returns an unexpected validation message.",
        TicketPriority.NORMAL,
        TicketStatus.IN_PROGRESS,
    ),
)


async def _get_or_create_organization(session: AsyncSession) -> Organization:
    result = await session.execute(
        select(Organization).where(Organization.slug == DEMO_ORG_SLUG)
    )
    organization = result.scalar_one_or_none()
    if organization is not None:
        return organization

    organization = Organization(name=DEMO_ORG_NAME, slug=DEMO_ORG_SLUG)
    session.add(organization)
    await session.flush()
    return organization


async def _get_or_create_user(
    session: AsyncSession,
    email: str,
    full_name: str,
) -> User:
    result = await session.execute(select(User).where(User.email == email))
    user = result.scalar_one_or_none()
    if user is not None:
        return user

    user = User(
        email=email,
        password_hash=hash_password(DEMO_PASSWORD),
        full_name=full_name,
        is_active=True,
    )
    session.add(user)
    await session.flush()
    return user


async def _ensure_membership(
    session: AsyncSession,
    organization_id,
    user_id,
    role: OrganizationRole,
) -> None:
    result = await session.execute(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == organization_id,
            OrganizationMember.user_id == user_id,
        )
    )
    if result.scalar_one_or_none() is not None:
        return

    session.add(
        OrganizationMember(
            organization_id=organization_id,
            user_id=user_id,
            role=role,
        )
    )
    await session.flush()


async def _ensure_sla_policies(
    session: AsyncSession,
    organization_id,
) -> dict[TicketPriority, SLAPolicy]:
    policies: dict[TicketPriority, SLAPolicy] = {}

    for priority, first_response_minutes, resolution_minutes in DEFAULT_SLA_POLICIES:
        result = await session.execute(
            select(SLAPolicy).where(
                SLAPolicy.organization_id == organization_id,
                SLAPolicy.priority == priority,
            )
        )
        policy = result.scalar_one_or_none()
        if policy is None:
            policy = SLAPolicy(
                organization_id=organization_id,
                priority=priority,
                first_response_minutes=first_response_minutes,
                resolution_minutes=resolution_minutes,
            )
            session.add(policy)
            await session.flush()
        policies[priority] = policy

    return policies


async def _ensure_sample_tickets(
    session: AsyncSession,
    organization_id,
    customer_id,
    agent_id,
    sla_policies: dict[TicketPriority, SLAPolicy],
) -> None:
    now = datetime.now(UTC)

    for title, description, priority, status in SAMPLE_TICKETS:
        result = await session.execute(
            select(Ticket).where(
                Ticket.organization_id == organization_id,
                Ticket.title == title,
                Ticket.deleted_at.is_(None),
            )
        )
        if result.scalar_one_or_none() is not None:
            continue

        sla_policy = sla_policies[priority]
        ticket = Ticket(
            organization_id=organization_id,
            created_by=customer_id,
            assigned_to=agent_id,
            title=title,
            description=description,
            priority=priority,
            status=status,
            sla_policy_id=sla_policy.id,
            first_response_due_at=now
            + timedelta(minutes=sla_policy.first_response_minutes),
            resolution_due_at=now + timedelta(minutes=sla_policy.resolution_minutes),
            created_at=now,
        )
        session.add(ticket)
        await session.flush()

        session.add(
            TicketEvent(
                organization_id=organization_id,
                ticket_id=ticket.id,
                actor_id=customer_id,
                event_type="ticket.created",
                event_metadata={},
            )
        )
        await session.flush()


async def seed() -> None:
    """Seed the demo organization, users, SLA policies, and sample tickets."""
    try:
        async with async_session_factory() as session, session.begin():
            organization = await _get_or_create_organization(session)

            users_by_role: dict[OrganizationRole, User] = {}
            for email, full_name, role in DEMO_USERS:
                user = await _get_or_create_user(session, email, full_name)
                await _ensure_membership(session, organization.id, user.id, role)
                users_by_role[role] = user

            sla_policies = await _ensure_sla_policies(session, organization.id)

            await _ensure_sample_tickets(
                session=session,
                organization_id=organization.id,
                customer_id=users_by_role[OrganizationRole.CUSTOMER].id,
                agent_id=users_by_role[OrganizationRole.AGENT].id,
                sla_policies=sla_policies,
            )

        print("Seed completed successfully.")
        print(f"Organization: {DEMO_ORG_NAME} ({DEMO_ORG_SLUG})")
        print(f"ORG_ID={organization.id}")
        print("Demo logins:")
        for email, _, role in DEMO_USERS:
            print(f"  - {role.value:8s}: {email} / {DEMO_PASSWORD}")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(seed())
