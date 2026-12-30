import { useEffect, useEffectEvent, useId, useState } from 'react';
import { useLocation } from 'react-router-dom';
import { ChevronRight, FlaskConical, Plus } from 'lucide-react';
import { clientError } from '../../api/errors';
import type { RowBotSandboxPage } from '../../api/types';
import { useRuntime } from '../../runtime';
import { ModalTask } from '../../ui/overlays';
import {
  Button,
  IconButton,
  Input,
  Skeleton,
  Toggle,
} from '../../ui/primitives';
import { SettingsGroup, SettingsItem, StatusLine } from './anatomy';
import { SandboxRow } from './SandboxRow';
import { LOCAL_MODELS_NOTE } from './TryInSandbox';

const ABOUT =
  'A second Row-Bot that starts empty, with its own chats and settings. Try a workflow, skill, plugin, MCP server or agent there before it touches real accounts, or reproduce a problem. It can’t see your own Row-Bot or its files, uses only the sign-ins you choose, and stops when Row-Bot quits.';

/**
 * Settings › Data › Sandboxes (audit #9): one row, "Sandboxes · N", that opens
 * them in their own panel, so the creation form no longer sits between Backup
 * and the danger zone. A link to `#sandboxes` (New chat ▾, Storage, Monitor,
 * search) opens the panel.
 */
export function SandboxSettings() {
  const { controller } = useRuntime();
  const location = useLocation();
  const [page, setPage] = useState<RowBotSandboxPage | null>(null);
  const [open, setOpen] = useState(false);
  useEffect(() => {
    const abort = new AbortController();
    controller.rowBotSandboxes(abort.signal).then(
      (next) => {
        if (next && !abort.signal.aborted) setPage(next);
      },
      () => undefined,
    );
    return () => abort.abort();
  }, [controller]);
  useEffect(() => {
    if (location.hash === '#sandboxes') setOpen(true);
  }, [location.key, location.hash]);

  if (!page?.available) return null;
  const count = page.items.length;
  const running = page.items.filter((item) => item.status === 'running').length;
  return (
    <SettingsGroup title="Try things safely" anchor="sandboxes">
      <SettingsItem
        icon={<FlaskConical size={18} aria-hidden />}
        tone="neutral"
        label={count ? `Sandboxes · ${count}` : 'Sandboxes'}
        help="A second Row-Bot that starts empty, for trying something before it touches real accounts."
        layout="inline"
        status={
          running ? (
            <StatusLine tone="success">{running} running</StatusLine>
          ) : count ? undefined : (
            <StatusLine tone="neutral">None yet</StatusLine>
          )
        }
        trailing={
          <IconButton
            size="sm"
            label="Open Sandboxes"
            onClick={() => setOpen(true)}
          >
            <ChevronRight size={16} aria-hidden />
          </IconButton>
        }
      />
      <ModalTask
        open={open}
        onOpenChange={setOpen}
        title="Sandboxes"
        description={ABOUT}
        className="sandbox-panel"
      >
        <SandboxPanel onPage={setPage} />
      </ModalTask>
    </SettingsGroup>
  );
}

/**
 * Sandboxes (5.3.1 B4), in their panel: a second Row-Bot on its own data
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
 * Claude app with its own sign-in). GitHub's says that it reaches a real
 * account; it can also be lent later, from the sandbox's More menu.
 */
const SIGN_IN_HOW = {
  copied: 'Key copied in',
  lent: 'Lent while it runs, never copied',
  own_app: 'Your Claude app’s own sign-in, never copied',
} as const;

/**
 * The name a new unnamed sandbox gets, as Row-Bot names it: *base*, else
 * "*base* 2", "*base* 3"…, whichever no sandbox has yet.
 */
export function unusedName(base: string, taken: readonly string[]): string {
  const names = new Set(taken.map((name) => name.toLocaleLowerCase()));
  let name = base;
  for (let number = 2; names.has(name.toLocaleLowerCase()); number += 1)
    name = `${base} ${number}`;
  return name;
}

function signInNote(signIns: { how?: keyof typeof SIGN_IN_HOW }[]) {
  return signIns.some((item) => (item.how ?? 'copied') === 'copied')
    ? 'Copied keys are removed when the sandbox is deleted. Others sign in inside it.'
    : 'Others sign in inside it.';
}

export function SandboxPanel({
  onPage,
}: {
  /** Each new read, so the row's count follows what happens here. */
  onPage?: (page: RowBotSandboxPage) => void;
}) {
  const { controller } = useRuntime();
  const [page, setPage] = useState<RowBotSandboxPage | null>(null);
  const signInsId = useId();
  const tell = useEffectEvent((next: RowBotSandboxPage) => onPage?.(next));
  useEffect(() => {
    if (page) tell(page);
  }, [page]);
  const [name, setName] = useState('');
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [stayed, setStayed] = useState('');
  // Sign-ins the person switched on for the next one: none at first, so
  // nothing is lent or copied unless they choose it.
  const [lent, setLent] = useState<ReadonlySet<string>>(new Set());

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
  // Card rows like every other page's (audit #8), inside the panel the Data
  // row opens: the sandboxes, then a new one's name and the sign-ins it may
  // use, then New sandbox at its foot. The panel's title and text name them.
  return (
    <SettingsGroup className="sandbox-settings">
      {stayed && (
        <p role="alert" className="settings-divided settings-error">
          {stayed}
        </p>
      )}
      {page.items.length > 0 && (
        <ul className="sandbox-list settings-divided" aria-label="Sandboxes">
          {page.items.map((sandbox) => (
            <SandboxRow
              key={sandbox.sandbox_id}
              sandbox={sandbox}
              onChanged={reread}
              onStayed={setStayed}
            />
          ))}
        </ul>
      )}
      <div className="sandbox-new" role="group" aria-label="New sandbox">
        <SettingsItem
          label="Name"
          control={
            // The panel opens on the Name field, not on its close button (it
            // mounts once the panel has loaded, so it takes focus then).
            <Input
              aria-label="Name"
              placeholder={unusedName(
                'Sandbox',
                page.items.map((item) => item.name),
              )}
              data-initial-focus
              autoFocus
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
                layout="inline"
                label={item.name}
                help={
                  item.provider_id === 'github'
                    ? 'Lent while it runs, never copied. What it does on GitHub is real.'
                    : SIGN_IN_HOW[item.how ?? 'copied']
                }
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
