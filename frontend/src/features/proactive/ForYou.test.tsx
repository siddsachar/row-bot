import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it } from 'vitest';
import ForYou from './ForYou';
import { OverlayProvider } from '../../ui/overlays';
import { detail, draft, fakeIO, moment, settings } from './test-data';

const now = new Date(2026, 10, 16, 9, 30);
const at = (hour: number, minute = 0) =>
  new Date(2026, 10, 16, hour, minute).toISOString();

function show(io: ReturnType<typeof fakeIO>, today: React.ReactNode[] = []) {
  return render(
    <MemoryRouter>
      <ForYou
        io={io}
        now={now}
        today={today}
        footer="12 memories saved this week"
      />
    </MemoryRouter>,
  );
}

beforeEach(() => {
  // The introduction was answered on this device.
  window.localStorage.setItem('row-bot:proactive-introduced:v1', '1');
});

describe('Home › For you', () => {
  it('groups moments as Now, Later today and Ready when you are, and ends', async () => {
    show(
      fakeIO({
        moments: [
          moment({
            moment_id: '0000000000000001',
            kind: 'meeting_prep',
            title: 'Design review with Priya and Tom',
            // Made on this test's morning, never the real clock's: on 16 November
            // itself a real "an hour ago" came after the moment was due.
            created_at: at(8, 30),
            due_at: at(9, 40),
            actions: [{ id: 'open_brief', label: 'Open brief' }],
          }),
          moment({
            moment_id: '0000000000000002',
            kind: 'change',
            title: '1:1 with Ana moved to 15:30',
            created_at: at(8, 30),
            due_at: at(15, 30),
            actions: [],
            prepared_ref: '',
          }),
          moment({ moment_id: '0000000000000003' }),
        ],
      }),
      [<li key="run">Weekly report runs at 17:00</li>],
    );
    const now = await screen.findByRole('group', { name: 'Now' });
    expect(
      within(now).getByText('Design review with Priya and Tom'),
    ).toBeVisible();
    const later = screen.getByRole('group', { name: 'Later today' });
    expect(
      within(later).getByText('1:1 with Ana moved to 15:30'),
    ).toBeVisible();
    // Today's fact rows join Later today.
    expect(
      within(later).getByText('Weekly report runs at 17:00'),
    ).toBeVisible();
    const ready = screen.getByRole('group', { name: 'Ready when you are' });
    expect(within(ready).getByText(/No reply from Priya/)).toBeVisible();
    expect(within(ready).getByText('Reply drafted, not sent')).toBeVisible();
    expect(screen.getByText('That’s everything for today.')).toBeVisible();
    expect(screen.getByText('12 memories saved this week')).toBeVisible();
  });

  it('puts fact rows on a later day under that day, between Later today and Ready when you are', async () => {
    render(
      <MemoryRouter>
        <ForYou
          io={fakeIO({ moments: [moment({ moment_id: '0000000000000003' })] })}
          now={now}
          today={[<li key="run">Weekly report runs at 17:00</li>]}
          ahead={[
            {
              at: new Date(2026, 10, 19, 9, 0),
              row: <li key="thu">Invoices run at 09:00</li>,
            },
            {
              at: new Date(2026, 10, 17, 8, 0),
              row: <li key="tue">Weekday plan runs at 08:00</li>,
            },
          ]}
        />
      </MemoryRouter>,
    );
    const tomorrow = await screen.findByRole('group', { name: 'Tomorrow' });
    expect(
      within(tomorrow).getByText('Weekday plan runs at 08:00'),
    ).toBeVisible();
    const thursday = screen.getByRole('group', { name: 'Thursday' });
    expect(within(thursday).getByText('Invoices run at 09:00')).toBeVisible();
    const later = screen.getByRole('group', { name: 'Later today' });
    expect(within(later).queryByText(/Weekday plan/)).not.toBeInTheDocument();
    expect(
      screen
        .getAllByRole('group')
        .map((group) => group.getAttribute('aria-labelledby'))
        .map((id) => document.getElementById(id ?? '')?.textContent),
    ).toEqual(['Later today', 'Tomorrow', 'Thursday', 'Ready when you are']);
  });

  it('lets expired moments leave quietly, and renders nothing on a day with nothing', async () => {
    const io = fakeIO({
      moments: [moment({ expires_at: at(9, 0) })],
    });
    const { container } = show(io);
    await waitFor(() => expect(io.settings).toHaveBeenCalled());
    await waitFor(() =>
      expect(container.querySelector('#for-you')).not.toBeInTheDocument(),
    );
    expect(screen.queryByText(/No reply from Priya/)).not.toBeInTheDocument();
  });

  it('shows the morning brief first, its lines in plain words, and ends once', async () => {
    show(
      fakeIO({
        moments: [
          moment({
            moment_id: '0000000000000009',
            kind: 'brief',
            title: 'Good morning. 3 meetings, 2 follow-ups.',
            body: '- **Calendar and deadlines:** 10:00 Design review\n- Priya hasn’t replied, see [the thread](https://mail.example.test/t/1)\nThat’s everything for today.',
            actions: [],
            prepared_ref: '',
          }),
        ],
      }),
    );
    const brief = await screen.findByRole('region', {
      name: 'Good morning. 3 meetings, 2 follow-ups.',
    });
    const [calendar, reply] = within(brief).getAllByRole('listitem');
    // Bold reads as bold, never as asterisks.
    expect(within(calendar).getByText('Calendar and deadlines:').tagName).toBe(
      'STRONG',
    );
    expect(calendar).toHaveTextContent(
      /^Calendar and deadlines: 10:00 Design review$/,
    );
    expect(brief).not.toHaveTextContent('*');
    // A link stays words in the card: nothing here leaves Home.
    expect(reply).toHaveTextContent('Priya hasn’t replied, see the thread');
    expect(within(brief).queryByRole('link')).toBeNull();
    // "That's everything for today." once, where For you ends.
    expect(screen.getAllByText(/That’s everything for today/)).toHaveLength(1);
    expect(within(brief).queryByText(/That’s everything for today/)).toBeNull();
  });

  it('shows a brief written in plain sentences, and says when nothing needs the person (U100)', async () => {
    const brief = (id: string, title: string, body: string) =>
      moment({
        moment_id: id,
        kind: 'brief',
        title,
        body,
        actions: [],
        prepared_ref: '',
      });
    show(
      fakeIO({
        moments: [
          brief(
            '0000000000000009',
            'Your morning brief',
            "Tom’s birthday is on **Friday**, and nothing else needs you.\n\nThat's everything for today.",
          ),
        ],
      }),
    );
    const card = await screen.findByRole('region', {
      name: 'Your morning brief',
    });
    expect(within(card).getAllByRole('listitem')).toHaveLength(1);
    expect(card).toHaveTextContent(
      /Tom’s birthday is on Friday, and nothing else needs you\.$/,
    );
  });

  it('says so when the brief found nothing', async () => {
    show(
      fakeIO({
        moments: [
          moment({
            kind: 'brief',
            title: 'Your morning brief',
            body: "That's everything for today.",
            actions: [],
            prepared_ref: '',
          }),
        ],
      }),
    );
    const card = await screen.findByRole('region', {
      name: 'Your morning brief',
    });
    expect(card).toHaveTextContent('Nothing needs you today.');
  });

  it('says when the date is, never when its reminder was due, also after Not now (U98)', async () => {
    const birthday = (id: string, title: string, fields: object) =>
      moment({
        moment_id: id,
        kind: 'date',
        title,
        actions: [{ id: 'open_source', label: 'Open memory' }],
        prepared_ref: '',
        ...fields,
      });
    show(
      fakeIO({
        moments: [
          birthday('0000000000000011', 'Tom’s birthday', {
            due_at: at(9, 31), // Made just now, on a clock a little ahead.
            starts_at: new Date(2026, 10, 19, 12).toISOString(),
          }),
          birthday('0000000000000012', 'Mum’s birthday', {
            due_at: at(12, 30), // Not now: three hours on.
            starts_at: new Date(2026, 10, 17, 12).toISOString(),
          }),
          birthday('0000000000000013', 'Our anniversary', {
            starts_at: new Date(2026, 10, 16, 12).toISOString(),
          }),
          moment({
            moment_id: '0000000000000014',
            title: 'Reply to Sam',
            created_at: at(8, 30),
            due_at: at(12, 30), // Not now, and no time of its own.
          }),
        ],
      }),
    );
    const row = (name: RegExp) => screen.findByRole('button', { name });
    expect(await row(/^Tom’s birthday\. /)).toHaveAccessibleName(/in 3 days/);
    expect(await row(/^Mum’s birthday\. /)).toHaveAccessibleName(/tomorrow/);
    expect(await row(/^Our anniversary\. /)).toHaveAccessibleName(/today/);
    expect(await row(/^Reply to Sam\. /)).toHaveAccessibleName(/1 hour ago/);
  });

  it('the row does the primary action and reports it', async () => {
    const io = fakeIO({
      moments: [
        moment({
          kind: 'change',
          actions: [{ id: 'open_fix', label: 'Sign in' }],
          prepared_ref: '',
          title: 'Gmail needs you to sign in again.',
        }),
      ],
    });
    show(io);
    await userEvent.click(
      await screen.findByRole('button', {
        name: /Gmail needs you to sign in again.*Sign in/,
      }),
    );
    expect(io.feedback).toHaveBeenCalledWith('0123456789abcdef', {
      action: 'act',
      action_id: 'open_fix',
    });
  });

  it('settles a moment once its draft shows, and the draft stays when the list goes', async () => {
    const io = fakeIO({ moments: [moment()] });
    let show!: () => void;
    io.draft.mockReturnValueOnce(
      new Promise((resolve) => {
        show = () => resolve(draft());
      }),
    );
    // As the server does: a settled moment is gone from the list.
    io.feedback.mockImplementation(async (id: string) => {
      io.moments.mockResolvedValue({ schema_version: 1, items: [] });
      return detail(moment({ moment_id: id, state: 'acted' }));
    });
    const { container } = render(
      <MemoryRouter>
        <ForYou io={io} now={now} waitingOnly />
      </MemoryRouter>,
    );
    await userEvent.click(
      await screen.findByRole('button', { name: /^No reply from Priya Shah/ }),
    );
    expect(await screen.findByText('Opening the draft')).toBeInTheDocument();
    expect(io.feedback).not.toHaveBeenCalled();

    show();
    const text = await screen.findByLabelText('Reply text');
    await waitFor(() =>
      expect(io.feedback).toHaveBeenCalledExactlyOnceWith('0123456789abcdef', {
        action: 'act',
        action_id: 'open_draft',
      }),
    );
    await waitFor(() =>
      expect(container.querySelector('#for-you')).not.toBeInTheDocument(),
    );
    expect(text).toBeInTheDocument();
  });

  it('keeps the moment of a draft that can’t open, and says why', async () => {
    const io = fakeIO({ moments: [moment()] });
    io.draft.mockRejectedValue({ code: 'not_found' });
    show(io);
    await userEvent.click(
      await screen.findByRole('button', { name: /^No reply from Priya Shah/ }),
    );
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'That is no longer available.',
    );
    expect(io.feedback).not.toHaveBeenCalled();
  });

  it('is only what waits on a phone, and nothing at all when nothing does', async () => {
    window.localStorage.removeItem('row-bot:proactive-introduced:v1');
    const phone = (io: ReturnType<typeof fakeIO>) =>
      render(
        <MemoryRouter>
          <ForYou
            io={io}
            now={now}
            waitingOnly
            today={[<li key="run">Weekly report runs at 17:00</li>]}
            footer="12 memories saved this week"
          />
        </MemoryRouter>,
      );
    const { unmount } = phone(
      fakeIO({
        moments: [
          moment({ moment_id: '0000000000000001', group: 'later_today' }),
          moment({
            moment_id: '0000000000000002',
            title: 'Design review with Tom',
            group: 'now',
          }),
        ],
        drafts: [draft()],
      }),
    );
    const list = await screen.findByRole('region', { name: 'For you' });
    // One list, soonest first.
    expect(
      within(list)
        .getAllByRole('listitem')
        .map((row) => row.getAttribute('data-moment')),
    ).toEqual(['0000000000000002', '0000000000000001']);
    expect(
      await within(list).findByRole('button', { name: /^Drafts/ }),
    ).toBeVisible();
    expect(within(list).queryByRole('group')).toBeNull();
    for (const words of [
      /Later today/,
      /Weekly report/,
      /That’s everything/,
      /12 memories/,
      /Row-Bot can speak first/,
    ])
      expect(screen.queryByText(words)).toBeNull();
    unmount();

    const quiet = fakeIO({ moments: [] });
    const { container } = phone(quiet);
    await waitFor(() => expect(quiet.settings).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
  });

  it('goes to the list from its address, or says that nothing waits', async () => {
    const at = (io: ReturnType<typeof fakeIO>) =>
      render(
        <OverlayProvider>
          <MemoryRouter initialEntries={['/?tab=overview#for-you']}>
            <ForYou io={io} now={now} waitingOnly />
          </MemoryRouter>
        </OverlayProvider>,
      );
    const { unmount } = at(fakeIO({ moments: [moment()] }));
    await waitFor(() =>
      expect(screen.getByRole('heading', { name: 'For you' })).toHaveFocus(),
    );
    expect(screen.queryByText('Nothing is waiting for you now.')).toBeNull();
    unmount();

    at(fakeIO({ moments: [] }));
    expect(
      (await screen.findAllByText('Nothing is waiting for you now.'))[0],
    ).toBeInTheDocument();
  });

  it('stays away while Proactive is off (Home keeps Today)', async () => {
    const io = fakeIO({
      moments: [moment()],
      settings: settings({ level: 'off' }),
    });
    const { container } = show(io);
    await waitFor(() => expect(io.settings).toHaveBeenCalled());
    expect(container.querySelector('#for-you')).not.toBeInTheDocument();
  });

  it('keeps each moment in the group the server decided, whatever its times say', async () => {
    show(
      fakeIO({
        moments: [
          // Carried in the brief and due later today: the server says Later today.
          moment({
            moment_id: '0000000000000004',
            title: 'Send Ana the deck',
            surface: '',
            due_at: at(9, 45),
            group: 'later_today',
          }),
          moment({
            moment_id: '0000000000000005',
            kind: 'meeting_prep',
            title: 'Design review',
            urgency: 'urgent',
            starts_at: at(9, 40),
            group: 'now',
            actions: [{ id: 'open_brief', label: 'Open brief' }],
          }),
        ],
      }),
    );
    const later = await screen.findByRole('group', { name: 'Later today' });
    expect(within(later).getByText('Send Ana the deck')).toBeVisible();
    const soon = screen.getByRole('group', { name: 'Now' });
    // The meeting's own start is its time: "in 10 minutes", in the row and,
    // for a narrow Home, under the title with what was prepared.
    const row = within(soon).getByRole('button', { name: /^Design review. / });
    expect(row).toHaveAccessibleName(/in 10 min/);
    expect(row.querySelector('.overview-row-meta')).toHaveTextContent(
      /Brief ready · in 10 min/,
    );
  });

  it('introduces itself once per person: the server remembers, on any device', async () => {
    window.localStorage.removeItem('row-bot:proactive-introduced:v1');
    const io = fakeIO({
      moments: [],
      settings: settings({ introduced: true }),
    });
    show(io);
    await waitFor(() => expect(io.settings).toHaveBeenCalled());
    expect(
      screen.queryByRole('region', { name: 'Row-Bot can speak first' }),
    ).not.toBeInTheDocument();

    const fresh = fakeIO({ moments: [] });
    window.localStorage.removeItem('row-bot:proactive-introduced:v1');
    const { unmount } = show(fresh);
    const intro = await screen.findByRole('region', {
      name: 'Row-Bot can speak first',
    });
    await userEvent.click(within(intro).getByRole('button', { name: 'Done' }));
    expect(fresh.changeSettings).toHaveBeenCalledWith({ introduced: true });
    unmount();
  });

  it('tells the server when the introduction was answered here before it kept that', async () => {
    const io = fakeIO({
      moments: [],
      settings: settings({ introduced: false }),
    });
    show(io);
    await waitFor(() =>
      expect(io.changeSettings).toHaveBeenCalledWith({ introduced: true }),
    );
  });

  it('waits while another first-run note is on Home, then introduces itself', async () => {
    window.localStorage.removeItem('row-bot:proactive-introduced:v1');
    const io = fakeIO({ moments: [] });
    const page = (introWaits: boolean) => (
      <MemoryRouter>
        <ForYou io={io} now={now} introWaits={introWaits} />
      </MemoryRouter>
    );
    const { rerender } = render(page(true));
    await waitFor(() => expect(io.settings).toHaveBeenCalled());
    expect(
      screen.queryByRole('region', { name: 'Row-Bot can speak first' }),
    ).not.toBeInTheDocument();

    rerender(page(false));
    expect(
      await screen.findByRole('region', { name: 'Row-Bot can speak first' }),
    ).toBeVisible();
  });

  it('introduces itself once, with the level and the privacy line', async () => {
    window.localStorage.removeItem('row-bot:proactive-introduced:v1');
    const io = fakeIO({ moments: [] });
    show(io);
    const intro = await screen.findByRole('region', {
      name: 'Row-Bot can speak first',
    });
    expect(
      within(intro).getByText(/short summaries go to your main model/),
    ).toBeVisible();
    await userEvent.click(
      within(intro).getByRole('radio', { name: 'Balanced' }),
    );
    expect(io.changeSettings).toHaveBeenCalledWith({ level: 'balanced' });
    await userEvent.click(within(intro).getByRole('button', { name: 'Done' }));
    expect(
      screen.queryByRole('region', { name: 'Row-Bot can speak first' }),
    ).not.toBeInTheDocument();
    expect(window.localStorage.getItem('row-bot:proactive-introduced:v1')).toBe(
      '1',
    );
  });
});
