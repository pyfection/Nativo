import { useCallback, useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useParams } from 'react-router-dom';

import { Language } from '../App';
import storyService, { Chapter, Segment, Story } from '../services/storyService';
import { languageDisplayName } from '../utils/languageName';
import './Stories.css';

interface StoryEditorProps {
  languages: Language[];
}

const POLL_MS = 3000;
const SENTENCE_END = /[.!?…]|\n/;

const errorText = (err: any, fallback: string) => {
  const detail = err?.response?.data?.detail;
  return typeof detail === 'string' ? detail : fallback;
};

/** [start, end) of the words around `index`, between sentence breaks. */
function sentenceRange(segments: Segment[], index: number): [number, number] {
  let start = index;
  while (start > 0 && !(segments[start - 1].k === 'sep' && SENTENCE_END.test(segments[start - 1].t))) {
    start -= 1;
  }
  let end = index + 1;
  while (end < segments.length && !(segments[end].k === 'sep' && SENTENCE_END.test(segments[end].t))) {
    end += 1;
  }
  return [start, end];
}

/** Segments grouped into paragraphs (blank lines), keeping each index. */
function paragraphs(segments: Segment[]): { index: number; seg: Segment }[][] {
  const out: { index: number; seg: Segment }[][] = [[]];
  segments.forEach((seg, index) => {
    if (seg.k === 'sep' && /\n\s*\n/.test(seg.t)) {
      const [first, ...rest] = seg.t.split(/\n\s*\n/);
      if (first) out[out.length - 1].push({ index, seg: { ...seg, t: first } });
      rest.forEach((part) => {
        out.push([]);
        if (part) out[out.length - 1].push({ index, seg: { ...seg, t: part } });
      });
    } else {
      out[out.length - 1].push({ index, seg });
    }
  });
  return out.filter((p) => p.length > 0);
}

/**
 * One story: its outline and story sheet, the accepted chapters, and the
 * chapter being written or corrected. The AI's slow steps run on the server;
 * this page polls while `story.working`.
 */
