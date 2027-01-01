import {
  useCallback,
  useEffect,
  useId,
  useRef,
  useState,
  type ReactNode,
  type RefObject,
} from 'react';
import * as Dropdown from '@radix-ui/react-dropdown-menu';
import {
  Blocks,
  Bot,
  Camera,
  Check,
  ChevronLeft,
  ChevronRight,
  Cpu,
  File as FileIcon,
  FolderOpen,
  FolderPlus,
  LibraryBig,
  HatGlasses,
  Image as ImageIcon,
  Paperclip,
  Plus,
  Search,
  Settings2,
  SlidersHorizontal,
  Sparkles,
  type LucideIcon,
} from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import type {
  ContextUsageView,
  ConversationComposer,
  ConversationControls,
  ConversationControlsPayload,
  ConversationView,
  ModelChoice,
  ReasoningSelectionValue,
  ResourceView,
} from '../../api/types';
import { aborted, clientError, LevelNotSavedError } from '../../api/errors';
import type { FilePickerOptions } from '../../platform/types';
import { useClientState, useRuntime } from '../../runtime';
import { Button, Hint, Menu, useMenuOpen } from '../../ui/primitives';
import ComposerSkills, {
  SkillsAnchor,
  type ComposerSkillAction,
} from './ComposerSkills';
import ModelPicker from './ModelPicker';
import type { ListedModel, VisibilityAction } from './ModelList';
import {
  modelRefName,
  modelUsable,
  providerSheetPath,
  rememberRecentModel,
  splitModelLabel,
} from './model-choices';
import {
  ContextDetailsPopover,
  describeContextUsage,
  Ring,
} from './ContextUsage';
import { AppIcon } from '../apps/parts';
import { currentProfileChoice, profileChoices } from './agent-profiles';
import {
  APPROVAL_ICONS,
  APPROVAL_LABELS,
  APPROVAL_LEVELS,
  SHARED_CONVERSATION_NOTE,
  agentLevelNote,
  approvalDescriptions,
  pastAgentsLevel,
  approvalLevel,
  useConfirmFullAutonomy,
  type ApprovalLevel,
} from './approval-levels';
import { ATTACHMENT_LIMITS } from './attachment-limits';
import { openedSetupFrom } from './first-chat';
import { useIncognitoSwitch } from './incognito';
import { currentThinkingLabel } from './slash-arguments';
import { targetGroups, type TargetKind } from './ResourceTargets';
import '../../ui/styles/phone-composer.css';
import { modelSettingsPath } from '../local-runtime/LocalModelSheet';

/**
 * The composer's left cluster: a + menu (attach, add resource, skills, agent
 * profile, mode), the model pill with its picker, and an approval shield whose
 * glyph shows Ask/Auto/Hands-off/Block. Hands-off reads as words, in
 * the warning tone, while it is on, and turning it on the first time asks
 * once. The server supplies exact-model choices; presentation never invents
 * efforts. A narrow composer (`singleLine`) keeps the + and the shield: the
 * model and context usage move into the + and the picker opens above the
 * field.
 *
 * On a phone (`phone`, B2 / D9 A) the + sheet holds Camera, Photos and Files
 * tiles, then Use an app, Skills and Chat settings ›. Chat settings is one
 * level down, in the same sheet, with ‹ back: Approvals, Agent, Mode, the
 * folder or design it works in, and Incognito. The model is in the chat's
 * header and the context line in Conversation details.
 */
/** How far a one-line composer's + submenus overlap the + menu (it sits at the screen's edge). */
const SUBMENU_OVERLAP = 232;

/** The phone's attach tiles and what each asks the picker for. */
const ATTACH_TILES: readonly [string, LucideIcon, FilePickerOptions][] = [
  ['Camera', Camera, { accept: 'image/*', capture: 'environment' }],
  ['Photos', ImageIcon, { accept: 'image/*' }],
  ['Files', FileIcon, {}],
];

/** Where the phone's + sheet is: +, Chat settings, or a choice below them. */
type SheetLevel =
  'plus' | 'settings' | 'apps' | 'approvals' | 'agent' | 'mode' | 'target';
const SHEET_TITLES: Record<Exclude<SheetLevel, 'plus'>, string> = {
  settings: 'Chat settings',
  apps: 'Use an app',
  approvals: 'Approvals',
  agent: 'Agent',
  mode: 'Mode',
  target: 'Work in a folder or design',
};
/** One level up: Chat settings' choices go back to it, the rest to +. */
const parentLevel = (level: SheetLevel): SheetLevel =>
  level === 'settings' || level === 'apps' ? 'plus' : 'settings';

/** Why nothing can change here without a connection. */
const OFFLINE = 'You can change this once Row-Bot is connected again.';
/** What a new level counts for while Row-Bot works. */
const WORKING_LEVEL =
  "Counts from Row-Bot's next action. Work it does by itself, like a workflow, only gets stricter.";
/** A reply started on Block was given no tools that change things. */
const WORKING_ON_BLOCK =
  'A looser level may only count from your next message.';

/** The radio value of a target kind's None. */
const NO_TARGET = 'none';

// The start-up handshake just read the list; later opens re-read it.
let choicesReadAt = Date.now();
// It doesn't ask Ollama what is installed: the first open does.
let installedReadAt = -Infinity;
/** Re-read the model list when the picker opens, at most every 30 s. */
function refreshChoicesSoon(controller: {
  refreshChoices?: () => Promise<void>;
}) {
  const now = Date.now();
  if (!controller.refreshChoices || now - choicesReadAt < 30_000) return;
  choicesReadAt = now;
  void controller.refreshChoices().catch(() => undefined);
}
/**
 * Have Row-Bot look at what Ollama has on this computer when the picker opens,
 * at most every 30 s. Models it didn't list yet come on the models live topic.
 */
