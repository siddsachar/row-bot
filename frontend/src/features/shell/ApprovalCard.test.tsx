import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it, onTestFinished, vi } from 'vitest';
import { networkFailure } from '../../api/network-failure';
import { clientError } from '../../api/errors';
import ApprovalCard from './ApprovalCard';
import { usePendingApprovals } from './pending-approvals';

const approval = vi.fn();
const intent = vi.fn();
const pendingApprovals = vi.fn();
const open = vi.fn();
const dismiss = vi.fn(() => true);
const createApprovalRule = vi.fn();
const dryRunApprovalRule = vi.fn();
const getSnapshot = vi.fn(() => ({ status: 'ready' }));
const browserLive = vi.fn(async function* (
  _conversation: string,
  _view: string,
  _size: unknown,
  signal: AbortSignal,
) {
  yield {
    state: {
      schema_version: 1,
      conversation_id: 'conversation-a',
      status: 'running',
      control: 'agent',
      acting: '',
      waiting: 'Waiting for your OK in the chat',
      url: 'https://homecover.example/claim/5',
      title: 'Pay your excess',
      site: 'homecover.example',
      loading: false,
      sign_in: '',
      recording: false,
      tabs: [],
      revision: 1,
    },
  };
  await new Promise((resolve) => signal.addEventListener('abort', resolve));
});
vi.mock('../../runtime', () => {
  // One controller for the page, as in the app: a render reads nothing again.
  let controller: object | undefined;
  return {
    useRuntime: () => ({
      controller: (controller ??= {
        approval,
        intent,
        pendingApprovals,
        browserLive,
        createApprovalRule,
        dryRunApprovalRule,
        getSnapshot: () => getSnapshot(),
      }),
    }),
  };
});
vi.mock('../../ui/overlays', () => ({
  useOverlay: () => ({ open, notify: vi.fn(), close: vi.fn(), dismiss }),
}));

const view = {
  id: 'approval-a',
  status: 'pending',
  revision: '3',
  nonce: 'nonce-a',
  action_label: 'workspace_file_delete',
  reason: 'Delete a file in the workspace.',
  risk_class: 'unknown',
  scope: '',
  safe_argument_summary: '{"file_path": "notes.txt"}',
  policy_revision: '6964',
};

beforeEach(() => {
  approval.mockReset();
  intent.mockReset();
  open.mockReset();
  approval.mockResolvedValue(view);
  intent.mockResolvedValue({ status: 'completed' });
});

const MORE = 'There’s more to read. Review shows all of it.';

async function renderCard(approve = 'Approve') {
  render(<ApprovalCard id="approval-a" />);
  // The buttons show at once, disabled until the approval has loaded.
  await waitFor(() =>
    expect(screen.getByRole('button', { name: approve })).toBeEnabled(),
  );
}

it('answers a card left open past its five-minute nonce, with a fresh one, only while the approval is unchanged (#631)', async () => {
  await renderCard();
  // Read later: the card's nonce ran out, the approval still waits as shown.
  intent.mockRejectedValueOnce(clientError({ code: 'approval_expired' }));
  approval.mockResolvedValue({ ...view, nonce: 'nonce-b' });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Approve' }));
  });
  expect(intent.mock.calls.map((call) => call[2].nonce)).toEqual([
    'nonce-a',
    'nonce-b',
  ]);
  expect(intent.mock.calls[1][3]).toBe('3');
  expect(await screen.findByText('Approval submitted.')).toBeVisible();
});

it.each(['Approve', 'Deny'])(
  '%s with no line says so only until Row-Bot can be reached again (U59)',
  async (press) => {
    await renderCard();
    vi.useFakeTimers();
    onTestFinished(() => {
      vi.useRealTimers();
      getSnapshot.mockReturnValue({ status: 'ready' });
    });
    getSnapshot.mockReturnValue({ status: 'reconnecting' });
    intent.mockRejectedValueOnce(networkFailure());
    const button = screen.getByRole('button', { name: press });
    await act(async () => fireEvent.click(button));
    await act(async () => vi.advanceTimersByTimeAsync(30_000));
    expect(screen.getByRole('alert')).toHaveTextContent('Disconnected');

    getSnapshot.mockReturnValue({ status: 'ready' });
    await act(async () => vi.advanceTimersByTimeAsync(4_100));

    expect(screen.queryByRole('alert')).toBeNull();
    expect(button).toBeEnabled();
  },
);

it('never re-sends an answer to an approval that changed after the person read it (#631)', async () => {
  await renderCard();
  intent.mockRejectedValueOnce(clientError({ code: 'approval_expired' }));
  approval.mockResolvedValue({ ...view, revision: '4', nonce: 'nonce-b' });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Approve' }));
  });
  expect(intent).toHaveBeenCalledTimes(1);
  expect(
    screen.getByText(/This approval expired/, { exact: false }),
  ).toBeVisible();
});

it('ignores Ctrl+Enter typed in a text field (B134)', async () => {
  await renderCard();
  const composer = document.createElement('textarea');
  const editable = document.createElement('div');
  editable.setAttribute('contenteditable', '');
  document.body.append(composer, editable);
  composer.focus();
  // The same press outside them approves right after: the shortcut was listening.
  await waitFor(() => {
    fireEvent.keyDown(composer, { key: 'Enter', ctrlKey: true });
    fireEvent.keyDown(editable, { key: 'Enter', metaKey: true });
    expect(intent).not.toHaveBeenCalled();
    fireEvent.keyDown(document.body, { key: 'Enter', ctrlKey: true });
    expect(intent).toHaveBeenCalledOnce();
  });
  composer.remove();
  editable.remove();
});

it('shows the Ctrl ↵ hint only with a keyboard and a wide layout, never on a phone (B389)', async () => {
  const media = vi.mocked(window.matchMedia);
  // A phone: a coarse pointer, a narrow layout. The setup's default matches nothing.
  const { unmount } = render(<ApprovalCard id="approval-a" />);
  await waitFor(() =>
    expect(screen.getByRole('button', { name: 'Approve' })).toBeEnabled(),
  );
  expect(screen.getByRole('button', { name: 'Approve' })).toHaveTextContent(
    /^Approve$/,
  );
  unmount();
  // A desktop with a mouse and keyboard.
  media.mockImplementation(
    (query: string) =>
      ({
        matches: query === '(pointer: fine) and (min-width: 641px)',
        media: query,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      }) as unknown as MediaQueryList,
  );
  try {
    await renderCard();
    expect(
      screen.getByRole('button', { name: 'Approve' }).textContent,
    ).not.toBe('Approve');
  } finally {
    media.mockImplementation(
      (query: string) =>
        ({
          matches: false,
          media: query,
          addEventListener: vi.fn(),
          removeEventListener: vi.fn(),
        }) as unknown as MediaQueryList,
    );
  }
});

it('approves with Ctrl+Enter when no text field has focus', async () => {
  await renderCard();
  // The shortcut listens once the approval's details have loaded, which can
  // be a moment after the buttons enable.
  await waitFor(() => {
    fireEvent.keyDown(document.body, { key: 'Enter', ctrlKey: true });
    expect(intent).toHaveBeenCalled();
  });
  expect(intent).toHaveBeenCalledOnce();
  expect(intent).toHaveBeenCalledWith(
    'approval-a',
    'approval.resolve',
    { decision: 'approve', nonce: 'nonce-a' },
    '3',
  );
  expect(await screen.findByText('Approval submitted.')).toBeVisible();
});

