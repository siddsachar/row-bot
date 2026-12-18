import { useEffect, useEffectEvent, useRef, type ReactNode } from 'react';
import type { ErrorAction } from '../../api/types';
import ErrorFix from './ErrorFix';

/**
 * What Talk or Dictate has to say, just above the composer: an error, or a
 * plain line (what it is doing, or a setting that gets it going, with the way
 * there). With `onAway` the next press or key anywhere else puts it away, so
 * it never covers what comes next.
 */
export default function VoiceNote({
  text,
  fix,
  status,
  quiet = status || Boolean(fix),
  onAway,
  children,
}: {
  text: string;
  /** The setting that gets it going. */
  fix?: ErrorAction;
  /** What is happening now, not why it stopped. */
  status?: boolean;
  quiet?: boolean;
  onAway?: () => void;
  children?: ReactNode;
}) {
  const note = useRef<HTMLDivElement>(null);
  const away = useEffectEvent((event: Event) => {
    if (note.current?.contains(event.target as Node)) return;
    // Tab reaches the note's own button.
    const key = (event as KeyboardEvent).key;
    if (key !== 'Tab' && key !== 'Shift') onAway?.();
  });
  useEffect(() => {
    const listen = (event: Event) => away(event);
    document.addEventListener('pointerdown', listen, true);
    document.addEventListener('keydown', listen, true);
    return () => {
      document.removeEventListener('pointerdown', listen, true);
      document.removeEventListener('keydown', listen, true);
    };
  }, []);
  return (
    <div
      ref={note}
      role={status ? 'status' : 'alert'}
      className={`conversation-voice-error${quiet ? ' conversation-voice-reason' : ''}`}
    >
      <span>{text}</span>
      {fix && <ErrorFix action={fix} />}
      {children}
    </div>
  );
}
