import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import {
  defaultDownloadName,
  fileKind,
  forgetMediaPreviews,
  MediaPreview,
} from './MediaPreview';

const mock = vi.hoisted(() => ({
  download: vi.fn(),
  mediaAddress: vi.fn(),
  attachmentDisplay: vi.fn(),
  attachmentFrame: vi.fn(),
  notify: vi.fn(),
  open: vi.fn(),
}));
const platform = vi.hoisted(() => ({ save: vi.fn(), discover: vi.fn() }));
vi.mock('../../runtime', () => ({
  useRuntime: () => ({ controller: mock, platform }),
  useOptionalRuntime: () => ({ controller: mock, platform }),
}));
vi.mock('../../ui/overlays', () => ({
  useNotify: () => mock.notify,
  useOverlay: () => ({
    open: mock.open,
    close: vi.fn(),
    dismiss: vi.fn(),
    notify: mock.notify,
  }),
}));
function pending<T>() {
  let resolve!: (value: T) => void;
  let reject!: (cause: unknown) => void;
  const promise = new Promise<T>((done, fail) => {
    resolve = done;
    reject = fail;
  });
  return { promise, resolve, reject };
}
beforeEach(() => {
  forgetMediaPreviews(mock);
  mock.download.mockReset();
  mock.mediaAddress.mockReset();
  mock.mediaAddress.mockImplementation(
    async (reference: string, _signal?: AbortSignal, webm = false) =>
      `/media/${reference}${webm ? '-webm' : ''}`,
  );
  mock.attachmentFrame.mockReset();
  // No screen copy, as for a file that isn't a chat's picture.
  mock.attachmentDisplay.mockReset();
  mock.attachmentDisplay.mockRejectedValue(new Error('media_unavailable'));
  let sequence = 0;
  vi.spyOn(URL, 'createObjectURL').mockImplementation(
    () => `blob:fixture-${++sequence}`,
  );
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => undefined);
  vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(
    () => undefined,
  );
  vi.spyOn(HTMLMediaElement.prototype, 'load').mockImplementation(
    () => undefined,
  );
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it('retrieves through the authenticated controller and releases the owned image URL', async () => {
  const blob = new Blob(['fake pixels'], { type: 'image/png' });
  mock.download.mockResolvedValue(blob);
  const { unmount } = render(
    <MediaPreview reference="opaque-reference" mime="image/png" />,
  );
  expect(await screen.findByAltText('Generated result')).toHaveAttribute(
    'src',
    'blob:fixture-1',
  );
  expect(mock.download).toHaveBeenCalledWith(
    'opaque-reference',
    expect.any(AbortSignal),
  );
  expect(URL.createObjectURL).toHaveBeenCalledWith(blob);
  expect(
    screen.getByRole('link', { name: 'Download generated result' }),
  ).toHaveAttribute('download', 'image.png');
  unmount();
  expect(mock.download.mock.calls[0][1].aborted).toBe(true);
  expect(URL.revokeObjectURL).toHaveBeenCalledExactlyOnceWith('blob:fixture-1');
});

it('names a download from its prompt and type, never a bare "result"', () => {
  expect(
    defaultDownloadName(
      'image/png',
      'A red lighthouse on a rocky coast at dawn, soft light.',
    ),
  ).toBe('a-red-lighthouse-on-a-rocky-coast-at-dawn-soft.png');
  expect(defaultDownloadName('video/mp4')).toBe('video.mp4');
  expect(defaultDownloadName('application/octet-stream')).toBe('file');
});

it('retries a retrieval failure without another transport or direct URL', async () => {
  mock.download
    .mockRejectedValueOnce(new TypeError('disconnected'))
    .mockResolvedValueOnce(new Blob(['pixels']));
  render(<MediaPreview reference="opaque-reference" mime="image/png" />);
  fireEvent.click(
    await screen.findByRole('button', { name: 'Retry generated result' }),
  );
  expect(await screen.findByAltText('Generated result')).toHaveAttribute(
    'src',
    'blob:fixture-1',
  );
  expect(mock.download).toHaveBeenCalledTimes(2);
  expect(mock.download.mock.calls[0][1].aborted).toBe(true);
});

it.each([
  ['audio/mpeg', 'audio', 'Generated audio result'],
  ['video/mp4', 'video', 'Generated video result'],
])(
  'renders %s with native named controls and no autoplay',
  async (mime, tag, label) => {
    const { container } = render(
      <MediaPreview reference="opaque-reference" mime={mime} />,
    );
    const player = await screen.findByLabelText(label);
    expect(player.tagName.toLowerCase()).toBe(tag);
    expect(player).toHaveAttribute('controls');
    expect(player).toHaveAttribute('preload', 'metadata');
    expect(player).not.toHaveAttribute('autoplay');
    expect(container.querySelector('iframe,object,embed')).toBeNull();
    if (tag === 'video') expect(player).toHaveAttribute('playsinline');
    // It plays from the file's address, in parts: the file is never read whole.
    expect(player).toHaveAttribute('src', '/media/opaque-reference');
    expect(mock.download).not.toHaveBeenCalled();
  },
);

it('names a file the way a person would, never by its media type', () => {
  expect(fileKind('application/octet-stream', 'tide-note-a.txt')).toBe(
    'TXT file',
  );
  expect(fileKind('application/octet-stream', 'notes')).toBe('File');
  expect(fileKind('image/png', 'Pasted image.png')).toBe('PNG image');
  expect(fileKind('image/jpeg', 'photo.jpg')).toBe('JPEG image');
  expect(fileKind('application/pdf', 'brief.pdf')).toBe('PDF');
  expect(fileKind('video/mp4', 'clip.mp4')).toBe('MP4 video');
  expect(fileKind('audio/mpeg', 'song.mp3')).toBe('MP3 audio');
  expect(fileKind('text/markdown; charset=utf-8', 'readme.md')).toBe('MD file');
});

it.each([
  'text/html',
  'application/pdf',
  'image/svg+xml',
  'application/octet-stream',
  'image/unknown',
  'audio/unknown',
  'video/unknown',
])('keeps %s download-only without embedding', async (mime) => {
  mock.download.mockResolvedValue(
    new Blob(['<script>sentinel()</script>'], { type: mime }),
  );
  const { container } = render(
    <MediaPreview reference="opaque-reference" mime={mime} />,
  );
  expect(
    await screen.findByRole('link', { name: 'Download generated result' }),
  ).toHaveAttribute('href', 'blob:fixture-1');
  expect(
    container.querySelector('img,audio,video,iframe,object,embed,script'),
  ).toBeNull();
});

it('normalizes explicit MIME parameters and refuses a conflicting fetched content type', async () => {
  mock.download
    .mockResolvedValueOnce(new Blob(['pixels'], { type: 'image/png' }))
    .mockResolvedValueOnce(new Blob(['markup'], { type: 'text/html' }));
  const { rerender, container } = render(
    <MediaPreview reference="first" mime=" IMAGE/PNG; charset=binary " />,
  );
  await screen.findByAltText('Generated result');
  rerender(<MediaPreview reference="second" mime="image/png" />);
  await screen.findByRole('link', { name: 'Download generated result' });
  expect(container.querySelector('img,iframe,object,embed')).toBeNull();
  expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:fixture-1');
});

it('keeps a download and retry after a picture fails to decode', async () => {
  mock.download.mockResolvedValue(new Blob(['media'], { type: 'image/png' }));
  const { container } = render(
    <MediaPreview reference="opaque-reference" mime="image/png" />,
  );
  fireEvent.error(await screen.findByAltText('Generated result'));
  expect(screen.getByRole('alert')).toHaveTextContent('could not be previewed');
  expect(container.querySelector('img,audio,video')).toBeNull();
  expect(screen.getByRole('link')).toHaveAttribute('href', 'blob:fixture-1');
  expect(URL.revokeObjectURL).not.toHaveBeenCalled();
  fireEvent.click(
    screen.getByRole('button', { name: 'Retry generated result' }),
  );
  await screen.findByRole('link');
  expect(URL.revokeObjectURL).toHaveBeenCalledExactlyOnceWith('blob:fixture-1');
  expect(screen.getByRole('link')).toHaveAttribute('href', 'blob:fixture-2');
});

it.each([
  ['audio/ogg', 'Generated audio result'],
  ['video/webm', 'Generated video result'],
])(
  'keeps a download and retry after %s cannot be played',
  async (mime, label) => {
    const { container } = render(
      <MediaPreview reference="opaque-reference" mime={mime} />,
    );
    fireEvent.error(await screen.findByLabelText(label));
    expect(screen.getByRole('alert')).toHaveTextContent(
      'could not be previewed',
    );
    expect(container.querySelector('audio,video')).toBeNull();
    expect(screen.getByRole('link')).toHaveAttribute(
      'href',
      '/media/opaque-reference?save',
    );
    fireEvent.click(
      screen.getByRole('button', { name: 'Retry generated result' }),
    );
    expect(await screen.findByLabelText(label)).toBeVisible();
    expect(mock.mediaAddress).toHaveBeenCalledTimes(2);
  },
);

it('reads whole what has no address to play from, and shows it as what it is', async () => {
  // A post's own file has none; nor does a file only named as a video.
  mock.mediaAddress.mockRejectedValue(new Error('media_type_conflict'));
  mock.download
    .mockResolvedValueOnce(new Blob(['clip'], { type: 'video/mp4' }))
    .mockResolvedValueOnce(
      new Blob(['<b>no</b>'], { type: 'application/octet-stream' }),
    );
  const { rerender, container } = render(
    <MediaPreview reference="post-file" mime="video/mp4" />,
  );
  expect(
    await screen.findByLabelText('Generated video result'),
  ).toHaveAttribute('src', 'blob:fixture-1');
  rerender(<MediaPreview reference="disguised" mime="video/mp4" />);
  expect(await screen.findByRole('link')).toHaveAttribute(
    'href',
    'blob:fixture-2',
  );
  expect(container.querySelector('video')).toBeNull();
});

it('goes on from where it was, at a new address, when Row-Bot started again under it', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    render(<MediaPreview reference="long" mime="video/mp4" />);
    const player = (await screen.findByLabelText(
      'Generated video result',
    )) as HTMLVideoElement;
    player.currentTime = 42;
    Object.defineProperty(player, 'error', { value: { code: 2 } });
    mock.mediaAddress
      .mockRejectedValueOnce(new TypeError('not back yet'))
      .mockResolvedValue('/media/new');
    fireEvent.error(player);
    await act(() => vi.advanceTimersByTimeAsync(2500));
    expect(player).toBeInTheDocument();
    expect(player).toHaveAttribute('src', '/media/new');
    expect(player.currentTime).toBe(42);
    // Not for want of a format: no WebM copy was made.
    expect(mock.mediaAddress.mock.calls.some((call) => call[2])).toBe(false);
  } finally {
    vi.useRealTimers();
  }
});