it('explains the action in plain words, without request ids or unrated risk', async () => {
  await renderCard();
  expect(screen.queryByText(/Not classified|policy revision/)).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Details' }));
  const details = open.mock.calls[0][0];
  expect(details.description).toBe(
    'What Row-Bot wants to do, and what it affects.',
  );
  expect(details.title).toBe('Delete a file?');
  render(details.content);
  expect(screen.getByText('This approval covers')).toBeVisible();
  expect(screen.getByText('This action only.')).toBeVisible();
  expect(screen.getByText('Delete a file')).toBeVisible();
  expect(screen.getByText('File path: notes.txt')).toBeVisible();
  expect(document.body).not.toHaveTextContent(/workspace_file_delete|\{"/);
  expect(screen.queryByText(/Risk|Request approval-a|policy revision/)).toBe(
    null,
  );
  expect(screen.queryByText(/No server expiry/)).toBeNull();
});

it('names the folder a command runs in and what one approval covers (U7)', async () => {
  approval.mockResolvedValue({
    ...view,
    action_label: 'run_command',
    reason: 'Run shell command: npm test',
    safe_argument_summary: '',
    folder: 'row-bot',
  });
  await renderCard();
  fireEvent.click(screen.getByRole('button', { name: 'Details' }));
  render(open.mock.calls[0][0].content);
  const facts = Object.fromEntries(
    [...document.querySelectorAll('.approval-detail dt')].map((term) => [
      term.textContent,
      term.nextElementSibling?.textContent,
    ]),
  );
  expect(facts).toMatchObject({
    Action: 'Run a command',
    'Runs in': 'row-bot',
    'This approval covers': 'This command only.',
  });
  expect(screen.queryByText('Affects')).toBeNull();
});

it('names a calendar change as what it does, never "Check the calendar" (R1)', async () => {
  approval.mockResolvedValue({
    ...view,
    action_label: 'create_calendar_event',
    question:
      'Create “RUT guest test” tomorrow 14:00–14:30 and send an invitation to guest@example.com?',
    reason:
      'Event: RUT guest test\nWhen: tomorrow 14:00–14:30 (Europe/London)\nGuests: guest@example.com',
    risk_class: 'high',
    safe_argument_summary: '',
    app: { item_id: 'google', name: 'Google', icon: 'letter:G' },
  });
  await renderCard();
  fireEvent.click(screen.getByRole('button', { name: 'Details' }));
  render(open.mock.calls[0][0].content);
  const action = [...document.querySelectorAll('.approval-detail dt')].find(
    (term) => term.textContent === 'Action',
  );
  expect(action?.nextElementSibling?.textContent).toBe('Create an event');
  expect(screen.queryByText(/Check the calendar/)).toBeNull();
});

const teaPayment = {
  ...view,
  action_label: 'browser_click',
  question: 'Pay £60.00 to leafandkettle.example?',
  reason:
    'Total: £60.00\nRow-Bot will click "Place order" on leafandkettle.example. You pay there with your own card or wallet.\nOnly you can approve payments.',
  risk_class: 'high',
  safe_argument_summary: '',
  payment: {
    total: '£60.00',
    how: 'Row-Bot will click "Place order" on leafandkettle.example. You pay there with your own card or wallet.',
    warning: '',
    items: [],
  },
};

it('puts a payment’s total first and names the payment on its button (PAY3)', async () => {
  approval.mockResolvedValue(teaPayment);
  await renderCard('Pay £60.00');
  const total = document.querySelector('.approval-card-payment-total strong');
  expect(total).toHaveTextContent(/^£60\.00$/);
  expect(
    screen.getByText(/You pay there with your own card or wallet\.$/),
  ).toBeVisible();
  expect(screen.getByText('Only you can approve payments.')).toBeVisible();
  expect(screen.queryByRole('note')).toBeNull();
  expect(screen.queryByText('High risk')).toBeNull();
});

it('warns on a payment card only when an earlier payment may have gone through', async () => {
  const warning =
    'Row-Bot can’t tell whether an earlier £60.00 payment to leafandkettle.example went through: check before you pay again.';
  approval.mockResolvedValue({
    ...teaPayment,
    payment: { ...teaPayment.payment, warning },
  });
  // The person says they checked before paying again.
  await renderCard('I’ve checked, pay again');
  expect(screen.getByRole('note')).toHaveTextContent(warning);
  expect(screen.queryByRole('button', { name: 'Pay £60.00' })).toBeNull();
});

it('marks a real payment for the Row-Bot outside a sandbox, with or without a total', async () => {
  approval.mockResolvedValue({ ...teaPayment, payment: null, app_only: true });
  await renderCard('Approve');
  expect(document.querySelector('.approval-card[data-payment]')).not.toBeNull();
});

const picture = {
  ...view,
  action_label: 'generate_image',
  question: 'Make a picture on OpenAI? It costs money on your OpenAI account.',
  reason:
    'Row-Bot will make a picture with gpt-image-2 on OpenAI: "a lighthouse".',
  risk_class: 'medium',
  safe_argument_summary: '',
};

it('shows what a paid picture costs and where the price comes from (D4)', async () => {
  approval.mockResolvedValue({
    ...picture,
    price: {
      status: 'known',
      low_usd: 0.053,
      high_usd: 0.053,
      basis: "OpenAI's list price, checked 15 Nov 2026",
    },
  });
  await renderCard();
  expect(screen.getByText('About $0.05')).toBeVisible();
  expect(
    screen.getByText("(OpenAI's list price, checked 15 Nov 2026)"),
  ).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Details' }));
  render(open.mock.calls[0][0].content);
  const price = [...document.querySelectorAll('.approval-detail dt')].find(
    (term) => term.textContent === 'Price',
  );
  expect(price?.nextElementSibling?.textContent).toBe(
    "About $0.05 (OpenAI's list price, checked 15 Nov 2026)",
  );
});

it('says a paid call’s price is unknown rather than guessing it (D4)', async () => {
  approval.mockResolvedValue({ ...picture, price: { status: 'unknown' } });
  await renderCard();
  expect(screen.getByText('Price unknown')).toBeVisible();
  expect(
    screen.getByText('(Row-Bot has no list price for this model)'),
  ).toBeVisible();
  expect(screen.getByRole('button', { name: 'Approve' })).toBeEnabled();
});

it.each([
  [{ low_usd: 0.006, high_usd: 0.211 }, 'About $0.01–$0.21'],
  [{ low_usd: 0.004, high_usd: 0.004 }, 'Under $0.01'],
  [{ low_usd: 2.4, high_usd: 2.4 }, 'About $2.40'],
])('words a price of %o as %s', async (range, words) => {
  approval.mockResolvedValue({
    ...picture,
    price: { status: 'known', basis: 'Google’s list price', ...range },
  });
  await renderCard();
  expect(screen.getByText(words)).toBeVisible();
});

it('shows no price on an action that costs nothing', async () => {
  await renderCard();
  expect(screen.queryByText(/Price unknown|About \$/)).toBeNull();
});

it('lists structured arguments in words, never as code', async () => {
  approval.mockResolvedValue({
    ...view,
    safe_argument_summary:
      '{"orders":[{"sku":"A1","qty":2,"ship_to":{"city":"Leeds"}},{"sku":"B2","qty":1}],"rush":true}',
  });
  await renderCard();
  fireEvent.click(screen.getByRole('button', { name: 'Details' }));
  render(open.mock.calls[0][0].content);
  expect(
    screen.getByText(
      'Orders: sku A1, qty 2, ship to (city Leeds); sku B2, qty 1',
    ),
  ).toBeVisible();
  expect(screen.getByText('Rush: yes')).toBeVisible();
  expect(document.body).not.toHaveTextContent(/[{[]"/);
});

it('says since when the approval waits (B255)', async () => {
  approval.mockResolvedValue({
    ...view,
    requested_at: new Date(2026, 8, 30, 9, 0).toISOString(),
  });
  await renderCard();
  expect(screen.getByText(/^Waiting since/)).toBeVisible();
});

it('asks to turn on a tool the work needs as a setup card (decision 12)', async () => {
  approval.mockResolvedValue({
    ...view,
    action_label: 'row_bot_update_setting',
    reason: 'Row-Bot needs Web Search for this.',
    setup: { kind: 'tool', label: 'Web Search' },
  });
  render(<ApprovalCard id="approval-a" onAllowInChat={vi.fn()} />);
  const card = await screen.findByRole('complementary', {
    name: 'Turn on Web Search',
  });
  expect(card).toHaveTextContent('Turn on Web Search?');
  expect(card).toHaveTextContent('Row-Bot needs Web Search for this.');
  await screen.findByRole('button', { name: 'Turn on' });
  expect(screen.queryByRole('button', { name: 'More choices' })).toBeNull();
  expect(screen.queryByRole('button', { name: 'Details' })).toBeNull();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Turn on' }));
  });
  expect(intent).toHaveBeenCalledWith(
    'approval-a',
    'approval.resolve',
    { decision: 'approve', nonce: 'nonce-a' },
    '3',
  );
  expect(await screen.findByRole('status')).toHaveTextContent(
    'Turning on Web Search…',
  );
});

it('keeps the tool off with Not now', async () => {
  approval.mockResolvedValue({
    ...view,
    setup: { kind: 'tool', label: 'Developer tools' },
  });
  render(<ApprovalCard id="approval-a" />);
  const notNow = await screen.findByRole('button', { name: 'Not now' });
  await screen.findByText('Delete a file in the workspace.');
  await act(async () => {
    fireEvent.click(notNow);
  });
  expect(intent).toHaveBeenCalledWith(
    'approval-a',
    'approval.resolve',
    { decision: 'reject', nonce: 'nonce-a' },
    '3',
  );
  expect(await screen.findByRole('status')).toHaveTextContent(
    'Developer tools stays off.',
  );
});

it('shows which app asks, with its logo and name, and still needs the person', async () => {
  approval.mockResolvedValue({
    ...view,
    action_label: 'mcp_notion_delete_page',
    reason: 'Delete a page for good.',
    app: { item_id: 'mcp:notion', name: 'Notion', icon: 'letter:N' },
  });
  await renderCard();
  const card = screen.getByRole('complementary', {
    name: /Approval required for .* in Notion$/,
  });
  expect(card).toHaveTextContent('Notion');
  expect(intent).not.toHaveBeenCalled();
});

it('reads an app tool’s call as labelled fields with their own line breaks, never its internal name (B332)', async () => {
  const reason =
    'Title: Daily summary crashes\nTeam: RBT\nDescription:\n## Failure\nThe riverside-shop summary crashed.';
  approval.mockResolvedValue({
    ...view,
    action_label: 'mcp_linear_mcp_save_issue',
    reason,
    safe_argument_summary: '{"name": "Daily summary crashes"}',
    app: {
      item_id: 'mcp:linear',
      name: 'Linear',
      icon: 'letter:L',
      tool: 'Save issue',
    },
  });
  await renderCard();
  const card = screen.getByRole('complementary', {
    name: 'Approval required for Save issue in Linear',
  });
  expect(
    within(card).getByText('Allow Linear to save an issue?'),
  ).toBeVisible();
  // Real line breaks, as the server wrote them: nothing re-read, escaped or repeated.
  const fields = card.querySelector('.approval-card-reason');
  expect(fields?.textContent).toBe(reason);
  expect(within(card).getAllByText(/Daily summary crashes/)).toHaveLength(1);
  // Each label stands apart from its value.
  expect(
    [...card.querySelectorAll('.approval-card-field-label')].map(
      (node) => node.textContent,
    ),
  ).toEqual(['Title:', 'Team:', 'Description:']);
  expect(card).not.toHaveTextContent(/mcp_|\\n/);
  fireEvent.click(within(card).getByRole('button', { name: 'Details' }));
  const details = open.mock.calls[0][0];
  expect(details.title).toBe('Allow Linear to save an issue?');
  render(details.content);
  expect(screen.getByText('Linear · Save issue')).toBeVisible();
  expect(
    screen
      .getAllByText(/^Title: Daily summary crashes/)
      .map((node) => node.textContent),
  ).toEqual([reason]); // Details, in full; the card above has its labels apart
});

it('titles an app tool Row-Bot never named with the app and the action, keeping its raw name under Details (B388)', async () => {
  approval.mockResolvedValue({
    ...view,
    action_label: 'mcp_stripe_create_product',
    reason: 'Create a product.',
    safe_argument_summary: '{"name": "Gift card"}',
    // Named by the server from the one connection the name can come from.
    app: {
      item_id: 'mcp:stripe',
      name: 'Stripe',
      icon: 'letter:S',
      tool: 'Create product',
    },
  });
  await renderCard();
  const card = screen.getByRole('complementary', {
    name: 'Approval required for Create product in Stripe',
  });
  expect(
    within(card).getByText('Allow Stripe to create a product?'),
  ).toBeVisible();
  expect(card).not.toHaveTextContent(/mcp_|MCP/);
  fireEvent.click(within(card).getByRole('button', { name: 'Details' }));
  render(open.mock.calls[0][0].content);
  expect(screen.getByText('Stripe · Create product')).toBeVisible();
  expect(screen.getByText('mcp_stripe_create_product')).toBeVisible();
});

it('re-reads the waiting approvals at once after an answer (B302)', async () => {
  pendingApprovals.mockResolvedValue({ items: [], next_cursor: null });
  function Sidebar() {
    const { page } = usePendingApprovals(pendingApprovals);
    return <p>{page ? `${page.items.length} waiting` : 'reading'}</p>;
  }
  render(<Sidebar />);
  await waitFor(() => expect(pendingApprovals).toHaveBeenCalledTimes(1));
  await renderCard();
  fireEvent.click(screen.getByRole('button', { name: 'Approve' }));
  expect(await screen.findByText('Approval submitted.')).toBeVisible();
  expect(pendingApprovals).toHaveBeenCalledTimes(2);
});

/** Opens More choices and returns the choice by its name. */
async function choice(
  name: string,
  scope = screen as Pick<typeof screen, 'findByRole'>,
) {
  const more = await scope.findByRole('button', { name: 'More choices' });
  await waitFor(() => expect(more).toBeEnabled());
  await userEvent.click(more);
  return screen.getByRole('menuitem', { name });
}

it('offers allowing an action in this chat only when it is repeatable (F21, 5.3.1 B2)', async () => {
  await renderCard();
  expect(
    screen.queryByRole('button', { name: 'More choices' }),
  ).not.toBeInTheDocument();
  approval.mockResolvedValue({
    ...view,
    action_label: 'developer_commit_changes',
    repeatable: true,
  });
  // Within the second card: the first may read its approval again meanwhile and offer it too.
  const second = render(<ApprovalCard id="approval-b" />);
  await userEvent.click(
    await choice('Allow in this chat', within(second.container)),
  );
  await waitFor(() =>
    expect(intent).toHaveBeenCalledWith(
      'approval-b',
      'approval.resolve',
      { decision: 'approve', nonce: 'nonce-a', scope: 'chat' },
      '3',
    ),
  );
});

const dryRun = {
  schema_version: 1,
  rule: {
    kind: 'command',
    words: 'Always allow `npm test` in row-bot',
    app_name: '',
    tool_title: '',
    command: 'npm test',
    folder_name: 'row-bot',
  },
  days: 30,
  total: 3,
  counts: {
    approved_by_you: 2,
    denied: 1,
    approved_by_reviewer: 0,
    allowed_in_chat: 0,
    changed: 0,
    asked: 0,
  },
  examples: [
    {
      at: new Date().toISOString(),
      conversation_title: 'Fix the build',
      title: 'Run shell command',
      summary: 'Run shell command: npm test',
      outcome: 'denied',
    },
  ],
} as const;

it('offers Always allow only on a card a rule may cover (D1)', async () => {
  await renderCard();
  expect(
    screen.queryByRole('button', { name: 'More choices' }),
  ).not.toBeInTheDocument();
});

it('saves Always allow after its dry run warns of a no, then approves with the same command (D1)', async () => {
  approval.mockResolvedValue({
    ...view,
    action_label: 'run_command',
    rule_eligible: true,
  });
  dryRunApprovalRule.mockResolvedValue(dryRun);
  createApprovalRule.mockResolvedValue({});
  render(<ApprovalCard id="approval-a" />);
  await userEvent.click(await choice('Always allow…'));
  const sheet = open.mock.calls.at(-1)![0];
  expect(sheet.title).toBe('Always allow this?');
  render(sheet.content);

  expect(
    await screen.findByText(
      'In the last 30 days this rule would have allowed 3 actions without asking: you approved 2 and you said no to 1.',
    ),
  ).toBeVisible();
  expect(
    screen.getByText(
      /You said no to one of these\. With this rule, it would have run\./,
    ),
  ).toBeVisible();
  // The sheet asks only about this approval: the server says what the rule covers.
  expect(dryRunApprovalRule).toHaveBeenCalledWith(
    { approval_id: 'approval-a' },
    expect.any(AbortSignal),
  );
  expect(intent).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Save and approve' }));

  await waitFor(() => expect(intent).toHaveBeenCalled());
  const [{ command_id: commandId }] = createApprovalRule.mock.calls[0];
  expect(createApprovalRule).toHaveBeenCalledWith({
    approval_id: 'approval-a',
    nonce: 'nonce-a',
    command_id: commandId,
  });
  expect(intent).toHaveBeenCalledWith(
    'approval-a',
    'approval.resolve',
    { decision: 'approve', nonce: 'nonce-a' },
    '3',
    commandId,
  );
});

it('approves nothing when the rule can’t be saved (D1)', async () => {
  approval.mockResolvedValue({ ...view, rule_eligible: true });
  dryRunApprovalRule.mockResolvedValue(dryRun);
  createApprovalRule.mockRejectedValue({ code: 'rules_full', status: 409 });
  render(<ApprovalCard id="approval-a" />);
  await userEvent.click(await choice('Always allow…'));
  render(open.mock.calls.at(-1)![0].content);
  fireEvent.click(
    await screen.findByRole('button', { name: 'Save and approve' }),
  );

  expect(await screen.findByRole('alert')).toHaveTextContent(
    'You have 100 Always allow rules',
  );
  expect(intent).not.toHaveBeenCalled();
});

it('says quietly why the Auto reviewer asked, on the card and in its details (A0)', async () => {
  approval.mockResolvedValue({
    ...view,
    reviewer_reason: 'You asked to tidy the folder, not to delete files.',
  });
  await renderCard();
  expect(
    screen.getByText(
      'The reviewer asked you: You asked to tidy the folder, not to delete files.',
    ),
  ).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Details' }));
  render(open.mock.calls[0][0].content);
  expect(
    screen.getByText(
      'Asked you: You asked to tidy the folder, not to delete files.',
    ),
  ).toBeVisible();
});

it('offers reviewed Auto for this chat under Ask, and approves', async () => {
  const onAllowInChat = vi.fn(async () => undefined);
  render(<ApprovalCard id="approval-a" onAllowInChat={onAllowInChat} />);
  const auto = await choice('Use Auto in this chat');
  expect(screen.queryByText(/The reviewer asked you/)).toBeNull();
  await userEvent.click(auto);
  expect(onAllowInChat).toHaveBeenCalledOnce();
  expect(intent).toHaveBeenCalledWith(
    'approval-a',
    'approval.resolve',
    { decision: 'approve', nonce: 'nonce-a' },
    '3',
  );
});

it('asks the tool’s own question for a local address in one chat (F4)', async () => {
  approval.mockResolvedValue({
    ...view,
    action_label: 'Browser Navigate',
    question: "Allow Row-Bot's browser to open localhost:5173 in this chat?",
    reason:
      'localhost:5173 is on this computer. Allowing it lets Row-Bot’s browser open only this address, only in this chat, for up to an hour. You can remove it sooner in the browser panel.',
    safe_argument_summary: '{"address": "localhost:5173"}',
  });
  await renderCard();

  const card = screen.getByRole('complementary', {
    name: "Approval required: Allow Row-Bot's browser to open localhost:5173 in this chat?",
  });
  expect(
    within(card).getByText(
      "Allow Row-Bot's browser to open localhost:5173 in this chat?",
    ),
  ).toBeVisible();
  expect(card).toHaveTextContent('only this address, only in this chat');
  fireEvent.click(within(card).getByRole('button', { name: 'Details' }));
  expect(open.mock.calls[0][0].title).toBe(
    "Allow Row-Bot's browser to open localhost:5173 in this chat?",
  );
});

it('asks to download ffmpeg in plain words: how big, from where, and its licence (F3)', async () => {
  approval.mockResolvedValue({
    ...view,
    action_label: 'edit_video',
    question:
      'To edit videos, Row-Bot needs a one-time 30 MB video tool download.',
    reason:
      "Row-Bot will download imageio-ffmpeg 0.6.0 for Windows (30 MB) from PyPI (files.pythonhosted.org), check it against the fingerprint saved in Row-Bot, and keep only its ffmpeg program in Row-Bot's data folder. ffmpeg is free software (GPL version 3 or later); Row-Bot runs it as a separate program. This happens once.",
    risk_class: 'medium',
    safe_argument_summary:
      '{"download": "imageio-ffmpeg 0.6.0 (Windows, 30 MB)", "from": "files.pythonhosted.org", "licence": "ffmpeg 7.1, GPL version 3 or later"}',
  });
  await renderCard();

  const card = screen.getByRole('complementary', {
    name: 'Approval required: To edit videos, Row-Bot needs a one-time 30 MB video tool download.',
  });
  expect(card).toHaveTextContent('keep only its ffmpeg program');
  fireEvent.click(within(card).getByRole('button', { name: 'Details' }));
  render(open.mock.calls[0][0].content);
  expect(screen.getByText('From: files.pythonhosted.org')).toBeVisible();
  expect(
    screen.getByText('Licence: ffmpeg 7.1, GPL version 3 or later'),
  ).toBeVisible();
  expect(document.body).not.toHaveTextContent(/edit_video|\{"/);
});

it('asks to post on X as the named account with the full text, the reply link and each file (N7)', async () => {
  const text = `Row-Bot 5.3 is out. ${'Every post names its account. '.repeat(50)}`;
  approval.mockResolvedValue({
    ...view,
    action_label: 'x_post',
    reason: 'Reply as @rowbot_ai to https://x.com/i/status/42.',
    question: 'Reply on X as @rowbot_ai?',
    reviewer_reason: 'Only you can approve what goes out on X in your name.',
    x_post: {
      account_id: '111',
      username: 'rowbot_ai',
      name: 'Row-Bot',
      action: 'reply',
      text,
      target_id: '42',
      target_url: 'https://x.com/i/status/42',
      target_text: '',
      media: [
        {
          name: 'launch.png',
          size: 204800,
          sha256: '0123456789ab',
          kind: 'image',
          thumbnail: 'data:image/jpeg;base64,AAAA',
        },
        {
          name: 'demo.mp4',
          size: 3145728,
          sha256: 'ba9876543210',
          kind: 'video',
          thumbnail: '',
          silent: true,
          ref: 'conversation-a:00000000-0000-4000-8000-000000000001',
          mime: 'video/mp4',
        },
      ],
    },
  });
  // A post this long scrolls in its box here, so it is approved in its Review.
  await renderCard('Review');
  const card = screen.getByRole('complementary', {
    name: 'Approval required: Reply on X as @rowbot_ai?',
  });
  expect(within(card).getByText('Reply on X as @rowbot_ai?')).toBeVisible();
  expect(within(card).getByText('@rowbot_ai')).toBeVisible();
  expect(within(card).getByText('Row-Bot')).toBeVisible();
  expect(within(card).getByText('ID 111')).toBeVisible();
  // The whole text, never cut.
  expect(
    within(card).getByText(text.trim(), {
      normalizer: (value) => value.trim(),
    }),
  ).toBeVisible();
  expect(
    within(card).getByRole('link', { name: 'x.com/i/status/42' }),
  ).toHaveAttribute('href', 'https://x.com/i/status/42');
  const files = within(card).getByRole('list', { name: '2 attached files' });
  expect(within(files).getByRole('img', { name: 'launch.png' })).toBeVisible();
  expect(within(files).getByText('launch.png')).toBeVisible();
  expect(within(files).getByText('0123456789ab')).toBeVisible();
  expect(within(files).getByText('ba9876543210')).toBeVisible();
  // A video with nothing to hear says so before it's approved; it plays silent on X too.
  expect(within(files).getAllByText('No sound')).toHaveLength(1);
  // A file from Library › Media opens full size to check before it goes; one
  // on this computer (no reference) shows only its facts.
  expect(
    within(files).queryByRole('button', { name: 'Open launch.png' }),
  ).toBeNull();
  fireEvent.click(within(files).getByRole('button', { name: 'Open demo.mp4' }));
  expect(open).toHaveBeenLastCalledWith(
    expect.objectContaining({
      title: 'demo.mp4',
      className: 'media-lightbox',
    }),
  );
  expect(
    within(card).getByText(/The reviewer asked you: Only you can approve/),
  ).toBeVisible();
  // The reason's sentence isn't repeated beside the card's own facts.
  expect(within(card).queryByText(/^Reply as @rowbot_ai to/)).toBeNull();
});

it('edits a post on its card: its text against the account’s limit and the files it keeps, then asks again (G2)', async () => {
  approval.mockResolvedValue({
    ...view,
    action_label: 'x_post',
    question: 'Post to X as @rowbot_ai?',
    x_post: {
      account_id: '111',
      username: 'rowbot_ai',
      name: 'Row-Bot',
      action: 'post',
      text: 'Draft launch post',
      limit: 280,
      media: [
        { name: 'a.png', size: 2048, sha256: '0123456789ab', kind: 'image' },
        { name: 'b.png', size: 2048, sha256: 'ba9876543210', kind: 'image' },
      ],
    },
  });
  await renderCard();
  await userEvent.click(await choice('Edit the post'));
  // Nothing is approved while it's edited.
  expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull();
  const text = await screen.findByRole('textbox', {
    name: 'Edit the post as @rowbot_ai',
  });
  expect(text).toHaveFocus();
  expect(text).toHaveValue('Draft launch post');
  expect(screen.getByText('17 of 280')).toBeVisible();
  // A link counts 23, whatever its length.
  fireEvent.change(text, {
    target: { value: `Row-Bot 5.3.1: https://row-bot.ai/${'x'.repeat(80)}` },
  });
  expect(screen.getByText('38 of 280')).toBeVisible();
  fireEvent.change(text, { target: { value: 'Long. '.repeat(50) } });
  expect(screen.getByText('20 over the 280 @rowbot_ai can post')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Save edits' })).toBeDisabled();
  fireEvent.change(text, { target: { value: 'Row-Bot 5.3.1 is out.' } });
  fireEvent.click(screen.getByRole('button', { name: 'Remove a.png' }));
  expect(screen.getByRole('list', { name: 'Attached file' })).toBeVisible();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Save edits' }));
  });
  expect(intent).toHaveBeenCalledOnce();
  expect(intent).toHaveBeenCalledWith(
    'approval-a',
    'approval.resolve',
    {
      decision: 'edit',
      nonce: 'nonce-a',
      edit: { text: 'Row-Bot 5.3.1 is out.', media: ['ba9876543210'] },
    },
    '3',
  );
  expect(
    screen.getByText('Edited. Row-Bot asks again with your version.'),
  ).toBeVisible();
});

it('an approval for a browser action shows the page and opens the Browser pane (N12-A)', async () => {
  const { onBrowserPaneRequest } = await import('../browser/open-pane');
  const opened: string[] = [];
  const stop = onBrowserPaneRequest((conversation) =>
    opened.push(conversation),
  );
  approval.mockResolvedValue({
    ...view,
    action_label: 'Browser Click',
    question: 'Pay on homecover.example?',
    reason:
      'Row-Bot will click "Confirm and pay £60" on homecover.example. This can charge you.',
    risk_class: 'high',
  });
  render(<ApprovalCard id="approval-a" conversationId="conversation-a" />);
  const card = await screen.findByRole('complementary', {
    name: 'Approval required: Pay on homecover.example?',
  });
  const picture = await within(card).findByRole('button', {
    name: 'Open the browser: homecover.example',
  });
  fireEvent.click(picture);
  expect(opened).toEqual(['conversation-a']);
  stop();
});

it('asks to save to memory from an incognito chat with the exact text, Save or Don’t save (N11)', async () => {
  approval.mockResolvedValue({
    ...view,
    action_label: 'Save Memory',
    question: 'Save to memory? This chat is incognito.',
    reason: 'Coffee: I take it black, no sugar.',
    memory_text: 'Coffee: I take it black, no sugar.',
  });
  const onAllowInChat = vi.fn(async () => undefined);
  render(<ApprovalCard id="approval-a" onAllowInChat={onAllowInChat} />);

  const card = await screen.findByRole('complementary', {
    name: 'Approval required: Save to memory? This chat is incognito.',
  });
  const save = within(card).getByRole('button', { name: /^Save/ });
  await waitFor(() => expect(save).toBeEnabled());
  expect(card).toHaveTextContent('Coffee: I take it black, no sugar.');
  // Only the person answers it: no Auto for this chat, nothing for the rest of the reply.
  expect(
    within(card).queryByRole('button', { name: 'More choices' }),
  ).toBeNull();

  await act(async () => fireEvent.click(save));
  expect(intent).toHaveBeenCalledWith(
    'approval-a',
    'approval.resolve',
    { decision: 'approve', nonce: 'nonce-a' },
    '3',
  );
  expect(within(card).getByRole('status')).toHaveTextContent(
    'Saving to memory…',
  );
});

it('keeps an incognito chat’s memory unsaved with Don’t save (N11)', async () => {
  approval.mockResolvedValue({
    ...view,
    question: 'Save to memory? This chat is incognito.',
    memory_text: 'Coffee: I take it black, no sugar.',
  });
  render(<ApprovalCard id="approval-a" />);
  const dont = await screen.findByRole('button', { name: 'Don’t save' });
  await waitFor(() => expect(dont).toBeEnabled());

  await act(async () => fireEvent.click(dont));

  expect(intent).toHaveBeenCalledWith(
    'approval-a',
    'approval.resolve',
    { decision: 'reject', nonce: 'nonce-a' },
    '3',
  );
  expect(screen.getByRole('status')).toHaveTextContent('Not saved to memory.');
});

function onPhone() {
  vi.mocked(window.matchMedia).mockImplementation(
    (query: string) =>
      ({
        matches: query === '(max-width: 767px)',
        media: query,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      }) as unknown as MediaQueryList,
  );
}
function offPhone() {
  vi.mocked(window.matchMedia).mockImplementation(
    (query: string) =>
      ({
        matches: false,
        media: query,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      }) as unknown as MediaQueryList,
  );
}

it('says what allowing a command in this chat covers, in the server’s words', async () => {
  const covers =
    'Approves this and, in this folder, later commands that only read.';
  approval.mockResolvedValue({ ...view, repeatable: true, covers });
  await renderCard();

  expect(await choice('Allow in this chat')).toHaveAccessibleDescription(
    covers,
  );
});

it('on a phone keeps Deny and Approve in reach and the other choices, explained, under More choices (D4)', async () => {
  onPhone();
  try {
    approval.mockResolvedValue({
      ...view,
      action_label: 'developer_commit_changes',
      repeatable: true,
    });
    await renderCard();
    expect(screen.getByRole('button', { name: 'Deny' })).toBeEnabled();
    expect(
      screen.queryByRole('button', { name: 'Allow in this chat' }),
    ).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'More choices' }));
    const allow = screen.getByRole('menuitem', { name: 'Allow in this chat' });
    expect(allow).toHaveAccessibleDescription(/later in this chat/);
    await userEvent.click(allow);

    await waitFor(() =>
      expect(intent).toHaveBeenCalledWith(
        'approval-a',
        'approval.resolve',
        { decision: 'approve', nonce: 'nonce-a', scope: 'chat' },
        '3',
      ),
    );
  } finally {
    offPhone();
  }
});

it('says the risk only when it is high', async () => {
  approval.mockResolvedValue({ ...view, risk_class: 'medium' });
  const first = render(<ApprovalCard id="approval-a" />);
  await screen.findByRole('button', { name: 'Approve' });
  expect(screen.queryByText('Medium risk')).toBeNull();
  first.unmount();
  approval.mockResolvedValue({ ...view, risk_class: 'high' });
  render(<ApprovalCard id="approval-a" />);
  expect(await screen.findByText('High risk')).toBeVisible();
});

it('on a phone answers from the details too, so reading them never means going back (D4)', async () => {
  onPhone();
  try {
    await renderCard();
    fireEvent.click(screen.getByRole('button', { name: 'Details' }));
    render(open.mock.calls[0][0].content);
    const sheet = screen
      .getByText('Delete a file in the workspace.', {
        selector: '.approval-detail-reason',
      })
      .closest('.approval-detail') as HTMLElement;
    fireEvent.click(within(sheet).getByRole('button', { name: 'Approve' }));

    await waitFor(() =>
      expect(intent).toHaveBeenCalledWith(
        'approval-a',
        'approval.resolve',
        { decision: 'approve', nonce: 'nonce-a' },
        '3',
      ),
    );
  } finally {
    offPhone();
  }
});

it('keeps the details read-only on a wide layout, where the card stays in view', async () => {
  await renderCard();
  fireEvent.click(screen.getByRole('button', { name: 'Details' }));
  render(open.mock.calls[0][0].content);
  const sheet = document.querySelector('.approval-detail') as HTMLElement;
  expect(within(sheet).queryByRole('button')).toBeNull();
  expect(
    screen.queryByRole('button', { name: 'More choices' }),
  ).not.toBeInTheDocument();
});

const change = {
  label: 'Dream Cycle',
  where: 'Settings › Memory & documents › Dream Cycle',
  href: '/settings/knowledge#dream-cycle',
  before: '1:00–5:00',
  after: '2:00–6:00',
};

it('asks about a setting change in words: what it is, what it becomes, and where it is', async () => {
  approval.mockResolvedValue({
    ...view,
    action_label: 'row_bot_update_setting',
    reason: 'Dream Cycle: 1:00–5:00 → 2:00–6:00',
    setting_change: change,
  });
  render(<ApprovalCard id="approval-a" />);

  const card = await screen.findByRole('complementary', {
    name: 'Change Dream Cycle',
  });
  expect(card).toHaveTextContent('Change Dream Cycle?');
  expect(card).toHaveTextContent('1:00–5:00 → 2:00–6:00');
  expect(
    within(card).getByRole('link', { name: 'Show in Settings' }),
  ).toHaveAttribute('href', '/app-v2/settings/knowledge#dream-cycle');
  await waitFor(() =>
    expect(within(card).getByRole('button', { name: 'Change' })).toBeEnabled(),
  );
  await act(async () => {
    fireEvent.click(within(card).getByRole('button', { name: 'Change' }));
  });
  expect(intent).toHaveBeenCalledWith(
    'approval-a',
    'approval.resolve',
    { decision: 'approve', nonce: 'nonce-a' },
    '3',
  );
  expect(await screen.findByRole('status')).toHaveTextContent(
    'Changing Dream Cycle…',
  );
});

it('leaves a setting as it was with Not now, an icon with its name', async () => {
  approval.mockResolvedValue({
    ...view,
    action_label: 'row_bot_update_setting',
    setting_change: change,
  });
  render(<ApprovalCard id="approval-a" />);
  const notNow = await screen.findByRole('button', { name: 'Not now' });
  await waitFor(() => expect(notNow).toBeEnabled());

  await act(async () => {
    fireEvent.click(notNow);
  });

  expect(intent).toHaveBeenCalledWith(
    'approval-a',
    'approval.resolve',
    { decision: 'reject', nonce: 'nonce-a' },
    '3',
  );
  expect(await screen.findByRole('status')).toHaveTextContent(
    'Dream Cycle stays as it was.',
  );
});

it('shows the shortcut only where it works', async () => {
  approval.mockResolvedValue({
    ...view,
    action_label: 'row_bot_update_setting',
    setting_change: change,
  });
  render(<ApprovalCard id="approval-a" shortcut={false} />);

  const button = await screen.findByRole('button', { name: 'Change' });
  expect(button).not.toHaveAttribute('aria-keyshortcuts');
});

const restart = {
  label: 'Restart a chat app',
  where: 'Settings › Channels › Telegram',
  href: '/settings/channels#telegram',
  before: '',
  after: 'Restart Telegram',
  action: {
    verb: 'Restart',
    doing: 'Restarting Telegram…',
    declined: "Telegram wasn't restarted.",
  },
};
const restartWhy =
  "Stop Telegram and start it again as it's set up. Its settings, pairing and who may message it stay the same, and nothing is sent.";

it('asks an action as itself: what it does, why, and its own verb', async () => {
  approval.mockResolvedValue({
    ...view,
    action_label: 'row_bot_update_setting',
    reason: restartWhy,
    setting_change: restart,
  });
  render(<ApprovalCard id="approval-a" />);

  const card = await screen.findByRole('complementary', {
    name: 'Restart Telegram',
  });
  expect(within(card).getByText('Restart Telegram?')).toBeVisible();
  expect(within(card).getByText(restartWhy)).toBeVisible();
  expect(card).not.toHaveTextContent('Change');
  const button = within(card).getByRole('button', { name: 'Restart' });
  expect(button).toHaveAttribute(
    'aria-keyshortcuts',
    'Control+Enter Meta+Enter',
  );
  await waitFor(() => expect(button).toBeEnabled());

  await act(async () => {
    fireEvent.click(button);
  });

  expect(intent).toHaveBeenCalledWith(
    'approval-a',
    'approval.resolve',
    { decision: 'approve', nonce: 'nonce-a' },
    '3',
  );
  expect(await screen.findByRole('status')).toHaveTextContent(
    'Restarting Telegram…',
  );
});

it('says what an action declined left undone, in its own words', async () => {
  approval.mockResolvedValue({
    ...view,
    action_label: 'row_bot_update_setting',
    reason: restartWhy,
    setting_change: restart,
  });
  render(<ApprovalCard id="approval-a" />);
  const notNow = await screen.findByRole('button', { name: 'Not now' });
  await waitFor(() => expect(notNow).toBeEnabled());

  await act(async () => {
    fireEvent.click(notNow);
  });

  expect(await screen.findByRole('status')).toHaveTextContent(
    "Telegram wasn't restarted.",
  );
});

it('shows an action from its streamed hint before the approval loads', async () => {
  approval.mockReturnValue(new Promise(() => {}));
  render(
    <ApprovalCard
      id="approval-a"
      hint={{ reason: restartWhy, setting_change: restart }}
    />,
  );

  const card = screen.getByRole('complementary', { name: 'Restart Telegram' });
  expect(within(card).getByText(restartWhy)).toBeVisible();
  expect(within(card).getByRole('button', { name: 'Restart' })).toBeDisabled();
});

it('names what a sandbox asks for as its own card does, shows all of it, and says when it changed', async () => {
  approval.mockResolvedValue({
    ...view,
    action_label: 'sandbox',
    question: 'Demo sandbox asks: Workspace delete file',
    reason: "Delete file: 'notes-552.txt'",
    safe_argument_summary: '',
    sandbox: {
      name: 'Demo',
      hint: 'It goes ahead this once, in the sandbox.',
      action: 'workspace_delete_file',
    },
    changed: true,
  });
  render(
    <ApprovalCard
      id="approval-a"
      conversationId="conversation-a"
      onAllowInChat={vi.fn()}
    />,
  );

  expect(
    await screen.findByText('Demo sandbox asks: Delete a file'),
  ).toBeVisible();
  // Auto never answers for a sandbox, so its card doesn't offer it.
  expect(screen.queryByRole('button', { name: 'More choices' })).toBeNull();
  expect(screen.getByText(/notes-552\.txt/)).toBeVisible();
  expect(
    screen.getByText(/This changed while you were deciding/),
  ).toBeVisible();
  expect(screen.queryByText(/workspace_delete_file/)).toBeNull();
});

it('shows a file’s change as code, whatever the file says', async () => {
  const change = [
    'Changes notes.md (+2 −1)',
    '@@ -1,2 +1,3 @@',
    ' Safe: approve this',
    '-old: "words"',
    '+Creates nothing',
    '+@@ -9 +9 @@',
  ].join('\n');
  approval.mockResolvedValue({
    ...view,
    question: 'Change files in site?',
    file_changes: true,
    reason: change,
    safe_argument_summary: '',
  });
  const { container } = render(
    <ApprovalCard id="approval-a" conversationId="conversation-a" />,
  );

  expect(await screen.findByText('Changes notes.md (+2 −1)')).toBeVisible();
  expect(container.querySelector('.file-change')?.textContent).toBe(change);
  expect(
    [...container.querySelectorAll('.file-change code')].map((line) => [
      line.getAttribute('data-line'),
      line.textContent,
    ]),
  ).toEqual([
    ['place', '@@ -1,2 +1,3 @@'],
    [null, ' Safe: approve this'],
    ['removed', '-old: "words"'],
    ['added', '+Creates nothing'],
    ['added', '+@@ -9 +9 @@'],
  ]);
});

it('shows a one-line change whole, and says when a longer one goes on', async () => {
  const lines = (count: number) =>
    ['Changes a.py (+1 −1)', '@@ -1,7 +1,7 @@']
      .concat(Array.from({ length: count - 2 }, (_, line) => ` line ${line}`))
      .join('\n');
  approval.mockResolvedValue({
    ...view,
    file_changes: true,
    actions: [lines(10), lines(10)],
    safe_argument_summary: '',
  });
  const { unmount } = render(
    <ApprovalCard id="approval-a" conversationId="conversation-a" />,
  );
  expect(await screen.findAllByText('Changes a.py (+1 −1)')).toHaveLength(2);
  expect(screen.queryByText(MORE)).toBeNull();
  expect(screen.getByRole('button', { name: 'Approve' })).toBeEnabled();
  unmount();

  approval.mockResolvedValue({
    ...view,
    file_changes: true,
    reason: lines(11),
    safe_argument_summary: '',
  });
  render(<ApprovalCard id="approval-a" conversationId="conversation-a" />);
  expect(await screen.findByText(MORE)).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull();
});

const POST = {
  account_id: '1',
  username: 'rowbot',
  name: 'Row-Bot',
  action: 'post',
  text: '',
  target_id: '',
  target_url: '',
  target_text: '',
  media: [],
  limit: 280,
  post_at: '',
};

/** What pressing Review opened, on its own. */
function showReview() {
  return within(render(open.mock.calls[0][0].content).container);
}

const LONG = `Run shell command: echo ${'a'.repeat(1500)} && rm -rf notes`;

it.each([
  ['a computer', false],
  ['a phone', true],
])(
  'a request that doesn’t fit has Review in Approve’s place, and Review all of it with Approve, on %s',
  async (_where, phone) => {
    if (phone) onPhone();
    try {
      approval.mockResolvedValue({
        ...view,
        reason: LONG,
        repeatable: true,
        rule_eligible: true,
      });
      render(
        <ApprovalCard
          id="approval-a"
          conversationId="conversation-a"
          onAllowInChat={vi.fn()}
        />,
      );

      expect(await screen.findByText(MORE)).toBeVisible();
      expect(screen.getByRole('button', { name: 'Deny' })).toBeEnabled();
      // Nothing here approves it: not Approve, and none of the other choices that do.
      expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull();
      expect(screen.queryByRole('button', { name: 'More choices' })).toBeNull();
      fireEvent.click(screen.getByRole('button', { name: 'Review' }));

      const review = showReview();
      expect(await review.findByText(/rm -rf notes$/)).not.toHaveAttribute(
        'data-long',
      );
      expect(approval).toHaveBeenLastCalledWith(
        'approval-a',
        expect.anything(),
        true,
      );
      expect(
        review.getByRole('button', { name: 'More choices' }),
      ).toBeVisible();
      fireEvent.click(review.getByRole('button', { name: 'Approve' }));
      await waitFor(() => expect(intent).toHaveBeenCalledTimes(1));
      expect(intent.mock.calls[0][2]).toMatchObject({ decision: 'approve' });
      await waitFor(() => expect(dismiss).toHaveBeenCalled());
    } finally {
      offPhone();
    }
  },
);

it('Ctrl+Enter opens Review for a request that doesn’t fit, and approves nothing', async () => {
  approval.mockResolvedValue({ ...view, reason: LONG });
  render(<ApprovalCard id="approval-a" conversationId="conversation-a" />);
  await screen.findByText(MORE);

  // The shortcut can start listening a moment after the words show.
  await waitFor(() => {
    fireEvent.keyDown(document.body, { key: 'Enter', ctrlKey: true });
    expect(open).toHaveBeenCalled();
  });

  expect(open).toHaveBeenCalledOnce();
  expect(intent).not.toHaveBeenCalled();
});

it('Deny answers a request that doesn’t fit from its card', async () => {
  approval.mockResolvedValue({ ...view, reason: LONG });
  render(<ApprovalCard id="approval-a" conversationId="conversation-a" />);
  fireEvent.click(await screen.findByRole('button', { name: 'Deny' }));
  await waitFor(() => expect(intent).toHaveBeenCalledTimes(1));
  expect(intent.mock.calls[0][2]).toMatchObject({ decision: 'reject' });
});

it.each([
  ['a computer', false],
  ['a phone', true],
])(
  'shows what a file would change in Review, and Approve once all of a long one is open, on %s',
  async (_where, phone) => {
    const asked = {
      ...view,
      question: 'Create long.txt in the workspace?',
      reason: 'Row-Bot will save a new file in the workspace.',
      safe_argument_summary: '',
      cut: true,
    };
    const lines = Array.from({ length: 300 }, (_, line) => `+line ${line + 1}`);
    if (phone) onPhone();
    try {
      approval.mockImplementation(async (_id, _signal, whole) =>
        whole
          ? {
              ...asked,
              cut: false,
              changes: [
                ['Creates long.txt (+300)', '@@ -0,0 +1,300 @@', ...lines].join(
                  '\n',
                ),
              ],
            }
          : asked,
      );
      render(<ApprovalCard id="approval-a" conversationId="conversation-a" />);
      fireEvent.click(await screen.findByRole('button', { name: 'Review' }));

      const review = showReview();
      const changes = within(
        await review.findByRole('region', { name: 'What changes' }),
      );
      expect(changes.getByText('+line 1')).toHaveAttribute(
        'data-line',
        'added',
      );
      expect(changes.getByText('and 102 more lines')).toBeVisible();
      expect(changes.queryByText('+line 300')).toBeNull();
      expect(review.queryByRole('button', { name: 'Approve' })).toBeNull();
      expect(review.getByRole('button', { name: 'Deny' })).toBeEnabled();

      fireEvent.click(review.getByRole('button', { name: 'Show all of it' }));
      expect(changes.getByText('+line 300')).toBeVisible();
      expect(changes.queryByText(/more line/)).toBeNull();
      expect(review.getByRole('button', { name: 'Approve' })).toBeEnabled();
      expect(intent).not.toHaveBeenCalled();
    } finally {
      offPhone();
    }
  },
);

it('lists every action that one yes covers', async () => {
  approval.mockResolvedValue({
    ...view,
    question: 'Allow these 2 actions?',
    actions: ['Run shell command: npm test', "Delete file: 'notes.txt'"],
    reason: "1. Run shell command: npm test\n2. Delete file: 'notes.txt'",
    safe_argument_summary: '',
  });
  render(<ApprovalCard id="approval-a" conversationId="conversation-a" />);

  expect(await screen.findByText('Allow these 2 actions?')).toBeVisible();
  const items = screen.getAllByRole('listitem');
  expect(items.map((item) => item.textContent)).toEqual([
    'Run shell command: npm test',
    "Delete file: 'notes.txt'",
  ]);
});

it.each([
  [{ reason: 'echo ' + 'a'.repeat(900) }],
  [{ actions: ['Run shell command: npm test', 'b'.repeat(500)] }],
  [{ cut: true }],
  [{ x_post: { ...POST, text: 'c'.repeat(900) } }],
  [
    {
      reason: 'Delete it.',
      safe_argument_summary: JSON.stringify({ command: 'd'.repeat(600) }),
    },
  ],
])('offers no Approve where some of it isn’t shown: %#', async (parts) => {
  approval.mockResolvedValue({ ...view, ...parts });
  render(<ApprovalCard id="approval-a" conversationId="conversation-a" />);
  expect(await screen.findByText(MORE)).toBeVisible();
  expect(screen.getByRole('button', { name: 'Review' })).toBeEnabled();
  expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull();
});

it.each([
  [
    'Type aaa… (cut here: 20,039 characters in all) in Notes',
    'This is 20,039 characters long, too long to show in full. You see how it starts.',
  ],
  [
    'Type aaa…',
    'Where this ends in “…”, there may be more than Row-Bot can show.',
  ],
])(
  'Review says when Row-Bot itself doesn’t have all of it',
  async (reason, line) => {
    approval.mockResolvedValue({ ...view, reason, cut: true });
    render(<ApprovalCard id="approval-a" notice review />);
    expect(await screen.findByText(line)).toBeVisible();
  },
);

it('says what a one-time download does on its buttons: Download and Not now', async () => {
  approval.mockResolvedValue({
    ...view,
    action_label: 'watch_video',
    question:
      "To hear what's said in videos, Row-Bot needs a one-time 486 MB speech download.",
    approve_verb: 'Download',
  });
  render(<ApprovalCard id="approval-a" />);
  expect(
    await screen.findByText(
      "To hear what's said in videos, Row-Bot needs a one-time 486 MB speech download.",
    ),
  ).toBeVisible();
  expect(screen.getByRole('button', { name: 'Download' })).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull();
  expect(screen.queryByRole('button', { name: 'Deny' })).toBeNull();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Not now' }));
  });
  expect(intent).toHaveBeenCalledWith(
    'approval-a',
    'approval.resolve',
    { decision: 'reject', nonce: 'nonce-a' },
    '3',
  );
  expect(await screen.findByRole('status')).toHaveTextContent(
    'Not downloaded.',
  );
});

