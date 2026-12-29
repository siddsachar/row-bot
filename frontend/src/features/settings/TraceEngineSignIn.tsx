import { useEffect, useRef, useState } from 'react';
import { Loader2 } from 'lucide-react';
import type { TraceEngineSignIn as SignInFlow } from '../../api/types';
import { clientError } from '../../api/errors';
import { useRuntime } from '../../runtime';
import { Button } from '../../ui/primitives';

export const TRACE_ENGINE_PAGE = 'https://www.yourtraceapp.com/engine/';

/**
 * Connect Trace Engine on this computer: its app shows the same code, and once
 * the person approves it there Row-Bot saves its address and key as one of
 * their servers. Closing this cancels, whatever step it was at.
 */
export default function TraceEngineSignIn({
  onConnected,
}: {
  onConnected: () => void;
}) {
  const { controller } = useRuntime();
  const [flow, setFlow] = useState<SignInFlow | null>(null);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState('');
  // The try still running, for Cancel and for closing: null once it ended.
  const running = useRef<string | null>(null);
  const closed = useRef(false);

  const show = (next: SignInFlow | null) => {
    running.current =
      next && ['starting', 'waiting', 'saving'].includes(next.phase)
        ? next.flow_id
        : null;
    setFlow(next);
  };
  const busy = !!flow && ['starting', 'waiting', 'saving'].includes(flow.phase);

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
          show(null);
          setError(clientError(cause).message);
        });
    }, 1000);
    return () => {
      stopped = true;
      window.clearTimeout(timer);
    };
  }, [controller, flow, busy, onConnected]);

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

  if (flow?.phase === 'done')
    return <p role="status">Trace Engine is connected.</p>;
  if (busy)
    return (
      <div className="try-free-waiting">
        <p role="status">
          <Loader2 size={14} className="spin" aria-hidden />
          {flow.phase === 'starting'
            ? 'Opening Trace Engine…'
            : flow.phase === 'saving'
              ? 'Saving the connection…'
              : 'Approve this code in Trace Engine.'}
        </p>
        {flow.user_code && (
          <output
            className="subscription-device-code-value"
            aria-label="Trace Engine code"
          >
            {flow.user_code}
          </output>
        )}
        {flow.phase !== 'saving' && (
          <div className="actions">
            <Button variant="ghost" onClick={() => void cancel()}>
              Cancel
            </Button>
          </div>
        )}
      </div>
    );
  return (
    <div className="try-free-waiting">
      {(error || flow?.message) && <p role="alert">{error || flow?.message}</p>}
      <div className="actions">
        <Button
          variant="primary"
          disabled={starting}
          onClick={() => void connect()}
        >
          Connect Trace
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
    </div>
  );
}
