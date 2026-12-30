import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import type { SearchHealthView } from '../../api/types';
import { useRuntime } from '../../runtime';
import { usePhone } from '../../ui/on-your-computer';
import './search-health.css';

export type SearchHealthRead = (
  signal: AbortSignal,
) => Promise<SearchHealthView | undefined>;

// It changes by itself: a download or a load by the second, memories that wait in some seconds.
const FOLLOW_MS: Partial<Record<SearchHealthView['state'], number>> = {
  downloading: 2000,
  loading: 2000,
  catching_up: 10_000,
};

/**
 * Whether search works, as the server says it everywhere: read when shown, when the person comes back to the
 * window (the fix may be on another page) and while it changes by itself. Null until known, and when it can't be
 * read: search still answers for itself.
 */
export function useSearchHealth(
  read: SearchHealthRead | undefined,
  /** Read again when this changes (another search model chosen). */
  key = '',
): SearchHealthView | null {
  const [health, setHealth] = useState<SearchHealthView | null>(null);
  useEffect(() => {
    if (!read) return;
    const aborts = new AbortController();
    let timer = 0;
    let every: number | undefined; // A read that fails keeps the pace.
    const again = () => {
      window.clearTimeout(timer);
      // Hidden, it waits for the window to be looked at again.
      if (document.visibilityState === 'hidden') return;
      read(aborts.signal)
        .then(
          (now) => {
            if (aborts.signal.aborted) return;
            setHealth(now ?? null);
            every = now && FOLLOW_MS[now.state];
          },
          () => undefined,
        )
        .finally(() => {
          if (!every || aborts.signal.aborted) return;
          window.clearTimeout(timer);
          timer = window.setTimeout(again, every);
        });
    };
    again();
    window.addEventListener('focus', again);
    document.addEventListener('visibilitychange', again);
    return () => {
      aborts.abort();
      window.clearTimeout(timer);
      window.removeEventListener('focus', again);
      document.removeEventListener('visibilitychange', again);
    };
  }, [read, key]);
  return health;
}

/** The colour each state is said in; one that changes by itself has none. */
export const SEARCH_HEALTH_TONES: Partial<
  Record<SearchHealthView['state'], 'success' | 'warning' | 'danger'>
> = {
  ready: 'success',
  needs_model: 'warning',
  needs_key: 'warning',
  needs_rebuild: 'warning',
  model_failed: 'danger',
  index_failed: 'danger',
};

/**
 * Knowledge's search pill: one line, and one action that opens the setting which fixes it. A Download there
 * still shows its size and asks, so the pill itself starts nothing. A phone has room only for something to do.
 */
export default function SearchHealth() {
  const health = useSearchHealth(useRuntime().controller.searchHealth);
  const phone = usePhone();
  if (!health || (phone && !health.action)) return null;
  const tone = SEARCH_HEALTH_TONES[health.state];
  return (
    <div
      className="search-health status-indicator"
      data-state={health.state}
      data-tone={tone}
      title={health.detail || undefined}
    >
      <span
        className="status-indicator-dot"
        data-pulse={FOLLOW_MS[health.state] ? 'true' : undefined}
        aria-hidden
      />
      <span>
        <span role="status">{health.line}</span>
        {health.action && (
          <>
            {' '}
            <Link to={health.action.href}>{health.action.label}</Link>
          </>
        )}
      </span>
    </div>
  );
}
