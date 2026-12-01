"""
Audio listing + upload endpoints.

Audio recordings attach to WordForms (pronunciation varies per surface form,
not per dictionary headword). Listing is public; upload requires auth.
"""

from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.models.audio import Audio
from app.models.language import Language
from app.models.text import Text
from app.models.user import User
from app.models.word import WordForm, word_form_audio
from app.services.auth_service import require_language_edit_permission
from app.utils.file_storage import StorageError, delete_blob, store_audio

router = APIRouter()


class AudioListItem(BaseModel):
    id: UUID
    file_path: str
    file_size: int | None
    duration: int | None
    mime_type: str | None
    language_id: UUID | None = None
    text_id: UUID | None = None
    text_title: str | None = None  # the text this recording narrates
    linked_forms: list[str] = []  # word forms this recording pronounces
    transcript_ipa: str | None = None
    transcript: str | None = None
    uploaded_by_id: UUID
    uploader_username: str | None
    created_at: str
    word_count: int


def _to_items(db: Session, audios: list[Audio]) -> list[AudioListItem]:
    """List items for a page of recordings, in a fixed number of queries."""
    if not audios:
        return []
    audio_ids = [a.id for a in audios]
    users = {
        u.id: u.username
        for u in db.query(User).filter(User.id.in_({a.uploaded_by_id for a in audios})).all()
    }
    forms: dict[UUID, list[str]] = {}
    for audio_id, form in (
        db.query(word_form_audio.c.audio_id, WordForm.form)
        .join(WordForm, WordForm.id == word_form_audio.c.word_form_id)
        .filter(word_form_audio.c.audio_id.in_(audio_ids))
        .all()
    ):
        forms.setdefault(audio_id, []).append(form)
    text_ids = {a.text_id for a in audios if a.text_id}
    titles = (
        dict(db.query(Text.id, Text.title).filter(Text.id.in_(text_ids)).all()) if text_ids else {}
    )
    return [
        AudioListItem(
            id=a.id,
            file_path=a.file_path,
            file_size=a.file_size,
            duration=a.duration,
            mime_type=a.mime_type,
            language_id=a.language_id,
            text_id=a.text_id,
            text_title=titles.get(a.text_id),
            linked_forms=sorted(forms.get(a.id, [])),
            transcript_ipa=a.transcript_ipa,
            transcript=a.transcript,
            uploaded_by_id=a.uploaded_by_id,
            uploader_username=users.get(a.uploaded_by_id),
            created_at=a.created_at.isoformat(),
            word_count=len(forms.get(a.id, [])),
        )
        for a in audios
    ]


def _audio_language_id(db: Session, audio: Audio) -> UUID | None:
    """The language a recording is in: its own, else its narrated text's,
    else the language of a word form it pronounces."""
    if audio.language_id:
        return audio.language_id
    if audio.text_id:
        text = db.query(Text).filter(Text.id == audio.text_id).first()
        if text and text.language_id:
            return text.language_id
    form = (
        db.query(WordForm)
        .join(word_form_audio, word_form_audio.c.word_form_id == WordForm.id)
        .filter(word_form_audio.c.audio_id == audio.id)
        .first()
    )
    return form.lexeme.language_id if form else None


class AudioStats(BaseModel):
    count: int
    total_seconds: int  # sum of known durations
    without_duration: int  # recordings whose length isn't known


@router.get("/stats", response_model=AudioStats)
def audio_stats(
    language_id: UUID | None = Query(None, description="Only recordings in this language"),
    db: Session = Depends(get_db),
) -> AudioStats:
    """How many recordings there are and how much audio they add up to."""
    query = db.query(
        func.count(Audio.id),
        func.coalesce(func.sum(Audio.duration), 0),
        func.count(Audio.id).filter(Audio.duration.is_(None)),
    )
    if language_id is not None:
        query = query.filter(Audio.language_id == language_id)
    count, total, unknown = query.one()
    return AudioStats(count=count, total_seconds=int(total), without_duration=unknown)


