"""ocr confidence + holder name

Revision ID: f4c9e2a1b638
Revises: e2b6c4f8a917
Create Date: 2026-09-10 09:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = 'f4c9e2a1b638'
down_revision = 'e2b6c4f8a917'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('compliance_requirements', sa.Column('ocr_confidence', sa.Float(), nullable=True))
    op.add_column('compliance_requirements', sa.Column('ocr_holder', sa.String(length=200), nullable=True))


def downgrade():
    op.drop_column('compliance_requirements', 'ocr_holder')
    op.drop_column('compliance_requirements', 'ocr_confidence')
