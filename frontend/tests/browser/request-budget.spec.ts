import type { Page, Request } from '@playwright/test';
import { expect, test, writeEvidence } from './evidence';
import { asPairedPhone, onPhone, PHONES } from './phone-helpers';
import { fixtureHeaders } from './surface-helpers';
import {
  composer,
  fixtureState,
  newConversation,
  releaseProducer,
  type FixtureCall,
} from './unified-helpers';

/*
 * The client's background reads stay within a budget. Opening the app reads
 * what the first screen shows first and the rest a moment later; a reply
 * reads the sidebar's list once per burst of changes the list shows.
 *
 * Each number is a measured count plus a small margin. A deliberate raise
 * edits the number here, so a reviewer sees it.
 */

// API requests from opening the app on a conversation until it is idle:
// measured 34-35 (35 before: the deferred reads still come, a moment later),
// then 39: Learning is on from the start (O195) and reads its state and the
// open chat's Teach state (two reads, both within the first screen's budget).
const OPEN_BUDGET = 41;
// Of those, the requests sent before the first read the first screen doesn't
// show: measured 19-21. Before, Proactive and Monitor went 4th, ahead of the
// open conversation (the spec's order checks fail there).
const FIRST_SCREEN_BUDGET = 24;
// API requests during one scripted reply (four model steps, each with a tool
// step and a picture or video), from Send until idle, counted per what the
// live stream delivered rather than in one total:
// - Acknowledgements are paced, at most one a second while updates flow
//   (acknowledgements.ts): a slower reply sends more. Counted on their own,
//   within the reply's seconds.
// - A saved step the client sees on its own (transcript.checkpoint or
//   .settled) is a reset: it subscribes again for the server's snapshot, opens
//   its stream, retires the old subscription and re-reads the conversation and
//   its workspace (five requests, beside its acknowledgement). Steps saved
//   close together arrive as one snapshot, so a slower runner sees more resets
//   for the same reply: measured 3-5 locally, 6 once on a CI runner.
// - The rest: measured 27-28 locally, 31-32 when a finished generation was
//   seen on its own rather than within a reset's snapshot (one more re-read of
//   the workspace, with the queue and composer reads that follow it). A real
//   extra request per step still trips it.
const REPLY_BUDGET = 34;
// Resets during the reply: one per save at most (the message sent, four steps
// and the settled answer).
const REPLY_RESET_BUDGET = 6;
const PER_RESET = 5;
const ACK = /^PUT \/api\/v1\/subscriptions\/[^/]+\/ack$/;
const SUBSCRIBE = /^POST \/api\/v1\/conversations\/[^/]+\/subscriptions$/;
// Of those, reads of the sidebar's list: the turn starting and its end, a
// burst each. Measured 2-3 (3 before, with 4 reads of the waits beside them).
const REPLY_LIST_BUDGET = 4;

// The client is idle when no API request has started for this long: longer
// than the reads the first screen doesn't show wait after it.
const QUIET_MS = 3_000;

// A conversation's Buddy follows its status on a 2-second timer while it is
// shown: a steady pace, not a burst, so it is counted on its own and never
// keeps the client from being idle.
const TIMED = /^GET \/api\/v1\/conversations\/[^/]+\/buddy$/;
// A player reads a video in as many parts as the browser likes, from an
// address the page asked for once: that request is counted, the parts aren't.
const PLAYED = /^GET \/api\/v1\/attachment-frames\//;
// What the first screen doesn't show: the sidebar's Monitor counts and
// agents, Buddy, Proactive and voice.
const LATER = [
  /^GET \/api\/v1\/monitor\/(attention|approvals)$/,
  /^GET \/api\/v1\/settings\/profiles$/,
  /^GET \/api\/v1\/voice\/dictation\/capability$/,
  /^(GET|POST) \/api\/v1\/proactive\//,
  /^GET \/api\/v1\/(conversations\/[^/]+\/)?buddy\//,
];
const LIST = 'GET /api/v1/conversations';

function counter(page: Page) {
  const paths: string[] = [];
  const timed: string[] = [];
  let last = Date.now();
  const listen = (request: Request) => {
    const url = new URL(request.url());
    // The live stream itself stays open: it is the channel, not a read.
    if (!url.pathname.startsWith('/api/') || url.pathname === '/api/v1/live')
      return;
    const path = `${request.method()} ${url.pathname}`;
    if (PLAYED.test(path)) return;
    if (TIMED.test(path)) {
      timed.push(path);
      return;
    }
    paths.push(path);
    last = Date.now();
  };
  page.on('request', listen);
  return {
    paths,
    timed,
    lastAt: () => last,
    reset() {
      paths.length = 0;
      timed.length = 0;
      last = Date.now();
    },
    async idle() {
      await expect
        .poll(() => Date.now() - last, { timeout: 30_000, intervals: [250] })
        .toBeGreaterThanOrEqual(QUIET_MS);
    },
    stop() {
      page.off('request', listen);
    },
  };
}

