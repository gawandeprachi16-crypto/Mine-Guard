"""add approvals table

Revision ID: c5f2a9d1e864
Revises: b3e8d1a6f742
Create Date: 2026-09-07 09:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = 'c5f2a9d1e864'
down_revision = 'b3e8d1a6f742'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'approvals',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('entity_type', sa.String(length=30), nullable=False),
        sa.Column('entity_id', sa.Integer(), nullable=False),
        sa.Column('mine_id', sa.Integer(), nullable=False),
        sa.Column('requested_by', sa.Integer(), nullable=False),
        sa.Column('approver_role', sa.String(length=20), nullable=True),
        sa.Column('approver_id', sa.Integer(), nullable=True),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('comment', sa.Text(), nullable=True),
        sa.Column('decision_comment', sa.Text(), nullable=True),
        sa.Column('requested_at', sa.DateTime(), nullable=True),
        sa.Column('decided_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['mine_id'], ['mines.id']),
        sa.ForeignKeyConstraint(['requested_by'], ['users.id']),
        sa.ForeignKeyConstraint(['approver_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_approvals_entity', 'approvals', ['entity_type', 'entity_id'])


def downgrade():
    op.drop_index('ix_approvals_entity', table_name='approvals')
    op.drop_table('approvals')
