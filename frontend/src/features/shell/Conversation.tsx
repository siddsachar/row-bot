import {
  startTransition,
  useCallback,
  useEffect,
  useEffectEvent,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type DragEvent,
  type MouseEvent,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
} from 'react';
import { createPortal } from 'react-dom';
import { useLocation, Link, useNavigate } from 'react-router-dom';
import type {
  AttachmentView,
  ClientError,
  CommandReceipt,
  ConversationComposer,
  DelegatedActivityView,
  ErrorAction,
  LiveVoiceProvider,
  PanelDescriptor,
  ResourceView,
  SlashCommandSpec,
  TranscriptRow,
  WriteTarget,
} from '../../api/types';
import type { ClientController, SeenChat } from '../../api/controller';
import {
  ChangeNotSavedError,
  clientError,
  notSent,
  rejectedBeforeRunning,
} from '../../api/errors';
import { networkFailure } from '../../api/network-failure';
import { usePlace } from '../../api/place';
import { typingAheadFor, useTypedAhead } from './typed-ahead';
import { unbindWithUndo } from './resource-unbind';
import {
  NeverSentError,
  sendKept,
  settleKept,
  stillGoes,
  useOnceBack,
} from './unanswered';
import { DELETE_WORDS, deleteWithUndo } from './delete-with-undo';
import { useClearsOnceBack } from './lost-line-error';
import { useClientState, useRuntime } from '../../runtime';
import type { FilePickerOptions } from '../../platform/types';
import {
  useBackgroundReady,
  useSettledIdentity,
  useShellSettled,
} from '../../shell-settled';
import { noticesAbove, useNoticeClearance } from '../../ui/notice-clearance';
import { useOverlay } from '../../ui/overlays';
import { fitField, stableGutterWidth, useTouchFirst } from '../../ui/use-media';
import { useLargeText } from '../../ui/text-size';
import {
  applyComposerEdit,
  enterEdit,
  htmlToMarkdown,
  inCodeBlock,
  isModifierKey,
  KEEP,
  tabEdit,
  wrapCode,
} from './composer-markdown';
import {
  Button,
  Hint,
  IconButton,
  Menu,
  Skeleton,
  type MenuAction,
} from '../../ui/primitives';
import ResourceSetup from './ResourceSetup';
import {
  ChatDocumentChips,
  useChatDocuments,
  useDocumentMentions,
} from '../knowledge/ChatDocuments';
import PhoneNotices from './PhoneNotices';
export { MediaPreview as Media } from './MediaPreview';
import ComposerControls from './ComposerControls';
import VoiceControls from './VoiceControls';
import ConversationVoice from './ConversationVoice';
import ResourceTargets from './ResourceTargets';
import {
  ArrowDown,
  ArrowUp,
  Bot,
  Code2,
  GitBranch,
  ImageOff,
  Layers,
  LifeBuoy,
  ListPlus,
  Palette,
  Paperclip,
  CircleStop,
  Square,
  TriangleAlert,
  X,
  FolderInput,
  SlidersHorizontal,
  Infinity as KeepGoingIcon,
} from 'lucide-react';
import SearchConversations from './SearchConversations';
import ConversationActions, {
  conversationActionsDialog,
} from '../settings/ConversationActions';
import DraftConflict from './DraftConflict';
import WaitingMessages, {
  sendable,
  useWaitingMessages,
  type WaitingAction,
  type WaitingMessage,
} from './WaitingMessages';
import { useWaits, WaitingChip, WaitsStrip } from './Waits';
import ContextUsage from './ContextUsage';
import ContextLine from './ContextLine';
import DelegatedActivity, {
  interruptedWork,
  recentReads,
} from './DelegatedActivity';
import { useOutputs } from './outputs';
import ConversationContextRail from './ConversationContextRail';
import { ContextSlot, useContextHost } from './context-host';
import {
  commandReceipts,
  ReceiptStorageError,
  type PendingCommand,
} from './command-receipts';
import SafeMarkdown from './chat-parity-markdown';
import { SkillOfferContext, useChatSkillOffers } from '../skills/skill-offers';
import TranscriptTrace, { type HeldTurn } from './TranscriptTrace';
import { readingLabel, writingLabel } from './tool-activity';
import SlashPalette, { type SlashPaletteHandle } from './SlashPalette';
import MentionPalette, { type MentionItem } from './MentionPalette';
import { AppIcon } from '../apps/parts';
import {
  agentReasoningOption,
  goalRequest,
  profileChoice,
  reasoningChoice,
  reasoningStatus,
  slashArgument,
  watchRequest,
  type SlashArgument,
} from './slash-arguments';
import KeepGoingRow, { GoalCheckConfirm, resetKeepGoing } from './KeepGoing';
import {
  currentProfileChoice,
  openAgentProfiles,
  profileChoices,
} from './agent-profiles';
import type { ProfileSummary } from '../settings/GoalProfileSettings';
import { ChatGptPlanLine } from '../settings/ChatGptRoutes';
import {
  ComposerAttachments,
  useAttachmentUploads,
  type AttachmentUpload,
} from './ComposerAttachments';
import {
  attachmentLimitProblem,
  pastedFileName,
  ATTACHMENT_LIMITS,
} from './attachment-limits';
import ApprovalCard from './ApprovalCard';
import { waitingWords } from './InPlaceApproval';
import {
  readPendingApprovalsNow,
  usePendingApprovals,
} from './pending-approvals';
import ChatEmpty from './ChatEmpty';
import { useFreshPress } from './fresh-press';
import PhoneCard from './PhoneCard';
import {
  clearFirstChat,
  firstChatPending,
  openedSetupFrom,
} from './first-chat';
import { FIRST_MESSAGE } from './welcome-prompts';
import { DelegatedRunsContext, type DelegatedRuns } from './AgentStubs';
import { ProcessIoContext, type ProcessIo } from './background-processes';
import { RecordingIoContext, type RecordingIo } from './recordings';
import { VideoEditIoContext, type VideoEditIo } from './video-edits';
import { DeliveryIoContext, type DeliveryIo } from './deliveries';
import { SpeakersContext, TurnMarker, type Speakers } from './TurnMarker';
import { useBuddyStill } from '../buddy/BuddyStill';
import { AgentAvatar, agentSeed } from '../../ui/AgentAvatar';
import { ComputerStep, useComputerUse } from './ComputerStep';
import { BrowserStep } from '../browser/BrowserThumbnail';
import {
  registerPromptSender,
  setPromptReady,
  type Tapped,
} from './composer-bridge';
import ConversationHeader from './ConversationHeader';
import { INCOGNITO_PLACEHOLDER } from './incognito';
import ErrorFix from './ErrorFix';
import { MessageMedia, TranscriptMessage } from './TranscriptMessage';
import {
  TeachContext,
  useChatTeach,
  useLearningChatMenu,
} from '../learning/chat-learning';
import { useForgetChatMenu } from '../knowledge/forget-by-source';
import { publicBlockText } from './TranscriptBlocks';
import {
  answerStreaming,
  browserOffers,
  buildTranscript,
  carriedOnAfterSetup,
  foldLive,
  liveCheck,
  finishedLiveSteps,
  isPersonsMessage,
  keepUnchanged,
  liveMedia,
  liveTurn,
  messageKeys,
  settleFinishedSteps,
  withoutSavedAbove,
  turnBegins,
  turnStarts,
  type TranscriptItem,
} from './transcript-model';
import {
  CardActionsContext,
  cardKey,
  liveCards,
  TranscriptCards,
  UnlistedRecordings,
  WorkingFilesRow,
  type CardActions,
} from './TranscriptCards';
import type { RecoveryAction } from './turn-errors';
import {
  answerQuestion,
  readQuestion,
  waitingApproval,
} from './answer-question';
import {
  modelRefName,
  providerSheetPath,
  reconnectWords,
  splitModelLabel,
} from './model-choices';
import { voiceReasons } from './voice-reasons';
import { ProjectMark } from '../projects/ProjectMark';
import { useProjectActions } from '../projects/project-actions';
import { useProjects } from '../projects/projects-store';
import { besideChat } from '../../api/read-place';

const EMPTY_ROWS: readonly TranscriptRow[] = [];
const NO_RESOURCES: ResourceView[] = [];
const NO_IDS: ReadonlySet<string> = new Set();
/** How many of a chat's newest messages are drawn before the ones above them. */
const NEWEST_FIRST = 16;
/** The ones above are drawn by then, even while a reply is being written. */
const OLDER_WITHIN_MS = 500;

/** A chat just opened: the messages above its newest ones, and whether they're drawn yet. */
type Opening = {
  conversation: string | null | undefined;
  older: ReadonlySet<string>;
  drawn: boolean;
};

/** Where the first message drawn is, to keep it there when some are drawn above it. */
type RowPlace = { row: string; top: number };

function firstRowPlace(transcript: HTMLElement | null): RowPlace | null {
  const first = transcript?.querySelector<HTMLElement>('[data-row-id]');
  return first
    ? { row: first.dataset.rowId!, top: first.getBoundingClientRect().top }
    : null;
}

/** Where the last message in `ids` stands; -1 when none does. */
function lastOf(items: readonly TranscriptItem[], ids: ReadonlySet<string>) {
  let last = items.length - 1;
  while (last >= 0 && !ids.has(items[last].row.id)) last--;
  return last;
}

function keepPlace(transcript: HTMLElement, place: RowPlace | null): void {
  if (!place) return;
  const element = Array.from(
    transcript.querySelectorAll<HTMLElement>('[data-row-id]'),
  ).find((row) => row.dataset.rowId === place.row);
  if (element)
    transcript.scrollTop += element.getBoundingClientRect().top - place.top;
}
const CONTEXT_HIDDEN_KEY = 'row-bot.context-hidden.v1';

/**
 * A press on one of the composer's buttons while the message field has focus
 * leaves the focus there, as Enter does. On a phone, the field losing focus on
 * the press closed the keyboard, and the composer dropped to the bottom of the
 * screen before the tap's click landed: the click fell on whatever was then
 * under the finger (a new chat's prompt suggestion, or nothing), so Send took
 * two taps. A menu trigger still opens on its press; whatever a button opens
 * takes focus itself.
 */
function keepFieldFocus(event: MouseEvent<HTMLElement>) {
  const button =
    event.target instanceof Element ? event.target.closest('button') : null;
  const field = document.activeElement;
  if (
    !button ||
    !(field instanceof HTMLTextAreaElement) ||
    !event.currentTarget.contains(field) ||
    (event.type === 'pointerdown' && button.hasAttribute('aria-haspopup'))
  )
    return;
  event.preventDefault();
}

/** Below 740px Context floats; a floating chat docks it again from 780px. */
/** Too narrow for the details rail beside a comfortable reading column (U3). */
/** Room for the details as a card beside a full reading column (U21): a wide window. */
export function isRoomyChat(width: number, roomy: boolean): boolean {
  return roomy ? width >= 1060 : width >= 1100;
}

export function isNarrowChat(width: number, narrow: boolean): boolean {
  return narrow ? width < 980 : width < 940;
}

function readContextHidden(): boolean {
  try {
    return localStorage.getItem(CONTEXT_HIDDEN_KEY) === '1';
  } catch {
    return false;
  }
}

/** Whether each chat's details were open when last shown, for this tab's session. */
const DETAILS_SHOWN_KEY = 'row-bot.details-shown.v1';
const DETAILS_SHOWN_LIMIT = 200;

function readDetailsShown(): Map<string, boolean> {
  try {
    const saved: unknown = JSON.parse(
      sessionStorage.getItem(DETAILS_SHOWN_KEY) ?? '[]',
    );
    if (!Array.isArray(saved)) return new Map();
    return new Map(
      saved.filter(
        (pair): pair is [string, boolean] =>
          Array.isArray(pair) &&
          typeof pair[0] === 'string' &&
          typeof pair[1] === 'boolean',
      ),
    );
  } catch {
    return new Map();
  }
}

function rememberDetailsShown(conversation: string, open: boolean) {
  const shown = readDetailsShown();
  if (shown.get(conversation) === open) return;
  // The newest last: the oldest go first past the limit.
  shown.delete(conversation);
  shown.set(conversation, open);
  for (const old of shown.keys()) {
    if (shown.size <= DETAILS_SHOWN_LIMIT) break;
    shown.delete(old);
  }
  try {
    sessionStorage.setItem(DETAILS_SHOWN_KEY, JSON.stringify([...shown]));
  } catch {
    /* Remembered for no longer than this page, then. */
  }
}
const QUEUE_EVENTS = new Set([
  'queue.updated',
  'queue.changed',
  'steering.queued',
  'steering.consumed',
]);

/** Below this composer width the composer is a single line. */
const SINGLE_LINE_COMPOSER = 480;
// How long a sent message shows as yours before it says it is still sending.
const SENDING_AFTER_MS = 3000;
/** How long a press may wait to go before the box says that it does. */
const HELD_SHOWN_MS = 1000;
/** How long after its press it may still go by itself; later the person has taken it for not sent. */
const HELD_GOES_MS = 30_000;

/** A message pressed when it couldn't go yet; it goes by itself as soon as it can. */
type HeldPress = {
  conversationId: string;
  value: ReturnType<ClientController['getDraft']>;
  at: number;
  /** Whether Keep going was on. */
  keepsGoing: boolean;
  /** The turn that was over by then, or waited at a card: how a later one ends can stop this press. */
  over?: string;
  /** The chat as the person saw it: it goes under no other approval level. */
  seen?: SeenChat;
  /** The answer it can't be added to any more: it waits until that one is over. */
  notInto?: string;
  /** The person's own changes made before it are saved; with the model it was pressed for. */
  settled?: boolean;
  model?: string;
};

/**
 * What the transcript's rows share: card actions, who speaks (B271), the
 * delegated feed its agent stubs follow (B241) and the background processes
 * its cards follow (F1, F6).
 */
function TranscriptContexts({
  cardActions,
  speakers,
  delegatedRuns,
  processes,
  recordings,
  videoEdits,
  deliveries,
  children,
}: {
  cardActions: CardActions;
  speakers: Speakers;
  delegatedRuns: DelegatedRuns;
  processes: ProcessIo;
  recordings: RecordingIo;
  videoEdits: VideoEditIo;
  deliveries: DeliveryIo;
  children: ReactNode;
}) {
  return (
    <CardActionsContext.Provider value={cardActions}>
      <SpeakersContext.Provider value={speakers}>
        <DelegatedRunsContext.Provider value={delegatedRuns}>
          <ProcessIoContext.Provider value={processes}>
            <RecordingIoContext.Provider value={recordings}>
              <VideoEditIoContext.Provider value={videoEdits}>
                <DeliveryIoContext.Provider value={deliveries}>
                  {children}
                </DeliveryIoContext.Provider>
              </VideoEditIoContext.Provider>
            </RecordingIoContext.Provider>
          </ProcessIoContext.Provider>
        </DelegatedRunsContext.Provider>
      </SpeakersContext.Provider>
    </CardActionsContext.Provider>
  );
}

/** turn_failure's first sentence when OpenRouter's free models stop for the day. */
const FREE_DAY_USED = "Today's free messages are used up.";
const OPENROUTER_CREDITS = 'https://openrouter.ai/settings/credits';

/** Whose sign-in a kept reason asks for (turn_failure.sign_in_reason): "ChatGPT", or "" for any other reason. */
const signInFrom = (reason: string) =>
  /^Sign in to (.+) again\.$/.exec(reason)?.[1] ?? '';

/** Refused before anything ran. A check that finds no record can't say that: the message may still arrive. */
const neverRan = (error: ClientError, checking: boolean) =>
  rejectedBeforeRunning(error) && !(checking && error.code === 'not_found');

/** Whether the box still says what was sent from it: only then may it go again by itself. */
const sameDraft = (now: SentDraft, then: SentDraft) =>
  now.text === then.text &&
  now.attachments.map((item) => item.attachment_ref).join() ===
    then.attachments.map((item) => item.attachment_ref).join();
/** One turn as it stands, to tell whether it went on or ended since. */
const turnState = (turn: { generation_id: string; status: string }) =>
  `${turn.generation_id} ${turn.status}`;
type SentDraft = { text: string; attachments: { attachment_ref: string }[] };