const tally = (paths: string[]) =>
  Object.entries(
    paths.reduce<Record<string, number>>((counts, path) => {
      const key = path.replace(/\/[0-9a-f-]{12,}(?=\/|$)/g, '/{id}');
      counts[key] = (counts[key] ?? 0) + 1;
      return counts;
    }, {}),
  ).sort((a, b) => b[1] - a[1]);

test('opening the app and one reply stay within their request budgets', async ({
  page,
}, info) => {
  test.skip(
    info.project.name !== 'chromium-desktop',
    'One window size measures the budget.',
  );
  test.setTimeout(120_000);
  const id = await newConversation(page);

  // Open the app on a conversation, as a reload does, once the page before
  // it has finished its own reads.
  const requests = counter(page);
  await requests.idle();
  requests.reset();
  await page.goto(`/app-v2/conversations/${id}`);
  await expect(composer(page)).toBeVisible();
  await requests.idle();
  const opening = [...requests.paths];
  const later = opening.findIndex((path) =>
    LATER.some((pattern) => pattern.test(path)),
  );
  const firstScreen = later < 0 ? opening : opening.slice(0, later);

  // One scripted reply: four model steps, each with a tool step and media.
  requests.reset();
  const sent = Date.now();
  await composer(page).fill('turn steps fixture');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  const log = page.getByRole('log', { name: 'Conversation' });
  await expect(
    log.getByText('Next, a shorter cut with captions.', { exact: true }),
  ).toBeVisible();
  let held: FixtureCall | undefined;
  await expect
    .poll(async () => {
      held = (await fixtureState(page)).calls
        .filter((call) => call.case === 'turn-steps')
        .at(-1);
      return Boolean(held);
    })
    .toBe(true);
  await releaseProducer(page, held!);
  await expect(
    log.getByText(
      'Here are the three videos and the still. The shorter cut with captions is the one to share.',
      { exact: true },
    ),
  ).toBeVisible();
  await requests.idle();
  const all = [...requests.paths];
  const seconds = Math.ceil((requests.lastAt() - sent) / 1000);
  requests.stop();
  const acks = all.filter((path) => ACK.test(path)).length;
  const resets = all.filter((path) => SUBSCRIBE.test(path)).length;
  const reply = all.filter((path) => !ACK.test(path));
  const rest = reply.length - PER_RESET * resets;
  const listReads = reply.filter((path) => path === LIST).length;

  await writeEvidence(info, 'request-budget', {
    opening: {
      count: opening.length,
      firstScreen: firstScreen.length,
      order: opening.map((path) => path.replace(/\/[0-9a-f-]{12,}/g, '/{id}')),
      paths: tally(opening),
    },
    reply: {
      count: all.length,
      acks,
      seconds,
      resets,
      rest,
      listReads,
      buddyTimer: requests.timed.length,
      paths: tally(all),
    },
  });
  // The first screen's own reads went first: the list and the open conversation.
  expect(firstScreen).toContain(LIST);
  expect(
    firstScreen.some((path) =>
      /^GET \/api\/v1\/conversations\/[^/]+\/open$/.test(path),
    ),
  ).toBe(true);
  expect(
    later,
    'The reads the first screen doesn’t show still come',
  ).toBeGreaterThan(0);
  expect(firstScreen.length, JSON.stringify(firstScreen)).toBeLessThanOrEqual(
    FIRST_SCREEN_BUDGET,
  );
  expect(opening.length, JSON.stringify(tally(opening))).toBeLessThanOrEqual(
    OPEN_BUDGET,
  );
  const reported = JSON.stringify({ acks, seconds, resets, paths: tally(all) });
  expect(resets, reported).toBeLessThanOrEqual(REPLY_RESET_BUDGET);
  // One a second while updates flow, and one as each subscription opens.
  expect(acks, reported).toBeLessThanOrEqual(seconds + resets + 1);
  expect(rest, reported).toBeLessThanOrEqual(REPLY_BUDGET);
  expect(listReads).toBeLessThanOrEqual(REPLY_LIST_BUDGET);
});

// Reads from 14 taps on a phone, one after the other as fast as each page
// shows: Chats, five chats and back, Home, Chats, Home. Each chat and Home may
// read only what it shows: the taps share one allowance, so a read too many on
// one screen makes the next one wait. Measured 53-58 (102 before the reads of a
// chat that was left were held back and Home's Knowledge row became one read, 64
// before that held for its goal, files and Buddy too).
const TAPS_BUDGET = 64;
type Clocked = typeof window & {
  tapped?: { pressed: number; chats: number };
};

