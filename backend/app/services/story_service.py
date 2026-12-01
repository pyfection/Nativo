"""
The AI story generator: idea → outline → chapters the author corrects.

Flow
- An editor gives an idea (or asks for one) and a few settings; the AI plans
  the story: title, one line per chapter, and a "story sheet" (characters,
  places, facts, open threads).
- Each chapter is written by the AI in the language as it is commonly
  written, not the standard; `SpellingMapper` converts every word it knows
  and marks the rest (see `build_segments`). The author fixes words — a fix
  can teach the mapper and add the word to the dictionary — or rewrites
  sentences, then accepts. Accepting saves the chapter as a Document (text +
  translation, `ai_generated`), asks the AI for a recap and an updated story
  sheet, and can go straight on to the next chapter.
- Every chapter prompt carries the idea, outline, story sheet, the recaps of
  earlier chapters, the previous chapter in full, and the author's past
  spelling corrections.

The slow AI calls (plan, chapter, recap) run as background jobs
(`run_job`); the page polls the story while `working`.
"""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.config import settings as app_settings
from app.database import SessionLocal
from app.models.document import Document
from app.models.language import Language
from app.models.story import ChapterStatus, Story, StoryChapter, StoryStatus
from app.models.text import DocumentType, Text, TextStatus
from app.models.user import User, UserRole
from app.models.word import LexemeStatus, SpellingVariant
from app.schemas.story import (
    ChapterOut,
    Segment,
    StoryCreate,
    StoryIdeaRequest,
    StoryListItem,
    StoryOut,
    StorySettings,
    StoryUpdate,
    WordCorrection,
)
from app.schemas.word import LexemeCreate, WordFormCreate, WordFormCreateNested
from app.services import contribute_service, lexeme_service
from app.services.auth_service import require_language_edit_permission
from app.services.document_service import suggest_links_for_text
from app.services.spelling_service import SpellingMapper
from app.utils import claude_cli
from app.utils.text_normalize import fold_for_match, iter_tokens

logger = logging.getLogger(__name__)

# Overridable in tests: background jobs open their own session.
session_factory = SessionLocal

# A job older than this is presumed dead (e.g. the machine restarted).
JOB_STALE_AFTER = timedelta(minutes=15)

MAPPING_NOTE = "Common spelling (story)"
WORD_KINDS = {"std", "map", "amb", "unk", "fix"}


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


# ---------------------------------------------------------------------------
# Segments: the chapter as the author sees it
# ---------------------------------------------------------------------------

_OPENERS = "\"'„“‚‘»«(["


def _starts_sentence(before: str) -> bool:
    """Whether a word following `before` begins a sentence."""
    stripped = before.rstrip(" \t")
    if not stripped or stripped.endswith("\n"):
        return True
    stripped = stripped.rstrip(_OPENERS).rstrip()
    return not stripped or stripped[-1] in ".!?…:\n"


def _cased(spelling: str, sentence_start: bool) -> str:
    # Dictionary forms carry their own case (lowercase nouns, capitalised
    # names); only a sentence start capitalises.
    return spelling[:1].upper() + spelling[1:] if sentence_start else spelling


def _word(token: str, mapper: SpellingMapper, sentence_start: bool) -> list[dict]:
    kind, spellings = mapper.lookup(token)
    if kind == "unk" and "'" in token.strip("'"):
        # Clitics like d'Oim: map the article and the word separately.
        cut = token.index("'", 1) + 1
        left, right = token[:cut], token[cut:]
        if mapper.lookup(left)[0] != "unk" and mapper.lookup(right)[0] != "unk":
            return _word(left, mapper, sentence_start) + _word(right, mapper, False)
    if kind == "unk":
        return [{"t": token, "k": "unk", "ai": token}]
    segment = {"t": _cased(spellings[0], sentence_start), "k": kind, "ai": token}
    if kind == "amb":
        segment["c"] = [_cased(s, sentence_start) for s in spellings]
    return [segment]


