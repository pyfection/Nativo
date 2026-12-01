"""
Tests for the AI story generator (services/story_service.py).

The contract under test:
- The mapper turns the AI's common spelling into the standard word by word:
  standard as written, mapped (one candidate), ambiguous (several), unknown.
  Sentence starts are capitalised, nouns lowercased elsewhere, clitics split.
- Only editors of the language write stories, and only their own.
- Background jobs: planning fills title/outline/sheet; a chapter prompt
  carries the outline, sheet, recaps, previous chapter, direction and past
  corrections; failures land on the story/chapter instead of vanishing.
- Correcting a word fixes it everywhere in the chapter, can add the word to
  the dictionary (published, with its meaning) and teaches the mapper, so the
  next chapter maps it.
- Accepting saves a Document (text + translation, ai_generated, auto-linked),
  recaps the chapter, updates the sheet and writes the queued next chapter.
- AI-written texts never count as usage.
"""

import os
import uuid
from datetime import UTC, datetime, timedelta

import pytest

os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ.setdefault("SECRET_KEY", "test-secret-key")

sqlalchemy = pytest.importorskip("sqlalchemy")
from app.database import Base  # noqa: E402
from app.models.document import Document  # noqa: E402
from app.models.language import Language  # noqa: E402
from app.models.story import ChapterStatus, Story, StoryStatus  # noqa: E402
from app.models.text import DocumentType, Text, TextStatus  # noqa: E402
from app.models.text_word_link import TextWordLink  # noqa: E402
from app.models.user import User, UserRole  # noqa: E402
from app.models.user_language import ProficiencyLevel, UserLanguage  # noqa: E402
from app.models.word import Lexeme, LexemeStatus, SpellingVariant, WordForm  # noqa: E402
from app.schemas.story import (  # noqa: E402
    StoryCreate,
    StorySettings,
    StoryUpdate,
    WordCorrection,
)
from app.services import (  # noqa: E402
    contribute_service,
    learning_service,
    lexeme_service,
    story_service,  # noqa: E402
)
from app.services.spelling_service import SpellingMapper  # noqa: E402
from app.utils import claude_cli  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import Session, sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

engine = create_engine(
    "sqlite:///:memory:",
    future=True,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)


@pytest.fixture(autouse=True)
def database_schema(monkeypatch):
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    monkeypatch.setattr(story_service, "session_factory", SessionLocal)
    yield
    Base.metadata.drop_all(bind=engine)


@pytest.fixture
def db() -> Session:
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def _now() -> datetime:
    return datetime.now(UTC)


def _user(db: Session, name: str) -> User:
    user = User(
        id=uuid.uuid4(),
        email=f"{name}@example.com",
        username=name,
        hashed_password="x",
        role=UserRole.PUBLIC,
        is_active=True,
        created_at=_now(),
        updated_at=_now(),
    )
    db.add(user)
    db.flush()
    return user


def _word(db: Session, language: Language, author: User, form: str, *variants: str) -> WordForm:
    lexeme = Lexeme(
        language_id=language.id, lemma=form, created_by_id=author.id, status=LexemeStatus.PUBLISHED
    )
    db.add(lexeme)
    db.flush()
    word_form = WordForm(lexeme_id=lexeme.id, form=form, is_lemma=True)
    db.add(word_form)
    db.flush()
    for variant in variants:
        db.add(SpellingVariant(word_form_id=word_form.id, variant=variant, created_by_id=author.id))
    db.flush()
    return word_form


@pytest.fixture
def world(db: Session):
    bar = Language(id=uuid.uuid4(), name="Bavarian", created_at=_now(), updated_at=_now())
    eng = Language(id=uuid.uuid4(), name="English", created_at=_now(), updated_at=_now())
    db.add_all([bar, eng])
    db.flush()
    editor = _user(db, "editor")
    db.add(
        UserLanguage(
            user_id=editor.id,
            language_id=bar.id,
            proficiency_level=ProficiencyLevel.NATIVE,
            can_edit=True,
            can_verify=True,
        )
    )
    for form, variants in [
        ("da", ()),
        ("maks", ()),
        ("hund", ()),
        ("hód", ("hod",)),
        ("an", ()),
        ("d'", ()),
        ("óim", ("oim",)),
        ("haid", ("heid",)),
        ("heit", ("heid",)),  # two standard words written the same way
    ]:
        _word(db, bar, editor, form, *variants)
    db.commit()
    return bar, eng, editor


