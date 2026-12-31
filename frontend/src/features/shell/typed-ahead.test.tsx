import { fireEvent, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { ClientController } from '../../api/controller';
import {
  catchTyping,
  handPress,
  typedAheadFor,
  useTypedAhead,
} from './typed-ahead';

let page: HTMLElement;
beforeEach(() => {
  page = document.createElement('main');
  // The class the field is hidden with, as the app's style sheet has it.
  page.innerHTML =
    '<style>.visually-hidden { white-space: nowrap }</style><button>New chat</button><textarea id="message"></textarea>';
  document.body.append(page);
});
afterEach(() => page.remove());

const waiting = () =>
  document.querySelector<HTMLTextAreaElement>('textarea.visually-hidden')!;

it('keeps every space and line break typed before the message field is there, and never collapses them', () => {
  let text = '';
  const controller = {
    getDraft: () => ({ text }),
  } as unknown as ClientController;
  catchTyping();
  const field = waiting();
  expect(field).toHaveFocus();
  // Where spaces collapse, WebKit writes some of them as no-break spaces.
  expect(getComputedStyle(field).whiteSpace).toBe('pre-wrap');
  field.value = ' Two  spaces \n and one at the end ';
  typedAheadFor('chat-1', (typed) => (text = typed));

  const message = page.querySelector<HTMLTextAreaElement>('#message')!;
  renderHook(() => useTypedAhead('chat-1', { current: message }, controller));
  expect(message).toHaveFocus();
  expect(message.value).toBe(' Two  spaces \n and one at the end ');
  expect(waiting()).toBeNull();
});

it.each([
  ['', 'Book it', true],
  // Not seen as they typed: the box says that it wasn't sent.
  ['An old draft. ', 'An old draft. Book it', false],
])(
  'Enter typed right after a press on a chat in the list goes there, over the draft "%s" (U170)',
  (old, text, goes) => {
    const drafts = new Map([['chat-2', { text: old, attachments: [] }]]);
    const controller = {
      getDraft: (id: string) => drafts.get(id) ?? { text: '', attachments: [] },
      setDraft: (id: string, draft: { text: string; attachments: [] }) =>
        drafts.set(id, draft),
    } as unknown as ClientController;
    const message = page.querySelector<HTMLTextAreaElement>('#message')!;
    const pressed = vi.fn();
    const chat = renderHook(
      ({ id }) =>
        useTypedAhead(id, { current: message }, controller, undefined, pressed),
      { initialProps: { id: 'chat-1' } },
    );
    const link = document.createElement('button');
    link.className = 'nav-conversation-link';
    page.append(link);
    window.history.pushState(null, '', '/conversations/chat-2');
    link.focus();
    fireEvent.click(link);
    fireEvent.keyDown(link, { key: 'B' });
    const field = waiting();
    expect(field).toHaveFocus();
    field.value = 'Book it';
    fireEvent.keyDown(field, { key: 'Enter' });
    chat.rerender({ id: 'chat-2' });
    expect(drafts.get('chat-2')!.text).toBe(text);
    expect(pressed).toHaveBeenCalledOnce();
    const [press] = pressed.mock.calls[0];
    expect(press).toMatchObject({ text });
    expect(press.at > 0).toBe(goes);
    window.history.pushState(null, '', '/');
  },
);

it('a press for a chat they left before it showed doesn’t go later (U170)', () => {
  const pressed = vi.fn();
  const chat = renderHook(
    ({ id }) =>
      useTypedAhead(
        id,
        { current: null },
        {} as ClientController,
        undefined,
        pressed,
      ),
    { initialProps: { id: 'chat-1' } },
  );
  handPress('chat-2', { text: 'Book it', at: Date.now() });
  chat.rerender({ id: 'chat-1' });
  expect(pressed).not.toHaveBeenCalled();
  chat.rerender({ id: 'chat-3' });
  chat.rerender({ id: 'chat-2' });
  expect(pressed.mock.calls).toEqual([
    [expect.objectContaining({ text: 'Book it', at: 0 })],
  ]);
});
