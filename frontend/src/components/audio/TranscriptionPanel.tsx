import { useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { TranscriptionResult, transcribeIpa } from '../../services/transcriptionService';
import './TranscriptionPanel.css';

// Mirrors the backend: the first word of the result is capitalised.
const capitalizeFirst = (word: string) => word.charAt(0).toUpperCase() + word.slice(1);

interface TranscriptionPanelProps {
  languageId: string;
  /** A stored transcript to start from (no per-word suggestions until re-run). */
  initialIpa?: string | null;
  initialText?: string | null;
  /** Fetches a fresh transcription (from the audio) when there's nothing stored. */
  load?: () => Promise<TranscriptionResult>;
  /** Shown instead of transcribing when `load` isn't available (e.g. signed out). */
  loadHint?: React.ReactNode;
  /** Reports the current IPA and text, e.g. for saving with a new recording. */
  onChange?: (ipa: string, text: string) => void;
  /** Offers a "Save transcript" button that stores the current values. */
  onSave?: (ipa: string, text: string) => Promise<void>;
}

/**
 * Speech / IPA → standard spelling, inside an audio card. The IPA stays
 * editable (the recogniser is a prototype), and each word of the result can be
 * corrected or picked from near-tied candidates before it's copied or saved.
 */
export default function TranscriptionPanel({
  languageId,
  initialIpa,
  initialText,
  load,
  loadHint,
  onChange,
  onSave,
}: TranscriptionPanelProps) {
  const { t } = useTranslation();
  const ipaId = useId();
  const [ipa, setIpa] = useState(initialIpa ?? '');
  const [result, setResult] = useState<TranscriptionResult | null>(null);
  const [words, setWords] = useState<string[]>([]);
  const [working, setWorking] = useState(false);
  const [error, setError] = useState('');
  const [copied, setCopied] = useState(false);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState({ ipa: initialIpa ?? '', text: initialText ?? '' });

  const showResult = (data: TranscriptionResult) => {
    setResult(data);
    setWords(data.tokens.map((token) => token.spelling));
    setCopied(false);
  };

  const showError = (err: any) => {
    const detail = err?.response?.data?.detail;
    setError(typeof detail === 'string' ? detail : t('transcribe_page.error_transcribe'));
  };

  // Transcribe the audio once when nothing is stored yet.
  const loaded = useRef(false);
  useEffect(() => {
    if (loaded.current || initialText || !load) return;
    loaded.current = true;
    setWorking(true);
    load()
      .then((data) => {
        setIpa(data.ipa);
        showResult(data);
      })
      .catch(showError)
      .finally(() => setWorking(false));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const runIpa = async () => {
    if (!ipa.trim()) return;
    setWorking(true);
    setError('');
    try {
      showResult(await transcribeIpa(languageId, ipa.trim()));
    } catch (err) {
      showError(err);
    } finally {
      setWorking(false);
    }
  };

  const setWord = (index: number, value: string) => {
    setWords((prev) => prev.map((w, i) => (i === index ? value : w)));
    setCopied(false);
  };

  const finalText = result ? words.filter((w) => w.trim()).join(' ') : (initialText ?? '');

  useEffect(() => {
    onChange?.(ipa.trim(), finalText);
  }, [ipa, finalText, onChange]);

  const copyText = async () => {
    try {
      await navigator.clipboard.writeText(finalText);
      setCopied(true);
    } catch {
      // Clipboard can be blocked (insecure context); the text is still selectable.
    }
  };

  const save = async () => {
    if (!onSave) return;
    setSaving(true);
    setError('');
    try {
      await onSave(ipa.trim(), finalText);
      setSaved({ ipa: ipa.trim(), text: finalText });
    } catch (err: any) {
      const detail = err?.response?.data?.detail;
      setError(typeof detail === 'string' ? detail : t('audio_page.save_failed'));
    } finally {
      setSaving(false);
    }
  };
  const unsaved = saved.ipa !== ipa.trim() || saved.text !== finalText;

  return (
    <div className="transcription">
      {working && !result && <p className="transcribe-hint">{t('audio_page.transcribing')}</p>}
      {!load && !initialText && loadHint && <p className="transcribe-hint">{loadHint}</p>}

      <label className="transcription-label" htmlFor={ipaId}>
        {t('transcribe_page.ipa_heading')}
      </label>
      <div className="transcription-ipa-row">
        <input
          id={ipaId}
          className="transcribe-ipa"
          value={ipa}
          onChange={(e) => setIpa(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') void runIpa();
          }}
          placeholder="miɐ san haɪt dahɔɐm"
          maxLength={300}
          spellCheck={false}
        />
        <button
          type="button"
          className="transcribe-button secondary"
          onClick={runIpa}
          disabled={working || !ipa.trim()}
        >
          {working
            ? t('transcribe_page.working')
            : result || initialText
              ? t('audio_page.transcribe_again')
              : t('transcribe_page.transcribe')}
        </button>
      </div>

      {error && <div className="error-message">{error}</div>}
      <p className="transcribe-hint">{t('transcribe_page.audio_hint')}</p>

      {result && (
        <>
          <div className="transcription-label">{t('transcribe_page.result_heading')}</div>
          {result.lexicon_size === 0 && (
            <p className="transcribe-hint">{t('transcribe_page.empty_lexicon')}</p>
          )}
          <div className="transcribe-tokens">
            {result.tokens.map((token, i) => {
              const title = `/${token.ipa}/ · ${
                token.known
                  ? t('transcribe_page.confidence', { pct: Math.round(token.confidence * 100) })
                  : t('transcribe_page.unknown')
              }`;
              const cls = `transcribe-token ${token.known ? '' : 'unknown'} ${
                token.ambiguous ? 'ambiguous' : ''
              } ${token.known && token.confidence < 0.6 ? 'low' : ''}`;
              const firstWord = result.tokens.findIndex((tk) => tk.spelling) === i;
              const spellings = Array.from(
                new Set(
                  token.candidates.map((c) => (firstWord ? capitalizeFirst(c.form) : c.form)),
                ),
              );
              return spellings.length > 1 ? (
                <select
                  key={i}
                  className={cls}
                  title={title}
                  value={words[i]}
                  onChange={(e) => setWord(i, e.target.value)}
                >
                  {spellings.map((form) => (
                    <option key={form} value={form}>
                      {form}
                    </option>
                  ))}
                  {!spellings.includes(words[i]) && <option value={words[i]}>{words[i]}</option>}
                </select>
              ) : (
                <input
                  key={i}
                  className={cls}
                  title={title}
                  value={words[i] ?? ''}
                  size={Math.max(2, (words[i] ?? '').length)}
                  onChange={(e) => setWord(i, e.target.value)}
                />
              );
            })}
          </div>
          <p className="transcribe-legend">
            <span className="transcribe-token unknown">abc</span> {t('transcribe_page.legend_unknown')}
            <span className="transcribe-token low">abc</span> {t('transcribe_page.legend_low')}
          </p>
        </>
      )}

      {finalText && (
        <div className="transcribe-final">
          <p>{finalText}</p>
          <button type="button" className="transcribe-button secondary" onClick={copyText}>
            {copied ? t('transcribe_page.copied') : t('transcribe_page.copy')}
          </button>
          {onSave && (
            <button
              type="button"
              className="transcribe-button"
              onClick={save}
              disabled={saving || !unsaved}
            >
              {saving
                ? t('audio_page.saving')
                : unsaved
                  ? t('audio_page.save_transcript')
                  : t('audio_page.transcript_saved')}
            </button>
          )}
        </div>
      )}
    </div>
  );
}