function findInstalledSoon(controller: {
  localRuntime?: () => Promise<unknown>;
}) {
  const now = Date.now();
  if (!controller.localRuntime || now - installedReadAt < 30_000) return;
  installedReadAt = now;
  void controller.localRuntime().catch(() => undefined);
}

/** A phone sheet row: a glyph in a tile, its name with one line under it. */
function RowLabel({
  icon,
  title,
  detail,
}: {
  icon: ReactNode;
  title: string;
  detail?: string;
}) {
  return (
    <>
      <span className="composer-sheet-icon" aria-hidden>
        {icon}
      </span>
      <span className="menu-item-label">
        {title}
        {detail && <small>{detail}</small>}
      </span>
    </>
  );
}

/** A menu row whose choices have to wait: a tap says why, and when they can change, in the row itself. */
function WaitingRow({
  waits,
  className,
  children,
}: {
  waits: string;
  className: string;
  /** The row with *why* as its line; none until it is asked for. */
  children(why?: string): ReactNode;
}) {
  const [asked, setAsked] = useState(false);
  return (
    <Dropdown.Item
      className={className}
      aria-disabled
      aria-description={waits}
      onSelect={(event) => {
        event.preventDefault();
        setAsked(true);
      }}
    >
      {children(asked ? waits : undefined)}
      {asked && (
        <span className="visually-hidden" role="status">
          {waits}
        </span>
      )}
    </Dropdown.Item>
  );
}

/** The chat's Incognito switch (N11), the one the phone's ⋯ menu had. */
function IncognitoItem({
  conversation,
  disabled,
}: {
  conversation: Pick<ConversationView, 'id' | 'revision' | 'incognito'>;
  disabled: boolean;
}) {
  const turn = useIncognitoSwitch();
  const [saving, setSaving] = useState(false);
  const on = Boolean(conversation.incognito);
  return (
    <Dropdown.CheckboxItem
      className="menu-item composer-sheet-row composer-sheet-switch"
      checked={on}
      disabled={disabled || saving}
      // The switch flips in place; the sheet stays open.
      onSelect={(event) => event.preventDefault()}
      onCheckedChange={async () => {
        setSaving(true);
        try {
          await turn(conversation);
        } finally {
          setSaving(false);
        }
      }}
    >
      <RowLabel
        icon={<HatGlasses size={18} />}
        title="Incognito"
        detail={
          on
            ? 'On: nothing here is saved to memory'
            : 'Keep this chat out of memory'
        }
      />
      <span className="toggle-track" aria-hidden />
    </Dropdown.CheckboxItem>
  );
}

/** Why a choice wasn't saved; for an approval level (`wanted`), with the one that `holds` when Row-Bot said. */
function notSaved(
  cause: unknown,
  wanted?: ApprovalLevel,
  holds?: ApprovalLevel | '',
): string {
  const { code, message } = clientError(cause);
  if (!wanted) return message;
  const why =
    code === 'revision_conflict'
      ? 'The chat kept changing at the same moment: choose it again.'
      : aborted(cause) || code === 'operation_uncertain'
        ? 'The connection was interrupted: choose it again.'
        : message;
  return `The approval level wasn't changed to ${APPROVAL_LABELS[wanted]}. ${holds ? `This chat is on ${APPROVAL_LABELS[holds]}. ` : ''}${why}`;
}

