import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactElement } from 'react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { AttachmentView } from '../../api/types';
import {
  ComposerAttachments,
  cutWords,
  shortName,
  type AttachmentUpload,
} from './ComposerAttachments';
import { forgetMediaPreviews } from './MediaPreview';

const mock = vi.hoisted(() => ({
  attachmentFit: vi.fn(),
  attachmentThumbnail: vi.fn(),
  download: vi.fn(),
  open: vi.fn(),
}));
vi.mock('../../runtime', () => ({
  useRuntime: () => ({ controller: mock }),
  useOptionalRuntime: () => ({ controller: mock }),
}));
vi.mock('../../ui/overlays', () => ({
  useOverlay: () => ({ open: mock.open, close: vi.fn() }),
  useNotify: () => vi.fn(),
}));

const photo: AttachmentView = {
  attachment_ref: 'conversation-a:photo',
  name: 'photo.png',
  mime_type: 'image/png',
  size_bytes: 2048,
  revision: '1',
};
const report: AttachmentView = {
  attachment_ref: 'conversation-a:report',
  name: 'quarterly-planning-report-final.pdf',
  mime_type: 'application/pdf',
  size_bytes: 2 * 1024 * 1024,
  revision: '1',
};
function upload(file: File, patch: Partial<AttachmentUpload> = {}) {
  return {
    key: `key-${file.name}`,
    conversation: 'c',
    file,
    sent: 0,
    ...patch,
  };
}
const handlers = {
  onRemove: vi.fn(),
  onRetry: vi.fn(),
  onDismiss: vi.fn(),
};
function tiles(
  attachments: AttachmentView[],
  uploads: AttachmentUpload[] = [],
): ReactElement {
  return (
    <ComposerAttachments
      attachments={attachments}
      uploads={uploads}
      {...handlers}
    />
  );
}

beforeEach(() => {
  forgetMediaPreviews(mock);
  let sequence = 0;
  vi.spyOn(URL, 'createObjectURL').mockImplementation(
    () => `blob:fixture-${++sequence}`,
  );
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => undefined);
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.clearAllMocks();
});

it('draws a picture from its small server thumbnail and other files as an icon, name and size', async () => {
  const thumbnail = new Blob(['small png'], { type: 'image/png' });
  mock.attachmentThumbnail.mockResolvedValue(thumbnail);
  const { unmount } = render(tiles([photo, report]));
  const picture = screen.getByRole('button', { name: 'Preview photo.png' });
  await vi.waitFor(() =>
    expect(picture.querySelector('img')).toHaveAttribute(
      'src',
      'blob:fixture-1',
    ),
  );
  expect(URL.createObjectURL).toHaveBeenCalledExactlyOnceWith(thumbnail);
  // Only the picture asks for a thumbnail; the attachment itself is never
  // downloaded for a tile.
  expect(mock.attachmentThumbnail).toHaveBeenCalledExactlyOnceWith(
    'conversation-a:photo',
    expect.any(AbortSignal),
  );
  expect(mock.download).not.toHaveBeenCalled();
  const file = screen.getByRole('button', {
    name: 'Preview quarterly-planning-report-final.pdf',
  });
  expect(file).toHaveTextContent('quarterly-planning-….pdf');
  expect(file).toHaveTextContent('2.0 MB · PDF');
  expect(file.querySelector('img')).toBeNull();
  unmount();
  expect(URL.revokeObjectURL).toHaveBeenCalledExactlyOnceWith('blob:fixture-1');
});

it('shows a picture whose thumbnail cannot be made as a file with its name and size', async () => {
  mock.attachmentThumbnail.mockRejectedValue({ code: 'payload_too_large' });
  render(tiles([photo]));
  const tile = screen.getByRole('button', { name: 'Preview photo.png' });
  await vi.waitFor(() => expect(tile).toHaveTextContent('2 KB · PNG image'));
  expect(tile.querySelector('img')).toBeNull();
});

