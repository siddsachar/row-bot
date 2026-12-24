import { Cloud, HardDrive, RotateCw, Search, Wrench } from 'lucide-react';
import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { usePlace, type PlaceWords } from '../../api/place';
import { useSmallServer } from '../../api/server-memory';
import type { DocumentRuntimeStatus, SettingsSnapshot } from '../../api/types';
import { humanizeToken } from '../../ui/format';
import {
  SEARCH_HEALTH_TONES,
  useSearchHealth,
  type SearchHealthRead,
} from '../knowledge/SearchHealth';
import { plural } from '../home/home-format';
import {
  SettingsAdvanced,
  SettingsGroup,
  SettingsItem,
  SettingsStatus,
  StatusLine,
} from './anatomy';
import {
  NumberSetting,
  ReviewedSettingsAction,
  SegmentedSetting,
  SelectSetting,
  SwitchSetting,
  type SettingsMutationIO,
} from './SettingsSnapshotPanels';

/** Where the search model is set: Settings › Models › Defaults (A1). */
export const SEARCH_MODEL_HREF = '/settings/models#search-model';

const HEALTH_ON_ROW = [
  'needs_key',
  'needs_rebuild',
  'index_failed',
  'catching_up',
];

// Every state an index or the search model reports, in words (B339); the server's ids never show.
const INDEX_WORDS: Record<DocumentRuntimeStatus['state'], string> = {
  current: 'Up to date',
  ready: 'Ready',
  stale: 'Needs a rebuild',
  partial: 'Partly built',
  missing: 'Not built yet',
  pending: 'Updating…',
  loading: 'Loading…',
  failed: 'Needs a rebuild',
  not_checked: 'Not checked',
  unavailable: "Couldn't be checked",
  inactive: 'Not in use',
  idle: 'Not loaded',
  cached: 'Downloaded',
};
// The search model is downloaded and loaded rather than built.
const MODEL_WORDS: Partial<Record<DocumentRuntimeStatus['state'], string>> = {
  missing: 'Not downloaded',
  partial: 'Partly downloaded',
  ready: 'Loaded',
  failed: "Couldn't load",
};
function healthWords(state: string, model = false) {
  const key = state as DocumentRuntimeStatus['state'];
  return (
    (model && MODEL_WORDS[key]) || INDEX_WORDS[key] || humanizeToken(state)
  );
}
const MODEL_LOADING_MS = 2000;
function modelFilesHelp({ state, detail }: { state: string; detail: string }) {
  const use =
    'Row-Bot uses them to search your documents and memories by meaning.';
  return state === 'missing'
    ? use
    : state === 'partial'
      ? `${use} ${detail}`
      : ['failed', 'unavailable'].includes(state)
        ? `${detail} Repair downloads the files again.`
        : state === 'loading'
          ? use
          : `${use} Repair downloads them again, if search stops working.`;
}
function healthTone(state: string): 'success' | 'warning' | undefined {
  return ['current', 'cached', 'ready', 'loaded'].includes(state)
    ? 'success'
    : ['unavailable', 'stale', 'partial', 'missing', 'failed'].includes(state)
      ? 'warning'
      : undefined;
}
const REBUILD_STATES = new Set(['stale', 'failed', 'partial']);

/** The cloud search model's company, from its id ("openai:…" → OpenAI). */
function cloudCompany(model: string) {
  const company = model.split(':')[0];
  return company === 'openai'
    ? 'OpenAI'
    : company === 'google'
      ? 'Google'
      : humanizeToken(company);
}

/**
 * What a new search model costs, asked before it's chosen: what's saved stays, but search by meaning has to be
 * rebuilt for it. Nothing saved, nothing to ask; a count that isn't known (null) asks without numbers.
 */
export function searchModelChangeQuestion({
  memories,
  documents,
  place,
  cloud,
}: {
  memories: number | null;
  documents: number | null;
  place: PlaceWords;
  /** The cloud model chosen, or none for a model on this computer. */
  cloud?: string;
}) {
  const saved =
    memories === null || documents === null
      ? 'saved memories and documents'
      : [
          memories ? plural(memories, 'memory', 'memories') : '',
          documents ? plural(documents, 'document') : '',
        ]
          .filter(Boolean)
          .join(' and ');
  const sent = cloud
    ? `Your documents and memories will be sent to ${cloudCompany(cloud)} to be indexed. `
    : '';
  if (!saved) return sent && `${sent}Change it?`;
  const where = cloud ? `by ${cloudCompany(cloud)}` : place.on;
  return `${sent}Search for your ${saved} has to be rebuilt with the new model, ${where}. Until then they're found by their words. Change it?`;
}

