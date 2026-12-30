import { afterEach, expect, it, vi } from 'vitest';
import {
  getBackgroundProcesses,
  getSkillOffers,
  type SessionProof,
} from '../../../contracts/client-platform/v1/typescript/client';
import { besideChat, showChat } from './read-place';

afterEach(() => {
  showChat(undefined);
  vi.unstubAllGlobals();
});

function reads() {
  const proof: SessionProof = {
    client_session_id: crypto.randomUUID(),
    csrf_token: 'synthetic'.repeat(8),
  };
  const sent: string[] = [];
  vi.stubGlobal('fetch', (url: string) => {
    sent.push(url.replace('/api/v1', '').replace(/\?$/, ''));
    return new Promise(() => undefined);
  });
  const settle = () => new Promise((resolve) => setTimeout(resolve, 0));
  return { proof, sent, settle };
}

it('asks nothing beside a chat behind Home or Chats, and asks when it shows again', async () => {
  const { proof, sent, settle } = reads();
  showChat(null);
  void getSkillOffers('', proof, 'chat-a', besideChat('chat-a'));
  void getBackgroundProcesses('', proof, 'chat-a', besideChat('chat-a'));
  await settle();
  expect(sent).toEqual([]);
  // Another chat shows: still nothing for this one.
  showChat('chat-b');
  await settle();
  expect(sent).toEqual([]);
  showChat('chat-a');
  await settle();
  expect(sent).toEqual([
    '/conversations/chat-a/skill-offers',
    '/processes?conversation_id=chat-a',
  ]);
});

it('still answers another screen that reads the same thing of that chat', async () => {
  const { proof, sent, settle } = reads();
  showChat(null);
  const left = new AbortController();
  void getSkillOffers(
    '',
    proof,
    'chat-a',
    besideChat('chat-a', left.signal),
  ).catch(() => undefined);
  // Settings reviews a skill drafted in that chat; Home lists what runs.
  void getSkillOffers('', proof, 'chat-a');
  void getBackgroundProcesses('', proof);
  await settle();
  expect(sent).toEqual(['/conversations/chat-a/skill-offers', '/processes']);
  left.abort();
});

it('forgets a read of a chat that was left for good', async () => {
  const { proof, sent, settle } = reads();
  const abort = new AbortController();
  showChat(null);
  const read = getSkillOffers(
    '',
    proof,
    'chat-a',
    besideChat('chat-a', abort.signal),
  );
  abort.abort();
  await expect(read).rejects.toMatchObject({ name: 'AbortError' });
  showChat('chat-a');
  await settle();
  expect(sent).toEqual([]);
});
