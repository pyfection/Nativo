"""
Tests for the Audio page's archive: standalone recordings, transcripts, stats.

The contract under test:
- A standalone recording is saved into a language's archive with the same
  right as attaching audio to that language's words, and keeps its reviewed
  transcript. Attached recordings take their language from the attachment.
- The language listing returns standalone, word and narration recordings,
  with what each is linked to.
- Saving a transcript needs edit rights on the recording's language.
- Stats count recordings and add up their known durations.
- A stored recording can be transcribed by id, in its own language.
"""

import io
import os
import uuid
from datetime import UTC, datetime

import pytest

os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ.setdefault("SECRET_KEY", "test-secret-key")

sqlalchemy = pytest.importorskip("sqlalchemy")
from app.api.v1.endpoints.audio import (  # noqa: E402
    TranscriptUpdate,
    audio_stats,
    list_audio,
    save_transcript,
    upload_audio,
)
from app.api.v1.endpoints.transcribe import transcribe_stored_audio  # noqa: E402
from app.database import Base  # noqa: E402
from app.models.audio import Audio  # noqa: E402
from app.models.language import Language  # noqa: E402
from app.models.text import DocumentType, Text  # noqa: E402
from app.models.user import User, UserRole  # noqa: E402
from app.models.user_language import ProficiencyLevel, UserLanguage  # noqa: E402
from app.models.word import Lexeme, LexemeStatus, WordForm  # noqa: E402
from app.services import transcription_service  # noqa: E402
from app.utils import file_storage  # noqa: E402
from fastapi import HTTPException, UploadFile  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import Session, sessionmaker  # noqa: E402
from starlette.datastructures import Headers  # noqa: E402
from starlette.requests import Request  # noqa: E402

engine = create_engine("sqlite:///:memory:", future=True)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)


@pytest.fixture(autouse=True)
def database_schema():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)


@pytest.fixture(autouse=True)
def local_uploads(tmp_path, monkeypatch):
    monkeypatch.delenv("BUCKET_NAME", raising=False)
    monkeypatch.delenv("S3_BUCKET", raising=False)
    monkeypatch.setattr(file_storage, "UPLOADS_ROOT", tmp_path)
    return tmp_path


@pytest.fixture
def db() -> Session:
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def _now() -> datetime:
    return datetime.now(UTC)


def _user(db: Session) -> User:
    user = User(
        id=uuid.uuid4(),
        email=f"u-{uuid.uuid4().hex[:8]}@example.com",
        username=f"user-{uuid.uuid4().hex[:8]}",
        hashed_password="x",
        role=UserRole.PUBLIC,
        is_active=True,
        created_at=_now(),
        updated_at=_now(),
    )
    db.add(user)
    db.flush()
    return user


def _language(db: Session, name: str = "Bavarian") -> Language:
    lang = Language(id=uuid.uuid4(), name=name, created_at=_now(), updated_at=_now())
    db.add(lang)
    db.flush()
    return lang


def _editor(db: Session, lang: Language) -> User:
    user = _user(db)
    db.add(
        UserLanguage(
            user_id=user.id,
            language_id=lang.id,
            proficiency_level=ProficiencyLevel.NATIVE,
            can_edit=True,
            can_verify=True,
        )
    )
    db.flush()
    return user


def _file(data: bytes = b"opus-bytes") -> UploadFile:
    return UploadFile(
        file=io.BytesIO(data),
        filename="recording.webm",
        headers=Headers({"content-type": "audio/webm"}),
    )


async def _upload(db, user, **kwargs):
    params = dict(
        word_form_id=None,
        text_id=None,
        language_id=None,
        transcript_ipa=None,
        transcript=None,
        duration=None,
        is_primary=False,
    )
    params.update(kwargs)
    return await upload_audio(file=_file(), current_user=user, db=db, **params)


def _request() -> Request:
    """slowapi's decorator needs a real Request even for direct calls."""
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/transcribe/audio/x",
            "headers": [],
            "query_string": b"",
            "client": ("127.0.0.1", 1234),
            "server": ("testserver", 80),
            "scheme": "http",
        }
    )


