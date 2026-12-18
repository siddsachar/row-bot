type Page = {
  addEventListener(type: string, listener: EventListener): void;
  fetch(input: string, init?: RequestInit): Promise<Response>;
  document: { querySelector(selector: string): Element | null };
  location: { reload(): void };
  sessionStorage: Pick<Storage, 'getItem' | 'setItem'>;
};

const ENTRY = /index-[\w-]+\.js/;
const RELOADED_FOR = 'row-bot:reloaded-for:v1';

/**
 * After an update, a page still running the old build can't load the parts
 * it hasn't opened yet: their files are gone (#568). When one fails to load
 * and Row-Bot now serves a different build, reload to the new one. A load
 * that failed for any other reason shows its error as before, and a page
 * reloads once for a build: if that didn't bring it, it stays. Returns that
 * check, for an answer of Row-Bot's this build doesn't understand.
 */
export function reloadAfterUpdate(page: Page = window): () => Promise<void> {
  let checking = false;
  const check = async () => {
    if (checking) return;
    checking = true;
    try {
      const running = page.document
        .querySelector('script[type="module"][src*="/assets/index-"]')
        ?.getAttribute('src')
        ?.match(ENTRY)?.[0];
      const response = await page.fetch('/app-v2/', { cache: 'no-store' });
      const served = response.ok
        ? (await response.text()).match(ENTRY)?.[0]
        : undefined;
      if (
        !running ||
        !served ||
        served === running ||
        page.sessionStorage.getItem(RELOADED_FOR) === served
      )
        return;
      page.sessionStorage.setItem(RELOADED_FOR, served);
      page.location.reload();
    } catch {
      // Row-Bot isn't reachable now, or the browser keeps nothing for this tab:
      // the part's own error stays on screen.
    } finally {
      checking = false;
    }
  };
  page.addEventListener('vite:preloadError', check);
  return check;
}

/** Whether Row-Bot can be reached right now. */
export async function rowBotAnswers(): Promise<boolean> {
  try {
    return (await fetch('/app-v2/', { cache: 'no-store' })).ok;
  } catch {
    return false;
  }
}