it('shows a just-picked picture from the file itself with its progress, and lets the URL go when removed', async () => {
  const shot = new File(['12345678'], 'shot.png', { type: 'image/png' });
  const { rerender } = render(tiles([], [upload(shot, { sent: 2 })]));
  const list = screen.getByRole('list', { name: 'Attachments' });
  expect(URL.createObjectURL).toHaveBeenCalledExactlyOnceWith(shot);
  expect(list.querySelector('img')).toHaveAttribute('src', 'blob:fixture-1');
  expect(mock.attachmentThumbnail).not.toHaveBeenCalled();
  const progress = within(list).getByRole('progressbar', {
    name: 'Uploading shot.png',
  });
  expect(progress).toHaveAttribute('aria-valuenow', '25');
  // An uploading tile has nothing to preview yet.
  expect(within(list).queryByRole('button', { name: /^Preview/ })).toBeNull();
  // Removed from the keyboard: Tab reaches ×, Enter presses it.
  const user = userEvent.setup();
  await user.tab();
  expect(
    within(list).getByRole('button', { name: 'Remove shot.png' }),
  ).toHaveFocus();
  await user.keyboard('{Enter}');
  expect(handlers.onDismiss).toHaveBeenCalledExactlyOnceWith('key-shot.png');
  rerender(tiles([], []));
  expect(URL.revokeObjectURL).toHaveBeenCalledExactlyOnceWith('blob:fixture-1');
  expect(screen.queryByRole('list', { name: 'Attachments' })).toBeNull();
});

it('says a failed upload on its tile and offers Retry', async () => {
  const notes = new File(['notes'], 'notes.txt', { type: 'text/plain' });
  const failed = upload(notes, { error: 'Row-Bot lost the connection.' });
  render(tiles([], [failed]));
  const list = screen.getByRole('list', { name: 'Attachments' });
  expect(within(list).getByRole('alert')).toHaveTextContent(
    'Couldn’t upload notes.txt. Row-Bot lost the connection.',
  );
  expect(
    within(list).getByText('Not attached. Row-Bot lost the connection.'),
  ).toBeVisible();
  expect(within(list).queryByRole('progressbar')).toBeNull();
  const user = userEvent.setup();
  await user.click(
    within(list).getByRole('button', { name: 'Retry notes.txt' }),
  );
  expect(handlers.onRetry).toHaveBeenCalledExactlyOnceWith(failed);
  await user.click(
    within(list).getByRole('button', { name: 'Remove notes.txt' }),
  );
  expect(handlers.onDismiss).toHaveBeenCalledExactlyOnceWith('key-notes.txt');
});

it('removes an uploaded attachment by its reference', async () => {
  render(tiles([report]));
  await userEvent.setup().click(
    screen.getByRole('button', {
      name: 'Remove quarterly-planning-report-final.pdf',
    }),
  );
  expect(handlers.onRemove).toHaveBeenCalledExactlyOnceWith(
    'conversation-a:report',
  );
});

it('opens the attachment in the preview a sent message uses', async () => {
  mock.download.mockResolvedValue(new Blob(['%PDF-1.7']));
  render(tiles([report]));
  await userEvent.setup().click(
    screen.getByRole('button', {
      name: 'Preview quarterly-planning-report-final.pdf',
    }),
  );
  expect(mock.open).toHaveBeenCalledOnce();
  const dialog = mock.open.mock.calls[0][0];
  expect(dialog.title).toBe('quarterly-planning-report-final.pdf');
  expect(dialog.description).toBe('2.0 MB · PDF');
  await act(async () => {
    render(dialog.content);
  });
  expect(mock.download).toHaveBeenCalledWith(
    'conversation-a:report',
    expect.any(AbortSignal),
  );
});

it('keeps the start and the extension of a long name', () => {
  expect(shortName('notes.txt')).toBe('notes.txt');
  expect(shortName('a-very-long-name-for-a-spreadsheet.xlsx')).toBe(
    'a-very-long-name-f….xlsx',
  );
  expect(shortName('no-extension-but-a-rather-long-name')).toBe(
    'no-extension-but-a-rath…',
  );
});

