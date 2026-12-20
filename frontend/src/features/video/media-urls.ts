/**
 * A player whose file stopped coming part way (Row-Bot started again, so its
 * address is gone): once Row-Bot answers it goes on from where it was, at a
 * new address. False when that isn't why it failed; `gone` when the file can't
 * be read any more, or Row-Bot didn't come back within a minute.
 */
export function resumed(
  player: HTMLMediaElement,
  address: () => Promise<string>,
  gone?: () => void,
): boolean {
  if (player.error?.code !== 2) return false; // MEDIA_ERR_NETWORK
  const [at, paused] = [player.currentTime, player.paused];
  const again = (left: number) => {
    window.setTimeout(() => {
      if (!player.isConnected) return;
      address().then(
        (url) => {
          player.src = url;
          player.currentTime = at;
          if (!paused) void player.play().catch(() => undefined);
        },
        (error: { code?: string }) => {
          if (left > 0 && error?.code !== 'resource_unavailable')
            again(left - 1);
          else gone?.();
        },
      );
    }, 1000);
  };
  again(60);
  return true;
}

/**
 * A video moved in before it was ever played reads only a little at a time,
 * so each move takes many small reads. From the first move on it reads ahead.
 */
export function readAhead(event: { currentTarget: HTMLMediaElement }) {
  event.currentTarget.preload = 'auto';
}

/**
 * Played files, shared and kept a little after their last use: a panel that
 * moves between the side and full screen mounts again, and a detached video
 * still loading a revoked address would fail.
 */
const cache = new Map<
  string,
  { url: Promise<string>; users: number; timer: number }
>();

export function acquire(
  ref: string,
  /** The file itself, or its address for a player. */
  load: (signal: AbortSignal) => Promise<Blob | string | undefined>,
): Promise<string> {
  let entry = cache.get(ref);
  if (!entry) {
    const abort = new AbortController();
    entry = {
      url: load(abort.signal).then(
        (made) =>
          made instanceof Blob ? URL.createObjectURL(made) : (made ?? ''),
        () => '',
      ),
      users: 0,
      timer: 0,
    };
    cache.set(ref, entry);
  }
  window.clearTimeout(entry.timer);
  entry.users += 1;
  return entry.url;
}

export function release(ref: string) {
  const entry = cache.get(ref);
  if (!entry) return;
  entry.users -= 1;
  if (entry.users > 0) return;
  entry.timer = window.setTimeout(() => {
    cache.delete(ref);
    void entry.url.then(
      (url) => url.startsWith('blob:') && URL.revokeObjectURL(url),
    );
  }, 5000);
}
