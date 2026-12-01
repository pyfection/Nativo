import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useNavigate } from 'react-router-dom';

import { Language } from '../App';
import { useAuth } from '../contexts/AuthContext';
import storyService, { StoryListItem, StorySettings } from '../services/storyService';
import { languageDisplayName } from '../utils/languageName';
import './Stories.css';

interface StoriesProps {
  selectedLanguage: Language;
  languages: Language[];
}

const errorText = (err: any, fallback: string) => {
  const detail = err?.response?.data?.detail;
  return typeof detail === 'string' ? detail : fallback;
};

/**
 * The editor's stories in this language, and the form to start a new one:
 * an idea (typed, or suggested by the AI), a few optional settings and the
 * language the chapters are translated into.
 */
export default function Stories({ selectedLanguage, languages }: StoriesProps) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const { canEditLanguage } = useAuth();
  const canEdit = canEditLanguage(selectedLanguage.id);
  const translationChoices = languages.filter((lang) => lang.id !== selectedLanguage.id);
  const defaultTranslation =
    translationChoices.find((lang) => lang.iso === 'eng' || lang.name === 'English') ??
    translationChoices[0];

  const [stories, setStories] = useState<StoryListItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [idea, setIdea] = useState('');
  const [translationId, setTranslationId] = useState(defaultTranslation?.id ?? '');
  const [settings, setSettings] = useState<StorySettings>({
    genre: '',
    audience: '',
    chapter_count: 5,
    chapter_words: 400,
    setting: '',
  });
  const [suggesting, setSuggesting] = useState(false);
  const [creating, setCreating] = useState(false);

  useEffect(() => {
    if (!canEdit) {
      setLoading(false);
      return;
    }
    setLoading(true);
    storyService
      .list(selectedLanguage.id)
      .then(setStories)
      .catch((err) => setError(errorText(err, t('stories_page.load_failed'))))
      .finally(() => setLoading(false));
  }, [canEdit, selectedLanguage.id, t]);

  const cleanSettings = (): StorySettings => ({
    ...settings,
    genre: settings.genre?.trim() || null,
    audience: settings.audience?.trim() || null,
    setting: settings.setting?.trim() || null,
  });

  const suggestIdea = async () => {
    setSuggesting(true);
    setError('');
    try {
      setIdea(
        await storyService.suggestIdea(
          selectedLanguage.id,
          translationId || null,
          cleanSettings(),
          idea.trim(),
        ),
      );
    } catch (err) {
      setError(errorText(err, t('stories_page.ai_failed')));
    } finally {
      setSuggesting(false);
    }
  };

  const create = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!idea.trim()) {
      setError(t('stories_page.idea_required'));
      return;
    }
    setCreating(true);
    setError('');
    try {
      const story = await storyService.create(
        selectedLanguage.id,
        translationId,
        idea.trim(),
        cleanSettings(),
      );
      navigate(`/stories/${story.id}`);
    } catch (err) {
      setError(errorText(err, t('stories_page.create_failed')));
      setCreating(false);
    }
  };

  const setField = (field: keyof StorySettings, value: string | number) =>
    setSettings((prev) => ({ ...prev, [field]: value }));

  if (!canEdit) {
    return (
      <div className="stories-page">
        <h1>{t('stories_page.title')}</h1>
        <p className="stories-muted">
          {t('stories_page.editors_only', { language: languageDisplayName(selectedLanguage) })}
        </p>
      </div>
    );
  }

  return (
    <div className="stories-page">
      <h1>{t('stories_page.title')}</h1>
      <p className="stories-muted">
        {t('stories_page.subtitle', { language: languageDisplayName(selectedLanguage) })}
      </p>

      {error && <div className="error-message">{error}</div>}

      <form className="stories-card" onSubmit={create}>
        <h2>{t('stories_page.new_heading')}</h2>
        <label className="stories-field">
          <span>{t('stories_page.idea_label')}</span>
          <textarea
            rows={3}
            value={idea}
            onChange={(e) => setIdea(e.target.value)}
            placeholder={t('stories_page.idea_placeholder')}
            maxLength={4000}
          />
        </label>
        <div>
          <button type="button" className="btn-secondary" onClick={suggestIdea} disabled={suggesting}>
            ✨ {suggesting ? t('stories_page.suggesting') : t('stories_page.suggest_idea')}
          </button>
        </div>

        <div className="stories-grid">
          <label className="stories-field">
            <span>{t('stories_page.genre')}</span>
            <input
              list="story-genres"
              value={settings.genre ?? ''}
              onChange={(e) => setField('genre', e.target.value)}
              maxLength={100}
            />
            <datalist id="story-genres">
              {['adventure', 'fairy_tale', 'comedy', 'everyday', 'mystery', 'legend'].map((g) => (
                <option key={g} value={t(`stories_page.genre_${g}`)} />
              ))}
            </datalist>
          </label>
          <label className="stories-field">
            <span>{t('stories_page.audience')}</span>
            <input
              list="story-audiences"
              value={settings.audience ?? ''}
              onChange={(e) => setField('audience', e.target.value)}
              maxLength={100}
            />
            <datalist id="story-audiences">
              {['adults', 'children', 'teenagers'].map((a) => (
                <option key={a} value={t(`stories_page.audience_${a}`)} />
              ))}
            </datalist>
          </label>
          <label className="stories-field">
            <span>{t('stories_page.chapters')}</span>
            <input
              type="number"
              min={1}
              max={20}
              value={settings.chapter_count}
              onChange={(e) => setField('chapter_count', Math.min(20, Math.max(1, Number(e.target.value) || 1)))}
            />
          </label>
          <label className="stories-field">
            <span>{t('stories_page.chapter_length')}</span>
            <select
              value={settings.chapter_words}
              onChange={(e) => setField('chapter_words', Number(e.target.value))}
            >
              {[250, 400, 600, 900].map((words) => (
                <option key={words} value={words}>
                  {t('stories_page.words_about', { count: words })}
                </option>
              ))}
            </select>
          </label>
          <label className="stories-field">
            <span>{t('stories_page.setting')}</span>
            <input
              value={settings.setting ?? ''}
              onChange={(e) => setField('setting', e.target.value)}
              placeholder={t('stories_page.setting_placeholder')}
              maxLength={300}
            />
          </label>
          <label className="stories-field">
            <span>{t('stories_page.translation_into')}</span>
            <select value={translationId} onChange={(e) => setTranslationId(e.target.value)} required>
              {translationChoices.map((lang) => (
                <option key={lang.id} value={lang.id}>
                  {languageDisplayName(lang)}
                </option>
              ))}
            </select>
          </label>
        </div>

        <div className="stories-actions">
          <button type="submit" className="btn-primary" disabled={creating}>
            {creating ? t('stories_page.planning') : t('stories_page.plan_story')} →
          </button>
        </div>
      </form>

      <section>
        <h2 className="stories-section-title">{t('stories_page.your_stories')}</h2>
        {loading && <p className="stories-muted">{t('stories_page.loading')}</p>}
        {!loading && stories.length === 0 && (
          <p className="stories-muted">{t('stories_page.none_yet')}</p>
        )}
        <ul className="stories-list">
          {stories.map((story) => (
            <li key={story.id}>
              <Link to={`/stories/${story.id}`} className="stories-list-item">
                <span className="stories-list-title">{story.title || story.idea}</span>
                <span className="stories-muted">
                  {t('stories_page.progress', {
                    done: story.chapters_accepted,
                    total: story.chapters_planned,
                  })}
                  {story.working && ` · ${t('stories_page.ai_working')}`}
                </span>
              </Link>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}