export default function StoryEditor({ languages }: StoryEditorProps) {
  const { t } = useTranslation();
  const { storyId } = useParams<{ storyId: string }>();
  const [story, setStory] = useState<Story | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setStory(await storyService.get(storyId!));
    } catch (err) {
      setError(errorText(err, t('stories_page.load_failed')));
    }
  }, [storyId, t]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (!story?.working) return;
    const timer = window.setTimeout(() => void load(), POLL_MS);
    return () => window.clearTimeout(timer);
  }, [story, load]);

  /** Run an action that returns the updated story. */
  const act = async (action: () => Promise<Story>) => {
    setBusy(true);
    setError('');
    try {
      setStory(await action());
    } catch (err) {
      setError(errorText(err, t('stories_page.action_failed')));
    } finally {
      setBusy(false);
    }
  };

  if (!story) {
    return (
      <div className="stories-page">
        {error ? <div className="error-message">{error}</div> : <p className="stories-muted">{t('stories_page.loading')}</p>}
      </div>
    );
  }

  const translationLanguage = languages.find((l) => l.id === story.translation_language_id);
  const translationName = translationLanguage ? languageDisplayName(translationLanguage) : '';
  const accepted = story.chapters.filter((c) => c.status === 'accepted');
  const open = story.chapters.find((c) => c.status !== 'accepted');
  const planned = story.outline.length || story.settings.chapter_count;
  const nextNumber = story.chapters.length + 1;

  return (
    <div className="stories-page">
      <p>
        <Link to="/stories">← {t('stories_page.back')}</Link>
      </p>
      <h1>{story.title || t('stories_page.untitled')}</h1>
      {error && <div className="error-message">{error}</div>}
      {story.job_error && story.status === 'ready' && (
        <div className="error-message">{story.job_error}</div>
      )}

      {story.status === 'planning' && (
        <div className="stories-card stories-working">{t('stories_page.planning_now')}</div>
      )}
      {story.status === 'failed' && (
        <div className="stories-card">
          <p className="error-message">{story.job_error || t('stories_page.ai_failed')}</p>
          <button type="button" className="btn-primary" disabled={busy} onClick={() => act(() => storyService.replan(story.id))}>
            {t('stories_page.try_again')}
          </button>
        </div>
      )}

      {story.status === 'ready' && (
        <OutlinePanel
          // Reset only when the outline itself changes on the server (e.g. the
          // AI updated the sheet), not on every word correction.
          key={JSON.stringify([story.title, story.outline, story.sheet])}
          story={story}
          busy={busy}
          canReplan={accepted.length === 0 && !open}
          defaultOpen={story.chapters.length === 0}
          onSave={(changes) => act(() => storyService.update(story.id, changes))}
          onReplan={() => act(() => storyService.replan(story.id))}
        />
      )}

      {accepted.length > 0 && (
        <section>
          <h2 className="stories-section-title">{t('stories_page.chapters_done')}</h2>
          <ol className="stories-list">
            {accepted.map((chapter) => (
              <li key={chapter.id} className="stories-list-item">
                <span className="stories-list-title">
                  {chapter.number}. {chapter.title}
                </span>
                {chapter.summary && <span className="stories-muted">{chapter.summary}</span>}
                {chapter.document_id && (
                  <Link to={`/documents/${chapter.document_id}`}>{t('stories_page.open_document')}</Link>
                )}
              </li>
            ))}
          </ol>
        </section>
      )}

      {open && (
        <ChapterPanel
          // Remount when the AI finishes (or rewrites) it, so the translation
          // fields start from the new text.
          key={`${open.id}-${open.status}`}
          story={story}
          chapter={open}
          planned={planned}
          busy={busy}
          translationName={translationName}
          act={act}
        />
      )}

      {story.status === 'ready' && !open && (
        <NextChapter
          number={nextNumber}
          beyondPlan={accepted.length >= planned}
          busy={busy || story.working}
          onWrite={(direction) => act(() => storyService.writeNext(story.id, direction))}
        />
      )}
    </div>
  );
}

interface OutlinePanelProps {
  story: Story;
  busy: boolean;
  canReplan: boolean;
  defaultOpen: boolean;
  onSave: (changes: Partial<Story>) => void;
  onReplan: () => void;
}

function OutlinePanel({ story, busy, canReplan, defaultOpen, onSave, onReplan }: OutlinePanelProps) {
  const { t } = useTranslation();
  const [title, setTitle] = useState(story.title ?? '');
  const [outline, setOutline] = useState(story.outline.join('\n'));
  const [sheet, setSheet] = useState(story.sheet ?? '');
  const changed =
    title !== (story.title ?? '') || outline !== story.outline.join('\n') || sheet !== (story.sheet ?? '');

  return (
    <details className="stories-card" open={defaultOpen}>
      <summary className="stories-summary">{t('stories_page.outline_heading')}</summary>
      <label className="stories-field">
        <span>{t('stories_page.title_label')}</span>
        <input value={title} onChange={(e) => setTitle(e.target.value)} maxLength={500} />
      </label>
      <div className="stories-two">
        <label className="stories-field">
          <span>{t('stories_page.outline_label')}</span>
          <textarea rows={8} value={outline} onChange={(e) => setOutline(e.target.value)} />
        </label>
        <label className="stories-field">
          <span>{t('stories_page.sheet_label')}</span>
          <textarea rows={8} value={sheet} onChange={(e) => setSheet(e.target.value)} maxLength={8000} />
        </label>
      </div>
      <div className="stories-actions">
        {canReplan && (
          <button type="button" className="btn-secondary" disabled={busy || story.working} onClick={onReplan}>
            {t('stories_page.new_outline')}
          </button>
        )}
        <button
          type="button"
          className="btn-primary"
          disabled={busy || !changed}
          onClick={() =>
            onSave({ title, outline: outline.split('\n').filter((line) => line.trim()), sheet })
          }
        >
          {t('stories_page.save')}
        </button>
      </div>
    </details>
  );
}

