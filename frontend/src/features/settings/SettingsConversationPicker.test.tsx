import { fireEvent, render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import type { ConversationView } from '../../api/types';
import SettingsConversationPicker, {
  resolveSettingsConversation,
  settingsConversationChoices,
} from './SettingsConversationPicker';

const conversations: ConversationView[] = Array.from(
  { length: 55 },
  (_, index) => ({
    id: `private-id-${index + 1}`,
    revision: '1',
    title: `Saved conversation ${index + 1}`,
    pinned: false,
  }),
);

it('resolves an explicit, selected, then recent conversation fallback', () => {
  expect(
    resolveSettingsConversation(conversations, 'private-id-4', 'private-id-3'),
  ).toBe('private-id-4');
  expect(
    resolveSettingsConversation(conversations, 'missing', 'private-id-3'),
  ).toBe('private-id-3');
  expect(
    resolveSettingsConversation(conversations, 'missing', 'also-missing'),
  ).toBe('private-id-1');
});

it('acts for the open chat even when it is older than the list read so far', () => {
  // Others' new chats pushed it off the first page: Buddy, approvals and the
  // rest still act for the chat the person came from, not the newest one.
  const older: ConversationView = {
    id: 'private-id-90',
    revision: '1',
    title: 'An older chat',
    pinned: false,
  };
  expect(
    resolveSettingsConversation(conversations, null, older.id, older),
  ).toBe('private-id-90');
  // A chat that isn't the open one is not taken on trust.
  expect(
    resolveSettingsConversation(conversations, null, 'private-id-91', older),
  ).toBe('private-id-1');
});

it('shows a bounded title-only selector without changing global selection', () => {
  const onChange = vi.fn();
  render(
    <SettingsConversationPicker
      conversations={conversations}
      conversationId="private-id-55"
      onChange={onChange}
    />,
  );

  const picker = screen.getByRole('combobox', {
    name: 'Conversation context',
  });
  expect(
    settingsConversationChoices(conversations, 'private-id-55'),
  ).toHaveLength(50);
  expect(screen.getAllByRole('option')).toHaveLength(50);
  expect(screen.getByRole('option', { name: 'Saved conversation 55' })).toBe(
    picker.querySelector('option[value="private-id-55"]'),
  );
  expect(picker).not.toHaveTextContent('private-id');

  fireEvent.change(picker, { target: { value: 'private-id-2' } });
  expect(onChange).toHaveBeenCalledWith('private-id-2');
});
