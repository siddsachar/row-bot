import { useState } from 'react';
import { Link } from 'react-router-dom';
import {
  Check,
  Cpu,
  Download,
  HardDrive,
  Loader2,
  Pause,
  SlidersHorizontal,
  TriangleAlert,
  Zap,
} from 'lucide-react';
import type { LocalModelOption, LocalModelRuntimeView } from '../../api/types';
import { clientError } from '../../api/errors';
import { usePlace } from '../../api/place';
import type { ClientController } from '../../api/controller';
import { Button, IconButton } from '../../ui/primitives';
import { useOptionalController } from './useLocalModelRuntime';
import {
  OLDER_NOTE,
  choiceModels,
  factLine,
  failureWords,
  fitWords,
  modelLabel,
  pickedModel,
  quickStartModel,
  remainingWords,
  sizeWords,
  downloadTimeWords,
} from './words';

type Props = {
  view: LocalModelRuntimeView | null;
  /** Bytes per second seen so far (for "about 4 min"). */
  speed: number | null;
  /** Show an action's answer at once (and keep reading while it downloads). */
  update: (view: LocalModelRuntimeView | null | undefined) => void;
  /** Setup: use a downloaded model (it becomes the default and is tested). */
  onPick?: (modelRef: string, label: string) => void;
  /** Settings pages pass their controller; Setup reads the runtime's. */
  controller?: ClientController;
  /** Setup leads with it (nothing runs here yet): Download is the primary button. */
  lead?: boolean;
  /**
   * Local's Add a model, once it is set up: a list to pick another model to
   * download, not this download's status (S7 review).
   */
  choose?: boolean;
};

/**
 * Download with Row-Bot (E1): the details of its row among the other ways to
 * run locally. One model that fits this computer (Qwen3.8 27B at the build
 * that fits, or a smaller older model), downloaded with one press of a button
 * that names the size, then run by Row-Bot itself.
 */
