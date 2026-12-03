import { useEffect, useState } from 'react';
import { FlaskConical, Plus } from 'lucide-react';
import { clientError } from '../../api/errors';
import type { RowBotSandboxPage, RowBotSandboxView } from '../../api/types';
import { useRuntime } from '../../runtime';
import { Button, Field, Select, Skeleton, Toggle } from '../../ui/primitives';
import { SandboxRow } from './SandboxRow';

type SandboxPack = RowBotSandboxView['pack'];

/**
 * Sandboxes (5.3.1 B4) in Settings › Data: a second Row-Bot on its own data
 * folder, port and workspace, empty or with a made-up data pack, for trying a
 * workflow or skill before it touches real accounts, filming demos, or showing
 * Row-Bot without your data. A new one may use the sign-ins the person ticks
 * (SB4: copied to its own keychain entry, kept by Reset, removed on Delete).
 * Open signs the person's browser in with a one-time link; Reset brings it
 * back to its pack.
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
  const [pack, setPack] = useState<SandboxPack>('shop');
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  // Sign-ins the person unticked for the next one: every one is ticked at first.
  const [withheld, setWithheld] = useState<ReadonlySet<string>>(new Set());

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
  return (
    <section
      className="settings-snapshot-section stack sandbox-settings"
      aria-labelledby="settings-snapshot-sandboxes"
      data-setting-anchor="sandboxes"
    >
      <header className="settings-snapshot-heading">
        <FlaskConical size={18} aria-hidden />
        <div>
          <h3 id="settings-snapshot-sandboxes">Sandboxes</h3>
          <p>
            A second Row-Bot on made-up data, with its own chats and settings:
            try a workflow before it touches real accounts, film a demo, or show
            Row-Bot to someone. It can’t see your own Row-Bot or its files, uses
            only the sign-ins you choose, and stops when Row-Bot quits.
          </p>
        </div>
      </header>
      {page.items.length > 0 && (
        <ul className="sandbox-list" aria-label="Sandboxes">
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
        <Field label="Name" layout="row">
          <input
            className="input"
            aria-label="Name"
            placeholder={
              page.packs.find((item) => item.pack === pack)?.name ?? ''
            }
            maxLength={60}
            value={name}
            onChange={(event) => setName(event.target.value)}
          />
        </Field>
        <Field
          label="Starts with"
          layout="row"
          hint={
            page.packs.find((item) => item.pack === pack)?.about || undefined
          }
        >
          <Select
            aria-label="Starts with"
            value={pack}
            onChange={(event) => setPack(event.target.value as SandboxPack)}
          >
            {page.packs.map((item) => (
              <option key={item.pack} value={item.pack}>
                {item.name}
              </option>
            ))}
          </Select>
        </Field>
        {page.sign_ins.length > 0 && (
          <fieldset className="sandbox-sign-ins">
            <legend>Sign-ins it may use</legend>
            <p>{signInNote(page.sign_ins)}</p>
            {page.sign_ins.map((item) => (
              <label key={item.provider_id} className="sandbox-sign-in">
                <span>
                  {item.name}
                  <small>{SIGN_IN_HOW[item.how ?? 'copied']}</small>
                </span>
                <Toggle
                  label={`Lend ${item.name}`}
                  checked={!withheld.has(item.provider_id)}
                  onChange={(event) => {
                    const next = new Set(withheld);
                    if (event.target.checked) next.delete(item.provider_id);
                    else next.add(item.provider_id);
                    setWithheld(next);
                  }}
                />
              </label>
            ))}
          </fieldset>
        )}
        <Button
          disabled={busy === 'create'}
          onClick={() =>
            void run('create', async () => {
              await controller.createRowBotSandbox({
                name,
                pack,
                sign_ins: page.sign_ins
                  .map((item) => item.provider_id)
                  .filter((id) => !withheld.has(id)),
              });
              setName('');
            })
          }
        >
          <Plus size={16} aria-hidden />
          New sandbox
        </Button>
      </div>
      {error && (
        <p role="alert" className="settings-error">
          {error}
        </p>
      )}
    </section>
  );
}
