"""Foundation tables (baseline). Revision ID: 0001"""
from alembic import op
from shutong.database import Base
from shutong import models
revision = "0001"
down_revision = None
branch_labels = None
depends_on = None
FOUNDATION_TABLES = ("source_documents", "questions", "question_versions", "exposures", "answer_attempts", "school_exams", "goals")

def upgrade():


    Base.metadata.create_all(bind=op.get_bind(), tables=[Base.metadata.tables[name] for name in FOUNDATION_TABLES])

def downgrade():
    Base.metadata.drop_all(bind=op.get_bind(), tables=[Base.metadata.tables[name] for name in FOUNDATION_TABLES])
