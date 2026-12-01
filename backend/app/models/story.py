"""
AI-assisted stories: an editor's idea, written chapter by chapter.

The AI writes each chapter in the Bavarian (or other language) it knows —
commonly written, not the standard — and the spelling mapper converts what it
can. The editor corrects the rest; every correction can teach the mapper. An
accepted chapter becomes an ordinary Document (its text plus a translation),
flagged `Text.ai_generated` so it never counts as evidence of real usage.

`StoryChapter.segments` is the chapter as the editor sees it: a list of
{"t": text, "k": kind, "ai": what the AI wrote, "c": candidates}, where kind is
"sep" (spaces/punctuation), "std" (standard as written), "map" (the mapper
converted it), "amb" (several standard words fit) or "unk" (nobody knows it).
"""

import enum
import uuid
from datetime import UTC, datetime

from sqlalchemy import JSON, Column, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy import Enum as SQLEnum
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from app.database import Base


def _now() -> datetime:
    return datetime.now(UTC)


def _values(e: type[enum.Enum]) -> list[str]:
    return [m.value for m in e]


class StoryStatus(str, enum.Enum):
    PLANNING = "planning"  # the AI is writing the outline
    READY = "ready"  # outline there; chapters can be written
    FAILED = "failed"  # planning failed (see job_error)


class ChapterStatus(str, enum.Enum):
    GENERATING = "generating"  # the AI is writing it
    DRAFT = "draft"  # written, being corrected
    ACCEPTED = "accepted"  # saved as a Document
    FAILED = "failed"  # generation failed (see error)


class Story(Base):
    __tablename__ = "stories"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    language_id = Column(
        UUID(as_uuid=True),
        ForeignKey("languages.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    translation_language_id = Column(
        UUID(as_uuid=True), ForeignKey("languages.id", ondelete="SET NULL"), nullable=True
    )
    created_by_id = Column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title = Column(String(500), nullable=True)
    idea = Column(Text, nullable=False)
    # genre, audience, chapter_count, chapter_words, setting — all optional.
    settings = Column(JSON, nullable=False, default=dict)
    # One line per planned chapter (in the translation language).
    outline = Column(JSON, nullable=False, default=list)
    # Characters, places, facts so far, open threads — kept current by the AI
    # after each accepted chapter, editable by the author.
    sheet = Column(Text, nullable=True)
    # Spellings the author corrected: [{"ai": ..., "standard": ...}], fed to
    # every later chapter so the AI stops repeating them.
    corrections = Column(JSON, nullable=False, default=list)
    status = Column(
        SQLEnum(StoryStatus, name="storystatus", values_callable=_values),
        nullable=False,
        default=StoryStatus.PLANNING,
    )
    job_error = Column(Text, nullable=True)
    # Set while a background job (plan, chapter, summary) runs for this story.
    job_started_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=_now, nullable=False)
    updated_at = Column(DateTime, default=_now, onupdate=_now, nullable=False)

    language = relationship("Language", foreign_keys=[language_id])
    translation_language = relationship("Language", foreign_keys=[translation_language_id])
    created_by = relationship("User")
    chapters = relationship(
        "StoryChapter",
        back_populates="story",
        cascade="all, delete-orphan",
        order_by="StoryChapter.number",
    )


class StoryChapter(Base):
    __tablename__ = "story_chapters"
    __table_args__ = (UniqueConstraint("story_id", "number", name="uq_story_chapter_number"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    story_id = Column(
        UUID(as_uuid=True), ForeignKey("stories.id", ondelete="CASCADE"), nullable=False, index=True
    )
    number = Column(Integer, nullable=False)
    title = Column(String(500), nullable=True)
    # The author's steer for this chapter ("Belo hears a bell in the fog").
    direction = Column(Text, nullable=True)
    # Exactly what the AI wrote, before mapping — kept as a record of how the
    # language is commonly written.
    ai_text = Column(Text, nullable=True)
    translation_title = Column(String(500), nullable=True)
    translation = Column(Text, nullable=True)
    segments = Column(JSON, nullable=False, default=list)
    # Short recap for later chapters, written by the AI on acceptance.
    summary = Column(Text, nullable=True)
    status = Column(
        SQLEnum(ChapterStatus, name="storychapterstatus", values_callable=_values),
        nullable=False,
        default=ChapterStatus.GENERATING,
    )
    error = Column(Text, nullable=True)
    document_id = Column(
        UUID(as_uuid=True), ForeignKey("documents.id", ondelete="SET NULL"), nullable=True
    )
    created_at = Column(DateTime, default=_now, nullable=False)
    updated_at = Column(DateTime, default=_now, onupdate=_now, nullable=False)

    story = relationship("Story", back_populates="chapters")
    document = relationship("Document")