class FakeAI:
    """Stands in for the claude CLI: answers by schema, records prompts."""

    def __init__(self, monkeypatch):
        self.prompts: list[str] = []
        self.chapters: list[dict] = []
        self.fail = False
        monkeypatch.setattr(claude_cli, "ask_json", self)

    def __call__(self, prompt, *, system, schema, model=None, timeout=None):
        self.prompts.append(prompt)
        if self.fail:
            raise claude_cli.ClaudeUnavailableError("AI is down")
        keys = set(schema["properties"])
        if keys == {"idea"}:
            return {"idea": "A boy and his dog get lost in the fog."}
        if keys == {"title", "outline", "sheet"}:
            return {
                "title": "Da Hund hod an Nam",
                "outline": ["They set off.", "Fog.", "Home again."],
                "sheet": "Maks: a boy. Belo: his dog.",
            }
        if keys == {"summary", "sheet"}:
            return {"summary": "They set off.", "sheet": "Maks: a boy. Belo: brave dog."}
        return self.chapters.pop(0)


def _story(db, editor, bar, eng, chapters=3) -> Story:
    story = story_service.create_story(
        db,
        editor,
        StoryCreate(
            language_id=bar.id,
            translation_language_id=eng.id,
            idea="Maks and his dog",
            settings=StorySettings(chapter_count=chapters),
        ),
    )
    story_service.run_job("plan", story.id)
    db.expire_all()
    return db.get(Story, story.id)


def _chapter_answer(text: str) -> dict:
    return {
        "title": "Af d'Oim",
        "text": text,
        "translation_title": "Up the pasture",
        "translation": "Maks has a dog.",
    }


# ---------------------------------------------------------------------------
# Mapping
# ---------------------------------------------------------------------------


def test_build_segments_maps_each_word(db: Session, world):
    bar, _eng, _editor = world
    mapper = SpellingMapper(db, bar.id)
    segments = story_service.build_segments(
        "Da Maks hod an Hund. Heid gengan mia af d'Oim.", mapper
    )
    words = [(s["t"], s["k"], s.get("ai")) for s in segments if s["k"] != "sep"]
    assert words == [
        ("Da", "std", "Da"),  # sentence start keeps its capital
        ("maks", "std", "Maks"),  # dictionary case otherwise (it's a test word)
        ("hód", "map", "hod"),
        ("an", "std", "an"),
        ("hund", "std", "Hund"),  # nouns are lowercase in the standard
        ("Haid", "amb", "Heid"),  # haid or heit
        ("gengan", "unk", "gengan"),
        ("mia", "unk", "mia"),
        ("af", "unk", "af"),
        ("d'", "std", "d'"),  # clitic split …
        ("óim", "map", "Oim"),  # … and mapped
    ]
    ambiguous = next(s for s in segments if s["k"] == "amb")
    assert ambiguous["c"] == ["Haid", "Heit"]
    assert story_service.segments_text(segments).startswith("Da maks hód an hund. Haid")


# ---------------------------------------------------------------------------
# Access
# ---------------------------------------------------------------------------


def test_only_editors_write_and_only_their_own(db: Session, world):
    bar, eng, editor = world
    stranger = _user(db, "stranger")
    db.commit()
    data = StoryCreate(language_id=bar.id, translation_language_id=eng.id, idea="x")
    with pytest.raises(HTTPException) as excinfo:
        story_service.create_story(db, stranger, data)
    assert excinfo.value.status_code == 403

    story = story_service.create_story(db, editor, data)
    other_editor = _user(db, "other")
    db.add(
        UserLanguage(
            user_id=other_editor.id,
            language_id=bar.id,
            proficiency_level=ProficiencyLevel.NATIVE,
            can_edit=True,
        )
    )
    db.commit()
    with pytest.raises(HTTPException) as excinfo:
        story_service.get_story(db, other_editor, story.id)
    assert excinfo.value.status_code == 404
    assert story_service.list_stories(db, other_editor, bar.id) == []

    # The translation can't be in the story's own language.
    with pytest.raises(HTTPException):
        story_service.create_story(
            db, editor, StoryCreate(language_id=bar.id, translation_language_id=bar.id, idea="x")
        )


# ---------------------------------------------------------------------------
# Jobs
# ---------------------------------------------------------------------------


