import { useEffect, useRef, useState } from 'react';

interface Recognition {
  lang: string;
  interimResults: boolean;
  onresult: ((event: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void) | null;
  onerror: (() => void) | null;
  onend: (() => void) | null;
  start(): void;
  stop(): void;
  abort(): void;
}
type BrowserSpeech = Window & {
  SpeechRecognition?: new () => Recognition;
  webkitSpeechRecognition?: new () => Recognition;
};

export function VoiceInput({
  disabled,
  setDraft,
}: {
  disabled: boolean;
  setDraft: (text: string) => void;
}) {
  const browser = window as BrowserSpeech;
  const Speech = browser.SpeechRecognition ?? browser.webkitSpeechRecognition;
  const active = useRef<Recognition | null>(null);
  const [listening, setListening] = useState(false);
  const [error, setError] = useState('');
  const [language, setLanguage] = useState('en-IN');

  useEffect(
    () => () => {
      if (active.current) {
        active.current.onresult = null;
        active.current.onerror = null;
        active.current.onend = null;
        active.current.abort();
      }
    },
    [],
  );
  useEffect(() => {
    if (disabled) active.current?.abort();
  }, [disabled]);

  if (!Speech) return null;
  function toggle() {
    if (active.current) {
      active.current.stop();
      return;
    }
    if (!Speech) return;
    const recognition = new Speech();
    recognition.lang = language;
    recognition.interimResults = false;
    recognition.onresult = ({ results }) => setDraft(results[0][0].transcript.slice(0, 1000));
    recognition.onerror = () =>
      setError('Microphone or speech recognition unavailable. You can still type your message.');
    recognition.onend = () => {
      active.current = null;
      setListening(false);
    };
    try {
      setError('');
      recognition.start();
      active.current = recognition;
      setListening(true);
    } catch {
      setError('Speech recognition could not start.');
    }
  }
  return (
    <div className="voice-controls">
      <select
        aria-label="Dictation language"
        value={language}
        onChange={(event) => setLanguage(event.target.value)}
        disabled={disabled || listening}
      >
        <option value="en-IN">English / Hinglish</option>
        <option value="hi-IN">Hindi</option>
      </select>
      <button
        type="button"
        className="button prompt-chip"
        onClick={toggle}
        disabled={disabled}
        aria-pressed={listening}
      >
        {listening ? 'Stop dictation' : 'Dictate'}
      </button>
      {listening && <small role="status">Listening. Review the draft before sending.</small>}
      {error && <small role="alert">{error}</small>}
    </div>
  );
}