it('says on a long file’s tile how much the chat’s model sees, and asks only for files a cut can reach', async () => {
  mock.attachmentFit.mockResolvedValue({
    conversation_id: 'conversation-a',
    model_ref: 'ollama:qwen3.8:27b',
    cuts: [
      {
        attachment_ref: report.attachment_ref,
        unit: 'page',
        shown: 15,
        total: 310,
        partial: false,
      },
    ],
  });
  render(
    <ComposerAttachments
      attachments={[photo, report]}
      conversation="conversation-a"
      modelRef="ollama:qwen3.8:27b"
      {...handlers}
    />,
  );
  const file = screen.getByRole('button', {
    name: 'Preview quarterly-planning-report-final.pdf',
  });
  expect(file).toHaveTextContent('2.0 MB · PDF');
  await vi.waitFor(() =>
    expect(file).toHaveTextContent('Sees 1–15 of 310 pages'),
  );
  expect(file).toHaveAccessibleDescription(
    'Long file: Row-Bot sees pages 1–15 of 310 at first, and reads the rest when it needs to.',
  );
  // A picture is never cut, so only the PDF is asked about.
  expect(mock.attachmentFit).toHaveBeenCalledExactlyOnceWith(
    'conversation-a',
    {
      attachment_refs: [report.attachment_ref],
      model_ref: 'ollama:qwen3.8:27b',
    },
    expect.any(AbortSignal),
  );
  expect(
    screen.getByRole('button', { name: 'Preview photo.png' }),
  ).not.toHaveAccessibleDescription();
});

it('keeps the size line when the model isn’t known or the read fails', async () => {
  mock.attachmentFit.mockRejectedValue({ code: 'capability_unavailable' });
  const { rerender } = render(
    <ComposerAttachments
      attachments={[report]}
      conversation="c"
      {...handlers}
    />,
  );
  await new Promise((resolve) => setTimeout(resolve, 260));
  expect(mock.attachmentFit).not.toHaveBeenCalled();
  rerender(
    <ComposerAttachments
      attachments={[report]}
      conversation="c"
      modelRef="ollama:qwen3.8:27b"
      {...handlers}
    />,
  );
  await vi.waitFor(() => expect(mock.attachmentFit).toHaveBeenCalledOnce());
  const file = screen.getByRole('button', {
    name: 'Preview quarterly-planning-report-final.pdf',
  });
  expect(file).toHaveTextContent('2.0 MB · PDF');
  expect(file).not.toHaveAccessibleDescription();
});

it('words a cut by its unit', () => {
  expect(
    cutWords({
      attachment_ref: 'r',
      unit: 'paragraph',
      shown: 1,
      total: 1200,
      partial: false,
    }),
  ).toEqual({
    short: 'Sees 1 of 1,200 paragraphs',
    long: 'Long file: Row-Bot sees paragraph 1 of 1,200 at first, and reads the rest when it needs to.',
  });
  expect(
    cutWords({
      attachment_ref: 'r',
      unit: 'line',
      shown: 1,
      total: 3,
      partial: true,
    }).short,
  ).toBe('Sees the start only');
  expect(
    cutWords({
      attachment_ref: 'r',
      unit: 'section',
      shown: 4,
      total: 30,
      partial: false,
    }).short,
  ).toBe('Sees 1–4 of 30 sections');
});

it('offers Keep in Knowledge on a document, with why when it is long (H2)', async () => {
  const { rerender } = render(
    <ComposerAttachments
      attachments={[photo, report]}
      conversation="conversation-a"
    />,
  );
  const name = `Keep ${report.name} in Knowledge`;
  expect(screen.getAllByRole('button', { name: /in Knowledge/ })).toHaveLength(
    1,
  );
  fireEvent.click(screen.getByRole('button', { name }));
  expect(mock.open.mock.lastCall?.[0].content.props).toMatchObject({
    conversation: 'conversation-a',
    reference: report.attachment_ref,
  });
  // A waiting message shows its files with nothing to do on them.
  rerender(<ComposerAttachments attachments={[report]} />);
  expect(screen.queryByRole('button', { name })).not.toBeInTheDocument();
});

it('opens an attached text file straight in the viewer', async () => {
  mock.open.mockReset();
  mock.download.mockReset().mockResolvedValue(new Blob(['# Trip']));
  render(
    tiles([
      {
        attachment_ref: 'conversation-a:plan',
        name: 'plan.md',
        mime_type: 'application/octet-stream',
        size_bytes: 6,
        revision: '1',
      },
    ]),
  );
  fireEvent.click(screen.getByRole('button', { name: 'Preview plan.md' }));
  render(mock.open.mock.calls[0][0].content as ReactElement);
  expect(await screen.findByRole('heading', { name: 'Trip' })).toBeVisible();
});
