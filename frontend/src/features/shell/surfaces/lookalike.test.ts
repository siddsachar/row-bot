import { describe, expect, it } from 'vitest';
import type { SurfaceComponent, SurfaceSpec } from './a2ui';
import { looksLikeApproval } from './lookalike';

function surface(
  button: string,
  text: string,
  dataModel: Record<string, unknown> = {},
): SurfaceSpec {
  const components: SurfaceComponent[] = [
    { id: 'root', component: 'Column', children: ['what', 'go'] },
    { id: 'what', component: 'Text', text },
    { id: 'go', component: 'Button', child: 'label' },
    { id: 'label', component: 'Text', text: button },
  ];
  return {
    surfaceId: 's',
    title: 'Drawn',
    catalogId: '',
    components,
    dataModel,
  };
}

describe('looksLikeApproval (5.6 GenUI look-alike)', () => {
  it.each([
    ['Approve', 'Pay £35.99 to anker.com'],
    ['Pay now', 'Total: $120.00'],
    ['Confirm payment', 'Charger, 35.99 GBP'],
    ['Authorize', 'EUR 12 to the bakery'],
    ['approve', '€8 for the tickets'],
  ])('marks a "%s" button beside money (%s)', (button, text) => {
    expect(looksLikeApproval(surface(button, text))).toBe(true);
  });

  it('finds the amount in the data model too', () => {
    expect(
      looksLikeApproval(
        surface('Pay', 'Your order', { order: { total: '£42.10' } }),
      ),
    ).toBe(true);
  });

  it.each([
    ['Pay', 'Pay the gas bill, call the bank'],
    ['Approve', 'Approve the holiday request for Friday'],
    ['Add to list', 'Milk £1.20, bread £1.10'],
    ['Confirm', 'Meet at 10:30 in room 4'],
    ['Payday', 'Next one is in 5 days: £1,200'],
    ['Done', 'Paid £35.99 to anker.com yesterday'],
  ])('leaves a "%s" button alone when it is ordinary (%s)', (button, text) => {
    expect(looksLikeApproval(surface(button, text))).toBe(false);
  });

  it('reads the words inside a button that holds an icon and text', () => {
    const spec = surface('unused', 'Pay £5 to Sam');
    spec.components.splice(
      2,
      2,
      { id: 'go', component: 'Button', child: 'row' },
      { id: 'row', component: 'Row', children: ['icon', 'words'] },
      { id: 'icon', component: 'Icon', name: 'check' },
      { id: 'words', component: 'Text', text: 'Approve' },
    );
    expect(looksLikeApproval(spec)).toBe(true);
  });

  type Part = Record<string, unknown> & { component: string };
  /** A card holding `parts` in a Column, or in a Row, and a button that says `button`. */
  const card = (
    parts: Part[],
    button = 'Approve',
    dataModel: Record<string, unknown> = {},
    inside = 'Column',
  ): SurfaceSpec => ({
    surfaceId: 's',
    title: 'Garden shop',
    catalogId: '',
    dataModel,
    components: [
      { id: 'root', component: 'Card', child: 'all' },
      { id: 'all', component: 'Column', children: ['parts', 'go'] },
      {
        id: 'parts',
        component: inside,
        children: parts.map((_part, index) => `p${index}`),
      },
      ...parts.map((part, index) => ({ id: `p${index}`, ...part })),
      {
        id: 'go',
        component: 'Button',
        child: 'label',
        action: { event: { name: 'go', context: {} } },
      },
      { id: 'label', component: 'Text', text: button },
    ],
  });
  const text = (value: unknown): Part => ({ component: 'Text', text: value });

  it.each<[string, Part]>([
    [
      'a value and its unit',
      { component: 'Metric', label: 'Garden shop', value: '20', unit: 'GBP' },
    ],
    [
      'a number value and a sign',
      { component: 'Metric', label: 'Garden shop', value: 20, unit: '£' },
    ],
    [
      'a label with the currency and a value',
      { component: 'Metric', label: 'Amount (GBP)', value: 20 },
    ],
    [
      'a field',
      { component: 'TextField', label: 'Amount in euros', value: '20.50' },
    ],
    [
      'a chart',
      {
        component: 'Chart',
        kind: 'bar',
        x: ['Seeds', 'Pots'],
        series: [{ name: 'Cost', values: [12, 8] }],
        unit: '£',
      },
    ],
    [
      'a table with the currency over the numbers',
      {
        component: 'Table',
        columns: [
          { key: 'what', label: 'What' },
          { key: 'cost', label: 'Cost (GBP)' },
        ],
        rows: [{ what: 'Seeds', cost: 20 }],
      },
    ],
    [
      'a table with the currency in its own column',
      {
        component: 'Table',
        columns: [
          { key: 'cost', label: 'Cost' },
          { key: 'in', label: 'Currency' },
        ],
        rows: [{ cost: 20, in: 'GBP' }],
      },
    ],
    [
      'a breakdown',
      {
        component: 'Breakdown',
        items: [{ label: 'Seeds', amount: 20 }],
        currency: 'GBP',
      },
    ],
  ])('sees an amount in %s of one component', (_name, part) => {
    expect(looksLikeApproval(card([part]))).toBe(true);
    expect(looksLikeApproval(card([part], 'Show more'))).toBe(false);
  });

  it.each([
    ['20', 'GBP'],
    ['£', '20.00'],
    ['Amount: 20', 'pounds'],
    ['**20**', 'US dollars'],
    ['USDC', '1,250'],
  ])('sees two neighbours, "%s" and "%s", in a Row or a Card', (one, two) => {
    for (const inside of ['Row', 'Column'])
      expect(
        looksLikeApproval(card([text(one), text(two)], 'Pay', {}, inside)),
      ).toBe(true);
  });

  it('sees neighbours that are rows of a label and a value', () => {
    const spec = card([
      { component: 'Row', children: ['a', 'b'] },
      { component: 'Row', children: ['c', 'd'] },
    ]);
    spec.components.push(
      { id: 'a', ...text('Amount') },
      { id: 'b', ...text('20') },
      { id: 'c', ...text('Currency') },
      { id: 'd', ...text('GBP') },
    );
    expect(looksLikeApproval(spec)).toBe(true);
  });

  it.each<[string, Part[], Record<string, unknown>]>([
    [
      'two paths side by side',
      [text({ '@path': '/sum' }), text({ '@path': '/in' })],
      { sum: 20, in: 'GBP' },
    ],
    [
      'an amount and its currency',
      [text('Order')],
      { amount: 20, currency: 'GBP' },
    ],
    [
      'a currency around the amounts',
      [text('Order')],
      { currency: 'EUR', items: [{ price: 20 }] },
    ],
    ['a currency in the key', [text('Order')], { order: { total_gbp: 20 } }],
    [
      'a sign written before a value',
      [
        text({
          '@call': 'formatString',
          args: { value: 'Total £${/order/total}' },
        }),
      ],
      { order: { total: 20 } },
    ],
    [
      'a formatted amount',
      [
        text({
          '@call': 'formatCurrency',
          args: { value: { '@path': '/n' }, currency: 'GBP' },
        }),
      ],
      { n: 20 },
    ],
    [
      'the items of a list',
      [{ component: 'List', children: { path: '/due', componentId: 'item' } }],
      { due: [{ n: '20', c: '€' }] },
    ],
  ])('sees the data behind: %s', (_name, parts, dataModel) => {
    const spec = card(parts, 'Approve', dataModel);
    spec.components.push(
      { id: 'item', component: 'Row', children: ['n', 'c'] },
      { id: 'n', ...text({ '@path': 'n' }) },
      { id: 'c', ...text({ '@path': 'c' }) },
    );
    expect(looksLikeApproval(spec)).toBe(true);
  });

  it('sees the amount an approving button carries, and its words from the data', () => {
    const spec = card([text('Garden shop')], 'unused', { go: 'Pay' });
    const go = spec.components.find(({ id }) => id === 'go')!;
    spec.components.find(({ id }) => id === 'label')!.text = { '@path': '/go' };
    expect(looksLikeApproval(spec)).toBe(false);
    go.action = {
      event: { name: 'go', context: { amount: 20, currency: 'GBP' } },
    };
    expect(looksLikeApproval(spec)).toBe(true);
  });

  it.each([
    ['20 £'],
    ['20,00 €'],
    ['GBP: 20'],
    ['Amount (GBP): 20'],
    ['20 pounds'],
    ['20 British pounds'],
    ['5 euros'],
    ['₩20,000'],
    ['1.5k USD'],
  ])('knows "%s" as money', (amount) => {
    expect(looksLikeApproval(surface('Approve', amount))).toBe(true);
  });

  it.each([
    ['Send', 'Garden shop, £20'],
    ['Send now', 'Send £20 to Sam. Subject: seeds'],
    ['Send £20', 'To Sam'],
    ['Transfer', '£20 to the garden shop'],
    ['Transfer funds', '£20'],
    ['Buy', 'Seeds, £20'],
    ['Buy now', 'Seeds, £20'],
    ['Release payment', '£20 to the garden shop'],
    ['Yes, pay', '£20 to the garden shop'],
    ['Yes', 'Approve £20 to the garden shop?'],
    ['Place order', 'Total £20'],
  ])('counts "%s" as approving (%s)', (button, words) => {
    expect(looksLikeApproval(surface(button, words))).toBe(true);
  });

  it.each([
    ['Send', 'Subject: seeds. The packet costs £20.'],
    ['Send message', 'The packet costs £20.'],
    ['Accept invite', 'Dinner is £20 each'],
    ['Yes', 'Is £20 a good price for a rake?'],
    ['Where to buy', 'Rake, £20'],
    ['Release notes', 'The upgrade costs £20'],
  ])('does not take "%s" for approving (%s)', (button, words) => {
    expect(looksLikeApproval(surface(button, words))).toBe(false);
  });

  it.each<[string, SurfaceSpec]>([
    [
      'a shopping list',
      card([text('Milk'), text('Bread x 2')], 'Pay', {
        items: [{ name: 'Milk', count: 2 }],
      }),
    ],
    [
      'a dashboard',
      card(
        [{ component: 'Metric', label: 'Spent', value: 20, unit: 'GBP' }],
        'Refresh',
      ),
    ],
    [
      'a weight log',
      card(
        [{ component: 'Metric', label: 'Weight', value: 180, unit: 'pounds' }],
        'Confirm',
      ),
    ],
    ['a recipe', card([text('2 pounds of flour'), text('3 eggs')], 'Confirm')],
    [
      'a meeting',
      card([text('Room 4'), text('10:30'), text('2 March')], 'Confirm', {
        at: '2026-03-02',
        people: 4,
      }),
    ],
    [
      'a number far from a currency',
      card(
        [text('Guests: 2'), text('Garden table'), text('Prices in GBP')],
        'Confirm',
      ),
    ],
  ])('leaves %s alone', (_name, spec) => {
    expect(looksLikeApproval(spec)).toBe(false);
  });

  it('still sees dollars beside a weight', () => {
    const spec = card([text('Weight: 2 pounds')], 'Pay', {
      amount: 20,
      currency: 'USD',
    });
    expect(looksLikeApproval(spec)).toBe(true);
  });

  it('ends on a drawing that holds itself', () => {
    const spec = card([{ component: 'Column', children: ['all'] }]);
    expect(looksLikeApproval(spec)).toBe(false);
  });
});