it('reads ahead in a video once someone moves in it, not before', async () => {
  render(<MediaPreview reference="long" mime="video/mp4" />);
  const player = await screen.findByLabelText('Generated video result');
  expect(player).toHaveAttribute('preload', 'metadata');
  fireEvent.seeking(player);
  expect(player).toHaveAttribute('preload', 'auto');
});

it('says a file can’t be previewed when it is gone while it plays', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    render(<MediaPreview reference="deleted" mime="video/mp4" />);
    const player = await screen.findByLabelText('Generated video result');
    Object.defineProperty(player, 'error', { value: { code: 2 } });
    mock.mediaAddress.mockRejectedValue({ code: 'resource_unavailable' });
    fireEvent.error(player);
    await act(() => vi.advanceTimersByTimeAsync(1100));
    expect(screen.getByRole('alert')).toHaveTextContent(
      'could not be previewed',
    );
  } finally {
    vi.useRealTimers();
  }
});

it('a browser downloads a played file from a fresh address, never through the page’s memory', async () => {
  platform.discover.mockResolvedValue({
    status: 'ok',
    value: { kind: 'browser', platform: 'browser', capabilities: ['save'] },
  });
  render(
    <MediaPreview
      reference="clip"
      mime="video/mp4"
      label="demo.mp4"
      downloadName="demo.mp4"
    />,
  );
  const link = await screen.findByRole('link', { name: 'Download demo.mp4' });
  mock.mediaAddress.mockResolvedValue('/media/fresh');
  let followed = '';
  link.addEventListener('click', (event) => {
    if (link.dataset.browser) {
      followed = link.getAttribute('href') ?? '';
      event.preventDefault();
    }
  });
  fireEvent.click(link);
  await vi.waitFor(() => expect(followed).toBe('/media/fresh?save'));
  expect(link).toHaveAttribute('download', 'demo.mp4');
  expect(mock.download).not.toHaveBeenCalled();
});

