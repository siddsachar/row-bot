import { afterEach, beforeEach, expect, it, onTestFinished, vi } from 'vitest';
import { ClientController } from './controller';
import { deviceDrafts } from './device-drafts';
import { FixtureTransport } from './fixtures';
import type {
  CommandReceipt,
  DraftHandover,
  DraftHandoverRequest,
  DraftSave,
  DraftView,
} from './types';

const CHAT = 'conversation-a';

/** Row-Bot's own drafts, which a lost link stops from being saved. */
class Server extends FixtureTransport {
  constructor(
    readonly drafts: Map<string, DraftView>,
    readonly link: { up: boolean },
    readonly arrived: Map<string, CommandReceipt['status']>,
  ) {
    super({ conversationCount: 4 });
  }
  draft(id: string): Promise<DraftView> {
    // As Row-Bot does: it says that something waits, never what.
    if (waiting.has(id))
      return Promise.resolve({
        conversation_id: id,
        revision: '0',
        text: '',
        attachments: [],
        waiting: true,
      });
    return Promise.resolve(
      this.drafts.get(id) ?? {
        conversation_id: id,
        revision: '0',
        text: '',
        attachments: [],
      },
    );
  }
  async saveDraft(id: string, body: DraftSave): Promise<DraftView> {
    asked.push(body.text);
    if (!this.link.up) throw { code: 'draft_save_failed' };
    // As Row-Bot does: it has no draft of an incognito chat.
    if (this.conversations.find((row) => row.id === id)?.incognito)
      throw { code: 'draft_incognito' };
    const current = this.drafts.get(id)?.revision ?? '0';
    if (body.expected_revision !== current)
      throw { code: 'draft_revision_conflict' };
    const saved = {
      conversation_id: id,
      revision: String(Number(current) + 1),
      text: body.text,
      attachments: [],
    };
    this.drafts.set(id, saved);
    return saved;
  }
  async handOverDraft(
    id: string,
    { claim, kept }: DraftHandoverRequest,
  ): Promise<DraftHandover> {
    if (cut.at === (kept ? 'confirm' : 'ask')) throw { code: 'disconnected' };
    const text = waiting.get(id);
    const answer = (
      status: DraftHandover['status'],
      given = '',
    ): DraftHandover => ({
      conversation_id: id,
      status,
      revision: given && over.revision,
      text: given,
      attachments: [],
    });
    if (text === undefined)
      return answer(
        !kept ? 'none' : takenBy.has(claim) ? 'taken' : 'elsewhere',
      );
    if (!kept) return answer('yours', text);
    waiting.delete(id);
    takenBy.add(claim);
    if (cut.at === 'answer') throw { code: 'disconnected' };
    return answer('taken');
  }
  async receipt(id: string): Promise<CommandReceipt> {
    const status = this.arrived.get(id);
    if (!status) throw { code: 'not_found' };
    return { command_id: id, conversation_id: CHAT, status };
  }
}

const drafts = new Map<string, DraftView>();
const arrived = new Map<string, CommandReceipt['status']>();
const link = { up: true };
/** Unsent text of incognito chats that Row-Bot still has, and the windows that took one. */
const waiting = new Map<string, string>();
const takenBy = new Set<string>();
/** Where the link breaks while a window takes it over. */
const over = { revision: 'waiting-1' };
const cut: { at: '' | 'ask' | 'confirm' | 'answer' } = { at: '' };
/** Every text a page tried to save as a draft with Row-Bot. */
const asked: string[] = [];
const pages: ClientController[] = [];
const settled = async () => {
  for (let i = 0; i < 60; i++) await Promise.resolve();
};
/** The app opened anew in this browser: only what the browser and Row-Bot kept is there. */
async function page(id = CHAT, incognito = false) {
  pages.splice(0).forEach((open) => open.dispose());
  const server = new Server(drafts, link, arrived);
  server.conversations.find((row) => row.id === id)!.incognito = incognito;
  const value = new ClientController(server, () => 1);
  pages.push(value);
  value.keepDraftsOnDevice(deviceDrafts);
  value.setVisible(false);
  await value.start();
  await value.selectConversation(id);
  await settled();
  return value;
}
const KEPT = {
  text: 'Private',
  attachments: [],
  revision: null,
  sending: null,
};
const instance = (value: ClientController) =>
  value.getSnapshot().handshake!.instance_id;
