import { useCallback, useEffect, useState, type ComponentProps } from 'react';
import { Link, useLocation } from 'react-router-dom';
import {
  CircleStop,
  Download,
  HardDrive,
  ImagePlus,
  Plus,
  Server,
  Trash2,
  Wrench,
} from 'lucide-react';
import type {
  LocalModelRuntimeView,
  LocalServersSnapshot,
  ProviderLiveCard,
} from '../../api/types';
import { clientError } from '../../api/errors';
import { usePlace } from '../../api/place';
import type { ClientController } from '../../api/controller';
import { useOverlay } from '../../ui/overlays';
import { Button, IconButton } from '../../ui/primitives';
import { SettingsGroup, SettingsItem, StatusLine } from '../settings/anatomy';
import { providerSheetPath } from '../shell/model-choices';
import { LocalModelSettingsButton } from './LocalModelSheet';
import LocalWays from './LocalWays';
import RunOnThisComputer from './RunOnThisComputer';
import { DOCKER_COMPUTER, useInDocker } from './useInDocker';
import { useLocalModelRuntime } from './useLocalModelRuntime';
import { modelLabel, readsWords, repairWords, sizeWords } from './words';
import { useLiveUpdate } from '../../live';
import { shownInLocal } from './local-cards';

/** One status line for Row-Bot's download: what runs, what is downloaded, what it takes on disk. */
function statusWords(view: LocalModelRuntimeView): {
  tone: 'success' | 'accent' | 'neutral' | 'danger';
  text: string;
} {
  const downloaded = view.models.filter((model) => model.installed);
  const disk = `${sizeWords(view.disk_bytes)} on disk`;
  const count = `${downloaded.length} model${downloaded.length === 1 ? '' : 's'}`;
  if (view.state === 'downloading' && view.download) {
    const share = view.download.total_bytes
      ? Math.floor((view.download.done_bytes / view.download.total_bytes) * 100)
      : 0;
    return { tone: 'accent', text: `Downloading · ${share}%` };
  }
  if (view.state === 'running')
    return { tone: 'success', text: `Running · ${count} · ${disk}` };
  if (downloaded.length && view.build_installed)
    return {
      tone: 'success',
      text: `Ready · ${count} · ${disk}. It starts when a chat needs it.`,
    };
  if (view.state === 'failed')
    return { tone: 'danger', text: 'The last download didn’t finish' };
  return { tone: 'neutral', text: `Nothing ready yet · ${disk}` };
}

/** The connected runtimes on this computer (Ollama, LM Studio, vLLM, llama.cpp servers): read once, and after connecting one. */
function useLocalRuntimes(controller: ClientController, reads: number) {
  const [cards, setCards] = useState<ProviderLiveCard[] | null>(null);
  useEffect(() => {
    let stopped = false;
    void (async () => {
      try {
        const snapshot = await controller.liveProviderStatus(
          undefined,
          reads === 0,
        );
        if (!stopped && snapshot) setCards(snapshot.providers);
      } catch {
        /* Shown once they can be read. */
      }
    })();
    return () => {
      stopped = true;
    };
  }, [controller, reads]);
  return cards?.filter(shownInLocal);
}

type FoundServer = LocalServersSnapshot['servers'][number];

/** The model servers answering now, as setup finds them: asked when Add opens, never by itself. */
function useFoundServers(controller: ClientController, asked: boolean) {
  const [servers, setServers] = useState<FoundServer[]>([]);
  const read = useCallback(async () => {
    try {
      setServers((await controller.localServers?.())?.servers ?? []);
    } catch {
      setServers([]);
    }
  }, [controller]);
  useEffect(() => {
    if (asked) void read();
  }, [asked, read]);
  return { servers, read };
}

/**
 * Settings › Models › Local: every way models run on this computer, as equal
 * rows. Connected runtimes are listed with their models; Row-Bot's own
 * download is one entry, with Stop, Repair and Remove. Add offers every way
 * not already listed.
 */
