import {
  memo,
  useCallback,
  useEffect,
  useRef,
  useState,
  type MouseEvent,
  type SyntheticEvent,
} from 'react';
import {
  ChevronLeft,
  ChevronRight,
  Download,
  File as FileIcon,
  FileText,
  Maximize2,
  MessageSquare,
  Trash2,
} from 'lucide-react';
import { clientError } from '../../api/errors';
import { PictureZoom } from './PictureZoom';
import { useRuntime } from '../../runtime';
import { useNotify, useOverlay } from '../../ui/overlays';
import { announceSaved } from './save-file';
import { formatBytes } from './format-bytes';
import { useFileDeleted } from './deleted-files';
import { AppLink } from '../../ui/app-link';
import { Button, IconButton } from '../../ui/primitives';
import { readAhead, resumed } from '../video/media-urls';
import { CodeBlock, languageForFile } from './CodeBlock';
import { FileMarkdown } from './FileMarkdown';
import { resolveLanguage } from './syntax-languages';
import { opensAsText, readText, TEXT_LIMIT } from './text-files';

type PreviewKind = 'image' | 'audio' | 'video' | 'pdf' | 'text' | 'download';
const images = new Set([
  'image/png',
  'image/jpeg',
  'image/gif',
  'image/webp',
  'image/avif',
  'image/bmp',
]);
const audio = new Set([
  'audio/mpeg',
  'audio/mp4',
  'audio/ogg',
  'audio/wav',
  'audio/x-wav',
  'audio/webm',
  'audio/flac',
  'audio/aac',
]);
const video = new Set([
  'video/mp4',
  'video/webm',
  'video/ogg',
  'video/quicktime',
]);
/** Videos the server also offers as WebM, for a browser without H.264 (G1). */
const WEBM_SOURCES = new Set(['video/mp4', 'video/quicktime']);
const textTypes = new Set([
  'application/json',
  'application/xml',
  'application/yaml',
  'application/x-yaml',
  'application/javascript',
  'application/typescript',
  'application/x-sh',
  'application/sql',
  'application/toml',
]);
function mediaType(value: string) {
  return value.split(';', 1)[0].trim().toLowerCase();
}
function previewKind(declared: string, actual: string): PreviewKind {
  const mime = mediaType(declared);
  if (actual && mediaType(actual) !== mime) return 'download';
  if (images.has(mime)) return 'image';
  if (audio.has(mime)) return 'audio';
  if (video.has(mime)) return 'video';
  if (mime === 'application/pdf') return 'pdf';
  // HTML stays download-only: it is never rendered, even as source.
  if ((mime.startsWith('text/') && mime !== 'text/html') || textTypes.has(mime))
    return 'text';
  return 'download';
}

/** A file with no inline preview shows as a card with its name and size. */
export function showsAsFileCard(mime: string): boolean {
  return previewKind(mime, '') === 'download';
}

const AUDIO_NAMES: Record<string, string> = { mpeg: 'MP3', 'x-wav': 'WAV' };

/** "PNG image", "PDF", "TXT file": what a person calls it, never a media type. */
export function fileKind(mime: string, name = ''): string {
  const [family, subtype = ''] = mediaType(mime).split('/');
  const extension = /\.([a-z0-9]{1,8})$/i.exec(name)?.[1]?.toUpperCase();
  if (subtype === 'pdf') return 'PDF';
  if (family === 'image' && /^[a-z0-9]+$/.test(subtype))
    return `${subtype.toUpperCase()} image`;
  if (family === 'video' && /^[a-z0-9]+$/.test(subtype))
    return `${subtype.toUpperCase()} video`;
  if (family === 'audio')
    return `${AUDIO_NAMES[subtype] ?? subtype.toUpperCase()} audio`;
  return extension ? `${extension} file` : 'File';
}

export { formatBytes };

