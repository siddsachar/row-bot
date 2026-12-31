import { useEffect, useRef, useState, type ReactNode } from 'react';
import {
  ClipboardList,
  ExternalLink,
  Flag,
  GitBranch,
  Hand,
  Import,
  MoreHorizontal,
  PackagePlus,
  Play,
  RotateCcw,
  Square,
  Trash2,
  TriangleAlert,
} from 'lucide-react';
import { clientError } from '../../api/errors';
import type { RowBotSandboxView } from '../../api/types';
import { copyText } from '../../platform/clipboard';
import { useRuntime } from '../../runtime';
import { AppLink } from '../../ui/app-link';
import { useNotify } from '../../ui/overlays';
import { Button, Hint, IconButton, Menu, StatusDot } from '../../ui/primitives';
import { SandboxItems } from './SandboxItems';

const STATUS: Record<
  RowBotSandboxView['status'],
  { label: string; tone: 'neutral' | 'info' | 'success' | 'danger' }
> = {
  stopped: { label: 'Stopped', tone: 'neutral' },
  starting: { label: 'Starting', tone: 'info' },
  running: { label: 'Running', tone: 'success' },
  failed: { label: 'Didn’t start', tone: 'danger' },
};

/** When its starting point was saved, in a few words: "4 Dec, 14:02". */
function savedWhen(seconds: number): string {
  return new Date(seconds * 1000).toLocaleString(undefined, {
    day: 'numeric',
    month: 'short',
    hour: 'numeric',
    minute: '2-digit',
  });
}

function deleteWhen(seconds: number): string {
  return `on ${new Date(seconds * 1000).toLocaleDateString(undefined, {
    day: 'numeric',
    month: 'short',
  })}`;
}

/** How often a running sandbox with no model is looked at again. */
const MODEL_CHECK_MS = 10_000;

const CONFIRM = {
  reset: 'Reset it? Its chats and changes go.',
  save: 'Replace its starting point with how it is now?',
  delete: 'Delete this sandbox and everything in it?',
  restart:
    'Saving restarts the sandbox, and a chat in it is still working. Save anyway?',
} as const;

/**
 * One sandbox (5.3.1 B4), as Settings › Data lists it and as its card in a
 * chat shows it (§5): its name, the sign-ins it uses, running or stopped,
 * and icon actions. Open signs the person's browser in with a one-time link;
 * Save keeps it as it is as its starting point (X3), Reset goes back there
 * (else to how it began, or there when the person picks that), and Reset, Delete
 * and replacing a starting point ask first. Saving a running sandbox restarts it, so
 * while one of its chats works the person is asked first. Its More menu brings
 * items in, uses one of its own here (X2), lends it the person's GitHub sign-in
 * or takes that back, and copies its logs and settings without a key (X8), the
 * notice saying what. After each
 * action ``onChanged`` reads the sandboxes again.
 */
