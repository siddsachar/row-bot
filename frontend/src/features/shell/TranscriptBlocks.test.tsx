import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import type { TranscriptRow } from '../../api/types';
import { publicBlockText, TranscriptBlocks } from './TranscriptBlocks';

const { download, mediaAddress, attachmentThumbnail, overlayOpen, runtime } =
  vi.hoisted(() => {
    const download = vi.fn();
    const mediaAddress = vi.fn();
    const attachmentThumbnail = vi.fn();
    return {
      download,
      mediaAddress,
      attachmentThumbnail,
      overlayOpen: vi.fn(),
      // One controller for the window, as the app has.
      runtime: { controller: { download, mediaAddress, attachmentThumbnail } },
    };
  });
vi.mock('../../runtime', () => ({
  useRuntime: () => runtime,
  useOptionalRuntime: () => runtime,
}));
vi.mock('../../ui/overlays', () => ({
  useNotify: () => () => {},
  useOverlay: () => ({
    open: overlayOpen,
    close: vi.fn(),
    dismiss: vi.fn(),
    notify: vi.fn(),
  }),
}));

beforeEach(() => {
  download.mockReset();
  mediaAddress.mockReset();
  attachmentThumbnail.mockReset();
  overlayOpen.mockReset();
  vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(
    () => undefined,
  );
  vi.spyOn(HTMLMediaElement.prototype, 'load').mockImplementation(
    () => undefined,
  );
});

it('embeds a playable YouTube frame immediately without a separate link', () => {
  const blocks: TranscriptRow['blocks'] = [
    {
      id: 'block:youtube',
      type: 'youtube',
      video_id: 'dQw4w9WgXcQ',
      url: 'https://youtu.be/dQw4w9WgXcQ',
      title: 'Synthetic video',
    },
  ];
  const { container } = render(<TranscriptBlocks blocks={blocks} />);
  expect(container.querySelector('.youtube-player')).toBeInTheDocument();
  expect(screen.getByTitle('Synthetic video')).toHaveAttribute(
    'src',
    'https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ',
  );
  expect(screen.getByTitle('Synthetic video')).toHaveAttribute(
    'allow',
    'encrypted-media; picture-in-picture',
  );
  expect(screen.getByTitle('Synthetic video')).toHaveAttribute(
    'referrerpolicy',
    'strict-origin-when-cross-origin',
  );
  expect(
    screen.queryByRole('button', { name: /Play YouTube video/i }),
  ).toBeNull();
  expect(screen.queryByRole('link', { name: 'Open video' })).toBeNull();
});

it('renders canonical Markdown and returns only represented public text', () => {
  const blocks: TranscriptRow['blocks'] = [
    { id: 'block:markdown', type: 'markdown', text: '**Safe**' },
    {
      id: 'block:chart',
      type: 'chart',
      figure_json: '{"data":[],"layout":{}}',
      text: 'Chart ready',
    },
  ];
  render(<TranscriptBlocks blocks={blocks.slice(0, 1)} />);
  expect(screen.getByText('Safe')).toHaveProperty('tagName', 'STRONG');
  expect(blocks.map(publicBlockText)).toEqual(['**Safe**', 'Chart ready']);
});

it('renders a durable attachment chip and authenticated local media preview', async () => {
  mediaAddress.mockResolvedValue('/media/attachment-a');
  const blocks: TranscriptRow['blocks'] = [
    {
      id: 'attachment:fixture',
      type: 'attachment',
      attachment_ref: 'conversation-a:attachment-a',
      name: 'fixture.wav',
      mime_type: 'audio/wav',
      size_bytes: 2048,
      revision: '1',
    },
  ];

  render(<TranscriptBlocks blocks={blocks} />);

  expect(screen.getByText('fixture.wav')).toBeVisible();
  expect(screen.getByText('2 KB · WAV audio')).toBeVisible();
  expect(
    await screen.findByRole('group', { name: 'fixture.wav' }),
  ).toBeVisible();
  expect(mediaAddress).toHaveBeenCalledWith(
    'conversation-a:attachment-a',
    expect.any(AbortSignal),
  );
  expect(publicBlockText(blocks[0])).toBe('fixture.wav');
});

it('names a plain file once, on its card (B111)', async () => {
  download.mockResolvedValue(
    new Blob(['notes'], { type: 'application/octet-stream' }),
  );
  const blocks: TranscriptRow['blocks'] = [
    {
      id: 'attachment:notes',
      type: 'attachment',
      attachment_ref: 'conversation-a:attachment-notes',
      name: 'notes.bin',
      mime_type: 'application/octet-stream',
      size_bytes: 81,
      revision: '1',
    },
  ];

  const { container } = render(<TranscriptBlocks blocks={blocks} />);

  expect(await screen.findByText('notes.bin')).toBeVisible();
  expect(screen.getAllByText('notes.bin')).toHaveLength(1);
  expect(container.querySelector('.rich-attachment-caption')).toBeNull();
});