def build_segments(text: str, mapper: SpellingMapper, before: str = "") -> list[dict]:
    """Split `text` into words and separators, mapping each word.
    `before` is the chapter text preceding it (for sentence-start case)."""
    segments: list[dict] = []
    pos = 0
    written = before
    for token, start, end in iter_tokens(text):
        if start > pos:
            segments.append({"t": text[pos:start], "k": "sep"})
            written += text[pos:start]
        pieces = _word(token, mapper, _starts_sentence(written))
        segments.extend(pieces)
        written += "".join(p["t"] for p in pieces)
        pos = end
    if pos < len(text):
        segments.append({"t": text[pos:], "k": "sep"})
    return segments


def segments_text(segments: list[dict]) -> str:
    return "".join(s["t"] for s in segments)


# ---------------------------------------------------------------------------
# Access and serialisation
# ---------------------------------------------------------------------------


def _is_admin(user: User) -> bool:
    return bool(user.is_superuser or user.role == UserRole.ADMIN)


def get_story(db: Session, user: User, story_id: UUID) -> Story:
    """The author's story (admins may open any). Stories are for editors:
    losing edit rights on the language closes them too."""
    story = db.get(Story, story_id)
    if story is None or (story.created_by_id != user.id and not _is_admin(user)):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Story not found")
    require_language_edit_permission(db, user, story.language_id)
    return story


def get_chapter(story: Story, number: int) -> StoryChapter:
    for chapter in story.chapters:
        if chapter.number == number:
            return chapter
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Chapter not found")


def _working(story: Story) -> bool:
    return story.job_started_at is not None and _now() - story.job_started_at < JOB_STALE_AFTER


def chapter_out(chapter: StoryChapter, story: Story) -> ChapterOut:
    chapter_status, error = chapter.status, chapter.error
    if chapter_status == ChapterStatus.GENERATING and not _working(story):
        chapter_status, error = ChapterStatus.FAILED, error or "Interrupted. Try again."
    segments = [Segment(**s) for s in chapter.segments or []]
    return ChapterOut(
        id=chapter.id,
        number=chapter.number,
        title=chapter.title,
        translation_title=chapter.translation_title,
        direction=chapter.direction,
        translation=chapter.translation,
        segments=segments,
        summary=chapter.summary,
        status=chapter_status,
        error=error,
        document_id=chapter.document_id,
        unknown_count=sum(1 for s in segments if s.k in ("unk", "amb")),
    )


def story_out(story: Story) -> StoryOut:
    story_status = story.status
    if story_status == StoryStatus.PLANNING and not _working(story):
        story_status = StoryStatus.FAILED
    return StoryOut(
        id=story.id,
        language_id=story.language_id,
        translation_language_id=story.translation_language_id,
        title=story.title,
        idea=story.idea,
        settings=StorySettings(**(story.settings or {})),
        outline=story.outline or [],
        sheet=story.sheet,
        corrections=story.corrections or [],
        status=story_status,
        job_error=story.job_error
        or ("Interrupted. Try again." if story_status != story.status else None),
        working=_working(story),
        chapters=[chapter_out(c, story) for c in story.chapters],
        created_at=story.created_at,
        updated_at=story.updated_at,
    )


def list_stories(db: Session, user: User, language_id: UUID) -> list[StoryListItem]:
    require_language_edit_permission(db, user, language_id)
    stories = (
        db.query(Story)
        .filter(Story.language_id == language_id, Story.created_by_id == user.id)
        .order_by(Story.updated_at.desc())
        .all()
    )
    return [
        StoryListItem(
            id=s.id,
            title=s.title,
            idea=s.idea,
            status=s.status,
            working=_working(s),
            chapters_accepted=sum(1 for c in s.chapters if c.status == ChapterStatus.ACCEPTED),
            chapters_planned=len(s.outline or [])
            or StorySettings(**(s.settings or {})).chapter_count,
            updated_at=s.updated_at,
        )
        for s in stories
    ]