function NextChapter({
  number,
  beyondPlan,
  busy,
  onWrite,
}: {
  number: number;
  beyondPlan: boolean;
  busy: boolean;
  onWrite: (direction: string) => void;
}) {
  const { t } = useTranslation();
  const [direction, setDirection] = useState('');
  return (
    <div className="stories-card">
      {beyondPlan && <p className="stories-muted">{t('stories_page.story_complete')}</p>}
      <label className="stories-field">
        <span>{t('stories_page.direction_label', { n: number })}</span>
        <input
          value={direction}
          onChange={(e) => setDirection(e.target.value)}
          placeholder={t('stories_page.direction_placeholder')}
          maxLength={1000}
        />
      </label>
      <div className="stories-actions">
        <button type="button" className="btn-primary" disabled={busy} onClick={() => onWrite(direction)}>
          {t('stories_page.write_chapter', { n: number })}
        </button>
      </div>
    </div>
  );
}

interface ChapterPanelProps {
  story: Story;
  chapter: Chapter;
  planned: number;
  busy: boolean;
  translationName: string;
  act: (action: () => Promise<Story>) => Promise<void>;
}

function ChapterPanel({ story, chapter, planned, busy, translationName, act }: ChapterPanelProps) {
  const { t } = useTranslation();
  const [selected, setSelected] = useState<number | null>(null);
  const [nextDirection, setNextDirection] = useState('');
  const [regenNote, setRegenNote] = useState(chapter.direction ?? '');
  const [translationTitle, setTranslationTitle] = useState(chapter.translation_title ?? '');
  const [translation, setTranslation] = useState(chapter.translation ?? '');
  const paras = useMemo(() => paragraphs(chapter.segments), [chapter.segments]);
  const isLast = chapter.number >= planned;

  if (chapter.status === 'generating') {
    return (
      <div className="stories-card stories-working">
        {t('stories_page.writing_chapter', { n: chapter.number })}
      </div>
    );
  }

  const regenerate = (
    <div className="stories-inline">
      <input
        value={regenNote}
        onChange={(e) => setRegenNote(e.target.value)}
        placeholder={t('stories_page.regenerate_placeholder')}
        maxLength={1000}
      />
      <button
        type="button"
        className="btn-secondary"
        disabled={busy || story.working}
        onClick={() => {
          if (chapter.status === 'draft' && !window.confirm(t('stories_page.regenerate_confirm'))) return;
          void act(() => storyService.regenerate(story.id, chapter.number, regenNote));
        }}
      >
        ↻ {t('stories_page.regenerate')}
      </button>
    </div>
  );

  if (chapter.status === 'failed') {
    return (
      <div className="stories-card">
        <p className="error-message">{chapter.error || t('stories_page.ai_failed')}</p>
        {regenerate}
      </div>
    );
  }

  const translationChanged =
    translation !== (chapter.translation ?? '') || translationTitle !== (chapter.translation_title ?? '');

  return (
    <section className="stories-card">
      <div className="stories-chapter-head">
        <h2>
          {t('stories_page.chapter_of', { n: chapter.number, total: planned })}
          {chapter.title ? ` · ${chapter.title}` : ''}
        </h2>
        <span className="stories-badge">{t('stories_page.ai_badge')}</span>
      </div>
      <p className="stories-legend">
        <span className="story-word k-std">abc</span> {t('stories_page.legend_std')}
        <span className="story-word k-map">abc</span> {t('stories_page.legend_map')}
        <span className="story-word k-amb">abc</span> {t('stories_page.legend_amb')}
        <span className="story-word k-unk">abc</span> {t('stories_page.legend_unk')}
      </p>

      <div className="stories-two">
        <div>
          <div className="stories-text">
            {paras.map((para, p) => (
              <p key={p}>
                {para.map(({ index, seg }) =>
                  seg.k === 'sep' ? (
                    <span key={`${index}-${p}`}>{seg.t}</span>
                  ) : (
                    <button
                      key={index}
                      type="button"
                      className={`story-word k-${seg.k}${selected === index ? ' is-selected' : ''}`}
                      onClick={() => setSelected(index)}
                    >
                      {seg.t}
                    </button>
                  ),
                )}
              </p>
            ))}
          </div>
          {selected !== null && chapter.segments[selected] && (
            <WordPanel
              key={`${selected}-${chapter.segments[selected].t}`}
              story={story}
              chapter={chapter}
              index={selected}
              busy={busy}
              translationName={translationName}
              act={act}
              onClose={() => setSelected(null)}
            />
          )}
        </div>
        <div className="stories-translation">
          <label className="stories-field">
            <span>{t('stories_page.translation_label', { language: translationName })}</span>
            <input value={translationTitle} onChange={(e) => setTranslationTitle(e.target.value)} maxLength={500} />
          </label>
          <textarea rows={12} value={translation} onChange={(e) => setTranslation(e.target.value)} />
          {translationChanged && (
            <button
              type="button"
              className="btn-secondary"
              disabled={busy}
              onClick={() =>
                act(() =>
                  storyService.updateChapter(story.id, chapter.number, {
                    translation,
                    translation_title: translationTitle,
                  }),
                )
              }
            >
              {t('stories_page.save_translation')}
            </button>
          )}
        </div>
      </div>

      <div className="stories-footer">
        {regenerate}
        {!isLast && (
          <label className="stories-field">
            <span>{t('stories_page.direction_label', { n: chapter.number + 1 })}</span>
            <input
              value={nextDirection}
              onChange={(e) => setNextDirection(e.target.value)}
              placeholder={t('stories_page.direction_placeholder')}
              maxLength={1000}
            />
          </label>
        )}
        <div className="stories-actions">
          {!isLast && (
            <button
              type="button"
              className="btn-secondary"
              disabled={busy || story.working}
              onClick={() => act(() => storyService.accept(story.id, chapter.number, false, ''))}
            >
              {t('stories_page.accept_only')}
            </button>
          )}
          <button
            type="button"
            className="btn-primary"
            disabled={busy || story.working}
            onClick={() =>
              act(() => storyService.accept(story.id, chapter.number, !isLast, nextDirection))
            }
          >
            ✓{' '}
            {isLast
              ? t('stories_page.accept_last')
              : t('stories_page.accept_and_next', { n: chapter.number + 1 })}
          </button>
        </div>
        {chapter.unknown_count > 0 && (
          <p className="stories-muted">{t('stories_page.unknown_left', { count: chapter.unknown_count })}</p>
        )}
      </div>
    </section>
  );
}