export default function RunOnThisComputer({
  view,
  speed,
  update,
  onPick,
  controller: given,
  lead = false,
  choose = false,
}: Props) {
  const fromRuntime = useOptionalController();
  const controller = (given ?? fromRuntime) as ClientController;
  const place = usePlace();
  const [chosen, setChosen] = useState<string | null>(null);
  const [choosing, setChoosing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!view)
    return (
      <p className="first-run-waiting" role="status">
        <Loader2 size={14} className="spin" aria-hidden /> Checking {place.name}
        …
      </p>
    );
  if (!view.on_this_computer)
    return (
      <div className="local-model">
        <p>
          Download models from Row-Bot on the computer it runs on. Its models
          show up here once they’re downloaded.
        </p>
      </div>
    );
  if (view.state === 'unavailable')
    return (
      <div className="local-model">
        <p role="status">
          Row-Bot can’t run a model on this computer yet ({view.computer}). Use
          one of the other ways, or a provider.
        </p>
      </div>
    );

  async function act(
    run: () => Promise<LocalModelRuntimeView | null | undefined>,
  ) {
    setBusy(true);
    setError(null);
    try {
      update(await run());
    } catch (cause) {
      setError(clientError(cause).message);
    } finally {
      setBusy(false);
    }
  }

  const downloaded = view.models.filter((model) => model.installed);
  const download = view.state === 'downloading' ? view.download : null;
  if (download) {
    const row = view.models.find((model) => model.id === download.model_id);
    const name = row ? modelLabel(row) : 'the model';
    const percent = download.total_bytes
      ? Math.min(100, (download.done_bytes / download.total_bytes) * 100)
      : 0;
    const left = remainingWords(
      download.total_bytes - download.done_bytes,
      speed,
    );
    const checking = download.phase === 'checking';
    // The download checks llama.cpp itself once it arrives (its build not in
    // place, or not current, yet), and the model only at the end.
    const checked =
      !view.build_installed || view.update_bytes > 0 ? 'llama.cpp' : name;
    const words = checking
      ? `Checking ${checked} ${place.on}…`
      : `Downloading ${name} · ${sizeWords(download.done_bytes)} of ${sizeWords(download.total_bytes)}${left ? ` · ${left}` : ''}`;
    return (
      <div className="local-model">
        <div className="local-model-head">
          <div className="local-model-progress">
            <progress
              aria-label={`Downloading ${name}`}
              max={100}
              value={checking ? undefined : percent}
            />
            <p role="status">{words}</p>
          </div>
          <IconButton
            label="Stop download; it resumes later"
            disabled={busy || checking}
            onClick={() => void act(() => controller.stopLocalModelRuntime())}
          >
            <Pause size={14} aria-hidden />
          </IconButton>
        </div>
        <p className="local-model-note">
          You can keep using Row-Bot meanwhile; leaving this page keeps it
          going.
        </p>
        {error && <p role="alert">{error}</p>}
      </div>
    );
  }

  // The chosen model; without a choice, the one whose download was stopped (it
  // resumes), a downloaded one, else the recommendation.
  const stopped =
    view.download?.phase === 'stopped' ? view.download.model_id : null;
  const model = chosen
    ? pickedModel(view, chosen)
    : choose
      ? null
      : stopped
        ? pickedModel(view, stopped)
        : (downloaded.find((item) => item.id === view.recommended) ??
          downloaded[0] ??
          pickedModel(view, null));
  const ready = Boolean(model?.installed && view.build_installed);
  const failure = failureWords(view);
  // A folder Windows can't start llama.cpp from: a setting to change, never a download to try again.
  const folder = view.failure?.reason.startsWith('path_too_long_')
    ? view.failure.reason
    : null;
  // Offered beside the recommendation only, never over the person's own pick.
  const quick =
    !choose && !chosen && !stopped ? quickStartModel(view, model) : null;
  const fetchModel = (item: LocalModelOption) =>
    void act(() => controller.installLocalModel(item.id, item.download_bytes));

  return (
    <div className="local-model">
      <div className="local-model-head">
        {choose ? (
          <p className="local-model-facts">Choose a model to download</p>
        ) : model && ready ? (
          <p className="local-model-ready" role="status">
            <Check size={14} aria-hidden /> {modelLabel(model)} is on this
            computer and ready.
          </p>
        ) : model ? (
          <p className="local-model-facts">{factLine(view, model)}</p>
        ) : (
          <p className="local-model-facts">
            <Cpu size={14} aria-hidden /> This computer has little room for a
            model ({view.computer}). A small one can still run, slowly.
          </p>
        )}
        {!choose && (
          <IconButton
            label="Choose another model"
            pressed={choosing}
            onClick={() => setChoosing((open) => !open)}
          >
            <SlidersHorizontal size={16} aria-hidden />
          </IconButton>
        )}
      </div>
      {model?.older && !ready && (
        <p className="local-model-note">{OLDER_NOTE}</p>
      )}
      {failure &&
        (folder ? (
          <p className="local-model-warning" role="alert">
            <TriangleAlert size={15} aria-hidden />
            <span>{failure}</span>
          </p>
        ) : (
          <p role="alert">{failure}</p>
        ))}
      {error && <p role="alert">{error}</p>}
      {(choose || choosing) && (
        <ModelChoices
          view={view}
          // Picking another: only the person's pick is selected; a downloaded one says so.
          selected={choose ? chosen : (model?.id ?? null)}
          onSelect={(id) => {
            setChosen(id);
            setChoosing(false);
          }}
        />
      )}
      {model && (ready ? onPick : true) && (
        <div className="actions">
          {ready ? (
            <Button
              disabled={busy}
              onClick={() => onPick?.(model.model_ref, modelLabel(model))}
            >
              Use {modelLabel(model)}
            </Button>
          ) : folder ? (
            <Link
              className={`button ${lead ? 'primary' : 'secondary'}`}
              to={
                folder === 'path_too_long_models'
                  ? '/settings/storage#downloads-location'
                  : '/settings/storage'
              }
            >
              <HardDrive size={16} aria-hidden /> Open Settings › Storage
            </Link>
          ) : (
            <>
              <Button
                variant={lead ? 'primary' : 'secondary'}
                disabled={busy || model.fit === 'too_big'}
                onClick={() => fetchModel(model)}
              >
                <Download size={16} aria-hidden /> Download{' '}
                {sizeWords(model.download_bytes)}
              </Button>
              {quick && (
                <Button
                  variant="ghost"
                  disabled={busy}
                  onClick={() => fetchModel(quick)}
                >
                  <Zap size={16} aria-hidden /> Quicker start:{' '}
                  {modelLabel(quick)} · {sizeWords(quick.download_bytes)}
                </Button>
              )}
            </>
          )}
        </div>
      )}
      {model && !ready && !folder && model.fit !== 'too_big' && (
        <p className="local-model-note">
          Takes {downloadTimeWords(model.download_bytes, speed)}{' '}
          {speed ? 'at your speed' : 'at 100 Mbit/s'}
          {quick &&
            `, or ${downloadTimeWords(quick.download_bytes, speed)} for the quicker start (smaller, for shorter tasks)`}
          . You can stop it and carry on later.
        </p>
      )}
    </div>
  );
}

function ModelChoices({
  view,
  selected,
  onSelect,
}: {
  view: LocalModelRuntimeView;
  selected: string | null;
  onSelect: (id: string) => void;
}) {
  return (
    <ul className="local-model-choices" aria-label="Models for this computer">
      {choiceModels(view).map((model: LocalModelOption) => (
        <li key={model.id}>
          <button
            type="button"
            className="local-model-choice"
            aria-pressed={model.id === selected}
            disabled={model.fit === 'too_big'}
            onClick={() => onSelect(model.id)}
          >
            <span className="local-model-choice-name">
              <strong>{modelLabel(model)}</strong>
              {model.id === view.recommended && <small>Recommended</small>}
            </span>
            <span className="local-model-choice-facts">
              <span className="local-model-fit" data-fit={model.fit}>
                {fitWords(model.fit, view.acceleration === 'metal')}
              </span>
              <span>
                {model.installed
                  ? 'Downloaded'
                  : `${sizeWords(model.download_bytes || model.size_bytes)} download`}
                {model.older ? ' · smaller, older generation' : ''}
              </span>
            </span>
          </button>
        </li>
      ))}
    </ul>
  );
}