def _start_job(story: Story) -> None:
    if _working(story):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The AI is still working on this story. Wait a moment.",
        )
    story.job_started_at = _now()
    story.job_error = None


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------

SYSTEM_PROMPT = """\
You write entertaining stories for native speakers of a small, endangered \
language, to be read and corrected by a native-speaking editor. Write the \
story language the way its speakers commonly write it (for Bavarian: the \
usual German-based dialect spelling, e.g. "I hob an Hund") — a separate tool \
converts it to the language's standard orthography, so do not invent special \
spellings. Use genuine vocabulary of the language, not the national standard \
language, wherever a native word exists; dialogue should sound like real \
speakers. Keep the tone, length and audience you are given. Answer only with \
the requested JSON."""

IDEA_SCHEMA = {
    "type": "object",
    "properties": {"idea": {"type": "string"}},
    "required": ["idea"],
    "additionalProperties": False,
}
PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "outline": {"type": "array", "items": {"type": "string"}},
        "sheet": {"type": "string"},
    },
    "required": ["title", "outline", "sheet"],
    "additionalProperties": False,
}
CHAPTER_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "text": {"type": "string"},
        "translation_title": {"type": "string"},
        "translation": {"type": "string"},
    },
    "required": ["title", "text", "translation_title", "translation"],
    "additionalProperties": False,
}
RECAP_SCHEMA = {
    "type": "object",
    "properties": {"summary": {"type": "string"}, "sheet": {"type": "string"}},
    "required": ["summary", "sheet"],
    "additionalProperties": False,
}


def _settings_lines(settings: StorySettings) -> str:
    lines = [
        f"- Chapters: {settings.chapter_count}, about {settings.chapter_words} words each",
    ]
    if settings.genre:
        lines.append(f"- Genre: {settings.genre}")
    if settings.audience:
        lines.append(f"- Audience: {settings.audience}")
    if settings.setting:
        lines.append(f"- Setting / region: {settings.setting}")
    return "\n".join(lines)


def _idea_prompt(language: Language, translation: Language | None, data: StoryIdeaRequest) -> str:
    seed = (data.idea or "").strip()
    return "\n".join(
        [
            f"Suggest an idea for a short story in {language.name}.",
            _settings_lines(data.settings),
            f"Build on this: {seed}" if seed else "Surprise the editor.",
            "",
            f"Write the idea as 2-4 sentences in {translation.name if translation else 'English'}: "
            "who, where, what goes wrong, what tone.",
        ]
    )


def _plan_prompt(story: Story) -> str:
    settings = StorySettings(**(story.settings or {}))
    translation = story.translation_language.name if story.translation_language else "English"
    return "\n".join(
        [
            f"Plan a story in {story.language.name}.",
            f"Idea: {story.idea}",
            _settings_lines(settings),
            "",
            f"- title: the story's title in {story.language.name} (common spelling)",
            f"- outline: exactly {settings.chapter_count} items, one or two sentences each "
            f"in {translation}, so the story builds to a real ending",
            f"- sheet: in {translation}, short lines for the main characters, places, "
            "facts established and open threads",
        ]
    )


def _corrections_block(story: Story) -> list[str]:
    corrections = story.corrections or []
    if not corrections:
        return []
    pairs = ", ".join(f"{c['ai']} → {c['standard']}" for c in corrections[-80:])
    return [
        "The editor corrected these words before; write them the corrected way: " + pairs,
        "",
    ]