export default function Conversation({
  onPanel,
  completedDesignId,
  onResourceOpened,
  onResourceRemoved,
  onNewChat = () => undefined,
  newChatOpening = false,
  focusConversationId,
  onComposerFocused,
  firstPrompt,
  onFirstPromptConsumed,
  compactContext: compactFromViewport = false,
  contextPlacement = compactFromViewport ? 'compact' : 'inline',
  contextToggle = 0,
  headerActions,
  headerLeading,
  headerMenu,
  onStartProfileChat,
}: {
  onPanel: (panel: PanelDescriptor, options?: { wide?: boolean }) => void;
  completedDesignId?: string;
  onResourceOpened?: (bindingId: string) => void;
  /** A resource is being removed (Undo on its card): close its panels. */
  onResourceRemoved?: (resourceRef: string) => void;
  onNewChat?: () => void;
  /** New chat is on its way: Enter here waits, and the text moves to it (F17). */
  newChatOpening?: boolean;
  focusConversationId?: string | null;
  onComposerFocused?: () => void;
  firstPrompt?: { conversationId: string; text: string; at: number } | null;
  onFirstPromptConsumed?: (conversationId: string) => void;
  /** Legacy alias for contextPlacement="compact". */
  compactContext?: boolean;
  /**
   * Where Context lives: a floating card on desktop (inline) or a sheet on
   * compact layouts.
   */
  contextPlacement?: 'inline' | 'compact';
  /** Each change toggles Context (the workspace's Mod+. shortcut). */
  contextToggle?: number;
  /** Header icon actions owned by the workspace (Open panel). */
  headerActions?: ReactNode;
  /** Compact layouts: the navigation button before the title. */
  headerLeading?: ReactNode;
  /** Phone layout: the header folds its actions into ⋯ (these come first). */
  headerMenu?: MenuAction[];
  onStartProfileChat?: (profile: ProfileSummary) => void;
}) {
  const state = useClientState();
  const { controller, platform, conversationActionsOwner, goalProfileOwner } =
    useRuntime();
  // Reconnect opens the chat's provider in Settings › Models.
  const chatProvider = state.workspace?.controls?.model_selection?.provider_id;
  const overlay = useOverlay();
  const navigate = useNavigate();
  const placeKind = usePlace().kind;
  const id = state.selectedConversationId;
  // Learning (preview): Teach on replies and failed steps, the chat menu's item.
  const learningChat = useChatTeach(id);
  const learningMenuItem = useLearningChatMenu();
  // What Row-Bot learned from this chat, forgotten after a count (5.6 F2).
  const forgetMenuItem = useForgetChatMenu(id);
  const historyReady =
    Boolean(id) && !state.loadingConversation && state.conversation?.id === id;
  // Incognito (N11): its mark in the header, its words in the composer, its
  // switch in the drawer's ⋯ (in + › Chat settings on a phone).
  const incognito = Boolean(
    id && state.conversation?.id === id && state.conversation.incognito,
  );
  // The phone layout: the workspace folds the header's actions into ⋯.
  const phone = Boolean(headerMenu);
  const largeText = useLargeText();
  // Its project (5.6): the list row first, which a move refreshes.
  const projects = useProjects(useBackgroundReady());
  const projectActions = useProjectActions();
  const projectId = id
    ? (
        state.conversations.find((row) => row.id === id) ??
        (state.conversation?.id === id ? state.conversation : null)
      )?.project_id
    : null;
  const project = projects.byId(projectId);
  const draft = controller.getDraft(id ?? 'new');
  const voiceScope = controller.dictationScope();
  // Drawn while the chat opens too; they start nothing until voiceScope is set.
  const voiceShown = controller.voiceControlsScope();
  const [talkBusy, setTalkBusy] = useState(false);
  // The Agents rail section stays hidden until delegated work exists (B7).
  const [agentsContent, setAgentsContent] = useState<{
    conversation: string | null;
    present: boolean;
  }>({ conversation: null, present: false });
  const agentsEmpty =
    agentsContent.conversation !== id || !agentsContent.present;
  const [agentsLive, setAgentsLive] = useState<{
    conversation: string | null;
    live: number;
    working: number;
  }>({ conversation: null, live: 0, working: 0 });
  const liveAgents = agentsLive.conversation === id ? agentsLive.live : 0;
  const workingAgents = agentsLive.conversation === id ? agentsLive.working : 0;
  const [recentDelegatedRead] = useState(() => recentReads());
  // The latest first page of delegated activity: the transcript's agent
  // stubs, the header's way back and an agent's own icon come from it.
  const [delegated, setDelegated] = useState<{
    conversation: string | null;
    page: DelegatedActivityView | null;
  }>({ conversation: null, page: null });
  const delegatedPage = delegated.conversation === id ? delegated.page : null;
  const voiceHostKey = `${state.handshake?.client_session_id ?? ''}:${state.handshake?.server_epoch ?? ''}`;
  const [voiceExposure, setVoiceExposure] = useState<{
    key: string;
    dictate: boolean;
    talk: boolean;
    live: LiveVoiceProvider[];
    dictateReason: string;
    talkReason: string;
    talkNeeds: string;
  }>({
    key: '',
    dictate: false,
    talk: false,
    live: [],
    dictateReason: voiceReasons.checking,
    talkReason: voiceReasons.checking,
    talkNeeds: '',
  });
  // Read once per settled server identity, once the first screen is up, so
  // it never competes with open, subscribe or the conversation's reads (B29),
  // and again on coming back to the chat while Talk still needs a model: it
  // may have been installed in Settings meanwhile.
  const { pathname } = useLocation();
  const [voiceReads, setVoiceReads] = useState(0);
  const readVoiceAgain = useEffectEvent(() => {
    if (voiceExposure.talkNeeds && pathname.startsWith('/conversations/'))
      setVoiceReads((reads) => reads + 1);
  });
  useEffect(() => readVoiceAgain(), [pathname]);
  const settledIdentity = useSettledIdentity();
  const backgroundReady = useBackgroundReady();
  useEffect(() => {
    const handshake = controller.getSnapshot().handshake;
    if (!settledIdentity || !backgroundReady || !handshake) return;
    const voiceHostKey = `${handshake.client_session_id}:${handshake.server_epoch}`;
    const abort = new AbortController();
    void controller
      .dictationCapability(abort.signal, voiceReads === 0)
      .then((value) => {
        if (!abort.signal.aborted)
          setVoiceExposure({
            key: voiceHostKey,
            dictate: value.browser_dictation_available,
            talk: value.talk_available ?? false,
            live: value.live_providers ?? [],
            dictateReason:
              value.reason === 'available'
                ? 'Dictate'
                : voiceReasons.dictateOff,
            talkReason: value.talk_available ? 'Talk' : voiceReasons.talkOff,
            talkNeeds:
              value.talk_available && value.talk_reason !== 'available'
                ? (value.talk_reason ?? '')
                : '',
          });
      })
      .catch(() => {
        if (!abort.signal.aborted)
          setVoiceExposure((known) =>
            known.key === voiceHostKey
              ? known
              : {
                  key: voiceHostKey,
                  dictate: false,
                  talk: false,
                  live: [],
                  dictateReason: voiceReasons.unread,
                  talkReason: voiceReasons.unread,
                  talkNeeds: '',
                },
          );
      });
    return () => abort.abort();
  }, [controller, settledIdentity, backgroundReady, voiceReads]);
  const [busy, setBusy] = useState(false);
  /** Reading what became of a send that was never confirmed, at the person's press. */
  const [checking, setChecking] = useState(false);
  const [checked, setChecked] = useState(''); // The command a check could not settle.
  // A message answering Row-Bot's waiting question is on its way.
  const answeringQuestion = useRef(false);
  const [error, setErrorState] = useState<{
    message: string;
    action?: ErrorAction;
    retry?: () => void;
  } | null>(null);
  /** A sentence, or a catalogued error with its one fix; Retry reruns `retry`. */
  const setError = useCallback(
    (value: string | ClientError | null, retry?: () => void) =>
      setErrorState(
        !value
          ? null
          : typeof value === 'string'
            ? { message: value }
            : { message: value.message, action: value.action, retry },
      ),
    [],
  );
  useClearsOnceBack(controller, error?.message, () => setError(''));
  const [pending, setPending] = useState<{
    conversation: string;
    id: string;
    text: string;
  } | null>(null);
  // A sent message shows as yours at once; only a send that takes a while
  // says it is still sending (launch clips, 14 Dec).
  const [pendingSlow, setPendingSlow] = useState(false);
  useEffect(() => {
    setPendingSlow(false);
    if (!pending) return;
    const timer = window.setTimeout(
      () => setPendingSlow(true),
      SENDING_AFTER_MS,
    );
    return () => window.clearTimeout(timer);
  }, [pending]);
  const [targetSelection, setTargets] = useState<Record<string, string[]>>({});
  const [unknown, setUnknown] = useState<{
    key: string;
    claim: PendingCommand;
  } | null>(null);
  const [resumeClaim, setResumeClaim] = useState<{
    key: string;
    claim: PendingCommand;
  } | null>(null);
  const [steeringClaim, setSteeringClaim] = useState<{
    key: string;
    claim: PendingCommand;
  } | null>(null);
  const [skillClaim, setSkillClaim] = useState<{
    key: string;
    claim: PendingCommand;
  } | null>(null);
  const receiptOperation = useRef(false);
  /** The text a send in progress is taking out of the box. */
  const going = useRef<ReturnType<typeof controller.getDraft> | null>(null);
  const [held, setHeld] = useState<HeldPress | null>(null);
  /** The held press that is going right now: what it becomes keeps its time and choices. */
  const goingPress = useRef<HeldPress | null>(null);
  /** A send in progress uses up Keep going: the next press isn't another aim. */
  const startsGoing = useRef(false);
  /** A held press that didn't go: the box says so until its text changes. */
  const [unsent, setUnsent] = useState<{
    conversationId: string;
    text: string;
  } | null>(null);
  const receiptAlive = useRef(true);
  const steeringDraft = useRef<{
    commandId: string;
    conversation: string;
    value: ReturnType<typeof controller.getDraft>;
  } | null>(null);
  const submittedDraft = useRef<{
    commandId: string;
    conversation: string;
    value: ReturnType<typeof controller.getDraft>;
  } | null>(null);
  const firstPromptSent = useRef<string | null>(null);
  const [openingPrompt, setOpeningPrompt] = useState<{
    conversationId: string;
    text: string;
    at: number;
    /** An approval just answered: the message goes once the turn has moved on from it. */
    answered?: string;
  } | null>(null);
  // Edit and resend (B5): the edited text, sent once the new conversation is open.
  const [forkPrompt, setForkPrompt] = useState<{
    conversationId: string;
    text: string;
    /** The edited message started Keep going: so does the new one. */
    keepGoing?: boolean;
    at: number;
  } | null>(null);
  useEffect(() => {
    receiptAlive.current = true;
    return () => {
      receiptAlive.current = false;
    };
  }, []);
  const steeringKey =
    state.handshake && id
      ? commandReceipts.scope(state.handshake.instance_id, id)
      : '';
  const submitKey =
    state.handshake && id
      ? commandReceipts.scope(state.handshake.instance_id, id, 'submit')
      : '';
  useEffect(() => {
    setUnknown(null);
    if (!submitKey) return;
    try {
      const claim = commandReceipts.read(submitKey);
      if (claim) setUnknown({ key: submitKey, claim });
    } catch (cause) {
      setError(
        cause instanceof ReceiptStorageError
          ? cause.message
          : clientError(cause).message,
      );
    }
  }, [setError, submitKey]);
  const pendingSubmit = unknown?.key === submitKey ? unknown.claim : null;
  const resumeKey =
    state.handshake && id
      ? commandReceipts.scope(state.handshake.instance_id, id, 'resume')
      : '';
  useEffect(() => {
    setResumeClaim(null);
    if (!resumeKey) return;
    try {
      const claim = commandReceipts.read(resumeKey);
      if (claim) setResumeClaim({ key: resumeKey, claim });
    } catch (cause) {
      setError(
        cause instanceof ReceiptStorageError
          ? cause.message
          : clientError(cause).message,
      );
    }
  }, [resumeKey, setError]);
  const pendingResume =
    resumeClaim?.key === resumeKey ? resumeClaim.claim : null;
  const skillKey =
    state.handshake && id
      ? commandReceipts.scope(state.handshake.instance_id, id, 'skill')
      : '';
  useEffect(() => {
    setSkillClaim(null);
    if (!skillKey) return;
    try {
      const claim = commandReceipts.read(skillKey);
      if (claim) setSkillClaim({ key: skillKey, claim });
    } catch (cause) {
      setError(
        cause instanceof ReceiptStorageError
          ? cause.message
          : clientError(cause).message,
      );
    }
  }, [setError, skillKey]);
  const pendingSkill = skillClaim?.key === skillKey ? skillClaim.claim : null;
  useEffect(() => {
    setSteeringClaim(null);
    if (!steeringKey) return;
    try {
      const claim = commandReceipts.read(steeringKey);
      if (claim) setSteeringClaim({ key: steeringKey, claim });
    } catch (cause) {
      setError(
        cause instanceof ReceiptStorageError
          ? cause.message
          : clientError(cause).message,
      );
    }
  }, [setError, steeringKey]);
  const pendingSteering =
    steeringClaim?.key === steeringKey ? steeringClaim.claim : null;
  // A command settled by another composer, or by this one after the chat was
  // selected again, leaves nothing to check here (B107).
  useEffect(
    () =>
      commandReceipts.onClear((key, commandId) => {
        type Held = { key: string; claim: PendingCommand } | null;
        const drop = (now: Held) =>
          now?.key === key && now.claim.commandId === commandId ? null : now;
        setUnknown(drop);
        setResumeClaim(drop);
        setSteeringClaim(drop);
        setSkillClaim(drop);
      }),
    [],
  );
  const chatContentRef = useRef<HTMLDivElement>(null);
  const chatWorkspaceRef = useRef<HTMLDivElement>(null);
  const [narrowChat, setNarrowChat] = useState(false);
  // What chats wait for: read once for the header's chip and the strip (V18).
  const waits = useWaits();
  const [roomyChat, setRoomyChat] = useState(false);
  const contextHost = useContextHost();
  const compactPlacement = contextPlacement === 'compact';
  // Without a host (isolated renders) Context renders in place, as before.
  const hosted = Boolean(contextHost) && !compactPlacement;
  // Compact layouts show Context as a sheet that adopts the same mounted
  // host, so it stays live (agents, goal, resources) while it is open.
  const sheetHosted = Boolean(contextHost) && compactPlacement;
  // A wide chat keeps Conversation details open in a rail anchored to its
  // right edge, hidden only on request (U3); a narrow one opens them on
  // demand as a card over the chat. Panels such as Design keep the
  // full-height right region.
  const [contextHidden, setContextHiddenState] = useState(readContextHidden);
  const [floatingOpen, setFloatingOpen] = useState(false);
  const floatingContext = hosted && narrowChat;
  const pinnedContext = hosted && !narrowChat;
  // Details with nothing in them (no resources, outputs, agents or waits)
  // stay out of the chat (5.6 K1). Whether they show is decided as the chat
  // paints: open if they were open when this chat was last shown in this tab,
  // or if it has a resource bound. Nothing that loads or arrives after that
  // opens them, or the column would move under the person's eyes: the toggle
  // gets a dot instead, and the chat opens with them next time. Once the
  // person presses the toggle in a chat, that choice holds there.
  const [detailsEmpty, setDetailsEmpty] = useState(true);
  const [detailsChoice, setDetailsChoice] = useState<{
    conversation: string | null | undefined;
    open: boolean;
  } | null>(null);
  const chosenOpen =
    detailsChoice?.conversation === id ? detailsChoice.open : null;
  const [visit, setVisit] = useState<{
    conversation: string;
    open: boolean;
  } | null>(null);
  // Remembered open, but nothing in them once they loaded: they close.
  const [emptied, setEmptied] = useState<string | null>(null);
  if (id && visit?.conversation !== id) {
    // Decided in the first render with the chat, before its history arrives:
    // the composer and header show from then on, and must not move.
    setVisit({
      conversation: id,
      open:
        readDetailsShown().get(id) === true ||
        Boolean(
          state.workspace?.conversation_id === id &&
          state.workspace.resources.length,
        ),
    });
    setEmptied(null);
  }
  const visitOpen = visit?.conversation === id && visit.open;
  const detailsGone = emptied === id;
  const cardActive =
    Boolean(id) &&
    hosted &&
    (floatingContext
      ? floatingOpen
      : (chosenOpen ?? (!contextHidden && visitOpen && !detailsGone)));
  // Without a host, a wide chat still gives the card a column of its own.
  const compactContext = hosted
    ? floatingContext
    : compactPlacement || narrowChat;
  const detailsShown = hosted ? cardActive : !compactContext;
  useEffect(() => setFloatingOpen(false), [id]);
  // Open details belong to the layout they were opened in (B402). Leaving a
  // phone's layout closes its sheet: the desktop card shows the details, and
  // a sheet kept open came back empty on the phone, so the first tap only
  // closed it. Either way the floating card starts closed again.
  const placedCompact = useRef(compactPlacement);
  useEffect(() => {
    if (placedCompact.current === compactPlacement) return;
    placedCompact.current = compactPlacement;
    setFloatingOpen(false);
    if (!compactPlacement) overlay.dismiss('conversation-context');
  }, [compactPlacement, overlay]);
  useEffect(() => {
    if (!floatingContext || !floatingOpen) return;
    const close = () => setFloatingOpen(false);
    const keydown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      // A dialog or menu owns its own Escape.
      if (document.querySelector('[role="dialog"], [role="menu"]')) return;
      close();
    };
    const pointerdown = (event: PointerEvent) => {
      const target = event.target instanceof Element ? event.target : null;
      if (
        target?.closest(
          '.context-card, [data-context-toggle], [role="dialog"], [role="menu"], [role="listbox"], .tooltip-layer',
        )
      )
        return;
      close();
    };
    document.addEventListener('keydown', keydown);
    document.addEventListener('pointerdown', pointerdown, true);
    return () => {
      document.removeEventListener('keydown', keydown);
      document.removeEventListener('pointerdown', pointerdown, true);
    };
  }, [floatingContext, floatingOpen]);
  // Measured before paint, with hysteresis: a chat that sits near the
  // threshold (a side panel at default sizes) must not flip modes.
  useLayoutEffect(() => {
    const element = chatWorkspaceRef.current;
    if (!element) return;
    // A hidden section (Home, a route) measures 0: keep the last mode.
    const measure = (width: number) => {
      if (width > 0) {
        setNarrowChat((narrow) => isNarrowChat(width, narrow));
        setRoomyChat((roomy) => isRoomyChat(width, roomy));
      }
    };
    measure(element.getBoundingClientRect().width);
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(([entry]) =>
      measure(entry.contentRect.width),
    );
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  const transcriptRef = useRef<HTMLDivElement>(null);
  const transcriptContentRef = useRef<HTMLDivElement>(null);
  // The composer and the Latest pill follow the transcript's reading column,
  // which the transcript's own scrollbar narrows (B221).
  useLayoutEffect(() => {
    const transcript = transcriptRef.current;
    const workspace = chatWorkspaceRef.current;
    if (!transcript || !workspace) return;
    // A hidden chat (Home, a route) measures 0, and the composer would then
    // move by the gutter in the frame the chat is shown. Its gutter is
    // stable, so a hidden chat takes the width a stable gutter reserves.
    const measure = () =>
      workspace.style.setProperty(
        '--transcript-scrollbar',
        `${transcript.offsetWidth ? transcript.offsetWidth - transcript.clientWidth : stableGutterWidth()}px`,
      );
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(measure);
    observer.observe(transcript);
    return () => observer.disconnect();
  }, []);
  const followingLatest = useRef(true);
  // The transcript's size when it was last pinned to the latest row.
  const pinnedGeometry = useRef<{
    height: number;
    client: number;
    width: number;
  } | null>(null);
  const scrollOwner = useRef<string | null>(null);
  const wasHistory = useRef(false);
  const [showLatest, setShowLatest] = useState(false);
  const composerRef = useRef<HTMLTextAreaElement>(null);
  // Escape lets the next Tab leave the composer, even in a list or code block.
  const composerTabReleased = useRef(false);
  const touchFirst = useTouchFirst();
  const slashPaletteRef = useRef<SlashPaletteHandle>(null);
  const mentionPaletteRef = useRef<SlashPaletteHandle>(null);
  const chatDocuments = useChatDocuments(id);
  const aboutDocuments = Boolean(
    chatDocuments && (chatDocuments.all || chatDocuments.items.length),
  );
  const [mentionQuery, setMentionQuery] = useState<string | null>(null);
  const documentMentions = useDocumentMentions(
    id,
    mentionQuery,
    chatDocuments,
    setError,
  );
  // Keep going (5.6 K1): the ∞ switch makes the next message the aim; while a
  // run goes on its row shows instead.
  const [keepGoing, setKeepGoing] = useState(false);
  const [keepGoingLive, setKeepGoingLive] = useState(false);
  useEffect(() => {
    setKeepGoing(false);
    setKeepGoingLive(false);
  }, [id]);
  const [composerCursor, setComposerCursor] = useState(0);
  const [composerSnapshot, setComposerSnapshot] =
    useState<ConversationComposer | null>(null);
  const [composerBusy, setComposerBusy] = useState(false);
  const [skillsOpen, setSkillsOpen] = useState(false);
  const toolbarRef = useRef<HTMLDivElement>(null);
  const composerFieldRef = useRef<HTMLDivElement>(null);
  // A narrow composer (phones, a squeezed chat) is two rows: the text full
  // width, then + · chips · voice or send, with the model, approvals and
  // context usage under +.
  const [singleLine, setSingleLine] = useState(false);
  useLayoutEffect(() => {
    const composer = toolbarRef.current?.closest('.composer');
    if (!composer) return;
    const measure = (width: number) => {
      // A hidden conversation (Home, a route) measures 0: keep the mode.
      if (width <= 0) return;
      setSingleLine(width < SINGLE_LINE_COMPOSER);
    };
    measure(composer.getBoundingClientRect().width);
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(([entry]) =>
      measure(entry.contentRect.width),
    );
    observer.observe(composer);
    return () => observer.disconnect();
  }, [id]);
  useNoticeClearance(() => toolbarRef.current?.closest('.composer'), [id]);
  // The field grows from one line; width changes re-measure.
  const fitComposer = useCallback(
    () => fitField(composerRef.current, 24, 240),
    [],
  );
  useLayoutEffect(fitComposer, [draft.text, id, fitComposer]);
  useEffect(() => {
    const composer = composerRef.current;
    if (!composer || typeof ResizeObserver === 'undefined') return;
    let width = composer.clientWidth;
    const observer = new ResizeObserver(() => {
      if (composer.clientWidth === width) return;
      width = composer.clientWidth;
      fitComposer();
    });
    observer.observe(composer);
    return () => observer.disconnect();
  }, [id, fitComposer]);
  const generation = state.projection?.generation;
  const running = generation && !generation.quiesced;
  // The last turn that settled, kept while the next one runs.
  const [settledTurn, setSettledTurn] = useState('');
  if (!running && generation && generation.generation_id !== settledTurn)
    setSettledTurn(generation.generation_id);
  // Stop and Send share a place, and in a narrow composer Send, Keep going
  // and Talk move when the draft starts or empties. Stop itself never waits.
  const composerActionsRef = useRef<HTMLDivElement>(null);
  const draftEmpty = !draft.text.trim();
  const freshPress = useFreshPress(
    composerActionsRef,
    `${running ? 'stop' : 'send'}${singleLine ? (draftEmpty ? ':empty' : ':text') : ''}`,
    (button) =>
      singleLine
        ? !button.classList.contains('composer-stop')
        : button.matches('.composer-send, .composer-keep-going'),
    `${id} ${singleLine}`,
  );
  const controls = state.workspace?.controls;
  const resources = state.workspace?.resources ?? NO_RESOURCES;
  const defaultTargetIds = resources
    .filter(
      (resource) =>
        resource.available &&
        (resource.binding.kind === 'workspace' ||
          (resource.binding.kind === 'artifact' &&
            resources.filter((item) => item.binding.kind === 'artifact')
              .length === 1)),
    )
    .map((resource) => resource.binding.binding_id);
  const sendActionReady = Boolean(
    state.workspace?.actions.find((action) => action.action === 'send')?.ready,
  );
  // Not read yet, so nothing is known against sending: a press waits for it (U170).
  const stillOpening =
    (state.status === 'ready' || state.status === 'loading') &&
    (!historyReady || state.workspace?.conversation_id !== id);
  // A send on its way has nothing to check yet: only one whose answer never came.
  const unconfirmed = !busy || checking;
  const checkSubmit = unconfirmed && pendingSubmit;
  const checkResume = unconfirmed && pendingResume;
  const checkSteering = unconfirmed && pendingSteering;
  // The one place to find out, above the message box on every screen: nothing
  // else can be sent until it is known, so it can't be dismissed.
  const toCheck = checkSteering
    ? {
        claim: checkSteering,
        scope: steeringKey,
        read: () => queueMessage(),
        label: 'Check if it’s waiting',
        what: 'your message is waiting',
      }
    : checkSubmit
      ? {
          claim: checkSubmit,
          scope: submitKey,
          read: recover,
          label: 'Check if it was sent',
          what: 'your message was sent',
        }
      : checkResume
        ? {
            claim: checkResume,
            scope: resumeKey,
            read: () => resume(true),
            label: 'Check if it resumed',
            what: 'Resume went through',
          }
        : null;
  const stillUnknown = toCheck?.claim.commandId === checked;
  // Lost on its way: found out once Row-Bot can be reached. One this page sent goes again; one from before a
  // reload is only asked about.
  useOnceBack(
    state.status === 'ready',
    toCheck ? toCheck.claim.commandId : '',
    () => {
      if (toCheck && !busy && !receiptOperation.current) void check(toCheck);
    },
  );
  const composerStateReason = checkSteering
    ? 'Checking whether your waiting message went through before another message can be sent.'
    : checkSubmit
      ? 'Checking whether your last message went through before another message can be sent.'
      : checkResume
        ? 'Checking whether Resume went through before another action can start.'
        : pendingSkill
          ? 'Checking whether the skill change went through before another change can start.'
          : talkBusy
            ? 'Voice controls are finishing before another message can be sent.'
            : busy
              ? 'Finishing the current conversation action.'
              : running
                ? 'Row-Bot is answering. Anything you send now waits until it finishes, or stop it.'
                : stillOpening
                  ? ''
                  : state.status !== 'ready'
                    ? 'Reconnect to send. Your draft remains on this device.'
                    : !sendActionReady
                      ? state.workspace?.model_status?.state === 'unavailable'
                        ? `The model is unavailable: ${state.workspace.model_status.reason || "it isn't ready right now"}. ${state.workspace.model_status.fix === 'reconnect' ? 'Reconnect or choose another model; your' : 'Your'} message stays here.`
                        : 'Choose a model to send. Your message stays here.'
                      : '';
  const rows = (state.history ?? state.projection)?.rows ?? EMPTY_ROWS;
  // A helper this chat started waits on an approval: its card shows here
  // even when no notice reached the transcript, so no helper waits on an
  // approval nobody can see (B348). So does this chat's own agent work
  // waiting in the background: no notice is written on its paused turn
  // (R15). Read once the first screen is up.
  const approvalsFeed = usePendingApprovals(
    backgroundReady ? controller.pendingApprovals : undefined,
  );
  const helperApprovals = useMemo(
    () =>
      (approvalsFeed.page?.items ?? [])
        .filter(
          (item) =>
            (item.parent_conversation_id === id ||
              (item.source === 'agent' &&
                !item.parent_conversation_id &&
                item.conversation_id === id)) &&
            !rows.some((row) => row.approval_id === item.id),
        )
        // A helper asks by its name; this chat's own work asks as Row-Bot.
        .map((item) =>
          item.parent_conversation_id ? item : { ...item, title: 'Row-Bot' },
        ),
    [approvalsFeed.page, id, rows],
  );
  // This turn's own card counts at once, before the list is read again.
  const turnCard =
    generation?.status === 'waiting_approval' ? generation.approval_id : null;
  const waitingApprovals = useMemo(
    () =>
      approvalsFeed.page
        ? new Set([
            ...approvalsFeed.page.items.map((item) => item.id),
            ...(turnCard ? [turnCard] : []),
          ])
        : undefined,
    [approvalsFeed.page, turnCard],
  );
  const lastAgentActivity =
    state.activity
      .filter((record) => record.event.type === 'agent.activity')
      .at(-1)?.event.event_id ?? '';
  useEffect(() => {
    // A helper paused or went on: read the waiting approvals now.
    if (lastAgentActivity) readPendingApprovalsNow(controller.pendingApprovals);
  }, [controller.pendingApprovals, lastAgentActivity]);
  useEffect(() => {
    if (
      pending?.conversation === id &&
      rows.some((row) => row.message_id === pending.id)
    )
      setPending(null);
  }, [id, pending, rows]);
  // Rows loaded by scrolling up sit above the live window; history pages
  // (from a search jump) replace it.
  const earlierRows = state.history ? EMPTY_ROWS : state.earlier;
  const transcriptRows = useMemo(() => {
    if (!earlierRows.length) return rows;
    const live = new Set(rows.map((row) => row.id));
    return [...earlierRows.filter((row) => !live.has(row.id)), ...rows];
  }, [earlierRows, rows]);
  // Tool results fold into their parent; charts and generated media hoist
  // onto it and render once (B4, B22).
  // A step the live turn finished (a question just answered) reads as finished in its saved row, with its
  // card in place, before the reply that follows it (N4).
  // A long turn's first steps can be saved further up than the rows here: they are no longer live.
  const liveActivity = useMemo(
    () => withoutSavedAbove(transcriptRows, state.activity),
    [transcriptRows, state.activity],
  );
  const finishedSteps = finishedLiveSteps(liveActivity);
  const finishedKey = [...finishedSteps.keys()].join();
  // The turn in flight reads in the order it happened: each step's words,
  // its tool steps and what they made, then the next step (5.3.3).
  const live = useMemo(
    () =>
      liveTurn(
        settleFinishedSteps(transcriptRows, finishedSteps),
        liveActivity,
        Boolean(running),
      ),
    // finishedKey stands for finishedSteps: they change together.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [transcriptRows, finishedKey, liveActivity, Boolean(running)],
  );
  const shownItems = useRef<TranscriptItem[]>([]);
  const items = useMemo(() => {
    shownItems.current = keepUnchanged(
      shownItems.current,
      buildTranscript(live.rows),
    );
    return shownItems.current;
  }, [live.rows]);
  const earlierIds = useMemo(
    () => new Set(earlierRows.map((row) => row.id)),
    [earlierRows],
  );
  // A chat opens with its newest messages, then draws the ones above them.
  const [opening, setOpening] = useState<Opening | null>(null);
  if (state.loadingConversation || state.history) {
    if (opening) setOpening(null);
  } else if (items.length && opening?.conversation !== id) {
    const older = items.slice(0, -NEWEST_FIRST).map((item) => item.row.id);
    setOpening({
      conversation: id,
      older: new Set(older),
      drawn: !older.length,
    });
  }
  const olderIds = opening?.conversation === id ? opening.older : NO_IDS;
  const olderWaiting = olderIds.size > 0 && !opening?.drawn;
  const hasLiveTranscript =
    items.length > 0 || Boolean(pending) || Boolean(running);
  // Steps still running (or with no model step to sit under) show on the
  // turn's live line at its end; finished ones sit under their step.
  const liveTraceGroups = live.running;
  const approvalEvent = [...state.activity]
    .reverse()
    .find(
      (record) =>
        record.event.type === 'approval.required' &&
        record.event.payload.approval_id === generation?.approval_id,
    );
  // The turn waits on Row-Bot's question card: it reads as a question, never
  // an approval (R7). The live event says so; after a reload the waiting list does.
  const waitingOnQuestion = Boolean(
    generation?.status === 'waiting_approval' &&
    generation.approval_id &&
    ((approvalEvent?.event.type === 'approval.required' &&
      (approvalEvent.event.payload.questions?.length ?? 0) > 0) ||
      approvalsFeed.page?.items.some(
        (item) =>
          item.id === generation.approval_id && item.kind === 'question',
      )),
  );
  // Row-Bot's browser shows as a live step while the turn uses it, on every
  // signed-in device; tapping it opens the Browser pane (N12-A).
  // The turn's tool steps settle into the transcript as they're saved, so this
  // follows the turn's own steps (settled or live), not only steps in flight.
  const turnStart = turnBegins(rows);
  const browserLive =
    Boolean(
      generation &&
      (!generation.quiesced || generation.status === 'waiting_approval'),
    ) &&
    (live.all.some((group) => group.kind === 'browser') ||
      rows
        .slice(turnStart + 1)
        .some((row) => row.traces?.some((group) => group.kind === 'browser')) ||
      state.activity.some(
        (record) =>
          record.event.type === 'tool.activity' &&
          record.event.payload.group_kind === 'browser' &&
          record.event.payload.pass_id === generation?.pass_id,
      ));
  // What the browser waits on ("Waiting for your bank"), for the live step line.
  const [browserWait, setBrowserWait] = useState('');
  // Row-Bot starting to use the browser in the chat on screen opens the Browser
  // pane beside it, once a turn: the person sees what it does (and where to
  // sign in) without looking for it. Closed again, it stays closed that turn.
  // On a narrow window the pane would cover the chat, so the step's Open stays.
  const browserOpenedFor = useRef('');
  const openBrowserForTurn = useEffectEvent(() => manageBrowser());
  // A turn is the person's message it answers: an approval resumes it under a
  // new generation, and a pane the person closed stays closed for all of it.
  const browserTurn = browserLive
    ? `${id ?? ''}:${rows[turnStart]?.id ?? generation?.generation_id ?? ''}`
    : '';
  useEffect(() => {
    if (!browserTurn || compactPlacement) return;
    if (browserOpenedFor.current === browserTurn) return;
    browserOpenedFor.current = browserTurn;
    openBrowserForTurn();
  }, [browserTurn, compactPlacement]);
  // Computer use shows as a card while this conversation's turn holds the
  // computer; only this computer's owner sees it (other devices keep the
  // trace). The turn using the computer, or asking to, is what to follow.
  const computerLocal = Boolean(
    state.handshake?.application_capabilities?.includes('computer:interactive'),
  );
  const computer = useComputerUse({
    conversationId: id && computerLocal && !state.history ? id : '',
    watch:
      live.all.some((group) => group.kind === 'computer') ||
      (approvalEvent?.event.type === 'approval.required' &&
        approvalEvent.event.payload.action_label === 'Computer activity'),
    generationId: generation?.generation_id ?? '',
    turnKey: `${generation?.generation_id ?? ''}:${generation?.status ?? ''}`,
    load: controller.computerUse,
  });
  // The person is using the computer: Row-Bot goes on by itself once they stop.
  const computerPause =
    Boolean(computer.snapshot?.active) && computer.snapshot?.state === 'paused';
  const heldTurn: HeldTurn =
    state.history || generation?.status !== 'waiting_approval' || computerPause
      ? ''
      : waitingOnQuestion
        ? 'question'
        : 'approval';
  // A computer step's row says what is happening, as the browser's step does.
  const computerLine = !computer.snapshot?.active
    ? ''
    : computer.snapshot.state === 'waiting_approval'
      ? 'Waiting for your OK'
      : computer.snapshot.state === 'paused'
        ? 'Paused while you use the computer'
        : computer.snapshot.app
          ? `Using ${computer.snapshot.app}`
          : '';
  const lastActivity = state.activity.at(-1)?.event;
  const thinkingActive =
    Boolean(running) &&
    lastActivity?.type === 'generation.activity' &&
    lastActivity.payload.state !== 'reading';
  const readingDocument =
    running &&
    lastActivity?.type === 'generation.activity' &&
    lastActivity.payload.state === 'reading'
      ? readingLabel(lastActivity.payload.done, lastActivity.payload.total)
      : undefined;
  const writingTool =
    thinkingActive &&
    lastActivity?.type === 'generation.activity' &&
    lastActivity.payload.state === 'writing'
      ? writingLabel(
          lastActivity.payload.tool ?? '',
          lastActivity.payload.bytes ?? 0,
        )
      : undefined;
  const answering = Boolean(running) && answerStreaming(rows, state.activity);
  // What a reply's silent wait is: Row-Bot's own look through the memories,
  // or a local model's, when its server says (P1-6c). The
  // newest word from the model's side, whatever else the turn reports.
  const lastModelWord = state.activity
    .filter(({ event }) =>
      ['generation.wait', 'generation.activity', 'tool.activity'].includes(
        event.type,
      ),
    )
    .at(-1)?.event;
  const modelWait =
    running &&
    lastModelWord?.type === 'generation.wait' &&
    lastModelWord.payload.phase !== 'model'
      ? lastModelWord.payload.phase
      : undefined;
  // The sidebar row follows this conversation's agents and turn as they end,
  // not only its 15 s re-read (B302).
  const lastAgentEvent = state.activity
    .filter((record) => record.event.type === 'agent.activity')
    .at(-1)?.event.event_id;
  const runningNow = Boolean(running);
  // What the row was last read for: opening a chat has just read it.
  const rowRead = useRef({ id, lastAgentEvent, runningNow });
  useEffect(() => {
    const last = rowRead.current;
    rowRead.current = { id, lastAgentEvent, runningNow };
    if (!id || last.id !== id) return;
    const agentReported =
      lastAgentEvent && lastAgentEvent !== last.lastAgentEvent;
    if (!agentReported && !(last.runningNow && !runningNow)) return;
    const abort = new AbortController();
    controller
      .refreshListedConversation(id, abort.signal)
      .catch(() => undefined);
    return () => abort.abort();
  }, [controller, id, lastAgentEvent, runningNow]);
  useEffect(() => {
    const composer = state.workspace?.composer;
    if (composer?.conversation_id === id) setComposerSnapshot(composer);
    else setComposerSnapshot(null);
  }, [id, state.workspace?.composer]);
  useEffect(() => {
    if (!id || !state.workspace?.composer || state.status !== 'ready') return;
    const selection = controller.getSelectionVersion();
    const abort = new AbortController();
    const timer = setTimeout(() => {
      void controller
        .composer(id, { command_limit: 256 }, abort.signal)
        .then((value) => {
          if (
            !abort.signal.aborted &&
            selection === controller.getSelectionVersion() &&
            controller.getSnapshot().selectedConversationId === id
          )
            setComposerSnapshot(value);
        })
        .catch((cause) => {
          if (abort.signal.aborted) return;
          const problem = clientError(cause);
          // Nobody asked for this read, and it goes again with the next change or once the line is back. A line
          // that stays down has its own notice, and what the person pressed says so itself.
          if (problem.code !== 'network_unavailable') setError(problem.message);
        });
    }, 240);
    return () => {
      clearTimeout(timer);
      abort.abort();
    };
  }, [controller, id, setError, state.status, state.workspace?.composer]);

  function replaceSlashToken(
    token: { start: number; end: number },
    replacement = '',
    refocus = true,
  ) {
    if (!id) return;
    const current = controller.getDraft(id);
    const next =
      current.text.slice(0, token.start) +
      replacement +
      current.text.slice(token.end);
    const cursor = token.start + replacement.length;
    controller.setDraft(id, { ...current, text: next });
    setComposerCursor(cursor);
    if (!refocus) return;
    requestAnimationFrame(() => {
      composerRef.current?.focus({ preventScroll: true });
      composerRef.current?.setSelectionRange(cursor, cursor);
    });
  }

  const skillReceipt = (claim: PendingCommand) =>
    controller.receipt(claim.commandId).catch((cause: unknown) => {
      if (clientError(cause).code === 'not_found') return null;
      throw cause;
    });
  // Back after a lost line, what became of a skill change is found out without a press.
  useOnceBack(
    state.status === 'ready',
    pendingSkill && !composerBusy ? pendingSkill.commandId : '',
    () => {
      if (!pendingSkill) return;
      void skillReceipt(pendingSkill).then(
        (receipt) => {
          if (receipt?.status === 'admitting') return;
          commandReceipts.clear(skillKey, pendingSkill.commandId);
          void controller.refreshWorkspace();
        },
        () => undefined,
      );
    },
  );
  async function skillAction(
    skillActionName: 'activate' | 'remove' | 'reset',
    skillId = '',
  ) {
    if (
      !id ||
      !composerSnapshot ||
      !state.conversation ||
      composerBusy ||
      running
    )
      return;
    setComposerBusy(true);
    try {
      let claim: PendingCommand | null = commandReceipts.read(skillKey);
      // Whether the last change went through. One Row-Bot never got is let go: this press counts.
      const known = claim && (await skillReceipt(claim));
      const checking = Boolean(known);
      if (claim && !known) {
        commandReceipts.clear(skillKey, claim.commandId);
        claim = null;
      }
      if (!claim) {
        claim = { commandId: crypto.randomUUID(), steeringId: null };
        commandReceipts.reserve(skillKey, claim);
        setSkillClaim({ key: skillKey, claim });
      }
      const receipt =
        known ||
        (await controller.intent(
          id,
          'conversation.skills',
          {
            action: skillActionName,
            composer_revision: composerSnapshot.composer_revision,
            skill_id: skillId,
          },
          state.conversation.revision,
          claim.commandId,
        ));
      if (receipt.command_id !== claim.commandId)
        throw { code: 'operation_uncertain' };
      if (receipt.status !== 'completed' && receipt.status !== 'accepted') {
        if (receipt.status === 'rejected') {
          commandReceipts.clear(skillKey, claim.commandId);
          setSkillClaim(null);
        }
        throw { code: receipt.code || 'operation_uncertain' };
      }
      commandReceipts.clear(skillKey, claim.commandId);
      setSkillClaim(null);
      await controller.refreshWorkspace();
      const fresh = await controller.composer(id, { command_limit: 256 });
      if (controller.getSnapshot().selectedConversationId === id)
        setComposerSnapshot(fresh);
      setError('');
      // A skill named in an empty message turns on for the chat: nothing in
      // the composer shows it, so say it. The picker's own list shows it there.
      if (!checking && !skillsOpen && skillActionName === 'activate') {
        const name = fresh.active_skills.find(
          (skill) => skill.id === skillId,
        )?.display_name;
        if (name)
          overlay.notify(`${name} is on in this chat.`, undefined, {
            label: 'Undo',
            onAction: () => void skillActionRef.current('remove', skillId),
          });
      }
    } catch (cause) {
      setError(clientError(cause).message);
      await controller.refreshWorkspace();
    } finally {
      setComposerBusy(false);
    }
  }
  const skillActionRef = useRef(skillAction);
  useLayoutEffect(() => {
    skillActionRef.current = skillAction;
  });

  async function runSlashArgument(
    { command, argument }: SlashArgument,
    typed = draft,
  ) {
    if (!id || !state.workspace || !controls || !state.conversation) return;
    const target = id;
    // The files in the message box when it was sent: Keep going takes them.
    const files = command.handler_kind === 'goal' ? typed.attachments : [];
    // What was typed since stays in the box.
    const clear = (sent: typeof files = []) =>
      leavesBox(target, { text: typed.text, attachments: sent });
    // The chat's own thinking levels, for /reasoning and a helper on its model.
    const chatReasoning =
      state.workspace.reasoning?.model_ref ===
      controls.model_selection?.model_ref
        ? state.workspace.reasoning
        : null;
    const notALevel = (value: string) =>
      chatReasoning?.available
        ? `“${value}” isn't a thinking level for this model. Try ${chatReasoning.choices.map((item) => item.label).join(', ')}.`
        : 'This model has no thinking levels to choose from.';
    if (command.handler_kind === 'agent') {
      // A helper on the chat's model takes one of its levels (B386).
      const option = agentReasoningOption(argument);
      if (
        option &&
        !option.otherModel &&
        !(
          option.value.toLocaleLowerCase() === 'budget' ||
          reasoningChoice(option.value, chatReasoning)
        )
      ) {
        setError(notALevel(option.value));
        return;
      }
    }
    setBusy(true);
    going.current = typed;
    startsGoing.current = command.handler_kind === 'goal';
    try {
      if (command.handler_kind === 'reasoning') {
        const reasoning = chatReasoning;
        if (['', 'status'].includes(argument.toLocaleLowerCase())) {
          // A bare "/reasoning" says the level and the choices, as channels do.
          const status = reasoningStatus(reasoning);
          if (!status) {
            setError(notALevel(argument));
            return;
          }
          clear();
          overlay.notify(status);
          return;
        }
        const choice = reasoningChoice(argument, reasoning);
        if (!reasoning?.available || !choice) {
          setError(notALevel(argument));
          return;
        }
        await controller.intent(
          target,
          'conversation.controls',
          {
            model_selection: controls.model_selection,
            runtime_mode: controls.runtime_mode,
            profile_id: controls.profile_id,
            approval_mode: controls.approval_mode,
            reasoning: {
              model_ref: reasoning.model_ref,
              capability_revision: reasoning.capability_revision,
              selection: choice.selection,
            },
          },
          state.workspace.revision,
        );
        clear();
        overlay.notify(`Thinking: ${choice.label}`);
      } else if (command.handler_kind === 'profile') {
        const choice = profileChoice(
          argument,
          profileChoices(state.workspace.profiles ?? []),
        );
        if (!choice) {
          setError(`No agent profile is called “${argument}”.`);
          return;
        }
        await updateControls({ profile_id: choice.id });
        clear();
        overlay.notify(`Agent profile: ${choice.label}`);
      } else if (command.handler_kind === 'goal') {
        const request = goalRequest(argument);
        const page = await controller.goals(target, '');
        if (!page) throw { code: 'capability_unavailable' };
        if (request.operation !== 'start' && !page.current_goal_id) {
          setError(
            'Nothing is keeping going here. Type /keepgoing and what to do.',
          );
          return;
        }
        const start = request.operation === 'start';
        const check = start ? request.check : undefined;
        const objective = start ? request.objective : '';
        if (start && !objective) {
          setError('Say what to do before “check:”.');
          return;
        }
        const payload = {
          conversation_id: target,
          goal_id: page.current_goal_id,
          revision: page.current_revision,
          operation: request.operation,
          objective: start ? objective : null,
          reason: start ? null : '',
          ...(check ? { check_command: check } : {}),
          // They show with the person's message, and the first step reads them.
          ...(start && files.length
            ? { attachment_refs: files.map((item) => item.attachment_ref) }
            : {}),
        };
        const review = await controller.reviewGoal(target, payload);
        if (!review) throw { code: 'capability_unavailable' };
        const apply = async () => {
          const receipt = await controller.executeGoal(target, {
            command_id: crypto.randomUUID(),
            type: 'goal.control',
            payload: { ...payload, review_id: review.review_id },
          });
          if (receipt.status !== 'completed') {
            setError("That change wasn't confirmed. Try again.");
            return;
          }
          resetKeepGoing(target);
          clear(start ? files : []);
          // Starting needs no notice: the Keep going row shows it at once.
          if (start) setKeepGoing(false);
          else
            overlay.notify(
              {
                pause: 'Paused.',
                resume: 'Keeping going.',
                clear: 'Stopped.',
                complete: 'Marked done.',
                edit: 'Done when changed.',
              }[request.operation] ?? '',
            );
        };
        if (check) {
          // The person's Confirm of where the check runs is its approval (B3).
          overlay.open({
            title: 'Keep going with a check?',
            description: objective,
            content: (
              <GoalCheckConfirm
                review={review}
                onCancel={() => overlay.close()}
                onStart={() => {
                  overlay.close();
                  apply().catch((cause) =>
                    setError(clientError(cause).message),
                  );
                }}
              />
            ),
          });
          return;
        }
        await apply();
      } else if (command.handler_kind === 'watch') {
        // A public page or a command that only reads is set here, with no
        // model call; a command that needs approval goes to the model, whose
        // card asks (B4).
        const request = watchRequest(argument);
        if (request.kind === 'invalid') {
          setError(request.message);
          return;
        }
        if (request.kind !== 'direct') return;
        try {
          await controller.setWatch(target, {
            mode: request.mode,
            target: request.target,
            every_minutes: request.everyMinutes,
          });
        } catch (cause) {
          if (clientError(cause).code !== 'watch_needs_approval') throw cause;
          const text = `/watch ${argument}`;
          clear();
          setBusy(false);
          send(text, true);
          return;
        }
        clear();
        overlay.notify(
          'Watching. Row-Bot speaks up here only when it changes.',
        );
      } else if (command.handler_kind === 'agent') {
        await controller.intent(
          target,
          'agent.start',
          { text: argument },
          state.conversation.revision,
        );
        clear();
        overlay.notify(
          'Agent started. Follow it in Conversation details › Agents.',
        );
      }
      setError('');
    } catch (cause) {
      setError(clientError(cause).message);
    } finally {
      going.current = null;
      startsGoing.current = false;
      setBusy(false);
    }
  }

  async function chooseSlash(
    command: SlashCommandSpec,
    token: { start: number; end: number },
  ) {
    if (!id) return;
    if (command.handler_kind === 'open_skills') {
      // The list takes the keyboard, and closes when the message box takes it back.
      replaceSlashToken(token, '', false);
      setSkillsOpen(true);
      return;
    }
    if (command.handler_kind === 'activate_skill' && command.skill_id) {
      // A skill named in a message is used for that message; the Skills
      // menu (or the command on its own) keeps one on for the whole chat.
      const rest = controller.getDraft(id).text;
      if (rest.slice(0, token.start).trim() || rest.slice(token.end).trim()) {
        replaceSlashToken(token, `${command.token} `);
        return;
      }
      replaceSlashToken(token);
      await skillAction('activate', command.skill_id);
      return;
    }
    if (command.handler_kind === 'skill_reset') {
      replaceSlashToken(token);
      await skillAction('reset');
      return;
    }
    if (command.handler_kind === 'noskill') {
      const removable =
        composerSnapshot?.active_skills.filter((skill) => skill.removable) ??
        [];
      if (removable.length === 1) {
        replaceSlashToken(token);
        await skillAction('remove', removable[0].id);
      } else replaceSlashToken(token, '/noskill ');
      return;
    }
    if (command.handler_kind === 'new_thread') {
      replaceSlashToken(token);
      onNewChat();
      return;
    }
    if (command.handler_kind === 'stop_generation') {
      replaceSlashToken(token);
      if (running) await action('conversation.stop');
      else overlay.notify('No response is currently running.');
      return;
    }
    if (command.handler_kind === 'export') {
      replaceSlashToken(token);
      manageConversation();
      return;
    }
    const profileSession = goalProfileOwner?.get();
    if (command.handler_kind === 'profiles' && profileSession) {
      // The reviewed profile library, not a text summary (B10).
      replaceSlashToken(token);
      openAgentProfiles({
        overlay,
        controller,
        session: profileSession,
        returnFocusTo: composerRef.current,
        onStartProfileChat,
      });
      return;
    }
    if (
      ['status', 'tools', 'profiles', 'agents', 'help'].includes(
        command.handler_kind,
      )
    ) {
      replaceSlashToken(token);
      try {
        const result = await controller.composerCommand(
          id,
          command.handler_kind as
            'status' | 'tools' | 'profiles' | 'agents' | 'help',
        );
        overlay.open({
          title: result.title,
          description: command.description,
          content: <SafeMarkdown text={result.text} />,
        });
      } catch (cause) {
        setError(clientError(cause).message);
      }
      return;
    }
    replaceSlashToken(token, `${command.token} `);
  }
  function scrollToLatest() {
    const transcript = transcriptRef.current;
    if (!transcript) return;
    const chatContent = chatContentRef.current;
    if (chatContent) {
      const contentBounds = chatContent.getBoundingClientRect();
      const transcriptBounds = transcript.getBoundingClientRect();
      if (transcriptBounds.top < contentBounds.top)
        chatContent.scrollTop -= contentBounds.top - transcriptBounds.top;
      else if (transcriptBounds.bottom > contentBounds.bottom)
        chatContent.scrollTop += transcriptBounds.bottom - contentBounds.bottom;
    }
    transcript.scrollTop = Math.max(
      0,
      transcript.scrollHeight - transcript.clientHeight,
    );
    pinnedGeometry.current = {
      height: transcript.scrollHeight,
      client: transcript.clientHeight,
      width: transcript.clientWidth,
    };
  }
  useLayoutEffect(() => {
    // Another chat, the live chat after its history, or this one read anew:
    // it opens at its newest.
    if (
      scrollOwner.current !== id ||
      (wasHistory.current && !state.history) ||
      state.loadingConversation
    ) {
      followingLatest.current = true;
      setShowLatest(false);
    }
    scrollOwner.current = id;
    wasHistory.current = Boolean(state.history);
    if (!hasLiveTranscript) {
      if (transcriptRef.current) transcriptRef.current.scrollTop = 0;
      if (chatContentRef.current) chatContentRef.current.scrollTop = 0;
    } else if (
      !state.history &&
      !state.loadingConversation &&
      followingLatest.current
    )
      scrollToLatest();
  }, [
    id,
    rows,
    hasLiveTranscript,
    olderWaiting,
    state.history,
    state.loadingConversation,
  ]);
  const olderAnchor = useRef<RowPlace | null>(null);
  useLayoutEffect(() => {
    const transcript = transcriptRef.current;
    if (!transcript) return;
    if (!olderWaiting) {
      // Someone who scrolled up meanwhile stays on the same message.
      if (!followingLatest.current) keepPlace(transcript, olderAnchor.current);
      olderAnchor.current = null;
      return;
    }
    const drawn = () =>
      setOpening((current) => current && { ...current, drawn: true });
    // Too few to fill the window: the rest comes before anything shows.
    if (transcript.scrollHeight <= transcript.clientHeight) {
      drawn();
      return;
    }
    const frame = requestAnimationFrame(() => startTransition(drawn));
    // A reply being written can keep interrupting it: never much later.
    const latest = window.setTimeout(drawn, OLDER_WITHIN_MS);
    return () => {
      cancelAnimationFrame(frame);
      window.clearTimeout(latest);
    };
  }, [id, olderWaiting]);
  useLayoutEffect(() => {
    const transcript = transcriptRef.current;
    const content = transcriptContentRef.current;
    if (!transcript || !content || typeof ResizeObserver === 'undefined')
      return;
    let active = true;
    const observer = new ResizeObserver(() => {
      // Media and pane resizing can change geometry without changing rows.
      // Never pull an older/history reader back to the live end.
      if (
        active &&
        !state.history &&
        !state.loadingConversation &&
        hasLiveTranscript &&
        followingLatest.current
      )
        scrollToLatest();
    });
    observer.observe(transcript);
    observer.observe(content);
    return () => {
      active = false;
      observer.disconnect();
    };
  }, [id, state.history, state.loadingConversation, hasLiveTranscript]);
  // An empty chat taller than its space (a phone, with the Waiting strip under
  // it) fades at the edge that hides more of it, so a suggestion cut at the
  // edge reads as more to scroll to, never as covered. Its live transcript
  // keeps to the latest instead.
  const [emptyClipped, setEmptyClipped] = useState('');
  useLayoutEffect(() => {
    const transcript = transcriptRef.current;
    if (!transcript || hasLiveTranscript) {
      setEmptyClipped('');
      return;
    }
    const measure = () => {
      const above = transcript.scrollTop > 1;
      const below =
        transcript.scrollHeight -
          transcript.clientHeight -
          transcript.scrollTop >
        1;
      setEmptyClipped(
        above && below ? 'both' : above ? 'start' : below ? 'end' : '',
      );
    };
    measure();
    transcript.addEventListener('scroll', measure, { passive: true });
    const observer =
      typeof ResizeObserver === 'function'
        ? new ResizeObserver(measure)
        : undefined;
    observer?.observe(transcript);
    if (transcriptContentRef.current)
      observer?.observe(transcriptContentRef.current);
    return () => {
      transcript.removeEventListener('scroll', measure);
      observer?.disconnect();
    };
  }, [id, hasLiveTranscript]);
  useEffect(() => {
    // At once, not when the chat has opened: what somebody types meanwhile has nowhere else to go.
    if (
      focusConversationId &&
      focusConversationId === id &&
      !typingAheadFor(id)
    ) {
      // Not again when the field already has it: typed before the chat finished opening, a second focus()
      // lands under the cursor, and WebKit restores the field's old selection late (the text went astray).
      const field = composerRef.current;
      if (field && document.activeElement !== field) {
        field.focus();
        // After what came along from Home or the open chat: a field given its text has its cursor before it.
        if (document.activeElement === field)
          field.setSelectionRange(field.value.length, field.value.length);
      }
      // Not on screen yet, so it couldn't: once more when the chat has opened.
      if (
        document.activeElement === composerRef.current ||
        !state.loadingConversation
      )
        onComposerFocused?.();
    }
  }, [id, state.loadingConversation, focusConversationId, onComposerFocused]);
  useTypedAhead(id, composerRef, controller, onComposerFocused);
  useEffect(() => {
    if (!state.historyFocus || !state.history) return;
    const row = Array.from(
      transcriptRef.current?.querySelectorAll<HTMLElement>(
        '[data-message-id]',
      ) ?? [],
    ).find((element) => element.dataset.messageId === state.historyFocus);
    row?.scrollIntoView({ block: 'center', behavior: 'instant' });
    row?.focus({ preventScroll: true });
  }, [state.historyFocus, state.history]);
  async function dispatch(
    text?: string,
    targets: WriteTarget[] = [],
    capturedDraft?: ReturnType<typeof controller.getDraft>,
    selectedVersion = controller.getSelectionVersion(),
    retry = false,
    tapped?: Tapped,
  ) {
    if (
      !id ||
      !submitKey ||
      busy ||
      receiptOperation.current ||
      selectedVersion !== controller.getSelectionVersion() ||
      controller.getSnapshot().selectedConversationId !== id ||
      controller.getSnapshot().handshake?.instance_id !==
        state.handshake?.instance_id
    )
      return;
    const target = id,
      scope = submitKey,
      instance = state.handshake?.instance_id;
    const current = () =>
      receiptAlive.current &&
      controller.getSelectionVersion() === selectedVersion &&
      controller.getSnapshot().handshake?.instance_id === instance;
    // The line went just after the press: kept like a message lost on its way, not dropped or refused.
    const lineLost = () => {
      const now = controller.getSnapshot();
      return !now.handshake && now.status !== 'unauthorized';
    };
    receiptOperation.current = true;
    going.current = capturedDraft ?? null;
    setBusy(true);
    setUnsent(null);
    setError('');
    const pressedAt = Date.now();
    let claim: PendingCommand | null = null;
    let checking = false;
    let sendControls = controls;
    let sendRevision = state.conversation?.revision ?? '';
    // The approval level and incognito the message was sent under: it goes under no other.
    let seen: SeenChat | undefined;
    // Whether the sent text left the composer before Row-Bot had it.
    let cleared = false;
    try {
      claim = commandReceipts.read(scope);
      checking = Boolean(claim);
      if (!claim) {
        // A model or mode change that is still saving goes first, so this
        // message carries it and the revision it made (B109).
        seen = await controller.controlsSettled?.(target);
        if (
          !(
            current() ||
            (lineLost() &&
              receiptAlive.current &&
              controller.getSelectionVersion() === selectedVersion)
          ) ||
          !stillGoes(pressedAt)
        )
          return;
        if (!tapped && (await saysArrived(target))) return;
        const latest = controller.getSnapshot();
        if (latest.workspace?.conversation_id === target)
          sendControls = latest.workspace.controls;
        if (latest.conversation?.id === target)
          sendRevision = latest.conversation.revision;
        // The person's own edit of the design, saved just now, made a version of its own (U113).
        const attached = latest.workspace;
        if (attached?.conversation_id === target)
          targets = targets.map((item) => {
            const of = (rows: ResourceView[]) =>
              rows.find((row) => row.binding.binding_id === item.binding_id);
            const now = of(attached.resources);
            // Never one that writes somewhere else than what the person saw.
            return now && now.write_scope === of(resources)?.write_scope
              ? { ...item, resource_revision: now.resource_revision }
              : item;
          });
        if (!text || !capturedDraft || !sendControls?.model_selection) return;
        if (resumeKey && commandReceipts.read(resumeKey)) {
          setResumeClaim({
            key: resumeKey,
            claim: commandReceipts.read(resumeKey)!,
          });
          return;
        }
        const steering = steeringKey ? commandReceipts.read(steeringKey) : null;
        if (steering) {
          setSteeringClaim({ key: steeringKey, claim: steering });
          return;
        }
        claim = {
          commandId: crypto.randomUUID(),
          steeringId: crypto.randomUUID(),
        };
        commandReceipts.reserve(scope, claim);
        submittedDraft.current = {
          commandId: claim.commandId,
          conversation: target,
          value: capturedDraft,
        };
        setPending({ conversation: target, id: claim.steeringId!, text });
        // The sent text leaves the composer with its bubble, at once (launch
        // clips, 14 Dec: with both showing it, a busy local model's 2.4 s to
        // accept read as a stuck or doubled send). It comes back if the send
        // doesn't go through.
        if (controller.getDraft(target) === capturedDraft) {
          // Until Row-Bot has it, this browser keeps the text: a phone may close the app.
          controller.holdSending?.(target, claim.commandId, capturedDraft);
          controller.setDraft(target, { text: '', attachments: [] });
          cleared = true;
        }
        // Sending is reading the latest: the chat follows the message and its
        // reply, never leaving them behind a "new" pill (U34).
        followingLatest.current = true;
        setShowLatest(false);
        scrollToLatest();
      }
      setUnknown({ key: scope, claim });
      const sent = claim;
      // What was sent leaves the composer as soon as Row-Bot has it, not once
      // the conversation has refreshed after it (found live: an instant reply
      // showed while the sent text still waited in the composer).
      let left = false;
      const leaveComposer = (receipt: CommandReceipt) => {
        if (
          left ||
          receipt.command_id !== sent.commandId ||
          receipt.conversation_id !== target ||
          (receipt.submission_id &&
            receipt.submission_id !== sent.steeringId) ||
          (receipt.status !== 'accepted' && receipt.status !== 'completed')
        )
          return;
        left = true;
        cleared = false;
        controller.messageArrived?.(target, sent.commandId);
        const captured = submittedDraft.current;
        if (
          captured?.commandId === sent.commandId &&
          captured.conversation === target &&
          controller.getSnapshot().handshake?.instance_id === instance
        )
          leavesBox(target, captured.value);
      };
      // What didn't come from the box (Retry, a reply's button) can't have been changed in it.
      const fromBox = cleared;
      const submit = async () => {
        if (lineLost()) throw networkFailure();
        return controller.intent(
          target,
          'conversation.submit',
          {
            submission_id: sent.steeringId,
            text,
            attachment_refs: capturedDraft!.attachments.map(
              (a) => a.attachment_ref,
            ),
            model_selection: sendControls!.model_selection,
            write_targets: targets,
            // Retry runs the last message again in place, never a second copy of it.
            ...(retry ? { retry: true } : {}),
            // A reply button's words: marked as the person's tap on that reply (never a note from Row-Bot).
            // A surface's button: Row-Bot writes the message from that surface (never approval).
            // A product card's Buy: the browser stops at the shop's payment with the basket ready.
            ...(tapped
              ? 'surface' in tapped
                ? { surface_action: tapped.surface }
                : 'buy' in tapped
                  ? { buy_press: true }
                  : { tapped_choice: tapped }
              : {}),
          },
          sendRevision,
          sent.commandId,
          { onReceipt: leaveComposer, seen },
        );
      };
      const receipt = checking
        ? await settleKept(controller, sent.commandId)
        : await sendKept(
            sent.commandId,
            submit,
            () =>
              !fromBox ||
              sameDraft(controller.getDraft(target), capturedDraft!),
          );
      if (
        receipt.command_id !== claim.commandId ||
        receipt.conversation_id !== target ||
        (receipt.submission_id && receipt.submission_id !== claim.steeringId)
      )
        throw { code: 'operation_uncertain' };
      if (receipt.status === 'accepted' || receipt.status === 'completed') {
        commandReceipts.clear(scope, claim.commandId);
        leaveComposer(receipt);
        if (current()) {
          setUnknown(null);
          setError('');
          controller.showLatest();
        }
      } else if (current()) {
        const refused = notSent({ code: receipt.code });
        if (receipt.status === 'rejected' && rejectedBeforeRunning(refused)) {
          dropClaim(scope, claim.commandId);
          setError(refused);
        } else setError('');
      }
    } catch (cause) {
      // Said also when the line went with it.
      if (cause instanceof ChangeNotSavedError) staysUnsent(target, cause);
      else if (current()) {
        const safe = notSent(cause);
        if (cause instanceof ReceiptStorageError) setError(cause.message);
        else if (claim && cause instanceof NeverSentError) {
          dropClaim(scope, claim.commandId);
          setError(cause.message);
        } else if (claim && neverRan(safe, checking)) {
          // The server refused before anything ran (a message waiting, a
          // run in progress, no model...): nothing can be duplicated, so
          // the request is dropped instead of blocking the composer (B107).
          dropClaim(scope, claim.commandId);
          // The chat is read again by now, so pressing Send once more is enough.
          setError(safe);
        } else setError(claim ? '' : safe);
      }
    } finally {
      // Not taken: back in its conversation's composer, even after switching away.
      restoreComposer();
      // Still in doubt, a page opened after this one finds out, and takes the text out again.
      if (claim && commandReceipts.read(scope)?.commandId !== claim.commandId)
        controller.releaseSending?.(target, claim.commandId);
      receiptOperation.current = false;
      going.current = null;
      if (receiptAlive.current) setBusy(false);
    }
    // A send that didn't go through puts its text back, ahead of anything
    // typed since, as it was before it left the composer.
    function restoreComposer() {
      const captured = submittedDraft.current;
      if (!cleared || !claim || captured?.commandId !== claim.commandId) return;
      cleared = false;
      const now = controller.getDraft(target);
      controller.setDraft(
        target,
        now.text || now.attachments.length
          ? {
              text: `${captured.value.text}\n\n${now.text}`.trim(),
              attachments: [...captured.value.attachments, ...now.attachments],
            }
          : captured.value,
      );
      controller.sendingBack?.(target, claim.commandId);
    }
  }
  /** Whether a file is still on its way, saying so: the message would go without it. */
  function waitsForUpload() {
    const uploading = pendingUploads.filter((item) => !item.error);
    if (!uploading.length) return false;
    overlay.notify(
      `Still uploading ${uploading.length === 1 ? uploading[0].file.name : `${uploading.length} files`}. Your message is kept; send it when that’s done.`,
    );
    return true;
  }
  /** Whether a file didn't attach, asking first: the message would go without it (U59). */
  function asksAboutFailedUpload() {
    const failed = pendingUploads.filter((item) => item.error);
    if (!failed.length) return false;
    const one = failed.length === 1;
    overlay.open({
      kind: 'alert',
      title: one
        ? `Send without ${failed[0].file.name}?`
        : `Send without ${failed.length} files?`,
      description: one
        ? `It isn’t attached: ${failed[0].error} To send it too, go back and press Retry on it.`
        : 'They aren’t attached. To send them too, go back and press Retry on each.',
      confirmLabel: one ? 'Send without it' : 'Send without them',
      cancelLabel: 'Go back',
      onConfirm: () => {
        overlay.close();
        if (!id) return;
        failed.forEach((item) => uploads.dismiss(item.key));
        hold(pressOf(controller.getDraft(id)));
      },
    });
    return true;
  }
  /** A press of the box as it is: its text and files, and the chat's choices. */
  function pressOf(value: typeof draft): HeldPress {
    if (goingPress.current) return { ...goingPress.current, value };
    const turn = controller.getSnapshot().projection?.generation;
    return {
      conversationId: id!,
      value,
      at: Date.now(),
      keepsGoing: keepGoing && !startsGoing.current,
      // A card counts as soon as it waits, even while its turn is still closing.
      over:
        turn && (turn.quiesced || turn.status === 'waiting_approval')
          ? turnState(turn)
          : undefined,
      seen: controller.chatAsShown?.(id!),
    };
  }
  /** A held press that doesn't go any more: the text is still there, and the box says so. */
  function staysInBox(press: { conversationId: string; text: string }) {
    setHeld(null);
    setOpeningPrompt(null);
    setUnsent({ conversationId: press.conversationId, text: press.text });
  }
  const unsentPress = ({ conversationId, value }: HeldPress) =>
    staysInBox({ conversationId, text: value.text });
  function hold(press: HeldPress) {
    const target = press.conversationId;
    setUnsent(null);
    setHeld(press);
    if (press.settled) return;
    const mine = (now: HeldPress | null) =>
      now?.conversationId === target && now.at === press.at;
    // The model, level or agent chosen just before the press goes with it, or it doesn't go.
    Promise.resolve(controller.controlsSettled?.(target)).then(
      () => {
        const { workspace } = controller.getSnapshot();
        const model =
          workspace?.conversation_id === target
            ? workspace.controls?.model_selection?.model_ref
            : undefined;
        setHeld((now) => (mine(now) ? { ...now!, settled: true, model } : now));
      },
      (cause: unknown) => {
        setHeld((now) => (mine(now) ? null : now));
        if (cause instanceof ChangeNotSavedError) staysUnsent(target, cause);
        else setUnsent({ conversationId: target, text: press.value.text });
      },
    );
  }
  /**
   * A press that can't go this moment goes by itself as soon as it can: the
   * send before it is still finishing, as when a short answer ends sooner than
   * the reads after its message, or the line is gone (U170). True when it was
   * taken; what it says then stays in the box until it goes.
   */
  function waitsItsTurn(typed: typeof draft) {
    const lineGone =
      state.status === 'reconnecting' || state.status === 'disconnected';
    if (!id || (!busy && !receiptOperation.current && !lineGone)) return false;
    // Pressed twice: the first press is taking this very text.
    if (going.current !== typed) hold(pressOf(typed));
    return true;
  }
  /** What was typed while Row-Bot answers waits for it, with the same checks as a send. */
  function queueTyped(typed = draft) {
    // New chat is opening: as in `send`, nothing goes into this chat any more (F17).
    if (newChatOpening) return;
    if (!typed.text.trim() || waitsForUpload() || waitsItsTurn(typed)) return;
    // Said above the box, with the way to find out.
    if (pendingSteering || pendingSubmit || pendingResume) return;
    if (asksAboutFailedUpload()) return;
    void queueMessage(typed);
  }

  function send(
    example?: string,
    keepTargets = false,
    attachments: typeof draft.attachments = [],
    retry = false,
    questionChecked = false,
    tapped?: Tapped,
    keepsGoing = keepGoing,
    typed = draft,
  ) {
    const outgoing = example ? { text: example, attachments } : typed;
    // New chat is opening: what was typed goes with it, not into this chat (F17).
    if (!example && newChatOpening) return;
    if (!example && waitsForUpload()) return;
    // A message typed while Row-Bot's turn waits on one question answers it,
    // in the person's own words ("done, signed in"), and the turn goes on.
    const waiting = example || questionChecked ? null : waitingApproval(state);
    if (
      !example &&
      !waiting &&
      historyReady &&
      workspaceOpen &&
      outgoing.text.trim() &&
      waitsItsTurn(typed)
    )
      return;
    if (
      !example &&
      id &&
      outgoing.text.trim() &&
      state.status === 'ready' &&
      (waiting || sendActionReady) &&
      !pendingSteering &&
      !pendingSubmit &&
      !pendingResume &&
      asksAboutFailedUpload()
    )
      return;
    if (
      id &&
      waiting &&
      outgoing.text.trim() &&
      !outgoing.attachments.length &&
      outgoing.text.trim().length <= 500
    ) {
      void answerOrSend(waiting, outgoing, keepTargets, retry);
      return;
    }
    // Enter while the chat is still opening (its controls not read yet) is
    // kept and sent once it has opened, never dropped (R2).
    if (
      !example &&
      id &&
      outgoing.text.trim() &&
      (!historyReady || state.workspace?.conversation_id !== id)
    ) {
      setUnsent(null);
      setOpeningPrompt({
        conversationId: id,
        text: outgoing.text,
        at: Date.now(),
      });
      return;
    }
    // "/goal Ship the docs", "/reasoning high", "/profile writer",
    // "/agent <task>" run here instead of reaching the model as text (B112).
    // A message brought from Home can go as the chat opens, before the snapshot
    // below has caught up with what the chat just read.
    const opened = state.workspace?.composer;
    const commands =
      (composerSnapshot ?? (opened?.conversation_id === id ? opened : null))
        ?.commands ?? [];
    const withArgument = example
      ? null
      : slashArgument(outgoing.text, commands);
    // A watch on a public page or a command needs no model (W8): it is set
    // even while the chat's model can't answer. One the model must set (a
    // question, or a command that needs approval) still waits for it.
    if (
      id &&
      withArgument?.command.handler_kind === 'watch' &&
      watchRequest(withArgument.argument).kind !== 'model' &&
      state.status === 'ready' &&
      !pendingSteering &&
      !pendingSubmit &&
      !pendingResume
    ) {
      void runSlashArgument(withArgument, typed);
      return;
    }
    const modelStatus = state.workspace?.model_status;
    if (
      id &&
      outgoing.text.trim() &&
      state.status === 'ready' &&
      !sendActionReady &&
      modelStatus?.state === 'unavailable' &&
      !pendingSteering &&
      !pendingSubmit &&
      !pendingResume
    ) {
      // Enter on a model that can't answer says why, in the same banner a
      // refused send shows, with its fix (I15); not a silent no-op.
      const refused = clientError({ code: 'model_configuration_required' });
      setError({
        ...refused,
        message: `${modelStatus.reason || "This model isn't ready"}. Nothing was sent; your message is kept.`,
        action: modelStatus.fix === 'reconnect' ? undefined : refused.action,
      });
      return;
    }
    if (
      !id ||
      !outgoing.text.trim() ||
      pendingSteering ||
      pendingSubmit ||
      pendingResume ||
      state.status !== 'ready' ||
      !sendActionReady
    ) {
      // One that waited, and can't go after all.
      if (goingPress.current) unsentPress(goingPress.current);
      return;
    }
    if (withArgument) {
      void runSlashArgument(withArgument, typed);
      return;
    }
    // With ∞ on, the message is what to keep going on (5.6 K1).
    const keepGoingCommand = commands.find(
      (command) => command.handler_kind === 'goal',
    );
    if (
      keepsGoing &&
      keepGoingCommand &&
      !outgoing.text.trim().startsWith('/')
    ) {
      void runSlashArgument(
        { command: keepGoingCommand, argument: outgoing.text.trim() },
        typed,
      );
      return;
    }
    const commandText = outgoing.text.trim().toLocaleLowerCase();
    const exactCommand = composerSnapshot?.commands.find((command) =>
      [command.token, ...command.aliases].some(
        (token) => token.toLocaleLowerCase() === commandText,
      ),
    );
    if (exactCommand) {
      const start = outgoing.text.indexOf(outgoing.text.trim());
      void chooseSlash(exactCommand, {
        start,
        end: start + outgoing.text.trim().length,
      });
      return;
    }
    try {
      if (steeringKey && commandReceipts.read(steeringKey)) {
        setSteeringClaim({
          key: steeringKey,
          claim: commandReceipts.read(steeringKey)!,
        });
        return;
      }
    } catch (cause) {
      setError(
        cause instanceof ReceiptStorageError
          ? cause.message
          : clientError(cause).message,
      );
      return;
    }
    const targets: WriteTarget[] = (example && !keepTargets ? [] : resources)
      .filter((r) =>
        (targetSelection[id] ?? defaultTargetIds).includes(
          r.binding.binding_id,
        ),
      )
      .map((r) => ({
        kind: r.binding.kind as 'artifact' | 'workspace',
        binding_id: r.binding.binding_id,
        resource_id: r.binding.resource_id,
        binding_revision: r.binding.revision,
        resource_revision: r.resource_revision,
      }));
    const text = outgoing.text;
    const selectedVersion = controller.getSelectionVersion();
    void dispatch(text, targets, outgoing, selectedVersion, retry, tapped);
  }
  /** The waiting approval is one question: the message answers it; else it goes as usual. */
  async function answerOrSend(
    approvalId: string,
    typed: typeof draft,
    keepTargets: boolean,
    retry: boolean,
  ) {
    // Not gated on busy: the turn that asked is still the composer's send.
    if (!id || answeringQuestion.current) return;
    const target = id;
    answeringQuestion.current = true;
    let answered = false;
    try {
      const asked = await readQuestion(controller, approvalId);
      if (asked) {
        await answerQuestion(controller, asked, { other: typed.text.trim() });
        leavesBox(target, typed);
        setError('');
        answered = true;
      }
    } catch (cause) {
      const problem = clientError(cause);
      // Answered a moment ago, and the turn's news isn't here yet (N59).
      if (problem.code === 'approval_expired')
        setOpeningPrompt({
          conversationId: target,
          text: controller.getDraft(target).text,
          at: Date.now(),
          answered: approvalId,
        });
      else setError(problem.message);
      answered = true;
    } finally {
      answeringQuestion.current = false;
    }
    if (!answered) send(undefined, keepTargets, [], retry, true);
  }
  /** What was pressed, without anything typed after it: that stays in the box. */
  const asPressed = (text: string) =>
    draft.text === text ? draft : { ...draft, text };
  // A message sent while the chat was opening goes once it has opened, unless
  // it was changed meanwhile or the person left the chat (R2). One sent just
  // after its card was answered goes once the turn has moved on (N59).
  const sendOpeningPrompt = useEffectEvent((questionChecked: boolean) => {
    setOpeningPrompt(null);
    const typed = asPressed(openingPrompt!.text);
    // If it has to wait on, then from its own press.
    goingPress.current = { ...pressOf(typed), at: openingPrompt!.at };
    try {
      if (running) queueTyped(typed);
      else
        send(
          undefined,
          false,
          [],
          false,
          questionChecked,
          undefined,
          undefined,
          typed,
        );
    } finally {
      goingPress.current = null;
    }
  });
  const openingUnsent = useEffectEvent(staysInBox);
  const waitingId = waitingApproval(state);
  const workspaceOpen = Boolean(id) && state.workspace?.conversation_id === id;
  useEffect(() => {
    if (!openingPrompt) return;
    if (openingPrompt.conversationId !== id) {
      openingUnsent(openingPrompt);
      return;
    }
    if (!draft.text.startsWith(openingPrompt.text)) {
      setOpeningPrompt(null);
      return;
    }
    const left = openingPrompt.at + HELD_GOES_MS - Date.now();
    // Pressed too long ago: it stays in the box.
    if (left <= 0) {
      openingUnsent(openingPrompt);
      return;
    }
    if (!historyReady || !workspaceOpen) {
      const over = setTimeout(() => openingUnsent(openingPrompt), left);
      return () => clearTimeout(over);
    }
    if (openingPrompt.answered && openingPrompt.answered === waitingId) {
      // A card that ran out of time leaves its turn waiting: the message takes its place.
      const late = setTimeout(() => sendOpeningPrompt(true), 3000);
      return () => clearTimeout(late);
    }
    sendOpeningPrompt(false);
  }, [openingPrompt, id, draft.text, historyReady, workspaceOpen, waitingId]);
  // A press that couldn't go yet goes as the chat is by then: the turn it was
  // made in may have ended, or another begun. "Send without it" (U59), a
  // message whose turn ended while it waited for the person's own change
  // (U131), and one pressed just as an answer ended (U170). Not once its text
  // was changed or the person left the chat; what was typed after it stays.
  // Not after Stop either, nor when a card or a turn that broke off came
  // meanwhile: those have their own way on.
  const heldOff =
    Boolean(held && generation) &&
    (generation!.cancel_requested || generation!.status !== 'running') &&
    generation!.status !== 'completed' &&
    turnState(generation!) !== held?.over;
  const heldReady =
    Boolean(held?.settled) &&
    state.status === 'ready' &&
    !(running && held?.notInto === generation.generation_id) &&
    !pendingSteering &&
    !pendingSubmit &&
    !pendingResume &&
    (running
      ? !busy
      : Boolean(waitingId) ||
        (!busy &&
          (sendActionReady ||
            state.workspace?.model_status?.state === 'unavailable')));
  const letGo = useEffectEvent(unsentPress);
  const sendHeld = useEffectEvent((press: HeldPress) => {
    setHeld(null);
    try {
      if (press.seen) controller.stillAsShown?.(id!, press.seen);
    } catch (cause) {
      setError(clientError(cause));
      return;
    }
    const typed = sameDraft(draft, press.value) ? draft : press.value;
    goingPress.current = press;
    try {
      if (running) queueTyped(typed);
      else
        send(
          undefined,
          false,
          [],
          false,
          false,
          undefined,
          press.keepsGoing,
          typed,
        );
    } finally {
      goingPress.current = null;
    }
  });
  const changesHeld = (press: HeldPress) =>
    !draft.text.startsWith(press.value.text) ||
    press.value.attachments.some(
      (file) =>
        !draft.attachments.some(
          (now) => now.attachment_ref === file.attachment_ref,
        ),
    );
  const heldModel = controls?.model_selection?.model_ref;
  const settleHeld = useEffectEvent((press: HeldPress) => {
    const left = press.at + HELD_GOES_MS - Date.now();
    if (press.conversationId !== id) letGo(press);
    else if (changesHeld(press)) setHeld(null);
    else if (heldOff || left <= 0) letGo(press);
    else if (heldReady) {
      // It was meant for the model the chat was on.
      if (!running && press.model && press.model !== heldModel) letGo(press);
      else sendHeld(press);
    }
    return left;
  });
  useEffect(() => {
    if (!held) return;
    const left = settleHeld(held);
    const timer = window.setTimeout(() => letGo(held), Math.max(0, left));
    return () => window.clearTimeout(timer);
  }, [held, id, draft, heldReady, heldOff]);
  useEffect(() => {
    if (unsent?.conversationId === id && unsent?.text !== draft.text)
      setUnsent(null);
  }, [unsent, id, draft.text]);
  // Mostly it is gone before anyone could read why it waits.
  const [heldShown, setHeldShown] = useState(false);
  const holding = Boolean(held || openingPrompt);
  useEffect(() => {
    setHeldShown(false);
    if (!holding) return;
    const timer = window.setTimeout(() => setHeldShown(true), HELD_SHOWN_MS);
    return () => window.clearTimeout(timer);
  }, [holding]);
  const sendFirstPrompt = useEffectEvent((text: string) =>
    send(
      undefined,
      false,
      [],
      false,
      false,
      undefined,
      undefined,
      asPressed(text),
    ),
  );
  useEffect(() => {
    if (
      !firstPrompt ||
      firstPrompt.conversationId !== id ||
      firstPromptSent.current === id ||
      !historyReady ||
      state.status !== 'ready' ||
      !sendActionReady ||
      !controls?.model_selection ||
      busy ||
      talkBusy ||
      pendingSubmit ||
      pendingSteering ||
      pendingResume ||
      !draft.text.startsWith(firstPrompt.text) ||
      draft.attachments.length
    )
      return;
    firstPromptSent.current = id;
    onFirstPromptConsumed?.(id);
    if (stillGoes(firstPrompt.at)) sendFirstPrompt(firstPrompt.text);
  }, [
    firstPrompt,
    id,
    historyReady,
    state.status,
    sendActionReady,
    controls,
    busy,
    talkBusy,
    pendingSubmit,
    pendingSteering,
    pendingResume,
    draft,
    onFirstPromptConsumed,
  ]);
  // Edit and resend (B5) sends the edited text through the normal send, in
  // the new conversation, with the edited message's files.
  const sendForkPrompt = useEffectEvent((text: string, keepsGoing: boolean) =>
    send(
      undefined,
      false,
      [],
      false,
      false,
      undefined,
      keepsGoing || undefined,
      asPressed(text),
    ),
  );
  useEffect(() => {
    if (
      !forkPrompt ||
      forkPrompt.conversationId !== id ||
      !historyReady ||
      state.status !== 'ready' ||
      !sendActionReady ||
      !controls?.model_selection ||
      busy ||
      talkBusy ||
      pendingSubmit ||
      pendingSteering ||
      pendingResume ||
      !draft.text.startsWith(forkPrompt.text)
    )
      return;
    setForkPrompt(null);
    if (stillGoes(forkPrompt.at))
      sendForkPrompt(forkPrompt.text, Boolean(forkPrompt.keepGoing));
    // Too long ago to go by itself: it waits in the box, still to keep going on.
    else if (forkPrompt.keepGoing) setKeepGoing(true);
  }, [
    forkPrompt,
    id,
    historyReady,
    state.status,
    sendActionReady,
    controls,
    busy,
    talkBusy,
    pendingSubmit,
    pendingSteering,
    pendingResume,
    draft,
  ]);
  // Side panels (the Design panel's "Ask Row-Bot to change this…") hand a
  // short request to this composer, which sends it with its model and write
  // targets, queued behind a running turn like any other message.
  // The composer can take a request from a panel or a reply button now (no turn or send in flight).
  // A turn in flight counts: the server refuses a new message until it ends, and a product card's
  // Compare pressed mid-answer left "Row-Bot is still answering" standing after it (R30).
  const promptReady = Boolean(
    id &&
    !running &&
    generation?.status !== 'waiting_approval' &&
    historyReady &&
    state.status === 'ready' &&
    sendActionReady &&
    controls?.model_selection &&
    !busy &&
    !talkBusy &&
    !pendingSubmit &&
    !pendingSteering &&
    !pendingResume,
  );
  const sendPanelPrompt = useEffectEvent((text: string, tapped?: Tapped) => {
    if (!promptReady) return false;
    send(text, true, [], false, false, tapped);
    return true;
  });
  useEffect(() => {
    if (!id) return;
    return registerPromptSender(id, (text, tapped) =>
      sendPanelPrompt(text, tapped),
    );
  }, [id]);
  useEffect(() => {
    if (id) setPromptReady(id, promptReady);
  }, [id, promptReady]);
  async function action(type: 'conversation.stop' | 'conversation.resume') {
    if (type === 'conversation.resume') {
      await resume();
      return;
    }
    if (!id || (busy && type !== 'conversation.stop')) return;
    if (held) unsentPress(held);
    else if (openingPrompt) staysInBox(openingPrompt);
    setBusy(true);
    setError('');
    try {
      await controller.intent(id, type, {}, state.conversation!.revision);
    } catch (cause) {
      setError(clientError(cause).message);
    } finally {
      // A send can still be finishing.
      setBusy(receiptOperation.current);
    }
  }
  async function resume(checkOnly = false) {
    if (!id || !resumeKey || busy || receiptOperation.current) return;
    const target = id,
      scope = resumeKey,
      selection = controller.getSelectionVersion(),
      instance = state.handshake?.instance_id;
    const current = () =>
      receiptAlive.current &&
      controller.getSelectionVersion() === selection &&
      controller.getSnapshot().handshake?.instance_id === instance;
    receiptOperation.current = true;
    setBusy(true);
    let claim: PendingCommand | null = null;
    let checking = false;
    try {
      claim = commandReceipts.read(scope);
      checking = Boolean(claim);
      if (!claim) {
        if (checkOnly) return;
        const submission = submitKey ? commandReceipts.read(submitKey) : null;
        const steering = steeringKey ? commandReceipts.read(steeringKey) : null;
        if (submission || steering) {
          if (submission) setUnknown({ key: submitKey, claim: submission });
          if (steering) setSteeringClaim({ key: steeringKey, claim: steering });
          return;
        }
        claim = { commandId: crypto.randomUUID(), steeringId: null };
        commandReceipts.reserve(scope, claim);
      }
      setResumeClaim({ key: scope, claim });
      setError('');
      const { commandId } = claim;
      const result = checking
        ? await settleKept(controller, commandId)
        : await sendKept(commandId, () =>
            controller.intent(
              target,
              'conversation.resume',
              { model_selection: controls?.model_selection },
              state.conversation!.revision,
              commandId,
            ),
          );
      if (
        result.command_id !== claim.commandId ||
        result.conversation_id !== target
      )
        throw { code: 'operation_uncertain' };
      if (result.status === 'accepted' || result.status === 'completed') {
        commandReceipts.clear(scope, claim.commandId);
        if (current()) {
          setResumeClaim(null);
          setError('');
          if (checking) overlay.notify('Resume went through.');
        }
      } else if (current()) {
        const refused = clientError({ code: result.code });
        if (result.status === 'rejected' && rejectedBeforeRunning(refused)) {
          dropClaim(scope, claim.commandId);
          setError(refused);
        } else setError('');
      }
    } catch (cause) {
      if (current()) {
        const safe = clientError(cause);
        if (cause instanceof ReceiptStorageError) setError(cause.message);
        else if (claim && cause instanceof NeverSentError) {
          dropClaim(scope, claim.commandId);
          setError(cause.message);
        } else if (claim && neverRan(safe, checking)) {
          dropClaim(scope, claim.commandId);
          setError(safe);
        } else setError(claim ? '' : safe);
      }
    } finally {
      receiptOperation.current = false;
      if (receiptAlive.current) setBusy(false);
    }
  }
  /** The text in the box is a message that arrived after all: it isn't sent again. */
  async function saysArrived(target: string) {
    if (!(await controller.arrivedMeanwhile?.(target))) return false;
    overlay.notify(
      'Your message had already arrived, so it wasn’t sent again.',
    );
    return true;
  }
  /**
   * What was sent leaves the box; anything typed after it stays (found live: a
   * quick follow-up joined the sent text, which then waited there to be sent a
   * second time).
   */
  function leavesBox(
    target: string,
    sent: ReturnType<typeof controller.getDraft>,
  ) {
    const now = controller.getDraft(target);
    // A press that waits behind it says what is left (U170).
    setHeld((press) =>
      press?.conversationId === target &&
      press.value.text.length > sent.text.length &&
      press.value.text.startsWith(sent.text)
        ? { ...press, value: without(press.value) }
        : press,
    );
    if (now === sent)
      controller.setDraft(target, { text: '', attachments: [] });
    else if (now.text.startsWith(sent.text))
      controller.setDraft(target, without(now));
    function without(more: typeof sent) {
      const files = new Set(sent.attachments.map((a) => a.attachment_ref));
      return {
        text: more.text.slice(sent.text.length).trimStart(),
        attachments: more.attachments.filter(
          (a) => !files.has(a.attachment_ref),
        ),
      };
    }
  }
  /** The person's own change just before the message failed: it waits in the box, with why (U131). */
  function staysUnsent(target: string, cause: ChangeNotSavedError) {
    if (
      receiptAlive.current &&
      controller.getSnapshot().selectedConversationId === target
    )
      setError(cause.message);
  }
  async function queueMessage(typed = draft) {
    if (!id || !steeringKey || busy || receiptOperation.current) return;
    receiptOperation.current = true;
    going.current = typed;
    setBusy(true);
    const press = pressOf(typed);
    const pressedAt = press.at;
    setUnsent(null);
    let seen: SeenChat | undefined;
    let into = '';
    const target = id,
      scope = steeringKey,
      selection = controller.getSelectionVersion();
    const instance = state.handshake?.instance_id;
    const current = () =>
      receiptAlive.current &&
      controller.getSelectionVersion() === selection &&
      controller.getSnapshot().handshake?.instance_id === instance;
    let claim: PendingCommand | null = null;
    let checking = false;
    try {
      claim = commandReceipts.read(scope);
      checking = Boolean(claim);
      if (!claim) {
        if (resumeKey && commandReceipts.read(resumeKey)) {
          setResumeClaim({
            key: resumeKey,
            claim: commandReceipts.read(resumeKey)!,
          });
          return;
        }
        const submission = submitKey ? commandReceipts.read(submitKey) : null;
        if (submission) {
          setUnknown({ key: submitKey, claim: submission });
          return;
        }
        // As it was pressed: what is typed while it waits is the next one's.
        const captured = typed;
        // The person's own change goes first (U131).
        seen = await controller.controlsSettled?.(target);
        if (!current() || !stillGoes(pressedAt)) return;
        if (await saysArrived(target)) return;
        // Row-Bot finished answering meanwhile: it goes as the next message.
        const turn = controller.getSnapshot().projection?.generation;
        if (!turn || turn.quiesced) {
          hold({ ...press, seen });
          return;
        }
        into = turn.generation_id;
        if (!captured.text.trim() || captured.text.length > 16000) {
          if (current())
            setError(
              'A waiting message needs between 1 and 16,000 characters.',
            );
          return;
        }
        claim = {
          commandId: crypto.randomUUID(),
          steeringId: crypto.randomUUID(),
        };
        commandReceipts.reserve(scope, claim);
        steeringDraft.current = {
          commandId: claim.commandId,
          conversation: target,
          value: captured,
        };
      }
      setSteeringClaim({ key: scope, claim });
      setError('');
      const captured = steeringDraft.current;
      const { commandId, steeringId } = claim;
      const latest = controller.getSnapshot().conversation;
      const revision = (latest?.id === target ? latest : state.conversation!)
        .revision;
      const result = checking
        ? await settleKept(controller, commandId)
        : await sendKept(
            commandId,
            () =>
              controller.intent(
                target,
                'conversation.steer',
                {
                  steering_id: steeringId,
                  text: captured!.value.text,
                  attachment_refs: captured!.value.attachments.map(
                    (item) => item.attachment_ref,
                  ),
                },
                revision,
                commandId,
                { seen },
              ),
            () => sameDraft(controller.getDraft(target), captured!.value),
          );
      if (
        result.command_id !== claim.commandId ||
        result.conversation_id !== target ||
        (result.submission_id && result.submission_id !== claim.steeringId)
      )
        throw { code: 'operation_uncertain' };
      if (result.status === 'accepted' || result.status === 'completed') {
        commandReceipts.clear(scope, claim.commandId);
        if (
          captured?.commandId === claim.commandId &&
          captured.conversation === target &&
          controller.getSnapshot().handshake?.instance_id === instance
        )
          leavesBox(target, captured.value);
        if (current()) {
          setSteeringClaim(null);
          setError('');
          // The waiting list above the composer shows it; only a checked one says so.
          if (checking)
            overlay.notify(
              'Your waiting message went through. Your current draft is kept.',
            );
          waiting.reload();
        }
      } else if (current()) {
        const refused = clientError({ code: result.code });
        if (result.status === 'rejected' && rejectedBeforeRunning(refused)) {
          dropClaim(scope, claim.commandId);
          if (!isNextInstead(refused.code)) setError(refused);
        } else setError('');
      }
    } catch (cause) {
      if (cause instanceof ChangeNotSavedError) staysUnsent(target, cause);
      else if (current()) {
        const safe = clientError(cause);
        if (cause instanceof ReceiptStorageError) setError(cause.message);
        else if (claim && cause instanceof NeverSentError) {
          dropClaim(scope, claim.commandId);
          setError(cause.message);
        } else if (claim && neverRan(safe, checking)) {
          dropClaim(scope, claim.commandId);
          if (!isNextInstead(safe.code)) setError(safe);
        } else setError(claim ? '' : safe);
      }
    } finally {
      receiptOperation.current = false;
      going.current = null;
      if (receiptAlive.current) setBusy(false);
    }
    // The answer had just ended, or was being stopped, and this page didn't
    // know yet: the message goes after it, as the next one (U170).
    function isNextInstead(code: string) {
      const captured = steeringDraft.current;
      if (code !== 'generation_not_steerable' || !into || !captured)
        return false;
      hold({ ...press, value: captured.value, seen, notInto: into });
      return true;
    }
  }
  /** The server refused before anything ran: forget the request (B107). */
  function dropClaim(scope: string, commandId: string) {
    try {
      commandReceipts.clear(scope, commandId);
    } catch (cause) {
      setError(
        cause instanceof ReceiptStorageError
          ? cause.message
          : clientError(cause).message,
      );
      return;
    }
    if (scope === submitKey) {
      controller.releaseSending?.(id!, commandId);
      setUnknown(null);
      setPending(null);
    }
    if (scope === steeringKey) setSteeringClaim(null);
    if (scope === resumeKey) setResumeClaim(null);
  }
  /** The way on when no check can tell what became of it: forget it, so the chat can send again. */
  function stopChecking({ scope, claim }: NonNullable<typeof toCheck>) {
    const selection = controller.getSelectionVersion(),
      instance = state.handshake?.instance_id;
    overlay.open({
      kind: 'alert',
      title: 'Stop checking this message?',
      description:
        "Row-Bot can't find what happened to it, so it may still arrive. Look at the conversation first: sending it again could make it appear twice. Nothing is sent now.",
      confirmLabel: 'Stop checking',
      onConfirm: () => {
        if (
          !receiptAlive.current ||
          controller.getSelectionVersion() !== selection ||
          controller.getSnapshot().handshake?.instance_id !== instance
        )
          return;
        setError('');
        dropClaim(scope, claim.commandId);
        overlay.close();
      },
    });
  }
  const uploads = useAttachmentUploads();
  const pendingUploads = uploads.uploads.filter(
    (item) => item.conversation === id,
  );
  async function attach(picker?: FilePickerOptions) {
    if (!id) return;
    const target = id,
      picked = await platform.selectFile(
        undefined,
        {
          intentId: crypto.randomUUID(),
          intent: 'attachment',
          conversationId: target,
          destination: 'composer',
        },
        picker,
      );
    // The desktop window falls back to the browser's own file input when its
    // picker cannot open; anything else that fails is said, never dropped
    // (B231).
    if (picked.status === 'unavailable') {
      setError(
        picked.reason === 'user_gesture_required'
          ? 'The file picker needs a click. Choose Attach file again, or drag files into the conversation.'
          : 'Row-Bot couldn’t attach that file. Try again, or drag it into the conversation.',
      );
      return;
    }
    if (picked.status !== 'ok') return;
    if ('files' in picked.value) {
      await attachFiles(picked.value.files);
      return;
    }
    if (picked.value.kind !== 'file') return;
    setBusy(true);
    try {
      const uploaded = await controller.attachmentMetadata(
        picked.value.reference,
      );
      const previous = controller.getDraft(target);
      controller.setDraft(target, {
        ...previous,
        attachments: [...previous.attachments, uploaded],
      });
      setError('');
    } catch (cause) {
      setError(clientError(cause).message);
    } finally {
      setBusy(receiptOperation.current);
    }
  }
  /**
   * Picked, dropped or pasted files (U18, parity row 1). Files over the
   * limits are named and left out before anything uploads; the rest attach.
   */
  async function attachFiles(files: File[]) {
    if (!id || !files.length) return;
    const target = id;
    const { accepted, problem } = attachmentLimitProblem(files, [
      ...controller.getDraft(target).attachments,
      ...pendingUploads.map((item) => ({ size_bytes: item.file.size })),
    ]);
    if (problem) setError(problem);
    if (!accepted.length) return;
    // Each file's progress and any failure show on its tile (B232); more
    // files can join while others upload, so this doesn't hold the composer
    // (B281). Sending waits for the uploads.
    await uploads.add(target, accepted);
    if (!problem) setError('');
  }
  async function retryUpload(item: AttachmentUpload) {
    await uploads.retry(item);
  }
  const [dragging, setDragging] = useState(false);
  const attachBlocked = busy || !id || state.status !== 'ready';
  function hasFiles(event: DragEvent<HTMLElement>) {
    return Array.from(event.dataTransfer?.types ?? []).includes('Files');
  }
  function resourcePanel(resource: ResourceView) {
    onResourceOpened?.(resource.binding.binding_id);
    onPanel({
      panel_kind:
        resource.binding.kind === 'artifact'
          ? 'artifact.preview'
          : 'workspace.inspector',
      title: resource.title.slice(0, 160),
      resource_ref: resource.resource_ref,
      resource_kind: resource.binding.kind,
      resource_revision: resource.resource_revision,
    });
    overlay.close();
  }
  // On a phone the deck or folder this chat works on is one tap from its
  // header (D7): a pill under it with its name, or a list when several.
  const workingOnResources = resources.filter((resource) => resource.available);
  const workingOnGlyph = (resource: ResourceView) =>
    resource.binding.kind === 'artifact' ? (
      <Palette size={16} aria-hidden />
    ) : (
      <Code2 size={16} aria-hidden />
    );
  const workingOnKind = (resource: ResourceView) =>
    resource.binding.kind === 'artifact' ? 'Design' : 'Code';
  const workingOn =
    headerMenu && workingOnResources.length === 1 ? (
      <Button
        variant="ghost"
        className="working-on"
        aria-label={`Working on ${workingOnResources[0].title}`}
        onClick={() => resourcePanel(workingOnResources[0])}
      >
        {workingOnGlyph(workingOnResources[0])}
        <span className="working-on-label">
          Working on · {workingOnResources[0].title}
        </span>
      </Button>
    ) : headerMenu && workingOnResources.length > 1 ? (
      <Menu
        label="Working on"
        variant="ghost"
        className="working-on"
        actions={workingOnResources.map((resource) => ({
          label: resource.title,
          description: workingOnKind(resource),
          icon: workingOnGlyph(resource),
          onSelect: () => resourcePanel(resource),
        }))}
      >
        <Layers size={16} aria-hidden />
        <span className="working-on-label">
          Working on · {workingOnResources.length} items
        </span>
      </Menu>
    ) : undefined;
  function useOutputInCode(output: {
    reference: string;
    mime: string;
    laterParts?: readonly string[];
  }) {
    if (!id) return;
    const current = controller.getDraft(id);
    const files = [output.reference, ...(output.laterParts ?? [])];
    const instruction =
      files.length > 1
        ? `Import conversation outputs ${files.join(', ')} (${output.mime}, the parts of one recording, in order) into the primary code folder with Developer's media import. Choose unused workspace-relative filenames. Use the existing outputs; do not generate them again.`
        : `Import conversation output ${output.reference} (${output.mime}) into the primary code folder with Developer's media import. Choose an unused workspace-relative filename. Use the existing output; do not generate it again.`;
    controller.setDraft(id, {
      ...current,
      text: [current.text.trim(), instruction].filter(Boolean).join('\n\n'),
    });
    composerRef.current?.focus();
  }
  function setup(opener?: HTMLElement | null, documents = false) {
    overlay.open({
      // Opened from a menu item that disappears: return focus to its trigger.
      returnFocusTo: opener,
      title: 'Add resource',
      description:
        'Create or add a design or code folder, or ask about a document.',
      content: (
        <ResourceSetup
          conversationId={id}
          onPanel={onPanel}
          startWithDocuments={documents}
        />
      ),
    });
  }
  function manageConversation() {
    if (!id) return;
    const session = conversationActionsOwner?.get()?.get(id);
    if (!session) {
      setError(
        'Conversation actions are unavailable while other reviewed actions need attention.',
      );
      return;
    }
    overlay.open(
      conversationActionsDialog(
        state.conversation ?? { title: '' },
        session,
        <ConversationActions
          conversationId={id}
          session={session}
          load={controller.conversationActions}
          review={controller.reviewConversationAction}
          execute={controller.executeConversationAction}
          save={platform.save}
          onChanged={() => {
            void controller.loadMoreConversations(true);
            // A change can finish saving after the person opened another chat.
            if (controller.getSnapshot().selectedConversationId === id)
              void controller.selectConversation(id);
          }}
          onDelete={(closeActions) =>
            deleteConversation(
              closeActions,
              session.getSnapshot().snapshot?.revision,
            )
          }
        />,
      ),
    );
  }
  function manageBrowser() {
    if (!id) return;
    onPanel({
      panel_kind: 'browser.live',
      title: 'Browser',
      required_capabilities: ['browser_navigate'],
    });
    // Below 1024px Context is a sheet; the panel must not open behind it.
    overlay.dismiss('conversation-context');
  }
  function findConversation() {
    if (!id) return;
    overlay.open({
      title: 'Find in conversation',
      description: 'Search the complete conversation history.',
      content: <SearchConversations conversationId={id} />,
    });
  }
  // Ctrl/Cmd+F opens Find, so the words meant for it never reach the
  // composer. Another text field (a panel's editor, a terminal), a dialog or
  // a menu with focus keeps the keys.
  const findFromShortcut = useEffectEvent((event: KeyboardEvent) => {
    if (
      event.defaultPrevented ||
      event.isComposing ||
      event.altKey ||
      event.shiftKey ||
      !(event.ctrlKey || event.metaKey) ||
      event.key.toLowerCase() !== 'f' ||
      !id
    )
      return;
    const target = event.target instanceof Element ? event.target : null;
    if (
      target &&
      target !== composerRef.current &&
      target.closest(
        'input, textarea, select, [contenteditable]:not([contenteditable="false"]), [role="dialog"], [role="alertdialog"], [role="menu"]',
      )
    )
      return;
    event.preventDefault();
    findConversation();
  });
  useEffect(() => {
    if (!id) return;
    const keydown = (event: KeyboardEvent) => findFromShortcut(event);
    document.addEventListener('keydown', keydown);
    return () => document.removeEventListener('keydown', keydown);
  }, [id]);
  // Easy to regret, so the notice offers Undo (decision 19).
  function unbindResource(resource: ResourceView) {
    if (!id || !state.conversation) return;
    void unbindWithUndo(controller, overlay.notify, id, resource).catch((e) =>
      setError(clientError(e).message),
    );
  }
  // From the actions dialog (B237) the confirmation opens over it, its
  // confirm closes both, and the dialog passes the revision it last saw (a
  // rename or pin there moves it on). Confirmed, the chat closes at once and
  // the notice offers Undo until the delete is sent.
  function deleteConversation(closeActions?: () => void, revision?: string) {
    if (!id || !state.conversation) return;
    const expected = revision ?? state.conversation.revision;
    const title = state.conversation.title;
    overlay.open({
      kind: 'alert',
      title: 'Delete conversation?',
      description: DELETE_WORDS,
      confirmLabel: 'Delete conversation',
      onConfirm: () => {
        closeActions?.();
        overlay.close();
        navigate('/');
        deleteWithUndo(controller, overlay.notify, {
          id,
          title,
          revision: expected,
        });
      },
    });
  }
  async function recover() {
    if (pendingSubmit) await dispatch();
  }
  async function check({ claim, read }: NonNullable<typeof toCheck>) {
    setChecking(true);
    try {
      await read();
    } finally {
      if (receiptAlive.current) {
        setChecking(false);
        setChecked(claim.commandId);
      }
    }
  }
  async function openDelegatedConversation(target: string) {
    if (controller.getSnapshot().selectedConversationId !== id) return;
    await controller.selectConversation(target);
    if (
      controller.getSnapshot().selectedConversationId === target &&
      controller.getSnapshot().conversation?.id === target
    ) {
      navigate(`/conversations/${target}`);
      // After navigating (B17): the compact sheet it was opened from closes.
      overlay.dismiss('conversation-context');
    }
  }
  const delegatedActivity = id ? (
    <DelegatedActivity
      conversationId={id}
      onContentChange={(present) =>
        setAgentsContent({ conversation: id, present })
      }
      onLiveChange={(counts) => setAgentsLive({ conversation: id, ...counts })}
      onFirstPage={(page) => setDelegated({ conversation: id, page })}
      recentRead={recentDelegatedRead}
      ready={Boolean(state.handshake) && state.status === 'ready'}
      refreshKey={lastAgentActivity}
      loadPage={(cursor, signal) =>
        controller.delegatedActivity(id, cursor, signal)
      }
      loadRun={(run, signal) => controller.delegatedRun(id, run, signal)}
      modelName={(ref) => {
        const model = state.handshake?.models.find(
          (item) => item.model_ref === ref,
        );
        return model ? splitModelLabel(model.label).name : modelRefName(ref);
      }}
      // The dialog keeps these from when it opened: read the conversation's
      // revision when the person acts, not the render's.
      stopRun={async (run) => {
        await controller.intent(
          id,
          'agent.stop',
          { run_id: run },
          controller.getSnapshot().conversation?.revision ?? '0',
        );
      }}
      messageRun={async (run, text) => {
        await controller.intent(
          id,
          'agent.message',
          { run_id: run, message_id: crypto.randomUUID(), text },
          controller.getSnapshot().conversation?.revision ?? '0',
        );
      }}
      interrupted={interruptedWork(state.conversation)}
      resumeWork={async () => {
        await controller.intent(
          id,
          'agent.resume',
          {},
          controller.getSnapshot().conversation?.revision ?? '0',
        );
      }}
      dismissWork={async () => {
        await controller.intent(
          id,
          'agent.dismiss',
          {},
          controller.getSnapshot().conversation?.revision ?? '0',
        );
      }}
      openConversation={openDelegatedConversation}
    />
  ) : (
    <p className="muted">Agents appear after a conversation is created.</p>
  );
  const lastWriterEvent = [...state.activity]
    .reverse()
    .find(
      (item) =>
        item.event.type === 'agent.activity' &&
        item.event.payload.run_id.startsWith('chat-'),
    )?.event;
  // A chat opened while it waits has missed the event: its row says it.
  const writerQueued =
    lastWriterEvent?.type === 'agent.activity'
      ? lastWriterEvent.payload.status === 'queued'
      : Boolean(
          runningNow &&
          (
            state.conversations.find((row) => row.id === id) ??
            state.conversation
          )?.folder_wait,
        );
  // The Outputs pane reads the chat's outputs list again when a tool made or presented a file, and when a turn
  // settles (a video's checks may have made its render final).
  const outputsRefresh = `${
    state.activity.filter((item) => item.event.type === 'media.available')
      .length
  }:${settledTurn}`;
  const contextReady = state.status === 'ready' && historyReady;
  // The outputs list (W3), read once the open settles: the Outputs pane's tiles and voice's newest result.
  const shellSettled = useShellSettled();
  const outputsRead = useOutputs(
    { conversation_id: id ?? '' },
    outputsRefresh,
    Boolean(id) && contextReady && shellSettled,
  );
  const madeOutputs = outputsRead.page;
  const contextRail = id ? (
    <ConversationContextRail
      conversationId={id}
      conversationRevision={state.workspace?.revision ?? '0'}
      turnActivity={`${generation?.generation_id ?? ''}:${generation?.status ?? ''}`}
      agentActivity={lastAgentEvent ?? ''}
      resources={resources}
      suggestions={(state.suggestions ?? []).filter(
        (suggestion) => suggestion.conversation_id === id,
      )}
      ready={contextReady}
      connectionStatus={state.status}
      agents={delegatedActivity}
      agentsEmpty={agentsEmpty}
      agentsLive={liveAgents}
      agentsWorking={workingAgents}
      childConversation={Boolean(
        state.conversation?.id === id &&
        state.conversation.parent_conversation_id,
      )}
      outputs={madeOutputs?.items ?? []}
      workingCount={madeOutputs?.counts?.working ?? 0}
      attachedFiles={madeOutputs?.added ?? []}
      deletedFiles={madeOutputs?.deleted ?? []}
      outputsRefresh={outputsRefresh}
      completedDesignId={completedDesignId}
      writerQueued={writerQueued}
      onCancelWait={() => void action('conversation.stop')}
      onUseOutputInCode={useOutputInCode}
      onAddResource={() => setup()}
      onOpenResource={resourcePanel}
      onUnbindResource={unbindResource}
      onManageConversation={manageConversation}
      onManageBrowser={manageBrowser}
      onDeleteConversation={() => deleteConversation()}
      learningMenu={learningMenuItem({
        id,
        title: state.conversation?.id === id ? state.conversation.title : '',
        incognito,
      })}
      forgetMenu={id ? forgetMenuItem({ id, incognito }) : []}
      onOpenSuggestion={(suggestion) => {
        onPanel(suggestion.descriptor);
        controller.dismissSuggestion(suggestion);
      }}
      onDismissSuggestion={(suggestion) =>
        controller.dismissSuggestion(suggestion)
      }
      // The + sheet's context line moves here on a phone (B2).
      contextLine={
        phone ? (
          <ContextLine usage={state.workspace?.context_usage} />
        ) : undefined
      }
      onEmptyChange={setDetailsEmpty}
    />
  ) : null;
  const isRunning = Boolean(running);
  // The latest turn is still in flight while it waits for an approval, even
  // though the worker is parked: no actions until it settles.
  const turnInFlight = isRunning || generation?.status === 'waiting_approval';
  // Save as a skill (C1): this chat's offers, read again as each turn settles.
  const skillOffers = useChatSkillOffers(id, {
    refreshKey: [
      generation?.generation_id ?? '',
      generation?.status ?? '',
      String(Boolean(generation?.quiesced)),
    ].join(':'),
    incognito,
    title: state.conversation?.id === id ? state.conversation.title : '',
  });
  const [modelPickerOpen, setModelPickerOpen] = useState(false);
  // Elapsed time for the live activity row, as this client observed it.
  const [runStartedAt, setRunStartedAt] = useState<number | undefined>();
  useEffect(() => {
    if (isRunning) setRunStartedAt((value) => value ?? Date.now());
    else setRunStartedAt(undefined);
  }, [isRunning]);
  const lastErrorEvent = [...state.activity]
    .reverse()
    .find((record) => record.event.type === 'generation.error')?.event;
  const lastError = lastErrorEvent?.event_id ?? '';
  const [failure, setFailure] = useState<{
    event: string;
    generation: string;
    // Whose sign-in can't be used any more ("ChatGPT"); "" for any other failure.
    signIn: string;
    // Why the turn failed: the provider's own words (a plan's limit, no credits); "" if unknown.
    reason: string;
    // Claude took the reply back under its usage rules.
    withdrawn: boolean;
  } | null>(null);
  const captureFailure = useEffectEvent((event: string) => {
    const payload =
      lastErrorEvent?.type === 'generation.error'
        ? lastErrorEvent.payload
        : null;
    setFailure({
      event,
      generation: generation?.generation_id ?? '',
      signIn:
        payload?.code === 'sign_in_required'
          ? payload.provider || 'your account'
          : '',
      reason:
        payload?.code === 'sign_in_required' ? '' : (payload?.message ?? ''),
      withdrawn: payload?.code === 'reply_withdrawn',
    });
  });
  useEffect(() => {
    if (lastError) captureFailure(lastError);
  }, [lastError]);
  const thisFailure =
    !isRunning && failure?.generation === (generation?.generation_id ?? '')
      ? failure
      : null;
  // A sign-in that can't be used fails every resume the same way: say so,
  // with the one fix, instead of "interrupted · Resume" (B351).
  const keptReason =
    !isRunning && generation?.status === 'interrupted'
      ? (generation.failure_reason ?? '')
      : '';
  const signInNeeded = thisFailure?.signIn || signInFrom(keptReason);
  // Claude signs in through Claude Code itself: Claude signed the person out (U11).
  const claudeSignedOut = signInNeeded === 'Claude';
  // A workflow's run that stopped for it: the card below says why, so the run's own line doesn't say it again.
  const lastAsked = [...rows].reverse().find((row) => row.role === 'user');
  const signInRun =
    signInNeeded && lastAsked?.run_failure ? lastAsked.id : undefined;
  // A reload has no error event; the interrupted turn's state keeps its reason (I4).
  const failureReason = thisFailure?.reason || keptReason;
  // A workflow's run that tries again by itself says so under its line: nothing here for the person to resume.
  const runRetries = rows.some((row) => row.run_retry);
  // Claude took the reply back: nothing to resume, and the same question gets the same answer from it.
  const withdrawn =
    !isRunning && Boolean(thisFailure?.withdrawn || generation?.withdrawn);
  const interrupted =
    !isRunning &&
    generation?.status === 'interrupted' &&
    !signInNeeded &&
    !withdrawn &&
    !runRetries;
  const failed =
    !interrupted &&
    !signInNeeded &&
    !withdrawn &&
    !runRetries &&
    Boolean(thisFailure);
  // The notice's "Edit question" opens that message's own editor.
  const [editAsked, setEditAsked] = useState('');
  // OpenRouter's free models stop for the day: the next steps, not an error (turn_failure).
  const freeDayUsed =
    (interrupted || failed) && failureReason.startsWith(FREE_DAY_USED);
  const settledMedia = useMemo(
    () =>
      new Set(
        items.flatMap((item) =>
          [...item.media, ...(item.working?.media ?? [])].map(
            (media) => media.reference,
          ),
        ),
      ),
    [items],
  );
  const liveMediaList = liveMedia(liveActivity, settledMedia);
  const settledCards = useMemo(
    () =>
      new Set(
        items.flatMap((item) =>
          [...item.cards, ...(item.working?.cards ?? [])].map(cardKey),
        ),
      ),
    [items],
  );
  const liveCardList = liveCards(liveActivity, settledCards);
  const liveKey = JSON.stringify([liveCardList.map(cardKey), liveMediaList]);
  // Finals first for the turn in flight: its working files fold, a draft it
  // brings moves here.
  // A finished job being checked (5.6): the live line stands for the check,
  // with the steps it has saved so far.
  const jobCheck =
    isRunning || generation?.status === 'waiting_approval'
      ? liveCheck(items)
      : undefined;
  const shown = useMemo(
    () =>
      foldLive(
        jobCheck ? items.slice(0, -1) : items,
        liveCardList,
        liveMediaList,
      ),
    // liveKey stands for the live cards and media: they change together.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [items, liveKey, jobCheck],
  );
  const pendingCards = shown.cards;
  const pendingMedia = shown.media;
  const pendingWorking =
    shown.working.media.length + shown.working.cards.length
      ? shown.working
      : undefined;
  // Every card the transcript has: a recording running with none shows at
  // its foot (5.6).
  const transcriptCards = new Set([
    ...settledCards,
    ...[...shown.cards, ...shown.working.cards].map(cardKey),
  ]);
  const cardCommands: Omit<CardActions, 'resource' | 'conversationId'> = {
    open: resourcePanel,
    rename: async (bindingId, name) => {
      if (!id || !state.conversation) return;
      await controller.intent(
        id,
        'resource.rename',
        { binding_id: bindingId, name },
        state.conversation.revision,
      );
    },
    undo: async (bindingId) => {
      if (!id || !state.conversation) return;
      const removed = resources.find(
        (item) => item.binding.binding_id === bindingId,
      );
      // Close its panels first, so nothing reads it once it is gone.
      if (removed) onResourceRemoved?.(removed.resource_ref);
      await controller.intent(
        id,
        'resource.discard',
        { binding_id: bindingId },
        state.conversation.revision,
      );
    },
    // A folder the person had or cloned leaves this conversation only; its
    // files stay, and the notice offers Undo (B277).
    remove: async (bindingId) => {
      const bound = resources.find(
        (item) => item.binding.binding_id === bindingId,
      );
      if (id && bound)
        await unbindWithUndo(controller, overlay.notify, id, bound);
    },
    // A model provider opens its sheet in Models; an older card opens that
    // connection's app page (email is Google).
    connect: (page, target) =>
      navigate(
        page === 'models'
          ? `/settings/models?provider=${encodeURIComponent(target)}`
          : `/settings/apps/${encodeURIComponent(target === 'email' ? 'google' : target)}`,
      ),
    // The person's own message, in fixed words: an app's name can come from a third-party listing.
    continueWith: () =>
      send("It's connected now. Please continue with my request."),
    notNow: () => send('Not now. Carry on without it.'),
    computerUseReady: () => {
      if (!carriedOnAfterSetup(items))
        send('Computer use is set up now. Please continue with my request.');
    },
  };
  const cardCommand = useRef(cardCommands);
  useLayoutEffect(() => {
    cardCommand.current = cardCommands;
  });
  // One object while the chat and its resources stay the same: a new one is
  // looked up through every message, on every key typed.
  const cardActions = useMemo<CardActions>(
    () => ({
      resource: (bindingId) =>
        resources.find((item) => item.binding.binding_id === bindingId),
      open: (resource) => cardCommand.current.open(resource),
      rename: (bindingId, name) => cardCommand.current.rename(bindingId, name),
      undo: (bindingId) => cardCommand.current.undo(bindingId),
      remove: (bindingId) => cardCommand.current.remove(bindingId),
      connect: (page, target) => cardCommand.current.connect(page, target),
      continueWith: () => cardCommand.current.continueWith(),
      notNow: () => cardCommand.current.notNow(),
      computerUseReady: () => cardCommand.current.computerUseReady(),
      conversationId: id ?? undefined,
    }),
    [id, resources],
  );
  // Retry and Send again resend the last message as it was (its words and
  // its files, never the files' names as text, B136), marked a retry so the server runs it again in place. A follow-up note is
  // the server continuing, not something the person sent. A message sent from a page is the person's: the server runs
  // it again as it was, from the page (N5). One that started Keep going isn't sent again as an ordinary message:
  // its own row above the message box goes on with it.
  const lastUser = useMemo(() => {
    for (let index = items.length - 1; index >= 0; index -= 1)
      if (
        items[index].row.role === 'user' &&
        isPersonsMessage(items[index].row)
      ) {
        const blocks = items[index].row.blocks;
        return {
          fromPage: items[index].row.note === 'page',
          keepGoing: items[index].row.note === 'keep_going',
          text: blocks
            .filter((block) => block.type !== 'attachment')
            .map(publicBlockText)
            .filter(Boolean)
            .join('\n'),
          attachments: blocks.flatMap((block) =>
            block.type === 'attachment'
              ? [
                  {
                    attachment_ref: block.attachment_ref,
                    name: block.name,
                    mime_type: block.mime_type as AttachmentView['mime_type'],
                    size_bytes: block.size_bytes,
                    revision: block.revision,
                  },
                ]
              : [],
          ),
        };
      }
    return {
      fromPage: false,
      keepGoing: false,
      text: '',
      attachments: [] as AttachmentView[],
    };
  }, [items]);
  const lastUserText = lastUser.text;
  const canSendAgain = Boolean(lastUserText) && !lastUser.keepGoing;
  let lastAssistant = -1;
  for (let index = items.length - 1; index >= 0; index -= 1)
    if (items[index].row.role === 'assistant') {
      lastAssistant = index;
      break;
    }
  // A phone shows message icons only under the newest answer and the
  // person's last message; the others open theirs with a long-press (D14).
  // Once the person has sent another, the answer to it is the newest.
  let lastOwn = -1;
  for (let index = items.length - 1; index >= 0; index -= 1)
    if (
      items[index].row.role === 'user' &&
      isPersonsMessage(items[index].row)
    ) {
      lastOwn = index;
      break;
    }
  // Actions show once per assistant turn (its last row) and copy the turn.
  const turns = useMemo(() => {
    const starts = turnStarts(items);
    const ends: boolean[] = [];
    const texts: (string | undefined)[] = [];
    // An assistant turn's last row, when the turn used tools: it can be saved as a skill.
    const tools: boolean[] = [];
    let start = 0;
    items.forEach((item, index) => {
      const next = items[index + 1];
      const end =
        item.row.role !== 'assistant' || next?.row.role !== 'assistant';
      ends.push(end);
      tools.push(
        end &&
          item.row.role === 'assistant' &&
          items
            .slice(start, index + 1)
            .some((part) => Boolean(part.traces?.length)),
      );
      if (item.row.role !== 'assistant') {
        texts.push(undefined);
        start = index + 1;
        return;
      }
      texts.push(
        end && index > start
          ? items
              .slice(start, index + 1)
              .map((part) =>
                part.row.blocks.map(publicBlockText).filter(Boolean).join('\n'),
              )
              .filter(Boolean)
              .join('\n\n')
          : undefined,
      );
      if (end) start = index + 1;
    });
    return {
      starts,
      ends,
      texts,
      tools,
      browser: browserOffers(items),
      began: turnBegins(items.map((item) => item.row)),
    };
  }, [items]);
  const newChatRef = useRef(onNewChat);
  useLayoutEffect(() => {
    newChatRef.current = onNewChat;
  });
  const recoverTurn = useCallback(
    (next: RecoveryAction) => {
      if (next === 'model') setModelPickerOpen(true);
      else if (next === 'providers') navigate(providerSheetPath(chatProvider));
      else if (next === 'new') newChatRef.current();
    },
    [navigate, chatProvider],
  );
  // Waiting messages come from the server's list, re-read when a queue event
  // arrives, a run starts or ends, or the server changes (B107, B108).
  const lastQueueEvent =
    [...state.activity]
      .reverse()
      .find((record) => QUEUE_EVENTS.has(record.event.type))?.event.event_id ??
    '';
  const waiting = useWaitingMessages({
    conversationId: id ?? '',
    refreshKey: [
      lastQueueEvent,
      generation?.generation_id ?? '',
      generation?.status ?? '',
      String(Boolean(generation?.quiesced)),
      state.projection?.server_epoch ?? '',
      pendingSteering?.commandId ?? '',
      // One that Row-Bot has just read waits no more.
      (state.projection?.rows ?? EMPTY_ROWS)
        .filter((row) => row.mid_turn)
        .at(-1)?.id ?? '',
    ].join(':'),
    steeringGeneration:
      turnInFlight &&
      state.activity.some((record) => record.event.type.startsWith('steering.'))
        ? (generation?.generation_id ?? '')
        : '',
    readWaiting: (conversation, signal) =>
      controller.waitingMessages(
        conversation,
        besideChat(conversation, signal),
      ),
    readSteering: (conversation, run, signal) =>
      controller.steering(conversation, run, undefined, signal),
  });
  const waitingAction = useCallback(
    async (action: WaitingAction, item: WaitingMessage, text?: string) => {
      if (!id) return;
      setError('');
      const run = async (revision: string) => {
        const current = await controller.workspaceFor(id);
        await controller.intent(
          id,
          `conversation.queue.${action}`,
          {
            submission_id: item.id,
            expected_queue_revision: revision,
            ...(action === 'edit' ? { text } : {}),
            // For exactly what the list showed; Row-Bot compares it again.
            ...(action === 'dispatch' && item.stopped?.shown
              ? { shown: item.stopped.shown }
              : {}),
          },
          current.revision,
        );
      };
      try {
        // Send now goes under the person's own change made just before it, too (U131).
        if (action === 'dispatch') await controller.controlsSettled?.(id);
        try {
          await run(item.revision);
        } catch (cause) {
          // Stop pauses waiting messages, which moves their revision. When
          // only that changed (the text is what the person saw), act on the
          // current revision once instead of refusing.
          if (clientError(cause).code !== 'queue_revision_conflict')
            throw cause;
          const fresh = (await controller.waitingMessages(id)).items.find(
            (value) => value.submission_id === item.id,
          );
          if (!fresh?.editable || fresh.text !== item.text) throw cause;
          await run(fresh.revision);
        }
        if (action === 'remove') waiting.forget(item.id);
      } catch (cause) {
        setError(
          cause instanceof ChangeNotSavedError
            ? cause.message
            : clientError(cause),
          () => waiting.reload(),
        );
        throw cause;
      } finally {
        waiting.reload();
      }
    },
    [controller, id, setError, waiting],
  );
  // One that Row-Bot has read is in the transcript: it waits no more.
  const waitingItems = waiting.items.filter(
    (item) =>
      !rows.some(
        (row) =>
          row.message_id &&
          item.id === (item.forAgents ? 'steering:' : '') + row.message_id,
      ),
  );
  const nextWaiting = sendable(waitingItems, turnInFlight);
  const sendWaitingNow = () => {
    if (nextWaiting)
      void waitingAction('dispatch', nextWaiting).catch(() => undefined);
  };
  // A stopped run whose transcript ends on the person's own message.
  const unanswered =
    !turnInFlight &&
    !state.history &&
    generation?.status === 'stopped' &&
    items.at(-1)?.row.role === 'user' &&
    (!items.at(-1)?.row.note || items.at(-1)?.row.note === 'page') &&
    canSendAgain &&
    pending?.conversation !== id;
  // A delegated agent's own conversation: its icon, its replies, and the
  // way back to its parent in the header (B242, B271).
  const ownRun = delegatedPage?.own_run ?? null;
  const ownSeed = ownRun ? agentSeed(ownRun.profile_id, ownRun.run_id) : '';
  const buddyStill = useBuddyStill(id);
  const speakers = useMemo(
    () => ({
      buddy: buddyStill,
      agent: ownRun ? { seed: ownSeed, name: ownRun.name } : null,
    }),
    [buddyStill, ownRun, ownSeed],
  );
  const breadcrumb =
    delegatedPage?.parent_conversation_id &&
    typeof delegatedPage.parent_title === 'string'
      ? {
          to: `/conversations/${delegatedPage.parent_conversation_id}`,
          title: delegatedPage.parent_title || 'Untitled conversation',
          icon: ownSeed ? <AgentAvatar seed={ownSeed} size={20} /> : undefined,
        }
      : project
        ? {
            to: `/projects/${encodeURIComponent(project.id)}`,
            title: project.name,
            lead: <ProjectMark project={project} size={14} />,
            label: `Project: ${project.name}`,
          }
        : undefined;
  // The agents a turn started update in place from the feed (B241).
  const openAgentRun = useCallback(
    async (runId: string) => {
      if (!id) return;
      try {
        const target =
          delegatedPage?.items.find((run) => run.run_id === runId)
            ?.child_conversation_id ??
          (await controller.delegatedRun(id, runId)).child_conversation_id;
        if (target) await openDelegatedConversation(target);
        else
          overlay.notify(
            "This agent's conversation isn't available yet.",
            'warning',
          );
      } catch (cause) {
        overlay.notify(clientError(cause).message, 'danger');
      }
    },
    // openDelegatedConversation reads the latest snapshot itself.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [controller, delegatedPage, id, overlay],
  );
  const processes = useMemo<ProcessIo>(
    () => ({
      load: (conversation, signal) =>
        controller.backgroundProcesses(
          conversation,
          besideChat(conversation, signal),
        ),
      output: (process, after, limit, signal) =>
        controller.backgroundProcessOutput(process, after, limit, signal),
      stop: (process) => controller.stopBackgroundProcess(process),
    }),
    [controller],
  );
  const recordings = useMemo<RecordingIo>(
    () => ({
      load: (conversation, signal) =>
        controller.recordings(conversation, besideChat(conversation, signal)),
      stop: (recording) => controller.stopRecording(recording),
      save: (recording) => controller.saveRecording(recording),
      reveal: (recording) => controller.revealRecording(recording),
    }),
    [controller],
  );
  const deliveries = useMemo<DeliveryIo>(
    () => ({
      load: (delivery, signal) => controller.delivery(delivery, signal),
      sendToDevices: (delivery) => controller.sendDeliveryToDevices(delivery),
    }),
    [controller],
  );
  const videoEdits = useMemo<VideoEditIo>(
    () => ({
      load: (conversation, signal) =>
        controller.videoEdits(conversation, besideChat(conversation, signal)),
      stop: (edit) => controller.stopVideoEdit(edit),
    }),
    [controller],
  );
  const delegatedRuns = useMemo(
    () => ({
      runs: new Map(
        (delegatedPage?.items ?? []).map((run) => [run.run_id, run]),
      ),
      settled: Boolean(delegatedPage),
      open: (runId: string) => void openAgentRun(runId),
    }),
    [delegatedPage, openAgentRun],
  );
  // The message awaiting confirmation and the live reply continue or begin
  // a speaker's turn after the last row (B271).
  const pendingShown =
    pending?.conversation === id &&
    !rows.some((row) => row.message_id === pending.id);
  // Quiet at first; still on its way after a while; or an attempt that ended
  // without Row-Bot confirming it (it may have arrived: the check says).
  const pendingState = !pendingShown
    ? ''
    : busy
      ? pendingSlow
        ? 'Sending…'
        : ''
      : unknown?.claim.steeringId === pending.id
        ? 'Not confirmed yet'
        : '';
  const lastRow = items.at(-1)?.row;
  const lastSpeaker =
    lastRow && (!lastRow.note || lastRow.note === 'keep_going')
      ? lastRow.role
      : null;
  const listedTitle = state.conversations.find((item) => item.id === id)?.title;
  const title =
    listedTitle || state.conversation?.title || 'Start a conversation';
  const currentModel = state.handshake?.models.find(
    (model) => model.model_ref === controls?.model_selection?.model_ref,
  );
  const modelName = currentModel
    ? splitModelLabel(currentModel.label).name
    : modelRefName(controls?.model_selection?.model_ref);
  const editMessage = useCallback(
    (text: string) => {
      if (!id) return;
      const current = controller.getDraft(id);
      const next = current.text.trim()
        ? `${current.text.replace(/\s+$/, '')}\n\n${text}`
        : text;
      controller.setDraft(id, { ...current, text: next });
      requestAnimationFrame(() => {
        const input = composerRef.current;
        input?.focus();
        input?.setSelectionRange(next.length, next.length);
      });
    },
    [controller, id],
  );
  const retryAction = useRef<() => void>(() => undefined);
  useLayoutEffect(() => {
    retryAction.current = () => {
      if (canSendAgain) send(lastUserText, true, lastUser.attachments, true);
    };
  });
  const retryLast = useCallback(() => retryAction.current(), []);
  // Edit and resend, Fork from here (B5): a new conversation from an earlier
  // message; this one stays as it is. A refusal rejects, for the row to say.
  const forksAsked = useRef(
    new Map<string, { commandId: string; revision: string }>(),
  );
  const forkAction = useRef<
    (messageId: string, text?: string) => Promise<void>
  >(async () => undefined);
  useLayoutEffect(() => {
    forkAction.current = async (messageId, text) => {
      if (!id) return;
      const source = id;
      const snapshot = controller.getSnapshot();
      const mode = text === undefined ? 'fork' : 'edit';
      // Pressed again after its answer was lost, it is the same fork: Row-Bot makes one.
      const press = `${source} ${messageId} ${mode}`;
      const identity = forksAsked.current.get(press) ?? {
        commandId: crypto.randomUUID(),
        revision:
          snapshot.conversation?.id === source
            ? snapshot.conversation.revision
            : '0',
      };
      forksAsked.current.set(press, identity);
      const receipt = await controller
        .intent(
          source,
          'conversation.fork',
          { at_message_id: messageId, mode },
          identity.revision,
          identity.commandId,
        )
        .catch((cause: unknown) => {
          if (rejectedBeforeRunning(clientError(cause)))
            forksAsked.current.delete(press);
          throw cause;
        });
      forksAsked.current.delete(press);
      const fork = receipt.forked_conversation_id;
      if (receipt.status !== 'completed' || !fork)
        throw { code: receipt.code ?? 'operation_uncertain' };
      if (text !== undefined) {
        controller.setDraft(fork, {
          text,
          attachments: receipt.draft_attachments ?? [],
        });
        const edited = items.find((item) => item.row.message_id === messageId);
        setForkPrompt({
          conversationId: fork,
          text,
          at: Date.now(),
          keepGoing: edited?.row.note === 'keep_going',
        });
      }
      if (controller.getSnapshot().selectedConversationId !== fork)
        void controller.selectConversation(fork);
      navigate(`/conversations/${fork}`);
      overlay.notify('Forked: the original is unchanged.');
    };
  });
  const editAndResend = useCallback(
    (messageId: string, text: string) => forkAction.current(messageId, text),
    [],
  );
  const editShown = useCallback(() => setEditAsked(''), []);
  const forkFromHere = useCallback(
    (messageId: string) => forkAction.current(messageId),
    [],
  );
  // The messages are drawn again only when something they show changes, never
  // because a key was typed below them. Scrolled-up ones stand apart: they
  // are not announced as new.
  // Which part a message stands in goes by its place, not its own ID: one
  // whose ID changes (a live one once saved) keeps its place in the chat.
  const earlierEnd = lastOf(shown.items, earlierIds);
  // Each message keeps its key from one draw to the next (a key that changed
  // would draw it, and its visual, anew).
  const keyMemory = useRef<ReadonlyMap<string, string>>(new Map());
  const keys = useMemo(() => {
    const next = messageKeys(shown.items, keyMemory.current);
    keyMemory.current = new Map(
      shown.items.map((item, index) => [item.row.id, next[index]]),
    );
    return next;
  }, [shown.items]);
  const olderEnd = Math.max(earlierEnd, lastOf(shown.items, olderIds));
  const earlierMessages = useMemo(
    () =>
      earlierEnd >= 0 &&
      shown.items.map((item, index) =>
        index <= earlierEnd ? (
          <TranscriptMessage
            key={`${id}:${keys[index]}`}
            row={item.row}
            conversationId={id}
            traces={item.traces}
            embeds={item.embeds}
            media={item.media}
            cards={item.cards}
            working={item.working}
            agents={item.agents}
            firstAnswer={item.firstAnswer}
            turnStart={turns.starts[index]}
            offerBrowser={turns.browser[index]}
            toolbar={turns.ends[index]}
            pressOnly={phone}
            usedTools={turns.tools[index]}
            copyText={turns.texts[index]}
            onRecover={recoverTurn}
            onEditResend={turnInFlight ? undefined : editAndResend}
            onFork={turnInFlight ? undefined : forkFromHere}
          />
        ) : null,
      ),
    [
      earlierEnd,
      editAndResend,
      forkFromHere,
      id,
      keys,
      phone,
      recoverTurn,
      shown,
      turnInFlight,
      turns,
    ],
  );
  const canRetry =
    !turnInFlight && !state.history && canSendAgain && sendActionReady;
  const [olderMessages, liveMessages] = useMemo(() => {
    const draw = (older: boolean) =>
      shown.items.map((item, index) =>
        index <= earlierEnd || index <= olderEnd !== older ? null : (
          <TranscriptMessage
            key={`${id}:${keys[index]}`}
            row={item.row}
            conversationId={id}
            traces={item.traces}
            embeds={item.embeds}
            media={item.media}
            cards={item.cards}
            working={item.working}
            agents={item.agents}
            firstAnswer={item.firstAnswer}
            turnStart={turns.starts[index]}
            latest={index === lastAssistant && !turnInFlight}
            reasonBelow={item.row.id === signInRun}
            computer={computerLine}
            held={index > turns.began ? heldTurn : ''}
            // The live browser step stands in for it while this turn runs.
            offerBrowser={
              turns.browser[index] && !(browserLive && index > turns.began)
            }
            toolbar={turns.ends[index]}
            pressOnly={
              phone &&
              index !== lastOwn &&
              (index !== lastAssistant || (turnInFlight && index < lastOwn))
            }
            usedTools={turns.tools[index]}
            copyText={turns.texts[index]}
            onRecover={recoverTurn}
            streaming={
              turnInFlight &&
              index === shown.items.length - 1 &&
              item.row.role === 'assistant'
            }
            onRetry={
              canRetry && index === lastAssistant ? retryLast : undefined
            }
            editAsked={Boolean(editAsked) && item.row.message_id === editAsked}
            onEditShown={editShown}
            onEditResend={turnInFlight ? undefined : editAndResend}
            onFork={turnInFlight ? undefined : forkFromHere}
          />
        ),
      );
    return [olderEnd > earlierEnd && !olderWaiting && draw(true), draw(false)];
  }, [
    browserLive,
    canRetry,
    computerLine,
    earlierEnd,
    editAndResend,
    editAsked,
    editShown,
    forkFromHere,
    heldTurn,
    id,
    keys,
    lastAssistant,
    lastOwn,
    olderEnd,
    olderWaiting,
    phone,
    recoverTurn,
    retryLast,
    shown,
    signInRun,
    turnInFlight,
    turns,
  ]);
  // A fork's first line: where it came from, while that conversation exists.
  const forkedFrom =
    state.conversation?.id === id ? state.conversation?.forked_from : null;
  const forkedFromTitle = forkedFrom
    ? (state.conversations.find((item) => item.id === forkedFrom.id)?.title ??
      forkedFrom.title)
    : '';
  // A known host runs this Row-Bot (U10): after an answer in its first chat
  // the phone card shows until dismissed.
  const onHostedServer = Boolean(
    state.handshake?.application_capabilities?.includes('hosted'),
  );
  // The first run marks the chat it opens (U3, P2-2).
  const firstChat = Boolean(id) && firstChatPending();
  // Any message in it, typed or tapped, ends the first chat's suggestion.
  useEffect(() => {
    if (firstChat && items.length) clearFirstChat();
  }, [firstChat, items.length]);
  async function rename(next: string) {
    if (!id || !state.conversation) return;
    try {
      await controller.intent(
        id,
        'conversation.rename',
        { title: next },
        state.conversation.revision,
      );
      setError('');
    } catch (cause) {
      setError(clientError(cause).message);
    }
  }
  async function updateControls(patch: {
    profile_id?: string;
    approval_mode?: 'auto';
  }) {
    if (!id || !controls || !state.workspace) return;
    await controller.intent(
      id,
      'conversation.controls',
      {
        model_selection: controls.model_selection,
        runtime_mode: controls.runtime_mode,
        profile_id: controls.profile_id,
        approval_mode: controls.approval_mode,
        ...patch,
      },
      state.workspace.revision,
    );
  }
  const allowInChat = () => updateControls({ approval_mode: 'auto' });
  // A delegated agent's own thread (it has a parent conversation).
  const childThread = Boolean(
    state.conversation?.id === id && state.conversation.parent_conversation_id,
  );
  function chooseTarget(
    kind: 'artifact' | 'workspace',
    bindingId: string | null,
  ) {
    if (!id) return;
    setTargets((previous) => ({
      ...previous,
      [id]: [
        ...(previous[id] ?? defaultTargetIds).filter(
          (binding) =>
            !resources.some(
              (resource) =>
                resource.binding.binding_id === binding &&
                resource.binding.kind === kind,
            ),
        ),
        ...(bindingId ? [bindingId] : []),
      ],
    }));
  }
  // "@" mentions: a keyboard path to agent profile, write target and files.
  const selectedTargets = id ? (targetSelection[id] ?? defaultTargetIds) : [];
  const mentionItems: MentionItem[] = [
    // An app mention stays in the message and focuses that turn on the app. A built-in way without chat
    // tools (the GitHub account, a channel) has nothing to focus on, so it isn't offered.
    ...(composerSnapshot?.apps ?? [])
      .filter((app) => app.on && app.available && app.switchable !== false)
      .map((app) => ({
        id: `app:${app.item_id}`,
        group: 'Apps',
        label: app.name,
        description: 'Use only this app for this message',
        icon: <AppIcon icon={app.icon} size={16} />,
        replacement: `@${app.name} `,
        onChoose: () => undefined,
      })),
    ...profileChoices(state.workspace?.profiles ?? []).map((profile) => ({
      id: `profile:${profile.id}`,
      group: 'Agents',
      label: profile.label,
      // One line per profile: its name, no sentence repeated on every row (U20).
      description: '',
      icon: <Bot size={16} />,
      current:
        currentProfileChoice(
          state.workspace?.profiles ?? [],
          controls?.profile_id,
        ) === profile.id,
      onChoose: () =>
        void updateControls({ profile_id: profile.id }).catch((cause) =>
          setError(clientError(cause).message),
        ),
    })),
    ...resources
      .filter((resource) => resource.available)
      .map((resource) => ({
        id: `resource:${resource.binding.binding_id}`,
        group: 'Resources',
        label: resource.title,
        description:
          resource.binding.kind === 'artifact'
            ? 'Send changes to this design'
            : 'Send changes to this code folder',
        icon:
          resource.binding.kind === 'artifact' ? (
            <Palette size={16} />
          ) : (
            <Code2 size={16} />
          ),
        current: selectedTargets.includes(resource.binding.binding_id),
        onChoose: () =>
          chooseTarget(
            resource.binding.kind as 'artifact' | 'workspace',
            resource.binding.binding_id,
          ),
      })),
    ...documentMentions,
    {
      id: 'file',
      group: 'Files',
      label: 'Attach a file…',
      description: 'Choose a file from this device',
      icon: <Paperclip size={16} />,
      onChoose: () => void attach(),
    },
  ];
  // "↓ N new" counts live rows that arrived while the reader was away.
  const liveItemCount = items.length - 1 - lastOf(items, earlierIds);
  const [newCount, setNewCount] = useState(0);
  const seenItems = useRef<{ conversation: string | null; count: number }>({
    conversation: null,
    count: 0,
  });
  useEffect(() => {
    const previous = seenItems.current;
    seenItems.current = { conversation: id, count: liveItemCount };
    if (
      previous.conversation !== id ||
      state.history ||
      followingLatest.current
    ) {
      setNewCount(0);
      return;
    }
    if (liveItemCount > previous.count)
      setNewCount((count) => count + liveItemCount - previous.count);
  }, [id, liveItemCount, state.history]);
  // Scrolling up loads earlier rows; the first visible row stays in place.
  const earlierAnchor = useRef<RowPlace | null>(null);
  const loadEarlier = useCallback(() => {
    earlierAnchor.current = firstRowPlace(transcriptRef.current);
    void controller.loadEarlier().catch((cause) => {
      earlierAnchor.current = null;
      setError(clientError(cause).message);
    });
  }, [controller, setError]);
  const earlierShown = useRef(0);
  useLayoutEffect(() => {
    const transcript = transcriptRef.current;
    const letGo = earlierShown.current > 0 && !state.earlier.length;
    earlierShown.current = state.earlier.length;
    // Latest let the earlier rows go: the reader is on the newest at once, so
    // no scroll lands them at the top of what is left, where the earlier
    // rows would load again.
    if (
      letGo &&
      !state.history &&
      !state.loadingConversation &&
      followingLatest.current
    )
      scrollToLatest();
    else if (transcript) keepPlace(transcript, earlierAnchor.current);
    earlierAnchor.current = null;
  }, [state.earlier, state.history, state.loadingConversation]);
  const topSentinel = useRef<HTMLDivElement>(null);
  const canLoadEarlier =
    !state.history && state.earlierAvailable && historyReady;
  useEffect(() => {
    const target = topSentinel.current;
    const root = transcriptRef.current;
    if (
      !canLoadEarlier ||
      olderWaiting ||
      !target ||
      !root ||
      typeof IntersectionObserver === 'undefined'
    )
      return;
    const observer = new IntersectionObserver(
      ([entry]) => {
        if (entry?.isIntersecting && !followingLatest.current) loadEarlier();
      },
      { root, rootMargin: '480px 0px 0px 0px' },
    );
    observer.observe(target);
    return () => observer.disconnect();
  }, [canLoadEarlier, olderWaiting, loadEarlier, id]);
  function openContextSheet() {
    overlay.open({
      kind: 'sheet',
      key: 'conversation-context',
      // Full height on phones, a side sheet on tablets (responsive.css).
      className: 'context-sheet',
      title: 'Conversation details',
      description: '',
      content: sheetHosted ? (
        <ContextSlot active className="context-sheet-slot" host={contextHost} />
      ) : (
        contextRail
      ),
    });
  }
  function toggleContext() {
    if (!hosted) {
      openContextSheet();
      return;
    }
    // Act on the width now, not the last render: layout can still be
    // settling right after a load or a panel change.
    const width = chatWorkspaceRef.current?.getBoundingClientRect().width;
    const narrowNow = width ? isNarrowChat(width, narrowChat) : narrowChat;
    if (narrowNow !== narrowChat) setNarrowChat(narrowNow);
    if (narrowNow) setFloatingOpen((open) => (floatingContext ? !open : true));
    else {
      // The press acts on what the person sees, and holds in this chat.
      const open = !cardActive;
      setDetailsChoice({ conversation: id, open });
      // Closing details that have something in them is remembered for other
      // chats too (U3); opening them forgets it.
      const hidden = open ? false : !detailsEmpty || contextHidden;
      setContextHiddenState(hidden);
      try {
        if (hidden) localStorage.setItem(CONTEXT_HIDDEN_KEY, '1');
        else localStorage.removeItem(CONTEXT_HIDDEN_KEY);
      } catch {
        /* The choice still applies for this session. */
      }
    }
  }
  const toggleFromShortcut = useEffectEvent(() => {
    if (id && hosted) toggleContext();
  });
  const shortcutCount = useRef(contextToggle);
  useEffect(() => {
    if (shortcutCount.current === contextToggle) return;
    shortcutCount.current = contextToggle;
    toggleFromShortcut();
  }, [contextToggle]);
  // Once the chat's agents and outputs have loaded, what its details hold is
  // known (5.6 K1): for the next time the chat opens, for the toggle's dot,
  // and to close remembered details that hold nothing now.
  const detailsSettled =
    contextReady &&
    delegatedPage !== null &&
    (madeOutputs !== null || outputsRead.error !== '');
  const detailsExpected = Boolean(
    delegatedPage?.items.length ||
    delegatedPage?.own_run ||
    madeOutputs?.items.length ||
    madeOutputs?.counts?.working ||
    madeOutputs?.deleted?.length ||
    resources.length,
  );
  const detailsFull = detailsSettled && !detailsEmpty;
  const detailsNone = detailsSettled && !detailsExpected && detailsEmpty;
  useEffect(() => {
    if (!id || !pinnedContext) return;
    // Nothing in them is never remembered as open, also when the person opened
    // them: the next visit would open them only to close them again.
    if (detailsNone) {
      rememberDetailsShown(id, false);
      if (chosenOpen === null && visitOpen) setEmptied(id);
    } else if (chosenOpen !== null) rememberDetailsShown(id, chosenOpen);
    else if (detailsFull) rememberDetailsShown(id, true);
  }, [id, pinnedContext, chosenOpen, detailsFull, detailsNone, visitOpen]);
  // Something to see that came after the chat painted: a dot on the toggle.
  const detailsNew =
    pinnedContext &&
    !cardActive &&
    chosenOpen === null &&
    !contextHidden &&
    detailsFull;
  // Shown or not is known from the chat's first paint (nothing opens it later).
  const contextShown =
    hosted &&
    (floatingContext || chosenOpen !== null || visit?.conversation === id)
      ? cardActive
      : undefined;
  const needsModel =
    !isRunning &&
    Boolean(state.workspace) &&
    state.status === 'ready' &&
    !sendActionReady;
  // One way forward when the model can't answer (decision 10): reconnect its
  // provider, or choose a model (Setup when nothing can be chosen yet).
  const modelStatus = state.workspace?.model_status;
  const visionEndpoint = modelStatus?.vision_endpoint_id;
  // The backup model answers while this chat's model can't (#140).
  const answeringBackup =
    modelStatus?.state === 'unavailable' ? modelStatus.backup_name || '' : '';
  const reconnect =
    modelStatus?.state === 'unavailable' && modelStatus.fix === 'reconnect';
  const anyModel = (state.handshake?.models ?? []).some(
    (model) => model.available,
  );
  // Why the model can't answer, on its fix too: a one-line composer has no
  // model pill to hover, and this button is what the eye lands on.
  const unavailableHint =
    modelStatus?.state === 'unavailable'
      ? `Unavailable — ${modelStatus.reason || "it isn't ready right now"}`
      : '';
  const setupWords = reconnect
    ? reconnectWords(chatProvider)
    : modelStatus?.state === 'unavailable'
      ? 'Choose another model'
      : anyModel
        ? 'Choose a model'
        : 'Set up a model';
  // Large text leaves room for the first word or two beside the voice buttons.
  const setupShort = largeText
    ? setupWords.replace(/ (a|another) model$/, '')
    : setupWords;
  const setupButton = (
    <Button
      className="composer-setup-model"
      aria-label={setupShort === setupWords ? undefined : setupWords}
      aria-description={unavailableHint || undefined}
      onClick={() => {
        if (reconnect) navigate(providerSheetPath(chatProvider));
        else if (anyModel) setModelPickerOpen(true);
        else {
          openedSetupFrom(id ?? null);
          navigate('/setup');
        }
      }}
    >
      {setupShort}
    </Button>
  );
  const setupModelButton = unavailableHint ? (
    <Hint label={unavailableHint}>{setupButton}</Hint>
  ) : (
    setupButton
  );
  // Why the chat's settings can't change right now, said when one is tapped.
  const controlsWait = isRunning
    ? 'You can change this when Row-Bot is done.'
    : talkBusy
      ? 'You can change this when Talk has ended.'
      : busy || composerBusy
        ? 'You can change this in a moment.'
        : '';
  const composerControls = (
    <ComposerControls
      key={id}
      composer={composerSnapshot ?? undefined}
      onSkillAction={skillAction}
      skillsOpen={skillsOpen}
      onSkillsOpenChange={setSkillsOpen}
      waits={controlsWait}
      working={isRunning}
      onError={setError}
      onNotice={(text) => overlay.notify(text)}
      onAttach={(picker) => void attach(picker)}
      attachDisabled={busy}
      onAddResource={(opener) => setup(opener)}
      onAddDocument={(opener) => setup(opener, true)}
      modelPickerOpen={modelPickerOpen}
      onModelPickerOpenChange={setModelPickerOpen}
      singleLine={singleLine}
      phone={phone}
      targets={
        phone
          ? {
              resources,
              selected: id ? (targetSelection[id] ?? defaultTargetIds) : [],
              onChange: chooseTarget,
            }
          : undefined
      }
      contextUsage={state.workspace?.context_usage}
      anchor={composerFieldRef}
    />
  );
  // What goes with the draft, or a note about it, above the message field.
  const chipsShown =
    (!!resources.length && !phone) ||
    aboutDocuments ||
    !!draft.attachments.length ||
    !!pendingUploads.length ||
    (singleLine && needsModel) ||
    !!answeringBackup;
  // A phone's composer is one row until there is something to send, or while
  // large text needs the row for a longer hint.
  const longHint = largeText && (isRunning || incognito || keepGoing);
  const composerRows = singleLine
    ? draftEmpty && !chipsShown && !longHint
      ? 'one'
      : 'two'
    : undefined;
  // A phone's field that gains or loses its second row keeps its end where it
  // is, so the messages keep their size. While the browser lays that out they
  // can be taller for a moment (WebKit both ways, Chromium as it empties),
  // which cuts the scroll position short and leaves no size change to follow:
  // the newest message goes back before anything is painted. WebKit does the
  // same when a draft's last line loses its only letter.
  const lastLineEmpty = draft.text.endsWith('\n');
  useLayoutEffect(() => {
    if (
      composerRows &&
      hasLiveTranscript &&
      !state.history &&
      !state.loadingConversation &&
      followingLatest.current
    )
      scrollToLatest();
    // Only the field's own change: the chat's are followed above.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [composerRows, lastLineEmpty]);
  const uploadsGoing = pendingUploads.some((item) => !item.error);
  const sendBlocked =
    busy ||
    uploadsGoing ||
    Boolean(pendingSteering) ||
    Boolean(pendingSubmit) ||
    Boolean(pendingResume);
  // A send still finishing holds a press for a moment, never refuses it (U170).
  const pressBlocked = sendBlocked && (!busy || uploadsGoing);
  const pressNow = useRef<() => void>(() => undefined);
  useLayoutEffect(() => {
    pressNow.current = () => (running ? queueTyped() : send());
  });
  /** A press on Queue that ends as the answer does, and its button goes, still counts. */
  function sendIfItGoes(event: ReactPointerEvent<HTMLButtonElement>) {
    const button = event.currentTarget;
    const { clientX, clientY } = event;
    const press = new AbortController();
    const during = { capture: true, signal: press.signal };
    window.addEventListener(
      'pointerup',
      (up) => {
        press.abort();
        const drift = Math.hypot(up.clientX - clientX, up.clientY - clientY);
        if (!button.isConnected && !(drift > 8)) pressNow.current();
      },
      during,
    );
    window.addEventListener('pointercancel', () => press.abort(), during);
  }
  const runAnnouncement = generation
    ? ({
        running: 'Row-Bot is working.',
        stopping: 'Stopping — waiting for the worker to finish.',
        stopped: 'Stopped.',
        waiting_approval: waitingOnQuestion
          ? 'Waiting for your answer.'
          : 'Waiting for your approval.',
        completed: 'Response complete.',
        interrupted: claudeSignedOut
          ? 'Claude signed you out.'
          : signInNeeded
            ? `Sign in to ${signInNeeded} again.`
            : withdrawn
              ? failureReason
              : `The response was interrupted.${failureReason ? ` ${failureReason}` : ''}`,
      }[generation.status] ?? '')
    : '';
  return (
    <TranscriptContexts
      cardActions={cardActions}
      speakers={speakers}
      delegatedRuns={delegatedRuns}
      processes={processes}
      recordings={recordings}
      videoEdits={videoEdits}
      deliveries={deliveries}
    >
      <div
        data-live={hasLiveTranscript || undefined}
        data-composer-rows={composerRows}
        className={`chat-workspace${compactContext ? ' compact-context' : ''}${pinnedContext ? ` details-wide ${roomyChat ? 'details-float' : 'details-rail'}` : ''}${pinnedContext && cardActive ? ' details-open' : ''}`}
        ref={chatWorkspaceRef}
      >
        <div
          className="chat-content"
          ref={chatContentRef}
          role="region"
          tabIndex={0}
          aria-label="Chat"
        >
          <ConversationHeader
            title={title}
            canRename={Boolean(
              id && state.conversation && state.status === 'ready',
            )}
            onRename={rename}
            model={
              id
                ? // A helper's header also says how it thinks (B386).
                  [modelName, ownRun?.reasoning].filter(Boolean).join(' · ')
                : undefined
            }
            onModel={
              id && controls
                ? () =>
                    controlsWait
                      ? overlay.notify(controlsWait)
                      : setModelPickerOpen(true)
                : undefined
            }
            modelWaits={Boolean(controlsWait)}
            onNewChat={onNewChat}
            onFind={id ? findConversation : undefined}
            onShare={id ? manageConversation : undefined}
            onContext={
              id && (hosted || compactContext) ? toggleContext : undefined
            }
            contextPressed={contextShown}
            contextNew={detailsNew}
            contextDisabled={!contextReady}
            actions={headerActions}
            leading={headerLeading}
            incognito={incognito}
            workingOn={workingOn}
            // A phone's Waiting strip already says it, under the chat.
            waiting={
              id && !phone ? (
                <WaitingChip
                  conversationId={id}
                  waits={waits.waits}
                  onOpen={
                    (hosted || compactContext) && !cardActive && contextReady
                      ? toggleContext
                      : undefined
                  }
                />
              ) : undefined
            }
            // Incognito is in + › Chat settings on a phone (B2).
            menuActions={headerMenu}
            trailingMenuActions={(() => {
              const item = id
                ? learningMenuItem({ id, title, incognito })
                : null;
              const move: MenuAction | null =
                id && !incognito
                  ? {
                      label: 'Move to project…',
                      icon: <FolderInput size={16} />,
                      onSelect: (opener) =>
                        projectActions.moveChats(
                          [{ id, title, project_id: projectId }],
                          opener,
                        ),
                    }
                  : null;
              // In a project: this chat's settings become what its new chats start with (5.6 P3).
              const adopt: MenuAction | null =
                id && project && !project.archived
                  ? {
                      label: "Use this chat's settings for new chats",
                      description: `Model, agent, approval and code folder, for new chats in ${project.name}`,
                      icon: <SlidersHorizontal size={16} />,
                      onSelect: () =>
                        void projectActions.adoptChatSettings(project, id),
                    }
                  : null;
              const forget = id ? forgetMenuItem({ id, incognito }) : [];
              return [move, adopt, item, ...forget].filter(
                (entry): entry is MenuAction => entry !== null,
              );
            })()}
            breadcrumb={breadcrumb}
          >
            {/* A phone has no sidebar: a sandbox or a view-only tab says so here, one icon (R7). */}
            {phone && <PhoneNotices combined />}
          </ConversationHeader>
          <div
            role="log"
            aria-label="Conversation"
            aria-live="polite"
            aria-relevant="additions"
            // Busy while the messages above the newest are still to be drawn.
            aria-busy={olderWaiting || undefined}
            className="transcript"
            data-clipped={emptyClipped || undefined}
            ref={transcriptRef}
            tabIndex={0}
            onScroll={(event) => {
              if (state.loadingConversation) return;
              const transcript = event.currentTarget;
              const following =
                transcript.scrollHeight -
                  transcript.clientHeight -
                  transcript.scrollTop <=
                24;
              if (state.history) {
                setShowLatest(true);
                return;
              }
              const pinned = pinnedGeometry.current;
              if (
                !following &&
                followingLatest.current &&
                pinned &&
                (transcript.scrollHeight !== pinned.height ||
                  transcript.clientHeight !== pinned.client ||
                  transcript.clientWidth !== pinned.width)
              ) {
                // The layout moved under a reader who was following (a panel
                // opened, the composer changed height): stay on the latest.
                scrollToLatest();
                return;
              }
              followingLatest.current = following;
              if (olderWaiting) olderAnchor.current = firstRowPlace(transcript);
              setShowLatest(!following);
              if (following) setNewCount(0);
            }}
          >
            <div
              className="transcript-content"
              ref={transcriptContentRef}
              style={{ display: 'flow-root' }}
            >
              {canLoadEarlier && (
                <div className="transcript-sentinel" ref={topSentinel}>
                  <Button
                    variant="ghost"
                    disabled={state.loadingEarlier}
                    onClick={loadEarlier}
                  >
                    {state.loadingEarlier
                      ? 'Loading earlier messages…'
                      : 'Earlier messages'}
                  </Button>
                </div>
              )}
              {state.history?.previous_cursor && (
                <div className="transcript-sentinel">
                  <Button
                    variant="ghost"
                    disabled={!historyReady}
                    onClick={() =>
                      void controller
                        .showHistory(undefined, state.history!.previous_cursor!)
                        .catch((e) => setError(clientError(e).message))
                    }
                  >
                    Earlier messages
                  </Button>
                </div>
              )}
              {forkedFrom &&
                !canLoadEarlier &&
                !state.history?.previous_cursor &&
                !state.loadingConversation && (
                  <div
                    className="transcript-note"
                    role="note"
                    data-note="forked"
                  >
                    <GitBranch aria-hidden />
                    <span>
                      Forked from “{forkedFromTitle}” ·{' '}
                      <Link
                        to={`/conversations/${encodeURIComponent(forkedFrom.id)}`}
                      >
                        Open original
                      </Link>
                    </span>
                  </div>
                )}
              {state.loadingConversation ? (
                <Skeleton label="Opening conversation" />
              ) : items.length || pending?.conversation === id ? (
                <TeachContext.Provider value={learningChat.teach}>
                  <SkillOfferContext.Provider value={skillOffers.value}>
                    {(earlierMessages || olderMessages) && (
                      <div className="transcript-earlier" aria-live="off">
                        {earlierMessages}
                        {olderMessages}
                      </div>
                    )}
                    {liveMessages}
                  </SkillOfferContext.Provider>
                </TeachContext.Provider>
              ) : id && state.status === 'disconnected' && !state.projection ? (
                // Not loaded on this device yet: it may well have messages.
                <div className="chat-empty">
                  <p className="chat-empty-lede">
                    This chat opens when Row-Bot reconnects.
                  </p>
                </div>
              ) : (
                <ChatEmpty
                  conversationId={id}
                  disabled={busy}
                  // A prompt fills the composer to edit first (U17).
                  onChoose={editMessage}
                  // A hosted Row-Bot's first chat: one message to tap (U3).
                  first={
                    firstChat
                      ? {
                          prompt: FIRST_MESSAGE,
                          // Its message ends the suggestion; one that
                          // couldn't go leaves it to press again.
                          onSend: (text) => send(text),
                        }
                      : undefined
                  }
                  recent={state.conversations}
                  onOpen={(target) => navigate(`/conversations/${target}`)}
                  design={resources.some(
                    (item) => item.binding.kind === 'artifact',
                  )}
                  coordinates={
                    id && project?.coordinator_id === id ? project.name : ''
                  }
                />
              )}
              {id &&
                !state.history &&
                helperApprovals.map((item) => (
                  <div
                    key={item.id}
                    className="message message-assistant"
                    role="group"
                    aria-label={waitingWords(item)}
                  >
                    <div className="transcript-content">
                      <p className="message-text">
                        {item.kind === 'question'
                          ? `${item.title} has a question.`
                          : `${item.title} is waiting for your approval.`}
                      </p>
                      <ApprovalCard id={item.id} notice />
                    </div>
                  </div>
                ))}
              {pendingShown && (
                <article
                  className="message message-user message-pending"
                  aria-label="You message, sending"
                  data-message-id={pending.id}
                >
                  {lastSpeaker !== 'user' && <TurnMarker role="user" />}
                  <div className="transcript-content">
                    <div className="message-text">
                      <SafeMarkdown text={pending.text} />
                    </div>
                    {pendingState && (
                      <small className="message-delivery-state">
                        {pendingState}
                      </small>
                    )}
                  </div>
                </article>
              )}
              {id &&
                !state.history &&
                (isRunning ||
                  liveTraceGroups.length > 0 ||
                  pendingMedia.length > 0 ||
                  pendingCards.length > 0 ||
                  pendingWorking !== undefined ||
                  computer.visible ||
                  browserLive ||
                  (generation?.approval_id &&
                    generation.status === 'waiting_approval')) && (
                  <div className="message message-assistant message-live">
                    {(pendingShown || lastSpeaker !== 'assistant') && (
                      <TurnMarker role="assistant" />
                    )}
                    <div className="transcript-content">
                      <TranscriptTrace
                        conversation={id}
                        groups={
                          jobCheck
                            ? [...jobCheck.traces, ...liveTraceGroups]
                            : liveTraceGroups
                        }
                        check={
                          jobCheck && {
                            id: jobCheck.row.message_id ?? jobCheck.row.id,
                            answer: jobCheck.firstAnswer!,
                          }
                        }
                        computer={computerLine}
                        browser={browserLive ? browserWait : ''}
                        live={{
                          running: isRunning,
                          thinking: thinkingActive,
                          writing: writingTool,
                          reading: readingDocument,
                          waiting:
                            generation?.status === 'waiting_approval' &&
                            !computerPause,
                          asking: waitingOnQuestion,
                          paused: computerPause,
                          stopping: generation?.status === 'stopping',
                          startedAt: runStartedAt,
                          answering,
                          local: Boolean(state.workspace?.model_status?.local),
                          modelWait,
                          folderWait: writerQueued,
                        }}
                      >
                        {browserLive && (
                          <BrowserStep
                            conversationId={id}
                            onOpen={manageBrowser}
                            onWaiting={setBrowserWait}
                          />
                        )}
                        {computer.visible && (
                          <ComputerStep
                            conversationId={id}
                            snapshot={computer.snapshot}
                            stopped={computer.stopped}
                            loadPreview={controller.computerUsePreview}
                            send={controller.computerUseCommand}
                            onChange={computer.apply}
                            onStopped={computer.markStopped}
                            onSetupDone={cardActions.computerUseReady}
                          />
                        )}
                        {generation?.approval_id &&
                          generation.status === 'waiting_approval' &&
                          computer.checked && (
                            <ApprovalCard
                              key={generation.approval_id}
                              id={generation.approval_id}
                              conversationId={id}
                              hint={
                                approvalEvent?.event.type ===
                                'approval.required'
                                  ? approvalEvent.event.payload
                                  : undefined
                              }
                              // Offered under Ask only: Auto and Hands-off
                              // already decide without the person, and an
                              // agent on Ask never works on Auto.
                              onAllowInChat={
                                controls?.approval_mode !== 'approve' ||
                                state.workspace?.approval?.agent_level ===
                                  'approve' ||
                                childThread
                                  ? undefined
                                  : allowInChat
                              }
                              // A delegated agent's turn is not live here, so
                              // its thread re-reads once the answer is in (B162).
                              onResolved={
                                childThread
                                  ? () => void controller.refreshWorkspace()
                                  : undefined
                              }
                            />
                          )}
                      </TranscriptTrace>
                      {pendingWorking && (
                        <WorkingFilesRow
                          working={pendingWorking}
                          conversation={id}
                        />
                      )}
                      {/* Cards from the turn in flight (a video, a page, a linked
                          conversation) open beside this chat, so they need it. */}
                      <TranscriptCards
                        cards={pendingCards}
                        conversation={id}
                        live
                      />
                      <MessageMedia media={pendingMedia} />
                    </div>
                  </div>
                )}
              {id && !state.history && (
                <UnlistedRecordings
                  conversation={id}
                  shown={transcriptCards}
                  turn={generation?.generation_id}
                  running={Boolean(running)}
                />
              )}
              {unanswered && (
                // A stop can land after queued guidance was delivered: say so
                // instead of leaving the last message silently unanswered.
                <div className="turn-notice" data-tone="neutral">
                  <CircleStop className="turn-notice-icon" aria-hidden />
                  <div className="turn-notice-text">
                    <strong>Stopped before a reply</strong>
                    <span>
                      {nextWaiting
                        ? "Your last message wasn't answered. The message waiting below goes next."
                        : "Your last message wasn't answered."}
                    </span>
                  </div>
                  {!waitingItems.length && (
                    <div className="turn-notice-actions">
                      <Button
                        variant="secondary"
                        disabled={sendBlocked || !sendActionReady}
                        onClick={retryLast}
                      >
                        Send again
                      </Button>
                    </div>
                  )}
                </div>
              )}
              {signInNeeded && (
                <div className="turn-notice" data-tone="warning">
                  <TriangleAlert className="turn-notice-icon" aria-hidden />
                  <div className="turn-notice-text">
                    <strong>
                      {claudeSignedOut
                        ? 'Claude signed you out'
                        : `Sign in to ${signInNeeded} again`}
                    </strong>
                    <span>
                      {claudeSignedOut
                        ? 'Sign in again to keep using your plan.'
                        : `Your ${signInNeeded} sign-in can't be used any more. Sign in, then ${signInRun ? 'run the workflow' : 'send your message'} again.`}
                    </span>
                  </div>
                  <div className="turn-notice-actions">
                    <Button
                      onClick={() => navigate(providerSheetPath(chatProvider))}
                    >
                      Sign in again
                    </Button>
                  </div>
                </div>
              )}
              {freeDayUsed && (
                <div className="turn-notice" data-tone="warning">
                  <TriangleAlert className="turn-notice-icon" aria-hidden />
                  <div className="turn-notice-text">
                    <strong>Today’s free messages are used up</strong>
                    <span>
                      {failureReason.slice(FREE_DAY_USED.length).trim()} Row-Bot
                      stopped here; carry on then, or keep going another way.
                    </span>
                  </div>
                  <div className="turn-notice-actions">
                    {placeKind === 'this_computer' && (
                      <Button onClick={() => navigate('/settings/models')}>
                        Use this computer
                      </Button>
                    )}
                    <Button onClick={() => navigate('/settings/models')}>
                      Sign in with a plan
                    </Button>
                    <Button
                      onClick={() =>
                        void platform.openExternal(OPENROUTER_CREDITS)
                      }
                    >
                      Add credits
                    </Button>
                  </div>
                </div>
              )}
              {withdrawn && !runRetries && (
                <div className="turn-notice" data-tone="warning">
                  <TriangleAlert className="turn-notice-icon" aria-hidden />
                  <div className="turn-notice-text">
                    <strong>The reply was taken back</strong>
                    <span>{failureReason}</span>
                  </div>
                  <div className="turn-notice-actions">
                    {lastOwn >= 0 && !state.history && (
                      <Button
                        onClick={() =>
                          setEditAsked(items[lastOwn].row.message_id ?? '')
                        }
                      >
                        Edit question
                      </Button>
                    )}
                    {controls && (
                      <Button onClick={() => setModelPickerOpen(true)}>
                        Switch model
                      </Button>
                    )}
                    {canSendAgain && (
                      <Button
                        variant="ghost"
                        disabled={sendBlocked || !sendActionReady}
                        onClick={retryLast}
                      >
                        Try again
                      </Button>
                    )}
                  </div>
                </div>
              )}
              {(interrupted || failed) && !freeDayUsed && (
                <div
                  className="turn-notice"
                  data-tone={interrupted ? 'warning' : 'danger'}
                >
                  <TriangleAlert className="turn-notice-icon" aria-hidden />
                  <div className="turn-notice-text">
                    <strong>
                      {interrupted
                        ? 'The response was interrupted'
                        : 'The response could not finish'}
                    </strong>
                    <span>
                      {failureReason ||
                        (interrupted
                          ? 'Resume to continue where it stopped, or switch to another model.'
                          : 'Try again, or switch to another model.')}
                      {generation?.external_outcome === 'uncertain'
                        ? ' Some steps may already have run, so check what changed before you try again.'
                        : ''}
                    </span>
                  </div>
                  <div className="turn-notice-actions">
                    {interrupted && (
                      <Button
                        disabled={
                          busy ||
                          Boolean(pendingSubmit) ||
                          Boolean(pendingSteering) ||
                          Boolean(pendingResume)
                        }
                        onClick={() => void action('conversation.resume')}
                      >
                        Resume
                      </Button>
                    )}
                    {failed && canSendAgain && (
                      <Button
                        disabled={sendBlocked || !sendActionReady}
                        onClick={retryLast}
                      >
                        Retry
                      </Button>
                    )}
                    {controls && (
                      <Button
                        variant="ghost"
                        onClick={() => setModelPickerOpen(true)}
                      >
                        Switch model
                      </Button>
                    )}
                  </div>
                </div>
              )}
              {onHostedServer &&
                id &&
                !state.history &&
                lastAssistant >= 0 &&
                !turnInFlight &&
                !interrupted &&
                !withdrawn &&
                !failed && <PhoneCard conversationId={id} />}
              {state.history?.next_cursor && (
                <div className="transcript-sentinel">
                  <Button
                    variant="ghost"
                    disabled={!historyReady}
                    onClick={() =>
                      void controller
                        .showHistory(undefined, state.history!.next_cursor!)
                        .catch((e) => setError(clientError(e).message))
                    }
                  >
                    Later messages
                  </Button>
                </div>
              )}
            </div>
          </div>
          {learningChat.sheet}
          {skillOffers.sheet}
          {/* A chat with no messages yet has no latest to go to: scrolled, its
              pill sat over the last suggestion on a phone. */}
          {(state.history || (showLatest && hasLiveTranscript)) && (
            <button
              type="button"
              className="latest-pill"
              aria-label="Latest messages"
              aria-description={
                generation?.status === 'waiting_approval' && !state.history
                  ? 'An approval is waiting'
                  : newCount > 0 && !state.history
                    ? `${newCount} new`
                    : undefined
              }
              onClick={() => {
                followingLatest.current = true;
                setShowLatest(false);
                setNewCount(0);
                if (state.history || state.earlier.length)
                  controller.showLatest();
                else scrollToLatest();
              }}
            >
              <ArrowDown aria-hidden />
              <span aria-hidden>
                {generation?.status === 'waiting_approval' && !state.history
                  ? 'Approval needed'
                  : newCount > 0 && !state.history
                    ? `${newCount} new`
                    : 'Latest'}
              </span>
            </button>
          )}
          <p role="status" className="visually-hidden run-status">
            {runAnnouncement}
          </p>
          {toCheck && (
            <div
              role="alert"
              className="chat-error chat-check"
              ref={noticesAbove}
            >
              <TriangleAlert aria-hidden />
              <span>
                {stillUnknown
                  ? `Row-Bot still can't tell whether ${toCheck.what}.`
                  : `Row-Bot couldn't confirm whether ${toCheck.what}.`}
              </span>
              <div className="chat-check-actions">
                <Button disabled={busy} onClick={() => void check(toCheck)}>
                  {stillUnknown ? 'Check again' : toCheck.label}
                </Button>
                {stillUnknown && (
                  <Button disabled={busy} onClick={() => stopChecking(toCheck)}>
                    Stop checking
                  </Button>
                )}
              </div>
            </div>
          )}
          {error && (
            <div role="alert" className="chat-error" ref={noticesAbove}>
              <TriangleAlert aria-hidden />
              <span>{error.message}</span>
              {error.action && (
                <ErrorFix
                  action={error.action}
                  retry={error.retry}
                  // One that stopped goes only by its own button, beside why.
                  sendNow={
                    nextWaiting && !nextWaiting.stopped
                      ? sendWaitingNow
                      : undefined
                  }
                  chooseModel={
                    controls ? () => setModelPickerOpen(true) : undefined
                  }
                />
              )}
              <button
                type="button"
                className="chat-error-dismiss"
                aria-label="Dismiss error"
                onClick={() => setError('')}
              >
                <X aria-hidden />
              </button>
            </div>
          )}
        </div>
        {id && (
          <form
            className="composer"
            data-single-line={singleLine ? 'true' : undefined}
            data-rows={composerRows}
            data-draft={draft.text.trim() ? 'text' : 'empty'}
            aria-label="Message composer"
            aria-busy={busy || talkBusy}
            onSubmit={(e) => {
              e.preventDefault();
              send();
            }}
          >
            <KeepGoingRow
              conversationId={id}
              activity={`${generation?.generation_id ?? ''}:${generation?.status ?? ''}`}
              running={Boolean(running)}
              ready={contextReady && shellSettled}
              onStopTurn={() => void action('conversation.stop')}
              onLive={setKeepGoingLive}
              resting={waits.waits.some(
                (wait) => wait.conversation_id === id && wait.kind !== 'watch',
              )}
              io={{
                load: (conversation, signal) =>
                  controller.goals(
                    conversation,
                    '',
                    undefined,
                    besideChat(conversation, signal),
                  ),
                review: controller.reviewGoal,
                execute: controller.executeGoal,
              }}
            />
            <WaitingMessages
              items={waitingItems}
              running={turnInFlight}
              busy={busy || state.status !== 'ready'}
              onCheck={waiting.reload}
              onAction={waitingAction}
            />
            {/* Conversation details list the waits while they show. */}
            {!detailsShown && (
              <WaitsStrip
                conversationId={id ?? ''}
                waits={waits}
                compact={phone}
              />
            )}
            <div
              className="composer-field"
              ref={composerFieldRef}
              data-dragging={dragging ? 'true' : undefined}
              // Before the buttons' own handlers, which focus the button.
              onPointerDownCapture={keepFieldFocus}
              onMouseDownCapture={keepFieldFocus}
              onDragEnter={(event) => {
                if (!hasFiles(event)) return;
                event.preventDefault();
                setDragging(true);
              }}
              onDragOver={(event) => {
                if (!hasFiles(event)) return;
                event.preventDefault();
                event.dataTransfer.dropEffect = attachBlocked ? 'none' : 'copy';
              }}
              onDragLeave={(event) => {
                const next = event.relatedTarget;
                if (!(
                  next instanceof Node && event.currentTarget.contains(next)
                ))
                  setDragging(false);
              }}
              onDrop={(event) => {
                if (!hasFiles(event)) return;
                event.preventDefault();
                setDragging(false);
                if (!attachBlocked)
                  void attachFiles(Array.from(event.dataTransfer.files));
              }}
            >
              {dragging && (
                <div className="composer-drop" aria-hidden>
                  <Paperclip />
                  <span>
                    Drop to attach · up to {ATTACHMENT_LIMITS.fileMegabytes} MB
                    each
                  </span>
                </div>
              )}
              {chipsShown && (
                <div
                  className="composer-chips"
                  // One line on a phone: the row scrolls sideways, so it
                  // takes focus for the keys that scroll it.
                  {...(singleLine && {
                    role: 'group',
                    'aria-label': 'Message options',
                    tabIndex: 0,
                  })}
                >
                  {singleLine && needsModel && setupModelButton}
                  {/* A phone chooses them in + › Chat settings, and its
                      header's Working on names the work (B2). */}
                  {!!resources.length && !phone && (
                    <ResourceTargets
                      resources={resources}
                      selected={targetSelection[id] ?? defaultTargetIds}
                      onChange={chooseTarget}
                    />
                  )}
                  {aboutDocuments && chatDocuments && (
                    <ChatDocumentChips
                      conversation={id}
                      list={chatDocuments}
                      onError={setError}
                    />
                  )}
                  <ComposerAttachments
                    attachments={draft.attachments}
                    conversation={id}
                    modelRef={controls?.model_selection?.model_ref}
                    uploads={pendingUploads}
                    retryDisabled={attachBlocked}
                    onRemove={(reference) =>
                      controller.setDraft(id, {
                        ...draft,
                        attachments: draft.attachments.filter(
                          (item) => item.attachment_ref !== reference,
                        ),
                      })
                    }
                    onRetry={(item) => void retryUpload(item)}
                    onDismiss={uploads.dismiss}
                  />
                  {state.workspace?.model_status?.sees_images === false &&
                    draft.attachments.some((a) =>
                      a.mime_type?.startsWith('image/'),
                    ) && (
                      <p className="composer-vision-note" role="status">
                        <ImageOff aria-hidden />
                        {visionEndpoint ? (
                          <>
                            <span>
                              Row-Bot can't tell if {modelName || 'this model'}{' '}
                              sees images. If it does, turn on{' '}
                              <strong>Vision input</strong> for its endpoint.
                            </span>
                            <button
                              type="button"
                              className="composer-vision-choose"
                              onClick={() =>
                                navigate(
                                  `/settings/models?vision-input=${encodeURIComponent(visionEndpoint)}`,
                                )
                              }
                            >
                              Open endpoint
                            </button>
                          </>
                        ) : (
                          <span>
                            {modelName || 'This model'} can't see images.
                          </span>
                        )}
                        <button
                          type="button"
                          className="composer-vision-choose"
                          onClick={() =>
                            navigate('/settings/models#vision-model')
                          }
                        >
                          Choose a vision model
                        </button>
                      </p>
                    )}
                  {answeringBackup && (
                    <p className="composer-vision-note" role="status">
                      <LifeBuoy aria-hidden />
                      <span>
                        {modelName || 'The main model'} isn't available, so{' '}
                        {answeringBackup} will answer.
                      </span>
                    </p>
                  )}
                </div>
              )}
              {singleLine && composerControls}
              <label className="sr-only" htmlFor="message-composer">
                Message
              </label>
              <textarea
                ref={composerRef}
                id="message-composer"
                className="input message-composer"
                value={draft.text}
                rows={1}
                maxLength={200000}
                placeholder={
                  // A one-line field keeps its hint to one line.
                  isRunning
                    ? singleLine
                      ? 'Add to this…'
                      : 'Add to this…'
                    : incognito
                      ? singleLine
                        ? 'Message (incognito)'
                        : INCOGNITO_PLACEHOLDER
                      : keepGoing
                        ? singleLine
                          ? 'Keep going on…'
                          : 'What should Row-Bot keep going on until it’s done?'
                        : singleLine
                          ? 'Message'
                          : 'Message Row-Bot…'
                }
                enterKeyHint={touchFirst ? 'enter' : 'send'}
                aria-describedby={
                  composerStateReason
                    ? 'message-composer-state message-composer-keys'
                    : 'message-composer-keys'
                }
                onChange={(e) => {
                  controller.setDraft(id, {
                    ...draft,
                    text: e.target.value,
                  });
                  setComposerCursor(
                    e.target.selectionStart ?? e.target.value.length,
                  );
                }}
                onSelect={(e) =>
                  setComposerCursor(e.currentTarget.selectionStart ?? 0)
                }
                onPaste={(e) => {
                  // A pasted screenshot or copied files attach; text pastes
                  // as text (parity row 1).
                  const files = Array.from(e.clipboardData?.files ?? []);
                  if (!files.length) {
                    // Formatted text from a page or document keeps its
                    // structure as Markdown; code and plain text paste as is.
                    const field = e.currentTarget;
                    const markdown = inCodeBlock(
                      field.value,
                      field.selectionStart,
                    )
                      ? null
                      : htmlToMarkdown(
                          e.clipboardData?.getData('text/html') ?? '',
                        );
                    if (markdown === null) return;
                    e.preventDefault();
                    applyComposerEdit(field, {
                      from: field.selectionStart,
                      to: field.selectionEnd,
                      insert: markdown,
                      caret: field.selectionStart + markdown.length,
                    });
                    return;
                  }
                  if (!e.clipboardData.getData('text/plain'))
                    e.preventDefault();
                  if (!attachBlocked)
                    void attachFiles(
                      files.map((file, index) =>
                        pastedFileName(file, new Date(), index),
                      ),
                    );
                }}
                onKeyDown={(e) => {
                  if (
                    !e.nativeEvent.isComposing &&
                    (slashPaletteRef.current?.key(e) ||
                      mentionPaletteRef.current?.key(e))
                  ) {
                    e.preventDefault();
                    return;
                  }
                  if (
                    e.key === 'ArrowUp' &&
                    !draft.text &&
                    !e.shiftKey &&
                    !e.altKey &&
                    !e.metaKey &&
                    !e.ctrlKey &&
                    lastUserText &&
                    !lastUser.fromPage
                  ) {
                    // ↑ in an empty composer brings back the last message (one typed, not sent from a page).
                    e.preventDefault();
                    editMessage(lastUserText);
                    if (lastUser.keepGoing) setKeepGoing(true);
                    return;
                  }
                  if (e.nativeEvent.isComposing) return;
                  const field = e.currentTarget;
                  const typed = {
                    text: field.value,
                    start: field.selectionStart,
                    end: field.selectionEnd,
                  };
                  const submit = () => {
                    if (isRunning) queueTyped();
                    else send();
                  };
                  if (e.key === 'Escape') {
                    composerTabReleased.current = true;
                    return;
                  }
                  if (
                    e.key === 'Tab' &&
                    !e.altKey &&
                    !e.ctrlKey &&
                    !e.metaKey
                  ) {
                    if (composerTabReleased.current) {
                      composerTabReleased.current = false;
                      return;
                    }
                    const edit = tabEdit(typed, e.shiftKey);
                    if (edit === null) return;
                    e.preventDefault();
                    if (edit !== KEEP) applyComposerEdit(field, edit);
                    return;
                  }
                  if (!isModifierKey(e.key))
                    composerTabReleased.current = false;
                  if (e.key === '`' && !e.altKey && !e.ctrlKey && !e.metaKey) {
                    const edit = wrapCode(typed);
                    if (edit) {
                      e.preventDefault();
                      applyComposerEdit(field, edit);
                    }
                    return;
                  }
                  if (e.key !== 'Enter' || e.altKey) return;
                  if (e.metaKey || e.ctrlKey) {
                    // Ctrl/Cmd+Enter sends from anywhere, a list or code block too.
                    if (e.shiftKey) return;
                    e.preventDefault();
                    submit();
                    return;
                  }
                  if (e.shiftKey) return;
                  const edit = enterEdit(typed);
                  if (edit) {
                    e.preventDefault();
                    applyComposerEdit(field, edit);
                    return;
                  }
                  // On a phone or touch tablet, Return adds a line; Send sends.
                  if (touchFirst) return;
                  e.preventDefault();
                  submit();
                }}
              />
              {composerSnapshot && (
                <SlashPalette
                  ref={slashPaletteRef}
                  text={draft.text}
                  cursor={composerCursor}
                  commands={composerSnapshot.commands}
                  disabled={isRunning || busy || composerBusy}
                  inputRef={composerRef}
                  onChoose={(command, token) =>
                    void chooseSlash(command, token)
                  }
                />
              )}
              <MentionPalette
                ref={mentionPaletteRef}
                text={draft.text}
                cursor={composerCursor}
                items={mentionItems}
                onQuery={setMentionQuery}
                disabled={busy || composerBusy}
                inputRef={composerRef}
                onConsume={(token, replacement) =>
                  replaceSlashToken(token, replacement)
                }
              />
              <div className="composer-toolbar" ref={toolbarRef}>
                {!singleLine && composerControls}
                <div
                  className="composer-actions"
                  ref={composerActionsRef}
                  {...freshPress}
                >
                  {!singleLine && (
                    <ContextUsage usage={state.workspace?.context_usage} />
                  )}
                  {voiceShown && (
                    <span className="composer-voice">
                      <VoiceControls
                        compact
                        scope={voiceShown}
                        available={
                          voiceExposure.key === voiceHostKey &&
                          voiceExposure.dictate
                        }
                        unavailableReason={voiceExposure.dictateReason}
                        disabled={busy || talkBusy}
                        opening={!voiceScope}
                        start={(request, signal) =>
                          controller.startDictation(voiceShown, request, signal)
                        }
                        transcribe={(handle, utterance, audio, signal) =>
                          controller.transcribeDictation(
                            voiceShown,
                            handle,
                            utterance,
                            audio,
                            signal,
                          )
                        }
                        stop={(handle, signal) =>
                          controller.stopDictation(voiceShown, handle, signal)
                        }
                        applyTranscript={(scope, result) =>
                          controller.applyDictation(scope, result)
                        }
                      />
                      <ConversationVoice
                        key={`talk:${voiceShown.clientSessionId}:${voiceShown.serverEpoch}:${voiceShown.conversationId}:${voiceShown.selectionKey}`}
                        compact
                        chevron
                        startOnOpen={singleLine}
                        controller={controller}
                        scope={voiceShown}
                        available={
                          voiceExposure.key === voiceHostKey &&
                          voiceExposure.talk
                        }
                        phone={phone}
                        waiting={waitingApprovals}
                        outputs={madeOutputs?.items}
                        focusComposer={() =>
                          composerRef.current?.focus({ preventScroll: true })
                        }
                        unavailableReason={voiceExposure.talkReason}
                        needs={voiceExposure.talkNeeds}
                        liveProviders={
                          voiceExposure.key === voiceHostKey
                            ? voiceExposure.live
                            : []
                        }
                        incognito={incognito}
                        disabled={busy}
                        opening={!voiceScope}
                        running={isRunning}
                        onBusy={setTalkBusy}
                        context={
                          controls?.model_selection && state.conversation
                            ? {
                                conversation_revision:
                                  state.conversation.revision,
                                model_selection: controls.model_selection,
                                write_targets: resources
                                  .filter((resource) =>
                                    (
                                      targetSelection[id ?? ''] ??
                                      defaultTargetIds
                                    ).includes(resource.binding.binding_id),
                                  )
                                  .map((resource) => ({
                                    kind: resource.binding.kind as
                                      'artifact' | 'workspace',
                                    binding_id: resource.binding.binding_id,
                                    resource_id: resource.binding.resource_id,
                                    binding_revision: resource.binding.revision,
                                    resource_revision:
                                      resource.resource_revision,
                                  })),
                              }
                            : null
                        }
                        targets={resources
                          .filter((resource) =>
                            (
                              targetSelection[id ?? ''] ?? defaultTargetIds
                            ).includes(resource.binding.binding_id),
                          )
                          .map((resource) => resource.title)}
                      />
                    </span>
                  )}
                  {isRunning && draft.text.trim() && (
                    <Button
                      variant="ghost"
                      className="composer-queue-button"
                      aria-label="Queue message"
                      title="Queue this message for the running response (Enter)"
                      disabled={draft.text.length > 16000 || pressBlocked}
                      onPointerDown={sendIfItGoes}
                      onClick={() => queueTyped()}
                    >
                      <ListPlus size={16} aria-hidden />
                      <span>Queue</span>
                    </Button>
                  )}
                  {!singleLine && needsModel && setupModelButton}
                  {!isRunning && !keepGoingLive && !incognito && (
                    <IconButton
                      label="Keep going until it's done"
                      hint={
                        keepGoing
                          ? 'Keep going is on: send what to do'
                          : "Keep going until it's done"
                      }
                      className="composer-keep-going"
                      pressed={keepGoing}
                      onClick={() => setKeepGoing((value) => !value)}
                    >
                      <KeepGoingIcon size={18} aria-hidden />
                    </IconButton>
                  )}
                  <span className="composer-primary-slot">
                    {/* One button morphs between Send and Stop, so focus and
                      position hold while a response starts and ends. */}
                    <Button
                      type={running ? 'button' : 'submit'}
                      variant={running ? 'secondary' : 'primary'}
                      iconOnly
                      className={`composer-primary ${running ? 'composer-stop' : 'composer-send'}`}
                      data-state={running ? 'stop' : 'send'}
                      aria-label={running ? 'Stop' : 'Send'}
                      title={running ? 'Stop' : undefined}
                      aria-describedby={
                        !running && composerStateReason
                          ? 'message-composer-state'
                          : undefined
                      }
                      disabled={
                        running
                          ? !generation.can_stop
                          : pressBlocked ||
                            !draft.text.trim() ||
                            (!stillOpening &&
                              (state.status !== 'ready' || !sendActionReady))
                      }
                      onClick={
                        running
                          ? (event) => {
                              event.preventDefault();
                              void action('conversation.stop');
                            }
                          : undefined
                      }
                    >
                      <ArrowUp
                        className="composer-primary-send"
                        size={18}
                        aria-hidden
                      />
                      <Square
                        className="composer-primary-stop"
                        size={14}
                        aria-hidden
                      />
                    </Button>
                  </span>
                </div>
              </div>
            </div>
            {/* OpenAI's official sign-in says, while a chat uses it, whose plan pays (C1). */}
            {chatProvider === 'chatgpt_siwc' && (
              <ChatGptPlanLine io={controller} />
            )}
            <p id="message-composer-keys" className="visually-hidden">
              {touchFirst
                ? 'Return adds a line; use Send to send.'
                : 'Enter sends; Shift+Enter adds a line. In a list or code block, Tab indents; Escape, then Tab, moves on.'}
            </p>
            {composerStateReason && (
              <p
                id="message-composer-state"
                className="composer-state-reason visually-hidden"
                role="status"
              >
                {composerStateReason}
              </p>
            )}
            {/* Always there: a screen reader reads out what comes into it. */}
            <small className="composer-held" role="status">
              {heldShown
                ? 'Your message goes as soon as Row-Bot is ready for it.'
                : unsent?.conversationId === id && unsent.text === draft.text
                  ? 'This message wasn’t sent. Send it again if you still want to.'
                  : ''}
            </small>
            <div
              className="composer-status-row"
              data-visible={
                state.draftStatus === 'conflict' ||
                state.draftStatus === 'failed'
                  ? 'true'
                  : undefined
              }
            >
              {/* Saving is silent; only a failure or conflict is shown. */}
              <small
                role="status"
                className={`draft-status${
                  state.draftStatus === 'conflict' ||
                  state.draftStatus === 'failed'
                    ? ''
                    : ' visually-hidden'
                }`}
              >
                {state.draftStatus === 'saving'
                  ? 'Saving draft…'
                  : state.draftStatus === 'conflict'
                    ? 'This message was also changed somewhere else. What you wrote here is kept.'
                    : state.draftStatus === 'failed'
                      ? 'Draft could not be saved. Keep this page open and reconnect.'
                      : incognito
                        ? 'Unsent text stays in this window'
                        : 'Draft saved'}
              </small>
              {state.draftStatus === 'conflict' && (
                <Button
                  variant="ghost"
                  onClick={() =>
                    overlay.open({
                      title: 'Which text do you want to keep?',
                      description:
                        'You wrote this message here and in another window or on another device.',
                      content: <DraftConflict id={id} />,
                    })
                  }
                >
                  Choose which to keep
                </Button>
              )}
              {state.draftStatus === 'failed' && (
                <Button
                  variant="ghost"
                  onClick={() => void controller.retryDraft(id)}
                >
                  Retry saving draft
                </Button>
              )}
            </div>
          </form>
        )}
        {(hosted || sheetHosted) &&
          contextRail &&
          createPortal(contextRail, contextHost!.element)}
        {hosted ? (
          <ContextSlot
            active={cardActive}
            className={`context-card ${floatingContext ? 'context-card-floating' : 'context-card-pinned'}`}
          />
        ) : (
          !compactContext && contextRail
        )}
      </div>
    </TranscriptContexts>
  );
}
