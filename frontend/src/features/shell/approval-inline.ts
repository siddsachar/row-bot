import type { ApprovalView, SettingChange } from '../../api/types';
import {
  approvalAction,
  approvalQuestion,
  keyArgument,
  plainApprovalReason,
} from './tool-activity';

/** Past this the approval's own card shows the first lines of what it asks, and Details the rest. */
export const LONG_REASON = 700;

/**
 * A setting change's question: "Change Live voice?", or for an action, which
 * the server marks as one, the action itself: "Restart Telegram?".
 */
export function settingChangeTitle(change: SettingChange): string {
  if (change.action) return `${change.after}?`;
  // "This chat's approval level" reads on inside the question.
  return `Change ${change.label.replace(/^This /, 'this ')}?`;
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

/** Whether the server wrote an app tool's arguments as labelled fields (one from before names its tool first). */
export function fieldsWritten(view: ApprovalView): boolean {
  return Boolean(view.app?.tool && !/^mcp_/.test(view.reason || ''));
}

/** Why the card asks, in plain words. */
export function reasonWords(view: ApprovalView): string {
  const reason = view.reason || view.summary || '';
  return fieldsWritten(view) || view.file_changes
    ? reason
    : plainApprovalReason(reason);
}

const flat = (words: string) => words.replace(/\s+/g, ' ').trim().toLowerCase();

/**
 * Whether a text names these words by themselves: not as a part of a longer
 * word, name or path ("test" in "latest", "notes.txt" in "notes.txt.bak").
 */
function names(text: string, words: string): boolean {
  const [within, wanted] = [flat(text), flat(words)];
  if (!wanted) return true; // No words: there is nothing left out.
  for (
    let at = within.indexOf(wanted);
    at >= 0;
    at = within.indexOf(wanted, at + 1)
  )
    if (
      /(^|[\s"'“”‘’`()[\]{},;:=])$/.test(within.slice(0, at)) &&
      /^([.?!…]*$|[.?!…]*[\s"'“”‘’`()[\]{},;:])/.test(
        within.slice(at + wanted.length),
      )
    )
      return true;
  return false;
}

/**
 * The server's signs that there is more than it sent: how long a text is in
 * all, a line that ends in dots, an app's arguments given by name only
 * (approval_projection.py, approval_messages.py). Dots of the person's own
 * only mean one tap more.
 */
const CUT_HERE =
  /[\d,]+ characters in all\)|(?:…|\.{3})["”')]?\.?\s*$|^Also sent: /m;

/** Whether the server had to cut what this approval says: it is never approved outside its card. */
export function approvalCut(view: ApprovalView): boolean {
  return [
    view.question,
    view.reason,
    view.setting_change?.before,
    view.setting_change?.after,
  ].some((words) => CUT_HERE.test(words ?? ''));
}

/**
 * All an approval says beside its question (`actionWords`), line by line, for
 * a place that offers Approve outside its own card. Approve belongs there only
 * while every word of it is on screen (`useWholeText`); otherwise the person
 * reads the card first. Nothing the card adds to its reason is left out: the
 * app, what a setting becomes, the folder a command runs in, the argument the
 * reason doesn't name, why the reviewer asked, and that it is risky.
 */
export function approvalSays(view: ApprovalView): string {
  const title = actionWords(view);
  const change = view.setting_change;
  const said = change
    ? change.action
      ? view.reason || ''
      : [change.before, change.after].filter(Boolean).join(' → ')
    : view.memory_text || reasonWords(view);
  const lines = said.trim() && flat(said) !== flat(title) ? [said.trim()] : [];
  const add = (words: string) => {
    if (words && ![title, ...lines].some((line) => names(line, words)))
      lines.push(words);
  };
  if (view.app?.name) add(view.app.name);
  if (!fieldsWritten(view) && !change && !view.memory_text)
    add(keyArgument(view.safe_argument_summary, Infinity));
  if (view.folder) lines.push(`Runs in ${view.folder}`);
  if (view.reviewer_reason)
    lines.push(`The reviewer asked you: ${view.reviewer_reason}`);
  if (view.risk_class === 'high') lines.push('High risk');
  if (view.risk_class === 'critical') lines.push('Critical risk');
  return lines.join('\n');
}

/**
 * Whether Deny and Approve may sit outside the card (phone Home, Buddy's
 * overlay and pill), while all it says is on screen there (`approvalSays`).
 * Anything that needs more than yes or no (a question, a folder to pick, a
 * post or a memory to read, several actions, a sandbox's request, one that
 * changed or that the server had to cut) or costs money opens its own card
 * instead.
 */
export function answersInline(view: ApprovalView): boolean {
  return yesOrNo(view) && !approvalCut(view);
}

/** Whether an approval is a plain yes or no: Deny may sit outside its card, also when its text is cut. */
export function yesOrNo(view: ApprovalView): boolean {
  return (
    !view.questions?.length &&
    !view.actions?.length &&
    !view.sandbox &&
    !view.sandbox_keep &&
    !view.memory_text &&
    !view.changed &&
    !view.app_only &&
    view.setup?.kind !== 'folder' &&
    view.setup?.kind !== 'clone' &&
    !view.x_post &&
    !view.price &&
    !view.payment
  );
}