def test_planning_and_its_failure(db: Session, world, monkeypatch):
    bar, eng, editor = world
    ai = FakeAI(monkeypatch)
    story = _story(db, editor, bar, eng)
    assert story.status == StoryStatus.READY
    # The title goes through the mapper too.
    assert (story.title, story.outline[1], story.job_started_at) == (
        "Da hund hód an Nam",
        "Fog.",
        None,
    )
    assert story_service.story_out(story).working is False

    ai.fail = True
    failed = story_service.create_story(
        db, editor, StoryCreate(language_id=bar.id, translation_language_id=eng.id, idea="x")
    )
    story_service.run_job("plan", failed.id)
    db.expire_all()
    out = story_service.story_out(db.get(Story, failed.id))
    assert (out.status, out.job_error) == (StoryStatus.FAILED, "AI is down")


def test_chapter_prompt_carries_the_story_so_far(db: Session, world, monkeypatch):
    bar, eng, editor = world
    ai = FakeAI(monkeypatch)
    story = _story(db, editor, bar, eng)
    ai.chapters.append(_chapter_answer("Da Maks hod an Hund."))
    chapter = story_service.start_chapter(db, story, "Belo barks")
    story_service.run_job("chapter", story.id, chapter.id)
    db.expire_all()
    story = db.get(Story, story.id)
    first = story.chapters[0]
    assert first.status == ChapterStatus.DRAFT
    assert first.title == "Af d'óim"  # titles are mapped too
    assert first.ai_text == "Da Maks hod an Hund."
    prompt = ai.prompts[-1]
    assert "Outline:" in prompt and "This chapter: They set off." in prompt
    assert "Belo barks" in prompt and "Maks: a boy." in prompt

    # One open chapter at a time.
    with pytest.raises(HTTPException) as excinfo:
        story_service.start_chapter(db, story, None)
    assert excinfo.value.status_code == 409


def test_a_stale_job_shows_as_failed(db: Session, world, monkeypatch):
    bar, eng, editor = world
    FakeAI(monkeypatch)
    story = _story(db, editor, bar, eng)
    story_service.start_chapter(db, story, None)
    story.job_started_at = story_service._now() - timedelta(hours=1)
    db.commit()
    out = story_service.story_out(story)
    assert out.working is False
    assert out.chapters[0].status == ChapterStatus.FAILED


# ---------------------------------------------------------------------------
# Corrections
# ---------------------------------------------------------------------------


def _draft(db, editor, bar, eng, monkeypatch, text, chapters=3):
    ai = FakeAI(monkeypatch)
    story = _story(db, editor, bar, eng, chapters)
    ai.chapters.append(_chapter_answer(text))
    chapter = story_service.start_chapter(db, story, None)
    story_service.run_job("chapter", story.id, chapter.id)
    db.expire_all()
    story = db.get(Story, story.id)
    return ai, story, story.chapters[0]


def _index(chapter, ai_text):
    return next(i for i, s in enumerate(chapter.segments) if s.get("ai") == ai_text)


def test_correcting_an_unknown_word_teaches_the_dictionary_and_mapper(
    db: Session, world, monkeypatch
):
    bar, eng, editor = world
    ai, story, chapter = _draft(
        db, editor, bar, eng, monkeypatch, "Do kimt a Nebel. Nebel is überall."
    )

    story_service.correct_word(
        db,
        editor,
        story,
        chapter,
        _index(chapter, "Nebel"),
        WordCorrection(standard="nébl", gloss="fog"),
    )
    db.expire_all()
    chapter = db.get(Story, story.id).chapters[0]
    fixed = [s["t"] for s in chapter.segments if s.get("ai") == "Nebel"]
    assert fixed == ["nébl", "Nébl"]  # both places; the second starts a sentence
    assert all(s["k"] == "std" for s in chapter.segments if s.get("ai") == "Nebel")

    lexeme = db.query(Lexeme).filter(Lexeme.lemma == "nébl").one()
    assert lexeme.status == LexemeStatus.PUBLISHED
    assert [t.lemma for t in lexeme_service.list_translations(db, lexeme.id)] == ["fog"]
    assert SpellingMapper(db, bar.id).lookup("Nebel") == ("map", ["nébl"])
    assert db.get(Story, story.id).corrections == [{"ai": "Nebel", "standard": "nébl"}]