it('aborts an old reference and ignores its later success without allocating a URL', async () => {
  const old = pending<Blob>();
  mock.attachmentDisplay
    .mockReturnValueOnce(old.promise)
    .mockResolvedValueOnce(new Blob(['new'], { type: 'image/png' }));
  const { rerender } = render(
    <MediaPreview reference="old" mime="image/png" />,
  );
  rerender(<MediaPreview reference="new" mime="image/png" />);
  await screen.findByAltText('Generated result');
  expect(mock.attachmentDisplay.mock.calls[0][1].aborted).toBe(true);
  await act(async () => old.resolve(new Blob(['old'])));
  expect(URL.createObjectURL).toHaveBeenCalledTimes(1);
  expect(screen.getByAltText('Generated result')).toHaveAttribute(
    'src',
    'blob:fixture-1',
  );
});

it('releases a prior loaded URL when MIME changes and ignores late decode events', async () => {
  mock.download.mockResolvedValue(new Blob(['pixels'], { type: 'image/png' }));
  const { rerender } = render(
    <MediaPreview reference="same" mime="image/png" />,
  );
  const previous = await screen.findByAltText('Generated result');
  rerender(<MediaPreview reference="same" mime="audio/mpeg" />);
  const current = await screen.findByLabelText('Generated audio result');
  fireEvent.error(previous);
  expect(current).toBeInTheDocument();
  expect(URL.revokeObjectURL).toHaveBeenCalledExactlyOnceWith('blob:fixture-1');
  expect(mock.download).toHaveBeenCalledTimes(1);
});

