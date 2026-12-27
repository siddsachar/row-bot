import { afterEach, beforeEach, expect, it, onTestFinished, vi } from 'vitest';
import { ClientController } from './controller';
import { deviceDrafts } from './device-drafts';
import { FixtureTransport } from './fixtures';
import type { CommandReceipt, DraftSave, DraftView } from './types';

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
    if (!this.link.up) throw { code: 'draft_save_failed' };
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
  async receipt(id: string): Promise<CommandReceipt> {
    const status = this.arrived.get(id);
    if (!status) throw { code: 'not_found' };
    return { command_id: id, conversation_id: CHAT, status };
  }
}

const drafts = new Map<string, DraftView>();
const arrived = new Map<string, CommandReceipt['status']>();
const link = { up: true };
const pages: ClientController[] = [];
const settled = async () => {
  for (let i = 0; i < 60; i++) await Promise.resolve();
};
/** The app opened anew in this browser: only what the browser and Row-Bot kept is there. */
async function page(id = CHAT) {
  pages.splice(0).forEach((open) => open.dispose());
  const value = new ClientController(
    new Server(drafts, link, arrived),
    () => 1,
  );
  pages.push(value);
  value.keepDraftsOnDevice(deviceDrafts);
  value.setVisible(false);
  await value.start();
  await value.selectConversation(id);
  await settled();
  return value;
}
const instance = (value: ClientController) =>
  value.getSnapshot().handshake!.instance_id;
const write = (value: ClientController, text: string, id = CHAT) =>
  value.setDraft(id, { text, attachments: [] });

beforeEach(() => {
  localStorage.clear();
  drafts.clear();
  arrived.clear();
  link.up = true;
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

it('keeps nothing of an incognito chat, also one that turns incognito', async () => {
  const open = await page();
  link.up = false;
  write(open, 'Before it was private');
  expect(localStorage).toHaveLength(1);
  await open.intent(CHAT, 'conversation.incognito', { incognito: true }, '1');
  expect(localStorage).toHaveLength(0);
  await open.selectConversation(CHAT);
  await settled();
  write(open, 'Private');
  await settled();
  expect(localStorage).toHaveLength(0);
});

it('keeps the first message of a chat made here, before any list shows it, unless it is incognito', async () => {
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
    deviceDrafts.chats(instance(open)).map(([, kept]) => kept.text),
  ).toEqual(['First words']);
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
  deviceDrafts.clear();
  expect(localStorage).toHaveLength(1);
});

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
