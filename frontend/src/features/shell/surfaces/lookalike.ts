import {
  asText,
  childList,
  evaluate,
  type Scope,
  type SurfaceComponent,
  type SurfaceSpec,
} from './a2ui';

// ── Words ────────────────────────────────────────────────────────────────────

// A button that would approve money, as a drawn button says it ("Where to buy" doesn't).
const APPROVING =
  /(?<!\b(?:where|how) to )\b(approve|pay|confirm|authori[sz]e|buy|purchase|place (?:the |my |your )?order)\b/i;
// These move money only when that is what they are about: "Send" also sends an email, "Yes" also books a table.
const MOVING = /\b(send|transfer|release)\b/i;
const AGREEING = /\b(yes|accept|allow)\b/i;
const ABOUT_MONEY = /\b(payments?|money|funds|cash)\b/i;
const FILLER =
  /\b(send|transfer|release|yes|accept|allow|now|it|ok|please|go|ahead)\b|[^\p{L}\p{N}]/giu;
const PAYING =
  /\b(approv\w*|authori[sz]\w*|pay|paying|payments?|transfer\w*|buy|purchase)\b/i;
const LETTER = /\b(subject|e-?mail|draft|dear|reply)\b/i;

const CODES =
  'usd|gbp|eur|aud|cad|nzd|jpy|inr|chf|cny|sgd|hkd|sek|nok|dkk|pln|zar|brl|mxn|krw|usdc|usdt|btc|eth';
const NAMES =
  '(?:(?:us|british|canadian|australian) )?(?:pounds?(?! of\\b)(?: sterling)?|sterling|quid|dollars?|euros?|yen|rupees?|francs?)';