export default function LocalModelsSettings({
  controller,
}: {
  controller: ClientController;
}) {
  const overlay = useOverlay();
  const place = usePlace();
  // In Docker, model servers run on the computer around the container.
  const inDocker = useInDocker(controller);
  const local = useLocalModelRuntime(true, 0, controller);
  const [reads, setReads] = useState(0);
  const runtimes = useLocalRuntimes(controller, reads);
  // A server was added, checked or removed, here or in another window.
  useLiveUpdate(['models'], () => setReads((value) => value + 1));
  // Add a provider › Download with Row-Bot lands here with its row open (G13).
  const asked = useLocation().hash === '#download-with-row-bot';
  const [adding, setAdding] = useState(asked);
  const [way, setWay] = useState<ComponentProps<typeof LocalWays>['open']>(
    asked ? 'row_bot' : undefined,
  );
  const [seen, setSeen] = useState(asked);
  if (asked !== seen) {
    setSeen(asked);
    if (asked) {
      setAdding(true);
      setWay('row_bot');
    }
  }
  // Row-Bot's download, once set up, adds its models from its own card (S7 review).
  const [choosing, setChoosing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const found = useFoundServers(controller, adding);
  const view = local.view;
  if (!view && !runtimes) return null;
  const downloaded = view?.models.filter((model) => model.installed) ?? [];
  const here = view?.on_this_computer ?? false;
  const managedShown =
    !!view &&
    (downloaded.length > 0 ||
      view.state === 'downloading' ||
      view.state === 'failed' ||
      view.disk_bytes > 0);
  // Set up here, it has its own card, so + doesn't offer it again (S7 review).
  const ownCard = managedShown && here;
  // Add a provider › Download with Row-Bot opens that card's chooser instead.
  if (ownCard && adding && way === 'row_bot') {
    setAdding(false);
    setWay(undefined);
    setChoosing(true);
  }

  async function act(
    run: () => Promise<LocalModelRuntimeView | null | undefined>,
    done?: (next: LocalModelRuntimeView) => string | null,
  ) {
    setBusy(true);
    setMessage(null);
    try {
      const next = await run();
      local.update(next);
      if (next && done) setMessage(done(next));
    } catch (cause) {
      setMessage(clientError(cause).message);
    } finally {
      setBusy(false);
    }
  }

  async function connect(server: FoundServer) {
    setBusy(true);
    setMessage(null);
    try {
      await controller.connectLocalServer(server.kind, server.port);
      setMessage(`${server.label} is connected.`);
      setReads((count) => count + 1);
      await found.read();
    } catch (cause) {
      setMessage(clientError(cause).message);
    } finally {
      setBusy(false);
    }
  }
  // A server already connected is listed above.
  const running = Object.fromEntries(
    found.servers
      .filter((server) => !server.provider_id)
      .map((server) => [
        server.kind,
        {
          status: `Running on port ${server.port} · ${server.models.length} model${server.models.length === 1 ? '' : 's'}`,
          busy,
          connect: () => void connect(server),
        },
      ]),
  );

  const freed = (next: LocalModelRuntimeView) =>
    next.freed_bytes
      ? `Removed. ${sizeWords(next.freed_bytes)} freed.`
      : 'Removed.';

  function confirmRemove(model?: {
    id: string;
    name: string;
    quantization: string;
    older: boolean;
    size_bytes: number;
  }) {
    overlay.open({
      kind: 'alert',
      title: model
        ? `Remove ${modelLabel(model)}?`
        : 'Remove Row-Bot’s download and its models?',
      description: model
        ? `Row-Bot deletes its file and frees about ${sizeWords(model.size_bytes)}. You can download it again any time; your chats are kept.`
        : `Row-Bot stops the model and deletes llama.cpp and ${downloaded.length} model${downloaded.length === 1 ? '' : 's'}, freeing ${sizeWords(view?.disk_bytes ?? 0)}. Other local runtimes aren’t touched. You can download them again any time; your chats are kept.`,
      confirmLabel: 'Remove',
      cancelLabel: 'Keep',
      onConfirm: () => {
        overlay.close();
        void act(() => controller.removeLocalModelRuntime(model?.id), freed);
      },
    });
  }

  // A newer llama.cpp build to download (a model's image reader alone is added from its row).
  const update = view?.update_bytes
    ? downloaded.find((model) => model.download_bytes > 0)
    : undefined;
  const managed = view && managedShown && (
    <SettingsItem
      label="Download with Row-Bot (llama.cpp)"
      help={`${view.computer} · ${view.acceleration_label}`}
      icon={<HardDrive size={16} aria-hidden />}
      tone="2"
      bind={false}
      status={
        <StatusLine tone={statusWords(view).tone}>
          {statusWords(view).text}
        </StatusLine>
      }
      control={
        here && (
          <span className="local-model-settings-actions">
            <IconButton
              label="Add a model"
              pressed={choosing}
              disabled={busy || view.state === 'downloading'}
              onClick={() => setChoosing((open) => !open)}
            >
              <Plus size={16} aria-hidden />
            </IconButton>
            {view.state === 'running' && (
              <IconButton
                label="Stop the model now (it starts again when a chat needs it)"
                disabled={busy}
                onClick={() =>
                  void act(() => controller.stopLocalModelRuntime())
                }
              >
                <CircleStop size={16} aria-hidden />
              </IconButton>
            )}
            <IconButton
              label={repairWords(view.acceleration === 'metal')}
              disabled={busy || view.state === 'downloading'}
              onClick={() =>
                void act(
                  () => controller.repairLocalModelRuntime(),
                  (next) =>
                    `Checked: ${next.computer} · ${next.acceleration_label}.`,
                )
              }
            >
              <Wrench size={16} aria-hidden />
            </IconButton>
            <IconButton
              label="Remove Row-Bot’s download and its models"
              variant="danger"
              disabled={busy}
              onClick={() => confirmRemove()}
            >
              <Trash2 size={16} aria-hidden />
            </IconButton>
          </span>
        )
      }
    >
      {update && here && (
        <div className="local-model-settings-update">
          <span>A newer llama.cpp build comes with this Row-Bot release.</span>
          <Button
            disabled={busy}
            onClick={() =>
              void act(() =>
                controller.installLocalModel(update.id, update.download_bytes),
              )
            }
          >
            <Download size={16} aria-hidden /> Update (
            {sizeWords(update.download_bytes)})
          </Button>
        </div>
      )}
      {downloaded.length > 0 && (
        <ul
          className="local-model-settings-list"
          aria-label="Models Row-Bot downloaded"
        >
          {downloaded.map((model) => (
            <li key={model.id}>
              <span>
                <strong>{modelLabel(model)}</strong>
                <small>
                  {sizeWords(model.size_bytes)} ·{' '}
                  {readsWords(model.context_tokens)}
                  {model.sees_images && ' · sees images'}
                </small>
              </span>
              <span className="local-model-settings-actions">
                <LocalModelSettingsButton
                  controller={controller}
                  modelRef={model.model_ref}
                  name={modelLabel(model)}
                  size="sm"
                  onClosed={() => void local.reload()}
                />
                {here &&
                  !model.sees_images &&
                  model.download_bytes > 0 &&
                  !update && (
                    <IconButton
                      label={`Let ${modelLabel(model)} see images: download its image reader (${sizeWords(model.download_bytes)})`}
                      size="sm"
                      disabled={busy || view.state === 'downloading'}
                      onClick={() =>
                        void act(() =>
                          controller.installLocalModel(
                            model.id,
                            model.download_bytes,
                          ),
                        )
                      }
                    >
                      <ImagePlus size={14} aria-hidden />
                    </IconButton>
                  )}
                {here && (
                  <IconButton
                    label={`Remove ${modelLabel(model)}`}
                    size="sm"
                    disabled={busy}
                    onClick={() => confirmRemove(model)}
                  >
                    <Trash2 size={14} aria-hidden />
                  </IconButton>
                )}
              </span>
            </li>
          ))}
        </ul>
      )}
      {(view.state === 'downloading' || choosing) && here && (
        <div
          className="local-model-settings-add"
          // Add a provider › Download with Row-Bot lands here once it is set up.
          data-setting-anchor={adding ? undefined : 'download-with-row-bot'}
        >
          <RunOnThisComputer
            controller={controller}
            choose={choosing}
            view={view}
            speed={local.speed}
            update={local.update}
          />
        </div>
      )}
    </SettingsItem>
  );

  return (
    <SettingsGroup
      title="Local"
      anchor="local-models providers-local"
      note={`Models that run ${inDocker ? `on ${DOCKER_COMPUTER}` : place.on}${runtimes?.some((card) => card.server_name) ? ' or on a server of yours' : ''}: private and free.`}
      meta={
        <IconButton
          label="Add a way to run models locally"
          pressed={adding}
          onClick={() => setAdding((open) => !open)}
        >
          <Plus size={16} aria-hidden />
        </IconButton>
      }
    >
      {(runtimes ?? []).map((card) => (
        <SettingsItem
          key={card.provider_id}
          label={card.display_name}
          help={
            // What is on the computer; the Catalog counts what is ready.
            [
              card.server_name &&
                `On ${card.server_name === card.display_name ? 'another computer' : card.server_name}`,
              card.model_count != null && `${card.model_count} installed`,
            ]
              .filter(Boolean)
              .join(' · ') ||
            (inDocker ? `On ${DOCKER_COMPUTER}` : `On ${place.again}`)
          }
          icon={<Server size={16} aria-hidden />}
          tone="neutral"
          bind={false}
          status={
            // As Your servers says: its last check got no answer.
            card.last_runtime_probe_ok === false ? (
              <StatusLine tone="danger">Unavailable</StatusLine>
            ) : (
              <StatusLine tone="success">Connected</StatusLine>
            )
          }
          control={
            // Its sheet on this page: /settings/providers only led back here (F11).
            <Link
              className="button secondary"
              to={providerSheetPath(card.provider_id)}
              aria-label={`Manage ${card.display_name}`}
            >
              Manage
            </Link>
          }
        />
      ))}
      {managed}
      {message && (
        <p className="local-model-settings-message" role="status">
          {message}
        </p>
      )}
      {!(runtimes ?? []).length && !managed && (
        <SettingsItem
          label="Nothing connected yet"
          help="Add Ollama, LM Studio, vLLM or a llama.cpp server, or let Row-Bot download a model."
          bind={false}
          control={
            <Button onClick={() => setAdding(true)}>
              <Plus size={16} aria-hidden /> Add
            </Button>
          }
        />
      )}
      {adding && (
        <div
          className="local-model-settings-add"
          data-setting-anchor="download-with-row-bot"
        >
          <LocalWays
            {...(way !== undefined && { open: way, onOpen: setWay })}
            // Ollama and Row-Bot's download are one runtime each: listed above,
            // they aren't offered again (S7). A model server can be added again.
            leaveOut={[
              ...(runtimes?.some((card) => card.provider_id === 'ollama')
                ? (['ollama'] as const)
                : []),
              ...(ownCard ? (['row_bot'] as const) : []),
            ]}
            running={running}
            download={
              <RunOnThisComputer
                controller={controller}
                view={view}
                speed={local.speed}
                update={local.update}
              />
            }
          />
        </div>
      )}
    </SettingsGroup>
  );
}