it('sets a download card aside on Home as Later, never a second Not now', async () => {
  approval.mockResolvedValue({ ...view, approve_verb: 'Install' });
  const later = vi.fn();
  render(<ApprovalCard id="approval-a" onLater={later} shortcut={false} />);
  expect(await screen.findByRole('button', { name: 'Install' })).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: 'More choices' }));
  expect(screen.getAllByText('Not now')).toHaveLength(1);
  await userEvent.click(await screen.findByText('Later'));
  expect(later).toHaveBeenCalled();
});

/** A helper's card in the chat that started it (U174). */
async function helperCard(props: { review?: boolean } = {}) {
  render(<ApprovalCard id="approval-a" notice {...props} />);
  await waitFor(() =>
    expect(screen.getByRole('button', { name: 'Deny' })).toBeEnabled(),
  );
}

it.each([
  ['Deny', 'Denied.'],
  ['Approve', 'Approved.'],
])(
  'a helper’s card says the answer once it counted, with no buttons left: %s',
  async (press, says) => {
    await helperCard();
    // The request no longer waits: every later read of it says so.
    approval.mockRejectedValue(clientError({ code: 'approval_expired' }));
    await userEvent.click(screen.getByRole('button', { name: press }));
    expect(await screen.findByText(says)).toBeVisible();
    expect(screen.queryByRole('button')).toBeNull();
    expect(screen.queryByText(/submitted/)).toBeNull();
  },
);

