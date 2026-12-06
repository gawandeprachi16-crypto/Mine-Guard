"""add user_mine_access table

Revision ID: 7a2f9c4e1b3d
Revises: 3d51e2aa1559
Create Date: 2026-09-06 09:10:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '7a2f9c4e1b3d'
down_revision = '3d51e2aa1559'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'user_mine_access',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('mine_id', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['user_id'], ['users.id']),
        sa.ForeignKeyConstraint(['mine_id'], ['mines.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('user_id', 'mine_id', name='uq_user_mine_access'),
    )


def downgrade():
    op.drop_table('user_mine_access')
