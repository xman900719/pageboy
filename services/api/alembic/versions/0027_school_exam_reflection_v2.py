"""校考复盘内容完整性与主观题精准复盘扩展表结构（0027）。"""

from alembic import op
import sqlalchemy as sa

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None

_ITEM_NEW_COLUMNS: list[tuple[str, sa.Column]] = [
    ("external_question_id", sa.Column("external_question_id", sa.String(length=64), nullable=True)),
    ("question_kind", sa.Column("question_kind", sa.String(length=16), nullable=True)),
    ("scope_excluded", sa.Column("scope_excluded", sa.Boolean(), nullable=False, server_default=sa.text("0"))),
    ("structured_content", sa.Column("structured_content", sa.JSON(), nullable=True)),
    ("answer_states", sa.Column("answer_states", sa.JSON(), nullable=True)),
    ("reflection_rubric", sa.Column("reflection_rubric", sa.JSON(), nullable=True)),
    ("backfill_conflicts", sa.Column("backfill_conflicts", sa.JSON(), nullable=True)),
]


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "school_exam_items" in tables:
        existing = {c["name"] for c in inspector.get_columns("school_exam_items")}
        with op.batch_alter_table("school_exam_items") as b:
            for col_name, col_def in _ITEM_NEW_COLUMNS:
                if col_name not in existing:
                    b.add_column(col_def)
        existing_indexes = {idx["name"] for idx in inspector.get_indexes("school_exam_items")}
        if "ix_school_exam_items_external_question_id" not in existing_indexes:
            op.create_index(
                "ix_school_exam_items_external_question_id",
                "school_exam_items",
                ["external_question_id"],
            )

    if "school_exam_item_assets" not in tables:
        op.create_table(
            "school_exam_item_assets",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("school_exam_id", sa.String(length=36), sa.ForeignKey("school_exams.id"), nullable=False),
            sa.Column("school_exam_item_id", sa.String(length=36), sa.ForeignKey("school_exam_items.id"), nullable=True),
            sa.Column("material_group_key", sa.String(length=64), nullable=True),
            sa.Column("asset_kind", sa.String(length=32), nullable=False),
            sa.Column("material_text", sa.Text(), nullable=True),
            sa.Column("storage_key", sa.String(length=64), nullable=True),
            sa.Column("sha256", sa.String(length=64), nullable=True),
            sa.Column("bbox_json", sa.JSON(), nullable=True),
            sa.Column("source_attachment_id", sa.String(length=36), nullable=True),
            sa.Column("batch_id", sa.String(length=36), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_school_exam_item_assets_school_exam_id", "school_exam_item_assets", ["school_exam_id"])
        op.create_index("ix_school_exam_item_assets_school_exam_item_id", "school_exam_item_assets", ["school_exam_item_id"])
        op.create_index("ix_school_exam_item_assets_material_group_key", "school_exam_item_assets", ["material_group_key"])
        op.create_index("ix_school_exam_item_assets_batch_id", "school_exam_item_assets", ["batch_id"])


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "school_exam_item_assets" in tables:
        op.drop_table("school_exam_item_assets")

    if "school_exam_items" in tables:
        existing_indexes = {idx["name"] for idx in inspector.get_indexes("school_exam_items")}
        if "ix_school_exam_items_external_question_id" in existing_indexes:
            op.drop_index("ix_school_exam_items_external_question_id", table_name="school_exam_items")
        existing = {c["name"] for c in inspector.get_columns("school_exam_items")}
        with op.batch_alter_table("school_exam_items") as b:
            for col_name, _ in reversed(_ITEM_NEW_COLUMNS):
                if col_name in existing:
                    b.drop_column(col_name)
