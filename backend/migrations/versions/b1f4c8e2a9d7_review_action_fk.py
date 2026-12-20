"""referential integrity for review actions

Revision ID: b1f4c8e2a9d7
Revises: 7c2a9d4f1b6e
Create Date: 2026-12-21 12:30:00.000000
"""
from __future__ import annotations

from alembic import op


revision = 'b1f4c8e2a9d7'
down_revision = '7c2a9d4f1b6e'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Historical orphan actions (referencing a deleted review) cannot be shown
    # anywhere; removing them is required before the constraint is added.
    op.execute("DELETE FROM review_actions WHERE review_id NOT IN "
               "(SELECT id FROM review_items)")
    with op.batch_alter_table('review_actions', schema=None) as batch_op:
        batch_op.create_foreign_key(
            'fk_review_actions_review_id', 'review_items',
            ['review_id'], ['id'], ondelete='CASCADE')


def downgrade() -> None:
    with op.batch_alter_table('review_actions', schema=None) as batch_op:
        batch_op.drop_constraint('fk_review_actions_review_id', type_='foreignkey')
