"""
AI story generator (editors only): idea → outline → chapters to correct.

Slow AI steps (planning, writing a chapter, the recap after accepting) run in
the background; responses return at once with `working: true` and the page
polls GET /stories/{id}. See services/story_service.py.
"""

from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Request
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.database import get_db
from app.limiter import limiter
from app.models.user import User
from app.schemas.story import (
    ChapterAccept,
    ChapterStart,
    ChapterUpdate,
    SpanEdit,
    StoryCreate,
    StoryIdea,
    StoryIdeaRequest,
    StoryListItem,
    StoryOut,
    StoryUpdate,
    WordCorrection,
)
from app.services import story_service

router = APIRouter()


@router.get("/", response_model=list[StoryListItem])
def list_stories(
    language_id: UUID,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """Your stories in this language."""
    return story_service.list_stories(db, current_user, language_id)


@router.post("/idea", response_model=StoryIdea)
@limiter.limit("20/minute")
def suggest_idea(
    request: Request,
    data: StoryIdeaRequest,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """An AI story idea, optionally built on what the author typed."""
    return StoryIdea(idea=story_service.suggest_idea(db, current_user, data))


@router.post("/", response_model=StoryOut, status_code=201)
def create_story(
    data: StoryCreate,
    background: BackgroundTasks,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """Create a story; the AI plans it in the background."""
    story = story_service.create_story(db, current_user, data)
    background.add_task(story_service.run_job, "plan", story.id)
    return story_service.story_out(story)


@router.get("/{story_id}", response_model=StoryOut)
def get_story(
    story_id: UUID,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    return story_service.story_out(story_service.get_story(db, current_user, story_id))


@router.put("/{story_id}", response_model=StoryOut)
def update_story(
    story_id: UUID,
    data: StoryUpdate,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """Edit the title, idea, outline, story sheet or settings."""
    story = story_service.get_story(db, current_user, story_id)
    return story_service.story_out(story_service.update_story(db, story, data))


@router.post("/{story_id}/plan", response_model=StoryOut)
def replan(
    story_id: UUID,
    background: BackgroundTasks,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """Ask for a new outline (only before a chapter is accepted)."""
    story = story_service.get_story(db, current_user, story_id)
    story_service.replan(db, current_user, story)
    background.add_task(story_service.run_job, "plan", story.id)
    return story_service.story_out(story)


@router.post("/{story_id}/chapters", response_model=StoryOut)
def write_next_chapter(
    story_id: UUID,
    data: ChapterStart,
    background: BackgroundTasks,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """Have the AI write the next chapter."""
    story = story_service.get_story(db, current_user, story_id)
    chapter = story_service.start_chapter(db, story, data.direction)
    background.add_task(story_service.run_job, "chapter", story.id, chapter.id)
    db.refresh(story)
    return story_service.story_out(story)


@router.post("/{story_id}/chapters/{number}/regenerate", response_model=StoryOut)
def regenerate_chapter(
    story_id: UUID,
    number: int,
    data: ChapterStart,
    background: BackgroundTasks,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """Write the chapter again, with an optional new direction."""
    story = story_service.get_story(db, current_user, story_id)
    chapter = story_service.get_chapter(story, number)
    story_service.regenerate_chapter(db, story, chapter, data.direction)
    background.add_task(story_service.run_job, "chapter", story.id, chapter.id)
    return story_service.story_out(story)


@router.put("/{story_id}/chapters/{number}", response_model=StoryOut)
def update_chapter(
    story_id: UUID,
    number: int,
    data: ChapterUpdate,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """Edit a draft's title or translation."""
    story = story_service.get_story(db, current_user, story_id)
    chapter = story_service.get_chapter(story, number)
    story_service.update_chapter(db, chapter, data.model_dump(exclude_unset=True))
    return story_service.story_out(story)


@router.post("/{story_id}/chapters/{number}/span", response_model=StoryOut)
def edit_span(
    story_id: UUID,
    number: int,
    data: SpanEdit,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """Replace a stretch of the draft (a rewritten sentence)."""
    story = story_service.get_story(db, current_user, story_id)
    chapter = story_service.get_chapter(story, number)
    story_service.edit_span(db, story, chapter, data.start, data.end, data.text)
    return story_service.story_out(story)


@router.post("/{story_id}/chapters/{number}/words/{index}", response_model=StoryOut)
def correct_word(
    story_id: UUID,
    number: int,
    index: int,
    data: WordCorrection,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """Fix one word of the draft (and everywhere the AI wrote it the same way)."""
    story = story_service.get_story(db, current_user, story_id)
    chapter = story_service.get_chapter(story, number)
    story_service.correct_word(db, current_user, story, chapter, index, data)
    return story_service.story_out(story)


@router.post("/{story_id}/chapters/{number}/accept", response_model=StoryOut)
def accept_chapter(
    story_id: UUID,
    number: int,
    data: ChapterAccept,
    background: BackgroundTasks,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """Save the chapter as a document; recap it and (optionally) write the next."""
    story = story_service.get_story(db, current_user, story_id)
    chapter = story_service.get_chapter(story, number)
    story_service.accept_chapter(
        db, current_user, story, chapter, data.write_next, data.next_direction
    )
    background.add_task(story_service.run_job, "accepted", story.id, chapter.id)
    db.refresh(story)
    return story_service.story_out(story)