def _chapter_prompt(story: Story, chapter: StoryChapter) -> str:
    settings = StorySettings(**(story.settings or {}))
    translation = story.translation_language.name if story.translation_language else "English"
    outline = story.outline or []
    plan = outline[chapter.number - 1] if chapter.number <= len(outline) else "(beyond the plan)"
    earlier = [c for c in story.chapters if c.number < chapter.number]
    lines = [
        f"Write chapter {chapter.number} of {max(len(outline), chapter.number)} of the "
        f"{story.language.name} story “{story.title or ''}”.",
        f"Idea: {story.idea}",
        _settings_lines(settings),
        "",
        "Outline:",
        *[f"{i}. {line}" for i, line in enumerate(outline, start=1)],
        "",
        f"This chapter: {plan}",
    ]
    if chapter.direction:
        lines.append(f"The editor's direction for this chapter: {chapter.direction}")
    if story.sheet:
        lines += ["", "Story sheet:", story.sheet]
    recaps = [f"{c.number}. {c.summary}" for c in earlier if c.summary]
    if recaps:
        lines += ["", "Earlier chapters:", *recaps]
    if earlier:
        last = earlier[-1]
        lines += [
            "",
            f"The previous chapter as the editor corrected it ({story.language.name}):",
            segments_text(last.segments or []),
        ]
    lines += [""]
    lines += _corrections_block(story)
    lines += [
        f"- title: the chapter title in {story.language.name}",
        f"- text: the chapter in {story.language.name}, about {settings.chapter_words} words, "
        "paragraphs separated by a blank line",
        f"- translation_title, translation: the same in {translation}, paragraph for paragraph",
    ]
    return "\n".join(lines)


def _recap_prompt(story: Story, chapter: StoryChapter) -> str:
    translation = story.translation_language.name if story.translation_language else "English"
    return "\n".join(
        [
            f"Chapter {chapter.number} of “{story.title or ''}” is final.",
            "",
            f"Chapter ({translation}): {chapter.translation or ''}",
            "",
            "Story sheet so far:",
            story.sheet or "(empty)",
            "",
            f"- summary: 2-3 sentences in {translation} recapping what happened",
            f"- sheet: the story sheet updated with this chapter, in {translation}, "
            "same short-line format; keep what still matters, drop what's resolved",
        ]
    )


def _ask(prompt: str, schema: dict, *, long: bool) -> dict:
    return claude_cli.ask_json(
        prompt,
        system=SYSTEM_PROMPT,
        schema=schema,
        model=app_settings.AI_STORY_MODEL if long else None,
        timeout=app_settings.AI_STORY_TIMEOUT if long else None,
    )


def _clean(value: object, limit: int | None = None) -> str:
    text = str(value or "").strip()
    return text[:limit] if limit else text


# ---------------------------------------------------------------------------
# Story lifecycle
# ---------------------------------------------------------------------------


def _languages(db: Session, language_id: UUID, translation_id: UUID | None):
    language = db.get(Language, language_id)
    if language is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Language not found")
    translation = db.get(Language, translation_id) if translation_id else None
    if translation_id and (translation is None or translation_id == language_id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Pick another language for the translation",
        )
    return language, translation


def suggest_idea(db: Session, user: User, data: StoryIdeaRequest) -> str:
    require_language_edit_permission(db, user, data.language_id)
    language, translation = _languages(db, data.language_id, data.translation_language_id)
    try:
        answer = _ask(_idea_prompt(language, translation, data), IDEA_SCHEMA, long=False)
    except claude_cli.ClaudeUnavailableError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc))
    return _clean(answer.get("idea"), 4000)


def create_story(db: Session, user: User, data: StoryCreate) -> Story:
    """Create the story and start planning it (the caller runs the job)."""
    require_language_edit_permission(db, user, data.language_id)
    _languages(db, data.language_id, data.translation_language_id)
    story = Story(
        language_id=data.language_id,
        translation_language_id=data.translation_language_id,
        created_by_id=user.id,
        idea=data.idea.strip(),
        settings=data.settings.model_dump(),
        outline=[],
        corrections=[],
        status=StoryStatus.PLANNING,
        job_started_at=_now(),
    )
    db.add(story)
    db.commit()
    db.refresh(story)
    return story


def replan(db: Session, user: User, story: Story) -> Story:
    """Write a new outline (before any chapter is accepted)."""
    if any(c.status == ChapterStatus.ACCEPTED for c in story.chapters):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Chapters are already accepted; edit the outline instead",
        )
    _start_job(story)
    story.status = StoryStatus.PLANNING
    db.commit()
    return story


