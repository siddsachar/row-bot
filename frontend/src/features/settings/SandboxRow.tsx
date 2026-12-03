import { useState, type ReactNode } from 'react';
import {
  ExternalLink,
  Play,
  RotateCcw,
  Square,
  Trash2,
  TriangleAlert,
} from 'lucide-react';
import { clientError } from '../../api/errors';
import type { RowBotSandboxView } from '../../api/types';
import { useRuntime } from '../../runtime';
import { Button, IconButton, StatusDot } from '../../ui/primitives';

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
 * One sandbox (5.3.1 B4), as Settings › Data lists it and as its card in a
 * chat shows it (§5): its name, pack and the sign-ins it uses, running or
 * stopped, and icon actions. Open signs the person's browser in with a
 * one-time link; Reset (back to its pack) and Delete ask first. After each
 * action ``onChanged`` reads the sandboxes again.
 */
export function SandboxRow({
  sandbox,
  onChanged,
  as: Tag = 'li',
  className = 'sandbox-row',
  leading,
  label,
}: {
  sandbox: RowBotSandboxView;
  onChanged: () => Promise<unknown>;
  as?: 'li' | 'div';
  className?: string;
  /** Shown before the name (the chat card's icon). */
  leading?: ReactNode;
  /** The row's accessible name, when it is a group of its own. */
  label?: string;
}) {
  const { controller, platform } = useRuntime();
  const [busy, setBusy] = useState(false);
  const [confirming, setConfirming] = useState<'' | 'reset' | 'delete'>('');
  const [error, setError] = useState('');
  const status = STATUS[sandbox.status];
  const id = sandbox.sandbox_id;

  async function run(work: () => Promise<unknown>) {
    setBusy(true);
    setError('');
    try {
      await work();
      await onChanged();
    } catch (cause) {
      setError(clientError(cause).message);
    } finally {
      setBusy(false);
      setConfirming('');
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
      {confirming ? (
        // Asked on a line of its own, the other actions out of the way.
        <span className="sandbox-row-confirm" role="group" aria-label="Confirm">
          <span>
            {confirming === 'reset'
              ? 'Back to its pack? Its chats and changes go.'
              : 'Delete this sandbox and everything in it?'}
          </span>
          <Button variant="ghost" onClick={() => setConfirming('')}>
            Cancel
          </Button>
          <Button
            variant={confirming === 'reset' ? 'secondary' : 'danger'}
            disabled={busy}
            onClick={() =>
              void run(() =>
                confirming === 'reset'
                  ? controller.actOnRowBotSandbox(id, 'reset')
                  : controller.deleteRowBotSandbox(id),
              )
            }
          >
            {confirming === 'reset' ? 'Reset' : 'Delete'}
          </Button>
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
            label={`Reset ${sandbox.name}`}
            disabled={busy}
            onClick={() => setConfirming('reset')}
          >
            <RotateCcw size={16} aria-hidden />
          </IconButton>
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
    </Tag>
  );
}
