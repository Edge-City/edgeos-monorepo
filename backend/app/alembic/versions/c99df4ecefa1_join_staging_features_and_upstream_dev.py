"""join staging features and upstream dev

Revision ID: c99df4ecefa1
Revises: f7b3e08c51a4, b7e3f1c9a2d4
Create Date: 2026-12-18 15:34:29.113389

"""
from alembic import op
import sqlalchemy as sa
import sqlmodel.sql.sqltypes


# revision identifiers, used by Alembic.
revision = 'c99df4ecefa1'
down_revision = ('f7b3e08c51a4', 'b7e3f1c9a2d4')
branch_labels = None
depends_on = None


def upgrade():
    pass


def downgrade():
    pass
