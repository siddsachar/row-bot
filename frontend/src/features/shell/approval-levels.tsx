import {
  ShieldAlert,
  ShieldBan,
  ShieldCheck,
  ShieldQuestion,
  type LucideIcon,
} from 'lucide-react';
import { useOverlay } from '../../ui/overlays';

/**
 * The four approval levels (A0), in the words people see everywhere: Ask,
 * Auto (a reviewer approves what matches the request), Hands-off (nothing
 * asks; chosen on purpose, one dialog the first time) and Block. New chats
 * start at the last level the person chose, Auto until they choose. Never the
 * stored values.
 */
export type ApprovalLevel = 'approve' | 'auto' | 'full' | 'block';

/** The order every control offers them in. */
export const APPROVAL_LEVELS: readonly ApprovalLevel[] = [
  'approve',
  'auto',
  'full',
  'block',
];

export const APPROVAL_LABELS: Record<ApprovalLevel, string> = {
  approve: 'Ask',
  auto: 'Auto',
  full: 'Hands-off',
  block: 'Block',
};

/** One line under each level in the menus that choose it. */
const APPROVAL_DESCRIPTIONS: Record<ApprovalLevel, string> = {
  approve: 'Asks before anything that makes changes',
  auto: 'A reviewer approves what you asked for; the rest asks',
  full: 'Almost nothing asks; every action is recorded',
  block: 'Nothing that makes changes runs',
};

/**
 * The same line where a code folder is open: Row-Bot's own edits there run
 * without a card at every level but Block (`ordinary_edit_decision`).
 */
const CODE_FOLDER_DESCRIPTIONS: Record<ApprovalLevel, string> = {
  ...APPROVAL_DESCRIPTIONS,
  approve: 'Edits this code folder without asking; asks before other changes',
  auto: 'Edits this code folder; a reviewer approves the rest or asks you',
};

export const approvalDescriptions = (codeFolder: boolean) =>
  codeFolder ? CODE_FOLDER_DESCRIPTIONS : APPROVAL_DESCRIPTIONS;

/** What happens when an app needs approval: the chat's level decides, never the app's access alone. */
export const APP_APPROVALS =
  'When something needs approval, the chat’s Approvals level decides. Ask: you approve each one. Auto: a reviewer approves what you asked for; the rest asks you. Hands-off: it runs; only payments ask. Block: it doesn’t run.';

export const APPROVAL_ICONS: Record<ApprovalLevel, LucideIcon> = {
  approve: ShieldQuestion,
  auto: ShieldCheck,
  full: ShieldAlert,
  block: ShieldBan,
};

/** A stored or older value in today's words ("allow_all" was the old Auto). */
export function approvalLevel(value: string | null | undefined): ApprovalLevel {
  if (value === 'block' || value === 'auto' || value === 'full') return value;
  if (value === 'allow_all' || value === 'agent_run' || value === 'auto_edit')
    return 'auto';
  return 'approve';
}

/** A workflow's or run's level as a short tag ("Hands-off" carries the warning tone). */
export function approvalTag(value: string | null | undefined): string {
  const level = approvalLevel(value);
  return {
    approve: 'Asks before actions',
    auto: 'Auto approvals',
    full: 'Hands-off',
    block: 'Blocks actions',
  }[level];
}

const STRICTEST_FIRST: ApprovalLevel[] = ['block', 'approve', 'auto', 'full'];

/** Whether the chat's agent works on a stricter level than *level*, whatever the chat's own (`agent_level`). */
export function pastAgentsLevel(
  level: ApprovalLevel,
  agents: ApprovalLevel | null | undefined,
): agents is ApprovalLevel {
  return (
    !!agents && STRICTEST_FIRST.indexOf(level) > STRICTEST_FIRST.indexOf(agents)
  );
}

export const agentLevelNote = (agents: ApprovalLevel) =>
  `This chat’s agent works on ${APPROVAL_LABELS[agents]} at most.`;

export const SHARED_CONVERSATION_NOTE =
  'Other people share this conversation, so it runs on Auto at most.';

/** What Hands-off skips and what still holds: the one-time dialog's body. */
export function FullAutonomyNotice() {
  return (
    <div className="full-autonomy-notice stack">
      <p>What it skips:</p>
      <ul>
        <li>
          Every approval card: commands run, files change, messages and emails
          are sent, and credits on your accounts are used without asking you
        </li>
        <li>
          Actions an app&rsquo;s access says to ask about, even high-impact ones
        </li>
        <li>
          Screen and camera captures, and reading Row-Bot&rsquo;s own data when
          that setting is on
        </li>
        <li>Pauses in workflows and Keep going runs while you&rsquo;re away</li>
      </ul>
      <p>What stays in place:</p>
      <ul>
        <li>
          Payments: only you can approve them, apart from an allowance you set
          yourself
        </li>
        <li>
          Downloads you ask for, and turning memory back on: Row-Bot always asks
          you
        </li>
        <li>Your workspace folder itself is never deleted or moved</li>
        <li>
          A step an app&rsquo;s own service asks you to confirm, like deleting a
          Google Calendar event
        </li>
        <li>
          Blocked commands, settings you&rsquo;ve switched off and apps you
          turned off in a chat
        </li>
        <li>A record of every action in the conversation&rsquo;s activity</li>
        <li>Conversations shared with other people stay on Auto</li>
      </ul>
      <p>
        You won&rsquo;t see this again. Switch back to Ask or Auto any time.
      </p>
    </div>
  );
}

/** The overlay layer, or null where a part is rendered without one. */
function useOverlayIfAny() {
  try {
    return useOverlay();
  } catch {
    return null;
  }
}

/**
 * Asks the person to turn Hands-off on (the first time on this install):
 * a warning dialog with Cancel and Turn on. `onConfirm` runs on Turn on.
 */
export function useConfirmFullAutonomy() {
  const overlay = useOverlayIfAny();
  // Never turned on without the dialog: with no overlay layer, nothing happens.
  return (onConfirm: () => void, returnFocusTo?: HTMLElement | null) =>
    overlay?.open({
      kind: 'alert',
      key: 'full-autonomy',
      returnFocusTo,
      title: 'Turn on Hands-off?',
      description:
        'With Hands-off on, actions run without asking you, apart from the few below. Only choose it for work you trust Row-Bot to do unattended.',
      content: <FullAutonomyNotice />,
      confirmLabel: 'Turn on',
      onConfirm,
    });
}
