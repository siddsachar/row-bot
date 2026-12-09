/**
 * "Try in a sandbox" (X1): one sheet shared by the workflow, skill, MCP server
 * and agent pages. It reuses a sandbox or makes a new one (the person chooses
 * which sign-ins it may use, as in Settings), starts it, brings the item in and
 * opens it. Nothing secret is copied (X2's Bring in).
 *
 * Without an item it is "Try Row-Bot on sample data" (X7): the person picks a
 * made-up pack, and the sandbox already made from it is used again.
 */
import { useEffect, useState } from 'react';
import { clientError } from '../../api/errors';
import type { RowBotSandboxPage, RowBotSandboxView } from '../../api/types';
import { useClientSelector, useRuntime } from '../../runtime';
import { ModalTask } from '../../ui/overlays';
import { Button, Field, Select, Skeleton, Toggle } from '../../ui/primitives';

type SandboxPack = RowBotSandboxView['pack'];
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

/** The sandbox it offers first: a running one, else the one used last. */
function firstChoice(items: RowBotSandboxView[]): string {
  const running = items.find((item) => item.status === 'running');
  return running?.sandbox_id ?? items[0]?.sandbox_id ?? NEW;
}

export function TryInSandbox(props: {
  /** What Bring in takes ("skill:<name>", "mcp:<key>", "workflow:<name>", "agent:<slug>"); none for sample data. */
  itemRef?: string;
  itemName?: string;
  open: boolean;
  onOpenChange(open: boolean): void;
}) {
  const sample = !props.itemRef;
  const { controller, platform } = useRuntime();
  const [page, setPage] = useState<RowBotSandboxPage | null>(null);
  const [choice, setChoice] = useState('');
  const [pack, setPack] = useState<SandboxPack>('shop');
  const [withheld, setWithheld] = useState<ReadonlySet<string>>(new Set());
  const [step, setStep] = useState('');
  const [lines, setLines] = useState<string[]>([]);
  const [error, setError] = useState('');
  // Brought in, but a browser tab refused to open it without a fresh click.
  const [ready, setReady] = useState('');

  useEffect(() => {
    if (!props.open) return;
    const abort = new AbortController();
    setStep('');
    setLines([]);
    setError('');
    setReady('');
    controller.rowBotSandboxes(abort.signal).then(
      (next) => {
        if (!next) return;
        setPage(next);
        setChoice(sample ? NEW : firstChoice(next.items));
      },
      (cause) => {
        if (!abort.signal.aborted) setError(clientError(cause).message);
      },
    );
    return () => abort.abort();
  }, [controller, props.open, sample]);

  async function running(id: string): Promise<void> {
    const deadline = Date.now() + START_WAIT_MS;
    for (;;) {
      const item = (await controller.rowBotSandboxes())?.items.find(
        (found) => found.sandbox_id === id,
      );
      if (item?.status === 'running') return;
      if (!item || item.status === 'failed')
        throw new Error(
          'The sandbox didn’t start. Try again from Settings › Sandboxes.',
        );
      if (Date.now() > deadline)
        throw new Error(
          'The sandbox is taking long to start. Open it from Settings › Sandboxes.',
        );
      await new Promise((resolve) => setTimeout(resolve, 1000));
    }
  }

  async function tryIt() {
    if (!page) return;
    setError('');
    setLines([]);
    try {
      let id = sample ? (madeFrom?.sandbox_id ?? NEW) : choice;
      if (id === NEW) {
        setStep('Making the sandbox…');
        const made = await controller.createRowBotSandbox({
          name: sample
            ? (packView?.name ?? 'Sample data')
            : `Try ${props.itemName}`.slice(0, 60),
          pack,
          sign_ins: page.sign_ins
            .map((item) => item.provider_id)
            .filter((provider) => !withheld.has(provider)),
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
      if (props.itemRef) {
        setStep(`Bringing in ${props.itemName}…`);
        const brought = await controller.bringIntoRowBotSandbox(id, [
          props.itemRef,
        ]);
        setLines(brought?.lines ?? []);
      }
      setStep('Opening it…');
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
    if (opened?.status === 'unavailable') setReady(id);
    else props.onOpenChange(false);
  }

  const busy = Boolean(step);
  const items = page?.items ?? [];
  const packView = page?.packs.find((item) => item.pack === pack);
  // Sample data uses the sandbox already made from that pack, a running one first.
  const fromPack = items.filter((item) => item.pack === pack);
  const madeFrom = sample
    ? (fromPack.find((item) => item.status === 'running') ?? fromPack[0])
    : undefined;
  const making = sample ? !madeFrom : choice === NEW;
  return (
    <ModalTask
      open={props.open}
      onOpenChange={(next) => !busy && props.onOpenChange(next)}
      title={
        sample
          ? 'Try Row-Bot on sample data'
          : `Try ${props.itemName} in a sandbox`
      }
      description={
        sample
          ? 'A second Row-Bot on made-up files, with its own chats and settings. Nothing of yours goes in.'
          : 'A second Row-Bot on made-up data. It gets a copy of this item, never your keys, chats or memory.'
      }
      className="try-in-sandbox"
    >
      {!page && !error && <Skeleton label="Reading your sandboxes" />}
      {page && !page.available && (
        <p>A sandbox can’t start sandboxes of its own.</p>
      )}
      {page?.available && (
        <>
          {sample && (
            <fieldset className="sandbox-packs">
              <legend className="visually-hidden">Sample data</legend>
              {page.packs
                .filter((item) => item.try_on)
                .map((item) => (
                  <label
                    key={item.pack}
                    className="sandbox-pack"
                    data-selected={pack === item.pack}
                  >
                    <input
                      type="radio"
                      name="sandbox-pack"
                      value={item.pack}
                      checked={pack === item.pack}
                      disabled={busy}
                      // First focus is on the pack chosen, not on Close.
                      autoFocus={pack === item.pack}
                      onChange={() => setPack(item.pack)}
                    />
                    <span>
                      <strong>Try Row-Bot on {item.try_on}</strong>
                      <small>{item.about}</small>
                    </span>
                  </label>
                ))}
            </fieldset>
          )}
          {madeFrom && (
            <p className="settings-help">
              Opens your sandbox “{madeFrom.name}”, made from it before.
            </p>
          )}
          {!sample && (
            <Field label="Sandbox" layout="row">
              <Select
                aria-label="Sandbox"
                value={choice}
                disabled={busy}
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
          )}
          {making && (
            <>
              {!sample && (
                <Field
                  label="Starts with"
                  layout="row"
                  hint={
                    page.packs.find((item) => item.pack === pack)?.about ||
                    undefined
                  }
                >
                  <Select
                    aria-label="Starts with"
                    value={pack}
                    disabled={busy}
                    onChange={(event) =>
                      setPack(event.target.value as SandboxPack)
                    }
                  >
                    {page.packs.map((item) => (
                      <option key={item.pack} value={item.pack}>
                        {item.name}
                      </option>
                    ))}
                  </Select>
                </Field>
              )}
              {page.sign_ins.length === 0 && (
                <p className="settings-help">
                  It needs a model: sign in inside it once it opens.
                </p>
              )}
              {page.sign_ins.length > 0 && (
                <fieldset className="sandbox-sign-ins">
                  <legend>Sign-ins it may use</legend>
                  {page.sign_ins.map((item) => (
                    <label key={item.provider_id} className="sandbox-sign-in">
                      <span>{item.name}</span>
                      <Toggle
                        label={`Lend ${item.name}`}
                        checked={!withheld.has(item.provider_id)}
                        disabled={busy}
                        onChange={(event) => {
                          const next = new Set(withheld);
                          if (event.target.checked)
                            next.delete(item.provider_id);
                          else next.add(item.provider_id);
                          setWithheld(next);
                        }}
                      />
                    </label>
                  ))}
                </fieldset>
              )}
            </>
          )}
          {step && <p role="status">{step}</p>}
          {lines.length > 0 && (
            <ul className="sandbox-items-said" role="status">
              {lines.map((line) => (
                <li key={line}>{line}</li>
              ))}
            </ul>
          )}
          <div className="app-dialog-actions">
            {ready ? (
              <Button
                variant="primary"
                onClick={() =>
                  void openIt(ready).catch((cause) =>
                    setError(clientError(cause).message),
                  )
                }
              >
                Open it
              </Button>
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
