/**
 * "Try in a sandbox" (X1): one sheet shared by the workflow, skill, MCP server
 * and agent pages. It reuses a sandbox or makes a new one (the person chooses
 * which sign-ins it may use, as in Settings), starts it, brings the item in and
 * opens it in a new browser tab, saying so first. The sheet stays open after,
 * so what Bring in said (brought in, already there) can be read (R3). Nothing
 * secret is copied (X2's Bring in).
 */
import { useEffect, useRef, useState } from 'react';
import { clientError } from '../../api/errors';
import type { RowBotSandboxPage, RowBotSandboxView } from '../../api/types';
import { useClientSelector, useRuntime } from '../../runtime';
import { ModalTask } from '../../ui/overlays';
import { Button, Field, Select, Skeleton, Toggle } from '../../ui/primitives';

const NEW = 'new';
const START_WAIT_MS = 90_000;

/**
 * A sandbox opens at an address on Row-Bot's own computer, so its entries show
 * only to a client on that computer (never over remote access or on a paired
 * phone), and never inside a sandbox, which starts none of its own.
 */
export function sandboxesOpenHere(
  handshake: { sandbox?: boolean; place?: { kind: string } } | null | undefined,
): boolean {
  return (
    handshake?.sandbox === false && handshake.place?.kind === 'this_computer'
  );
}

export function useSandboxesOpenHere(): boolean {
  return useClientSelector((state) => sandboxesOpenHere(state.handshake));
}

/** Said under "Sign-ins it may use": a sandbox shares this computer's models (SB1). */
export const LOCAL_MODELS_NOTE =
  'Models on this computer work without a sign-in.';

/** The sandbox it offers first: a running one, else the one used last. */
function firstChoice(items: RowBotSandboxView[]): string {
  const running = items.find((item) => item.status === 'running');
  return running?.sandbox_id ?? items[0]?.sandbox_id ?? NEW;
}

