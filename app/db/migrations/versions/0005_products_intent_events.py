"""products and intent events

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-08 12:00:00.000000
"""
from alembic import op
import sqlalchemy as sa


revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('products',
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('sku', sa.String(length=100), nullable=False),
    sa.Column('title', sa.String(length=200), nullable=False),
    sa.Column('category', sa.String(length=100), nullable=False),
    sa.Column('price', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('currency', sa.String(length=3), nullable=False),
    sa.Column('image_url', sa.String(length=1000), nullable=True),
    sa.Column('product_url', sa.String(length=1000), nullable=False),
    sa.Column('description', sa.Text(), server_default='', nullable=False),
    sa.Column('in_stock', sa.Boolean(), server_default=sa.true(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('workspace_id', 'sku', name='uq_products_workspace_sku')
    )
    op.create_index('ix_products_workspace_created', 'products', ['workspace_id', 'created_at'], unique=False)
    op.create_index('ix_products_workspace_category', 'products', ['workspace_id', 'category'], unique=False)
    op.create_table('intent_events',
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('visitor_id', sa.String(length=100), nullable=False),
    sa.Column('product_id', sa.Uuid(), nullable=True),
    sa.Column('event_type', sa.String(length=16), nullable=False),
    sa.Column('source_platform', sa.String(length=16), nullable=False),
    sa.Column('metadata', sa.JSON(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.ForeignKeyConstraint(['product_id'], ['products.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.id'], ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_intent_events_workspace_created', 'intent_events', ['workspace_id', 'created_at'], unique=False)
    op.create_index('ix_intent_events_workspace_product', 'intent_events', ['workspace_id', 'product_id', 'event_type'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_intent_events_workspace_product', table_name='intent_events')
    op.drop_index('ix_intent_events_workspace_created', table_name='intent_events')
    op.drop_table('intent_events')
    op.drop_index('ix_products_workspace_category', table_name='products')
    op.drop_index('ix_products_workspace_created', table_name='products')
    op.drop_table('products')
