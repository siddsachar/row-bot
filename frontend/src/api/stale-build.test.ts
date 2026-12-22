import { describe, expect, it, vi } from 'vitest';
import { reloadAfterUpdate } from './stale-build';

function page(
  served: string | Error,
  running = 'index-Old111.js',
  kept = new Map<string, string>(),
) {
  const script = document.createElement('script');
  script.type = 'module';
  script.src = `/app-v2/assets/${running}`;
  const target = Object.assign(new EventTarget(), {
    fetch: vi.fn(async () => {
      if (served instanceof Error) throw served;
      return new Response(
        `<script type="module" crossorigin src="/app-v2/assets/${served}"></script>`,
      );
    }),
    document: { querySelector: () => script },
    location: { reload: vi.fn() },
    sessionStorage: {
      getItem: (key: string) => kept.get(key) ?? null,
      setItem: (key: string, value: string) => void kept.set(key, value),
    },
  });
  return Object.assign(target, { check: reloadAfterUpdate(target) });
}
async function failedLoad(target: EventTarget) {
  target.dispatchEvent(new Event('vite:preloadError'));
  await vi.waitFor(() => undefined);
  for (let i = 0; i < 10; i++) await Promise.resolve();
}

describe('a page left open across an update (#568)', () => {
  it('reloads to the new build when a part of the old one is gone', async () => {
    const target = page('index-New222.js');
    await failedLoad(target);
    expect(target.location.reload).toHaveBeenCalledOnce();
  });
  it('keeps the page when the build is the same or Row-Bot is unreachable', async () => {
    const same = page('index-Old111.js');
    await failedLoad(same);
    const away = page(new TypeError('Failed to fetch'));
    await failedLoad(away);
    expect(same.location.reload).not.toHaveBeenCalled();
    expect(away.location.reload).not.toHaveBeenCalled();
  });
});

describe('an answer this build does not understand', () => {
  it('reloads only when Row-Bot serves another build', async () => {
    const updated = page('index-New222.js');
    await updated.check();
    expect(updated.location.reload).toHaveBeenCalledOnce();
    const same = page('index-Old111.js');
    await same.check();
    expect(same.location.reload).not.toHaveBeenCalled();
  });
  it('never reloads over and over', async () => {
    // The current build, refused again and again for another reason.
    const same = page('index-Old111.js');
    for (let i = 0; i < 5; i++) await same.check();
    expect(same.location.reload).not.toHaveBeenCalled();
    // A reload that still brought the old build, in the same tab.
    const kept = new Map<string, string>();
    const first = page('index-New222.js', 'index-Old111.js', kept);
    await first.check();
    const again = page('index-New222.js', 'index-Old111.js', kept);
    await again.check();
    expect(first.location.reload).toHaveBeenCalledOnce();
    expect(again.location.reload).not.toHaveBeenCalled();
    // The next update still reloads it.
    const next = page('index-Next333.js', 'index-Old111.js', kept);
    await next.check();
    expect(next.location.reload).toHaveBeenCalledOnce();
  });
});