export function TryInSandbox(props: {
  /** What Bring in takes ("skill:<name>", "mcp:<key>", "workflow:<name>", "agent:<slug>"). */
  itemRef: string;
  itemName: string;
  open: boolean;
  onOpenChange(open: boolean): void;
}) {
  const { controller, platform } = useRuntime();
  const [page, setPage] = useState<RowBotSandboxPage | null>(null);
  const [choice, setChoice] = useState('');
  // Sign-ins switched on for a new sandbox: none until the person chooses.
  const [lent, setLent] = useState<ReadonlySet<string>>(new Set());
  const [step, setStep] = useState('');
  const [lines, setLines] = useState<string[]>([]);
  const [error, setError] = useState('');
  // Brought in: the sandbox to open, and whether its tab opened. A browser
  // tab may refuse to open it without a fresh click, which Open it gives.
  const [done, setDone] = useState<{ id: string; opened: boolean } | null>(
    null,
  );
  // Focus follows the finished state to its next step (Done, or Open it),
  // never resting on the dialog itself.
  const next = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (done) next.current?.focus();
  }, [done]);

  useEffect(() => {
    if (!props.open) return;
    const abort = new AbortController();
    setStep('');
    setLines([]);
    setError('');
    setDone(null);
    controller.rowBotSandboxes(abort.signal).then(
      (next) => {
        if (!next) return;
        setPage(next);
        setChoice(firstChoice(next.items));
      },
      (cause) => {
        if (!abort.signal.aborted) setError(clientError(cause).message);
      },
    );
    return () => abort.abort();
  }, [controller, props.open]);

  async function running(id: string): Promise<void> {
    const deadline = Date.now() + START_WAIT_MS;
    for (;;) {
      const item = (await controller.rowBotSandboxes())?.items.find(
        (found) => found.sandbox_id === id,
      );
      if (item?.status === 'running') return;
      if (!item || item.status === 'failed')
        throw new Error(
          'The sandbox didn’t start. Try again from Settings › Data › Sandboxes.',
        );
      if (Date.now() > deadline)
        throw new Error(
          'The sandbox is taking long to start. Open it from Settings › Data › Sandboxes.',
        );
      await new Promise((resolve) => setTimeout(resolve, 1000));
    }
  }

  async function tryIt() {
    if (!page) return;
    setError('');
    setLines([]);
    try {
      let id = choice;
      if (id === NEW) {
        setStep('Making the sandbox…');
        const made = await controller.createRowBotSandbox({
          name: `Try ${props.itemName}`.slice(0, 60),
          sign_ins: page.sign_ins
            .map((item) => item.provider_id)
            .filter((provider) => lent.has(provider)),
        });
        if (!made) return;
        id = made.sandbox_id;
      }
      const chosen = (await controller.rowBotSandboxes())?.items.find(
        (item) => item.sandbox_id === id,
      );
      if (chosen?.status !== 'running') {
        setStep('Starting the sandbox…');
        if (chosen?.status !== 'starting')
          await controller.actOnRowBotSandbox(id, 'start');
        await running(id);
      }
      setStep(`Bringing in ${props.itemName}…`);
      const brought = await controller.bringIntoRowBotSandbox(id, [
        props.itemRef,
      ]);
      setLines(brought?.lines ?? []);
      setStep('Opening it in a new browser tab…');
      await openIt(id);
    } catch (cause) {
      setStep('');
      setError(clientError(cause).message);
    }
  }

  async function openIt(id: string) {
    const link = await controller.rowBotSandboxLink(id);
    const opened = link ? await platform.openExternal(link.url) : null;
    setStep('');
    setDone({ id, opened: opened?.status === 'ok' });
  }

  const busy = Boolean(step);
  // Once it is brought in, the choices that made it are settled.
  const settled = busy || Boolean(done);
  const items = page?.items ?? [];
  return (
    <ModalTask
      open={props.open}
      onOpenChange={(next) => !busy && props.onOpenChange(next)}
      title={`Try ${props.itemName} in a sandbox`}
      description="A second Row-Bot, apart from this one. It gets a copy of this item and the sign-ins you choose, never your chats, memory or files."
      className="try-in-sandbox"
    >
      {!page && !error && <Skeleton label="Reading your sandboxes" />}
      {page && !page.available && (
        <p>A sandbox can’t start sandboxes of its own.</p>
      )}
      {page?.available && (
        <>
          <Field label="Sandbox" layout="row">
            <Select
              aria-label="Sandbox"
              value={choice}
              disabled={settled}
              // It appears once the sandboxes are read, after the sheet opened: first focus goes here.
              autoFocus
              onChange={(event) => setChoice(event.target.value)}
            >
              {items.map((item) => (
                <option key={item.sandbox_id} value={item.sandbox_id}>
                  {item.status === 'running'
                    ? `${item.name} (running)`
                    : item.name}
                </option>
              ))}
              <option value={NEW}>New sandbox</option>
            </Select>
          </Field>
          {choice === NEW && (
            <>
              {page.sign_ins.length === 0 && (
                <p className="settings-help">
                  It needs a model: sign in inside it once it opens.
                </p>
              )}
              {page.sign_ins.length > 0 && (
                <fieldset className="sandbox-sign-ins">
                  <legend>Sign-ins it may use</legend>
                  <p>{LOCAL_MODELS_NOTE}</p>
                  {page.sign_ins.map((item) => (
                    <label key={item.provider_id} className="sandbox-sign-in">
                      <span>{item.name}</span>
                      <Toggle
                        label={`Lend ${item.name}`}
                        checked={lent.has(item.provider_id)}
                        disabled={settled}
                        onChange={(event) => {
                          const next = new Set(lent);
                          if (event.target.checked) next.add(item.provider_id);
                          else next.delete(item.provider_id);
                          setLent(next);
                        }}
                      />
                    </label>
                  ))}
                </fieldset>
              )}
            </>
          )}
          {!done && !step && (
            <p className="settings-help">
              It opens in a new browser tab, signed in.
            </p>
          )}
          {step && <p role="status">{step}</p>}
          {done?.opened && <p role="status">Opened in a new browser tab.</p>}
          {lines.length > 0 && (
            <ul className="sandbox-items-said" role="status">
              {lines.map((line) => (
                <li key={line}>{line}</li>
              ))}
            </ul>
          )}
          <div className="app-dialog-actions">
            {done ? (
              <>
                <Button
                  ref={done.opened ? undefined : next}
                  variant={done.opened ? 'secondary' : 'primary'}
                  onClick={() =>
                    void openIt(done.id).catch((cause) =>
                      setError(clientError(cause).message),
                    )
                  }
                >
                  {done.opened ? 'Open it again' : 'Open it'}
                </Button>
                {done.opened && (
                  <Button
                    ref={next}
                    variant="primary"
                    onClick={() => props.onOpenChange(false)}
                  >
                    Done
                  </Button>
                )}
              </>
            ) : (
              <Button
                variant="primary"
                disabled={busy}
                onClick={() => void tryIt()}
              >
                Try it
              </Button>
            )}
          </div>
        </>
      )}
      {error && (
        <p role="alert" className="settings-error">
          {error}
        </p>
      )}
    </ModalTask>
  );
}