export default function ComposerControls({
  composer,
  onSkillAction = async () => undefined,
  skillsOpen = false,
  onSkillsOpenChange = () => undefined,
  waits = '',
  working = false,
  onError,
  onNotice,
  onAttach,
  onAddResource,
  onAddDocument,
  attachDisabled = false,
  modelPickerOpen,
  onModelPickerOpenChange,
  singleLine = false,
  phone = false,
  targets,
  contextUsage,
  anchor,
}: {
  composer?: ConversationComposer;
  onSkillAction?: ComposerSkillAction;
  skillsOpen?: boolean;
  onSkillsOpenChange?(open: boolean): void;
  /** Why the chat's controls can't change right now, and when they can; the approval level always can. */
  waits?: string;
  /** Row-Bot is working in this chat: a new level counts from its next action. */
  working?: boolean;
  onError: (error: string) => void;
  /** Says something where nothing went wrong, such as what has to wait. */
  onNotice: (text: string) => void;
  /** Opens the file picker; the phone's tiles ask for images or the camera. */
  onAttach?: (picker?: FilePickerOptions) => void;
  /** Receives the + trigger so the setup can return focus to it. */
  onAddResource?: (opener: HTMLElement | null) => void;
  /** Add resource, opened on Document: the phone's + has a row for it. */
  onAddDocument?: (opener: HTMLElement | null) => void;
  attachDisabled?: boolean;
  modelPickerOpen?: boolean;
  onModelPickerOpenChange?(open: boolean): void;
  singleLine?: boolean;
  /** The phone layout (below 768px): the + sheet of D9 A. */
  phone?: boolean;
  /** The chat's design and folder write targets, chosen in Chat settings on a phone. */
  targets?: {
    resources: readonly ResourceView[];
    selected: readonly string[];
    onChange(kind: TargetKind, bindingId: string | null): void;
  };
  contextUsage?: ContextUsageView | null;
  /** The field the picker opens above in a one-line composer. */
  anchor?: RefObject<HTMLElement | null>;
}) {
  const state = useClientState(
    'workspace',
    'selectedConversationId',
    'status',
    'handshake',
    'conversation',
  );
  const { controller } = useRuntime();
  const navigate = useNavigate();
  const attachHintId = useId();
  const levelTitleId = useId();
  const [saving, setSaving] = useState(false);
  const [localPickerOpen, setLocalPickerOpen] = useState(false);
  const pickerOpen = modelPickerOpen ?? localPickerOpen;
  const setPickerOpen = onModelPickerOpenChange ?? setLocalPickerOpen;
  // One save at a time: a second choice made meanwhile follows the first.
  const saves = useRef<Promise<void>>(Promise.resolve());
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => void (mounted.current = false);
  }, []);
  // The level being saved, and a save that failed while the phone's sheet covers the composer's error line.
  const [changingTo, setChangingTo] = useState<ApprovalLevel | null>(null);
  const levelPicks = useRef(0);
  const [problem, setProblem] = useState('');
  const openSkillsAfterMenu = useRef(false);
  const openPickerAfterMenu = useRef(false);
  const openContextAfterMenu = useRef(false);
  const [contextOpen, setContextOpen] = useState(false);
  const confirmFullAfterMenu = useRef(false);
  const plusRef = useRef<HTMLButtonElement>(null);
  const shieldRef = useRef<HTMLButtonElement>(null);
  const sheetRef = useRef<HTMLDivElement>(null);
  const confirmFullAutonomy = useConfirmFullAutonomy();
  // The phone's + sheet shows one level at a time.
  const [level, setLevel] = useState<SheetLevel>('plus');
  // Escape and ← read the level shown now: Radix may still hold the
  // previous render's handler when a second key follows at once.
  const levelNow = useRef<SheetLevel>('plus');
  const goTo = (next: SheetLevel) => {
    levelNow.current = next;
    setLevel(next);
  };
  // Typing in the picker also searches every connected provider's chat models.
  const searchModels = useCallback(
    async (query: string, signal: AbortSignal): Promise<ListedModel[]> => {
      const page = await controller.modelCatalogPage(
        'chat',
        undefined,
        query,
        undefined,
        signal,
      );
      return (page?.items ?? []).map((row) => ({
        provider_id: row.provider_id,
        model_ref: row.selection_ref,
        label: `${row.display_name} - ${row.provider_display_name}`,
        available: modelUsable(row),
        reason: row.status_reason || undefined,
        billing: null,
        personal: false,
      }));
    },
    [controller],
  );
  // Connect and Reconnect open that provider's sheet in Settings › Models.
  const providerSheet = (providerId?: string) =>
    navigate(providerSheetPath(providerId));
  // The + menu rises as a sheet on a phone: it opens on the tap (useMenuOpen).
  const plusMenu = useMenuOpen();
  // A level change keeps the focus in the sheet, on the sheet itself, as
  // when it opened from a tap.
  const levelShown = useRef(level);
  useEffect(() => {
    if (levelShown.current === level) return;
    levelShown.current = level;
    sheetRef.current?.focus();
  }, [level]);
  const workspace = state.workspace;
  const controls = workspace?.controls;
  const id = state.selectedConversationId;
  if (!controls || !workspace || workspace.conversation_id !== id) return null;
  const offline = state.status !== 'ready';
  const blocked = offline ? OFFLINE : waits;
  const reasoning =
    workspace.reasoning?.model_ref === controls.model_selection?.model_ref
      ? workspace.reasoning
      : null;
  const profiles = profileChoices(workspace.profiles);
  const currentProfile = currentProfileChoice(
    workspace.profiles,
    controls.profile_id,
  );
  const profile =
    profiles.find((item) => item.id === currentProfile)?.label ?? 'Default';
  const mode = approvalLevel(controls.approval_mode);
  const approval = APPROVAL_LABELS[mode];
  // The shield shows the choice at once: a message sent now waits for it, and goes under it (U131).
  const shownMode = changingTo ?? mode;
  const shownApproval = APPROVAL_LABELS[shownMode];
  const ShownShield = APPROVAL_ICONS[shownMode];
  // The level can change while Row-Bot works; only a lost connection holds it.
  const levelWaits = offline ? OFFLINE : '';
  const workingNote = working
    ? mode === 'block'
      ? WORKING_ON_BLOCK
      : WORKING_LEVEL
    : undefined;
  const Shield = APPROVAL_ICONS[mode];
  const runtimeMode = controls.runtime_mode === 'agent' ? 'Agent' : 'Chat only';
  // Shared channel conversations run on Auto at most; the first Hands-off asks once.
  const fullAvailable = workspace.approval?.full_autonomy_available !== false;
  const fullConfirmed = workspace.approval?.full_autonomy_confirmed === true;
  const currentModel = state.handshake?.models?.find(
    (model) => model.model_ref === controls.model_selection?.model_ref,
  );
  const modelName = currentModel
    ? splitModelLabel(currentModel.label).name
    : modelRefName(controls.model_selection?.model_ref) || 'Choose model';
  const context = describeContextUsage(contextUsage);
  const measured = !!contextUsage && contextUsage.state !== 'unknown';
  const apps = composer?.apps ?? [];
  const switchable = apps.filter((app) => app.switchable !== false);
  const appsOn = switchable.filter((app) => app.on && app.available).length;
  const conversation =
    state.conversation?.id === id ? state.conversation : null;
  const groups = targets
    ? targetGroups(targets.resources, targets.selected)
    : [];
  const targetNames = groups
    .map((group) => group.currentName)
    .filter((name) => name !== 'None')
    .join(' · ');
  /** One app on or off for this chat only; the agent profile still decides what it may use. */
  function switchApp(itemId: string, on: boolean) {
    return change(
      'conversation.apps',
      () => ({ item_id: itemId, on }),
      blocked,
      {},
    );
  }
  function save(patch: Partial<ConversationControlsPayload>) {
    return change(
      'conversation.controls',
      (current) => ({
        model_selection: current.model_selection,
        runtime_mode: current.runtime_mode,
        profile_id: current.profile_id,
        approval_mode: current.approval_mode,
        ...patch,
      }),
      // The approval level can change while Row-Bot works.
      offline ? OFFLINE : 'approval_mode' in patch ? '' : waits,
      { approval_mode: patch.approval_mode, agent: 'profile_id' in patch },
    );
  }
  /** Saves a change to the chat after any still on its way, on what the chat is then. Every one is answered: it
   * shows, or a line says why it didn't happen. A message sent meanwhile waits for it (U131). */
  function change(
    type: 'conversation.apps' | 'conversation.controls',
    payload: (current: ConversationControls) => object,
    refusal: string,
    chosen: { approval_mode?: string; agent?: boolean },
  ): Promise<void> {
    const chat = id!;
    const level = chosen.approval_mode as ApprovalLevel | undefined;
    const title = state.conversation?.title;
    // The chat may be left meanwhile, or its page opened anew after a lost connection: it is said all the same.
    const tell = (text: string) => {
      if (
        mounted.current &&
        controller.getSnapshot().selectedConversationId === chat
      ) {
        onError(text);
        setProblem(text);
      } else if (text) onNotice(title ? `“${title}”: ${text}` : text);
    };
    if (refusal) {
      setProblem(refusal);
      (refusal === OFFLINE ? onError : onNotice)(refusal);
      return Promise.resolve();
    }
    // What an earlier one said is over now, not once this one is saved: by then a message may say why it stayed.
    tell('');
    const shown = workspace!;
    const send = async () => {
      const open = controller.getSnapshot().workspace;
      let current =
        open?.conversation_id === chat
          ? open
          : ((await controller.controlsNow?.(chat)) ?? shown);
      for (let left = 2; ; left -= 1)
        try {
          return await controller.intent(
            chat,
            type,
            payload(current.controls!),
            current.revision,
          );
        } catch (cause) {
          // The chat changed since it was read (its name, another device): this choice still stands.
          if (!left || clientError(cause).code !== 'revision_conflict')
            throw cause;
          const now = await controller.controlsNow?.(chat);
          if (!now) throw cause;
          current = now;
        }
    };
    const saved = Promise.all([
      saves.current,
      controller.controlsSaved?.(chat),
    ]).then(async () => {
      setSaving(true);
      try {
        return await send();
      } catch (cause) {
        // What holds is what Row-Bot has, not what was asked: read again, the button shows it.
        const now = await controller.controlsNow?.(chat);
        const holds = now?.controls?.approval_mode;
        // Only its answer was lost, or the chat is on it anyway.
        if (level && holds === level) return { revision: now!.revision };
        const text = notSaved(cause, level, holds && approvalLevel(holds));
        tell(text);
        // A message that waited for the level says the same.
        throw level ? new LevelNotSavedError(text) : cause;
      } finally {
        setSaving(false);
      }
    });
    controller.changing?.(chat, type, saved, chosen);
    const run = saved.then(
      () => undefined,
      () => undefined,
    );
    saves.current = run;
    return run;
  }
  /** Star or unstar a model from the picker. It never changes the chat's model. */
  async function changeVisibility(item: ModelChoice, action: VisibilityAction) {
    try {
      await controller.updateModelVisibility({
        action,
        model_ref: item.model_ref,
      });
    } catch (cause) {
      // The composer's own error line, like a model change that didn't save.
      const name = splitModelLabel(item.label).name;
      onError(
        `Couldn't save the change to ${name}. ${clientError(cause).message}`,
      );
    }
  }
  /** Turns a level on; Hands-off asks once on this install, after which it never asks again. */
  function chooseLevel(level: ApprovalLevel, opener?: HTMLElement | null) {
    // The level shown is saved too: another device may have changed it a moment ago.
    const set = (patch: Partial<ConversationControlsPayload>) => {
      const pick = (levelPicks.current += 1);
      setChangingTo(level);
      void save(patch).finally(() => {
        if (levelPicks.current === pick) setChangingTo(null);
      });
    };
    if (level !== 'full' || fullConfirmed || mode === 'full') {
      set({ approval_mode: level });
      return;
    }
    confirmFullAutonomy(
      () => set({ approval_mode: 'full', confirm_full_autonomy: true }),
      opener ?? shieldRef.current ?? plusRef.current,
    );
  }
  // A narrow composer's + menu leaves no room beside it: its submenus open over it
  // instead of running off the screen.
  const submenuOffset = singleLine ? -SUBMENU_OVERLAP : 4;
  const levelWords = approvalDescriptions(
    (workspace.resources ?? []).some(
      (resource) => resource.binding.kind === 'workspace',
    ),
  );
  const levelActions = APPROVAL_LEVELS.map((value) => {
    const agents = workspace.approval?.agent_level;
    const limit = pastAgentsLevel(value, agents)
      ? agentLevelNote(agents)
      : value === 'full' && !fullAvailable
        ? SHARED_CONVERSATION_NOTE
        : '';
    const Icon = APPROVAL_ICONS[value];
    return {
      label: APPROVAL_LABELS[value],
      description: limit || levelWords[value],
      icon: <Icon size={16} />,
      selected: mode === value,
      disabled: !!limit,
      // The dialog opens once the menu has let go of focus.
      onSelect: () => {
        if (value === 'full' && !fullConfirmed && mode !== 'full') return;
        chooseLevel(value);
      },
      afterClose:
        value === 'full' && !fullConfirmed && mode !== 'full'
          ? () => chooseLevel('full', shieldRef.current)
          : undefined,
    };
  });
  const chooseThinking = (selection: ReasoningSelectionValue) =>
    reasoning &&
    save({
      reasoning: {
        model_ref: reasoning.model_ref,
        capability_revision: reasoning.capability_revision,
        selection,
      },
    });
  const thinkingLabel = currentThinkingLabel(reasoning);
  const trigger = (
    <Dropdown.Trigger asChild>
      <Button
        ref={plusRef}
        iconOnly
        variant="ghost"
        className="composer-plus"
        aria-label="Add files and more"
        disabled={state.status !== 'ready'}
        {...plusMenu.triggerProps}
      >
        <Plus size={18} aria-hidden />
      </Button>
    </Dropdown.Trigger>
  );
  // The choices behind each submenu: in a submenu on a computer, one level
  // down in the same sheet on a phone. A submenu there would open over the
  // sheet it came from, and on a narrow window with a mouse the item it
  // covers takes the focus back and closes it.
  // On a phone the sheet goes back to Chat settings, which shows the new value; a submenu closes, and the
  // composer shows it.
  const chosen = (event: Event) => {
    if (!phone) return;
    event.preventDefault();
    goTo('settings');
  };
  const approvalsChoices = (
    <>
      {workingNote && (
        <Dropdown.Label className="menu-note">{workingNote}</Dropdown.Label>
      )}
      <Dropdown.RadioGroup
        value={mode}
        onValueChange={(value) => {
          const level = value as ApprovalLevel;
          // The dialog waits until the menu has closed.
          if (level === 'full' && !fullConfirmed)
            confirmFullAfterMenu.current = true;
          else chooseLevel(level);
        }}
      >
        {levelActions.map((action, index) => (
          <Dropdown.RadioItem
            key={APPROVAL_LEVELS[index]}
            value={APPROVAL_LEVELS[index]}
            disabled={action.disabled}
            className="menu-item menu-item-rich"
            onSelect={(event) => {
              // Hands-off asks in a dialog of its own once the sheet has closed.
              if (APPROVAL_LEVELS[index] !== 'full' || fullConfirmed)
                chosen(event);
            }}
          >
            <span className="menu-item-icon" aria-hidden>
              {action.icon}
            </span>
            <span className="menu-item-label">
              {action.label}
              <small>{action.description}</small>
            </span>
            <Dropdown.ItemIndicator>
              <Check size={16} aria-hidden />
            </Dropdown.ItemIndicator>
          </Dropdown.RadioItem>
        ))}
      </Dropdown.RadioGroup>
    </>
  );
  const appsChoices = (
    <>
      {switchable.map((app) => (
        <Dropdown.CheckboxItem
          key={app.item_id}
          className="menu-item"
          checked={app.on && app.available}
          disabled={!app.available}
          onSelect={(event) => event.preventDefault()}
          onCheckedChange={(checked) =>
            void switchApp(app.item_id, checked === true)
          }
        >
          <AppIcon icon={app.icon} size={18} />
          <span className="menu-item-label">
            {app.name}
            {!app.available && <small>{app.reason}</small>}
          </span>
          <Dropdown.ItemIndicator>
            <Check size={16} aria-hidden />
          </Dropdown.ItemIndicator>
        </Dropdown.CheckboxItem>
      ))}
      {apps
        .filter((app) => app.switchable === false)
        .map((app) => (
          // Part of Row-Bot without chat tools: listed as in Your apps, with why it has no switch.
          <Dropdown.Item key={app.item_id} className="menu-item" disabled>
            <AppIcon icon={app.icon} size={18} />
            <span className="menu-item-label">
              {app.name}
              <small>{app.reason}</small>
            </span>
          </Dropdown.Item>
        ))}
      {apps.length > 0 && <Dropdown.Separator className="menu-separator" />}
      <Dropdown.Item
        className="menu-item"
        onSelect={() => navigate('/settings/apps')}
      >
        <Search size={16} aria-hidden />
        <span className="menu-item-label">Find more apps</span>
      </Dropdown.Item>
    </>
  );
  const agentChoices = (
    <Dropdown.RadioGroup
      value={currentProfile}
      onValueChange={(value) => void save({ profile_id: value })}
    >
      {profiles.map((item) => (
        <Dropdown.RadioItem
          key={item.id}
          value={item.id}
          className="menu-item"
          onSelect={chosen}
        >
          <span className="menu-item-label">
            {item.label}
            {item.description && (
              // One muted line, cut short within the menu's width.
              <small
                title={item.description}
                style={{
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  whiteSpace: 'nowrap',
                }}
              >
                {item.description}
              </small>
            )}
          </span>
          <Dropdown.ItemIndicator>
            <Check size={16} aria-hidden />
          </Dropdown.ItemIndicator>
        </Dropdown.RadioItem>
      ))}
    </Dropdown.RadioGroup>
  );
  const modeChoices = (
    <Dropdown.RadioGroup
      value={controls.runtime_mode ?? 'agent'}
      onValueChange={(value) =>
        void save({
          runtime_mode: value as 'agent' | 'chat_only',
        })
      }
    >
      {(
        [
          ['agent', 'Agent', 'Uses tools and agents'],
          ['chat_only', 'Chat only', 'Answers without tools'],
        ] as const
      ).map(([value, label, description]) => (
        <Dropdown.RadioItem
          key={value}
          value={value}
          className="menu-item"
          onSelect={chosen}
        >
          <span className="menu-item-label">
            {label}
            <small>{description}</small>
          </span>
          <Dropdown.ItemIndicator>
            <Check size={16} aria-hidden />
          </Dropdown.ItemIndicator>
        </Dropdown.RadioItem>
      ))}
    </Dropdown.RadioGroup>
  );
  // Which design or folder the chat writes to: the composer's target chips
  // on a computer.
  const targetChoices = targets && (
    <>
      {groups.map((group) => (
        <Dropdown.Group key={group.kind} aria-label={`${group.label} target`}>
          <Dropdown.Label className="composer-sheet-group-label">
            {group.label}
          </Dropdown.Label>
          <Dropdown.RadioGroup
            value={
              group.choices.find((choice) => choice.selected)?.bindingId ??
              NO_TARGET
            }
            onValueChange={(value) =>
              targets.onChange(group.kind, value === NO_TARGET ? null : value)
            }
          >
            {group.choices.map((choice) => (
              <Dropdown.RadioItem
                key={choice.bindingId ?? NO_TARGET}
                value={choice.bindingId ?? NO_TARGET}
                disabled={choice.disabled}
                className="menu-item"
              >
                <span className="menu-item-label">{choice.label}</span>
                <Dropdown.ItemIndicator>
                  <Check size={16} aria-hidden />
                </Dropdown.ItemIndicator>
              </Dropdown.RadioItem>
            ))}
          </Dropdown.RadioGroup>
        </Dropdown.Group>
      ))}
      {onAddResource && (
        <>
          <Dropdown.Separator className="menu-separator" />
          <Dropdown.Item
            className="menu-item"
            onSelect={() => onAddResource(plusRef.current)}
          >
            <FolderPlus size={16} aria-hidden />
            <span className="menu-item-label">Add a folder or design…</span>
          </Dropdown.Item>
        </>
      )}
    </>
  );
  const submenu = (
    children: ReactNode,
    label?: string,
    className = 'menu surface-effect',
  ) => (
    <Dropdown.Portal>
      <Dropdown.SubContent
        className={className}
        sideOffset={submenuOffset}
        collisionPadding={12}
        aria-label={label}
      >
        {children}
      </Dropdown.SubContent>
    </Dropdown.Portal>
  );
  const skillsItem = (
    row: (why?: string) => ReactNode,
    className = 'menu-item',
  ) =>
    composer &&
    (blocked ? (
      <WaitingRow className={className} waits={blocked}>
        {row}
      </WaitingRow>
    ) : (
      <Dropdown.Item
        className={className}
        onSelect={() => {
          openSkillsAfterMenu.current = true;
        }}
      >
        {row()}
      </Dropdown.Item>
    ));
  /** A desktop row with a submenu, or why its choices have to wait. */
  const submenuRow = (
    row: (why?: string) => ReactNode,
    choices: ReactNode,
    waitsFor: string,
  ) =>
    waitsFor ? (
      <WaitingRow className="menu-item" waits={waitsFor}>
        {row}
      </WaitingRow>
    ) : (
      <Dropdown.Sub>
        <Dropdown.SubTrigger className="menu-item">{row()}</Dropdown.SubTrigger>
        {choices}
      </Dropdown.Sub>
    );
  /** A desktop row: icon, name (and why it waits), value. */
  const menuRow =
    (icon: ReactNode, name: string, value: string, more = true) =>
    (why?: string) => (
      <>
        {icon}
        <span className="menu-item-label">
          {name}
          {why && <small>{why}</small>}
        </span>
        <span className="menu-item-meta">{value}</span>
        {more && <ChevronRight size={14} aria-hidden />}
      </>
    );
  const modelRow = menuRow(
    <Cpu size={16} aria-hidden />,
    'Model',
    modelName,
    false,
  );
  const chevron = <ChevronRight size={16} aria-hidden />;
  const phoneRow = 'menu-item composer-sheet-row';
  /** A phone row that opens the next level of the sheet. */
  const levelRow = (
    to: SheetLevel,
    label: (why?: string) => ReactNode,
    waitsFor = '',
  ) =>
    waitsFor ? (
      <WaitingRow key={to} className={phoneRow} waits={waitsFor}>
        {(why) => (
          <>
            {label(why)}
            {chevron}
          </>
        )}
      </WaitingRow>
    ) : (
      <Dropdown.Item
        key={to}
        className={phoneRow}
        onSelect={(event) => {
          event.preventDefault();
          goTo(to);
        }}
      >
        {label()}
        {chevron}
      </Dropdown.Item>
    );
  // The phone's + level (D9 A): tiles to attach, then what the chat can use.
  const phonePlus = (
    <>
      {onAttach && (
        <>
          <Dropdown.Group className="composer-attach-tiles" aria-label="Attach">
            {ATTACH_TILES.map(([label, Icon, picker]) => (
              <Dropdown.Item
                key={label}
                className="composer-attach-tile"
                disabled={attachDisabled}
                onSelect={() => onAttach(picker)}
                aria-describedby={attachHintId}
              >
                <Icon size={22} aria-hidden />
                <span>{label}</span>
              </Dropdown.Item>
            ))}
          </Dropdown.Group>
          {/* The limit is said before anything is refused (U18). */}
          <Dropdown.Label className="composer-attach-limit" id={attachHintId}>
            Up to {ATTACHMENT_LIMITS.fileMegabytes} MB each
          </Dropdown.Label>
        </>
      )}
      {onAddDocument && (
        <Dropdown.Item
          className={phoneRow}
          onSelect={() => onAddDocument(plusRef.current)}
        >
          <RowLabel
            icon={<LibraryBig size={18} />}
            title="Ask about a document"
            detail="From Knowledge"
          />
          {chevron}
        </Dropdown.Item>
      )}
      {composer &&
        levelRow(
          'apps',
          (why) => (
            <RowLabel
              icon={<Blocks size={18} />}
              title="Use an app"
              detail={
                why ??
                (apps.length
                  ? `${appsOn} on in this chat`
                  : 'Connect GitHub, Gmail and more')
              }
            />
          ),
          blocked,
        )}
      {skillsItem(
        (why) => (
          <>
            <RowLabel
              icon={<Sparkles size={18} />}
              title="Skills"
              detail={
                why ?? `${composer?.active_skills.length ?? 0} on in this chat`
              }
            />
            {chevron}
          </>
        ),
        phoneRow,
      )}
      {levelRow('settings', () => (
        <RowLabel
          icon={<Settings2 size={18} />}
          title="Chat settings"
          detail={`Approvals: ${approval} · Agent: ${profile} · Mode: ${runtimeMode}`}
        />
      ))}
    </>
  );
  // Chat settings, one level down: the same controls the + menu had.
  const phoneSettings = (
    <>
      {problem && (
        // The composer's own error line is behind the sheet.
        <Dropdown.Label className="menu-note" role="alert">
          {problem}
        </Dropdown.Label>
      )}
      {levelRow(
        'approvals',
        (why) => (
          <>
            <RowLabel
              icon={<Shield size={18} data-mode={mode} />}
              title="Approvals"
              detail={why ?? levelWords[mode]}
            />
            <span className="menu-item-meta">
              {changingTo ? `${APPROVAL_LABELS[changingTo]}…` : approval}
            </span>
          </>
        ),
        levelWaits,
      )}
      {levelRow(
        'agent',
        (why) => (
          <>
            <RowLabel icon={<Bot size={18} />} title="Agent" detail={why} />
            <span className="menu-item-meta">{profile}</span>
          </>
        ),
        blocked,
      )}
      {levelRow(
        'mode',
        (why) => (
          <>
            <RowLabel
              icon={<SlidersHorizontal size={18} />}
              title="Mode"
              detail={why}
            />
            <span className="menu-item-meta">{runtimeMode}</span>
          </>
        ),
        blocked,
      )}
      {groups.length
        ? levelRow('target', () => (
            <RowLabel
              icon={<FolderOpen size={18} />}
              title="Work in a folder or design"
              detail={targetNames || 'Not writing to one'}
            />
          ))
        : onAddResource && (
            <Dropdown.Item
              className={phoneRow}
              onSelect={() => onAddResource(plusRef.current)}
            >
              <RowLabel
                icon={<FolderOpen size={18} />}
                title="Work in a folder or design"
              />
              {chevron}
            </Dropdown.Item>
          )}
      {conversation && (
        <IncognitoItem
          conversation={conversation}
          disabled={state.status !== 'ready'}
        />
      )}
    </>
  );
  const phoneSheet = {
    plus: phonePlus,
    settings: phoneSettings,
    apps: appsChoices,
    approvals: approvalsChoices,
    agent: agentChoices,
    mode: modeChoices,
    target: targetChoices,
  }[level];
  // Below +, a heading with ‹ back up one level and where the sheet is.
  const phoneHeading = level !== 'plus' && (
    <div className="composer-sheet-heading">
      {/* No tooltip: one opened by the keyboard's focus landing here
          would take the first Escape, which goes back. */}
      <Dropdown.Item
        className="menu-item composer-sheet-back"
        aria-label="Back"
        onSelect={(event) => {
          event.preventDefault();
          goTo(parentLevel(level));
        }}
      >
        <ChevronLeft size={20} aria-hidden />
      </Dropdown.Item>
      <Dropdown.Label className="composer-sheet-title" id={levelTitleId}>
        {SHEET_TITLES[level]}
      </Dropdown.Label>
    </div>
  );
  return (
    <div
      className="composer-control-cluster"
      role="group"
      aria-label="Conversation controls"
      aria-busy={saving}
    >
      <Dropdown.Root
        open={plusMenu.open}
        onOpenChange={(open) => {
          // The sheet opens on + again next time.
          if (!open) goTo('plus');
          setProblem('');
          plusMenu.onOpenChange(open);
        }}
      >
        {composer ? (
          <ComposerSkills
            composer={composer}
            disabled={Boolean(blocked) || saving}
            action={onSkillAction}
            open={skillsOpen}
            onOpenChange={onSkillsOpenChange}
            onFindMore={() => navigate('/settings/skills')}
          >
            <Hint label="Add files and more">
              <SkillsAnchor asChild>{trigger}</SkillsAnchor>
            </Hint>
          </ComposerSkills>
        ) : (
          <Hint label="Add files and more">{trigger}</Hint>
        )}
        <Dropdown.Portal>
          <Dropdown.Content
            ref={sheetRef}
            className={`menu surface-effect composer-plus-menu${phone ? ' composer-plus-sheet' : ''}`}
            data-level={phone ? level : undefined}
            // Named by its trigger; below +, by the level's title.
            {...(phone &&
              level !== 'plus' && { 'aria-labelledby': levelTitleId })}
            side="top"
            align="start"
            sideOffset={8}
            collisionPadding={12}
            // Below +, Escape, a swipe down or ← goes up one level, as out
            // of a submenu.
            onEscapeKeyDown={(event) => {
              if (!phone || levelNow.current === 'plus') return;
              event.preventDefault();
              goTo(parentLevel(levelNow.current));
            }}
            onKeyDown={(event) => {
              if (
                phone &&
                levelNow.current !== 'plus' &&
                event.key === 'ArrowLeft'
              ) {
                event.preventDefault();
                goTo(parentLevel(levelNow.current));
              }
            }}
            onCloseAutoFocus={(event) => {
              if (confirmFullAfterMenu.current) {
                confirmFullAfterMenu.current = false;
                event.preventDefault();
                chooseLevel('full', plusRef.current);
                return;
              }
              if (openPickerAfterMenu.current) {
                openPickerAfterMenu.current = false;
                event.preventDefault();
                setPickerOpen(true);
                return;
              }
              if (openContextAfterMenu.current) {
                openContextAfterMenu.current = false;
                event.preventDefault();
                setContextOpen(true);
                return;
              }
              if (!openSkillsAfterMenu.current) return;
              openSkillsAfterMenu.current = false;
              event.preventDefault();
              onSkillsOpenChange(true);
            }}
          >
            {phone ? (
              <>
                {phoneHeading}
                {phoneSheet}
              </>
            ) : (
              <>
                {singleLine && (
                  <>
                    {measured ? (
                      // Opens what fills the context once the menu has closed.
                      <Dropdown.Item
                        className="menu-item composer-plus-context"
                        onSelect={() => {
                          openContextAfterMenu.current = true;
                        }}
                      >
                        <Ring
                          percent={context.percent}
                          threshold={context.threshold}
                        />
                        <span className="menu-item-label">{context.text}</span>
                        <ChevronRight size={14} aria-hidden />
                      </Dropdown.Item>
                    ) : (
                      <Dropdown.Label className="composer-plus-context">
                        <Ring
                          percent={context.percent}
                          threshold={context.threshold}
                        />
                        <span>{context.text}</span>
                      </Dropdown.Label>
                    )}
                    {blocked ? (
                      <WaitingRow className="menu-item" waits={blocked}>
                        {modelRow}
                      </WaitingRow>
                    ) : (
                      <Dropdown.Item
                        className="menu-item"
                        onSelect={() => {
                          openPickerAfterMenu.current = true;
                        }}
                      >
                        {modelRow()}
                      </Dropdown.Item>
                    )}
                    {submenuRow(
                      menuRow(
                        <Shield size={16} aria-hidden data-mode={mode} />,
                        'Approvals',
                        approval,
                      ),
                      submenu(approvalsChoices),
                      levelWaits,
                    )}
                    <Dropdown.Separator className="menu-separator" />
                  </>
                )}
                {onAttach && (
                  <Dropdown.Item
                    className="menu-item"
                    disabled={attachDisabled}
                    onSelect={() => onAttach()}
                    aria-label="Attach file"
                    aria-describedby={attachHintId}
                  >
                    <Paperclip size={16} aria-hidden />
                    <span className="menu-item-label">Attach file</span>
                    {/* The limit is said before anything is refused (U18). */}
                    <span className="menu-item-meta" id={attachHintId}>
                      Up to {ATTACHMENT_LIMITS.fileMegabytes} MB each
                    </span>
                  </Dropdown.Item>
                )}
                {onAddResource && (
                  <Dropdown.Item
                    className="menu-item"
                    onSelect={() => onAddResource(plusRef.current)}
                  >
                    <FolderPlus size={16} aria-hidden />
                    <span className="menu-item-label">Add resource…</span>
                  </Dropdown.Item>
                )}
                {skillsItem(
                  menuRow(
                    <Sparkles size={16} aria-hidden />,
                    'Skills…',
                    composer?.active_skills.length
                      ? `${composer.active_skills.length} on`
                      : 'None on',
                    false,
                  ),
                )}
                {composer &&
                  submenuRow(
                    menuRow(
                      <Blocks size={16} aria-hidden />,
                      'Apps',
                      apps.length ? `${appsOn} on` : 'None yet',
                    ),
                    submenu(
                      appsChoices,
                      'Apps in this chat',
                      'menu surface-effect composer-apps-menu',
                    ),
                    blocked,
                  )}
                <Dropdown.Separator className="menu-separator" />
                {submenuRow(
                  menuRow(<Bot size={16} aria-hidden />, 'Agent', profile),
                  submenu(agentChoices),
                  blocked,
                )}
                {submenuRow(
                  menuRow(
                    <SlidersHorizontal size={16} aria-hidden />,
                    'Mode',
                    runtimeMode,
                  ),
                  submenu(modeChoices),
                  blocked,
                )}
              </>
            )}
          </Dropdown.Content>
        </Dropdown.Portal>
      </Dropdown.Root>
      {singleLine && !phone && (
        <ContextDetailsPopover
          usage={contextUsage}
          open={contextOpen}
          onOpenChange={setContextOpen}
          anchor={plusRef}
        />
      )}
      <ModelPicker
        key={id}
        models={state.handshake?.models ?? []}
        current={controls.model_selection?.model_ref}
        status={workspace.model_status}
        runtimeMode={controls.runtime_mode}
        disabled={offline}
        waits={waits}
        onWait={() => onNotice(waits)}
        open={pickerOpen}
        onOpenChange={(next) => {
          // The list can change after start-up (a provider connected, a new
          // default); re-read it at most every 30 s when the picker opens.
          if (next) {
            refreshChoicesSoon(controller);
            findInstalledSoon(controller);
          }
          setPickerOpen(next);
        }}
        onChoose={(item) => {
          rememberRecentModel(item.model_ref);
          if (item.model_ref === controls.model_selection?.model_ref) return;
          void save({
            model_selection: {
              provider_id: item.provider_id,
              model_ref: item.model_ref,
            },
          });
        }}
        onChatOnly={() => void save({ runtime_mode: 'chat_only' })}
        reasoning={reasoning?.available ? reasoning : null}
        thinkingLabel={thinkingLabel}
        onThinking={(selection) => void chooseThinking(selection)}
        onConnect={providerSheet}
        onReconnect={() => providerSheet(controls.model_selection?.provider_id)}
        onManage={() => navigate('/settings/models')}
        onModelSettings={(modelRef) => navigate(modelSettingsPath(modelRef))}
        onSetup={() => {
          openedSetupFrom(state.selectedConversationId);
          navigate('/setup');
        }}
        onVisibility={(item, action) => void changeVisibility(item, action)}
        search={searchModels}
        anchor={singleLine ? anchor : undefined}
        returnFocusTo={singleLine ? () => plusRef.current : undefined}
      />
      {!phone && !(singleLine && shownMode === 'full') && (
        <Menu
          // The level in its name under every level: "Approvals: Ask" (U7).
          label={`Approvals: ${shownApproval}`}
          hint={
            shownMode === 'full'
              ? 'Hands-off is on: almost nothing asks before it runs'
              : `Approvals: ${shownApproval}`
          }
          variant="ghost"
          iconOnly={shownMode !== 'full'}
          triggerRef={shieldRef}
          className={`composer-shield${shownMode === 'full' ? ' composer-shield-full' : ''}`}
          disabled={offline}
          note={workingNote}
          actions={levelActions}
        >
          <ShownShield size={17} aria-hidden data-mode={shownMode} />
          {shownMode === 'full' && <span>{shownApproval}</span>}
        </Menu>
      )}
      {(singleLine || phone) && shownMode === 'full' && (
        // Unmistakable while on, even when the control sits in the + menu,
        // and a tap on it opens the levels: it looks like a control.
        <button
          type="button"
          className="composer-full-autonomy"
          aria-label="Approvals: Hands-off"
          disabled={offline}
          onClick={() => {
            if (phone) goTo('approvals');
            plusMenu.onOpenChange(true);
          }}
        >
          <ShownShield size={14} aria-hidden data-mode={shownMode} />
          Hands-off
        </button>
      )}
      {saving && (
        <small className="visually-hidden" role="status">
          Saving conversation controls…
        </small>
      )}
    </div>
  );
}