// Results are immutable per reference, so a settled download is kept for the
// session (bounded) and reused when the same result mounts again, for example
// when a live preview becomes the settled one. Retry always downloads again.
const RECENT_LIMIT = 24;
const RECENT_BYTES = 96 * 1024 * 1024;
const recent = new WeakMap<object, Map<string, Blob>>();
function remembered(owner: object, reference: string) {
  const entries = recent.get(owner);
  const blob = entries?.get(reference);
  if (entries && blob) {
    entries.delete(reference);
    entries.set(reference, blob);
  }
  return blob;
}
function remember(owner: object, reference: string, blob: Blob) {
  let entries = recent.get(owner);
  if (!entries) recent.set(owner, (entries = new Map()));
  entries.delete(reference);
  if (blob.size > RECENT_BYTES) return;
  entries.set(reference, blob);
  let total = [...entries.values()].reduce((sum, item) => sum + item.size, 0);
  for (const [key, value] of entries) {
    if (entries.size <= RECENT_LIMIT && total <= RECENT_BYTES) break;
    entries.delete(key);
    total -= value.size;
  }
}
// A result still downloading is shared too: a preview that mounts again in
// the same update (the live row replaced by the saved one) waits for the same
// download instead of starting another. Once no preview waits for it, it is
// cancelled: at once when it has finished, else after that update.
type Flight = {
  result: Promise<Blob>;
  waiting: number;
  done: boolean;
  stop: AbortController;
};
const flights = new WeakMap<object, Map<string, Flight>>();
function sharedDownload(
  owner: object,
  key: string,
  start: (signal: AbortSignal) => Promise<Blob>,
  signal: AbortSignal,
): Promise<Blob> {
  let entries = flights.get(owner);
  if (!entries) flights.set(owner, (entries = new Map()));
  const live = entries;
  let flight = live.get(key);
  if (!flight) {
    const stop = new AbortController();
    const started: Flight = {
      waiting: 0,
      done: false,
      stop,
      result: start(stop.signal).finally(() => {
        started.done = true;
        if (live.get(key) === started) live.delete(key);
      }),
    };
    live.set(key, started);
    flight = started;
  }
  const current = flight;
  current.waiting += 1;
  signal.addEventListener(
    'abort',
    () => {
      current.waiting -= 1;
      const release = () => {
        if (current.waiting > 0) return;
        if (live.get(key) === current) live.delete(key);
        current.stop.abort();
      };
      if (current.done) release();
      else queueMicrotask(release);
    },
    { once: true },
  );
  return current.result;
}
/** A file whole: kept from before, being read already, or read now. */
function wholeFile(
  controller: ReturnType<typeof useRuntime>['controller'],
  reference: string,
  mime: string,
  signal: AbortSignal,
): Promise<Blob> {
  const key = `${mediaType(mime)} ${reference}`;
  const cached = remembered(controller, key);
  if (cached) return Promise.resolve(cached);
  return sharedDownload(
    controller,
    key,
    (stop) => controller.download(reference, stop),
    signal,
  ).then((blob) => {
    remember(controller, key, blob);
    return blob;
  });
}

/** A picture as a chat shows it: a lighter copy, or the file when it's small. */
function screenCopy(
  controller: ReturnType<typeof useRuntime>['controller'],
  reference: string,
  signal: AbortSignal,
): Promise<Blob> {
  const key = `screen ${reference}`;
  const cached = remembered(controller, key);
  if (cached) return Promise.resolve(cached);
  return sharedDownload(
    controller,
    key,
    async (stop) => {
      const blob = await controller.attachmentDisplay(reference, stop);
      if (!blob) throw new Error('media_unavailable');
      return blob;
    },
    signal,
  ).then((blob) => {
    remember(controller, key, blob);
    return blob;
  });
}

/** Tests and sign-out: drop remembered results for a controller. */
export function forgetMediaPreviews(owner: object) {
  recent.delete(owner);
  flights.delete(owner);
}

async function isPdf(blob: Blob) {
  const head = new Uint8Array(await blob.slice(0, 5).arrayBuffer());
  return String.fromCharCode(...head) === '%PDF-';
}

const EXTENSIONS: Record<string, string> = {
  'image/png': 'png',
  'image/jpeg': 'jpg',
  'image/gif': 'gif',
  'image/webp': 'webp',
  'video/mp4': 'mp4',
  'audio/mpeg': 'mp3',
  'audio/ogg': 'ogg',
  'audio/wav': 'wav',
  'audio/flac': 'flac',
  'audio/aac': 'aac',
  'application/pdf': 'pdf',
};

/**
 * A saved file's name when its message gives none: the prompt (or label) in a
 * few words, else what it is, with the extension its type needs.
 */