const write = (value: ClientController, text: string, id = CHAT) =>
  value.setDraft(id, { text, attachments: [] });

/** The waiting text is the draft saved at *revision*. */
async function handOverAs(revision: string, work: () => Promise<unknown>) {
  over.revision = revision;
  await work();
  await settled();
  over.revision = 'waiting-1';
}

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  asked.length = 0;
  drafts.clear();
  arrived.clear();
  link.up = true;
  waiting.clear();
  takenBy.clear();
  cut.at = '';
});
afterEach(() => {
  pages.splice(0).forEach((open) => open.dispose());
  vi.restoreAllMocks();
});

it('brings back what was written and never saved, and saves it over the draft it was written on', async () => {
  let open = await page();
  write(open, 'Hello');
  await settled();
  // Saved by Row-Bot: the browser keeps no copy.
  expect(localStorage).toHaveLength(0);
  link.up = false;
  write(open, 'Hello world');
  await settled();
  link.up = true;

  open = await page();

  expect(open.getDraft(CHAT).text).toBe('Hello world');
  expect(open.getSnapshot().draftStatus).toBe('saved');
  expect(drafts.get(CHAT)?.text).toBe('Hello world');
  expect(localStorage).toHaveLength(0);
});

it('asks which to keep when the saved draft was changed elsewhere meanwhile', async () => {
  link.up = false;
  write(await page(), 'Written on the train');
  await settled();
  link.up = true;
  drafts.set(CHAT, {
    conversation_id: CHAT,
    revision: '7',
    text: 'Written at the desk',
    attachments: [],
  });

  const open = await page();

  expect(open.getSnapshot().draftStatus).toBe('conflict');
  expect(open.getDraft(CHAT).text).toBe('Written on the train');
});

it.each([
  ['Row-Bot never got it: it is back in the composer', undefined, 'On its way'],
  ['Row-Bot refused it: it is back in the composer', 'rejected', 'On its way'],
  ['Row-Bot has it: it is not written twice', 'accepted', ''],
] as const)(
  'the app closes with a message on its way. %s',
  async (_how, status, text) => {
    let open = await page();
    open.holdSending(CHAT, 'command-1', {
      text: 'On its way',
      attachments: [],
    });
    write(open, '');
    await settled();
    if (status) arrived.set('command-1', status);

    open = await page();

    expect(open.getDraft(CHAT).text).toBe(text);
    await settled();
    // One Row-Bot doesn't know is asked about a little longer: it can still arrive.
    expect(localStorage).toHaveLength(status ? 0 : 1);
  },
);

/** The page closes right after Send; opened again, Row-Bot doesn't know the message yet. */
async function closedWhileSending() {
  let open = await page();
  open.holdSending(CHAT, 'command-1', { text: 'On its way', attachments: [] });
  write(open, '');
  await settled();
  vi.useFakeTimers();
  onTestFinished(() => void vi.useRealTimers());
  open = await page();
  expect(open.getDraft(CHAT).text).toBe('On its way');
  return open;
}

it.each([
  ['', ''],
  [' and what was typed after it', 'and what was typed after it'],
])(
  'takes a message that arrives late out of the composer again, with “%s” after it',
  async (after, left) => {
    const open = await closedWhileSending();
    write(open, `On its way${after}`);
    arrived.set('command-1', 'accepted');

    await vi.advanceTimersByTimeAsync(1_000);

    expect(open.getDraft(CHAT).text).toBe(left);
    expect(await open.arrivedMeanwhile(CHAT)).toBe(false);
  },
);

it('takes it out also when the page was opened once more meanwhile', async () => {
  await closedWhileSending();
  const open = await page();
  expect(open.getDraft(CHAT).text).toBe('On its way');
  arrived.set('command-1', 'accepted');
  await vi.advanceTimersByTimeAsync(1_000);
  expect(open.getDraft(CHAT).text).toBe('');
  expect((await page()).getDraft(CHAT).text).toBe('');
});

