import { useContext, useState } from 'react';
import { Trash2, Undo2 } from 'lucide-react';
import type { ProviderSettingsSnapshot } from '../../api/types';
import { clientError } from '../../api/errors';
import { RuntimeContext } from '../../runtime';
import { Button } from '../../ui/primitives';
import { dateFormat, parseTimestamp } from '../../ui/format';

export type KeptKey = NonNullable<
  ProviderSettingsSnapshot['kept_keys']
>[number];

/**
 * The person's own keys that an import replaced, each kept as a backup in
 * Row-Bot's key store: put one back, or delete its backup for good.
 */
export default function KeptKeys({
  keys,
  named = false,
  onChanged,
}: {
  keys: KeptKey[] | undefined;
  /** Keys of several kinds are listed: each says its name. */
  named?: boolean;
  onChanged: (keys: KeptKey[], restored: boolean) => void;
}) {
  const change = useContext(RuntimeContext)?.controller.changeKeptKey;
  const [deleting, setDeleting] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  if (!keys?.length || !change) return null;
  async function act(key: KeptKey, operation: 'restore' | 'delete') {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      const result = await change!(key.kept_as, operation);
      setDeleting(null);
      onChanged(result?.kept_keys ?? [], operation === 'restore');
    } catch (cause) {
      setError(clientError(cause).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="stack" aria-label="Your older keys">
      {error && <p role="alert">{error}</p>}
      {keys.map((key) => {
        const at = parseTimestamp(key.kept_at);
        const when = at
          ? ` on ${dateFormat({ dateStyle: 'medium' }).format(at)}`
          : '';
        return (
          <div key={key.kept_as} className="migration-replaced-key">
            <p className="settings-help">
              {named && (
                <>
                  <strong>{key.name}</strong>:{' '}
                </>
              )}
              {deleting === key.kept_as
                ? "Delete this backup? You can't undo it. The key you use now stays."
                : key.in_use
                  ? 'Your old key is in use again. Its backup is still kept.'
                  : `An import replaced your key${when}. Your old one is kept as a backup.`}
            </p>
            <div className="actions">
              {deleting === key.kept_as ? (
                <>
                  <Button
                    disabled={busy}
                    onClick={() => void act(key, 'delete')}
                  >
                    <Trash2 size={15} aria-hidden /> Delete backup
                  </Button>
                  <Button variant="ghost" onClick={() => setDeleting(null)}>
                    Keep
                  </Button>
                </>
              ) : (
                <>
                  {!key.in_use && (
                    <Button
                      disabled={busy}
                      onClick={() => void act(key, 'restore')}
                    >
                      <Undo2 size={15} aria-hidden /> Restore my old key
                    </Button>
                  )}
                  <Button
                    variant="ghost"
                    disabled={busy}
                    onClick={() => setDeleting(key.kept_as)}
                  >
                    <Trash2 size={15} aria-hidden /> Delete backup…
                  </Button>
                </>
              )}
            </div>
          </div>
        );
      })}
    </section>
  );
}
