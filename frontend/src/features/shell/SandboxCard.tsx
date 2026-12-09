import { useCallback, useEffect, useState } from 'react';
import { FlaskConical } from 'lucide-react';
import type { RowBotSandboxView } from '../../api/types';
import { clientError } from '../../api/errors';
import { useRuntime } from '../../runtime';
import { Skeleton } from '../../ui/primitives';
import { SandboxRow } from '../settings/SandboxRow';
import SafeMarkdown from './chat-parity-markdown';
import { sandboxCalled } from './SandboxNotice';

/**
 * A sandbox a step made or changed (§5), as one card: the same as its row in
 * Settings › Data (name, pack, the sign-ins it uses, running or stopped, and
 * Open, Stop or Start, Reset and Delete). Re-read by id, and again while it
 * starts; a deleted one leaves a quiet line.
 */
export function SandboxCard({ sandboxId }: { sandboxId: string }) {
  const { controller } = useRuntime();
  const [sandbox, setSandbox] = useState<RowBotSandboxView | null>();
  const [error, setError] = useState('');

  const read = useCallback(
    async (signal?: AbortSignal) => {
      const page = await controller.rowBotSandboxes(signal);
      if (!page || signal?.aborted) return;
      setSandbox(
        page.items.find((item) => item.sandbox_id === sandboxId) ?? null,
      );
      setError('');
    },
    [controller, sandboxId],
  );

  const starting = sandbox?.status === 'starting';
  useEffect(() => {
    const abort = new AbortController();
    let timer = 0;
    const next = () =>
      read(abort.signal).then(
        () => {
          if (starting) timer = window.setTimeout(next, 1500);
        },
        (cause) => {
          if (!abort.signal.aborted) setError(clientError(cause).message);
        },
      );
    if (starting) timer = window.setTimeout(next, 1500);
    else void next();
    return () => {
      abort.abort();
      window.clearTimeout(timer);
    };
  }, [read, starting]);

  if (sandbox === undefined)
    return error ? (
      <div className="transcript-card sandbox-card" data-state="unavailable">
        <FlaskConical className="transcript-card-icon" aria-hidden />
        <div className="transcript-card-text" role="alert">
          {error}
        </div>
      </div>
    ) : (
      <Skeleton label="Reading the sandbox" />
    );
  if (sandbox === null)
    return (
      <div
        className="transcript-card sandbox-card"
        data-state="removed"
        role="group"
        aria-label="Sandbox deleted"
      >
        <FlaskConical className="transcript-card-icon" aria-hidden />
        <div className="transcript-card-text">
          <span>This sandbox was deleted.</span>
        </div>
      </div>
    );
  return (
    <SandboxRow
      as="div"
      className="transcript-card sandbox-card"
      label={`Sandbox ${sandbox.name}`}
      sandbox={sandbox}
      onChanged={read}
      leading={<FlaskConical className="transcript-card-icon" aria-hidden />}
    />
  );
}

/**
 * What a sandbox said back (§5): its words quoted under its name, never in
 * Row-Bot's own voice. Its lines come folded into one ("a / b"), so the
 * model never reads them as Row-Bot's; here they are lines again, read as
 * Markdown (bold, lists, a quoted email) like any reply.
 */
export function SandboxReplyCard({
  name,
  reply,
}: {
  name: string;
  reply: string;
}) {
  return (
    <figure
      className="transcript-card sandbox-reply"
      aria-label={`${sandboxCalled(name)} replied`}
    >
      <FlaskConical className="transcript-card-icon" aria-hidden />
      <div className="transcript-card-text">
        <figcaption>
          <span className="question-card-chip">Sandbox</span>
          <strong>{sandboxCalled(name)}</strong>
        </figcaption>
        <blockquote>
          <SafeMarkdown text={reply.split(' / ').join('\n')} />
        </blockquote>
      </div>
    </figure>
  );
}
