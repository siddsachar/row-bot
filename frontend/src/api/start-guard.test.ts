import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { guardStart } from './start-guard';

beforeEach(() => vi.useFakeTimers());
afterEach(() => {
  vi.useRealTimers();
});

const START =
  '<div id="root"><div role="status"><strong>Opening your workspace…</strong></div></div>';

function startPage({
  kept = new Map<string, string>(),
  reachable = true,
  storage = true,
  body = START,
  ready = 'interactive',
} = {}) {
  const doc = document.implementation.createHTMLDocument();
  doc.body.innerHTML = body;
  Object.defineProperty(doc, 'readyState', { get: () => ready });
  const refuse = () => {
    if (!storage) throw new DOMException('no storage', 'SecurityError');
  };
  const page = {
    document: doc,
    location: { reload: vi.fn() },
    reachable,
    fetch: vi.fn(async (_url: string) => {
      if (!page.reachable) throw new TypeError('Failed to fetch');
      return new Response('');
    }),
    sessionStorage: {
      getItem: (key: string) => {
        refuse();
        return kept.get(key) ?? null;
      },
      setItem: (key: string, value: string) => {
        refuse();
        kept.set(key, value);
      },
      removeItem: (key: string) => {
        refuse();
        kept.delete(key);
      },
    },
  };
  guardStart(page as unknown as Parameters<typeof guardStart>[0]);
  const hears = async (name: string, tag = 'script', type = 'module') => {
    const element = Object.assign(doc.createElement(tag), { type });
    doc.head.append(element);
    element.dispatchEvent(new Event(name));
    await vi.advanceTimersByTimeAsync(0);
  };
  return { ...page, page, kept, hears, reload: page.location.reload, doc };
}
const words = (doc: Document) => doc.querySelector('#root')!.textContent;

it('reloads once by itself, then says so and offers to try again', async () => {
  const first = startPage();
  await first.hears('error');
  expect(first.reload).toHaveBeenCalledOnce();
  expect(words(first.doc)).toBe('Opening your workspace…');

  const second = startPage({ kept: first.kept });
  await second.hears('error');
  await vi.advanceTimersByTimeAsync(120_000);
  expect(second.reload).not.toHaveBeenCalled();
  expect(words(second.doc)).toContain('Your workspace didn’t open');
  second.doc.querySelector('button')!.click();
  expect(words(second.doc)).toBe('Opening your workspace…');
  await vi.advanceTimersByTimeAsync(0);
  expect(second.reload).toHaveBeenCalledOnce();
});

it('asks for each start script again before it reloads, and reloads whatever comes of it', async () => {
  // WebKit fails them again after the reload, without asking, when it doesn't.
  const files = ['index-1', 'vendor-1'].map(
    (name) => `http://row-bot.test/app-v2/assets/${name}.js`,
  );
  const withScripts = (kept?: Map<string, string>) => {
    const start = startPage({ kept });
    start.doc.head.innerHTML = `<script type="module" src="${files[0]}"></script><link rel="modulepreload" href="${files[1]}">`;
    const asked = () =>
      start.page.fetch.mock.calls
        .map(([url]) => url)
        .filter((url) => files.includes(url));
    return { ...start, asked };
  };
  const first = withScripts();
  let answer = () => {};
  first.page.fetch.mockImplementation(async (url) => {
    if (url === files[0]) throw new TypeError('Failed to fetch');
    if (url === files[1]) await new Promise<void>((done) => (answer = done));
    return new Response('');
  });
  await first.hears('error');
  expect(first.asked()).toEqual(files);
  expect(first.reload).not.toHaveBeenCalled();
  answer();
  await vi.advanceTimersByTimeAsync(0);
  expect(first.reload).toHaveBeenCalledOnce();

  const second = withScripts(first.kept);
  await second.hears('error');
  expect(second.asked()).toEqual([]);
  second.doc.querySelector('button')!.click();
  await vi.advanceTimersByTimeAsync(0);
  expect(second.asked()).toEqual(files);
  expect(second.reload).toHaveBeenCalledOnce();
});

it('waits for the page to be read before it says so', async () => {
  const { hears, doc } = startPage({ reachable: false, ready: 'loading' });
  await hears('error');
  expect(words(doc)).toBe('Opening your workspace…');
  doc.dispatchEvent(new Event('DOMContentLoaded'));
  expect(words(doc)).toContain('Your workspace didn’t open');
});

it('stays on its own page when Row-Bot can’t be reached or the reload can’t be remembered', async () => {
  for (const without of [{ reachable: false }, { storage: false }]) {
    const { hears, reload, doc } = startPage(without);
    await hears('error');
    expect(reload).not.toHaveBeenCalled();
    expect(words(doc)).toContain('Your workspace didn’t open');
  }
});

it('may reload by itself again once a start has worked', async () => {
  const failed = startPage();
  await failed.hears('error');
  const worked = startPage({ kept: failed.kept });
  await worked.hears('load');
  const later = startPage({ kept: failed.kept });
  await later.hears('error');
  expect(later.reload).toHaveBeenCalledOnce();
});

it('leaves an app that has started alone, and other files that fail', async () => {
  const { hears, reload, doc } = startPage();
  for (const tag of ['img', 'link']) await hears('error', tag, '');
  await hears('error', 'script', '');
  await hears('load');
  await hears('error');
  await vi.advanceTimersByTimeAsync(120_000);
  expect(reload).not.toHaveBeenCalled();
  expect(words(doc)).toBe('Opening your workspace…');
});

it('keeps trying slowly, and only while Row-Bot answers, on a page with nowhere to say it', async () => {
  const body = '<div id="root"></div>';
  const first = startPage({ body });
  await first.hears('error');
  expect(first.reload).toHaveBeenCalledOnce();

  const { page, hears, reload, doc } = startPage({
    kept: first.kept,
    body,
    reachable: false,
  });
  await hears('error');
  await vi.advanceTimersByTimeAsync(95_000);
  expect(reload).not.toHaveBeenCalled();
  page.reachable = true;
  await vi.advanceTimersByTimeAsync(30_000);
  expect(reload).toHaveBeenCalledOnce();
  expect(words(doc)).toBe('');
});