def update_story(db: Session, story: Story, data: StoryUpdate) -> Story:
    changes = data.model_dump(exclude_unset=True)
    if "outline" in changes:
        story.outline = [line.strip() for line in changes.pop("outline") or [] if line.strip()]
    if "settings" in changes:
        story.settings = data.settings.model_dump()
        changes.pop("settings")
    for field, value in changes.items():
        setattr(story, field, value.strip() if isinstance(value, str) else value)
    db.commit()
    db.refresh(story)
    return story


def _open_chapter(story: Story) -> StoryChapter | None:
    return next(
        (c for c in story.chapters if c.status != ChapterStatus.ACCEPTED),
        None,
    )


def start_chapter(db: Session, story: Story, direction: str | None) -> StoryChapter:
    """Queue the next chapter (the caller runs the job)."""
    if story.status != StoryStatus.READY:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Plan the story first")
    if _open_chapter(story) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Accept or regenerate the current chapter first",
        )
    _start_job(story)
    chapter = StoryChapter(
        story_id=story.id,
        number=len(story.chapters) + 1,
        direction=(direction or "").strip() or None,
        segments=[],
        status=ChapterStatus.GENERATING,
    )
    db.add(chapter)
    db.commit()
    db.refresh(story)
    return chapter


def regenerate_chapter(
    db: Session, story: Story, chapter: StoryChapter, direction: str | None
) -> StoryChapter:
    if chapter.status == ChapterStatus.ACCEPTED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="This chapter is already accepted"
        )
    _start_job(story)
    chapter.status = ChapterStatus.GENERATING
    chapter.error = None
    if direction is not None:
        chapter.direction = direction.strip() or None
    db.commit()
    return chapter


def _require_draft(chapter: StoryChapter) -> None:
    if chapter.status != ChapterStatus.DRAFT:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Only a draft chapter can be edited"
        )


def update_chapter(db: Session, chapter: StoryChapter, changes: dict) -> StoryChapter:
    _require_draft(chapter)
    for field, value in changes.items():
        setattr(chapter, field, value.strip() if isinstance(value, str) else value)
    db.commit()
    return chapter


def edit_span(
    db: Session, story: Story, chapter: StoryChapter, start: int, end: int, text: str
) -> StoryChapter:
    """Replace segments [start, end) with `text`, mapped like the AI's."""
    _require_draft(chapter)
    segments = list(chapter.segments or [])
    if not start <= end <= len(segments):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Bad text range")
    mapper = SpellingMapper(db, story.language_id)
    fresh = build_segments(text, mapper, before=segments_text(segments[:start]))
    chapter.segments = segments[:start] + fresh + segments[end:]
    db.commit()
    return chapter


def _remember(db: Session, user: User, form, spelling: str) -> None:
    """Teach the mapper: `spelling` is a common way to write `form`."""
    if fold_for_match(spelling) == fold_for_match(form.form):
        return
    exists = (
        db.query(SpellingVariant.id)
        .filter(
            SpellingVariant.word_form_id == form.id,
            SpellingVariant.normalized == fold_for_match(spelling),
        )
        .first()
    )
    if exists is None:
        db.add(
            SpellingVariant(
                word_form_id=form.id, variant=spelling, note=MAPPING_NOTE, created_by_id=user.id
            )
        )
        db.flush()


