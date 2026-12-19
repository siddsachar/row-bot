import { expect, it } from 'vitest';
import { keyArgument, readableValue } from './tool-activity';

it('shows an empty nested value, which is still sent, and keeps list items apart', () => {
  expect(readableValue([{ title: 'Done', status: null }])).toBe(
    'title Done, status empty',
  );
  expect(readableValue(['a, b', 'c'])).toBe('"a, b", c');
  expect(readableValue(['a', 'b'])).toBe('a, b');
});

it('names the chat a message went to, never the message itself', () => {
  const sent = (conversation: string) =>
    keyArgument(JSON.stringify({ conversation, message: 'A long report.' }));
  expect(sent('Release checks')).toBe('Release checks');
  expect(sent('3f2a9c0d1e4b')).toBe('');
});
