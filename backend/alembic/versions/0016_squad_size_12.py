"""Update existing league rules from max_squad=20/min_squad=15 to max_squad=12/min_squad=11.

Revision ID: 0016_squad_size_12
Revises: 0015_manual_lineups_and_audit
Create Date: 2026-12-18
"""

import json

import sqlalchemy as sa
from alembic import op

revision = "0016_squad_size_12"
down_revision = "0015_manual_lineups_and_audit"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    rows = conn.execute(sa.text("SELECT id, rules FROM leagues")).fetchall()
    for lid, rules in rows:
        if not isinstance(rules, dict):
            continue
        updated = dict(rules)
        changed = False
        if updated.get("max_squad") in (None, 20, 15) or updated.get("squad_size") in (None, 20, 15):
            updated["max_squad"] = 12
            updated["squad_size"] = 12
            updated["min_squad"] = 11
            changed = True
        if changed:
            conn.execute(
                sa.text("UPDATE leagues SET rules = CAST(:rules AS jsonb) WHERE id = :id"),
                {"id": lid, "rules": json.dumps(updated)},
            )


def downgrade() -> None:
    pass