def correct_word(
    db: Session,
    user: User,
    story: Story,
    chapter: StoryChapter,
    index: int,
    answer: WordCorrection,
) -> StoryChapter:
    """Set one word's standard spelling, everywhere the AI wrote it the same
    way in this chapter. Optionally adds the word to the dictionary (published:
    only editors write stories) and teaches the mapper the AI's spelling."""
    _require_draft(chapter)
    segments = [dict(s) for s in chapter.segments or []]
    if not 0 <= index < len(segments) or segments[index]["k"] not in WORD_KINDS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Not a word")
    standard = answer.standard.strip()
    if not standard or "\n" in standard:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Enter one spelling")
    seen = segments[index].get("ai") or segments[index]["t"]
    language_id = story.language_id

    form = contribute_service._live_form(db, language_id, standard)
    if form is not None and form.lexeme.status != LexemeStatus.PUBLISHED:
        form = None
    if form is None and answer.add_word:
        lemma = (answer.lemma or "").strip() or standard
        lexeme = contribute_service._live_lexeme(db, language_id, lemma)
        if lexeme is None:
            lexeme = lexeme_service.create_lexeme(
                db,
                LexemeCreate(
                    language_id=language_id,
                    lemma=lemma,
                    source=f"Story “{story.title or ''}”",
                    lemma_form=WordFormCreateNested(form=lemma),
                ),
                creator_id=user.id,
                status=LexemeStatus.PUBLISHED,
            )
            gloss = (answer.gloss or "").strip()
            if gloss and story.translation_language_id:
                contribute_service._add_glosses(
                    db, lexeme, story.translation_language_id, gloss, user.id, publish=True
                )
        if fold_for_match(lemma) != fold_for_match(standard):
            lexeme_service.create_word_form(
                db,
                WordFormCreate(lexeme_id=lexeme.id, form=standard),
            )
        form = contribute_service._live_form(db, language_id, standard)
    if answer.remember and form is not None:
        _remember(db, user, form, seen)

    corrections = [
        c for c in story.corrections or [] if fold_for_match(c["ai"]) != fold_for_match(seen)
    ]
    if fold_for_match(seen) != fold_for_match(standard):
        corrections.append({"ai": seen, "standard": standard})
    story.corrections = corrections

    kind = "std" if form is not None else "fix"
    written = ""
    for segment in segments:
        if segment["k"] in WORD_KINDS and fold_for_match(segment.get("ai") or "") == fold_for_match(
            seen
        ):
            segment["t"] = _cased(standard, _starts_sentence(written))
            segment["k"] = kind
            segment.pop("c", None)
        written += segment["t"]
    chapter.segments = segments
    db.commit()
    return chapter


def accept_chapter(
    db: Session,
    user: User,
    story: Story,
    chapter: StoryChapter,
    write_next: bool,
    next_direction: str | None,
) -> StoryChapter | None:
    """Save the chapter as a Document (text + translation, both
    `ai_generated`) and queue the recap — plus the next chapter when
    `write_next` and the story isn't finished. Returns that next chapter."""
    _require_draft(chapter)
    content = segments_text(chapter.segments or []).strip()
    if not content:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="The chapter is empty")
    _start_job(story)

    # The Origin line already says "written by AI"; the source says which
    # story and chapter, and who corrected it.
    credit = f"Story “{story.title or ''}”, chapter {chapter.number}, corrected by {user.username}"
    prefix = f"{story.title}: " if story.title else ""
    document = Document(created_by_id=user.id)
    db.add(document)
    db.flush()
    original = Text(
        title=(prefix + (chapter.title or str(chapter.number)))[:500],
        content=content,
        document_type=DocumentType.STORY,
        language_id=story.language_id,
        document_id=document.id,
        is_primary=True,
        source=credit,
        ai_generated=True,
        status=TextStatus.PUBLISHED,
        created_by_id=user.id,
    )
    db.add(original)
    if story.translation_language_id and (chapter.translation or "").strip():
        db.add(
            Text(
                title=(chapter.translation_title or chapter.title or str(chapter.number))[:500],
                content=chapter.translation.strip(),
                document_type=DocumentType.STORY,
                language_id=story.translation_language_id,
                document_id=document.id,
                is_primary=False,
                source=credit,
                ai_generated=True,
                status=TextStatus.PUBLISHED,
                created_by_id=user.id,
            )
        )
    db.flush()
    suggest_links_for_text(db, original, creator_id=user.id)

    chapter.status = ChapterStatus.ACCEPTED
    chapter.document_id = document.id
    following = None
    planned = len(story.outline or []) or StorySettings(**(story.settings or {})).chapter_count
    if write_next and chapter.number < planned:
        following = StoryChapter(
            story_id=story.id,
            number=chapter.number + 1,
            direction=(next_direction or "").strip() or None,
            segments=[],
            status=ChapterStatus.GENERATING,
        )
        db.add(following)
    db.commit()
    return following