it.each([
  ['closed at once', false],
  ['closed after the text was saved', true],
])(
  'takes a message out of the composer that a closing page had put back, %s',
  async (_when, saved) => {
    let open = await page();
    open.holdSending(CHAT, 'command-1', {
      text: 'On its way',
      attachments: [],
    });
    write(open, '');
    await settled();
    // The page closes: its request fails, and the text goes back.
    write(open, 'On its way');
    open.sendingBack(CHAT, 'command-1');
    if (saved) await settled();
    arrived.set('command-1', 'accepted');

    open = await page();
    await settled();

    expect(open.getDraft(CHAT).text).toBe('');
    expect((await page()).getDraft(CHAT).text).toBe('');
  },
);

it('says before a second Send that the message arrived meanwhile', async () => {
  const open = await closedWhileSending();
  arrived.set('command-1', 'accepted');

  expect(await open.arrivedMeanwhile(CHAT)).toBe(true);

  expect(open.getDraft(CHAT).text).toBe('');
});

it('leaves a message that never arrived in the composer, for the person to send', async () => {
  const open = await closedWhileSending();
  await vi.advanceTimersByTimeAsync(60_000);
  expect(open.getDraft(CHAT).text).toBe('On its way');
  expect(await open.arrivedMeanwhile(CHAT)).toBe(false);
  // Saved by Row-Bot again: this browser keeps no copy.
  expect(localStorage).toHaveLength(0);
});

it('leaves words that were changed meanwhile alone', async () => {
  const open = await closedWhileSending();
  write(open, 'Something else');
  arrived.set('command-1', 'accepted');
  await vi.advanceTimersByTimeAsync(60_000);
  expect(open.getDraft(CHAT).text).toBe('Something else');
});

it('keeps a message on its way while nobody can say whether it arrived', async () => {
  let open = await page();
  open.holdSending(CHAT, 'command-1', { text: 'On its way', attachments: [] });
  write(open, '');
  arrived.set('command-1', 'uncertain' as CommandReceipt['status']);

  open = await page();
  expect(open.getDraft(CHAT).text).toBe('');
  arrived.clear();
  open = await page();
  expect(open.getDraft(CHAT).text).toBe('On its way');
});

it('keeps an incognito chat’s text in this window alone, through a reload, until it is sent', async () => {
  let open = await page(CHAT, true);
  write(open, 'Private');
  await settled();
  expect(open.getSnapshot().draftStatus).toBe('saved');
  expect(open.hasUnsavedDraft()).toBe(false);

  open = await page(CHAT, true);
  await settled();
  expect(open.getDraft(CHAT).text).toBe('Private');
  expect(open.getSnapshot().draftStatus).toBe('saved');

  open.holdSending(CHAT, 'command-1', { text: 'Private', attachments: [] });
  write(open, '');
  expect(sessionStorage).toHaveLength(1);
  open.releaseSending(CHAT, 'command-1');
  expect(sessionStorage).toHaveLength(0);
  expect(localStorage).toHaveLength(0);
  expect(asked).toEqual([]);
});

it('keeps the text here when the chat turns incognito, and gives it to nobody after it is turned off', async () => {
  const open = await page();
  write(open, 'Written before');
  await settled();
  const revision = () => open.getSnapshot().conversation!.revision;
  await open.intent(
    CHAT,
    'conversation.incognito',
    { incognito: true },
    revision(),
  );
  // Row-Bot gives its copy to nobody else; the person still sees what they wrote.
  drafts.delete(CHAT);
  await open.selectConversation(CHAT);
  expect(open.getDraft(CHAT).text).toBe('Written before');
  write(open, 'Written before, and in private');
  await settled();

  await open.intent(
    CHAT,
    'conversation.incognito',
    { incognito: false },
    revision(),
  );
  await open.selectConversation(CHAT);
  await settled();
  expect(open.getDraft(CHAT).text).toBe('Written before, and in private');
  expect(asked).toEqual(['Written before']);
  expect(localStorage).toHaveLength(0);

  // An everyday chat again: what they write now goes on to their other devices.
  write(open, 'For everyone');
  await settled();
  expect(drafts.get(CHAT)?.text).toBe('For everyone');
  expect(sessionStorage).toHaveLength(0);
});