@router.get("/", response_model=list[AudioListItem])
def list_audio(
    language_id: UUID | None = Query(
        None, description="Optional filter — only recordings in this language"
    ),
    skip: int = 0,
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> list[AudioListItem]:
    query = db.query(Audio).order_by(Audio.created_at.desc())
    if language_id is not None:
        query = query.filter(Audio.language_id == language_id)
    return _to_items(db, query.offset(skip).limit(limit).all())


class AudioResponse(BaseModel):
    """Shape returned by the upload endpoint."""

    id: UUID
    file_path: str
    file_size: int | None
    duration: int | None
    mime_type: str | None
    word_form_id: UUID | None
    text_id: UUID | None = None
    language_id: UUID | None = None
    transcript_ipa: str | None = None
    transcript: str | None = None


@router.post(
    "/upload",
    response_model=AudioResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_audio(
    file: UploadFile = File(..., description="Audio blob (webm/ogg/mp3/wav/flac/m4a)"),
    word_form_id: UUID | None = Form(
        None, description="If provided, the new audio is also linked to this WordForm."
    ),
    text_id: UUID | None = Form(
        None, description="If provided, the new audio is a narration of this Text."
    ),
    language_id: UUID | None = Form(
        None, description="Language of a standalone recording (else taken from the attachment)."
    ),
    transcript_ipa: str | None = Form(None, description="Reviewed IPA transcription."),
    transcript: str | None = Form(None, description="Reviewed standard-spelling transcript."),
    duration: int | None = Form(None, description="Optional recorded duration in whole seconds."),
    is_primary: bool = Form(False, description="Mark as the canonical recording for the form."),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AudioResponse:
    """Accept a multipart upload, persist it, and optionally attach it.

    Attach targets: a WordForm (pronunciation) or a Text (narration) — at
    most one. With neither, the row is standalone for later linking. Either
    way upload + attach is a single round-trip so the frontend can
    record-and-attach with one button.
    """
    if word_form_id is not None and text_id is not None:
        raise HTTPException(
            status_code=400,
            detail="Attach audio to a word form or a text, not both",
        )

    narrated_text: Text | None = None
    if text_id is not None:
        narrated_text = db.query(Text).filter(Text.id == text_id).first()
        if narrated_text is None:
            raise HTTPException(status_code=404, detail="Text not found")
        require_language_edit_permission(db, current_user, narrated_text.language_id)

    form: WordForm | None = None
    if word_form_id is not None:
        form = db.query(WordForm).filter(WordForm.id == word_form_id).first()
        if form is None:
            raise HTTPException(status_code=404, detail="WordForm not found")
        require_language_edit_permission(db, current_user, form.lexeme.language_id)

    if narrated_text is not None:
        language_id = narrated_text.language_id
    elif form is not None:
        language_id = form.lexeme.language_id
    elif language_id is not None:
        # A standalone recording goes into a language's archive: same right
        # as attaching one to that language's words.
        if db.query(Language).filter(Language.id == language_id).first() is None:
            raise HTTPException(status_code=404, detail="Language not found")
        require_language_edit_permission(db, current_user, language_id)

    raw = await file.read()
    try:
        url_path, size = store_audio(
            raw_bytes=raw,
            mime_type=file.content_type or "application/octet-stream",
            original_filename=file.filename,
        )
    except StorageError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    audio = Audio(
        file_path=url_path,
        file_size=size,
        mime_type=file.content_type,
        duration=duration,
        text_id=text_id,
        language_id=language_id,
        transcript_ipa=transcript_ipa or None,
        transcript=transcript or None,
        uploaded_by_id=current_user.id,
    )
    db.add(audio)
    db.flush()  # so audio.id exists for the association row

    if form is not None:
        db.execute(
            word_form_audio.insert().values(
                word_form_id=word_form_id,
                audio_id=audio.id,
                is_primary=is_primary,
                created_at=datetime.now(UTC),
            )
        )

    db.commit()
    db.refresh(audio)
    return AudioResponse(
        id=audio.id,
        file_path=audio.file_path,
        file_size=audio.file_size,
        duration=audio.duration,
        mime_type=audio.mime_type,
        word_form_id=word_form_id,
        text_id=text_id,
        language_id=audio.language_id,
        transcript_ipa=audio.transcript_ipa,
        transcript=audio.transcript,
    )


@router.get("/by-form/{form_id}", response_model=list[AudioListItem])
def list_form_audio(
    form_id: UUID,
    db: Session = Depends(get_db),
) -> list[AudioListItem]:
    """List all audio recordings attached to a specific WordForm."""
    audios = (
        db.query(Audio)
        .join(word_form_audio, word_form_audio.c.audio_id == Audio.id)
        .filter(word_form_audio.c.word_form_id == form_id)
        .order_by(Audio.created_at.desc())
        .all()
    )
    return _to_items(db, audios)


@router.get("/by-text/{text_id}", response_model=list[AudioListItem])
def list_text_audio(
    text_id: UUID,
    db: Session = Depends(get_db),
) -> list[AudioListItem]:
    """List narration recordings attached to a specific Text (newest first)."""
    audios = (
        db.query(Audio).filter(Audio.text_id == text_id).order_by(Audio.created_at.desc()).all()
    )
    return _to_items(db, audios)


class TranscriptUpdate(BaseModel):
    transcript_ipa: str | None = Field(None, max_length=2000)
    transcript: str | None = Field(None, max_length=2000)


@router.put("/{audio_id}/transcript", response_model=AudioListItem)
def save_transcript(
    audio_id: UUID,
    data: TranscriptUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AudioListItem:
    """Store a recording's reviewed transcription. Editors of its language
    may do this; a recording without a language only by its uploader."""
    audio = db.query(Audio).filter(Audio.id == audio_id).first()
    if audio is None:
        raise HTTPException(status_code=404, detail="Audio not found")
    language_id = _audio_language_id(db, audio)
    if language_id is not None:
        require_language_edit_permission(db, current_user, language_id)
    elif audio.uploaded_by_id != current_user.id and not current_user.is_superuser:
        raise HTTPException(status_code=403, detail="Not allowed to edit this audio")
    audio.transcript_ipa = (data.transcript_ipa or "").strip() or None
    audio.transcript = (data.transcript or "").strip() or None
    db.commit()
    db.refresh(audio)
    return _to_items(db, [audio])[0]


@router.delete("/{audio_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_audio(
    audio_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Delete an audio recording (only the uploader or an admin can do this)."""
    audio = db.query(Audio).filter(Audio.id == audio_id).first()
    if audio is None:
        raise HTTPException(status_code=404, detail="Audio not found")
    if audio.uploaded_by_id != current_user.id and not current_user.is_superuser:
        raise HTTPException(status_code=403, detail="Not allowed to delete this audio")
    # Drop association rows first (no cascade declared here).
    db.execute(word_form_audio.delete().where(word_form_audio.c.audio_id == audio_id))
    file_path = audio.file_path
    db.delete(audio)
    db.commit()
    # Blob cleanup after the row is gone; best-effort by design — an
    # already-missing file must not resurrect the DB row.
    delete_blob(file_path)
    return None