# ---------------------------------------------------------------------------
# Background jobs
# ---------------------------------------------------------------------------


def run_job(kind: str, story_id: UUID, chapter_id: UUID | None = None) -> None:
    """Run one slow AI step in its own session: "plan", "chapter" (write
    `chapter_id`) or "accepted" (recap `chapter_id`, then write the chapter
    queued after it, if any). Failures are stored on the story/chapter."""
    db = session_factory()
    try:
        story = db.get(Story, story_id)
        if story is None:
            return
        try:
            if kind == "plan":
                _plan(db, story)
            elif kind == "chapter":
                _write(db, story, db.get(StoryChapter, chapter_id))
            elif kind == "accepted":
                accepted = db.get(StoryChapter, chapter_id)
                _recap(story, accepted)
                db.commit()
                queued = next(
                    (
                        c
                        for c in story.chapters
                        if c.number == accepted.number + 1 and c.status == ChapterStatus.GENERATING
                    ),
                    None,
                )
                if queued is not None:
                    _write(db, story, queued)
        except claude_cli.ClaudeUnavailableError as exc:
            _fail(story, kind, chapter_id, str(exc))
        except Exception:  # noqa: BLE001 - a job must never die silently
            logger.exception("Story job %s failed for %s", kind, story_id)
            _fail(story, kind, chapter_id, "Something went wrong. Try again.")
        story.job_started_at = None
        db.commit()
    finally:
        db.close()


def _fail(story: Story, kind: str, chapter_id: UUID | None, message: str) -> None:
    if kind == "plan":
        story.status = StoryStatus.FAILED
        story.job_error = message
        return
    for chapter in story.chapters:
        if chapter.status == ChapterStatus.GENERATING:
            chapter.status = ChapterStatus.FAILED
            chapter.error = message
    if kind == "accepted":
        story.job_error = message


def _plan(db: Session, story: Story) -> None:
    answer = _ask(_plan_prompt(story), PLAN_SCHEMA, long=True)
    title = _clean(answer.get("title"), 500)
    if title:  # the title goes through the mapper like the chapters
        title = segments_text(build_segments(title, SpellingMapper(db, story.language_id)))
    story.title = title or None
    story.outline = [_clean(line) for line in answer.get("outline") or [] if _clean(line)]
    story.sheet = _clean(answer.get("sheet"), 8000) or None
    story.status = StoryStatus.READY
    story.job_error = None


def _write(db: Session, story: Story, chapter: StoryChapter) -> None:
    answer = _ask(_chapter_prompt(story, chapter), CHAPTER_SCHEMA, long=True)
    text = _clean(answer.get("text"))
    if not text:
        raise claude_cli.ClaudeUnavailableError("The AI returned an empty chapter")
    mapper = SpellingMapper(db, story.language_id)
    chapter.ai_text = text
    chapter.title = _clean(answer.get("title"), 500) or None
    chapter.translation_title = _clean(answer.get("translation_title"), 500) or None
    chapter.translation = _clean(answer.get("translation")) or None
    chapter.segments = build_segments(re.sub(r"\n{3,}", "\n\n", text), mapper)
    if chapter.title:
        title_segments = build_segments(chapter.title, mapper)
        chapter.title = segments_text(title_segments)
    chapter.status = ChapterStatus.DRAFT
    chapter.error = None


def _recap(story: Story, chapter: StoryChapter) -> None:
    answer = _ask(_recap_prompt(story, chapter), RECAP_SCHEMA, long=False)
    chapter.summary = _clean(answer.get("summary"), 2000) or None
    sheet = _clean(answer.get("sheet"), 8000)
    if sheet:
        story.sheet = sheet