/** An amount in one text: a currency's sign, code or name on either side of a number. */
const MONEY = new RegExp(
  [
    `(?:\\p{Sc}|\\b(?:${CODES}))\\)?\\s?[:=]?\\s?[-+]?\\p{Nd}`,
    `\\b${NAMES}\\)?\\s?[:=]\\s?\\p{Nd}`,
    `\\p{Nd}\\s?(?:[km]\\s?)?\\(?(?:\\p{Sc}|(?:${CODES}|${NAMES})\\b)`,
  ].join('|'),
  'iu',
);
const CURRENCY = new RegExp(`\\p{Sc}|\\b(?:${CODES}|${NAMES})\\b`, 'iu');
/** A number standing alone, or closing a short label ("Amount: 20"). Not a time or a day of a month. */
const NUMBER = /(?:^|[\s:=(])[-+]?\d[\d.,'’\s]*[km]?\)?$/i;
const NOT_AN_AMOUNT =
  /\d:\d|\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b/i;
const WEIGHT = /\b(weigh\w*|lbs?|kg|kilos?|squats?|deadlifts?|dumbbells?)\b/i;

const POUNDS = /\bpounds?\b/i;
const POUNDS_ALL = /\bpounds?\b/gi;

const short = (text: string) => text.trim().split(/\s+/).length <= 4;
const isNumber = (text: string) =>
  short(text) && NUMBER.test(text.trim()) && !NOT_AN_AMOUNT.test(text);
const isCurrency = (text: string) => short(text) && CURRENCY.test(text);

// ── What is drawn ────────────────────────────────────────────────────────────

/** A component as drawn: its own words and numbers, and what it holds. */
type Drawn = { own: string[]; kids: Drawn[] };

// Properties that show nothing: layout, references and addresses.
const SILENT = new Set(
  (
    'id component child children tabs trigger content action variant align justify weight name url posterUrl ' +
    'fit direction kind axis language displayStyle tone filterable enableDate enableTime stacked steps'
  ).split(' '),
);
const MOST_DRAWN = 2000;
const MOST_DEEP = 24;

const plain = (text: string) => text.replace(/[*_`#]+/g, '').trim();

function reader(spec: SurfaceSpec) {
  const byId = new Map(
    spec.components.map((component) => [component.id, component]),
  );
  const { dataModel: model } = spec;
  const pressed: { says: string; carries: unknown }[] = [];
  let count = 0;

  /** Every word and number a value shows, each on its own; a key that names a currency counts as its label. */
  function texts(value: unknown, scope: Scope, into: string[], depth = 0) {
    if (depth > MOST_DEEP || into.length > MOST_DRAWN) return;
    const read = evaluate(value, model, scope);
    if (Array.isArray(read))
      read.forEach((item) => texts(item, scope, into, depth + 1));
    else if (read && typeof read === 'object')
      for (const [key, item] of Object.entries(read)) {
        if (keyCurrency(key)) into.push(keyCurrency(key));
        texts(item, scope, into, depth + 1);
      }
    else if (typeof read !== 'boolean') {
      const text = plain(
        typeof read === 'number' ? String(read) : asText(read),
      );
      if (text) into.push(text);
    }
  }

  function draw(id: unknown, scope: Scope, depth: number): Drawn[] {
    const node = typeof id === 'string' ? byId.get(id) : undefined;
    if (!node || depth > MOST_DEEP || ++count > MOST_DRAWN) return [];
    const own: string[] = [];
    for (const [key, value] of Object.entries(node))
      if (!SILENT.has(key) && !key.startsWith('@')) texts(value, scope, own);
    const kids = held(node, scope, depth + 1);
    const drawn = { own, kids };
    if (node.component === 'Button') {
      const event = (node.action as { event?: { context?: unknown } })?.event;
      const carries = Object.fromEntries(
        Object.entries((event?.context as object) ?? {}).map(([key, value]) => [
          key,
          evaluate(value, model, scope),
        ]),
      );
      pressed.push({ says: said(drawn).join(' '), carries });
    }
    return [drawn];
  }

  function held(node: SurfaceComponent, scope: Scope, depth: number): Drawn[] {
    const kids = [node.trigger, node.child, node.content].flatMap((id) =>
      draw(id, scope, depth),
    );
    if (Array.isArray(node.tabs))
      for (const tab of node.tabs as { title?: unknown; child?: unknown }[]) {
        const own: string[] = [];
        texts(tab?.title, scope, own);
        const inside = draw(tab?.child, scope, depth);
        kids.push({ own, kids: inside });
      }
    for (const item of childList(node.children, model, scope))
      kids.push(...draw(item.id, item.scope, depth));
    return kids;
  }

  return { root: draw('root', undefined, 0), pressed };
}

/** "amount_gbp" and "amountGBP" name a currency; "amount" doesn't. */
function keyCurrency(key: string): string {
  const words = key.replace(/([a-z])([A-Z])/g, '$1 $2').replace(/[_-]+/g, ' ');
  return isCurrency(words) ? words : '';
}

function said(drawn: Drawn): string[] {
  return [...drawn.own, ...drawn.kids.flatMap(said)];
}

// ── Is there an amount of money ──────────────────────────────────────────────

/** One component's words: an amount in one of them, or a number and its currency in two ("20" and "GBP"). */
const together = (texts: string[]) =>
  texts.some((text) => MONEY.test(text)) ||
  (texts.some(isNumber) && texts.some((text) => CURRENCY.test(text)));

/** Two things drawn side by side or one under the other, one with a number, the other with its currency. */
function neighbours(one: Drawn, other: Drawn): boolean {
  const [a, b] = [said(one), said(other)];
  if (a.length > 4 || b.length > 4) return false;
  return (
    (a.some(isNumber) && b.some(isCurrency)) ||
    (a.some(isCurrency) && b.some(isNumber))
  );
}

function drawsMoney(drawn: Drawn): boolean {
  return (
    together(drawn.own) ||
    drawn.kids.some(
      (kid, index) =>
        drawsMoney(kid) ||
        (index > 0 && neighbours(drawn.kids[index - 1], kid)),
    )
  );
}

/** The data behind it: an amount in one value, or a number and its currency in one object or the one inside it. */
function holdsMoney(value: unknown, above: string[] = [], depth = 0): boolean {
  if (depth > MOST_DEEP) return false;
  if (Array.isArray(value))
    return value.some((item) => holdsMoney(item, above, depth + 1));
  if (!value || typeof value !== 'object')
    return typeof value === 'string' && MONEY.test(plain(value));
  const own: string[] = [];
  const inside: unknown[] = [];
  for (const [key, item] of Object.entries(value)) {
    if (keyCurrency(key)) own.push(keyCurrency(key));
    if (item && typeof item === 'object') inside.push(item);
    else if (typeof item === 'string' || typeof item === 'number')
      own.push(plain(String(item)));
  }
  const near = [...above, ...own].filter(
    (text) => MONEY.test(text) || short(text),
  );
  return (
    own.some((text) => MONEY.test(text)) ||
    (own.length > 0 && near.some(isNumber) && near.some(isCurrency)) ||
    inside.some((item) => holdsMoney(item, own, depth + 1))
  );
}

/** Whether a button's words approve a payment, given everything drawn around it. */
function approves(says: string, around: string): boolean {
  if (APPROVING.test(says)) return true;
  const moves = MOVING.test(says);
  if (!moves && !AGREEING.test(says)) return false;
  if (ABOUT_MONEY.test(says) || MONEY.test(says)) return true;
  if (says.replace(FILLER, '')) return false; // "Send message", "Accept invite".
  if (!moves) return PAYING.test(around);
  // A drafted email that names a price is sent, not paid; "Send £20 to Sam" is.
  return !LETTER.test(around) || SENDS_MONEY.test(around);
}
const SENDS_MONEY = new RegExp(
  `\\b(?:send|transfer)\\s(?:${MONEY.source})`,
  'iu',
);

/**
 * Whether a drawn surface looks like an approval of a payment: a button that
 * approves or sends money, and an amount of money, in one text or with its
 * number and currency in two (U112). Its press never answers Row-Bot's own
 * approval card, but the person may take it for one, so it is marked (5.6,
 * PAY4's follow-up). A shopping list's "Pay" with no amount, an "Approve" with
 * none, or a dashboard of amounts with no such button, isn't.
 */
export function looksLikeApproval(spec: SurfaceSpec): boolean {
  const { root, pressed } = reader(spec);
  const around = [spec.title, ...root.flatMap(said)].join('\n');
  // "180 pounds" on a weight log is no money.
  if (POUNDS.test(around) && WEIGHT.test(around) && !/£|\bgbp\b/i.test(around))
    return looksLikeApproval(
      JSON.parse(JSON.stringify(spec).replace(POUNDS_ALL, 'lb')) as SurfaceSpec,
    );
  const approving = pressed.filter(({ says }) => approves(says, around));
  return (
    approving.length > 0 &&
    (MONEY.test(plain(spec.title)) ||
      drawsMoney({ own: [], kids: root }) ||
      holdsMoney(spec.dataModel) ||
      approving.some(({ carries }) => holdsMoney(carries)))
  );
}
