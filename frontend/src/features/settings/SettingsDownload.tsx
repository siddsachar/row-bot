import { useEffect, useState } from 'react';
import type { SettingsDownloadsView, SettingsSnapshot } from '../../api/types';
import { sizeWords } from '../local-runtime/words';

const DOWNLOADING_MS = 1000;

type Download = SettingsDownloadsView['downloads'][number];

/** "323 MB", or "about 300 MB" when it isn't known exactly. */
export const downloadSize = (download: Download) =>
  `${download.about ? 'about ' : ''}${sizeWords(download.total_bytes)}`;

/**
 * The download behind an Install button: its size, and how far it is while it runs, also when it was started
 * before this page opened. Undefined when Row-Bot doesn't know its size.
 */
export function useSettingsDownload(
  field: string,
  /** This page's own command is on its way: read until it has answered. */
  sending: boolean,
  io: {
    downloads?: (
      signal?: AbortSignal,
    ) => Promise<SettingsDownloadsView | undefined>;
    refreshSnapshot?: () => Promise<SettingsSnapshot>;
    onSnapshot: (snapshot: SettingsSnapshot) => void;
  },
): Download | undefined {
  const [download, setDownload] = useState<Download>();
  const downloads = /\.(install|download|repair)$/.test(field)
    ? io.downloads
    : undefined;
  const { refreshSnapshot, onSnapshot } = io;
  // A download another page started has ended: what Settings shows is out of date.
  const [ended, setEnded] = useState(0);
  useEffect(() => {
    if (!downloads) return;
    const abort = new AbortController();
    let timer = 0;
    let running = false;
    const read = async () => {
      try {
        const view = await downloads(abort.signal);
        if (abort.signal.aborted) return;
        const mine = view?.downloads.find((item) => item.field === field);
        setDownload(mine);
        if (running && !mine?.running && !sending)
          setEnded((count) => count + 1);
        running = Boolean(mine?.running);
      } catch {
        // Asked again in a second while a download runs; its size is only a help before that.
      }
      if (!abort.signal.aborted && (running || sending))
        timer = window.setTimeout(() => void read(), DOWNLOADING_MS);
    };
    void read();
    return () => {
      abort.abort();
      window.clearTimeout(timer);
    };
  }, [downloads, field, sending]);
  useEffect(() => {
    if (!ended || !refreshSnapshot) return;
    refreshSnapshot().then(onSnapshot, () => undefined);
    // Once for each download that ended, not for each new snapshot's callbacks.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ended]);
  return download;
}

export function DownloadProgress({
  download,
  label,
}: {
  download: Download;
  label: string;
}) {
  const percent = Math.floor(
    (download.done_bytes / download.total_bytes) * 100,
  );
  const finishing = percent >= 100;
  // Nothing received, or Row-Bot isn't told how far it is (its own browser): a bar at 0% would look stuck.
  const unknown = download.done_bytes === 0;
  return (
    <span className="settings-download-progress">
      <progress
        aria-label={label}
        max={100}
        value={finishing || unknown ? undefined : percent}
      />
      <small role="status">
        {finishing
          ? 'Finishing…'
          : unknown
            ? `Downloading ${downloadSize(download)}…`
            : `${percent}% of ${downloadSize(download)}`}
      </small>
    </span>
  );
}
