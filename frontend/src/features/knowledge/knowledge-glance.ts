import { useEffect, useState } from 'react';
import type { KnowledgeAtAGlance } from '../../api/types';
import { useRuntime } from '../../runtime';
import { useBackgroundReady } from '../../shell-settled';

/** A search that downloads, loads or catches up changes by itself. */
const MOVING = new Set(['downloading', 'loading', 'catching_up']);
const MOVING_MS = 30_000;

/** What each connection was told last, so Home comes back with it at once. */
const told = new WeakMap<
  object,
  { identity: string; value: KnowledgeAtAGlance }
>();

/**
 * How much Knowledge holds and whether its search needs the person, in one
 * read: again each time Home shows, when the person comes back to the window,
 * and while search changes by itself. Without an `identity` nothing is read.
 */
export function useKnowledgeGlance(
  identity: string | null,
  reload: unknown,
): KnowledgeAtAGlance | null {
  const { controller } = useRuntime();
  const ready = useBackgroundReady();
  const last = told.get(controller);
  const [glance, setGlance] = useState<KnowledgeAtAGlance | null>(
    identity && last?.identity === identity ? last.value : null,
  );
  useEffect(() => {
    if (!identity || !ready) return;
    const abort = new AbortController();
    let timer = 0;
    const read = () => {
      window.clearTimeout(timer);
      if (document.visibilityState === 'hidden') return;
      controller.knowledgeAtAGlance(abort.signal).then(
        (value) => {
          if (abort.signal.aborted || !value) return;
          told.set(controller, { identity, value });
          setGlance(value);
          window.clearTimeout(timer);
          if (value.search && MOVING.has(value.search.state))
            timer = window.setTimeout(read, MOVING_MS);
        },
        // Its row still opens Knowledge; only what it holds is left out.
        () => undefined,
      );
    };
    read();
    window.addEventListener('focus', read);
    document.addEventListener('visibilitychange', read);
    return () => {
      abort.abort();
      window.clearTimeout(timer);
      window.removeEventListener('focus', read);
      document.removeEventListener('visibilitychange', read);
    };
  }, [controller, identity, ready, reload]);
  return glance;
}