test.describe('a phone tapping on', () => {
  onPhone(PHONES[1]);
  test('14 taps stay within their reads, and Chats never waits behind them', async ({
    page,
  }, info) => {
    test.skip(
      info.project.name !== 'chromium-desktop',
      'One browser measures the budget.',
    );
    test.setTimeout(120_000);
    const titles = Array.from(
      { length: 5 },
      (_, n) => `Tapped ${n + 1} ${info.retry}`,
    );
    for (const title of titles) {
      const made = await page.request.post(
        `/__p3_fixture/named-conversation/${encodeURIComponent(title)}`,
        { headers: fixtureHeaders() },
      );
      expect(made.ok()).toBe(true);
    }
    await asPairedPhone(page);
    const requests = counter(page);
    // By the page's own clock: when a finger went down, when Chats came on the
    // page, and when each read went out.
    await page.addInitScript(() => {
      performance.setResourceTimingBufferSize(5_000);
      const at = ((window as Clocked).tapped = { pressed: 0, chats: 0 });
      addEventListener(
        'touchstart',
        (event) => {
          at.pressed = event.timeStamp;
        },
        { capture: true, passive: true },
      );
      let shown = false;
      new MutationObserver(() => {
        const now = Boolean(
          document.querySelector('[aria-label="Conversation library"]'),
        );
        if (now && !shown) at.chats = performance.now();
        shown = now;
      }).observe(document, { childList: true, subtree: true });
    });
    await page.goto('/app-v2/');
    const main = page.getByRole('navigation', { name: 'Main' });
    const library = page.getByRole('region', {
      name: 'Conversation library',
      exact: true,
    });
    const home = page.getByRole('textbox', { name: 'Ask Row-Bot' });
    await expect(home).toBeVisible();
    await requests.idle();
    requests.reset();

    const chats = async (go: () => Promise<unknown>) => {
      const before = requests.paths.length;
      await go();
      await expect(
        library.getByRole('link', { name: new RegExp(`^${titles[0]}`) }),
      ).toBeVisible();
      return before;
    };
    await chats(() => main.getByRole('link', { name: 'Chats' }).tap());
    for (const title of titles) {
      await library.getByRole('link', { name: new RegExp(`^${title}`) }).tap();
      await expect(composer(page)).toBeVisible();
      await chats(() => page.goBack());
    }
    await main.getByRole('link', { name: 'Home', exact: true }).tap();
    await expect(home).toBeVisible();
    const before = await chats(() =>
      main.getByRole('link', { name: 'Chats' }).tap(),
    );
    // Whatever still waits from the pages before, the list is asked for first.
    await expect
      .poll(() => requests.paths.slice(before).includes(LIST))
      .toBe(true);
    // From when Chats is on the page: until then it asks for no list, so
    // nothing can make it wait.
    const ahead = await page.evaluate(
      async (path) => {
        const { pressed, chats } = (window as Clocked).tapped!;
        const sent = () =>
          performance
            .getEntriesByType('resource')
            .map((entry) => ({
              at: entry.startTime,
              path: new URL(entry.name).pathname,
            }))
            .filter((read) => read.path.startsWith('/api/'))
            .sort((a, b) => a.at - b.at);
        const asked = () =>
          sent().find((read) => read.at >= pressed && read.path === path);
        // A read is on record once it is answered.
        for (let n = 0; !asked() && n < 200; n++)
          await new Promise((next) => setTimeout(next, 50));
        const list = asked()?.at;
        if (list === undefined) throw new Error('No list was asked for.');
        return (
          sent()
            .filter((read) => read.at >= chats && read.at < list)
            .map((read) => read.path)
            // The live channel has its own allowance.
            .filter((read) => !/\/(subscriptions|ack|events)$/.test(read))
        );
      },
      LIST.replace('GET ', ''),
    );
    await main.getByRole('link', { name: 'Home', exact: true }).tap();
    await expect(home).toBeVisible();
    await requests.idle();
    requests.stop();
    const reads = requests.paths.filter((path) => path.startsWith('GET '));
    await writeEvidence(info, 'request-budget-taps', {
      count: reads.length,
      ahead,
      paths: tally(reads),
    });
    expect(ahead).toEqual([]);
    // Buddy's look is asked for only where a Buddy shows: Home shows the last
    // chat's, and nobody sees those of the chats passed through.
    const looks = reads.filter((path) => /\/buddy\/packs$/.test(path));
    expect(looks.length, JSON.stringify(looks)).toBeLessThanOrEqual(1);
    expect(reads.length, JSON.stringify(tally(reads))).toBeLessThanOrEqual(
      TAPS_BUDGET,
    );
  });
});
