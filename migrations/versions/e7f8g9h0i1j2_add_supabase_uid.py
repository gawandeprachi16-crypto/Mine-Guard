"""add supabase_uid

Revision ID: e7f8g9h0i1j2
Revises: f4c9e2a1b638
Create Date: 2026-09-10 10:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = 'e7f8g9h0i1j2'
down_revision = 'f4c9e2a1b638'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('users', sa.Column('supabase_uid', sa.String(length=36), nullable=True))
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_users_supabase_uid'), ['supabase_uid'], unique=True)


def downgrade():
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_users_supabase_uid'))
    op.drop_column('users', 'supabase_uid')
