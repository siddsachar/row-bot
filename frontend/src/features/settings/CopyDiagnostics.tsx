import { useState } from 'react';
import { clientError } from '../../api/errors';
import type { DiagnosticsCopy as DiagnosticsText } from '../../api/types';
import type { ClientPlatform } from '../../platform';
import { writeClipboardText } from '../../platform/clipboard';
import { useRuntime } from '../../runtime';
import { ModalTask, useNotify } from '../../ui/overlays';
import { Button } from '../../ui/primitives';
import { SettingsItem } from './anatomy';

/**
 * Copy diagnostics (P2-10), in Settings › System › Logs: the person sees the
 * exact text first, and Row-Bot only ever puts it on their clipboard.
 */
export function CopyDiagnostics({
  load,
  writeClipboard,
}: {
  load: () => Promise<DiagnosticsText | undefined>;
  writeClipboard?: ClientPlatform['writeClipboard'];
}) {
  const notify = useNotify();
  const [text, setText] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function show() {
    setBusy(true);
    setError('');
    try {
      const found = await load();
      if (found) setText(found.text);
    } catch (cause) {
      setError(clientError(cause).message);
    } finally {
      setBusy(false);
    }
  }

  async function copy() {
    if (text === null) return;
    if (await writeClipboardText(text, writeClipboard)) {
      setText(null);
      notify('Diagnostics copied. Paste them where you choose.');
    } else setError("Couldn't copy: the clipboard isn't available.");
  }

  return (
    <>
      <SettingsItem
        label="Diagnostics for a bug report"
        bind={false}
        help="Your version, system and recent warnings, with keys, your home folder and email addresses taken out. You see it all before it’s copied."
        status={error && text === null ? error : undefined}
        control={
          <Button
            variant="secondary"
            disabled={busy}
            onClick={() => void show()}
          >
            {busy ? 'Gathering…' : 'Copy diagnostics'}
          </Button>
        }
      />
      <ModalTask
        open={text !== null}
        onOpenChange={(open) => {
          if (!open) {
            setText(null);
            setError('');
          }
        }}
        title="Copy diagnostics"
        description="This is exactly what will be copied. Row-Bot never sends it anywhere: you paste it where you choose."
      >
        <pre
          className="diagnostics-preview"
          tabIndex={0}
          aria-label="Diagnostics"
        >
          {text}
        </pre>
        {error && text !== null && <p role="alert">{error}</p>}
        <div className="button-row">
          <Button onClick={() => setText(null)}>Cancel</Button>
          <Button variant="primary" onClick={() => void copy()}>
            Copy
          </Button>
        </div>
      </ModalTask>
    </>
  );
}

export default function ConnectedCopyDiagnostics({
  writeClipboard,
}: {
  writeClipboard?: ClientPlatform['writeClipboard'];
}) {
  const { controller } = useRuntime();
  return (
    <CopyDiagnostics
      load={() => controller.diagnosticsCopy()}
      writeClipboard={writeClipboard}
    />
  );
}