it('keeps the text here when another device turned the chat incognito', async () => {
  const open = await page();
  const transport = (open as unknown as { transport: Server }).transport;
  transport.conversations.find((row) => row.id === CHAT)!.incognito = true;
  write(open, 'Not yet known here');
  await settled();
  expect(drafts.has(CHAT)).toBe(false);
  expect(open.getSnapshot().draftStatus).toBe('saved');
  expect(open.getDraft(CHAT).text).toBe('Not yet known here');
  expect(localStorage).toHaveLength(0);
  write(open, 'Not yet known here, going on');
  await settled();
  expect(asked).toEqual(['Not yet known here']);
});

it('takes the text an older version saved, once, and shows it only when Row-Bot has deleted its own', async () => {
  waiting.set(CHAT, 'Written in 5.5');
  const open = await page(CHAT, true);
  expect(open.getDraft(CHAT).text).toBe('Written in 5.5');
  expect(waiting.size).toBe(0);
  expect(localStorage).toHaveLength(0);
  // The person's other window finds nothing, and this one keeps it through a reload.
  const mine = { ...sessionStorage };
  sessionStorage.clear();
  expect((await page(CHAT, true)).getDraft(CHAT).text).toBe('');
  Object.entries(mine).forEach(([key, value]) =>
    sessionStorage.setItem(key, value),
  );
  expect((await page(CHAT, true)).getDraft(CHAT).text).toBe('Written in 5.5');
  expect(asked).toEqual([]);
});

it.each(['ask', 'confirm', 'answer'] as const)(
  'loses nothing when taking it over is cut short (%s)',
  async (at) => {
    waiting.set(CHAT, 'Written in 5.5');
    cut.at = at;
    let open = await page(CHAT, true);
    expect(open.getDraft(CHAT).text).toBe('');
    expect(waiting.has(CHAT)).toBe(at !== 'answer');
    cut.at = '';
    open = await page(CHAT, true);
    expect(open.getDraft(CHAT).text).toBe('Written in 5.5');
    expect(waiting.size).toBe(0);
  },
);

it('leaves it with Row-Bot when another window has taken it, or this one cannot keep it', async () => {
  waiting.set(CHAT, 'Written in 5.5');
  cut.at = 'confirm';
  await page(CHAT, true);
  waiting.delete(CHAT); // Another window came first.
  cut.at = '';
  expect((await page(CHAT, true)).getDraft(CHAT).text).toBe('');
  expect(sessionStorage).toHaveLength(0);

  waiting.set(CHAT, 'Written in 5.5');
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
    throw new DOMException('full', 'QuotaExceededError');
  });
  expect((await page(CHAT, true)).getDraft(CHAT).text).toBe('');
  expect(waiting.get(CHAT)).toBe('Written in 5.5');
});

it('leaves it with Row-Bot when this device is signed out before it was handed over', async () => {
  waiting.set(CHAT, 'Written in 5.5');
  cut.at = 'confirm';
  await page(CHAT, true);
  expect(sessionStorage).toHaveLength(1);
  deviceDrafts.clear();
  expect({ ...sessionStorage }).toEqual({ 'row-bot:signed-out:v1': 'cleared' });
  expect(waiting.get(CHAT)).toBe('Written in 5.5');
});

it('puts the text it takes above what was written here meanwhile, but not above its own newer words', async () => {
  cut.at = 'ask';
  waiting.set(CHAT, 'Written in 5.5');
  let open = await page(CHAT, true);
  write(open, 'Written since');
  cut.at = '';
  await open.selectConversation(CHAT);
  await settled();
  expect(open.getDraft(CHAT).text).toBe('Written in 5.5\n\nWritten since');

  // Turned incognito here: the saved text is this window's own, also when it was changed since.
  open = await page('conversation-2');
  write(open, 'Saved words', 'conversation-2');
  await settled();
  link.up = false;
  write(open, 'Other words', 'conversation-2');
  await settled();
  waiting.set('conversation-2', 'Saved words');
  await handOverAs('1', () =>
    open.intent(
      'conversation-2',
      'conversation.incognito',
      { incognito: true },
      open.getSnapshot().conversation!.revision,
    ),
  );
  expect(open.getDraft('conversation-2').text).toBe('Other words');
  expect(waiting.size).toBe(0);
});