export function SandboxRow({
  sandbox,
  onChanged,
  onStayed,
  as: Tag = 'li',
  className = 'sandbox-row',
  leading,
  label,
}: {
  sandbox: RowBotSandboxView;
  onChanged: () => Promise<unknown>;
  /** What stayed of it after Delete, where a notice would be hidden: under the panel's own dialog. */
  onStayed?: (said: string) => void;
  as?: 'li' | 'div';
  className?: string;
  /** Shown before the name (the chat card's icon). */
  leading?: ReactNode;
  /** The row's accessible name, when it is a group of its own. */
  label?: string;
}) {
  const { controller, platform } = useRuntime();
  const notify = useNotify();
  const [busy, setBusy] = useState(false);
  const [confirming, setConfirming] = useState<
    '' | 'reset' | 'save' | 'delete' | 'restart'
  >('');
  const [error, setError] = useState('');
  const [items, setItems] = useState<'' | 'bring' | 'use'>('');
  // Its model is chosen in the sandbox's own window: looked at again while the
  // row still says it has none.
  const waitsForModel =
    sandbox.needs_model === true && sandbox.status === 'running';
  const reread = useRef(onChanged);
  useEffect(() => {
    reread.current = onChanged;
  });
  useEffect(() => {
    if (!waitsForModel) return;
    const read = () => {
      if (document.visibilityState !== 'hidden')
        void reread.current().catch(() => undefined);
    };
    const timer = window.setInterval(read, MODEL_CHECK_MS);
    window.addEventListener('focus', read);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener('focus', read);
    };
  }, [waitsForModel]);
  const status = STATUS[sandbox.status];
  const id = sandbox.sandbox_id;
  const saved = sandbox.saved_at ?? 0;
  const act =
    (action: 'reset' | 'reset-to-pack' | 'save' | 'save-restart') => () =>
      controller.actOnRowBotSandbox(id, action);

  async function copyDiagnostics() {
    const found = await controller.rowBotSandboxDiagnostics(id);
    if (!found) return;
    if (!(await copyText(found.text)))
      notify("Couldn't copy: the clipboard isn't available.", 'warning');
    else
      notify(
        found.copied.length
          ? `Copied diagnostics for ${sandbox.name}: ${found.copied.join(', ')}. No keys.`
          : `Copied diagnostics for ${sandbox.name}: its state only, as it has no logs or settings yet.`,
      );
  }

  async function run(work: () => Promise<unknown>) {
    setBusy(true);
    setError('');
    let next: typeof confirming = '';
    try {
      await work();
      await onChanged();
    } catch (cause) {
      const failure = clientError(cause);
      // Save would restart it while a chat there works: asked first.
      if (failure.code === 'row_bot_sandbox_busy') next = 'restart';
      else setError(failure.message);
    } finally {
      setBusy(false);
      setConfirming(next);
    }
  }

  return (
    <Tag
      className={className}
      data-status={sandbox.status}
      {...(label ? { role: 'group', 'aria-label': label } : {})}
    >
      {leading}
      <span className="sandbox-name">
        <strong>{sandbox.name}</strong>
        {/* Only one the sandbox tool made from a made-up pack names it. */}
        {sandbox.pack !== 'empty' && sandbox.pack_name !== sandbox.name && (
          <small>{sandbox.pack_name}</small>
        )}
        {sandbox.sign_ins.length > 0 && (
          <small>
            Uses your sign-in{sandbox.sign_ins.length > 1 ? 's' : ''}:{' '}
            {sandbox.sign_ins.join(', ')}
          </small>
        )}
        {saved > 0 && <small>Starting point saved {savedWhen(saved)}</small>}
        {sandbox.row_bot_use && <small>Row-Bot may use it for you</small>}
        {sandbox.deletes_at ? (
          <small className="sandbox-row-notice">
            Unused for weeks: deleted {deleteWhen(sandbox.deletes_at)} unless
            you start it
          </small>
        ) : null}
      </span>
      <StatusDot
        tone={status.tone}
        pulse={sandbox.status === 'starting'}
        label={status.label}
        showLabel
      />
      {confirming ? (
        // Asked on a line of its own, the other actions out of the way.
        <span className="sandbox-row-confirm" role="group" aria-label="Confirm">
          <span className="sandbox-row-question">
            {confirming === 'reset' && saved
              ? `Reset ${sandbox.name}? Chats and changes since the starting point go.`
              : CONFIRM[confirming]}
          </span>
          <span className="sandbox-row-choices">
            <Button variant="ghost" onClick={() => setConfirming('')}>
              Cancel
            </Button>
            {confirming === 'reset' && saved > 0 && (
              <Hint label="Also forgets the saved starting point">
                <Button
                  variant="ghost"
                  disabled={busy}
                  onClick={() => void run(act('reset-to-pack'))}
                >
                  Start afresh
                </Button>
              </Hint>
            )}
            <Button
              variant={
                confirming === 'delete'
                  ? 'danger'
                  : confirming === 'reset' && saved
                    ? 'primary'
                    : 'secondary'
              }
              disabled={busy}
              onClick={() =>
                void run(
                  confirming === 'delete'
                    ? async () => {
                        const after = await controller.deleteRowBotSandbox(id);
                        const said = after?.stayed;
                        if (said && onStayed) onStayed(said);
                        else if (said) notify(said, 'warning');
                      }
                    : act(
                        confirming === 'restart' ? 'save-restart' : confirming,
                      ),
                )
              }
            >
              {confirming === 'delete'
                ? 'Delete'
                : confirming === 'save'
                  ? 'Save'
                  : confirming === 'restart'
                    ? 'Save and restart'
                    : saved
                      ? 'Reset to starting point'
                      : 'Reset'}
            </Button>
          </span>
        </span>
      ) : (
        <span className="sandbox-actions">
          {sandbox.status === 'running' ? (
            <>
              <IconButton
                size="sm"
                label={`Open ${sandbox.name}`}
                disabled={busy}
                onClick={() =>
                  void run(async () => {
                    const link = await controller.rowBotSandboxLink(id);
                    if (link) await platform.openExternal(link.url);
                  })
                }
              >
                <ExternalLink size={16} aria-hidden />
              </IconButton>
              <IconButton
                size="sm"
                label={`Stop ${sandbox.name}`}
                disabled={busy}
                onClick={() =>
                  void run(() => controller.actOnRowBotSandbox(id, 'stop'))
                }
              >
                <Square size={16} aria-hidden />
              </IconButton>
            </>
          ) : (
            <IconButton
              size="sm"
              label={`Start ${sandbox.name}`}
              disabled={busy || sandbox.status === 'starting'}
              onClick={() =>
                void run(() => controller.actOnRowBotSandbox(id, 'start'))
              }
            >
              <Play size={16} aria-hidden />
            </IconButton>
          )}
          <IconButton
            size="sm"
            label={
              sandbox.status === 'running'
                ? `Save ${sandbox.name} as its starting point. Restarts the sandbox.`
                : `Save ${sandbox.name} as its starting point`
            }
            disabled={busy || sandbox.status === 'starting'}
            onClick={() =>
              saved ? setConfirming('save') : void run(act('save'))
            }
          >
            <Flag size={16} aria-hidden />
          </IconButton>
          <IconButton
            size="sm"
            label={
              saved
                ? `Reset ${sandbox.name} to its starting point`
                : `Reset ${sandbox.name}`
            }
            disabled={busy}
            onClick={() => setConfirming('reset')}
          >
            <RotateCcw size={16} aria-hidden />
          </IconButton>
          <Menu
            label={`More actions for ${sandbox.name}`}
            iconOnly
            variant="ghost"
            className="icon-action icon-action-sm"
            disabled={busy}
            actions={[
              ...(sandbox.status === 'running'
                ? [
                    {
                      label: 'Bring items in…',
                      description: 'Your workflows, skills, agents and apps',
                      icon: <PackagePlus size={16} />,
                      onSelect: () => setItems('bring'),
                    },
                    {
                      label: 'Use an item in your Row-Bot…',
                      description: 'See what changes before it’s kept',
                      icon: <Import size={16} />,
                      onSelect: () => setItems('use'),
                    },
                  ]
                : []),
              ...(sandbox.github === 'on' || sandbox.github === 'off'
                ? [
                    {
                      label:
                        sandbox.github === 'on'
                          ? 'Stop lending GitHub'
                          : 'Lend your GitHub sign-in',
                      description:
                        sandbox.github === 'on'
                          ? 'It works at once, even while it runs'
                          : 'What it does on GitHub is then real',
                      icon: <GitBranch size={16} />,
                      onSelect: () =>
                        void run(() =>
                          controller.actOnRowBotSandbox(
                            id,
                            sandbox.github === 'on'
                              ? 'stop-github'
                              : 'lend-github',
                          ),
                        ),
                    },
                  ]
                : []),
              // The person's yes to "Let Row-Bot use it for you?", taken back in every chat.
              ...(sandbox.row_bot_use
                ? [
                    {
                      label: 'Stop Row-Bot using it',
                      description: 'It asks you again when it next needs to',
                      icon: <Hand size={16} />,
                      onSelect: () =>
                        void run(() =>
                          controller.actOnRowBotSandbox(id, 'stop-use'),
                        ),
                    },
                  ]
                : []),
              {
                label: 'Copy diagnostics',
                description: 'Its logs and settings, without keys',
                icon: <ClipboardList size={16} />,
                onSelect: () => void run(copyDiagnostics),
              },
            ]}
          >
            <MoreHorizontal size={16} aria-hidden />
          </Menu>
          <IconButton
            size="sm"
            label={`Delete ${sandbox.name}`}
            disabled={busy}
            onClick={() => setConfirming('delete')}
          >
            <Trash2 size={16} aria-hidden />
          </IconButton>
        </span>
      )}
      {(error || sandbox.problem) && (
        <small className="sandbox-problem" role={error ? 'alert' : undefined}>
          {error || sandbox.problem}
        </small>
      )}
      {!error &&
        !sandbox.problem &&
        sandbox.needs_model &&
        sandbox.status === 'running' && (
          <small className="sandbox-hint" data-tone="warning">
            <TriangleAlert size={14} aria-hidden />
            No model yet: open it and sign in to a provider there, so its chats
            can answer.
          </small>
        )}
      {(sandbox.sign_in_problems ?? []).map((item) => (
        <small
          className="sandbox-hint"
          data-tone="warning"
          key={item.provider_id}
        >
          <TriangleAlert size={14} aria-hidden />
          <span>
            {item.why === 'ended'
              ? `${item.name} needs signing in again before this sandbox can use it.`
              : `Row-Bot couldn’t read your ${item.name} sign-in just now.`}{' '}
            <AppLink
              className="sandbox-hint-link"
              to={`/settings/models?provider=${encodeURIComponent(item.provider_id)}`}
            >
              {item.why === 'ended' ? 'Sign in again' : 'Check the sign-in'}
            </AppLink>
          </span>
        </small>
      ))}
      <SandboxItems
        sandbox={sandbox}
        mode={sandbox.status === 'running' ? items : ''}
        onClose={() => setItems('')}
      />
    </Tag>
  );
}
