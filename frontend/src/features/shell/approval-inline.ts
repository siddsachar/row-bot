import type { ApprovalView } from '../../api/types';
import { approvalAction, approvalQuestion } from './tool-activity';

/** Past this a card shows the first lines of what it asks, and Details the rest. */
export const LONG_REASON = 700;

/** The action in the card's own words: "Commit changes?", "Turn on Web Search?". */
export function actionWords(view: ApprovalView): string {
  if (view.setup?.kind === 'tool') return `Turn on ${view.setup.label}?`;
  if (view.setting_change) return `Change ${view.setting_change.label}?`;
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