it.each(['resolve', 'reject'])(
  'ignores pending %s after unmount',
  async (outcome) => {
    const request = pending<Blob>();
    mock.attachmentDisplay.mockReturnValue(request.promise);
    const { unmount } = render(
      <MediaPreview reference="pending" mime="image/png" />,
    );
    expect(screen.getByRole('status')).toHaveTextContent(
      'Loading generated result',
    );
    unmount();
    await act(async () =>
      outcome === 'resolve'
        ? request.resolve(new Blob(['late']))
        : request.reject(new TypeError('late')),
    );
    expect(URL.createObjectURL).not.toHaveBeenCalled();
    expect(URL.revokeObjectURL).not.toHaveBeenCalled();
    expect(mock.attachmentDisplay.mock.calls[0][1].aborted).toBe(true);
  },
);

it.each(['audio/mpeg', 'video/mp4'])(
  'stops native %s playback and releases its source on unmount',
  async (mime) => {
    const { unmount, container } = render(
      <MediaPreview reference="player" mime={mime} />,
    );
    await screen.findByRole('link');
    const player = container.querySelector('audio,video')!;
    expect(player).toHaveAttribute('src', '/media/player');
    unmount();
    expect(HTMLMediaElement.prototype.pause).toHaveBeenCalledTimes(1);
    expect(HTMLMediaElement.prototype.load).toHaveBeenCalledTimes(1);
    expect(player).not.toHaveAttribute('src');
  },
);

it('frames a real PDF from its own address, and downloads it typed as PDF', async () => {
  // A blob: frame inherits this page's frame-ancestors 'none'; Safari shows it blank.
  mock.download.mockResolvedValue(
    new Blob(['%PDF-1.7 fixture'], { type: 'application/pdf' }),
  );
  const address = `/api/v1/attachment-frames/${'a'.repeat(32)}`;
  mock.attachmentFrame.mockResolvedValue({ frame_url: address });
  let typed = '';
  vi.mocked(URL.createObjectURL).mockImplementation((blob) => {
    typed = (blob as Blob).type;
    return 'blob:pdf';
  });
  render(
    <MediaPreview
      reference="opaque-reference"
      mime="application/pdf"
      label="report.pdf"
      downloadName="report.pdf"
    />,
  );
  const frame = await screen.findByTitle('report.pdf (PDF)');
  expect(frame.tagName).toBe('IFRAME');
  expect(frame).toHaveAttribute('src', address);
  expect(mock.attachmentFrame).toHaveBeenCalledExactlyOnceWith(
    'opaque-reference',
    expect.any(AbortSignal),
  );
  expect(typed).toBe('application/pdf');
  const link = screen.getByRole('link', { name: 'Download report.pdf' });
  expect(link).toHaveAttribute('download', 'report.pdf');
  expect(link).toHaveAttribute('href', 'blob:pdf');
});

it('offers a retry when a PDF has no frame address, never a blob frame', async () => {
  mock.download.mockResolvedValue(
    new Blob(['%PDF-1.7 fixture'], { type: 'application/pdf' }),
  );
  mock.attachmentFrame.mockRejectedValue(new Error('unavailable'));
  const { container } = render(
    <MediaPreview
      reference="opaque-reference"
      mime="application/pdf"
      label="report.pdf"
    />,
  );
  expect(
    await screen.findByRole('button', { name: 'Retry preview' }),
  ).toBeVisible();
  expect(container.querySelector('iframe')).toBeNull();
});

