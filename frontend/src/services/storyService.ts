import { api } from './api';

// Mirrors backend/app/schemas/story.py.

export interface StorySettings {
  genre?: string | null;
  audience?: string | null;
  chapter_count: number;
  chapter_words: number;
  setting?: string | null;
}

/** std: standard as written · map: converted by the mapper · amb: several
 * standard words fit · unk: unknown · fix: typed by the author · sep: not a word */
export type SegmentKind = 'sep' | 'std' | 'map' | 'amb' | 'unk' | 'fix';

export interface Segment {
  t: string;
  k: SegmentKind;
  ai?: string | null;
  c?: string[] | null;
}

export type ChapterStatus = 'generating' | 'draft' | 'accepted' | 'failed';
export type StoryStatus = 'planning' | 'ready' | 'failed';

export interface Chapter {
  id: string;
  number: number;
  title?: string | null;
  translation_title?: string | null;
  direction?: string | null;
  translation?: string | null;
  segments: Segment[];
  summary?: string | null;
  status: ChapterStatus;
  error?: string | null;
  document_id?: string | null;
  unknown_count: number;
}

export interface Story {
  id: string;
  language_id: string;
  translation_language_id?: string | null;
  title?: string | null;
  idea: string;
  settings: StorySettings;
  outline: string[];
  sheet?: string | null;
  corrections: { ai: string; standard: string }[];
  status: StoryStatus;
  job_error?: string | null;
  /** A background job (plan, chapter, recap) is running: poll. */
  working: boolean;
  chapters: Chapter[];
  created_at: string;
  updated_at: string;
}

export interface StoryListItem {
  id: string;
  title?: string | null;
  idea: string;
  status: StoryStatus;
  working: boolean;
  chapters_accepted: number;
  chapters_planned: number;
  updated_at: string;
}

export interface WordCorrection {
  standard: string;
  remember: boolean;
  add_word: boolean;
  lemma?: string | null;
  gloss?: string | null;
}

const base = '/api/v1/stories';

export const storyService = {
  async list(languageId: string): Promise<StoryListItem[]> {
    return (await api.get<StoryListItem[]>(`${base}/`, { params: { language_id: languageId } }))
      .data;
  },

  async suggestIdea(
    languageId: string,
    translationLanguageId: string | null,
    settings: StorySettings,
    idea: string,
  ): Promise<string> {
    const response = await api.post<{ idea: string }>(`${base}/idea`, {
      language_id: languageId,
      translation_language_id: translationLanguageId,
      settings,
      idea: idea || null,
    });
    return response.data.idea;
  },

  async create(
    languageId: string,
    translationLanguageId: string,
    idea: string,
    settings: StorySettings,
  ): Promise<Story> {
    return (
      await api.post<Story>(`${base}/`, {
        language_id: languageId,
        translation_language_id: translationLanguageId,
        idea,
        settings,
      })
    ).data;
  },

  async get(id: string): Promise<Story> {
    return (await api.get<Story>(`${base}/${id}`)).data;
  },

  async update(
    id: string,
    changes: Partial<Pick<Story, 'title' | 'idea' | 'outline' | 'sheet' | 'settings'>>,
  ): Promise<Story> {
    return (await api.put<Story>(`${base}/${id}`, changes)).data;
  },

  async replan(id: string): Promise<Story> {
    return (await api.post<Story>(`${base}/${id}/plan`)).data;
  },

  async writeNext(id: string, direction: string): Promise<Story> {
    return (await api.post<Story>(`${base}/${id}/chapters`, { direction: direction || null })).data;
  },

  async regenerate(id: string, number: number, direction: string): Promise<Story> {
    return (
      await api.post<Story>(`${base}/${id}/chapters/${number}/regenerate`, {
        direction: direction || null,
      })
    ).data;
  },

  async updateChapter(
    id: string,
    number: number,
    changes: Partial<Pick<Chapter, 'title' | 'translation_title' | 'translation'>>,
  ): Promise<Story> {
    return (await api.put<Story>(`${base}/${id}/chapters/${number}`, changes)).data;
  },

  async editSpan(id: string, number: number, start: number, end: number, text: string): Promise<Story> {
    return (
      await api.post<Story>(`${base}/${id}/chapters/${number}/span`, { start, end, text })
    ).data;
  },

  async correctWord(
    id: string,
    number: number,
    index: number,
    correction: WordCorrection,
  ): Promise<Story> {
    return (
      await api.post<Story>(`${base}/${id}/chapters/${number}/words/${index}`, correction)
    ).data;
  },

  async accept(id: string, number: number, writeNext: boolean, nextDirection: string): Promise<Story> {
    return (
      await api.post<Story>(`${base}/${id}/chapters/${number}/accept`, {
        write_next: writeNext,
        next_direction: nextDirection || null,
      })
    ).data;
  },
};

export default storyService;
