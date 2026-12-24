import type { ApprovalView, SettingChange } from '../../api/types';
import { approvalAction, approvalQuestion } from './tool-activity';

/** Past this a card shows the first lines of what it asks, and Details the rest. */
export const LONG_REASON = 700;

/**
 * A setting change's question: "Change Live voice?", or for an action, which
 * the server marks as one, the action itself: "Restart Telegram?".
 */
export function settingChangeTitle(change: SettingChange): string {
  return change.action ? `${change.after}?` : `Change ${change.label}?`;
}

/** The action in the card's own words: "Commit changes?", "Turn on Web Search?". */
export function actionWords(view: ApprovalView): string {
  if (view.setup?.kind === 'tool') return `Turn on ${view.setup.label}?`;
  if (view.setting_change) return settingChangeTitle(view.setting_change);
  const { sandbox } = view;
  // What a sandbox asks for, in the words of the sandbox's own card.
  if (sandbox?.action)
    return `${/sandbox$/i.test(sandbox.name) ? sandbox.name : `${sandbox.name} sandbox`} asks: ${approvalAction(sandbox.action)}`;
  return (
    view.question ||
    approvalQuestion(view.action_label ?? '', view.app ?? undefined)
  );
}

/**
 * The two buttons' words. A one-time download's card says what its button
 * does, "Download" (or "Install"), and "Not now"; every other card Approve and
 * Deny.
 */
export function answerWords(view: ApprovalView | null | undefined): {
  approve: string;
  reject: string;
} {
  return view?.approve_verb
    ? { approve: view.approve_verb, reject: 'Not now' }
    : { approve: 'Approve', reject: 'Deny' };
}

/** What a card says once answered: "Downloading…" or "Not downloaded." for a download. */
export function answeredWords(
  view: ApprovalView | null | undefined,
  decision: 'approve' | 'reject',
  approved = 'Approved.',
  denied = 'Denied.',
): string {
  if (!view?.approve_verb) return decision === 'approve' ? approved : denied;
  if (decision === 'reject')
    return view.approve_verb === 'Install'
      ? 'Not installed.'
      : 'Not downloaded.';
  return view.approve_verb === 'Install' ? 'Installing…' : 'Downloading…';
}

/**
 * Whether Deny and Approve may sit outside the card (phone Home, Buddy's
 * pill). Anything that needs more than yes or no (a question, a folder to
 * pick, a post or a long text to read, several actions, a sandbox's request) or
 * costs money opens its own card instead.
 */
export function answersInline(view: ApprovalView): boolean {
  return (
    !view.questions?.length &&
    !view.actions?.length &&
    !view.sandbox &&
    (view.reason ?? '').length <= LONG_REASON &&
    view.setup?.kind !== 'folder' &&
    view.setup?.kind !== 'clone' &&
    !view.x_post &&
    !view.price &&
    !view.payment
  );
}