it('shows bounded plain-text attachments as code, never as markup', async () => {
  mock.download.mockResolvedValue(
    new Blob(['const answer = 42;\n<b>not bold</b>'], { type: 'text/plain' }),
  );
  const { container } = render(
    <MediaPreview
      reference="opaque-reference"
      mime="text/plain"
      label="notes.ts"
      downloadName="notes.ts"
    />,
  );
  expect(await screen.findByText(/const answer = 42;/)).toBeVisible();
  expect(container.querySelector('b')).toBeNull();
  expect(container.querySelector('iframe,object,embed')).toBeNull();
});

it('a text file has one download, its code block’s, which saves the file itself (desktop)', async () => {
  platform.discover.mockResolvedValue({
    status: 'ok',
    value: { kind: 'pywebview', platform: 'windows', capabilities: ['save'] },
  });
  platform.save.mockResolvedValue({ status: 'ok', value: { kind: 'file' } });
  mock.download.mockResolvedValue(
    new Blob(['{"order": 1042}'], { type: 'application/json' }),
  );
  render(
    <MediaPreview
      reference="json-reference"
      mime="application/json"
      label="order.json"
      downloadName="order.json"
      fill
    />,
  );

  const save = await screen.findByRole('button', {
    name: 'Download order.json',
  });
  expect(screen.queryAllByRole('link', { name: /Download/ })).toEqual([]);
  expect(screen.queryAllByRole('button', { name: /Download/ })).toEqual([save]);
  expect(screen.queryByRole('button', { name: 'Show as text' })).toBeNull();
  fireEvent.click(save);
  await vi.waitFor(() =>
    expect(platform.save).toHaveBeenCalledExactlyOnceWith(
      'json-reference',
      'order.json',
    ),
  );
});

it('in a browser, a text file’s download is the file’s own bytes under its name', async () => {
  platform.discover.mockResolvedValue({ status: 'unavailable' });
  const clicked: HTMLAnchorElement[] = [];
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
    this: HTMLAnchorElement,
  ) {
    clicked.push(this);
  });
  mock.download.mockResolvedValue(new Blob(['a,b\n1,2'], { type: 'text/csv' }));
  render(
    <MediaPreview
      reference="csv-reference"
      mime="text/csv"
      label="sales.csv"
      downloadName="sales.csv"
    />,
  );

  fireEvent.click(
    await screen.findByRole('button', { name: 'Download sales.csv' }),
  );
  await vi.waitFor(() => expect(clicked).toHaveLength(1));
  expect(clicked[0].getAttribute('href')).toBe('blob:fixture-1');
  expect(clicked[0].download).toBe('sales.csv');
  expect(clicked[0].isConnected).toBe(false);
  expect(platform.save).not.toHaveBeenCalled();
});

