/* global self, caches, fetch, Response, URL, document, location, addEventListener, AbortController, setTimeout, clearTimeout */
/* Row-Bot PWA v1: immutable public build assets only. */
const CACHE_PREFIX = 'row-bot-public-shell-';
const CACHE_NAME = `${CACHE_PREFIX}v1`;
const IMMUTABLE_ASSET =
  /^\/app-v2\/assets\/(?:[A-Za-z0-9_-]+\/)*[A-Za-z0-9_.-]+-[A-Za-z0-9_-]{8,}\.(?:js|css|svg|png|jpg|jpeg|webp|ico|woff2?)$/;

// Row-Bot didn't answer at all: the address the person opened shows this page
// instead, and opens by itself once Row-Bot is back. The card is the one of the
// connect pages (access/setup_page.py); all of it is in here, so nothing is kept.
const OFFLINE_STYLE = `
:root {
  color-scheme: light dark;
  --canvas: #F3F5F7; --surface: #FFFFFF; --text: #141922; --text-2: #3A4351;
  --hairline: #0F172A14; --accent: #285E8A; --on-accent: #FFFFFF;
  --shadow: 0 1px 2px -1px #0F172A1F, 0 12px 32px -18px #0F172A40;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", sans-serif;
}
@media (prefers-color-scheme: dark) {
  :root {
    --canvas: #0B0E13; --surface: #11151C; --text: #E8EBF0; --text-2: #BCC4CF;
    --hairline: #FFFFFF12; --accent: #78B8F2; --on-accent: #0B0E13;
    --shadow: inset 0 1px 0 #FFFFFF0D, 0 16px 40px -16px #00000099;
  }
}
* { box-sizing: border-box; }
body {
  margin: 0; min-height: 100vh; min-height: 100dvh; display: flex; align-items: center; justify-content: center;
  padding: 32px 16px; background: var(--canvas); color: var(--text); -webkit-text-size-adjust: 100%;
}
main {
  width: 100%; max-width: 420px; padding: 32px; border: 1px solid var(--hairline); border-radius: 16px;
  background: var(--surface); box-shadow: var(--shadow); text-align: center;
}
svg { display: block; width: 56px; height: 56px; margin: 0 auto 20px; }
h1 { margin: 0; font-size: 26px; line-height: 32px; font-weight: 600; letter-spacing: -0.01em; text-wrap: balance; }
p { margin: 8px 0 0; color: var(--text-2); font-size: 15px; line-height: 24px; text-wrap: balance; }
button {
  width: 100%; height: 44px; margin-top: 24px; border: 0; border-radius: 8px; background: var(--accent);
  color: var(--on-accent); font: inherit; font-size: 15px; font-weight: 600; cursor: pointer;
}
button:hover { filter: brightness(1.08); }
button:active { filter: brightness(0.95); }
button:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
`;

// Row-Bot's glyph, drawn: a picture would be a file from outside the page.
const OFFLINE_GLYPH = `<svg viewBox="0 0 54 54" aria-hidden="true">${[1, 19, 37]
  .flatMap((y) => [1, 19, 37].map((x) => [x, y]))
  .map(
    ([x, y]) =>
      `<rect x="${x}" y="${y}" width="16" height="16" rx="4" fill="${x === 19 && y === 19 ? '#0B2B3A' : '#2F3B4A'}"/>`,
  )
  .join(
    '',
  )}<rect x="19" y="19" width="16" height="16" rx="4" fill="none" stroke="#2BB3D6"/><circle cx="24" cy="27" r="2.2" fill="#6FF0E6"/><circle cx="30" cy="27" r="2.2" fill="#6FF0E6"/></svg>`;

// Runs in the page, not here. It asks for the app's manifest, which Row-Bot
// gives without a sign-in: an error, or a page something else answers with, is
// not Row-Bot being back.
function openWhenBack() {
  let looking = false;
  let next;
  const look = async () => {
    clearTimeout(next);
    if (looking || document.hidden) return;
    looking = true;
    const limit = new AbortController();
    const over = setTimeout(() => limit.abort(), 5000);
    try {
      const answer = await fetch('/app-v2/app.webmanifest', {
        cache: 'no-store',
        signal: limit.signal,
      });
      const type = answer.headers.get('Content-Type') ?? '';
      if (answer.ok && type.startsWith('application/manifest+json')) {
        location.reload();
        return;
      }
    } catch {
      // Still away.
    } finally {
      clearTimeout(over);
      looking = false;
    }
    next = setTimeout(look, 3000);
  };
  document.querySelector('button').addEventListener('click', () => {
    location.reload();
  });
  document.addEventListener('visibilitychange', look);
  addEventListener('online', look);
  next = setTimeout(look, 3000);
}