it('lets go of text it only read when another device turned the chat incognito', async () => {
  drafts.set(CHAT, {
    conversation_id: CHAT,
    revision: '3',
    text: 'From the other device',
    attachments: [],
  });
  const open = await page();
  expect(open.getDraft(CHAT).text).toBe('From the other device');
  // The other device has it now; Row-Bot has nothing left.
  drafts.delete(CHAT);
  const transport = (open as unknown as { transport: Server }).transport;
  transport.conversations.find((row) => row.id === CHAT)!.incognito = true;
  await open.selectConversation(CHAT);
  await settled();
  expect(open.getDraft(CHAT).text).toBe('');
  expect(sessionStorage).toHaveLength(0);
});

it('keeps the first message of a chat made here, before any list shows it, an incognito one in this window', async () => {
  const open = await page();
  for (const incognito of [false, true]) {
    const { conversation_id: made } = await open.intent(
      null,
      'conversation.create',
      incognito ? { incognito } : {},
      '0',
    );
    write(open, 'First words', made!);
  }
  expect(
    deviceDrafts
      .chats(instance(open))
      .map(([, kept, place]) => [kept.text, place]),
  ).toEqual([
    ['First words', 'browser'],
    ['First words', 'window'],
  ]);
});

it('forgets a deleted chat’s text, and all of it when this device signs out', async () => {
  const open = await page();
  link.up = false;
  write(open, 'For the first chat');
  await open.selectConversation('conversation-2');
  write(open, 'For the second chat', 'conversation-2');
  deviceDrafts.keepHome('some-row-bot', 'For Home');
  localStorage.setItem('row-bot:other', 'kept');
  expect(localStorage).toHaveLength(4);
  open.forgetConversation(CHAT);
  expect(localStorage).toHaveLength(3);
  deviceDrafts.keep('some-row-bot', 'private', KEPT, 'window');
  deviceDrafts.clear();
  expect(localStorage).toHaveLength(1);
  // Only the note for the connect page is left.
  expect({ ...sessionStorage }).toEqual({ 'row-bot:signed-out:v1': 'cleared' });
  deviceDrafts.clear();
  expect(sessionStorage.getItem('row-bot:signed-out:v1')).toBe('signed-out');
});

it.each([
  ['typed on', 'Hello wor', 'Hello world'],
  ['corrected', 'Hello wrold', 'Hello world'],
])(
  'takes a save whose answer was lost for its own (%s)',
  async (_how, sent, text) => {
    const open = await page();
    link.up = false;
    write(open, sent);
    await settled();
    // It had arrived all the same.
    drafts.set(CHAT, {
      conversation_id: CHAT,
      revision: '5',
      text: sent,
      attachments: [],
    });
    link.up = true;
    write(open, text);
    await settled();
    expect(open.getSnapshot().draftStatus).toBe('saved');
    expect(drafts.get(CHAT)?.text).toBe(text);
  },
);

it('keeps the 32 newest', () => {
  const clock = vi.spyOn(Date, 'now');
  for (let n = 0; n < 40; n++) {
    clock.mockReturnValue(n);
    deviceDrafts.keep('row-bot', `chat-${n}`, {
      text: `Text ${n}`,
      attachments: [],
      revision: null,
      sending: null,
    });
  }
  expect(deviceDrafts.chats('row-bot').map(([id]) => id)).toHaveLength(32);
  expect(deviceDrafts.read('row-bot', 'chat-7')).toBeNull();
  expect(deviceDrafts.read('row-bot', 'chat-8')?.text).toBe('Text 8');
});

it('goes on without it when this browser blocks storage', () => {
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
    throw new Error('blocked');
  });
  expect(() => deviceDrafts.keepHome('row-bot', 'Text')).not.toThrow();
  expect(deviceDrafts.readHome('row-bot')).toBe('');
});