it('a Markdown file reads as a chat reply, its source one toggle away, never as markup', async () => {
  mock.download.mockResolvedValue(
    new Blob(['# Order replies\n\n- **1042** ships Friday\n\n<b>raw</b>'], {
      type: 'text/markdown',
    }),
  );
  const { container } = render(
    <MediaPreview
      reference="md-reference"
      mime="text/markdown"
      label="Slack outbox.md"
      downloadName="Slack outbox.md"
    />,
  );

  expect(
    await screen.findByRole('heading', { name: 'Order replies' }),
  ).toBeVisible();
  expect(screen.getByText('1042').tagName).toBe('STRONG');
  expect(container.querySelector('b')).toBeNull();
  expect(screen.queryByRole('button', { name: 'Wrap lines' })).toBeNull();

  const toggle = screen.getByRole('button', { name: 'Show as text' });
  expect(toggle).toHaveAttribute('aria-pressed', 'false');
  fireEvent.click(toggle);
  expect(toggle).toHaveAttribute('aria-pressed', 'true');
  expect(screen.queryByRole('heading', { name: 'Order replies' })).toBeNull();
  expect(screen.getByText(/# Order replies/)).toBeVisible();
  expect(screen.getByRole('button', { name: 'Wrap lines' })).toBeVisible();
  expect(
    screen.getAllByRole('button', { name: 'Download Slack outbox.md' }),
  ).toHaveLength(1);
});

it('downloads a result once when it mounts again, and again only on retry', async () => {
  mock.download.mockResolvedValue(new Blob(['pixels'], { type: 'image/png' }));
  const first = render(
    <MediaPreview reference="settled-once" mime="image/png" />,
  );
  await screen.findByAltText('Generated result');
  first.unmount();
  // A live preview becoming the settled one reuses the same bytes (B22).
  render(<MediaPreview reference="settled-once" mime="image/png" />);
  await screen.findByAltText('Generated result');
  expect(mock.download).toHaveBeenCalledTimes(1);
  fireEvent.error(screen.getByAltText('Generated result'));
  fireEvent.click(
    screen.getByRole('button', { name: 'Retry generated result' }),
  );
  await screen.findByAltText('Generated result');
  expect(mock.download).toHaveBeenCalledTimes(2);
});

it('waits for the same download when it mounts again before that download ends', async () => {
  const bytes = pending<Blob>();
  mock.download.mockReturnValue(bytes.promise);
  const first = render(<MediaPreview reference="in-flight" mime="image/png" />);
  // The live row is replaced by the saved one while the picture still downloads.
  first.unmount();
  render(<MediaPreview reference="in-flight" mime="image/png" />);
  await act(async () =>
    bytes.resolve(new Blob(['pixels'], { type: 'image/png' })),
  );
  expect(await screen.findByAltText('Generated result')).toBeVisible();
  expect(mock.download).toHaveBeenCalledTimes(1);
  expect(mock.download.mock.calls[0][1].aborted).toBe(false);
});

it('shows a large file it cannot preview at once and fetches it only when saved', async () => {
  platform.save.mockResolvedValue({ status: 'ok', value: { kind: 'file' } });
  render(
    <MediaPreview
      reference="opaque-reference"
      mime="application/octet-stream"
      label="sales-2026.csv"
      downloadName="sales-2026.csv"
      size={150 * 1024 * 1024}
    />,
  );
  expect(screen.getByText('sales-2026.csv')).toBeInTheDocument();
  expect(screen.getByText(/150(\.0)? MB/)).toBeInTheDocument();
  expect(mock.download).not.toHaveBeenCalled();
  fireEvent.click(
    screen.getByRole('button', { name: 'Download sales-2026.csv' }),
  );
  await vi.waitFor(() =>
    expect(platform.save).toHaveBeenCalledExactlyOnceWith(
      'opaque-reference',
      'sales-2026.csv',
    ),
  );
  expect(mock.download).not.toHaveBeenCalled();
});

it('saves a preview through the desktop window’s Save dialog, which ignores a download link (U46)', async () => {
  platform.discover.mockResolvedValue({
    status: 'ok',
    value: { kind: 'pywebview', platform: 'windows', capabilities: ['save'] },
  });
  platform.save.mockResolvedValue({ status: 'ok', value: { kind: 'file' } });
  render(
    <MediaPreview
      reference="clip-reference"
      mime="video/mp4"
      label="demo.mp4"
      downloadName="demo.mp4"
    />,
  );
  fireEvent.click(
    await screen.findByRole('link', { name: 'Download demo.mp4' }),
  );
  await vi.waitFor(() =>
    expect(platform.save).toHaveBeenCalledExactlyOnceWith(
      'clip-reference',
      'demo.mp4',
    ),
  );
});

it('in the media viewer shows the picture itself with its download, never another full-size button', async () => {
  mock.download.mockResolvedValue(
    new Blob(['fake pixels'], { type: 'image/png' }),
  );
  render(
    <MediaPreview
      reference="opaque-reference"
      mime="image/png"
      label="chart.png"
      downloadName="chart.png"
      fill
    />,
  );
  expect(await screen.findByAltText('chart.png')).toBeVisible();
  expect(screen.getByRole('group', { name: 'chart.png' })).toHaveAttribute(
    'data-fill',
    'true',
  );
  expect(
    screen.queryByRole('button', { name: /full size/ }),
  ).not.toBeInTheDocument();
  expect(
    screen.getByRole('link', { name: 'Download chart.png' }),
  ).toHaveAttribute('download', 'chart.png');
});

it('brings a picture in the viewer to its own size and back, from the button or the picture', async () => {
  mock.download.mockResolvedValue(
    new Blob(['fake pixels'], { type: 'image/png' }),
  );
  render(
    <MediaPreview
      reference="opaque-reference"
      mime="image/png"
      label="chart.png"
      downloadName="chart.png"
      fill
    />,
  );
  const picture = await screen.findByAltText('chart.png');
  Object.defineProperty(picture, 'naturalWidth', { value: 2400 });
  const view = picture.closest('.picture-zoom')!;
  fireEvent.click(screen.getByRole('button', { name: 'Zoom in' }));
  expect(view).toHaveAttribute('data-zoomed', 'true');
  expect(
    (picture.parentElement as HTMLElement).style.getPropertyValue(
      '--picture-width',
    ),
  ).toBe('2400px');
  fireEvent.click(screen.getByRole('button', { name: 'Zoom out' }));
  expect(view).not.toHaveAttribute('data-zoomed');
  fireEvent.click(picture);
  expect(view).toHaveAttribute('data-zoomed', 'true');
});

it('plays a video its browser cannot decode from the WebM copy, once (G1)', async () => {
  const copy = pending<string>();
  mock.mediaAddress
    .mockResolvedValueOnce('/media/made')
    .mockReturnValueOnce(copy.promise);
  render(<MediaPreview reference="made" mime="video/mp4" />);
  fireEvent.error(await screen.findByLabelText('Generated video result'));

  expect(mock.mediaAddress).toHaveBeenLastCalledWith(
    'made',
    expect.any(AbortSignal),
    true,
  );
  expect(screen.getByRole('status')).toHaveTextContent('Loading');
  expect(screen.queryByRole('alert')).toBeNull();
  copy.resolve('/media/made-webm');
  const player = await screen.findByLabelText('Generated video result');
  expect(player).toHaveAttribute('src', '/media/made-webm');

  // The copy failing too is a failure like any other: download or retry.
  fireEvent.error(player);
  expect(screen.getByRole('alert')).toHaveTextContent('could not be previewed');
  expect(mock.mediaAddress).toHaveBeenCalledTimes(2);
});

it('says a video cannot be previewed when its WebM copy is not to be had', async () => {
  mock.mediaAddress
    .mockResolvedValueOnce('/media/made')
    .mockRejectedValueOnce(new Error('resource_unavailable'));
  render(<MediaPreview reference="made" mime="video/mp4" />);
  fireEvent.error(await screen.findByLabelText('Generated video result'));
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'could not be previewed',
  );
});

it('shows a picture by its screen copy, keeping its place, and reads the file itself only to open or save it', async () => {
  const copy = new Blob(['small'], { type: 'image/jpeg' });
  const file = new Blob(['every pixel'], { type: 'image/png' });
  const shown = pending<Blob>();
  mock.attachmentDisplay.mockReturnValue(shown.promise);
  mock.download.mockResolvedValue(file);
  mock.open.mockReset();
  render(
    <MediaPreview
      reference="photo"
      mime="image/png"
      label="Garden"
      downloadName="garden.png"
      width={4000}
      height={3000}
    />,
  );
  expect(screen.getByRole('status')).toHaveStyle({
    aspectRatio: '4000 / 3000',
  });
  await act(async () => shown.resolve(copy));
  const picture = screen.getByAltText('Garden');
  expect(picture).toHaveAttribute('src', 'blob:fixture-1');
  expect(picture).toHaveAttribute('width', '4000');
  expect(picture).toHaveAttribute('height', '3000');
  expect(mock.download).not.toHaveBeenCalled();

  // Saved: the file's own bytes, under its name.
  platform.discover.mockResolvedValue({
    status: 'ok',
    value: { kind: 'browser', platform: 'windows', capabilities: [] },
  });
  const saved: string[] = [];
  const link = screen.getByRole<HTMLAnchorElement>('link', {
    name: 'Download Garden',
  });
  link.addEventListener('click', (event) => {
    if (link.dataset.browser) {
      saved.push(link.getAttribute('href')!);
      event.preventDefault();
    }
  });
  await act(async () => fireEvent.click(link));
  await vi.waitFor(() => expect(saved).toEqual(['blob:fixture-2']));
  expect(vi.mocked(URL.createObjectURL).mock.calls[1][0]).toBe(file);

  // Opened: the copy at once, then the file in its place.
  fireEvent.click(
    screen.getByRole('button', { name: 'View Garden full size' }),
  );
  const viewer = render(mock.open.mock.calls[0][0].content);
  const large = () => viewer.container.querySelector('img:not([hidden])')!;
  expect(large()).toHaveAttribute('src', 'blob:fixture-1');
  await vi.waitFor(() =>
    expect(viewer.container.querySelector('img[hidden]')).not.toBeNull(),
  );
  fireEvent.load(viewer.container.querySelector('img[hidden]')!);
  expect(large()).toHaveAttribute('src', 'blob:fixture-3');
  expect(vi.mocked(URL.createObjectURL).mock.calls[2][0]).toBe(file);
  expect(mock.download).toHaveBeenCalledTimes(1);
});

it('says so when a picture’s file can’t be read to save it, and saves no copy instead', async () => {
  mock.attachmentDisplay.mockResolvedValue(
    new Blob(['small'], { type: 'image/jpeg' }),
  );
  mock.download.mockRejectedValue(new Error('offline'));
  platform.discover.mockResolvedValue({
    status: 'ok',
    value: { kind: 'browser', platform: 'windows', capabilities: [] },
  });
  render(<MediaPreview reference="photo" mime="image/png" label="Garden" />);
  const link = await screen.findByRole<HTMLAnchorElement>('link', {
    name: 'Download Garden',
  });
  await act(async () => fireEvent.click(link));
  await vi.waitFor(() =>
    expect(mock.notify).toHaveBeenCalledWith(
      'Row-Bot couldn’t save that picture. Try again.',
      expect.anything(),
    ),
  );
  expect(link.dataset.browser).toBeUndefined();
});

/** What a pressed card put in the viewer. */
function opened() {
  expect(mock.open).toHaveBeenCalledTimes(1);
  const shown = mock.open.mock.calls[0][0] as {
    title: string;
    className: string;
    content: React.ReactElement;
  };
  expect(shown.className).toBe('media-lightbox');
  cleanup();
  render(shown.content);
  return shown;
}

it.each([true, false])(
  'a person’s own Markdown file opens formatted from its card (size known: %s)',
  async (known) => {
    mock.open.mockReset();
    const bytes = '# Trip plan\n\n- **Friday** fly';
    // Row-Bot never says what a person's file is: only that it is one.
    mock.download.mockResolvedValue(
      new Blob([bytes], { type: 'application/octet-stream' }),
    );
    render(
      <MediaPreview
        reference="own-md"
        mime="application/octet-stream"
        label="plan.md"
        downloadName="plan.md"
        size={known ? bytes.length : undefined}
      />,
    );
    const card = await screen.findByRole('button', { name: 'Open plan.md' });
    if (known) expect(mock.download).not.toHaveBeenCalled();
    expect(
      screen.getAllByRole(known ? 'button' : 'link', {
        name: 'Download plan.md',
      }),
    ).toHaveLength(1);
    fireEvent.click(card);
    expect(opened().title).toBe('plan.md');
    expect(
      await screen.findByRole('heading', { name: 'Trip plan' }),
    ).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Show as text' }));
    expect(screen.getByText(/# Trip plan/)).toBeVisible();
    expect(
      screen.getAllByRole('button', { name: 'Download plan.md' }),
    ).toHaveLength(1);
  },
);

it('a file that isn’t text, whatever its name, shows its download in the viewer', async () => {
  mock.download.mockResolvedValue(
    new Blob([new Uint8Array([0x4d, 0x5a, 0, 3])], {
      type: 'application/octet-stream',
    }),
  );
  render(
    <MediaPreview
      reference="not-text"
      mime="application/octet-stream"
      label="notes.txt"
      downloadName="notes.txt"
      size={4}
      fill
    />,
  );
  expect(
    await screen.findByRole('link', { name: 'Download notes.txt' }),
  ).toBeVisible();
  expect(screen.queryByRole('button', { name: /^Open/ })).toBeNull();
  expect(screen.queryByRole('button', { name: 'Copy code' })).toBeNull();
});

it.each([
  ['page.html', 900, 'HTML file'],
  ['data.csv', 256 * 1024 + 1, 'Too big to open here'],
  ['report.docx', 900, 'DOCX file'],
])('%s of %i bytes keeps a card that only downloads', (name, size, says) => {
  render(
    <MediaPreview
      reference={name}
      mime="application/octet-stream"
      label={name}
      downloadName={name}
      size={size}
    />,
  );
  expect(screen.getByText(new RegExp(says))).toBeVisible();
  expect(screen.queryByRole('button', { name: `Open ${name}` })).toBeNull();
  expect(
    screen.getByRole('button', { name: `Download ${name}` }),
  ).toBeVisible();
  expect(mock.download).not.toHaveBeenCalled();
});
