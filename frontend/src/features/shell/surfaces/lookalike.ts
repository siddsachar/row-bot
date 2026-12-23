import type { SurfaceComponent, SurfaceSpec } from './a2ui';

// A button that would approve money: its words, as a drawn button says them.
const APPROVING = /\b(approve|pay|confirm|authori[sz]e)\b/i;
// An amount of money: a currency sign or code beside a number.
const MONEY =
  /[£$€¥₹]\s?\d|\b(usd|gbp|eur|aud|cad|nzd|jpy|inr|chf)\s?\d|\d\s?(usd|gbp|eur|aud|cad|nzd|jpy|inr|chf)\b/i;

function words(value: unknown, into: string[]): void {
  if (typeof value === 'string') into.push(value);
  else if (Array.isArray(value)) value.forEach((item) => words(item, into));
  else if (value && typeof value === 'object')
    Object.values(value).forEach((item) => words(item, into));
}

function buttonWords(
  button: SurfaceComponent,
  byId: Map<string, SurfaceComponent>,
): string {
  // Its child, and what that holds (a Row with an icon and a Text).
  const said: string[] = [];
  const seen = new Set<string>();
  const visit = (id: unknown) => {
    if (typeof id !== 'string' || seen.has(id)) return;
    seen.add(id);
    const node = byId.get(id);
    if (!node) return;
    words(node.text, said);
    visit(node.child);
    if (Array.isArray(node.children)) node.children.forEach(visit);
  };
  visit(button.child);
  return said.join(' ');
}

/**
 * Whether a drawn surface looks like an approval of a payment: a button that
 * says approve, pay, confirm or authorise, and an amount of money on it. Its
 * press never answers Row-Bot's own approval card, but the person may take it
 * for one, so it is marked (5.6, PAY4's follow-up). A shopping list's "Pay"
 * with no amount, or an "Approve" with none, isn't.
 */
export function looksLikeApproval(spec: SurfaceSpec): boolean {
  const byId = new Map(
    spec.components.map((component) => [component.id, component]),
  );
  const approves = spec.components.some(
    (component) =>
      component.component === 'Button' &&
      APPROVING.test(buttonWords(component, byId)),
  );
  if (!approves) return false;
  const all: string[] = [];
  words(spec.components, all);
  words(spec.dataModel, all);
  words(spec.title, all);
  return all.some((text) => MONEY.test(text));
}
