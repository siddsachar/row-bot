import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import type { PaymentsView } from '../../api/types';
import { OverlayProvider } from '../../ui/overlays';
import PaymentsSettings, { type PaymentsIO } from './PaymentsSettings';

const NOW = Date.now() / 1000;

function view(overrides: Partial<PaymentsView> = {}): PaymentsView {
  return {
    schema_version: 1,
    available: true,
    enabled: true,
    paused: false,
    monthly_limit: '200',
    currency: 'GBP',
    spent_this_month: '£71.85',
    unconfirmed_this_month: '',
    never_pay: [],
    link_on: false,
    link: {
      state: 'signed_out',
      words: '',
      install: 'npm install -g @stripe/link-cli',
      regions: 'US and Canada',
      test_mode: 'Test mode: no real money moves.',
    },
    allowances: [],
    recent: [],
    ...overrides,
  };
}

function setup(start: PaymentsView = view()) {
  let current = start;
  const answer = async (next: Partial<PaymentsView>) => {
    current = { ...current, ...next };
    return current;
  };
  const io = {
    read: vi.fn(async () => current),
    change: vi.fn(async (change) =>
      answer({
        ...('enabled' in change ? { enabled: change.enabled } : {}),
        ...(change.monthly_limit
          ? { monthly_limit: change.monthly_limit, currency: change.currency }
          : {}),
        ...(change.never_pay ? { never_pay: change.never_pay } : {}),
      }),
    ),
    pause: vi.fn(async (paused: boolean) => answer({ paused })),
    addAllowance: vi.fn(async (allowance) =>
      answer({
        allowances: [
          {
            allowance_id: 'a'.repeat(32),
            payee_host: allowance.payee_host,
            per_payment: `£${allowance.per_payment}.00`,
            per_month: `£${allowance.per_month}.00`,
            used_this_month: '£0.00',
            ends_at: NOW + allowance.days * 86400,
            paused: false,
            ended: false,
          },
        ],
      }),
    ),
    pauseAllowance: vi.fn(async () => current),
    deleteAllowance: vi.fn(async () => answer({ allowances: [] })),
    linkSignIn: vi.fn(async () => ({
      url: 'https://link.example/device',
      phrase: 'brave-otter-42',
      problem: '',
    })),
    linkSignOut: vi.fn(async () => current),
    open: vi.fn(async () => null),
  } satisfies PaymentsIO;
  render(
    <OverlayProvider>
      <PaymentsSettings io={io} />
    </OverlayProvider>,
  );
  return { io, user: userEvent.setup() };
}

