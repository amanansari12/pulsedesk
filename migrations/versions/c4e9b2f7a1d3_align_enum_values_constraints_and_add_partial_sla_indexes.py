"""align enum values constraints and add partial sla indexes

Revision ID: c4e9b2f7a1d3
Revises: 2ad5aee79687
Create Date: 2027-01-01 22:15:00.000000

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c4e9b2f7a1d3"
down_revision: str | Sequence[str] | None = "2ad5aee79687"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Align enum/CHECK values to lowercase and add partial SLA indexes."""
    # Rename native PostgreSQL enum labels for organization_role to lowercase.
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1
                FROM pg_enum e
                JOIN pg_type t ON t.oid = e.enumtypid
                WHERE t.typname = 'organization_role' AND e.enumlabel = 'ADMIN'
            ) THEN
                ALTER TYPE organization_role RENAME VALUE 'ADMIN' TO 'admin';
            END IF;

            IF EXISTS (
                SELECT 1
                FROM pg_enum e
                JOIN pg_type t ON t.oid = e.enumtypid
                WHERE t.typname = 'organization_role' AND e.enumlabel = 'AGENT'
            ) THEN
                ALTER TYPE organization_role RENAME VALUE 'AGENT' TO 'agent';
            END IF;

            IF EXISTS (
                SELECT 1
                FROM pg_enum e
                JOIN pg_type t ON t.oid = e.enumtypid
                WHERE t.typname = 'organization_role' AND e.enumlabel = 'CUSTOMER'
            ) THEN
                ALTER TYPE organization_role RENAME VALUE 'CUSTOMER' TO 'customer';
            END IF;
        END $$;
        """
    )

    # Drop any previously created CHECK constraints before normalizing values.
    op.execute(
        "ALTER TABLE sla_policies DROP CONSTRAINT IF EXISTS ck_sla_policy_priority"
    )
    op.execute("ALTER TABLE sla_policies DROP CONSTRAINT IF EXISTS sla_priority")
    op.execute("ALTER TABLE tickets DROP CONSTRAINT IF EXISTS ck_ticket_status")
    op.execute("ALTER TABLE tickets DROP CONSTRAINT IF EXISTS ticket_status")
    op.execute("ALTER TABLE tickets DROP CONSTRAINT IF EXISTS ck_ticket_priority")
    op.execute("ALTER TABLE tickets DROP CONSTRAINT IF EXISTS ticket_priority")

    # Normalize any legacy uppercase string values to lowercase.
    op.execute(
        "UPDATE sla_policies SET priority = lower(priority) "
        "WHERE priority <> lower(priority)"
    )
    op.execute(
        "UPDATE tickets SET status = lower(status) WHERE status <> lower(status)"
    )
    op.execute(
        "UPDATE tickets SET priority = lower(priority) "
        "WHERE priority <> lower(priority)"
    )

    # Enforce lowercase values via explicit CHECK constraints.
    op.create_check_constraint(
        "ck_sla_policy_priority",
        "sla_policies",
        "priority IN ('high', 'normal')",
    )
    op.create_check_constraint(
        "ck_ticket_status",
        "tickets",
        "status IN ('open', 'in_progress', 'waiting_for_customer', 'resolved', 'closed')",
    )
    op.create_check_constraint(
        "ck_ticket_priority",
        "tickets",
        "priority IN ('high', 'normal')",
    )

    # Partial indexes for periodic SLA breach checks (Spec Section 16).
    op.execute(
        """
        CREATE INDEX ix_tickets_resolution_due
        ON tickets (resolution_due_at)
        WHERE status NOT IN ('resolved', 'closed') AND deleted_at IS NULL
        """
    )
    op.execute(
        """
        CREATE INDEX ix_tickets_first_response_due
        ON tickets (first_response_due_at)
        WHERE first_response_at IS NULL
          AND status NOT IN ('resolved', 'closed')
          AND deleted_at IS NULL
        """
    )


def downgrade() -> None:
    """Revert partial SLA indexes, CHECK constraints, and lowercase enum labels."""
    op.execute("DROP INDEX IF EXISTS ix_tickets_first_response_due")
    op.execute("DROP INDEX IF EXISTS ix_tickets_resolution_due")

    op.execute("ALTER TABLE tickets DROP CONSTRAINT IF EXISTS ck_ticket_priority")
    op.execute("ALTER TABLE tickets DROP CONSTRAINT IF EXISTS ck_ticket_status")
    op.execute(
        "ALTER TABLE sla_policies DROP CONSTRAINT IF EXISTS ck_sla_policy_priority"
    )

    op.execute(
        "UPDATE tickets SET priority = upper(priority) "
        "WHERE priority <> upper(priority)"
    )
    op.execute(
        "UPDATE tickets SET status = upper(status) WHERE status <> upper(status)"
    )
    op.execute(
        "UPDATE sla_policies SET priority = upper(priority) "
        "WHERE priority <> upper(priority)"
    )

    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1
                FROM pg_enum e
                JOIN pg_type t ON t.oid = e.enumtypid
                WHERE t.typname = 'organization_role' AND e.enumlabel = 'admin'
            ) THEN
                ALTER TYPE organization_role RENAME VALUE 'admin' TO 'ADMIN';
            END IF;

            IF EXISTS (
                SELECT 1
                FROM pg_enum e
                JOIN pg_type t ON t.oid = e.enumtypid
                WHERE t.typname = 'organization_role' AND e.enumlabel = 'agent'
            ) THEN
                ALTER TYPE organization_role RENAME VALUE 'agent' TO 'AGENT';
            END IF;

            IF EXISTS (
                SELECT 1
                FROM pg_enum e
                JOIN pg_type t ON t.oid = e.enumtypid
                WHERE t.typname = 'organization_role' AND e.enumlabel = 'customer'
            ) THEN
                ALTER TYPE organization_role RENAME VALUE 'customer' TO 'CUSTOMER';
            END IF;
        END $$;
        """
    )