it('shows an attached picture from its thumbnail and reads the whole file only when opened', async () => {
  vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:thumbnail');
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => undefined);
  attachmentThumbnail.mockResolvedValue(
    new Blob(['small png'], { type: 'image/png' }),
  );
  download.mockResolvedValue(new Blob(['photo'], { type: 'image/jpeg' }));
  const blocks: TranscriptRow['blocks'] = [
    {
      id: 'attachment:photo',
      type: 'attachment',
      attachment_ref: 'conversation-a:photo',
      name: 'photo.jpg',
      mime_type: 'image/jpeg',
      size_bytes: 10 * 1024 * 1024,
      revision: '1',
    },
  ];

  const { container } = render(<TranscriptBlocks blocks={blocks} />);

  // It keeps its waiting place until the picture has loaded.
  await vi.waitFor(() =>
    expect(container.querySelector('img[hidden]')).not.toBeNull(),
  );
  expect(screen.getByRole('status')).toHaveTextContent('Loading photo.jpg…');
  expect(screen.queryByRole('img', { name: 'photo.jpg' })).toBeNull();
  fireEvent.load(container.querySelector('img[hidden]')!);
  expect(await screen.findByRole('img', { name: 'photo.jpg' })).toHaveAttribute(
    'src',
    'blob:thumbnail',
  );
  expect(screen.getByText('10.0 MB · JPEG image')).toBeVisible();
  expect(attachmentThumbnail).toHaveBeenCalledExactlyOnceWith(
    'conversation-a:photo',
    expect.any(AbortSignal),
  );
  expect(download).not.toHaveBeenCalled();

  // Opened in the viewer: now the whole file is read.
  fireEvent.click(
    screen.getByRole('button', { name: 'View photo.jpg full size' }),
  );
  expect(overlayOpen).toHaveBeenCalledWith(
    expect.objectContaining({ title: 'photo.jpg' }),
  );
  render(overlayOpen.mock.calls[0][0].content);
  await vi.waitFor(() =>
    expect(download).toHaveBeenCalledWith(
      'conversation-a:photo',
      expect.any(AbortSignal),
    ),
  );
});

it('offers Keep in Knowledge on a sent document, never on a recording (H2)', () => {
  mediaAddress.mockResolvedValue('/media/call');
  const file = (name: string, mime_type: string) => ({
    id: `attachment:${name}`,
    type: 'attachment' as const,
    attachment_ref: `conversation-a:${name}`,
    name,
    mime_type,
    size_bytes: 2048,
    revision: '1',
  });
  render(
    <TranscriptBlocks
      blocks={[
        file(
          'notes.docx',
          'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
        ),
        file('call.wav', 'audio/wav'),
      ]}
    />,
  );
  expect(
    screen
      .getAllByRole('button', { name: /in Knowledge/ })
      .map((button) => button.getAttribute('aria-label')),
  ).toEqual(['Keep notes.docx in Knowledge']);
});

it('keeps the words that streamed in as they are when their message is saved', () => {
  const words = 'Let me look.\n\n- the notes\n- the plan';
  const view = render(
    <TranscriptBlocks blocks={[{ type: 'text', text: words }]} />,
  );
  const line = screen.getByText('Let me look.');
  const item = screen.getByText('the plan');

  view.rerender(
    <TranscriptBlocks
      blocks={[{ type: 'markdown', id: 'saved-block', text: words }]}
    />,
  );

  // The same elements: they don't fade in again, and a selection stays.
  expect(screen.getByText('Let me look.')).toBe(line);
  expect(screen.getByText('the plan')).toBe(item);
});

it('goes by the saved ticks once a list ticked while it streamed is saved', () => {
  const words = '- [ ] Book the room';
  const view = render(
    <TranscriptBlocks blocks={[{ type: 'text', text: words }]} />,
  );
  fireEvent.click(screen.getByRole('checkbox', { name: 'Book the room' }));
  expect(screen.getByRole('checkbox')).toBeChecked();

  view.rerender(
    <TranscriptBlocks
      blocks={[{ type: 'markdown', id: 'saved-block', text: words }]}
    />,
  );

  // That tick was on this screen only; left on, it would hide every later one.
  expect(screen.getByRole('checkbox')).not.toBeChecked();
});
