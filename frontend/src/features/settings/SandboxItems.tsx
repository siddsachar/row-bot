import { useEffect, useState } from 'react';
import { clientError } from '../../api/errors';
import type {
  RowBotSandboxItem,
  RowBotSandboxItems,
  RowBotSandboxKeepView,
  RowBotSandboxView,
} from '../../api/types';
import { useRuntime } from '../../runtime';
import { ModalTask } from '../../ui/overlays';
import { Button, Skeleton } from '../../ui/primitives';
import { PHONE_LAYOUT, useMedia } from '../../ui/use-media';
import SandboxKeepCard from '../shell/SandboxKeepCard';

const KINDS: [RowBotSandboxItem['kind'], string][] = [
  ['workflow', 'Workflows'],
  ['skill', 'Skills'],
  ['agent', 'Agents'],
  ['mcp', 'App connections'],
];
// The most Bring in copies at once (the server's limit too).
const MOST = 20;

function grouped(items: RowBotSandboxItem[]) {
  return KINDS.map(([kind, label]) => ({
    kind,
    label,
    items: items.filter((item) => item.kind === kind),
  })).filter((group) => group.items.length > 0);
}

/**
 * Moving the person's own items between their Row-Bot and a running sandbox
 * (X2). Bring in copies ticked workflows, skills, agents and app connections
 * in (never keys, chats or memory) and says, a line each, what came. Use in my
 * Row-Bot lists the sandbox's own; picking one shows its card, every change,
 * and Use it writes exactly what the card showed.
 */
export function SandboxItems({
  sandbox,
  mode,
  onClose,
}: {
  sandbox: RowBotSandboxView;
  mode: 'bring' | 'use' | '';
  onClose: () => void;
}) {
  const { controller } = useRuntime();
  const phone = useMedia(PHONE_LAYOUT);
  const id = sandbox.sandbox_id;
  const [items, setItems] = useState<RowBotSandboxItems | null>(null);
  const [ticked, setTicked] = useState<ReadonlySet<string>>(new Set());
  const [lines, setLines] = useState<string[]>([]);
  // The item whose whole change was opened on its card.
  const [opened, setOpened] = useState<unknown>(null);
  const [keep, setKeep] = useState<{
    ref: string;
    view: RowBotSandboxKeepView;
  } | null>(null);
  const [said, setSaid] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!mode) return;
    setItems(null);
    setTicked(new Set());
    setLines([]);
    setKeep(null);
    setSaid('');
    setError('');
    const abort = new AbortController();
    controller.rowBotSandboxItems(id, abort.signal).then(
      (found) => found && setItems(found),
      (cause) => {
        if (!abort.signal.aborted) setError(clientError(cause).message);
      },
    );
    return () => abort.abort();
  }, [controller, id, mode]);

  async function attempt(work: () => Promise<void>) {
    setBusy(true);
    setError('');
    try {
      await work();
    } catch (cause) {
      setError(clientError(cause).message);
    } finally {
      setBusy(false);
    }
  }

  const bring = () =>
    attempt(async () => {
      const brought = await controller.bringIntoRowBotSandbox(id, [...ticked]);
      setLines(brought?.lines ?? []);
      setTicked(new Set());
    });

  const look = (ref: string) =>
    attempt(async () => {
      setSaid('');
      const view = await controller.keepFromRowBotSandbox(id, ref);
      if (view?.keep) setKeep({ ref, view });
      else setSaid(view?.said ?? '');
    });

  const decide = (decision: 'approve' | 'reject') => {
    if (!keep) return;
    if (decision === 'reject') {
      setKeep(null);
      return;
    }
    void attempt(async () => {
      const view = await controller.keepFromRowBotSandbox(
        id,
        keep.ref,
        keep.view.binding,
      );
      setKeep(null);
      setSaid(view?.said ?? '');
    });
  };

  const toggle = (ref: string, on: boolean) => {
    const next = new Set(ticked);
    if (on) next.add(ref);
    else next.delete(ref);
    setTicked(next);
  };

  const shown = items ? (mode === 'bring' ? items.here : items.there) : [];
  const groups = grouped(shown);
  const full = ticked.size >= MOST;

  return (
    <ModalTask
      open={Boolean(mode)}
      onOpenChange={(open) => !open && onClose()}
      title={
        mode === 'bring'
          ? `Bring items into ${sandbox.name}`
          : `Use an item from ${sandbox.name}`
      }
      description={
        mode === 'bring'
          ? 'Copies of your workflows, skills, agents and app connections. Never keys, chats or memory.'
          : 'Pick one to see what would change in your Row-Bot before anything is kept.'
      }
    >
      <div className="sandbox-items">
        {!items && !error && <Skeleton label="Reading the items" />}
        {items && keep?.view.keep ? (
          <SandboxKeepCard
            keep={keep.view.keep}
            settled={busy}
            phone={phone}
            keyboard={false}
            shortcut={false}
            opened={opened === keep}
            onOpen={() => setOpened(keep)}
            resolution=""
            error=""
            onDecide={decide}
          />
        ) : (
          items &&
          (groups.length === 0 ? (
            <p className="sandbox-items-empty">
              {mode === 'bring'
                ? 'Nothing of your own to bring in yet. Workflows, skills, agents and app connections you add show here.'
                : `${sandbox.name} has no workflows, skills or agents of its own yet.`}
            </p>
          ) : (
            groups.map((group) => (
              <fieldset key={group.kind} className="sandbox-items-group">
                <legend>{group.label}</legend>
                {group.items.map((item) =>
                  mode === 'bring' ? (
                    <label key={item.ref} className="sandbox-item">
                      <input
                        type="checkbox"
                        checked={ticked.has(item.ref)}
                        disabled={busy || (full && !ticked.has(item.ref))}
                        onChange={(event) =>
                          toggle(item.ref, event.target.checked)
                        }
                      />
                      <span>{item.name}</span>
                    </label>
                  ) : (
                    <Button
                      key={item.ref}
                      variant="ghost"
                      className="sandbox-item"
                      disabled={busy}
                      onClick={() => void look(item.ref)}
                    >
                      {item.name}
                    </Button>
                  ),
                )}
              </fieldset>
            ))
          ))
        )}
        {lines.length > 0 && (
          <ul className="sandbox-items-said" role="status">
            {lines.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
        )}
        {said && (
          <p className="sandbox-items-said" role="status">
            {said}
          </p>
        )}
        {error && <p role="alert">{error}</p>}
        {mode === 'bring' && items && groups.length > 0 && (
          <div className="app-dialog-actions">
            {full && (
              <small className="sandbox-items-most">{MOST} at a time</small>
            )}
            <Button
              variant="primary"
              disabled={busy || ticked.size === 0}
              onClick={() => void bring()}
            >
              {ticked.size > 1 ? `Bring in ${ticked.size}` : 'Bring in'}
            </Button>
          </div>
        )}
      </div>
    </ModalTask>
  );
}
