"""Add audio.language_id, transcript_ipa and transcript

Standalone recordings (made on the Audio page) need a language to list under,
and a recording can now keep its reviewed transcription. Existing recordings
get their language from the word form they're linked to, or the text they
narrate.

Revision ID: d1e2f3a4b5c6
Revises: b7c8d9e0f1a2
Create Date: 2026-10-05 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d1e2f3a4b5c6"
down_revision: str | None = "b7c8d9e0f1a2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("audio", sa.Column("language_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column("audio", sa.Column("transcript_ipa", sa.Text(), nullable=True))
    op.add_column("audio", sa.Column("transcript", sa.Text(), nullable=True))
    op.create_foreign_key(
        "audio_language_id_fkey", "audio", "languages", ["language_id"], ["id"], ondelete="SET NULL"
    )
    op.create_index(op.f("ix_audio_language_id"), "audio", ["language_id"], unique=False)

    op.execute(
        """
        UPDATE audio SET language_id = lx.language_id
        FROM word_form_audio wfa
        JOIN word_forms wf ON wf.id = wfa.word_form_id
        JOIN lexemes lx ON lx.id = wf.lexeme_id
        WHERE wfa.audio_id = audio.id AND audio.language_id IS NULL
        """
    )
    op.execute(
        """
        UPDATE audio SET language_id = t.language_id
        FROM texts t
        WHERE t.id = audio.text_id AND audio.language_id IS NULL
        """
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_audio_language_id"), table_name="audio")
    op.drop_constraint("audio_language_id_fkey", "audio", type_="foreignkey")
    op.drop_column("audio", "transcript")
    op.drop_column("audio", "transcript_ipa")
    op.drop_column("audio", "language_id")