interface WordPanelProps {
  story: Story;
  chapter: Chapter;
  index: number;
  busy: boolean;
  translationName: string;
  act: (action: () => Promise<Story>) => Promise<void>;
  onClose: () => void;
}

function WordPanel({ story, chapter, index, busy, translationName, act, onClose }: WordPanelProps) {
  const { t } = useTranslation();
  const seg = chapter.segments[index];
  const [fixing, setFixing] = useState(seg.k === 'unk');
  const [standard, setStandard] = useState(seg.t);
  const [lemma, setLemma] = useState('');
  const [gloss, setGloss] = useState('');
  const [remember, setRemember] = useState(true);
  const [addWord, setAddWord] = useState(true);
  const [sentence, setSentence] = useState<string | null>(null);
  const [start, end] = sentenceRange(chapter.segments, index);
  const ai = seg.ai && seg.ai !== seg.t ? seg.ai : null;

  const correct = (value: string, rememberIt: boolean, add: boolean) =>
    act(() =>
      storyService.correctWord(story.id, chapter.number, index, {
        standard: value,
        remember: rememberIt,
        add_word: add,
        lemma: lemma.trim() || null,
        gloss: gloss.trim() || null,
      }),
    );

  // Rewriting the whole sentence is often quicker than fixing word by word.
  const editSentenceButton = (
    <button
      type="button"
      className="btn-secondary"
      onClick={() =>
        setSentence(
          chapter.segments
            .slice(start, end)
            .map((s) => s.t)
            .join('')
            .trim(),
        )
      }
    >
      ✎ {t('stories_page.edit_sentence')}
    </button>
  );

  const status = {
    std: t('stories_page.word_std'),
    map: t('stories_page.word_map', { ai: seg.ai, standard: seg.t }),
    amb: t('stories_page.word_amb', { ai: seg.ai }),
    unk: t('stories_page.word_unk', { ai: seg.ai }),
    fix: t('stories_page.word_fix'),
    sep: '',
  }[seg.k];

  return (
    <div className="stories-word-panel" role="region" aria-label={t('stories_page.word_panel')}>
      <div className="stories-word-head">
        <strong>{seg.t}</strong>
        {ai && seg.k !== 'map' && <span className="stories-muted">{t('stories_page.ai_wrote', { ai })}</span>}
        <button type="button" className="stories-close" onClick={onClose} aria-label={t('stories_page.close')}>
          ×
        </button>
      </div>
      <p className="stories-muted">{status}</p>

      {seg.k === 'amb' && seg.c && (
        <div className="stories-inline">
          {seg.c.map((candidate) => (
            <button
              key={candidate}
              type="button"
              className="btn-secondary"
              disabled={busy}
              onClick={() => correct(candidate, false, false)}
            >
              {candidate}
            </button>
          ))}
        </div>
      )}

      {sentence !== null ? (
        <div className="stories-fix">
          <label className="stories-field">
            <span>{t('stories_page.sentence_label')}</span>
            <textarea rows={3} value={sentence} onChange={(e) => setSentence(e.target.value)} />
          </label>
          <div className="stories-actions">
            <button type="button" className="btn-secondary" onClick={() => setSentence(null)}>
              {t('stories_page.cancel')}
            </button>
            <button
              type="button"
              className="btn-primary"
              disabled={busy || !sentence.trim()}
              onClick={() => act(() => storyService.editSpan(story.id, chapter.number, start, end, sentence.trim()))}
            >
              {t('stories_page.save')}
            </button>
          </div>
        </div>
      ) : fixing ? (
        <form
          className="stories-fix"
          onSubmit={(e) => {
            e.preventDefault();
            if (standard.trim()) void correct(standard.trim(), remember, addWord);
          }}
        >
          <div className="stories-grid">
            <label className="stories-field">
              <span>{t('stories_page.standard_spelling')}</span>
              <input autoFocus value={standard} onChange={(e) => setStandard(e.target.value)} required maxLength={255} />
            </label>
            <label className="stories-field">
              <span>{t('stories_page.dictionary_form')}</span>
              <input
                value={lemma}
                onChange={(e) => setLemma(e.target.value)}
                placeholder={t('stories_page.dictionary_form_placeholder')}
                maxLength={255}
              />
            </label>
            <label className="stories-field">
              <span>{t('stories_page.meaning', { language: translationName })}</span>
              <input value={gloss} onChange={(e) => setGloss(e.target.value)} maxLength={255} />
            </label>
          </div>
          {seg.ai && (
            <label className="stories-check">
              <input type="checkbox" checked={remember} onChange={(e) => setRemember(e.target.checked)} />
              {t('stories_page.remember_mapping', { ai: seg.ai })}
            </label>
          )}
          <label className="stories-check">
            <input type="checkbox" checked={addWord} onChange={(e) => setAddWord(e.target.checked)} />
            {t('stories_page.add_to_dictionary')}
          </label>
          <div className="stories-actions">
            {editSentenceButton}
            <button type="submit" className="btn-primary" disabled={busy || !standard.trim()}>
              {t('stories_page.save')}
            </button>
          </div>
        </form>
      ) : (
        <div className="stories-inline">
          <button type="button" className="btn-secondary" onClick={() => setFixing(true)}>
            {t('stories_page.change_spelling')}
          </button>
          {editSentenceButton}
        </div>
      )}
    </div>
  );
}
