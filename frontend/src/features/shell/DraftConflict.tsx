import { useEffect, useState } from 'react';
import type { DraftView } from '../../api/types';
import { clientError } from '../../api/errors';
import { useRuntime } from '../../runtime';
import { useOverlay } from '../../ui/overlays';
import { Button, Skeleton } from '../../ui/primitives';

const files = (count: number) =>
  count > 0 && (
    <p className="muted">{count === 1 ? '1 file' : `${count} files`}</p>
  );

export default function DraftConflict({ id }: { id: string }) {
  const { controller } = useRuntime();
  const overlay = useOverlay();
  const [saved, setSaved] = useState<DraftView | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const abort = new AbortController();
    void controller
      .savedDraft(id, abort.signal)
      .then(setSaved)
      .catch((cause) => {
        if (!abort.signal.aborted) setError(clientError(cause).message);
      });
    return () => abort.abort();
  }, [controller, id]);
  async function choose(local: boolean) {
    if (!saved || busy) return;
    setBusy(true);
    try {
      await controller.resolveDraft(id, saved.revision, local);
      overlay.close();
    } catch (cause) {
      setError(clientError(cause).message);
      setBusy(false);
    }
  }
  return (
    <div className="stack draft-conflict" aria-busy={busy}>
      {saved ? (
        <>
          <div className="draft-comparison-grid">
            <section aria-labelledby="saved-draft-heading">
              <h3 id="saved-draft-heading">Written somewhere else</h3>
              <pre className="draft-comparison">
                {saved.text || '(No text)'}
              </pre>
              {files(saved.attachments.length)}
            </section>
            <section aria-labelledby="local-draft-heading">
              <h3 id="local-draft-heading">Written here</h3>
              <pre className="draft-comparison">
                {controller.getDraft(id).text || '(No text)'}
              </pre>
              {files(controller.getDraft(id).attachments.length)}
            </section>
          </div>
          <div
            className="button-row draft-conflict-actions"
            role="group"
            aria-label="Choose which text to keep"
          >
            <Button disabled={busy} onClick={() => void choose(false)}>
              Keep the other text
            </Button>
            <Button disabled={busy} onClick={() => void choose(true)}>
              Keep what I wrote here
            </Button>
          </div>
        </>
      ) : (
        <Skeleton label="Loading the other text" />
      )}
      {error && <p role="alert">{error}</p>}
    </div>
  );
}
