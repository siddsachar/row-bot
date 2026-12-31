import { useEffect, useRef, useState } from 'react';
import { Loader2 } from 'lucide-react';
import type { TraceEngineSignIn as SignInFlow } from '../../api/types';
import { clientError } from '../../api/errors';
import { useRuntime } from '../../runtime';
import { ModalTask } from '../../ui/overlays';
import { Button } from '../../ui/primitives';
import { TRACE_ENGINE_PAGE } from './trace-engine';

const BUSY = ['starting', 'waiting', 'saving'];
/** Reads that may fail in a row before it gives up: a line that was away a moment. */
const MISSED_READS = 8;

/**
 * Connect Trace Engine on this computer: its app shows the same code, and once
 * the person approves it there Row-Bot saves its address and key as one of
 * their servers. Closing this cancels, whatever step it was at; only the save
 * itself, a moment long, is waited for.
 */
export default function TraceEngineSignIn({
  onConnected,
  onClose,
}: {
  /** It is saved: the page lists it. The dialog stays, to say what came of it. */
  onConnected: () => void;
  onClose: () => void;
}) {
  const { controller } = useRuntime();
  const [flow, setFlow] = useState<SignInFlow | null>(null);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState('');
  const [missed, setMissed] = useState(0);
  // The try still running, for Cancel and for closing: null once it ended.
  const running = useRef<string | null>(null);
  const closed = useRef(false);
  const content = useRef<HTMLDivElement>(null);

  const show = (next: SignInFlow | null) => {
    running.current = next && BUSY.includes(next.phase) ? next.flow_id : null;
    setMissed(0);
    setFlow(next);
  };
  const busy = !!flow && BUSY.includes(flow.phase);
  const done = flow?.phase === 'done';
  const saving = flow?.phase === 'saving';

  useEffect(() => {
    closed.current = false;
    return () => {
      closed.current = true;
      if (running.current)
        void controller
          .cancelTraceEngineSignIn(running.current)
          .catch(() => null);
    };
  }, [controller]);

  useEffect(() => {
    if (!flow || !busy) return;
    let stopped = false;
    const timer = window.setTimeout(() => {
      void controller
        .traceEngineSignIn(flow.flow_id)
        .then((next) => {
          if (stopped || !next) return;
          show(next);
          if (next.phase === 'done') onConnected();
        })
        .catch((cause) => {
          if (stopped) return;
          const failure = clientError(cause);
          // Row-Bot started again: it knows nothing of this try, and saved nothing.
          const forgotten = failure.code === 'not_found';
          if (!forgotten && missed < MISSED_READS) {
            setMissed(missed + 1);
            return;
          }
          show(null);
          setError(
            forgotten
              ? 'Row-Bot restarted before this was done. Connect again.'
              : failure.message,
          );
        });
    }, 1000);
    return () => {
      stopped = true;
      window.clearTimeout(timer);
    };
  }, [controller, flow, busy, missed, onConnected]);

  // The button pressed is gone in the next step: go to the one that takes its place.
  const step = done ? 'done' : saving ? 'saving' : busy ? 'busy' : 'idle';
  const lastStep = useRef(step);
  useEffect(() => {
    if (lastStep.current === step) return;
    lastStep.current = step;
    content.current
      ?.querySelector<HTMLElement>('button:not(:disabled)')
      ?.focus();
  }, [step]);

  async function connect() {
    setError('');
    setStarting(true);
    try {
      const next = await controller.startTraceEngineSignIn();
      if (closed.current)
        await controller.cancelTraceEngineSignIn(next.flow_id);
      else show(next);
    } catch (cause) {
      if (!closed.current) setError(clientError(cause).message);
    } finally {
      if (!closed.current) setStarting(false);
    }
  }

  async function cancel() {
    if (!flow) return;
    // At once: an answer still on its way changes nothing.
    show(null);
    await controller.cancelTraceEngineSignIn(flow.flow_id).catch(() => null);
  }

  const said = !flow
    ? ''
    : flow.phase === 'starting'
      ? 'Opening Trace Engine…'
      : flow.phase === 'waiting'
        ? 'Approve this code in Trace Engine:'
        : flow.phase === 'saving'
          ? 'Saving the connection…'
          : done
            ? flow.message ||
              `Trace Engine is connected, with ${flow.model_count === 1 ? '1 model' : `${flow.model_count ?? 0} models`} to choose from.`
            : '';
  const ended = error || (!busy && !done && flow?.message) || '';

  return (
    <ModalTask
      open
      title="Trace Engine"
      description="Runs models on this computer, on your other computers, or online if you set that up in it. Your messages go wherever the model runs."
      dismissible={!saving}
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <div
        className="settings-provider-dialog-content trace-engine"
        ref={content}
      >
        {/* Always here, so a screen reader says each step as it comes. */}
        <div role="status" className="trace-engine-step">
          {said && (
            <p>
              {(flow?.phase === 'starting' || saving) && (
                <Loader2 size={14} className="spin" aria-hidden />
              )}
              <span>{said}</span>
            </p>
          )}
          {flow?.phase === 'waiting' && flow.user_code && (
            <strong className="subscription-device-code-value trace-engine-code">
              {flow.user_code}
            </strong>
          )}
        </div>
        {flow?.phase === 'waiting' && (
          <p className="settings-help">
            Trace Engine asks about Row-Bot on this computer. If its code is
            different, decline it there.
          </p>
        )}
        {done && !!flow.model_count && flow.execution_location === 'remote' && (
          <p className="settings-help">
            Row-Bot treats it as a server over the internet. If your models only
            run on your own computers, you can change that: Edit Trace Engine ›
            Advanced › Where it runs.
          </p>
        )}
        {ended && <p role="alert">{ended}</p>}
        {done ? (
          <div className="actions">
            <Button variant="primary" onClick={onClose}>
              Done
            </Button>
          </div>
        ) : busy ? (
          !saving && (
            <div className="actions">
              <Button variant="secondary" onClick={() => void cancel()}>
                Cancel
              </Button>
            </div>
          )
        ) : (
          <div className="actions">
            <Button
              variant="primary"
              data-initial-focus=""
              disabled={starting}
              onClick={() => void connect()}
            >
              Connect Trace Engine
            </Button>
            <a
              className="button secondary"
              href={TRACE_ENGINE_PAGE}
              target="_blank"
              rel="noopener noreferrer"
            >
              Get Trace Engine
            </a>
          </div>
        )}
      </div>
    </ModalTask>
  );
}