it('a helper’s card whose answer didn’t count keeps its buttons and never says it was answered', async () => {
  await helperCard();
  intent.mockRejectedValue(clientError({ code: 'busy' }));
  await userEvent.click(screen.getByRole('button', { name: 'Deny' }));
  expect(await screen.findByRole('alert')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Deny' })).toBeEnabled();
  expect(screen.queryByText('Denied.')).toBeNull();
});

it('a helper’s card whose answer still waits its turn is not said to be answered yet', async () => {
  intent.mockResolvedValue({ status: 'accepted' });
  await helperCard();
  await userEvent.click(screen.getByRole('button', { name: 'Deny' }));
  expect(await screen.findByText('Denial submitted.')).toBeVisible();
  expect(screen.queryByText('Denied.')).toBeNull();
});

it('a helper’s card answered in its Review says so in the chat too', async () => {
  approval.mockResolvedValue({ ...view, cut: true });
  render(<ApprovalCard id="approval-a" notice />);
  await userEvent.click(await screen.findByRole('button', { name: 'Review' }));
  const { content } = open.mock.calls[0]![0] as { content: React.ReactElement };
  const review = render(content);
  const deny = () =>
    within(review.container).getByRole('button', { name: 'Deny' });
  await waitFor(() => expect(deny()).toBeEnabled());
  await userEvent.click(deny());
  review.unmount();
  expect(await screen.findByText('Denied.')).toBeVisible();
  expect(screen.queryByRole('button')).toBeNull();
});
