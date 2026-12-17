import type { ApprovalView } from '../../api/types';
import { approvalQuestion } from './tool-activity';

/** The action in the card's own words: "Commit changes?", "Turn on Web Search?". */
export function actionWords(view: ApprovalView): string {
  if (view.setup?.kind === 'tool') return `Turn on ${view.setup.label}?`;
  if (view.setting_change) return `Change ${view.setting_change.label}?`;
  return (
    view.question ||
    approvalQuestion(view.action_label ?? '', view.app ?? undefined)
  );
}

/**
 * Whether Deny and Approve may sit outside the card (phone Home, Buddy's
 * pill). Anything that needs more than yes or no (a question, a folder to
 * pick, a post to read in full) or costs money opens its own card instead.
 */
export function answersInline(view: ApprovalView): boolean {
  return (
    !view.questions?.length &&
    view.setup?.kind !== 'folder' &&
    view.setup?.kind !== 'clone' &&
    !view.x_post &&
    !view.price &&
    !view.payment
  );
}
