import { useEffect, useId, useState } from 'react';
import { Plus } from 'lucide-react';
import { clientError } from '../../api/errors';
import type { RowBotSandboxPage } from '../../api/types';
import { useRuntime } from '../../runtime';
import { Button, Input, Skeleton, Toggle } from '../../ui/primitives';
import { SettingsGroup, SettingsItem } from './anatomy';
import { SandboxRow } from './SandboxRow';
import { LOCAL_MODELS_NOTE } from './TryInSandbox';

/**
 * Sandboxes (5.3.1 B4) in Settings › Data: a second Row-Bot on its own data
 * folder, port and workspace, starting empty, for trying the person's own
 * workflow, skill, plugin, MCP server or agent safely, or reproducing a
 * problem. A new one may use only the sign-ins the person switches on, none at
 * first (SB4: copied to its
 * own keychain entry, kept by Reset, removed on Delete). Open signs the
 * person's browser in with a one-time link; Reset brings it back to its saved
 * starting point, else to empty.
 */
/**
 * The sign-ins section's line (SB4): copied keys go on Delete; each switch
 * says how its sign-in reaches the sandbox (a key is copied in, a ChatGPT or
 * Grok sign-in is lent while it runs, the Claude plan is the person's own
 * Claude app with its own sign-in).
 */
const SIGN_IN_HOW = {
  copied: 'Key copied in',
  lent: 'Lent while it runs, never copied',
  own_app: 'Your Claude app’s own sign-in, never copied',
} as const;

function signInNote(signIns: { how?: keyof typeof SIGN_IN_HOW }[]) {
  return signIns.some((item) => (item.how ?? 'copied') === 'copied')
    ? 'Copied keys are removed when the sandbox is deleted. Others sign in inside it.'
    : 'Others sign in inside it.';
}

export function SandboxSettings() {
  const { controller } = useRuntime();
  const [page, setPage] = useState<RowBotSandboxPage | null>(null);
  const [name, setName] = useState('');
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  // Sign-ins the person switched on for the next one: none at first, so
  // nothing is lent or copied unless they choose it.
  const [lent, setLent] = useState<ReadonlySet<string>>(new Set());
  const signInsId = useId();

  const starting = page?.items.some((item) => item.status === 'starting');
  useEffect(() => {
    const abort = new AbortController();
    let timer = 0;
    const read = () =>
      controller.rowBotSandboxes(abort.signal).then(
        (next) => {
          if (!next) return;
          setPage(next);
          if (next.items.some((item) => item.status === 'starting'))
            timer = window.setTimeout(read, 1500);
        },
        (cause) => {
          if (!abort.signal.aborted) setError(clientError(cause).message);
        },
      );
    void read();
    return () => {
      abort.abort();
      window.clearTimeout(timer);
    };
  }, [controller, starting]);

  async function run(key: string, work: () => Promise<unknown>) {
    setBusy(key);
    setError('');
    try {
      await work();
      const next = await controller.rowBotSandboxes();
      if (next) setPage(next);
    } catch (cause) {
      setError(clientError(cause).message);
    } finally {
      setBusy('');
    }
  }

  async function reread() {
    const next = await controller.rowBotSandboxes();
    if (next) setPage(next);
  }

  if (!page)
    return error ? (
      <p role="alert" className="settings-error">
        {error}
      </p>
    ) : (
      <Skeleton label="Checking sandboxes" />
    );
  if (!page.available) return null;
  // A card like every other page's (audit #8): the sandboxes, then a new
  // one's name and the sign-ins it may use, then New sandbox at its foot.
  return (
    <SettingsGroup
      title="Sandboxes"
      note="A second Row-Bot that starts empty, to try things before they touch real accounts."
      anchor="sandboxes"
      className="sandbox-settings"
    >
      {page.items.length > 0 && (
        <ul className="sandbox-list settings-divided" aria-label="Sandboxes">
          {page.items.map((sandbox) => (
            <SandboxRow
              key={sandbox.sandbox_id}
              sandbox={sandbox}
              onChanged={reread}
            />
          ))}
        </ul>
      )}
      <div className="sandbox-new" role="group" aria-label="New sandbox">
        <SettingsItem
          label="Name"
          help="It has its own chats and settings, can’t see your Row-Bot or its files, and stops when Row-Bot quits."
          control={
            <Input
              aria-label="Name"
              placeholder="Sandbox"
              maxLength={60}
              value={name}
              onChange={(event) => setName(event.target.value)}
            />
          }
        />
        {page.sign_ins.length > 0 && (
          <div role="group" aria-labelledby={signInsId}>
            <SettingsItem
              label={<span id={signInsId}>Sign-ins it may use</span>}
              help={`${signInNote(page.sign_ins)} ${LOCAL_MODELS_NOTE}`}
              bind={false}
            />
            {page.sign_ins.map((item) => (
              <SettingsItem
                key={item.provider_id}
                sub
                layout="inline"
                label={item.name}
                help={SIGN_IN_HOW[item.how ?? 'copied']}
                control={
                  <Toggle
                    label={`Lend ${item.name}`}
                    checked={lent.has(item.provider_id)}
                    onChange={(event) => {
                      const next = new Set(lent);
                      if (event.target.checked) next.add(item.provider_id);
                      else next.delete(item.provider_id);
                      setLent(next);
                    }}
                  />
                }
              />
            ))}
          </div>
        )}
        <div className="settings-divided sandbox-new-foot">
          <Button
            disabled={busy === 'create'}
            onClick={() =>
              void run('create', async () => {
                await controller.createRowBotSandbox({
                  name,
                  sign_ins: page.sign_ins
                    .map((item) => item.provider_id)
                    .filter((id) => lent.has(id)),
                });
                setName('');
                setLent(new Set());
              })
            }
          >
            <Plus size={16} aria-hidden />
            New sandbox
          </Button>
        </div>
      </div>
      {error && (
        <p role="alert" className="settings-divided settings-error">
          {error}
        </p>
      )}
    </SettingsGroup>
  );
}
