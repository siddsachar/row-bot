type Page = Pick<Window, 'document' | 'fetch' | 'sessionStorage'> & {
  location: { reload(): void };
};

/**
 * Runs in the start page itself, before any of the app's scripts (see
 * vite.config.ts), so it can use nothing outside its own body. When one of the
 * scripts the app starts with can't load, none of them runs. Row-Bot then
 * reloads once by itself; if that didn't help, or it can't be reached, the page
 * says so and offers to try again. The desktop Buddy's page has nowhere to say
 * it: it goes on trying, slowly. Once they have loaded, this has ended.
 */
export function guardStart(page: Page = window): void {
  const RELOADED = 'row-bot:start-reloaded:v1';
  const { document: doc } = page;
  // WebKit (Safari, iPhones, the Mac app) remembers over a reload that a
  // preloaded script failed, and fails it again without asking. Fetching each
  // one first makes it ask.
  const openAgain = async () => {
    const scripts = doc.querySelectorAll<HTMLLinkElement | HTMLScriptElement>(
      'link[rel=modulepreload], script[type=module][src]',
    );
    await Promise.allSettled(
      [...scripts].map(async (script) => {
        const response = await page.fetch(
          'href' in script ? script.href : script.src,
          { signal: AbortSignal.timeout(15_000) },
        );
        await response.arrayBuffer();
      }),
    );
    page.location.reload();
  };
  // Reloading while Row-Bot can't be reached would leave the browser's own error page.
  const reload = async () => {
    await page.fetch('/app-v2/', {
      cache: 'no-store',
      signal: AbortSignal.timeout(5_000),
    });
    await openAgain();
  };
  const tryLater = () =>
    void setTimeout(() => void reload().catch(tryLater), 30_000);
  const say = () => {
    const status = doc.querySelector('#root [role=status]');
    const title = status?.querySelector('strong');
    if (!status || !title) return tryLater();
    const opening = title.textContent;
    title.textContent = 'Your workspace didn’t open';
    const why = doc.createElement('p');
    why.style.cssText = 'margin: 0; max-width: 46ch; text-wrap: balance';
    why.textContent =
      'Part of Row-Bot didn’t load. If trying again doesn’t help, check your connection or restart Row-Bot.';
    const again = doc.createElement('button');
    again.type = 'button';
    again.textContent = 'Try again';
    again.style.cssText =
      'margin-top: 8px; min-height: 44px; padding: 0 20px; border: 0; border-radius: 8px; font: inherit; font-weight: 600; cursor: pointer; color: var(--accent-on-solid); background: var(--accent-solid)';
    again.addEventListener('click', () => {
      title.textContent = opening;
      why.remove();
      again.remove();
      void openAgain();
    });
    status.append(why, again);
  };
  const failed = async () => {
    try {
      if (!page.sessionStorage.getItem(RELOADED)) {
        page.sessionStorage.setItem(RELOADED, '1');
        await reload();
        return;
      }
    } catch {
      // Not reachable, or this browser can't remember the reload: never risk a loop.
    }
    if (doc.readyState === 'loading')
      doc.addEventListener('DOMContentLoaded', say);
    else say();
  };
  // The entry script hears of its own load once all it imports is here, and of
  // an error when any of that isn't. Neither event bubbles.
  const settled = (event: Event) => {
    const target = event.target as Partial<HTMLScriptElement> | null;
    if (target?.tagName !== 'SCRIPT' || target.type !== 'module') return;
    doc.removeEventListener('load', settled, true);
    doc.removeEventListener('error', settled, true);
    if (event.type === 'error') return void failed();
    try {
      // The next time it can't start, it may reload by itself again.
      page.sessionStorage.removeItem(RELOADED);
    } catch {
      // The browser keeps nothing for this tab.
    }
  };
  doc.addEventListener('load', settled, true);
  doc.addEventListener('error', settled, true);
}
