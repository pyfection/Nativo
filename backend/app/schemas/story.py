"""Schemas for the AI story generator (see app/models/story.py)."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.models.story import ChapterStatus, StoryStatus


class StorySettings(BaseModel):
    """The optional fields next to the idea; all steer the AI."""

    genre: str | None = Field(None, max_length=100)
    audience: str | None = Field(None, max_length=100)
    chapter_count: int = Field(5, ge=1, le=20)
    chapter_words: int = Field(400, ge=100, le=1500)
    setting: str | None = Field(None, max_length=300)


class StoryIdeaRequest(BaseModel):
    language_id: UUID
    translation_language_id: UUID | None = None
    settings: StorySettings = StorySettings()
    # A half-formed idea to build on; empty means "surprise me".
    idea: str | None = Field(None, max_length=2000)


class StoryIdea(BaseModel):
    idea: str


class StoryCreate(BaseModel):
    language_id: UUID
    translation_language_id: UUID
    idea: str = Field(..., min_length=1, max_length=4000)
    settings: StorySettings = StorySettings()


class StoryUpdate(BaseModel):
    title: str | None = Field(None, max_length=500)
    idea: str | None = Field(None, min_length=1, max_length=4000)
    outline: list[str] | None = None
    sheet: str | None = Field(None, max_length=8000)
    settings: StorySettings | None = None


SegmentKind = Literal["sep", "std", "map", "amb", "unk", "fix"]


class Segment(BaseModel):
    """One piece of a chapter: a word or the spaces/punctuation between.

    std: standard as written · map: the mapper converted it · amb: several
    standard words fit (`c`) · unk: nobody knows it · fix: the author typed it
    (not in the dictionary) · sep: not a word."""

    t: str
    k: SegmentKind
    ai: str | None = None  # what the AI wrote, for words
    c: list[str] | None = None  # candidates, for amb


class ChapterOut(BaseModel):
    id: UUID
    number: int
    title: str | None = None
    translation_title: str | None = None
    direction: str | None = None
    translation: str | None = None
    segments: list[Segment] = []
    summary: str | None = None
    status: ChapterStatus
    error: str | None = None
    document_id: UUID | None = None
    unknown_count: int = 0


class StoryOut(BaseModel):
    id: UUID
    language_id: UUID
    translation_language_id: UUID | None = None
    title: str | None = None
    idea: str
    settings: StorySettings
    outline: list[str] = []
    sheet: str | None = None
    corrections: list[dict] = []
    status: StoryStatus
    job_error: str | None = None
    working: bool = False  # a background job (plan, chapter, recap) is running
    chapters: list[ChapterOut] = []
    created_at: datetime
    updated_at: datetime


class StoryListItem(BaseModel):
    id: UUID
    title: str | None = None
    idea: str
    status: StoryStatus
    working: bool = False
    chapters_accepted: int
    chapters_planned: int
    updated_at: datetime


class ChapterStart(BaseModel):
    direction: str | None = Field(None, max_length=1000)


class ChapterUpdate(BaseModel):
    title: str | None = Field(None, max_length=500)
    translation_title: str | None = Field(None, max_length=500)
    translation: str | None = Field(None, max_length=20000)


class SpanEdit(BaseModel):
    """Replace segments [start, end) with freshly written text (a sentence the
    author rewrote); the new text goes through the mapper like the AI's."""

    start: int = Field(..., ge=0)
    end: int = Field(..., ge=0)
    text: str = Field(..., max_length=5000)


class WordCorrection(BaseModel):
    """The author's fix for one word of a draft chapter."""

    standard: str = Field(..., min_length=1, max_length=255)
    # Remember "what the AI wrote → this" in the mapper (needs the spelling
    # to be in the dictionary, or `add_word`).
    remember: bool = True
    # Add the spelling to the dictionary when it isn't there yet.
    add_word: bool = True
    lemma: str | None = Field(None, max_length=255)  # dictionary form, if not the spelling
    gloss: str | None = Field(None, max_length=255)  # meaning, in the translation language


class ChapterAccept(BaseModel):
    write_next: bool = True
    next_direction: str | None = Field(None, max_length=1000)
