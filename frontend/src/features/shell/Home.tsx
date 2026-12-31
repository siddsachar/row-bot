import {
  Suspense,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import type { AttentionProblem, PanelDescriptor } from '../../api/types';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { HomeBoard } from './surfaces/HomeBoard';
import {
  Activity,
  Brain,
  ChevronLeft,
  GitBranch,
  GraduationCap,
  LayoutGrid,
  Lightbulb,
} from 'lucide-react';
import { clientError } from '../../api/errors';
import type {
  KnowledgeGraphSnapshot,
  MonitorSnapshot,
  OnboardingSnapshot,
  TaskSummaryPage,
} from '../../api/types';
import { useClientState, useRuntime } from '../../runtime';
import { useLiveUpdate } from '../../live';
import { Button, Skeleton, Tabs } from '../../ui/primitives';
import { useOverlay } from '../../ui/overlays';
import type { EarlierVersionService } from '../home/EarlierVersion';
import {
  unaskedChangesIO,
  type UnaskedChangesService,
} from '../knowledge/UnaskedChanges';
import type {
  KnowledgeDreamState,
  KnowledgeMemoryQuery,
  KnowledgeView,
} from '../home/KnowledgeHome';
import { VaultLeaves } from '../knowledge/vault-leaves';
import type { KnowledgeLifecycleAction } from '../home/KnowledgeReview';
import type { BackgroundProcessesIo } from '../home/BackgroundProcesses';
import OverviewHome from '../home/OverviewHome';
import PhoneNotificationsOffer from '../home/PhoneNotificationsOffer';
import { BuddyPortrait } from '../buddy/BuddySurface';
import { AppLink } from '../../ui/app-link';
import { OnYourComputer, usePhone } from '../../ui/on-your-computer';
import { PhonePlace } from './PhonePlace';
import '../../ui/styles/phone-home.css';
import ForYou from '../proactive/ForYou';
import ResourceSetup from './ResourceSetup';
import { setupDeferred, setupDone } from './setup-later';
import { loadedPage } from './loaded-page';
import { saveProblem, useSaveFile } from './save-file';
import KnowledgeEditorDialog from '../knowledge/KnowledgeEditorDialog';
import MemoryImportDialog from '../knowledge/MemoryImportDialog';
import { memoryImportIO } from '../knowledge/memory-import-io';
import MemoryReviewDialog, {
  MemoryReview,
} from '../knowledge/MemoryReviewDialog';
import { memoryReviewIO } from '../knowledge/memory-review-io';
import {
  KNOWLEDGE_DOCUMENTS_HREF,
  SEARCH_MODEL_HREF,
} from '../knowledge/document-words';
import SearchHealth from '../knowledge/SearchHealth';
import { useKnowledgeGlance } from '../knowledge/knowledge-glance';
import { holdsEverything } from '../home/knowledge-scope';
import { neverUsed, type HomeVoice } from './new-chat';
import { useAttention } from './needs';
import { LEARNING_VIEWS, type LearningView } from '../learning/learning-views';
import { learningTabShown, useLearning } from '../learning/learning-state';
import { LearningIntro } from '../learning/LearningIntro';
import { useProjects } from '../projects/projects-store';
import { readFirst } from '../../api/read-place';

// Home opens on Overview; the code of its other tabs comes right after it.
const TaskLibrary = loadedPage(() => import('../tasks/TaskLibrary'));
const KnowledgeHome = loadedPage(() => import('../home/KnowledgeHome'));
const MonitorHome = loadedPage(() => import('../home/MonitorHome'));
const InsightsHome = loadedPage(() => import('../home/InsightsHome'));
const LearningHome = loadedPage(() => import('../learning/LearningHome'));

const TAB_PARTS: Record<string, { load(): Promise<unknown>; here(): boolean }> =
  {
    workflows: TaskLibrary,
    knowledge: KnowledgeHome,
    monitor: MonitorHome,
    insights: InsightsHome,
    learning: LearningHome,
  };

/** The code of the tab a link opens Home on, loaded while the window starts. */
export async function loadHomeTab(tab: string | null): Promise<void> {
  await TAB_PARTS[tab?.toLowerCase() ?? '']?.load().catch(() => undefined);
}

/** The tab to show: the one asked for once its code is here, till then the last. */
function useLoadedTab(asked: string): string {
  const [shown, setShown] = useState(asked);
  const here = TAB_PARTS[asked]?.here() ?? true;
  if (here && shown !== asked) setShown(asked);
  useEffect(() => {
    if (here) return;
    let left = false;
    // One that can't load says so in its place.
    void loadHomeTab(asked).then(() => {
      if (!left) setShown(asked);
    });
    return () => {
      left = true;
    };
  }, [asked, here]);
  return here ? asked : shown;
}

const homeTabs = [
  'overview',
  'workflows',
  'knowledge',
  'monitor',
  'insights',
  'learning',
];
/** Knowledge's views a link can open (`?tab=knowledge&view=…`). */
const KNOWLEDGE_VIEWS: readonly KnowledgeView[] = [
  'graph',
  'list',
  'documents',
  'review',
  'activity',
];
/** Snapshots read in the last few seconds are reused when switching tabs. */
const REUSE_MS = 20_000;
// The knowledge graph opens with every memory up to 2,000 (a phone draws that
// in well under a second) and "Show all" reads up to the server's 5,000 (B251).
const GRAPH_DEFAULT_LIMIT = 2000;
const GRAPH_ALL_LIMIT = 5000;
const NO_PROBLEMS: AttentionProblem[] = [];
/** The connections whose Row-Bot was set up when Home first asked: it draws at once from then on. */
const setUp = new WeakMap<object, string>();

export default function Home({
  onAsk,
  asking = false,
  takesTyped = false,
  onPanel,
}: {
  /** Start a new chat from Overview's Ask box (the shell's New chat owner). */
  onAsk?: (text: string, options?: { send: false; voice?: HomeVoice }) => void;
  /** A new chat is being made. */
  asking?: boolean;
  /** That chat gets what is written here meanwhile, and a press on Send with it. */
  takesTyped?: boolean;
  /** Show a resource's panel: a new design or code folder opens there. */
  onPanel?: (panel: PanelDescriptor, options?: { wide?: boolean }) => void;
} = {}) {
  const state = useClientState('conversations', 'status', 'handshake');
  const { controller, knowledgeOwner, platform, taskEditSessions } =
    useRuntime();
  // A chat started and never used has nothing to continue.
  const usedConversations = useMemo(
    () => state.conversations.filter((row) => !neverUsed(row)),
    [state.conversations],
  );
  const overlay = useOverlay();
  const saveFile = useSaveFile();
  const exporting = useRef(false);
  const navigate = useNavigate();
  // A phone has no Home sub-tabs (D2): each still opens from its address.
  const phone = usePhone();
  const processes = useMemo<BackgroundProcessesIo>(
    () => ({
      load: (conversation, signal) =>
        controller.backgroundProcesses(conversation, signal),
      output: (process, after, limit, signal) =>
        controller.backgroundProcessOutput(process, after, limit, signal),
      stop: (process) => controller.stopBackgroundProcess(process),
      openConversation: (conversation) =>
        navigate(`/conversations/${encodeURIComponent(conversation)}`),
      openLearning: () => navigate('/?tab=learning&view=model'),
    }),
    [controller, navigate],
  );
  const [search, setSearch] = useSearchParams();
  // Learning's tab shows only while Learning is on (D23), and at once while a slow first read of it answers.
  const learning = useLearning();
  const learningTab = learningTabShown(learning);
  // One first-run note at a time: Learning's, then Proactive's once it is closed.
  const learningIntroOpen = learning?.snapshot
    ? learning.snapshot.introduce
    : Boolean(learning && !learning.error);
  const tabs = learningTab
    ? homeTabs
    : homeTabs.filter((item) => item !== 'learning');
  const requestedTab = search.get('tab')?.toLowerCase() ?? '';
  const tab = useLoadedTab(
    tabs.includes(requestedTab) ? requestedTab : 'overview',
  );
  const requestedView = search.get('view') ?? '';
  const memoryProject = search.get('project') ?? '';
  // A link may open Knowledge on one view (?tab=knowledge&view=review).
  const knowledgeView = KNOWLEDGE_VIEWS.find(
    (item) => tab === 'knowledge' && item === requestedView,
  );
  const knowledgeDocument =
    (tab === 'knowledge' && search.get('doc')) || undefined;
  // One memory a link opens (For you's Open memory); used up once it is open.
  const knowledgeMemory =
    (tab === 'knowledge' && search.get('memory')) || undefined;
  const memoryOpened = () =>
    setSearch(
      (current) => {
        const next = new URLSearchParams(current);
        next.delete('memory');
        return next;
      },
      { replace: true },
    );
  const showDocument = (id: string | null) =>
    setSearch(
      (current) => {
        const next = new URLSearchParams(current);
        if (id) next.set('doc', id);
        else next.delete('doc');
        return next;
      },
      { replace: !id },
    );
  const projects = useProjects(tab === 'knowledge');
  const projectNames = useMemo(
    () =>
      Object.fromEntries(
        [...projects.projects, ...projects.archived].map((item) => [
          item.id,
          item.name,
        ]),
      ),
    [projects.projects, projects.archived],
  );
  const learningView: LearningView =
    LEARNING_VIEWS.find((item) => item.value === requestedView)?.value ??
    'overview';
  const [knowledge, setKnowledge] = useState<KnowledgeGraphSnapshot | null>(
    null,
  );
  const [knowledgeLoading, setKnowledgeLoading] = useState(false);
  const [knowledgeError, setKnowledgeError] = useState('');
  const [knowledgeReload, setKnowledgeReload] = useState(0);
  const [graphLimit, setGraphLimit] = useState(GRAPH_DEFAULT_LIMIT);
  // Once every memory is loaded, a scope only hides some of them. Past the
  // limit it is read on its own, so none of its memories is cut for another's.
  const [memoryScope, setMemoryScope] = useState(memoryProject);
  const readScope = knowledge && holdsEverything(knowledge) ? '' : memoryScope;
  const [importing, setImporting] = useState(false);
  const importIO = useMemo(() => memoryImportIO(controller), [controller]);
  // What a kept copy says more of a memory (U50); a change shows in the lists.
  const earlierMemory = useMemo<EarlierVersionService>(
    () => ({
      read: controller.knowledgeEarlierText,
      change: async (id, body) => {
        const result = await controller.changeKnowledgeEarlierText(id, body);
        if (result.status === 'added' || result.status === 'undone')
          setKnowledgeReload((value) => value + 1);
        return result;
      },
    }),
    [controller],
  );
  // What a chat's update changed unasked (U92), put back here.
  const unaskedMemory = useMemo<UnaskedChangesService>(() => {
    const io = unaskedChangesIO(controller);
    return {
      ...io,
      change: async (id, body) => {
        const result = await io.change(id, body);
        if (result.status === 'put_back' || result.status === 'undone')
          setKnowledgeReload((value) => value + 1);
        return result;
      },
    };
  }, [controller]);
  // Review memory: the whole memory, or one import's (from its done step).
  const [reviewing, setReviewing] = useState<{ importBatch?: string } | null>(
    null,
  );
  const reviewIO = useMemo(() => memoryReviewIO(controller), [controller]);
  const knowledgeRead = useRef({ at: 0, key: '' });
  const [monitor, setMonitor] = useState<MonitorSnapshot | null>(null);
  const [monitorLoading, setMonitorLoading] = useState(false);
  const [monitorError, setMonitorError] = useState('');
  const [monitorReload, setMonitorReload] = useState(0);
  const [startupWarnings, setStartupWarnings] = useState<string[]>([]);
  const monitorRead = useRef({ at: 0, key: '' });
  // What Monitor lists as needing the person changed (a failed run, a
  // notice; B407): read it again at once, at most once a second, without the
  // loading state.
  const liveMonitor = useRef({ at: 0, timer: 0, quiet: false });
  useLiveUpdate(['monitor'], () => {
    const pending = liveMonitor.current;
    if (pending.timer) return;
    pending.timer = window.setTimeout(
      () => {
        pending.timer = 0;
        pending.at = Date.now();
        pending.quiet = true;
        setMonitorReload((value) => value + 1);
      },
      Math.max(0, pending.at + 1000 - Date.now()),
    );
  });
  useEffect(() => () => window.clearTimeout(liveMonitor.current.timer), []);
  const identity =
    state.status === 'ready' && state.handshake
      ? `${state.handshake.instance_id}:${state.handshake.client_session_id}`
      : null;
  const [setup, setSetup] = useState<OnboardingSnapshot | null>(null);
  // Until a default model exists, opening Row-Bot opens Setup (decision 10).
  // Only the plain Home address does: a deep link, a Home tab or "Set up
  // later" always lands where it points, on phones and remote devices too.
  const gated = !requestedTab && !setupDeferred(state.handshake?.instance_id);
  const [gateChecked, setGateChecked] = useState(
    !gated || (identity !== null && setUp.get(controller) === identity),
  );
  const [setupDismissError, setSetupDismissError] = useState('');
  const [cleanUpWaiting, setCleanUpWaiting] = useState(false);
  const [dreamState, setDreamState] = useState<KnowledgeDreamState>({
    available: false,
    enabled: false,
    state: 'idle',
    message: '',
  });
  // What the sidebar's indicator counts, listed first in Monitor (rows 12,
  // 13): the sidebar's own shared read, not a second one.
  const loadAttention = identity ? controller.attention : undefined;
  // Home's Ask box offers dictation and Talk where this host has them (D3, V7).
  const [voice, setVoice] = useState<{ dictate: boolean; talk: boolean }>();
  useEffect(() => {
    if (!identity || tab !== 'overview') return;
    const abort = new AbortController();
    controller.dictationCapability(abort.signal).then(
      (value) => {
        if (!abort.signal.aborted)
          setVoice({
            dictate: value.browser_dictation_available,
            talk: Boolean(value.talk_available || value.realtime_available),
          });
      },
      () => undefined,
    );
    return () => abort.abort();
  }, [controller, identity, tab]);
  // A phone's Home says how much Knowledge holds and when its search needs the
  // person, once its first screen is up. What it said last shows meanwhile.
  const glance = useKnowledgeGlance(
    phone && tab === 'overview' ? identity : null,
    knowledgeReload,
  );
  const { value: attention, refresh: refreshAttention } =
    useAttention(loadAttention);
  const reloadMonitor = () => {
    setMonitorReload((value) => value + 1);
    refreshAttention();
  };
  const chooseTab = (next: string, extra: Record<string, string> = {}) =>
    setSearch({ tab: next, ...extra });
  async function dismissSetupReminder() {
    if (!setup?.setup_complete) return;
    try {
      const receipt = await controller.onboardingCommand({
        command_id: crypto.randomUUID(),
        expected_revision: setup.revision,
        action: 'dismiss_home',
        profile: [],
        step: '',
      });
      setSetup(receipt.snapshot);
      setSetupDismissError('');
    } catch {
      setSetupDismissError(
        'Could not hide the setup reminder. Refresh this page and try again.',
      );
    }
  }
  useEffect(() => {
    if (!identity) return;
    const abort = new AbortController();
    // Home draws nothing before the first answer; from then on it is read behind Home.
    const signal = gateChecked ? abort.signal : readFirst(abort.signal);
    controller.onboarding(signal).then(
      (value) => {
        if (value) setSetup(value);
        if (value?.needs_model) setUp.delete(controller);
        else if (value) {
          setUp.set(controller, identity);
          setupDone();
        }
        if (value?.needs_model && gated) navigate('/setup', { replace: true });
        else setGateChecked(true);
      },
      () => {
        if (!abort.signal.aborted) setGateChecked(true);
      },
    );
    return () => abort.abort();
    // The gate is decided once per connection, from the address it opened on.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [controller, identity]);
  useEffect(() => {
    if (tab !== 'knowledge' || !identity) return;
    const key = `${identity}:${knowledgeReload}:${graphLimit}:${readScope}`;
    if (
      knowledgeRead.current.key === key &&
      Date.now() - knowledgeRead.current.at < REUSE_MS
    ) {
      // Back on the scope that is loaded, before another one's read ended.
      setKnowledgeLoading(false);
      setKnowledgeError('');
      return;
    }
    const abort = new AbortController();
    setKnowledgeLoading(true);
    setKnowledgeError('');
    controller.knowledgeGraph(graphLimit, abort.signal, readScope).then(
      (value) => {
        knowledgeRead.current = { at: Date.now(), key };
        setKnowledge(value);
        setKnowledgeLoading(false);
      },
      (cause: unknown) => {
        if (abort.signal.aborted) return;
        setKnowledgeError(clientError(cause).message);
        setKnowledgeLoading(false);
      },
    );
    return () => abort.abort();
  }, [controller, graphLimit, identity, knowledgeReload, readScope, tab]);
  useEffect(() => {
    // A phone reads it only for Knowledge's Dream Cycle: its Home lists nothing
    // from Monitor (its Today and Monitor stay on the computer).
    const reads = phone ? ['knowledge'] : ['overview', 'monitor', 'knowledge'];
    if (!reads.includes(tab) || !identity) return;
    const key = `${identity}:${monitorReload}`;
    if (
      monitorRead.current.key === key &&
      Date.now() - monitorRead.current.at < REUSE_MS
    )
      return;
    const abort = new AbortController();
    if (!liveMonitor.current.quiet) setMonitorLoading(true);
    liveMonitor.current.quiet = false;
    setMonitorError('');
    // Start-up warnings are listed in Monitor as well as shown once.
    controller.notices(abort.signal).then(
      (page) => {
        if (!abort.signal.aborted) setStartupWarnings(page.startup_warnings);
      },
      () => undefined,
    );
    controller.monitorSnapshot(abort.signal).then(
      (value) => {
        monitorRead.current = { at: Date.now(), key };
        setMonitor(value);
        // A refresh updates availability; the outcome of a run started
        // here stays until the next run.
        setDreamState((current) => ({
          ...current,
          available: value.dream.availability === 'available',
          enabled: value.dream.enabled,
        }));
        setMonitorLoading(false);
      },
      (cause: unknown) => {
        if (abort.signal.aborted) return;
        setMonitorError(clientError(cause).message);
        setMonitorLoading(false);
      },
    );
    return () => abort.abort();
  }, [controller, identity, monitorReload, phone, tab]);

  const loadKnowledgeDetail = useCallback(
    (id: string) => controller.knowledgeEntityDetail(id),
    [controller],
  );
  // The whole saved library (search, the review queue), not only the map.
  const listMemories = useCallback(
    (query: KnowledgeMemoryQuery, cursor?: string, signal?: AbortSignal) =>
      controller.knowledgeEntities(
        query.query ?? '',
        query.entityType,
        query.status,
        query.source,
        undefined,
        cursor,
        signal,
        query.project,
      ),
    [controller],
  );
  const loadLogs = useCallback(
    (signal?: AbortSignal) => controller.monitorLogs(200, signal),
    [controller],
  );
  // The last result of every Monitor check, kept by the server (B252).
  const loadHealth = useCallback(
    (signal?: AbortSignal) => controller.systemHealth(signal),
    [controller],
  );
  const refreshConversation = useCallback(
    (id: string, signal: AbortSignal) =>
      controller.refreshListedConversation(id, signal),
    [controller],
  );
  // One workflow read shared by Overview and Monitor for a short while.
  const tasksRead = useRef<{
    at: number;
    key: string;
    value: Promise<TaskSummaryPage>;
  } | null>(null);
  const loadTasks = useCallback(
    // Shared by several readers, so one leaving never aborts the read.
    () => {
      const key = identity ?? '';
      const cached = tasksRead.current;
      if (cached && cached.key === key && Date.now() - cached.at < REUSE_MS)
        return cached.value;
      const value = controller.savedTasks();
      tasksRead.current = { at: Date.now(), key, value };
      value.catch(() => {
        if (tasksRead.current?.value === value) tasksRead.current = null;
      });
      return value;
    },
    [controller, identity],
  );
  // A run started or ended: the next workflow read is fresh (B407).
  useLiveUpdate(['runs'], () => {
    tasksRead.current = null;
  });
  /** A new design or code folder: set up in a new chat, like its + menu. */
  const newResource = (kind: 'artifact' | 'workspace') =>
    onPanel &&
    overlay.open({
      title: kind === 'artifact' ? 'New design' : 'New code folder',
      description: 'Row-Bot opens it in a new chat.',
      content: (
        <ResourceSetup
          conversationId={null}
          onPanel={onPanel}
          initialEntry={{ kind, mode: 'create' }}
        />
      ),
    });

  async function dream() {
    if (!monitor) return;
    setDreamState((value) => ({
      ...value,
      state: 'reviewing',
      message: 'Checking the current Dream Cycle effects…',
      summary: '',
    }));
    let review;
    try {
      review = await controller.reviewDreamRun({
        snapshot_revision: monitor.dream_revision,
      });
    } catch (cause) {
      setDreamState((value) => ({
        ...value,
        state: 'error',
        message: clientError(cause).message,
      }));
      return;
    }
    overlay.open({
      kind: 'alert',
      title: 'Run Dream Cycle now?',
      description:
        'This can merge and enrich saved knowledge and add inferred connections. The reviewed effects are bound to the current snapshot.',
      confirmLabel: 'Run Dream Cycle',
      onConfirm: () => {
        setDreamState((value) => ({
          ...value,
          state: 'running',
          message: 'Dream Cycle is running…',
        }));
        const commandId = crypto.randomUUID();
        void controller
          .executeDreamRun({
            command_id: commandId,
            client_session_id: state.handshake!.client_session_id,
            type: 'dream.run',
            payload: {
              snapshot_revision: review.snapshot_revision,
              action_digest: review.action_digest,
              review_id: review.review_id,
            },
          })
          .then(
            (receipt) => {
              setDreamState((value) => ({
                ...value,
                state: receipt.status === 'completed' ? 'success' : 'error',
                message:
                  receipt.status === 'completed'
                    ? 'Dream Cycle completed.'
                    : 'Dream Cycle completed with errors.',
                summary: receipt.summary,
              }));
              setKnowledgeReload((value) => value + 1);
              setMonitorReload((value) => value + 1);
            },
            (cause: unknown) => {
              setDreamState((value) => ({
                ...value,
                state: 'error',
                message: clientError(cause).message,
              }));
            },
          );
      },
    });
    setDreamState((value) => ({ ...value, state: 'idle', message: '' }));
  }

  const openConversation = (id: string) => {
    void controller.askForConversation(id);
    navigate(`/conversations/${encodeURIComponent(id)}`);
  };
  /** Open the memory in the editor, then its relations and replacement. */
  const mergeMemory = (id: string) => {
    const owner = knowledgeOwner?.get();
    if (!owner) return;
    owner.open(id);
    let tries = 0;
    const attempt = () => {
      try {
        owner.openRelations();
      } catch {
        return;
      }
      if (!owner.relations() && tries++ < 25) window.setTimeout(attempt, 200);
    };
    attempt();
  };
  /**
   * Review the deletion of one memory or up to 100 at their current
   * revisions, confirm it, then delete them.
   */
  const deleteMemories = async (
    memories: { id: string; subject: string }[],
  ) => {
    const one = memories.length === 1 ? memories[0] : null;
    let review;
    try {
      const [catalog, ...details] = await Promise.all([
        controller.savedEntities(),
        ...memories.map((memory) =>
          controller.knowledgeEntityDetail(memory.id),
        ),
      ]);
      review = await controller.reviewKnowledgeMaintenance({
        action: one ? 'knowledge.delete' : 'knowledge.delete.bulk',
        catalog_revision: catalog.revision,
        targets: memories.map((memory, index) => ({
          entity_id: memory.id,
          revision: details[index].revision,
        })),
      });
    } catch (cause) {
      overlay.notify(
        `Could not prepare the deletion: ${clientError(cause).message}`,
      );
      return false;
    }
    return new Promise<boolean>((resolve) => {
      overlay.open({
        kind: 'alert',
        title: one
          ? `Delete '${one.subject}'?`
          : `Delete ${memories.length} memories?`,
        description: one
          ? 'This permanently removes the memory, its connections and its search entries. It cannot be undone.'
          : 'This permanently removes these memories, their connections and their search entries. It cannot be undone.',
        content: review.vault ? (
          <div className="stack">
            <VaultLeaves leaves={review.vault} gone="deleted" />
          </div>
        ) : undefined,
        confirmLabel: one
          ? 'Delete memory'
          : `Delete ${memories.length} memories`,
        onConfirm: () => {
          void controller
            .executeKnowledgeMaintenance({
              command_id: crypto.randomUUID(),
              type: review.action,
              payload: {
                catalog_revision: review.catalog_revision,
                targets: review.targets,
                action_digest: review.action_digest,
                review_id: review.review_id,
              },
            })
            .then(
              (receipt) => {
                const done = receipt.status === 'completed';
                overlay.notify(
                  !done
                    ? 'The deletion did not complete. Nothing else changed.'
                    : one
                      ? `${one.subject} deleted.`
                      : `${memories.length} memories deleted.`,
                );
                if (done) setKnowledgeReload((value) => value + 1);
                resolve(done);
              },
              (cause: unknown) => {
                overlay.notify(clientError(cause).message);
                resolve(false);
              },
            );
        },
      });
    });
  };
  /** Export memories of the scope shown, saved the one way every Export is. */
  const exportMemories = async (scope: string) => {
    if (!saveFile || exporting.current) return;
    exporting.current = true;
    const result = await saveFile({ kind: 'memory_export', scope });
    exporting.current = false;
    const problem = saveProblem(result, 'your memories');
    if (problem) overlay.notify(problem, 'warning');
  };
  /** Archive, restore or mark reviewed, reviewed at the revision shown. */
  const changeMemory = async (
    id: string,
    revision: string,
    action: KnowledgeLifecycleAction,
    subject: string,
  ) => {
    try {
      const review = await controller.reviewKnowledge(action, {
        entity_id: id,
        // Never sent without the version it is for (U143).
        revision:
          revision || (await controller.knowledgeEntityDetail(id)).revision,
      });
      const receipt = await controller.executeKnowledge({
        command_id: crypto.randomUUID(),
        type: action,
        payload: {
          entity_id: id,
          revision: review.revision,
          review_id: review.review_id,
        },
      });
      if (receipt.status !== 'completed')
        throw { code: receipt.code ?? 'knowledge_outcome_uncertain' };
    } catch (cause) {
      overlay.notify(clientError(cause).message, 'danger');
      return false;
    }
    overlay.notify(
      action === 'knowledge.archive'
        ? `${subject} archived.`
        : action === 'knowledge.restore'
          ? `${subject} restored.`
          : action === 'knowledge.make_general'
            ? `${subject} is general memory now. Every chat can recall it.`
            : `${subject} marked as reviewed.`,
    );
    setKnowledgeReload((value) => value + 1);
    return true;
  };
  // Wait for the one onboarding read only while connected; a disconnected
  // Home still shows its connection state.
  if (identity && !gateChecked)
    return <div className="home-gate" aria-busy="true" />;
  return (
    <div className="home-view" data-home-tab={tab}>
      <h1 className="visually-hidden">Home</h1>
      {!identity && (
        <p role="status" className="home-connection-status">
          {state.status === 'loading' || state.status === 'reconnecting'
            ? 'Connecting to your workspace…'
            : 'Connect to open your workflows.'}
        </p>
      )}
      {phone && tab === 'learning' && (
        <PhonePlace
          back={
            <AppLink
              to="/"
              className="button ghost icon-action"
              aria-label="Home"
            >
              <ChevronLeft size={20} aria-hidden />
            </AppLink>
          }
        >
          <h2>Learning</h2>
        </PhonePlace>
      )}
      {phone && tab === 'knowledge' && (
        // Knowledge opens from Home's own row on a phone (5.6 E1): the way back.
        <PhonePlace
          back={
            knowledgeDocument ? (
              // A document's own page: back to the documents it came from.
              <Button variant="ghost" onClick={() => showDocument(null)}>
                <ChevronLeft size={20} aria-hidden />
                Documents
              </Button>
            ) : (
              <AppLink
                to="/"
                className="button ghost icon-action"
                aria-label="Home"
              >
                <ChevronLeft size={20} aria-hidden />
              </AppLink>
            )
          }
        >
          {!knowledgeDocument && <h2>Knowledge</h2>}
        </PhonePlace>
      )}
      <Suspense fallback={<Skeleton label="Opening Home" />}>
        <Tabs
          className="home-tabs"
          label="Home capabilities"
          value={tab}
          onChange={(next) => chooseTab(next)}
          items={[
            {
              id: 'overview',
              label: (
                <>
                  <LayoutGrid size={16} aria-hidden />
                  Overview
                </>
              ),
              content: (
                <OverviewHome
                  board={<HomeBoard order={1} />}
                  conversations={usedConversations}
                  reconnecting={state.status === 'reconnecting'}
                  setup={setup}
                  monitor={monitor}
                  loadTasks={identity ? loadTasks : undefined}
                  loadHealth={identity ? loadHealth : undefined}
                  onRunDiagnosis={() => controller.systemDiagnosis()}
                  loadApprovals={
                    identity ? controller.pendingApprovals : undefined
                  }
                  loadAttention={loadAttention}
                  loadScheduledPosts={
                    identity ? controller.scheduledPosts : undefined
                  }
                  onCancelScheduledPost={controller.cancelScheduledPost}
                  onRetryScheduledPost={controller.retryScheduledPost}
                  onEditScheduledPost={controller.editScheduledPost}
                  buddy={<BuddyPortrait />}
                  notificationsOffer={
                    identity
                      ? (waiting) => (
                          <PhoneNotificationsOffer waiting={waiting} />
                        )
                      : undefined
                  }
                  processes={identity ? processes : undefined}
                  voice={voice}
                  learningIntro={<LearningIntro io={learning} />}
                  forYou={({ rows, ahead, footer, settled }) => (
                    <ForYou
                      waitingOnly={phone}
                      settled={settled}
                      today={rows}
                      ahead={ahead}
                      footer={footer}
                      introWaits={learningIntroOpen}
                    />
                  )}
                  onAsk={onAsk}
                  asking={asking}
                  takesTyped={takesTyped}
                  onNewResource={onPanel && newResource}
                  onNewWorkflow={
                    taskEditSessions
                      ? () => {
                          taskEditSessions.open('task');
                          chooseTab('workflows');
                        }
                      : undefined
                  }
                  refreshKey={identity ?? ''}
                  onOpenConversation={openConversation}
                  onOpenWorkflows={(taskId) =>
                    chooseTab('workflows', taskId ? { workflow: taskId } : {})
                  }
                  onOpenTab={(next) => chooseTab(next)}
                  knowledge={{
                    memories: glance?.memories ?? undefined,
                    documents: glance?.documents ?? undefined,
                    search: glance?.search?.action ? glance.search.line : '',
                  }}
                  refreshConversation={refreshConversation}
                  onResumeAgentWork={async (row) => {
                    await controller.intent(
                      row.id,
                      'agent.resume',
                      {},
                      row.revision,
                    );
                  }}
                  onDismissAgentWork={async (row) => {
                    await controller.intent(
                      row.id,
                      'agent.dismiss',
                      {},
                      row.revision,
                    );
                  }}
                  onHideSetup={() => void dismissSetupReminder()}
                  setupError={setupDismissError}
                />
              ),
            },
            {
              id: 'workflows',
              label: (
                <>
                  <GitBranch size={16} aria-hidden />
                  Workflows
                </>
              ),
              content: (
                <div className="home-workflows">
                  <TaskLibrary />
                </div>
              ),
            },
            {
              id: 'knowledge',
              label: (
                <>
                  <Brain size={16} aria-hidden />
                  Knowledge
                </>
              ),
              content: (
                <KnowledgeHome
                  snapshot={knowledge}
                  projectNames={projectNames}
                  initialProject={memoryProject}
                  onScopeChange={setMemoryScope}
                  initialView={knowledgeView}
                  initialDocument={knowledgeDocument}
                  onDocument={showDocument}
                  initialMemory={knowledgeMemory}
                  onMemoryOpened={memoryOpened}
                  loading={knowledgeLoading}
                  error={knowledgeError}
                  reload={() => setKnowledgeReload((value) => value + 1)}
                  showingAll={graphLimit > GRAPH_DEFAULT_LIMIT}
                  onShowAll={() => setGraphLimit(GRAPH_ALL_LIMIT)}
                  loadDetail={loadKnowledgeDetail}
                  onEdit={(id) => knowledgeOwner?.get()?.open(id)}
                  onAdd={
                    knowledgeOwner?.get()
                      ? () => knowledgeOwner.get()?.open(null)
                      : undefined
                  }
                  onImport={() => setImporting(true)}
                  onDocuments={() => navigate(KNOWLEDGE_DOCUMENTS_HREF)}
                  cleanUp={
                    <MemoryReview
                      io={reviewIO}
                      refreshKey={knowledge?.revision}
                      onChanged={() => setKnowledgeReload((value) => value + 1)}
                      onWaitingChange={setCleanUpWaiting}
                    />
                  }
                  cleanUpWaiting={cleanUpWaiting}
                  onExportMemories={saveFile ? exportMemories : undefined}
                  onMemorySettings={() => navigate('/settings/knowledge')}
                  onSearchSettings={() => navigate(SEARCH_MODEL_HREF)}
                  searchStatus={<SearchHealth />}
                  onMerge={mergeMemory}
                  onDelete={(id, subject) => deleteMemories([{ id, subject }])}
                  onDeleteMany={deleteMemories}
                  onLifecycle={changeMemory}
                  listMemories={listMemories}
                  loadRecalls={controller.knowledgeRecalls}
                  loadChangeLog={controller.knowledgeChangeLog}
                  loadProvenance={controller.knowledgeEntityProvenance}
                  earlier={earlierMemory}
                  unasked={unaskedMemory}
                  onOpenConversation={openConversation}
                  dream={dreamState}
                  dreamLastRun={monitor?.dream.last_run ?? null}
                  dreamRuns={monitor?.dream_journal}
                  onDream={dream}
                />
              ),
            },
            {
              id: 'monitor',
              label: (
                <>
                  <Activity size={16} aria-hidden />
                  Monitor
                </>
              ),
              content: phone ? (
                <OnYourComputer what="System Monitor" />
              ) : (
                <MonitorHome
                  writeClipboard={platform.writeClipboard}
                  snapshot={monitor}
                  loading={monitorLoading}
                  error={monitorError}
                  onRefresh={reloadMonitor}
                  loadHealth={identity ? loadHealth : undefined}
                  onRunDiagnosis={() => controller.systemDiagnosis()}
                  startupWarnings={startupWarnings}
                  attention={attention?.problems ?? NO_PROBLEMS}
                  onFixed={reloadMonitor}
                  loadLogs={loadLogs}
                  loadTasks={identity ? loadTasks : undefined}
                  processes={identity ? processes : undefined}
                  learning={learning}
                  loadActivitySummary={
                    identity ? controller.activitySummary : undefined
                  }
                />
              ),
            },
            {
              id: 'insights',
              label: (
                <>
                  <Lightbulb size={16} aria-hidden />
                  Insights
                </>
              ),
              content: phone ? (
                <OnYourComputer what="Insights" />
              ) : (
                <InsightsHome
                  controller={controller}
                  writeClipboard={platform.writeClipboard}
                  openConversation={openConversation}
                />
              ),
            },
            ...(learning && learningTab
              ? [
                  {
                    id: 'learning',
                    label: (
                      <>
                        <GraduationCap size={16} aria-hidden />
                        Learning
                      </>
                    ),
                    content: (
                      <LearningHome
                        io={learning}
                        view={learningView}
                        onViewChange={(view) =>
                          chooseTab(
                            'learning',
                            view === 'overview' ? {} : { view },
                          )
                        }
                        onOpenSettings={(anchor) =>
                          navigate(
                            `/settings/learning${anchor ? `#${anchor}` : ''}`,
                          )
                        }
                      />
                    ),
                  },
                ]
              : []),
          ]}
        />
      </Suspense>
      {knowledgeOwner?.get() && (
        <KnowledgeEditorDialog
          owner={knowledgeOwner.get()!}
          onMutation={() => setKnowledgeReload((value) => value + 1)}
        />
      )}
      <MemoryImportDialog
        open={importing}
        onOpenChange={setImporting}
        io={importIO}
        onReview={(importBatch) => {
          setImporting(false);
          setReviewing({ importBatch });
        }}
        onImported={() => setKnowledgeReload((value) => value + 1)}
      />
      <MemoryReviewDialog
        open={reviewing !== null}
        onOpenChange={(open) => {
          if (!open) setReviewing(null);
        }}
        io={reviewIO}
        importBatch={reviewing?.importBatch}
        onChanged={() => setKnowledgeReload((value) => value + 1)}
      />
    </div>
  );
}
