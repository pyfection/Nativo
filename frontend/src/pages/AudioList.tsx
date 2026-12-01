import { useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';

import { Language } from '../App';
import TranscriptionPanel from '../components/audio/TranscriptionPanel';
import { useAuth } from '../contexts/AuthContext';
import {
  AudioListItem,
  AudioStats,
  fullAudioUrl,
  getAudioStats,
  listAudio,
  saveTranscript,
  uploadAudio,
} from '../services/audioService';
import { transcribeAudio, transcribeStoredAudio } from '../services/transcriptionService';
import { languageDisplayName } from '../utils/languageName';
import './AudioList.css';

interface AudioListProps {
  selectedLanguage: Language;
}

/** A recording made or picked on this page that isn't saved yet. */
interface PendingRecording {
  key: string;
  blob: Blob;
  url: string;
  name: string;
  duration: number | null;
}

function formatDuration(seconds: number | null | undefined): string {
  if (seconds == null) return '—';
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = Math.floor(seconds % 60).toString().padStart(2, '0');
  return h > 0 ? `${h}:${m.toString().padStart(2, '0')}:${s}` : `${m}:${s}`;
}

/** Total recorded time as h:mm. */
function formatHours(seconds: number): string {
  const totalMinutes = Math.floor(seconds / 60);
  return `${Math.floor(totalMinutes / 60)}:${(totalMinutes % 60).toString().padStart(2, '0')}`;
}

function formatSize(bytes: number | null): string {
  if (bytes == null) return '—';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

/** Duration of an audio file from its metadata, or null if the browser can't tell. */
function probeDuration(url: string): Promise<number | null> {
  return new Promise((resolve) => {
    const audio = new Audio();
    audio.preload = 'metadata';
    audio.onloadedmetadata = () =>
      resolve(Number.isFinite(audio.duration) ? Math.round(audio.duration) : null);
    audio.onerror = () => resolve(null);
    audio.src = url;
  });
}

/**
 * The language's audio archive. Recordings made or uploaded here stay
 * temporary until saved; every recording can be transcribed in its card
 * (IPA → standard spelling), and a corrected transcript can be stored.
 */
export default function AudioList({ selectedLanguage }: AudioListProps) {
  const { t } = useTranslation();
  const { isAuthenticated, canEditLanguage } = useAuth();
  const [items, setItems] = useState<AudioListItem[]>([]);
  const [stats, setStats] = useState<AudioStats | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState<PendingRecording[]>([]);
  const [recording, setRecording] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const [recordError, setRecordError] = useState('');

  const recorderRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const startedAtRef = useRef(0);
  const discardRef = useRef(false);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const pendingRef = useRef(pending);
  pendingRef.current = pending;

  const canEdit = canEditLanguage(selectedLanguage.id);
  const canRecord = typeof MediaRecorder !== 'undefined' && !!navigator.mediaDevices;
  const languageName = languageDisplayName(selectedLanguage);

  const refresh = useCallback(async () => {
    try {
      const [list, totals] = await Promise.all([
        listAudio(selectedLanguage.id),
        getAudioStats(selectedLanguage.id),
      ]);
      setItems(list);
      setStats(totals);
      setError(null);
    } catch (err: any) {
      setError(err?.response?.data?.detail || t('audio_page.load_failed'));
    } finally {
      setLoading(false);
    }
  }, [selectedLanguage.id, t]);

  useEffect(() => {
    setLoading(true);
    void refresh();
  }, [refresh]);

  // Unsaved recordings live only in this tab: warn before it's closed, and
  // stop the mic / free the blobs when the page goes away.
  useEffect(() => {
    if (pending.length === 0) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [pending.length]);

  useEffect(() => {
    return () => {
      discardRef.current = true;
      const recorder = recorderRef.current;
      if (recorder && recorder.state !== 'inactive') recorder.stop();
      recorder?.stream.getTracks().forEach((track) => track.stop());
      pendingRef.current.forEach((p) => URL.revokeObjectURL(p.url));
    };
  }, []);

  useEffect(() => {
    if (!recording) return;
    const timer = window.setInterval(
      () => setElapsed(Math.floor((Date.now() - startedAtRef.current) / 1000)),
      500,
    );
    return () => window.clearInterval(timer);
  }, [recording]);

  const addPending = (blob: Blob, name: string, duration: number | null) => {
    const entry = { key: crypto.randomUUID(), blob, url: URL.createObjectURL(blob), name, duration };
    setPending((prev) => [entry, ...prev]);
    return entry;
  };

  const startRecording = async () => {
    setRecordError('');
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const recorder = new MediaRecorder(stream);
      chunksRef.current = [];
      recorder.ondataavailable = (e) => {
        if (e.data.size > 0) chunksRef.current.push(e.data);
      };
      recorder.onstop = () => {
        stream.getTracks().forEach((track) => track.stop());
        setRecording(false);
        if (discardRef.current) return;
        const blob = new Blob(chunksRef.current, { type: recorder.mimeType || 'audio/webm' });
        // MediaRecorder webm often reports no duration; time it ourselves.
        const seconds = Math.max(1, Math.round((Date.now() - startedAtRef.current) / 1000));
        addPending(blob, t('audio_page.new_recording_name', { n: pendingRef.current.length + 1 }), seconds);
      };
      recorderRef.current = recorder;
      startedAtRef.current = Date.now();
      setElapsed(0);
      recorder.start();
      setRecording(true);
    } catch (err: any) {
      setRecordError(
        err?.name === 'NotAllowedError'
          ? t('audio_recorder.mic_access_denied')
          : t('audio_recorder.could_not_start'),
      );
    }
  };

  const handleFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    const entry = addPending(file, file.name, null);
    const seconds = await probeDuration(entry.url);
    setPending((prev) => prev.map((p) => (p.key === entry.key ? { ...p, duration: seconds } : p)));
  };

  const removePending = (key: string) => {
    setPending((prev) => {
      prev.filter((p) => p.key === key).forEach((p) => URL.revokeObjectURL(p.url));
      return prev.filter((p) => p.key !== key);
    });
  };

  return (
    <div className="audio-list-page">
      <header className="audio-list-header">
        <div className="audio-list-heading">
          <h1>{t('audio_page.title', { language: languageName })}</h1>
          <p className="audio-list-subtitle">{t('audio_page.subtitle')}</p>
          {stats && (
            <p className="audio-list-stats">
              {t('audio_page.stats', { count: stats.count, duration: formatHours(stats.total_seconds) })}
              {stats.without_duration > 0 &&
                ` · ${t('audio_page.stats_unknown', { count: stats.without_duration })}`}
            </p>
          )}
        </div>
        {isAuthenticated ? (
          <div className="audio-list-actions">
            {recording ? (
              <button
                type="button"
                className="transcribe-button recording"
                onClick={() => recorderRef.current?.stop()}
              >
                ■ {t('transcribe_page.stop')} · {formatDuration(elapsed)}
              </button>
            ) : (
              <button
                type="button"
                className="transcribe-button"
                onClick={startRecording}
                disabled={!canRecord}
              >
                ● {t('transcribe_page.record')}
              </button>
            )}
            <button
              type="button"
              className="transcribe-button secondary"
              onClick={() => fileInputRef.current?.click()}
              disabled={recording}
            >
              {t('audio_page.upload')}
            </button>
            <input ref={fileInputRef} type="file" accept="audio/*" onChange={handleFile} hidden />
          </div>
        ) : (
          <p className="audio-list-signin">
            <Link to="/login">{t('transcribe_page.sign_in')}</Link> {t('audio_page.sign_in_post')}
          </p>
        )}
      </header>

      {recordError && <div className="error-message">{recordError}</div>}
      {loading && <p className="audio-list-status">{t('audio_page.loading')}</p>}
      {error && <p className="audio-list-error">{error}</p>}

      <ul className="audio-list">
        {pending.map((p) => (
          <PendingCard
            key={p.key}
            recording={p}
            languageId={selectedLanguage.id}
            languageName={languageName}
            canEdit={canEdit}
            onDiscard={() => removePending(p.key)}
            onSaved={() => {
              removePending(p.key);
              void refresh();
            }}
          />
        ))}
        {items.map((item) => (
          <StoredCard
            key={item.id}
            item={item}
            languageId={selectedLanguage.id}
            isAuthenticated={isAuthenticated}
            canEdit={canEdit}
            onUpdated={(updated) =>
              setItems((prev) => prev.map((a) => (a.id === updated.id ? updated : a)))
            }
          />
        ))}
      </ul>

      {!loading && !error && items.length === 0 && pending.length === 0 && (
        <div className="audio-list-empty">
          <p className="audio-list-empty-title">{t('audio_page.empty_title')}</p>
          <p className="audio-list-empty-hint">{t('audio_page.empty_hint')}</p>
        </div>
      )}
    </div>
  );
}

interface PendingCardProps {
  recording: PendingRecording;
  languageId: string;
  languageName: string;
  canEdit: boolean;
  onDiscard: () => void;
  onSaved: () => void;
}

function PendingCard({ recording, languageId, languageName, canEdit, onDiscard, onSaved }: PendingCardProps) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const transcriptRef = useRef({ ipa: '', text: '' });
  const rememberTranscript = useCallback((ipa: string, text: string) => {
    transcriptRef.current = { ipa, text };
  }, []);
  const load = useCallback(
    () => transcribeAudio(languageId, recording.blob),
    [languageId, recording.blob],
  );

  const save = async () => {
    setSaving(true);
    setError('');
    try {
      await uploadAudio(recording.blob, {
        languageId,
        durationSeconds: recording.duration,
        transcriptIpa: transcriptRef.current.ipa || null,
        transcript: transcriptRef.current.text || null,
        filename: recording.blob instanceof File ? recording.blob.name : undefined,
      });
      onSaved();
    } catch (err: any) {
      const detail = err?.response?.data?.detail;
      setError(typeof detail === 'string' ? detail : t('audio_page.save_failed'));
      setSaving(false);
    }
  };

  return (
    <li className="audio-card new">
      <div className="audio-card-head">
        <audio controls preload="metadata" src={recording.url} className="audio-card-player" />
        <div className="audio-card-meta">
          <div className="audio-card-name">
            {recording.name} <span className="audio-card-badge">{t('audio_page.new_badge')}</span>
          </div>
          <div className="audio-card-detail">
            {formatDuration(recording.duration)} · {formatSize(recording.blob.size)} ·{' '}
            {t('audio_page.not_saved')}
          </div>
        </div>
        <div className="audio-card-actions">
          {canEdit && (
            <button type="button" className="transcribe-button" onClick={save} disabled={saving}>
              {saving ? t('audio_page.saving') : t('audio_page.save')}
            </button>
          )}
          <button type="button" className="transcribe-button secondary" onClick={onDiscard} disabled={saving}>
            {t('audio_page.discard')}
          </button>
          <button type="button" className="transcribe-button secondary" onClick={() => setOpen((o) => !o)}>
            {open ? t('audio_page.hide_transcription') : t('audio_page.show_transcription')}
          </button>
        </div>
      </div>
      {!canEdit && (
        <p className="audio-card-note">{t('audio_page.save_needs_editor', { language: languageName })}</p>
      )}
      {error && <div className="error-message">{error}</div>}
      {/* Kept mounted while hidden so the transcription isn't lost or re-run. */}
      <div className="audio-card-transcription" hidden={!open}>
        <TranscriptionPanel languageId={languageId} load={load} onChange={rememberTranscript} />
      </div>
    </li>
  );
}

