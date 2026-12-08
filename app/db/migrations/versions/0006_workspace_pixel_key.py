"""workspace pixel key

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-08 13:30:00.000000
"""
from alembic import op
import sqlalchemy as sa


revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('workspaces', sa.Column('pixel_key', sa.String(length=64), nullable=True))
    op.create_index('ix_workspaces_pixel_key', 'workspaces', ['pixel_key'], unique=True)


def downgrade() -> None:
    op.drop_index('ix_workspaces_pixel_key', table_name='workspaces')
    op.drop_column('workspaces', 'pixel_key')
