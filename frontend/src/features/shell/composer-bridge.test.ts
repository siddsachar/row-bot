import { afterEach, expect, it, vi } from 'vitest';
import {
  registerPromptSender,
  sendPromptWhenOpen,
  setPromptReady,
} from './composer-bridge';

afterEach(() => vi.useRealTimers());

it.each([
  [9, 1],
  [11, 0],
])(
  'a press on the Home Board whose chat can take it %i minutes later is sent %i times (U37)',
  (minutes, times) => {
    vi.useFakeTimers();
    const chat = `chat-${minutes}`;
    const sent = vi.fn(() => true);
    const unregister = registerPromptSender(chat, sent);
    sendPromptWhenOpen(chat, 'Book it', { buy: true });
    expect(sent).not.toHaveBeenCalled();

    vi.setSystemTime(Date.now() + minutes * 60_000);
    setPromptReady(chat, true);
    setPromptReady(chat, false);
    setPromptReady(chat, true);

    expect(sent).toHaveBeenCalledTimes(times);
    unregister();
  },
);
