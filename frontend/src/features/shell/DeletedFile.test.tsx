import { act, fireEvent, render, screen, within } from '@testing-library/react';
import type { ReactNode } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { DeletedChatFile, OutputView } from '../../api/types';
import { OverlayProvider } from '../../ui/overlays';
import ContextOutputs from './ContextOutputs';
import { DeletedFileCard } from './DeletedFile';
import LibraryMedia from './LibraryMedia';
import { MediaPreview } from './MediaPreview';
import { useOutputs } from './outputs';

const runtime = vi.hoisted(() => ({
  attachmentThumbnail: vi.fn(),
  mediaAddress: vi.fn(),
  download: vi.fn(),
  intent: vi.fn(),
  outputs: vi.fn(),
  planChatFileDelete: vi.fn(),
  deleteChatFile: vi.fn(),
  undoChatFileDelete: vi.fn(),
  deletedFile: vi.fn(),
}));
vi.mock('../../runtime', () => {
  const value = { controller: runtime, platform: {} };
  return { useRuntime: () => value, useOptionalRuntime: () => value };
});

const GB = 1024 ** 3;
const ref = (n: number) => `chat-a:part-${n}`;
/** The recording it is for: one item in 22 files, 4.3 GB. */
function recording(): OutputView {
  const version = {
    ref: ref(1),
    version: 1,
    role: 'working' as const,
    file_name: 'recording-61.mp4',
    mime_type: 'video/mp4',
    size: 4.3 * GB,
    created_at: '2026-12-24T09:00:00Z',
  };
  return {
    ...version,
    id: 'a'.repeat(24),
    conversation_id: 'chat-a',
    conversation_title: 'Demo takes',
    name: 'recording-61',
    kind: 'video',
    versions: [version],
    version_count: 1,
    working_count: 0,
    later_parts: Array.from({ length: 21 }, (_, n) => ref(n + 2)),
    updated_at: '2026-12-24T09:00:00Z',
  };
}
const held = (extra: Partial<DeletedChatFile> = {}): DeletedChatFile => ({
  hold_id: 'del-0123456789ab',
  conversation_id: 'chat-a',
  title: 'Recording 61',
  kind: 'video',
  parts: 22,
  versions: 1,
  size_bytes: 4.3 * GB,
  seconds_left: 600,
  ...extra,
});
const plan = (extra = {}) => ({
  title: 'Recording 61',
  parts: 22,
  versions: 1,
  size_bytes: 4.3 * GB,
  why: '',
  ...extra,
});

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  vi.clearAllMocks();
  runtime.attachmentThumbnail.mockRejectedValue(new Error('none'));
  runtime.outputs.mockResolvedValue({ items: [recording()] });
  runtime.planChatFileDelete.mockResolvedValue(plan());
  runtime.deleteChatFile.mockResolvedValue({ item: held(), why: '' });
  runtime.undoChatFileDelete.mockResolvedValue({ item: held(), why: '' });
  runtime.deletedFile.mockResolvedValue({ item: held(), why: '' });
});
afterEach(() => vi.useRealTimers());

const settle = (ms = 300) =>
  act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
const show = (content: ReactNode) =>
  render(
    <OverlayProvider>
      <MemoryRouter>{content}</MemoryRouter>
    </OverlayProvider>,
  );
/** The chat's Files, read from the outputs list as the chat reads them. */
function ChatFiles() {
  const { page } = useOutputs({ conversation_id: 'chat-a' });
  return page ? (
    <ContextOutputs
      conversationId="chat-a"
      conversationRevision="1"
      outputs={page.items}
      workingCount={0}
      deleted={page.deleted}
      refresh=""
      resources={[]}
    />
  ) : null;
}
async function chooseDelete() {
  const menu = screen.getByRole('button', {
    name: 'Actions for Recording 61',
  });
  await act(async () => fireEvent.keyDown(menu, { key: 'Enter' }));
  await act(async () =>
    fireEvent.click(screen.getByRole('menuitem', { name: 'Delete…' })),
  );
}

it('asks with what goes, deletes, and Undo brings it back', async () => {
  show(<ChatFiles />);
  await settle();
  await chooseDelete();
  const ask = screen.getByRole('alertdialog', {
    name: 'Delete “Recording 61”?',
  });
  expect(ask).toHaveTextContent(
    '22 parts, 4.3 GB. You can undo this for 10 minutes.',
  );
  expect(within(ask).getByRole('button', { name: 'Cancel' })).toHaveFocus();
  expect(runtime.deleteChatFile).not.toHaveBeenCalled();

  runtime.outputs.mockResolvedValue({ items: [], deleted: [held()] });
  await act(async () =>
    fireEvent.click(within(ask).getByRole('button', { name: 'Delete' })),
  );
  expect(runtime.deleteChatFile).toHaveBeenCalledWith('chat-a', ref(1));
  // It leaves the list at once, with a line to undo it from.
  expect(screen.queryByRole('list', { name: 'Outputs' })).toBeNull();
  const line = screen.getByRole('list', { name: 'Deleted files' });
  expect(line).toHaveTextContent('This frees 4.3 GB in 10 minutes.');
  await settle(61_000);
  expect(line).toHaveTextContent('This frees 4.3 GB in 9 minutes.');

  runtime.outputs.mockResolvedValue({ items: [recording()] });
  await act(async () =>
    fireEvent.click(within(line).getByRole('button', { name: /^Undo/ })),
  );
  expect(runtime.undoChatFileDelete).toHaveBeenCalledWith(
    'chat-a',
    'del-0123456789ab',
  );
  expect(
    screen.getByRole('button', { name: 'Open Recording 61' }),
  ).toBeVisible();
});