type SearchModelProps = {
  snapshot: SettingsSnapshot['documents'];
  /** How many memories are saved, for the question a new model asks; null when unknown. */
  memories: number | null;
  mutation: SettingsMutationIO;
  /** Whether search works, as Knowledge says it. */
  readHealth?: SearchHealthRead;
};

/**
 * Settings › Models › Defaults › Search model: the model that finds memories and documents by meaning (A1).
 * `row` is its rows in Defaults; `advanced` is the index health under them, collapsed.
 */
export default function SearchModelSetting({
  snapshot,
  memories,
  mutation,
  part,
  readHealth,
}: SearchModelProps & { part: 'row' | 'advanced' }) {
  const embedding = snapshot.embedding;
  const place = usePlace();
  // A small server (U8): suggest giving the search model's memory back between searches.
  const small = useSmallServer();
  const [provider, setProvider] = useState(() =>
    mutation.drafts.has(mutation.page, 'embedding.provider')
      ? String(mutation.drafts.read(mutation.page, 'embedding.provider'))
      : embedding.provider,
  );
  useEffect(() => {
    if (!mutation.drafts.has(mutation.page, 'embedding.provider'))
      setProvider(embedding.provider);
  }, [embedding.provider, mutation.drafts, mutation.page]);
  // Its files are on their way (Download or Repair).
  const [fetching, setFetching] = useState(false);
  const [needsModel, setNeedsModel] = useState(false);
  const health = useSearchHealth(
    part === 'row' ? readHealth : undefined,
    mutation.revision,
  );
  // It loads in the background, after a download too: the page follows it (once, from the row).
  const loading = part === 'row' && snapshot.local_runtime?.state === 'loading';
  const { refreshSnapshot, onSnapshot } = mutation;
  useEffect(() => {
    if (!loading || !refreshSnapshot) return;
    const timer = window.setInterval(
      () => void refreshSnapshot().then(onSnapshot, () => undefined),
      MODEL_LOADING_MS,
    );
    return () => window.clearInterval(timer);
    // Once for each load, not for each new snapshot's callbacks.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loading]);
  if (snapshot.availability !== 'available')
    return part === 'row' ? (
      <SettingsItem
        label="Search model"
        help="Finds your memories and documents."
        icon={<Search size={16} aria-hidden />}
        tone="6"
        anchor="search-model"
        status={
          <StatusLine tone="warning">Search settings unavailable</StatusLine>
        }
      />
    ) : null;
  const vectors = snapshot.document_vectors ?? {
    state: 'unavailable',
    detail: "Row-Bot couldn't read the document index.",
  };
  const localRuntime = snapshot.local_runtime ?? {
    state: 'unavailable',
    detail: "Row-Bot couldn't check the search model.",
  };
  const memoryIndex = snapshot.memory_index ?? {
    state: 'unavailable',
    detail: "Row-Bot couldn't read the memory index.",
  };
  const local = provider === 'local';
  // Searching needs the search model on this computer. Partly downloaded (a download that stopped) is the same,
  // and Download finishes it.
  const modelMissing = ['missing', 'partial'].includes(localRuntime.state);
  const modelFailed = ['failed', 'unavailable'].includes(localRuntime.state);
  // A model to download or mend comes first, right under its row, and stays there while it loads; a healthy
  // one's files are under Search index.
  if (local && (modelMissing || modelFailed) && !needsModel)
    setNeedsModel(true);
  const ask = (cloud?: string) =>
    searchModelChangeQuestion({
      memories,
      documents: snapshot.indexed_documents ?? null,
      place,
      cloud,
    });
  const modelFiles = (
    <SettingsItem
      label="Search model files"
      anchor="search-model-files"
      help={modelFilesHelp(localRuntime)}
      bind={false}
      sub={part === 'row'}
      status={
        fetching ? undefined : (
          <StatusLine tone={healthTone(localRuntime.state)}>
            {healthWords(localRuntime.state, true)}
          </StatusLine>
        )
      }
      control={
        // What fits its state: it loads by itself, and while its files download there's only their progress.
        modelMissing ? (
          <ReviewedSettingsAction
            mutation={mutation}
            // Another model has another size.
            key={`download ${embedding.local_model}`}
            field="local_model.download"
            label="download search model"
            text="Download"
            busyText="Downloading…"
            showSize
            description="Download the search model's files."
            presentation="button"
            onRunning={setFetching}
          />
        ) : localRuntime.state === 'loading' ? undefined : (
          <>
            {modelFailed && !fetching && (
              <ReviewedSettingsAction
                mutation={mutation}
                field="local_model.retry"
                label="retry loading the search model"
                text="Retry"
                busyText="Loading…"
                icon={<RotateCw size={16} aria-hidden />}
                description="Load the search model again from its files."
                presentation="button"
              />
            )}
            <ReviewedSettingsAction
              mutation={mutation}
              key={`repair ${embedding.local_model}`}
              field="local_model.repair"
              label="repair search model"
              text="Repair"
              busyText="Downloading…"
              showSize
              icon={<Wrench size={16} aria-hidden />}
              description="Download the search model's files again."
              presentation="button"
              onRunning={setFetching}
            />
          </>
        )
      }
    />
  );
  if (part === 'advanced') {
    const attention = [vectors.state, memoryIndex.state].some((state) =>
      REBUILD_STATES.has(state),
    );
    return (
      <SettingsAdvanced
        summary="Search index"
        anchor="search-index"
        meta="Memory and document index, rebuild, repair the model"
        // An index to rebuild is shown, not hidden.
        defaultOpen={attention}
      >
        <SettingsGroup label="Search index health and maintenance">
          <NumberSetting
            mutation={mutation}
            field="embedding.dimension"
            label="Index size"
            hint="Leave it on Automatic unless the search model needs a fixed number of dimensions."
            value={embedding.dimension}
            min={1}
            max={65536}
            optional
          />
          <SettingsItem
            label="Memory index"
            anchor="memory-index"
            help={memoryIndex.detail}
            bind={false}
            status={
              local ? (
                <StatusLine tone={healthTone(memoryIndex.state)}>
                  {/* Built or not, it can't be searched by meaning until the model is back. */}
                  {modelMissing
                    ? 'Needs its search model'
                    : healthWords(memoryIndex.state)}
                </StatusLine>
              ) : undefined
            }
            control={
              // Without the search model's files a rebuild can't work: downloading it is what helps.
              local && modelMissing ? (
                <ReviewedSettingsAction
                  mutation={mutation}
                  key={`memory download ${embedding.local_model}`}
                  field="local_model.download"
                  label="download search model for memories"
                  text="Download"
                  busyText="Downloading…"
                  description="Download the search model's files. Memories saved meanwhile are added to search afterwards."
                  presentation="button"
                  onRunning={setFetching}
                />
              ) : (
                <ReviewedSettingsAction
                  mutation={mutation}
                  field="memory_index.rebuild"
                  label="Rebuild memory index"
                  text="Rebuild"
                  description="Recreate the local memory vector index with the saved embedding configuration."
                  presentation="button"
                />
              )
            }
          />
          <SettingsItem
            label="Document index"
            anchor="document-index"
            help={vectors.detail}
            bind={false}
            status={
              <StatusLine tone={healthTone(vectors.state)}>
                {healthWords(vectors.state)}
              </StatusLine>
            }
            control={
              <ReviewedSettingsAction
                mutation={mutation}
                field="vectors.rebuild"
                label="Rebuild document index"
                text="Rebuild"
                description="Indexes the documents already added again, with the current search model."
                presentation="button"
              />
            }
          />
          {local && !needsModel && modelFiles}
        </SettingsGroup>
      </SettingsAdvanced>
    );
  }
  const icon = <Search size={16} aria-hidden />;
  // What the model itself doesn't show: a key it needs, an index to rebuild, memories that wait.
  const searchLine =
    health && HEALTH_ON_ROW.includes(health.state)
      ? {
          status: (
            <StatusLine
              tone={SEARCH_HEALTH_TONES[health.state]}
              action={
                health.action && (
                  <Link className="settings-link" to={health.action.href}>
                    {health.action.label}
                  </Link>
                )
              }
            >
              {health.line}
            </StatusLine>
          ),
        }
      : undefined;
  const modelStatus = needsModel
    ? undefined // The files row below says it, with its button.
    : (searchLine ?? {
        status: (
          <StatusLine tone={healthTone(localRuntime.state)}>
            {healthWords(localRuntime.state, true)}
          </StatusLine>
        ),
      });
  return (
    <>
      {local ? (
        <SelectSetting
          key="local-embedding-model"
          mutation={mutation}
          field="embedding.local_model"
          anchor="search-model"
          className="settings-search-model-select settings-picker-select"
          label="Search model"
          hint="Finds your memories and documents."
          value={embedding.local_model}
          options={embedding.local_options}
          confirm={(next) => (next === embedding.local_model ? '' : ask())}
          savedMessage={(next) =>
            `Search model is now ${
              embedding.local_options.find((option) => option.value === next)
                ?.label ?? String(next)
            }`
          }
          row={{ icon, tone: '6', ...modelStatus }}
        />
      ) : (
        <SelectSetting
          key="cloud-embedding-model"
          mutation={mutation}
          field="embedding.cloud_model"
          anchor="search-model"
          className="settings-search-model-select settings-picker-select"
          label="Search model"
          hint="Finds your memories and documents."
          value={embedding.cloud_model}
          options={embedding.cloud_options}
          confirm={(next) =>
            next === embedding.cloud_model ? '' : ask(String(next))
          }
          savedMessage={(next) =>
            `Search model is now ${
              embedding.cloud_options.find((option) => option.value === next)
                ?.label ?? String(next)
            }`
          }
          row={{ icon, tone: '6', ...searchLine }}
        />
      )}
      {local && needsModel && modelFiles}
      <SegmentedSetting
        mutation={mutation}
        field="embedding.provider"
        label="Search runs"
        hint={
          local
            ? `Indexing and searching happen ${place.on}, and nothing is sent to do them. Cloud sends the text of your documents and memories to the search model’s provider to index them.`
            : 'In the cloud, the text of your documents and memories goes to the search model’s provider to be indexed.'
        }
        value={embedding.provider}
        onDraftChange={setProvider}
        savedMessage={(next) =>
          next === 'cloud'
            ? 'Search now runs in the cloud'
            : `Search now runs ${place.onAgain}`
        }
        confirm={(next) =>
          next === embedding.provider
            ? ''
            : ask(next === 'cloud' ? embedding.cloud_model : undefined)
        }
        options={[
          {
            value: 'local',
            label: place.label,
            icon: <HardDrive size={14} aria-hidden />,
          },
          {
            value: 'cloud',
            label: 'Cloud',
            icon: <Cloud size={14} aria-hidden />,
          },
        ]}
        row={{ sub: true }}
      />
      <SwitchSetting
        mutation={mutation}
        field="embedding.auto_unload"
        label="Free memory when idle"
        hint="Unloads the search model after a few minutes."
        value={embedding.auto_unload}
        row={{
          sub: true,
          ...(small && local && !embedding.auto_unload
            ? {
                status: (
                  <span className="status-chip">
                    Suggested on a {small} server
                  </span>
                ),
              }
            : {}),
        }}
      />
    </>
  );
}

/**
 * Where Documents' search settings went: one row that says how search is and opens Models › Search model,
 * under Documents' own status line (documents searchable, or the model to download first).
 */
export function SearchModelMoved({
  snapshot,
}: {
  snapshot: SettingsSnapshot['documents'];
}) {
  const place = usePlace();
  if (snapshot.availability !== 'available') return null;
  const local = snapshot.embedding.provider === 'local';
  const runtime = snapshot.local_runtime ?? {
    state: 'unavailable',
    detail: "Row-Bot couldn't check the search model.",
  };
  const vectors = snapshot.document_vectors ?? {
    state: 'unavailable',
    detail: "Row-Bot couldn't read the document index.",
  };
  const modelMissing = local && ['missing', 'partial'].includes(runtime.state);
  return (
    <>
      <SettingsStatus
        tone={
          vectors.state === 'current' && !modelMissing ? 'success' : 'warning'
        }
        more={[
          vectors.state === 'current'
            ? ''
            : `search index ${healthWords(vectors.state).toLowerCase()}`,
          local ? `search runs on ${place.name}` : 'search runs in the cloud',
        ]}
      >
        {modelMissing
          ? runtime.state === 'partial'
            ? 'Finish downloading the search model to search documents'
            : 'Download the search model to search documents'
          : snapshot.indexed_documents == null
            ? 'Indexed count unavailable'
            : `${snapshot.indexed_documents.toLocaleString()} searchable`}
      </SettingsStatus>
      <SettingsGroup title="Search">
        <SettingsItem
          label="Search model"
          help="Finds your documents and memories. It's set with your other models."
          icon={<Search size={16} aria-hidden />}
          tone="6"
          status={
            local ? (
              <StatusLine tone={healthTone(runtime.state)}>
                {healthWords(runtime.state, true)}
              </StatusLine>
            ) : undefined
          }
          control={
            <Link className="settings-link" to={SEARCH_MODEL_HREF}>
              Open in Models
            </Link>
          }
          bind={false}
        />
      </SettingsGroup>
    </>
  );
}