const offline = () => {
  // On Row-Bot's own computer only Row-Bot can be missing. Any other device
  // can't tell that from a lost connection.
  const here = /^(?:localhost|.+\.localhost|127\..+|\[::1\])$/.test(
    self.location.hostname,
  );
  const title = here ? 'Row-Bot isn’t running' : 'Row-Bot can’t be reached';
  const text = here
    ? 'Start Row-Bot on this computer. This page opens it as soon as it’s back.'
    : 'It may not be running on your computer, or a connection is missing. This page opens it as soon as it’s back.';
  return new Response(
    `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"><meta name="theme-color" content="#F3F5F7" media="(prefers-color-scheme: light)"><meta name="theme-color" content="#0B0E13" media="(prefers-color-scheme: dark)"><title>${title}</title><style>${OFFLINE_STYLE}</style></head><body><main>${OFFLINE_GLYPH}<h1>${title}</h1><p>${text}</p><button type="button">Try again</button></main><script>(${openWhenBack})()</script></body></html>`,
    {
      status: 503,
      headers: {
        'Cache-Control': 'no-store',
        'Content-Security-Policy':
          "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; form-action 'none'",
        'Content-Type': 'text/html; charset=utf-8',
        'Referrer-Policy': 'no-referrer',
        'X-Content-Type-Options': 'nosniff',
      },
    },
  );
};

// A new worker takes over at once: pages come from the network and parts by
// their content-named files, so it changes nothing an open page runs, and a
// page on an older build reloads itself when it needs to (stale-build.ts).
self.addEventListener('install', () => {
  void self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((names) =>
        Promise.all(
          names
            .filter(
              (name) => name.startsWith(CACHE_PREFIX) && name !== CACHE_NAME,
            )
            .map((name) => caches.delete(name)),
        ),
      )
      .then(() => self.clients.claim()),
  );
});

self.addEventListener('fetch', (event) => {
  const request = event.request;
  if (request.method !== 'GET') return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (request.mode === 'navigate') {
    event.respondWith(fetch(request).catch(offline));
    return;
  }
  if (!IMMUTABLE_ASSET.test(url.pathname)) return;
  event.respondWith(asset(event, request));
});

// An asset the network couldn't give is answered as unavailable, never as an
// error of this worker's: the page meets the same failed image or part either
// way (and asks for a part again, `loadedPage`), and a page being left, whose
// downloads Firefox fails as it fails them without a network, logs nothing.
// Firefox takes an answer for a script or a stylesheet only with its type.
// The answer goes once the whole asset is here: Firefox logs an error of this
// worker's when a page goes while an answer is still coming in.
const TYPES = { script: 'text/javascript', style: 'text/css' };
const unavailable = (request) =>
  new Response('', {
    status: 503,
    headers: {
      'Cache-Control': 'no-store',
      ...(TYPES[request.destination] && {
        'Content-Type': TYPES[request.destination],
      }),
    },
  });

// The cache only saves a download: one that can't be opened, read or written
// leaves the asset to the network, and the answer never waits for its copy.
async function asset(event, request) {
  const cache = await caches.open(CACHE_NAME).catch(() => null);
  const cached = await cache?.match(request).catch(() => undefined);
  if (cached) return cached;
  let response;
  try {
    response = await fetch(request);
  } catch {
    return unavailable(request);
  }
  const policy = response.headers.get('Cache-Control') ?? '';
  if (
    cache &&
    response.ok &&
    response.type === 'basic' &&
    /(?:^|,)\s*public\b/i.test(policy) &&
    /(?:^|,)\s*immutable\b/i.test(policy)
  )
    event.waitUntil(
      cache.put(request, response.clone()).catch(() => undefined),
    );
  try {
    await response.clone().arrayBuffer();
  } catch {
    return unavailable(request);
  }
  return response;
}

// Notifications on this device (D8): each push was encrypted for this browser,
// which decrypts it before this runs. It carries a short title, one line and
// the place in Row-Bot it is about; a push without them shows Row-Bot's own
// generic words. One notice per place: a newer one replaces it.
const HOME = '/app-v2/';
const PLACE =
  /^\/app-v2\/(?:conversations\/[A-Za-z0-9%._~-]{1,256}|\?tab=overview#for-you)?$/;

const noticeOf = (data) => {
  let value = null;
  try {
    value = data ? data.json() : null;
  } catch {
    value = null;
  }
  const text = (field, limit) =>
    typeof value?.[field] === 'string'
      ? value[field].trim().slice(0, limit)
      : '';
  const title = text('title', 60);
  const path = text('path', 300);
  return {
    title: title || 'Row-Bot',
    body: title ? text('body', 120) : 'Row-Bot is waiting for you.',
    path: PLACE.test(path) ? path : HOME,
  };
};

self.addEventListener('push', (event) => {
  const notice = noticeOf(event.data);
  event.waitUntil(
    self.registration.showNotification(notice.title, {
      body: notice.body,
      icon: '/app-v2/icon-192.png',
      badge: '/app-v2/icon-192.png',
      tag: `row-bot:${notice.path}`,
      renotify: true,
      data: { path: notice.path },
    }),
  );
});

// Tapping a notice opens the place it is about: in an open Row-Bot window
// when there is one, otherwise in a new one.
self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const path = event.notification.data?.path;
  const target = new URL(
    PLACE.test(path ?? '') ? path : HOME,
    self.location.origin,
  ).href;
  event.waitUntil(
    self.clients
      .matchAll({ type: 'window', includeUncontrolled: true })
      .then((windows) => {
        const open = windows.find(
          (client) => new URL(client.url).origin === self.location.origin,
        );
        if (!open) return self.clients.openWindow(target);
        return open
          .focus()
          .then((client) =>
            client.url === target || typeof client.navigate !== 'function'
              ? client
              : client.navigate(target).catch(() => client),
          );
      }),
  );
});
