"""oauth credentials for external mail/calendar providers

Revision ID: 7c2a9d4f1b6e
Revises: e165c74b14d6
Create Date: 2026-12-21 12:00:00.000000
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = '7c2a9d4f1b6e'
down_revision = 'e165c74b14d6'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'oauth_credentials',
        sa.Column('id', sa.String(length=64), nullable=False),
        sa.Column('provider', sa.String(length=40), nullable=False),
        sa.Column('account_email', sa.String(length=300), nullable=False),
        sa.Column('encrypted_access_token', sa.Text(), nullable=False),
        sa.Column('encrypted_refresh_token', sa.Text(), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('scopes', sa.String(length=1000), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('last_error', sa.String(length=500), nullable=False),
        sa.Column('connected_by', sa.String(length=200), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('provider', 'account_email',
                            name='uq_oauth_provider_account'),
    )
    with op.batch_alter_table('oauth_credentials', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_oauth_credentials_provider'),
                              ['provider'], unique=False)
        batch_op.create_index('ix_oauth_credentials_provider_status',
                              ['provider', 'status'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('oauth_credentials', schema=None) as batch_op:
        batch_op.drop_index('ix_oauth_credentials_provider_status')
        batch_op.drop_index(batch_op.f('ix_oauth_credentials_provider'))
    op.drop_table('oauth_credentials')