export function defaultDownloadName(mime: string, words?: string) {
  const full = (words ?? '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '');
  // At most 48 characters, ending on a whole word.
  const slug =
    full.length <= 48 ? full : full.slice(0, 49).replace(/-[^-]*$/, '');
  const kind = mime.split('/')[0];
  const base =
    slug || (['image', 'video', 'audio'].includes(kind) ? kind : 'file');
  const extension = EXTENSIONS[mime];
  return extension ? `${base}.${extension}` : base;
}

/**
 * Local media from the authenticated controller, embedded by type: images
 * with a full-size view, native audio/video players, an inline PDF viewer,
 * highlighted text, and a file card for anything else. The controller keeps
 * download authentication, size and cancellation policy. A player is given the
 * file's address, not the file: it reads the parts it plays, so a long video
 * starts at once and is never held whole in memory.
 * Its props are plain values: a re-rendered message never renders it again.
 */
export const MediaPreview = memo(function MediaPreview({
  reference,
  mime,
  label,
  downloadName: givenName,
  caption,
  size,
  width,
  height,
  fill = false,
}: {
  reference: string;
  mime: string;
  label?: string;
  downloadName?: string;
  /** For generated images: the prompt, shown on hover and in the viewer. */
  caption?: string;
  size?: number;
  /** A picture's or video's own size: its place is kept while it loads. */
  width?: number;
  height?: number;
  /** Shown in the media viewer: as large as it fits, with its download below. */
  fill?: boolean;
}) {
  const downloadName = givenName || defaultDownloadName(mime, caption || label);
  const fileName = givenName || label || '';
  const accessibleLabel = label || 'Generated result';
  const displayLabel = label || 'generated result';
  const { controller, platform } = useRuntime();
  const overlay = useOverlay();
  const [result, setResult] = useState<{
    reference: string;
    mime: string;
    url: string;
    kind: PreviewKind;
    text?: string;
    /** A PDF's frame address: its own, which only Row-Bot's pages may frame. */
    frame?: string;
    bytes: number;
    /** The screen copy of a picture: opening and saving use the file itself. */
    copy?: boolean;
  } | null>(null);
  const [error, setError] = useState<{
    reference: string;
    mime: string;
    message: string;
    /** The file isn't there any more: nothing to try again. */
    gone: boolean;
  } | null>(null);
  const deleted = useFileDeleted(reference);
  const [failedUrl, setFailedUrl] = useState('');
  const [attempt, setAttempt] = useState(0);
  // A browser that can't play a video's H.264 plays its WebM copy (G1).
  const [webm, setWebm] = useState<{
    key: string;
    url: string | null;
  } | null>(null);
  const webmFetch = useRef<AbortController | null>(null);
  const player = useRef<HTMLMediaElement | null>(null);
  const picture = useRef<HTMLImageElement | null>(null);
  // A file with no inline preview and a known size shows its card at once and
  // is fetched only when it is downloaded: a 150 MB CSV is never pulled in
  // just to draw its card.
  const onDemand =
    previewKind(mime, '') === 'download' &&
    size !== undefined &&
    !(fill && size <= TEXT_LIMIT && opensAsText(fileName, mime));
  const setPlayer = useCallback((node: HTMLMediaElement | null) => {
    const previous = player.current;
    if (previous && previous !== node) {
      previous.pause();
      previous.removeAttribute('src');
      previous.load();
    }
    player.current = node;
  }, []);

  useEffect(() => {
    if (onDemand || deleted) return;
    const abort = new AbortController();
    let owned = '';
    setResult(null);
    setError(null);
    setFailedUrl('');
    const played = previewKind(mime, '');
    const whole = () =>
      attempt === 0
        ? wholeFile(controller, reference, mime, abort.signal)
        : controller.download(reference, abort.signal).then((blob) => {
            remember(controller, `${mediaType(mime)} ${reference}`, blob);
            return blob;
          });
    let copy = false;
    void (
      played === 'image' && !fill && attempt === 0
        ? screenCopy(controller, reference, abort.signal).then(
            (blob) => {
              copy = true;
              return blob;
            },
            (cause: unknown) => {
              if (abort.signal.aborted) throw cause;
              return whole();
            },
          )
        : played === 'video' || played === 'audio'
          ? // What has no address to play from (not really a video, or a post's
            // own file) is read whole, and shows as what it is.
            controller
              .mediaAddress(reference, abort.signal)
              .catch((cause: unknown) => {
                if (abort.signal.aborted) throw cause;
                return whole();
              })
          : whole()
    )
      .then(async (blob) => {
        if (abort.signal.aborted) return;
        if (typeof blob === 'string') {
          setResult({ reference, mime, url: blob, kind: played, bytes: 0 });
          return;
        }
        let kind = copy ? played : previewKind(mime, blob.type);
        let body: Blob = blob;
        let text: string | undefined;
        let frame: string | undefined;
        if (kind === 'pdf') {
          // A PDF frame only ever shows bytes that are a PDF, typed as one. It is
          // framed from its own address: a blob: frame inherits this page's
          // frame-ancestors 'none', and Safari then shows it blank.
          if (await isPdf(blob)) {
            body = new Blob([blob], { type: 'application/pdf' });
            frame = (await controller.attachmentFrame(reference, abort.signal))
              .frame_url;
          } else kind = 'download';
        } else if (
          kind === 'text' ||
          // The viewer opens a file whose name says text, once its bytes agree.
          (fill && kind === 'download' && opensAsText(fileName, mime))
        ) {
          const words = blob.size <= TEXT_LIMIT ? await readText(blob) : null;
          kind = words === null ? 'download' : 'text';
          text = words ?? undefined;
        }
        if (abort.signal.aborted) return;
        owned = URL.createObjectURL(body);
        setResult({
          reference,
          mime,
          url: owned,
          kind,
          text,
          frame,
          bytes: blob.size,
          copy,
        });
      })
      .catch((cause: unknown) => {
        if (abort.signal.aborted) return;
        const { code, message } = clientError(cause);
        setError({ reference, mime, message, gone: code === 'not_found' });
      });
    return () => {
      abort.abort();
      if (owned) URL.revokeObjectURL(owned);
    };
  }, [controller, reference, mime, fileName, attempt, onDemand, fill, deleted]);
  useEffect(() => () => webmFetch.current?.abort(), []);

  /** Opens a text file in the viewer; nothing for any other file. */
  const openFile = (name: string, bytes: number) =>
    opensAsText(name, mime) && bytes <= TEXT_LIMIT
      ? () =>
          openMediaViewer(overlay, {
            reference,
            mime,
            name: label || name,
            fileName: name,
            size: bytes,
          })
      : undefined;
  if (
    deleted ||
    (error?.reference === reference && error.mime === mime && error.gone)
  )
    return <DeletedPreview reference={reference} label={label} />;
  if (onDemand)
    return (
      <FileOnDemand
        reference={reference}
        mime={mime}
        label={label || 'Generated file'}
        name={downloadName}
        size={size}
        onOpen={fill ? undefined : openFile(fileName, size)}
      />
    );
  const current =
    result?.reference === reference && result.mime === mime ? result : null;
  const failure =
    error?.reference === reference && error.mime === mime ? error.message : '';
  const retry = (
    <Button onClick={() => setAttempt((value) => value + 1)}>
      {label ? 'Retry preview' : 'Retry generated result'}
    </Button>
  );
  // The place it will take, kept while it loads. A video's is wide until its
  // size is known.
  const video = previewKind(mime, '') === 'video';
  const shape =
    width && height ? `${width} / ${height}` : video ? '16 / 9' : undefined;
  const place = {
    'data-sized': !fill && shape ? 'true' : undefined,
    style: !fill && shape ? { aspectRatio: shape } : undefined,
  };
  if (!current)
    return failure ? (
      <div
        role="alert"
        className="media-preview-error"
        data-media-ref={reference}
      >
        {failure} {retry}
      </div>
    ) : (
      <p
        role="status"
        className="media-preview-status"
        data-kind={previewKind(mime, '')}
        data-media-ref={reference}
        {...place}
      >
        Loading {displayLabel}…
      </p>
    );

  const decodeFailed = failedUrl === current.url;
  const language = languageForFile(downloadName, current.mime);
  // A picture in a message has its download among its tools, and a text file
  // in its code block's header: neither gets a second one below.
  const actions =
    decodeFailed || (current.kind === 'image' ? fill : current.kind !== 'text');
  const onError = () => setFailedUrl(current.url);
  const webmKey = `${attempt} ${current.url}`;
  const copy = webm?.key === webmKey ? webm : null;
  const onPlayerError = (event: SyntheticEvent<HTMLMediaElement>) => {
    const address = () =>
      controller.mediaAddress(reference, undefined, Boolean(copy));
    if (resumed(event.currentTarget, address, onError)) return;
    if (copy || !WEBM_SOURCES.has(current.mime)) {
      onError();
      return;
    }
    setWebm({ key: webmKey, url: null });
    webmFetch.current?.abort();
    const abort = new AbortController();
    webmFetch.current = abort;
    controller.mediaAddress(reference, abort.signal, true).then(
      (url) => {
        if (!abort.signal.aborted) setWebm({ key: webmKey, url });
      },
      () => {
        if (!abort.signal.aborted) onError();
      },
    );
  };
  const isAddress = !current.url.startsWith('blob:');
  const saveUrl = (url: string) => (isAddress ? `${url}?save` : url);
  // The desktop window ignores a link's download: it saves through its own
  // Save dialog instead; a browser keeps the link (U46).
  const save = (event: MouseEvent<HTMLAnchorElement>) => {
    const link = event.currentTarget;
    if (link.dataset.browser) return;
    event.preventDefault();
    saveThrough(link);
  };
  // A text file's one download is its code block's icon: it saves the file
  // itself, as the link does, never the text as shown.
  const saveFile = () => {
    const link = document.createElement('a');
    link.href = saveUrl(current.url);
    link.download = downloadName;
    saveThrough(link);
  };
  const saveThrough = (link: HTMLAnchorElement) => {
    void platform.discover().then(async (found) => {
      if (found.status === 'ok' && found.value.kind === 'pywebview')
        void platform.save(reference, downloadName).then((result) => {
          if (result.status === 'ok')
            announceSaved(overlay.notify, result.value, downloadName);
        });
      else {
        // A player's address may be gone by now (Row-Bot started again): the
        // download gets its own, and the browser reads it straight to disk.
        // A picture shown by its screen copy is saved as the file itself.
        let file = '';
        if (isAddress)
          link.href = saveUrl(
            await controller.mediaAddress(reference).catch(() => current.url),
          );
        else if (current.copy) {
          try {
            file = URL.createObjectURL(
              await wholeFile(
                controller,
                reference,
                mime,
                new AbortController().signal,
              ),
            );
          } catch {
            overlay.notify(
              'Row-Bot couldn’t save that picture. Try again.',
              'warning',
            );
            return;
          }
          link.href = file;
        }
        link.dataset.browser = 'true';
        if (link.isConnected) link.click();
        else {
          document.body.append(link);
          link.click();
          link.remove();
        }
        if (isAddress || file) delete link.dataset.browser;
        if (file) setTimeout(() => URL.revokeObjectURL(file), 60_000);
      }
    });
  };
  const download = (
    <a
      className="media-preview-download"
      href={saveUrl(current.url)}
      download={downloadName}
      onClick={save}
      aria-label={`Download ${displayLabel}`}
      title={`Download ${displayLabel}`}
    >
      <Download aria-hidden />
      <span className="media-preview-download-text">Download</span>
    </a>
  );
  const openViewer = () => {
    const shown = picture.current?.naturalWidth ?? 0;
    overlay.open({
      title: accessibleLabel,
      description: caption ?? '',
      className: 'media-lightbox',
      content: (
        <figure className="media-lightbox-figure">
          <PictureZoom>
            {current.copy ? (
              <FullPicture
                reference={reference}
                mime={mime}
                copy={current.url}
                density={width && shown ? shown / width : 1}
                alt={accessibleLabel}
              />
            ) : (
              <img src={current.url} alt={accessibleLabel} />
            )}
          </PictureZoom>
          <a
            className="button secondary"
            href={current.url}
            download={downloadName}
            onClick={save}
          >
            <Download size={16} aria-hidden /> Download
          </a>
        </figure>
      ),
    });
  };
  return (
    <div
      className="media-preview"
      role="group"
      aria-label={accessibleLabel}
      data-media-ref={reference}
      data-kind={current.kind}
      data-failed={decodeFailed ? 'true' : undefined}
      data-fill={fill ? 'true' : undefined}
    >
      {!decodeFailed && current.kind === 'image' && fill && (
        <PictureZoom>
          <img src={current.url} alt={accessibleLabel} onError={onError} />
        </PictureZoom>
      )}
      {!decodeFailed && current.kind === 'image' && !fill && (
        <div className="media-image-frame">
          <img
            ref={picture}
            className="message-media"
            src={current.url}
            width={width}
            height={height}
            alt={accessibleLabel}
            onError={onError}
            onClick={openViewer}
          />
          {caption && (
            <span className="media-image-caption" aria-hidden>
              {caption}
            </span>
          )}
          <span className="media-image-tools">
            <IconButton
              size="sm"
              label={`View ${displayLabel} full size`}
              onClick={openViewer}
            >
              <Maximize2 size={15} aria-hidden />
            </IconButton>
            {download}
          </span>
        </div>
      )}
      {!decodeFailed && current.kind === 'audio' && (
        <audio
          ref={setPlayer}
          className="message-media"
          src={current.url}
          controls
          preload="metadata"
          aria-label="Generated audio result"
          onError={onPlayerError}
        >
          Your browser cannot play this audio. Use the download below.
        </audio>
      )}
      {!decodeFailed && current.kind === 'video' && copy && !copy.url && (
        <p
          role="status"
          className="media-preview-status"
          data-kind="video"
          data-media-ref={reference}
          {...place}
        >
          Loading {displayLabel}…
        </p>
      )}
      {!decodeFailed && current.kind === 'video' && (!copy || copy.url) && (
        <video
          ref={setPlayer}
          className="message-media"
          src={copy?.url ?? current.url}
          style={fill ? undefined : { aspectRatio: `auto ${shape}` }}
          controls
          preload="metadata"
          playsInline
          aria-label="Generated video result"
          onSeeking={readAhead}
          onError={onPlayerError}
        >
          Your browser cannot play this video. Use the download below.
        </video>
      )}
      {!decodeFailed && current.kind === 'pdf' && (
        <iframe
          className="media-pdf"
          src={current.frame}
          title={`${accessibleLabel} (PDF)`}
          referrerPolicy="no-referrer"
        />
      )}
      {!decodeFailed && current.kind === 'text' && (
        <CodeBlock
          text={current.text ?? ''}
          language={language}
          title={label}
          download={{ label: `Download ${displayLabel}`, save: saveFile }}
          rendered={
            resolveLanguage(language) === 'markdown' ? (
              <FileMarkdown text={current.text ?? ''} />
            ) : undefined
          }
        />
      )}
      {!decodeFailed && current.kind === 'download' && (
        <FileCard
          label={label || 'Generated file'}
          name={downloadName}
          mime={current.mime}
          size={size ?? current.bytes}
          onOpen={fill ? undefined : openFile(fileName, current.bytes)}
        />
      )}
      {decodeFailed && (
        <div role="alert" className="media-preview-error">
          This file could not be previewed. Download it or retry. {retry}
        </div>
      )}
      {actions && <div className="media-preview-actions">{download}</div>}
    </div>
  );
});

/** In place of a file that was deleted from its chat: what it was, and nothing to press. */
function DeletedPreview({
  reference,
  label,
}: {
  reference: string;
  label?: string;
}) {
  return (
    <p className="media-preview-gone" data-media-ref={reference}>
      <Trash2 size={15} aria-hidden />
      {label ? `“${label}” was deleted.` : 'This file was deleted.'}
    </p>
  );
}

/**
 * A picture in the viewer: its screen copy at once, then the file itself in
 * the same place. `density` is the copy's width by the file's, so the copy
 * takes the file's size.
 */
function FullPicture({
  reference,
  mime,
  copy,
  density,
  alt,
}: {
  reference: string;
  mime: string;
  copy: string;
  density: number;
  alt: string;
}) {
  const { controller } = useRuntime();
  const [url, setUrl] = useState('');
  useEffect(() => {
    const abort = new AbortController();
    let owned = '';
    wholeFile(controller, reference, mime, abort.signal).then(
      (blob) => {
        if (abort.signal.aborted) return;
        owned = URL.createObjectURL(blob);
        setUrl(owned);
      },
      // The copy stays: the person still sees the picture.
      () => undefined,
    );
    return () => {
      abort.abort();
      if (owned) URL.revokeObjectURL(owned);
    };
  }, [controller, reference, mime]);
  const [ready, setReady] = useState('');
  return (
    <>
      {ready !== url || !url ? (
        <img src={copy} srcSet={`${copy} ${density}x`} alt={alt} />
      ) : (
        <img src={url} alt={alt} />
      )}
      {url && ready !== url && (
        // Read in full before it takes the copy's place: nothing blinks.
        <img src={url} alt="" hidden onLoad={() => setReady(url)} />
      )}
    </>
  );
}

/** A file by its name, size and kind; one that is text opens in the viewer when pressed. */
function FileCard({
  label,
  name,
  mime,
  size,
  onOpen,
}: {
  label: string;
  name: string;
  mime: string;
  size: number;
  onOpen?: () => void;
}) {
  const about = (
    <>
      <span className="media-file-icon" aria-hidden>
        {onOpen ? <FileText /> : <FileIcon />}
      </span>
      <span className="media-file-text">
        <strong>{label}</strong>
        <small>
          {formatBytes(size)} · {fileKind(mime, name)}
          {size > TEXT_LIMIT && opensAsText(name, mime)
            ? ' · Too big to open here'
            : ''}
        </small>
      </span>
    </>
  );
  return onOpen ? (
    <button
      type="button"
      className="media-file-card"
      aria-label={`Open ${label}`}
      aria-haspopup="dialog"
      onClick={onOpen}
    >
      {about}
    </button>
  ) : (
    <div className="media-file-card">{about}</div>
  );
}

function FileOnDemand({
  reference,
  mime,
  label,
  name,
  size,
  onOpen,
}: {
  reference: string;
  mime: string;
  label: string;
  name: string;
  size: number;
  onOpen?: () => void;
}) {
  const { platform } = useRuntime();
  const [busy, setBusy] = useState(false);
  const notify = useNotify();
  const [error, setError] = useState('');
  // The desktop window saves through its own Save dialog; a browser downloads.
  async function save() {
    setBusy(true);
    setError('');
    const result = await platform.save(reference, name);
    setBusy(false);
    if (result.status === 'ok') announceSaved(notify, result.value, name);
    else if (result.status === 'unavailable')
      setError('Row-Bot couldn’t save that file. Try again.');
  }
  return (
    <div
      className="media-preview"
      role="group"
      aria-label={label}
      data-media-ref={reference}
      data-kind="download"
    >
      <FileCard
        label={label}
        name={name}
        mime={mime}
        size={size}
        onOpen={onOpen}
      />
      {error && (
        <div role="alert" className="media-preview-error">
          {error}
        </div>
      )}
      <div className="media-preview-actions">
        <button
          type="button"
          className="media-preview-download"
          onClick={() => void save()}
          disabled={busy}
          aria-label={`Download ${label}`}
          title={`Download ${label}`}
        >
          <Download aria-hidden />
          <span className="media-preview-download-text">
            {busy ? 'Downloading…' : 'Download'}
          </span>
        </button>
      </div>
    </div>
  );
}

/** An attached file shows as its server thumbnail rather than in full. */
export function showsAsThumbnail(mime: string): boolean {
  return previewKind(mime, '') === 'image';
}

/** The longest side of a server thumbnail, in pixels. */
const THUMBNAIL = 160;

/**
 * An attached picture in the transcript: its small server thumbnail inline.
 * The whole file is read only when it is opened in the media viewer (a
 * 10 MB photo costs a few KB until then).
 */
export function AttachmentThumbnail({
  reference,
  mime,
  name,
  size,
  width,
  height,
}: {
  reference: string;
  mime: string;
  name: string;
  size?: number;
  width?: number;
  height?: number;
}) {
  const { controller } = useRuntime();
  const overlay = useOverlay();
  const scale =
    width && height ? Math.min(1, THUMBNAIL / Math.max(width, height)) : 0;
  const [thumbnail, setThumbnail] = useState<{
    reference: string;
    url: string;
  } | null>(null);
  const [failed, setFailed] = useState('');
  const [ready, setReady] = useState('');
  const deleted = useFileDeleted(reference);
  const [gone, setGone] = useState('');
  useEffect(() => {
    if (deleted) return;
    setGone('');
    const abort = new AbortController();
    let owned = '';
    controller.attachmentThumbnail(reference, abort.signal).then(
      (blob) => {
        if (abort.signal.aborted) return;
        if (!blob) {
          setFailed(reference);
          return;
        }
        owned = URL.createObjectURL(blob);
        setThumbnail({ reference, url: owned });
      },
      (cause: unknown) => {
        if (abort.signal.aborted) return;
        if (clientError(cause).code === 'not_found') setGone(reference);
        else setFailed(reference);
      },
    );
    return () => {
      abort.abort();
      if (owned) URL.revokeObjectURL(owned);
    };
  }, [controller, reference, deleted]);
  const open = () => openMediaViewer(overlay, { reference, mime, name, size });
  const view = (
    <IconButton size="sm" label={`View ${name} full size`} onClick={open}>
      <Maximize2 size={15} aria-hidden />
    </IconButton>
  );
  const loaded = thumbnail?.reference === reference ? thumbnail.url : '';
  // Read in full before it takes the waiting place: the message keeps its height.
  const shown = loaded && ready === loaded ? loaded : '';
  if (deleted || gone === reference)
    return <DeletedPreview reference={reference} label={name} />;
  if (failed === reference)
    return (
      <div
        className="media-preview"
        role="group"
        aria-label={name}
        data-media-ref={reference}
        data-kind="image"
      >
        <div className="media-file-card">
          <span className="media-file-icon" aria-hidden>
            <FileIcon />
          </span>
          <span className="media-file-text">
            <strong>{name}</strong>
            <small>No preview</small>
          </span>
          {view}
        </div>
      </div>
    );
  if (!shown)
    return (
      <p
        role="status"
        className="media-preview-status"
        data-kind="image"
        data-thumbnail="true"
        data-media-ref={reference}
        data-sized={scale ? 'true' : undefined}
        style={
          scale
            ? {
                width: Math.max(1, Math.round(width! * scale)),
                aspectRatio: `${width} / ${height}`,
              }
            : undefined
        }
      >
        Loading {name}…
        {loaded && (
          <img
            src={loaded}
            alt=""
            hidden
            onLoad={() => setReady(loaded)}
            onError={() => setFailed(reference)}
          />
        )}
      </p>
    );
  return (
    <div
      className="media-preview"
      role="group"
      aria-label={name}
      data-media-ref={reference}
      data-kind="image"
    >
      <div className="media-image-frame media-thumbnail">
        <img
          className="message-media"
          src={shown}
          alt={name}
          onClick={open}
          onError={() => setFailed(reference)}
        />
        <span className="media-image-tools">{view}</span>
      </div>
    </div>
  );
}

/** A recording kept in several files: one part at a time, each with its player and download. */
function PartsPreview({
  references,
  mime,
  name,
}: {
  references: readonly string[];
  mime: string;
  name: string;
}) {
  const [part, setPart] = useState(0);
  const label = `${name}, part ${part + 1} of ${references.length}`;
  return (
    <div className="media-parts">
      <MediaPreview
        reference={references[part]}
        mime={mime}
        label={label}
        downloadName={defaultDownloadName(mime, `${name} part ${part + 1}`)}
        fill
      />
      <div className="media-parts-steps" role="group" aria-label="Parts">
        <IconButton
          label="Previous part"
          disabled={part === 0}
          onClick={() => setPart(part - 1)}
        >
          <ChevronLeft size={18} aria-hidden />
        </IconButton>
        <span aria-live="polite">
          Part {part + 1} of {references.length}
        </span>
        <IconButton
          label="Next part"
          disabled={part === references.length - 1}
          onClick={() => setPart(part + 1)}
        >
          <ChevronRight size={18} aria-hidden />
        </IconButton>
      </div>
    </div>
  );
}

/** A picture, video or text file by its reference, opened in the media viewer:
 * as large as the window allows, with its player and download (a post's files
 * are checked there before they go out). *title*: the viewer's heading when it
 * should read as words, not the file's name ("Slack outbox"). */
export function openMediaViewer(
  overlay: ReturnType<typeof useOverlay>,
  media: {
    reference: string;
    mime: string;
    name: string;
    size?: number;
    title?: string;
    /** The file's own name, when *name* is what a person calls it ("Plan"). */
    fileName?: string;
    /** Opened outside its chat: the chat it is from, one press away. */
    chat?: string;
    /** A long recording's other files, in order: the viewer steps through them. */
    laterParts?: readonly string[];
  },
) {
  const file = media.laterParts?.length ? (
    <PartsPreview
      references={[media.reference, ...media.laterParts]}
      mime={media.mime}
      name={media.name}
    />
  ) : (
    <MediaPreview
      reference={media.reference}
      mime={media.mime}
      label={media.name}
      downloadName={media.fileName ?? media.name}
      size={media.size}
      fill
    />
  );
  overlay.open({
    title: media.title ?? media.name,
    description: '',
    className: 'media-lightbox',
    content: media.chat ? (
      <div className="media-from-chat">
        {file}
        <AppLink
          className="button secondary"
          to={`/conversations/${encodeURIComponent(media.chat)}`}
          onClick={() => overlay.close()}
        >
          <MessageSquare size={16} aria-hidden /> Open conversation
        </AppLink>
      </div>
    ) : (
      file
    ),
  });
}
