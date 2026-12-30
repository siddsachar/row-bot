import { renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, it } from 'vitest';
import type { ClientController } from '../../api/controller';
import { catchTyping, typedAheadFor, useTypedAhead } from './typed-ahead';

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