it('says why a file in use can’t go, with nothing to delete it by', async () => {
  const why = 'The video “Sign-up in 30 seconds” uses it.';
  runtime.planChatFileDelete.mockResolvedValue(plan({ why }));
  show(<ChatFiles />);
  await settle();
  await chooseDelete();
  const said = screen.getByRole('dialog', {
    name: '“Recording 61” can’t be deleted now',
  });
  expect(said).toHaveTextContent(why);
  expect(within(said).queryByRole('button', { name: 'Delete' })).toBeNull();
});

it('names how many versions go, and a refusal after the question is told', async () => {
  runtime.planChatFileDelete.mockResolvedValue(
    plan({ parts: 1, versions: 3, size_bytes: 12 * 1024 ** 2 }),
  );
  runtime.deleteChatFile.mockResolvedValue({
    item: null,
    why: 'A video is being made from it.',
  });
  show(<ChatFiles />);
  await settle();
  await chooseDelete();
  const ask = screen.getByRole('alertdialog');
  expect(ask).toHaveTextContent('3 versions, 12.0 MB. You can undo this');
  await act(async () =>
    fireEvent.click(within(ask).getByRole('button', { name: 'Delete' })),
  );
  expect(
    await screen.findByText('A video is being made from it.'),
  ).toBeVisible();
  expect(
    screen.getByRole('button', { name: 'Open Recording 61' }),
  ).toBeVisible();
});

it('deletes from Library › Media, and its notice’s Undo reads the list again', async () => {
  show(<LibraryMedia />);
  await settle();
  expect(screen.getByText(/22 parts · 4\.3 GB/)).toBeVisible();
  await chooseDelete();
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Delete' })),
  );
  expect(screen.queryByRole('list', { name: 'Media items' })).toBeNull();
  expect(
    screen.getByText(
      'Deleted “Recording 61”. This frees 4.3 GB in 10 minutes.',
    ),
  ).toBeVisible();
  const reads = runtime.outputs.mock.calls.length;
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: /^Undo/ })),
  );
  await settle();
  expect(runtime.outputs.mock.calls.length).toBeGreaterThan(reads);
  expect(screen.getByRole('list', { name: 'Media items' })).toBeVisible();
});

it('plays, saves and steps through every part of a long recording', async () => {
  runtime.mediaAddress.mockImplementation(async (value: string) => `/${value}`);
  runtime.intent.mockImplementation(async (_chat, _type, { media_ref }) => ({
    status: 'completed',
    saved_name: `outputs/${media_ref.split(':')[1]}.mp4`,
  }));
  show(<ChatFiles />);
  await settle();
  const menu = screen.getByRole('button', { name: 'Actions for Recording 61' });
  await act(async () => fireEvent.keyDown(menu, { key: 'Enter' }));
  await act(async () =>
    fireEvent.click(screen.getByRole('menuitem', { name: /Save to work/ })),
  );
  expect(runtime.intent.mock.calls.map((call) => call[2].media_ref)).toEqual(
    Array.from({ length: 22 }, (_, n) => ref(n + 1)),
  );
  expect(
    screen.getByText(
      'Saved to your workspace: 22 parts, from outputs/part-1.mp4',
    ),
  ).toBeVisible();

  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Open Recording 61' })),
  );
  expect(screen.getByText('Part 1 of 22')).toBeVisible();
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Next part' })),
  );
  expect(runtime.mediaAddress).toHaveBeenLastCalledWith(
    ref(2),
    expect.anything(),
  );
});

it('a step’s card offers Undo while the file can come back, and only says so after', async () => {
  show(<DeletedFileCard holdId="del-0123456789ab" title="Recording 61" live />);
  await settle();
  const card = screen.getByRole('group', { name: 'Deleted “Recording 61”' });
  expect(card).toHaveTextContent('This frees 4.3 GB in 10 minutes.');
  await settle(600_000);
  expect(card).toHaveTextContent(/^Deleted “Recording 61”$/);
  expect(within(card).queryByRole('button')).toBeNull();
});

it('a step’s card says its file is back after a reload too', async () => {
  runtime.deletedFile.mockResolvedValue({ item: null, why: '', back: true });
  show(
    <DeletedFileCard
      holdId="del-0123456789ab"
      title="Recording 61"
      live={false}
    />,
  );
  await settle();
  const card = screen.getByRole('group', {
    name: 'Brought back “Recording 61”',
  });
  expect(within(card).queryByRole('button')).toBeNull();
});

it('a deleted file says so where it was shown, with nothing to retry', async () => {
  runtime.download.mockRejectedValue({ code: 'not_found' });
  show(
    <MediaPreview reference="chat-a:gone" mime="text/plain" label="notes" />,
  );
  await settle();
  expect(screen.getByText('“notes” was deleted.')).toBeVisible();
  expect(screen.queryByRole('button')).toBeNull();
});
