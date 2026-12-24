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
});
