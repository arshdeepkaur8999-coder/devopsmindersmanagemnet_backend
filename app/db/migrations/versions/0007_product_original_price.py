"""product original_price

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-08 18:30:00.000000
"""
from alembic import op
import sqlalchemy as sa


revision = '0007'
down_revision = '0006'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('products', sa.Column('original_price', sa.Numeric(precision=12, scale=2), nullable=True))


def downgrade() -> None:
    op.drop_column('products', 'original_price')