interface StoredCardProps {
  item: AudioListItem;
  languageId: string;
  isAuthenticated: boolean;
  canEdit: boolean;
  onUpdated: (item: AudioListItem) => void;
}

function StoredCard({ item, languageId, isAuthenticated, canEdit, onUpdated }: StoredCardProps) {
  const { t, i18n } = useTranslation();
  const [open, setOpen] = useState(false);
  const [mounted, setMounted] = useState(false);
  const load = useCallback(() => transcribeStoredAudio(item.id), [item.id]);

  const linked = [
    item.linked_forms?.length ? t('audio_page.linked_to', { words: item.linked_forms.join(', ') }) : null,
    item.text_title ? t('audio_page.narration_of', { title: item.text_title }) : null,
  ].filter(Boolean);

  const toggle = () => {
    setMounted(true);
    setOpen((o) => !o);
  };

  return (
    <li className="audio-card">
      <div className="audio-card-head">
        <audio controls preload="none" src={fullAudioUrl(item.file_path)} className="audio-card-player" />
        <div className="audio-card-meta">
          <div className="audio-card-name">
            {/* Stored files are named by id; the date says more. */}
            {t('audio_page.recorded_on', {
              date: new Date(item.created_at).toLocaleString(i18n.language, {
                dateStyle: 'medium',
                timeStyle: 'short',
              }),
            })}
          </div>
          <div className="audio-card-detail">
            {formatDuration(item.duration)} · {formatSize(item.file_size)}
            {item.uploader_username && ` · ${item.uploader_username}`}
            {linked.map((label) => ` · ${label}`)}
          </div>
          {!open && item.transcript && <div className="audio-card-transcript">“{item.transcript}”</div>}
        </div>
        <div className="audio-card-actions">
          <button type="button" className="transcribe-button secondary" onClick={toggle}>
            {open
              ? t('audio_page.hide_transcription')
              : item.transcript
                ? t('audio_page.show_transcription')
                : t('transcribe_page.transcribe')}
          </button>
        </div>
      </div>
      {mounted && (
        <div className="audio-card-transcription" hidden={!open}>
          <TranscriptionPanel
            languageId={languageId}
            initialIpa={item.transcript_ipa}
            initialText={item.transcript}
            load={isAuthenticated ? load : undefined}
            loadHint={
              <>
                <Link to="/login">{t('transcribe_page.sign_in')}</Link> {t('audio_page.sign_in_transcribe')}
              </>
            }
            onSave={
              canEdit
                ? async (ipa, text) => onUpdated(await saveTranscript(item.id, ipa || null, text || null))
                : undefined
            }
          />
        </div>
      )}
    </li>
  );
}