def test_corrections_without_dictionary_and_picking_a_candidate(db: Session, world, monkeypatch):
    bar, eng, editor = world
    _ai, story, chapter = _draft(db, editor, bar, eng, monkeypatch, "Heid gengan mia.")

    # Pick one of the ambiguous candidates: a known word, nothing new.
    story_service.correct_word(
        db,
        editor,
        story,
        chapter,
        _index(chapter, "Heid"),
        WordCorrection(standard="haid", remember=False, add_word=False),
    )
    # Fix a word without adding it anywhere: it's just the author's text.
    story_service.correct_word(
        db,
        editor,
        story,
        chapter,
        _index(chapter, "gengan"),
        WordCorrection(standard="génga", remember=False, add_word=False),
    )
    db.expire_all()
    chapter = db.get(Story, story.id).chapters[0]
    kinds = {s["ai"]: (s["t"], s["k"]) for s in chapter.segments if s.get("ai")}
    assert kinds["Heid"] == ("Haid", "std")
    assert kinds["gengan"] == ("génga", "fix")
    assert db.query(Lexeme).filter(Lexeme.lemma == "génga").count() == 0
    assert SpellingMapper(db, bar.id).lookup("gengan") == ("unk", [])


def test_rewriting_a_sentence_maps_the_new_text(db: Session, world, monkeypatch):
    bar, eng, editor = world
    _ai, story, chapter = _draft(db, editor, bar, eng, monkeypatch, "Xyz qrs. Da Hund.")
    end = next(i for i, s in enumerate(chapter.segments) if s["t"].startswith("."))
    story_service.edit_span(db, story, chapter, 0, end, "Da Maks hod an Hund")
    db.expire_all()
    chapter = db.get(Story, story.id).chapters[0]
    assert story_service.segments_text(chapter.segments) == "Da maks hód an hund. Da hund."


# ---------------------------------------------------------------------------
# Accepting
# ---------------------------------------------------------------------------


def test_accepting_saves_a_document_recaps_and_writes_on(db: Session, world, monkeypatch):
    bar, eng, editor = world
    ai, story, chapter = _draft(db, editor, bar, eng, monkeypatch, "Da Maks hod an Hund.")
    ai.chapters.append(_chapter_answer("Da Hund hod an Hund."))

    story_service.accept_chapter(db, editor, story, chapter, True, "Now the fog")
    story_service.run_job("accepted", story.id, chapter.id)
    db.expire_all()
    story = db.get(Story, story.id)
    first, second = story.chapters

    document = db.get(Document, first.document_id)
    texts = {t.language_id: t for t in db.query(Text).filter(Text.document_id == document.id)}
    assert texts[bar.id].content == "Da maks hód an hund."
    assert texts[bar.id].title == "Da hund hód an Nam: Af d'óim"
    assert texts[eng.id].content == "Maks has a dog."
    assert all(t.ai_generated and t.status == TextStatus.PUBLISHED for t in texts.values())
    assert "corrected by editor" in texts[bar.id].source
    assert db.query(TextWordLink).filter(TextWordLink.text_id == texts[bar.id].id).count() > 0

    assert first.summary == "They set off."
    assert story.sheet == "Maks: a boy. Belo: brave dog."
    assert (second.status, second.direction) == (ChapterStatus.DRAFT, "Now the fog")
    prompt = ai.prompts[-1]
    assert "1. They set off." in prompt  # the recap
    assert "Da maks hód an hund." in prompt  # the corrected previous chapter


def test_the_last_chapter_queues_nothing(db: Session, world, monkeypatch):
    bar, eng, editor = world
    _ai, story, chapter = _draft(db, editor, bar, eng, monkeypatch, "Da Hund.", chapters=1)
    story_service.update_story(db, story, StoryUpdate(outline=["Only chapter"]))
    following = story_service.accept_chapter(db, editor, story, chapter, True, None)
    assert following is None


# ---------------------------------------------------------------------------
# AI texts are not usage
# ---------------------------------------------------------------------------


def test_ai_texts_dont_count_as_usage(db: Session, world, monkeypatch):
    bar, eng, editor = world
    ai, story, chapter = _draft(db, editor, bar, eng, monkeypatch, "Da Hund. Quxwort.")
    story_service.accept_chapter(db, editor, story, chapter, False, None)
    story_service.run_job("accepted", story.id, chapter.id)
    db.expire_all()

    tasks = contribute_service.define_word_tasks(db, bar.id, 10, set(), set())
    assert all("Quxwort" not in t.token for t in tasks)

    # A human text with the same word does count.
    human = Text(
        title="Human",
        content="Da Hund. Quxwort.",
        document_type=DocumentType.STORY,
        language_id=bar.id,
        status=TextStatus.PUBLISHED,
        created_by_id=editor.id,
    )
    db.add(human)
    db.commit()
    tasks = contribute_service.define_word_tasks(db, bar.id, 10, set(), set())
    assert any("Quxwort" in t.token for t in tasks)
    assert learning_service._corpus_frequency(db, bar.id) == {}