async def test_standalone_recording_needs_edit_rights_and_keeps_its_transcript(db: Session):
    bar = _language(db)
    editor = _editor(db, bar)
    stranger = _user(db)
    db.commit()

    with pytest.raises(HTTPException) as excinfo:
        await _upload(db, stranger, language_id=bar.id)
    assert excinfo.value.status_code == 403

    saved = await _upload(
        db,
        editor,
        language_id=bar.id,
        transcript_ipa="sɛːrvʊs",
        transcript="Servus",
        duration=2,
    )
    assert saved.language_id == bar.id
    assert (saved.transcript_ipa, saved.transcript) == ("sɛːrvʊs", "Servus")

    listed = list_audio(language_id=bar.id, skip=0, limit=50, db=db)
    assert [a.transcript for a in listed] == ["Servus"]
    # Another language's archive doesn't show it.
    other = _language(db, "English")
    db.commit()
    assert list_audio(language_id=other.id, skip=0, limit=50, db=db) == []


async def test_attached_recordings_take_their_language_and_show_their_link(db: Session):
    bar = _language(db)
    editor = _editor(db, bar)
    lexeme = Lexeme(
        language_id=bar.id, lemma="voat", created_by_id=editor.id, status=LexemeStatus.PUBLISHED
    )
    db.add(lexeme)
    db.flush()
    form = WordForm(lexeme_id=lexeme.id, form="voat", is_lemma=True)
    text = Text(
        title="Lektion 6",
        content="Da Maks hód an hund.",
        document_type=DocumentType.STORY,
        language_id=bar.id,
        created_by_id=editor.id,
    )
    db.add_all([form, text])
    db.commit()

    await _upload(db, editor, word_form_id=form.id)
    await _upload(db, editor, text_id=text.id)

    listed = list_audio(language_id=bar.id, skip=0, limit=50, db=db)
    assert sorted((a.linked_forms, a.text_title) for a in listed) == [
        ([], "Lektion 6"),
        (["voat"], None),
    ]
    assert all(a.language_id == bar.id for a in listed)


async def test_saving_a_transcript_needs_edit_rights(db: Session):
    bar = _language(db)
    editor = _editor(db, bar)
    stranger = _user(db)
    db.commit()
    audio = await _upload(db, editor, language_id=bar.id)

    with pytest.raises(HTTPException) as excinfo:
        save_transcript(audio.id, TranscriptUpdate(transcript="x"), current_user=stranger, db=db)
    assert excinfo.value.status_code == 403

    item = save_transcript(
        audio.id,
        TranscriptUpdate(transcript_ipa=" da hʊnd ", transcript=" Da hund "),
        current_user=editor,
        db=db,
    )
    assert (item.transcript_ipa, item.transcript) == ("da hʊnd", "Da hund")
    # Blank clears it.
    item = save_transcript(
        audio.id, TranscriptUpdate(transcript_ipa="", transcript="  "), current_user=editor, db=db
    )
    assert (item.transcript_ipa, item.transcript) == (None, None)


async def test_stats_count_recordings_and_add_up_durations(db: Session):
    bar = _language(db)
    editor = _editor(db, bar)
    db.commit()
    await _upload(db, editor, language_id=bar.id, duration=3600)
    await _upload(db, editor, language_id=bar.id, duration=125)
    await _upload(db, editor, language_id=bar.id)  # length unknown

    stats = audio_stats(language_id=bar.id, db=db)
    assert (stats.count, stats.total_seconds, stats.without_duration) == (3, 3725, 1)
    empty = audio_stats(language_id=_language(db, "English").id, db=db)
    assert (empty.count, empty.total_seconds, empty.without_duration) == (0, 0, 0)


async def test_transcribe_a_stored_recording(db: Session, monkeypatch):
    bar = _language(db)
    editor = _editor(db, bar)
    db.commit()
    audio = await _upload(db, editor, language_id=bar.id)

    seen = {}

    def fake_transcribe(_db, language_id, data):
        seen.update(language_id=language_id, data=data)
        return {"ipa": "x", "text": "x", "tokens": [], "lexicon_size": 0}

    monkeypatch.setattr(transcription_service, "transcribe_audio", fake_transcribe)
    transcribe_stored_audio(_request(), audio.id, current_user=editor, db=db)
    assert seen == {"language_id": bar.id, "data": b"opus-bytes"}

    # A missing blob is a 404, a recording without a language a 400.
    row = db.query(Audio).filter(Audio.id == audio.id).one()
    file_storage.delete_blob(row.file_path)
    with pytest.raises(HTTPException) as excinfo:
        transcribe_stored_audio(_request(), audio.id, current_user=editor, db=db)
    assert excinfo.value.status_code == 404

    orphan = await _upload(db, editor)
    with pytest.raises(HTTPException) as excinfo:
        transcribe_stored_audio(_request(), orphan.id, current_user=editor, db=db)
    assert excinfo.value.status_code == 400