describe('Settings › Payments', () => {
  it('says what this month has spent against the limit', async () => {
    setup();

    expect(
      await screen.findByText(/On · £71.85 of £200.00 this month/),
    ).toBeInTheDocument();
    expect(screen.queryByText(/not confirmed/)).toBeNull();
  });

  it('says how much of this month’s spending isn’t confirmed', async () => {
    setup(
      view({ spent_this_month: '£96.35', unconfirmed_this_month: '£24.50' }),
    );

    expect(
      await screen.findByText(
        'On · £96.35 of £200.00 this month, including £24.50 not confirmed',
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        'Spent this month: £96.35, including £24.50 not confirmed',
      ),
    ).toBeInTheDocument();
  });

  it('turns on in one step: the switch asks for a monthly limit first', async () => {
    const { io, user } = setup(
      view({ enabled: false, monthly_limit: '', currency: '' }),
    );

    const toggle = await screen.findByRole('switch', { name: 'Payments' });
    expect(
      screen.getByText('Off · Turning it on asks for a monthly limit'),
    ).toBeInTheDocument();
    await user.click(toggle);
    const sheet = await screen.findByRole('dialog', {
      name: 'Turn on Payments',
    });
    expect(io.change).not.toHaveBeenCalled();
    const turnOn = within(sheet).getByRole('button', { name: 'Turn on' });
    // No suggested figure: the limit starts empty and Turn on waits for one.
    expect(
      within(sheet).getByRole('textbox', { name: 'Monthly limit' }),
    ).toHaveValue('');
    expect(turnOn).toBeDisabled();
    await user.type(
      within(sheet).getByRole('textbox', { name: 'Monthly limit' }),
      '150',
    );
    await user.click(turnOn);

    expect(io.change).toHaveBeenCalledWith({
      monthly_limit: '150',
      currency: 'GBP',
      enabled: true,
    });
    await waitFor(() =>
      expect(
        screen.queryByRole('dialog', { name: 'Turn on Payments' }),
      ).toBeNull(),
    );
  });

  it('Cancel leaves Payments off and changes nothing', async () => {
    const { io, user } = setup(
      view({ enabled: false, monthly_limit: '', currency: '' }),
    );

    await user.click(await screen.findByRole('switch', { name: 'Payments' }));
    const sheet = await screen.findByRole('dialog', {
      name: 'Turn on Payments',
    });
    await user.click(within(sheet).getByRole('button', { name: 'Cancel' }));

    expect(io.change).not.toHaveBeenCalled();
    expect(screen.getByRole('switch', { name: 'Payments' })).not.toBeChecked();
  });

  it('pauses at once and shows a banner that resumes', async () => {
    const { io, user } = setup();

    await user.click(await screen.findByRole('button', { name: 'Pause' }));

    expect(io.pause).toHaveBeenCalledWith(true);
    const banner = await screen.findByText(
      'Payments are paused. Nothing pays until you resume.',
    );
    await user.click(screen.getByRole('button', { name: 'Resume payments' }));
    expect(io.pause).toHaveBeenLastCalledWith(false);
    await waitFor(() => expect(banner).not.toBeInTheDocument());
  });

  it('marks Link as test mode and signs in on Link’s own page', async () => {
    const { io, user } = setup();

    expect(
      await screen.findByText('Test mode: no real money moves.'),
    ).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Sign in to Link' }));

    expect(io.open).toHaveBeenCalledWith('https://link.example/device');
    expect(await screen.findByText('brave-otter-42')).toBeInTheDocument();
  });

  it('shows how to get Link when it isn’t on this computer', async () => {
    setup(view({ link: { ...view().link!, state: 'missing' } }));

    expect(
      await screen.findByText('npm install -g @stripe/link-cli'),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Sign in to Link' }),
    ).not.toBeInTheDocument();
  });

  it('adds an allowance only when its month covers one payment', async () => {
    const { io, user } = setup();

    await user.click(
      await screen.findByRole('button', { name: 'Add an allowance' }),
    );
    const sheet = await screen.findByRole('dialog');
    await user.type(
      within(sheet).getByRole('textbox', { name: 'Shop' }),
      'tesco.com',
    );
    await user.type(
      within(sheet).getByRole('textbox', { name: 'Up to a payment (GBP)' }),
      '90',
    );
    await user.type(
      within(sheet).getByRole('textbox', { name: 'At most a month (GBP)' }),
      '50',
    );
    const save = within(sheet).getByRole('button', { name: 'Save allowance' });
    expect(save).toBeDisabled();
    expect(save).toHaveAccessibleDescription(
      'The amount for a month must cover one payment of £90.00.',
    );

    await user.type(
      within(sheet).getByRole('textbox', { name: 'At most a month (GBP)' }),
      '0',
    );
    // More than the monthly limit: taken, and the limit still comes first.
    expect(save).toHaveAccessibleDescription(
      'Your monthly limit is £200.00, so Row-Bot won’t pay more than that in a month, even with this allowance.',
    );
    await user.click(save);

    expect(io.addAllowance).toHaveBeenCalledWith({
      payee_host: 'tesco.com',
      per_payment: '90',
      per_month: '500',
      days: 91,
    });
    expect(
      await screen.findByText('Up to £90.00 a payment, £500.00 a month'),
    ).toBeInTheDocument();
    // The day it ends, not "until in 3 months".
    expect(
      screen.getByText(
        new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' }).format(
          new Date((NOW + 91 * 86400) * 1000),
        ),
      ).parentElement,
    ).toHaveTextContent(/Until (?!in )/);
  });

  it('says why an allowance can’t be saved yet, and takes a pasted shop address', async () => {
    const { io, user } = setup();
    await user.click(
      await screen.findByRole('button', { name: 'Add an allowance' }),
    );
    const sheet = await screen.findByRole('dialog');
    const field = (name: string) =>
      within(sheet).getByRole('textbox', { name });
    const save = within(sheet).getByRole('button', { name: 'Save allowance' });
    expect(save).not.toHaveAccessibleDescription(); // Nothing typed, nothing wrong.

    await user.type(field('Shop'), 'tesco');
    expect(save).toHaveAccessibleDescription(
      'Enter the shop’s whole web address, such as tesco.com.',
    );
    await user.clear(field('Shop'));
    await user.type(field('Shop'), 'https://tesco.com/groceries');
    expect(save).toHaveAccessibleDescription(
      'Still to fill in: the most for a payment and the most for a month.',
    );
    await user.type(field('Up to a payment (GBP)'), '£20');
    expect(save).toHaveAccessibleDescription(
      'Enter amounts as numbers above 0, such as 90 or 12.50.',
    );
    await user.clear(field('Up to a payment (GBP)'));
    await user.type(field('Up to a payment (GBP)'), '20');
    await user.type(field('At most a month (GBP)'), '100');
    expect(save).not.toHaveAccessibleDescription();
    await user.click(save);
    expect(io.addAllowance).toHaveBeenCalledWith(
      expect.objectContaining({ payee_host: 'tesco.com' }),
    );
  });

  it('lists the latest payments with why each ended, never a card', async () => {
    setup(
      view({
        recent: [
          {
            payment_id: 'b'.repeat(32),
            payee_host: 'tesco.com',
            total: '£71.85',
            status: 'paid',
            reason: 'You approved.',
            way: 'website',
            reference: 'A-1',
            at: NOW,
          },
          {
            payment_id: 'c'.repeat(32),
            payee_host: 'shop.example',
            total: '£12.00',
            status: 'cancelled',
            reason: 'Payments were paused.',
            way: 'link',
            reference: '',
            at: NOW,
          },
        ],
      }),
    );

    const list = await screen.findByRole('list', { name: 'Latest payments' });
    expect(within(list).getByText('Order A-1')).toBeInTheDocument();
    expect(within(list).getByText('Payments were paused.')).toBeInTheDocument();
  });

  it('says so in a build without the preview', async () => {
    setup(view({ available: false, link: null }));

    expect(
      await screen.findByText('Payments aren’t in this version'),
    ).toBeInTheDocument();
  });
});
