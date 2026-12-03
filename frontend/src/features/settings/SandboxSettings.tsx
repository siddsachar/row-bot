import { useEffect, useState } from 'react';
import {
  ExternalLink,
  FlaskConical,
  Play,
  Plus,
  RotateCcw,
  Square,
  Trash2,
} from 'lucide-react';
import { clientError } from '../../api/errors';
import type { RowBotSandboxPage, RowBotSandboxView } from '../../api/types';

type SandboxPack = RowBotSandboxView['pack'];
import { useRuntime } from '../../runtime';
import {
  Button,
  Field,
  IconButton,
  Select,
  Skeleton,
  StatusDot,
  Toggle,
} from '../../ui/primitives';

const STATUS: Record<
  RowBotSandboxView['status'],
  { label: string; tone: 'neutral' | 'info' | 'success' | 'danger' }
> = {
  stopped: { label: 'Stopped', tone: 'neutral' },
  starting: { label: 'Starting', tone: 'info' },
  running: { label: 'Running', tone: 'success' },
  failed: { label: 'Didn’t start', tone: 'danger' },
};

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
  const { controller, platform } = useRuntime();
  const [page, setPage] = useState<RowBotSandboxPage | null>(null);
  const [name, setName] = useState('');
  const [pack, setPack] = useState<SandboxPack>('shop');
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [confirming, setConfirming] = useState('');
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
      setConfirming('');
    }
  }

  async function open(sandbox: RowBotSandboxView) {
    await run(`open:${sandbox.sandbox_id}`, async () => {
      const link = await controller.rowBotSandboxLink(sandbox.sandbox_id);
      if (link) await platform.openExternal(link.url);
    });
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
          {page.items.map((sandbox) => {
            const status = STATUS[sandbox.status];
            const working = busy.endsWith(sandbox.sandbox_id);
            return (
              <li key={sandbox.sandbox_id} className="sandbox-row">
                <span className="sandbox-name">
                  <strong>{sandbox.name}</strong>
                  {sandbox.pack_name !== sandbox.name && (
                    <small>{sandbox.pack_name}</small>
                  )}
                  {sandbox.sign_ins.length > 0 && (
                    <small>
                      Uses your sign-in{sandbox.sign_ins.length > 1 ? 's' : ''}:{' '}
                      {sandbox.sign_ins.join(', ')}
                    </small>
                  )}
                </span>
                <StatusDot
                  tone={status.tone}
                  pulse={sandbox.status === 'starting'}
                  label={status.label}
                  showLabel
                />
                <span className="sandbox-actions">
                  {sandbox.status === 'running' ? (
                    <>
                      <IconButton
                        size="sm"
                        label={`Open ${sandbox.name}`}
                        disabled={working}
                        onClick={() => void open(sandbox)}
                      >
                        <ExternalLink size={16} aria-hidden />
                      </IconButton>
                      <IconButton
                        size="sm"
                        label={`Stop ${sandbox.name}`}
                        disabled={working}
                        onClick={() =>
                          void run(`stop:${sandbox.sandbox_id}`, () =>
                            controller.actOnRowBotSandbox(
                              sandbox.sandbox_id,
                              'stop',
                            ),
                          )
                        }
                      >
                        <Square size={16} aria-hidden />
                      </IconButton>
                    </>
                  ) : (
                    <IconButton
                      size="sm"
                      label={`Start ${sandbox.name}`}
                      disabled={working || sandbox.status === 'starting'}
                      onClick={() =>
                        void run(`start:${sandbox.sandbox_id}`, () =>
                          controller.actOnRowBotSandbox(
                            sandbox.sandbox_id,
                            'start',
                          ),
                        )
                      }
                    >
                      <Play size={16} aria-hidden />
                    </IconButton>
                  )}
                  {confirming === `reset:${sandbox.sandbox_id}` ||
                  confirming === `delete:${sandbox.sandbox_id}` ? (
                    <span
                      className="sandbox-confirm"
                      role="group"
                      aria-label="Confirm"
                    >
                      <span>
                        {confirming.startsWith('reset')
                          ? 'Back to its pack? Its chats and changes go.'
                          : 'Delete this sandbox and everything in it?'}
                      </span>
                      <Button
                        variant={
                          confirming.startsWith('reset')
                            ? 'secondary'
                            : 'danger'
                        }
                        disabled={working}
                        onClick={() =>
                          void run(confirming, () =>
                            confirming.startsWith('reset')
                              ? controller.actOnRowBotSandbox(
                                  sandbox.sandbox_id,
                                  'reset',
                                )
                              : controller.deleteRowBotSandbox(
                                  sandbox.sandbox_id,
                                ),
                          )
                        }
                      >
                        {confirming.startsWith('reset') ? 'Reset' : 'Delete'}
                      </Button>
                      <Button variant="ghost" onClick={() => setConfirming('')}>
                        Cancel
                      </Button>
                    </span>
                  ) : (
                    <>
                      <IconButton
                        size="sm"
                        label={`Reset ${sandbox.name}`}
                        disabled={working}
                        onClick={() =>
                          setConfirming(`reset:${sandbox.sandbox_id}`)
                        }
                      >
                        <RotateCcw size={16} aria-hidden />
                      </IconButton>
                      <IconButton
                        size="sm"
                        label={`Delete ${sandbox.name}`}
                        disabled={working}
                        onClick={() =>
                          setConfirming(`delete:${sandbox.sandbox_id}`)
                        }
                      >
                        <Trash2 size={16} aria-hidden />
                      </IconButton>
                    </>
                  )}
                </span>
                {sandbox.problem && (
                  <small className="sandbox-problem">{sandbox.problem}</small>
                )}
                {!sandbox.problem &&
                  sandbox.needs_model &&
                  sandbox.status === 'running' && (
                    <small className="sandbox-hint">
                      No model yet: open it and sign in to a provider there, so
                      its chats can answer.
                    </small>
                  )}
              </li>
            );
          })}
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
