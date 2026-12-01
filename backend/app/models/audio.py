import uuid
from datetime import datetime

from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from app.database import Base


class Audio(Base):
    """Audio recordings for pronunciation and spoken content"""

    __tablename__ = "audio"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    file_path = Column(String(500), nullable=False)
    file_size = Column(Integer, nullable=True)  # Size in bytes
    duration = Column(Integer, nullable=True)  # Duration in seconds
    mime_type = Column(String(100), nullable=True)

    # Narration: audio that reads a whole Text aloud attaches here (word
    # pronunciations attach via word_form_audio instead). Deleting the text
    # deletes its narrations with it.
    text_id = Column(
        UUID(as_uuid=True),
        ForeignKey("texts.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )

    # The language spoken. Set on upload (directly, or from the linked word
    # form / narrated text) so standalone recordings list under a language.
    language_id = Column(
        UUID(as_uuid=True),
        ForeignKey("languages.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    # Reviewed transcription: the (corrected) IPA and its standard spelling.
    transcript_ipa = Column(Text, nullable=True)
    transcript = Column(Text, nullable=True)

    uploaded_by_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)

    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    # Relationships
    uploaded_by = relationship("User")
    text = relationship("Text")
    language = relationship("Language")

    def __repr__(self):
        return f"<Audio(id={self.id}, file_path='{self.file_path}')>"
