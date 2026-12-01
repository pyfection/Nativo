"""Add stories, story_chapters and texts.ai_generated

The story generator: an editor's idea, written by AI chapter by chapter and
corrected by the editor. Accepted chapters become Documents whose Texts are
flagged ai_generated, so they never count as evidence of real usage.

Revision ID: 83d599842714
Revises: 9505705ad355
Create Date: 2026-12-01 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "83d599842714"
down_revision: str | None = "9505705ad355"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ENUMS = {
    "storystatus": ("planning", "ready", "failed"),
    "storychapterstatus": ("generating", "draft", "accepted", "failed"),
}


def _enum(name: str) -> postgresql.ENUM:
    return postgresql.ENUM(name=name, create_type=False)


def upgrade() -> None:
    bind = op.get_bind()
    for name, values in _ENUMS.items():
        postgresql.ENUM(*values, name=name).create(bind, checkfirst=True)

    op.add_column(
        "texts",
        sa.Column("ai_generated", sa.Boolean(), nullable=False, server_default=sa.false()),
    )

    op.create_table(
        "stories",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "language_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("languages.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "translation_language_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("languages.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_by_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("title", sa.String(length=500), nullable=True),
        sa.Column("idea", sa.Text(), nullable=False),
        sa.Column("settings", sa.JSON(), nullable=False),
        sa.Column("outline", sa.JSON(), nullable=False),
        sa.Column("sheet", sa.Text(), nullable=True),
        sa.Column("corrections", sa.JSON(), nullable=False),
        sa.Column("status", _enum("storystatus"), nullable=False),
        sa.Column("job_error", sa.Text(), nullable=True),
        sa.Column("job_started_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_stories_language_id", "stories", ["language_id"])
    op.create_index("ix_stories_created_by_id", "stories", ["created_by_id"])

    op.create_table(
        "story_chapters",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "story_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("stories.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=500), nullable=True),
        sa.Column("direction", sa.Text(), nullable=True),
        sa.Column("ai_text", sa.Text(), nullable=True),
        sa.Column("translation_title", sa.String(length=500), nullable=True),
        sa.Column("translation", sa.Text(), nullable=True),
        sa.Column("segments", sa.JSON(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("status", _enum("storychapterstatus"), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "document_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("documents.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("story_id", "number", name="uq_story_chapter_number"),
    )
    op.create_index("ix_story_chapters_story_id", "story_chapters", ["story_id"])


def downgrade() -> None:
    op.drop_index("ix_story_chapters_story_id", table_name="story_chapters")
    op.drop_table("story_chapters")
    op.drop_index("ix_stories_created_by_id", table_name="stories")
    op.drop_index("ix_stories_language_id", table_name="stories")
    op.drop_table("stories")
    op.drop_column("texts", "ai_generated")
    bind = op.get_bind()
    for name in reversed(list(_ENUMS)):
        postgresql.ENUM(name=name).drop(bind, checkfirst=True)
