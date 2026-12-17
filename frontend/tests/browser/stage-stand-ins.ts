import type { Page } from '@playwright/test';

/**
 * Busy, real-looking apps under Buddy's stage for its screens (1440×900):
 * a budget sheet, Outlook and a settings page, drawn with their controls at
 * the storyboards' places (fake-driver PLACES), so every mark lands on the
 * thing it is about. Pictures only: nothing here is an app.
 */
export type StandIn = 'sheet' | 'outlook' | 'reply' | 'settings';

const MONTHS = [
  'January',
  'February',
  'March',
  'April',
  'May',
  'June',
  'July',
  'August',
  'September',
  'October',
  'November',
  'December',
];
const INCOME = [
  4820, 4650, 5120, 4980, 5340, 5210, 4870, 5060, 5490, 5280, 5130, 6020,
];
const COSTS = [
  3910, 3725, 4180, 3990, 4260, 4105, 3880, 4020, 4310, 4175, 4090, 4870,
];
const money = (value: number) => value.toLocaleString('en-GB');

function sheet(dark: boolean): string {
  const grid = dark ? '#3a404a' : '#e1e4e8';
  const head = dark ? '#2b3039' : '#f3f4f6';
  const cells: string[] = [];
  const cell = (col: number, row: number, text: string, extra = '') => {
    const x = 159 + col * 110;
    const y = 200 + (row - 1) * 24;
    cells.push(
      `<div style="position:absolute;left:${x}px;top:${y}px;width:${col === 7 ? 79 : 110}px;height:24px;border-right:1px solid ${grid};border-bottom:1px solid ${grid};padding:0 8px;line-height:24px;font-size:13px;white-space:nowrap;overflow:hidden;${extra}">${text}</div>`,
    );
  };
  for (let row = 1; row <= 24; row += 1) {
    cells.push(
      `<div style="position:absolute;left:115px;top:${200 + (row - 1) * 24}px;width:44px;height:24px;background:${head};border-right:1px solid ${grid};border-bottom:1px solid ${grid};text-align:center;line-height:24px;font-size:12px;opacity:.75">${row}</div>`,
    );
    for (let col = 0; col < 8; col += 1) cell(col, row, '');
  }
  'ABCDEFGH'
    .split('')
    .forEach((letter, col) =>
      cells.push(
        `<div style="position:absolute;left:${159 + col * 110}px;top:176px;width:${col === 7 ? 79 : 110}px;height:24px;background:${head};border-right:1px solid ${grid};border-bottom:1px solid ${grid};text-align:center;line-height:24px;font-size:12px;${letter === 'D' ? 'font-weight:600' : 'opacity:.75'}">${letter}</div>`,
      ),
    );
  const right = 'text-align:right;font-variant-numeric:tabular-nums;';
  ['Month', 'Income', 'Costs', 'Net', 'Note'].forEach((text, col) =>
    cell(col, 1, text, `font-weight:600;${col && col < 4 ? right : ''}`),
  );
  MONTHS.forEach((month, index) => {
    const row = index + 2;
    cell(0, row, month);
    cell(1, row, money(INCOME[index]), right);
    cell(2, row, money(COSTS[index]), right);
    cell(3, row, money(INCOME[index] - COSTS[index]), right);
  });
  cell(4, 13, 'Bonus month', 'opacity:.7');
  const sum = (values: number[], upTo = 12) =>
    values.slice(0, upTo).reduce((total, value) => total + value, 0);
  cell(0, 14, 'Total', 'font-weight:600');
  cell(1, 14, money(sum(INCOME)), `${right}font-weight:600`);
  cell(2, 14, money(sum(COSTS)), `${right}font-weight:600`);
  cell(
    3,
    14,
    money(sum(INCOME, 11) - sum(COSTS, 11)),
    `${right}font-weight:600`,
  );
  return `
    <div class="si-title" style="background:#107c41;color:#fff">
      <b style="margin-right:10px">X</b>Budget.xlsx – Excel
    </div>
    <div style="position:absolute;left:115px;top:144px;width:893px;height:32px;border-bottom:1px solid ${grid};display:flex;align-items:center;gap:10px;padding:0 10px;font-size:13px">
      <span style="width:60px;border:1px solid ${grid};padding:2px 6px;border-radius:3px">D14</span>
      <i style="opacity:.6">fx</i><span>=SUM(D2:D12)</span>
    </div>
    ${cells.join('')}`;
}

const SENDERS = [
  [
    'Leah Ortiz',
    'Re: Friday planning',
    'Friday works, I booked the room for 10:00 and…',
    '09:42',
    true,
  ],
  [
    'Payroll',
    'December payroll run',
    'The December run closes Thursday. No action…',
    '08:15',
    true,
  ],
  [
    'GitHub',
    '[row-bot] CI passed on main',
    'All checks have passed for 6ec3af9…',
    'Mon',
    false,
  ],
  [
    'Sam Patel (Contoso)',
    'SOW for January',
    'Could you send the signed SOW by Monday so…',
    'Mon',
    true,
  ],
  [
    'Calendar',
    'Reminder: Design review',
    'Tomorrow 14:00 – 15:00, Room 4B',
    'Sun',
    false,
  ],
  [
    'Priya N.',
    'Photos from the offsite',
    "Here are the photos I promised, there's a…",
    'Sat',
    false,
  ],
  [
    'Travel desk',
    'Your booking is confirmed',
    'Booking ref 7HQ2K. Check-in opens 24h…',
    'Fri',
    false,
  ],
  [
    'Newsletter',
    'This week in design systems',
    'Tokens, theming and the cost of a…',
    'Fri',
    false,
  ],
  [
    'Facilities',
    'Heating maintenance',
    'The 3rd floor heating will be off on…',
    'Thu',
    false,
  ],
] as const;

function outlook(dark: boolean, reply: boolean): string {
  const line = dark ? '#3a404a' : '#e1e4e8';
  const muted = dark ? '#9aa4b2' : '#5f6b7a';
  const rows = SENDERS.map(
    ([from, subject, preview, time, unread], index) => `
      <div style="position:absolute;left:275px;top:${180 + index * 64}px;width:320px;height:64px;box-sizing:border-box;border-bottom:1px solid ${line};padding:8px 12px 0 ${unread ? 13 : 16}px;${unread ? 'border-left:3px solid #0f6cbd;' : ''}${index === 0 ? `background:${dark ? '#24364d' : '#e8f1fb'};` : ''}font-size:13px">
        <div style="display:flex;justify-content:space-between"><span style="${unread ? 'font-weight:700' : ''}">${from}</span><span style="color:${muted};font-size:12px">${time}</span></div>
        <div style="${unread ? 'color:#0f6cbd;font-weight:600' : ''};white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${subject}</div>
        <div style="color:${muted};font-size:12px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${preview}</div>
      </div>`,
  ).join('');
  const folders = [
    'Inbox 3',
    'Drafts 1',
    'Sent Items',
    'Archive',
    'Deleted Items',
    'Junk Email',
    'Conversation History',
  ]
    .map(
      (name, index) =>
        `<div style="padding:7px 16px;font-size:13px;${index === 0 ? `font-weight:600;background:${dark ? '#2b3039' : '#eef0f3'}` : ''}">${name}</div>`,
    )
    .join('');
  const pane = reply
    ? `
      <div style="position:absolute;left:611px;top:192px;width:76px;height:32px;border-radius:4px;background:#0f6cbd;color:#fff;font-size:14px;font-weight:600;display:grid;place-items:center">Send</div>
      <div style="position:absolute;left:697px;top:192px;width:76px;height:32px;border-radius:4px;border:1px solid ${line};font-size:14px;display:grid;place-items:center">Discard</div>
      <div style="position:absolute;left:611px;top:240px;width:381px;font-size:13px;line-height:30px">
        <div style="border-bottom:1px solid ${line}"><span style="color:${muted}">To&nbsp;&nbsp;</span>Leah Ortiz</div>
        <div style="border-bottom:1px solid ${line}"><span style="color:${muted}">Subject&nbsp;&nbsp;</span>Re: Friday planning</div>
        <p style="line-height:20px;margin-top:14px">Hi Leah,<br><br>Friday at 10:00 works for me. I'll bring the Q4 numbers and the draft plan so we can go through them together.<br><br>Thanks for booking the room!</p>
        <p style="line-height:20px;color:${muted};border-top:1px solid ${line};padding-top:10px;margin-top:18px"><b>From:</b> Leah Ortiz<br><b>Sent:</b> Monday 09:42<br>Friday works, I booked the room for 10:00 and asked for a screen.</p>
      </div>`
    : `
      <div style="position:absolute;left:615px;top:196px;width:370px;font-size:13px;line-height:20px">
        <div style="font-size:18px;font-weight:600;margin-bottom:10px">Re: Friday planning</div>
        <div><b>Leah Ortiz</b> <span style="color:${muted}">· Today 09:42</span></div>
        <p style="margin-top:14px">Hi,<br><br>Friday works, I booked the room for 10:00 and asked for a screen. Can you bring the Q4 numbers?<br><br>Leah</p>
      </div>`;
  return `
    <div class="si-title" style="background:#0f6cbd;color:#fff">Inbox – Outlook</div>
    <div style="position:absolute;left:115px;top:144px;width:893px;height:36px;border-bottom:1px solid ${line};display:flex;align-items:center;gap:18px;padding:0 16px;font-size:13px">
      <span style="background:#0f6cbd;color:#fff;padding:4px 10px;border-radius:4px">New mail</span><span>Delete</span><span>Archive</span><span>Reply</span><span>Reply all</span><span>Forward</span>
    </div>
    <div style="position:absolute;left:115px;top:180px;width:160px;height:594px;border-right:1px solid ${line};padding-top:6px">${folders}</div>
    <div style="position:absolute;left:595px;top:180px;width:1px;height:594px;background:${line}"></div>
    ${rows}${pane}`;
}

function settings(dark: boolean): string {
  const line = dark ? '#3a404a' : '#e1e4e8';
  const muted = dark ? '#9aa4b2' : '#5f6b7a';
  const items = [
    'Profile',
    'Account',
    'Appearance',
    'Notifications',
    'Privacy',
    'Billing',
    'Connected apps',
  ]
    .map(
      (name, index) =>
        `<div style="position:absolute;left:139px;top:${216 + index * 36}px;width:184px;height:32px;border-radius:6px;padding-left:12px;line-height:32px;font-size:14px">${name}</div>`,
    )
    .join('');
  const theme = (
    name: string,
    x: number,
    selected: boolean,
    swatch: string,
    bar: string,
  ) => `
    <div style="position:absolute;left:${x}px;top:296px;width:160px;height:110px;box-sizing:border-box;border-radius:10px;border:${selected ? '2px solid #2563eb' : `1px solid ${line}`};padding:10px">
      <div style="height:56px;border-radius:6px;background:${swatch};border:1px solid ${line};padding:8px"><div style="height:8px;width:70%;border-radius:4px;background:${bar}"></div><div style="height:8px;width:45%;margin-top:6px;border-radius:4px;background:${bar};opacity:.6"></div></div>
      <div style="margin-top:10px;font-size:13px;font-weight:600">${name}</div>
    </div>`;
  return `
    <div class="si-title" style="background:${dark ? '#202124' : '#dfe3e8'};height:32px;padding-left:12px">
      <span style="background:${dark ? '#35363a' : '#fff'};padding:5px 14px;border-radius:8px 8px 0 0;font-size:12px">Settings · Account</span>
    </div>
    <div style="position:absolute;left:115px;top:140px;width:893px;height:40px;border-bottom:1px solid ${line};display:flex;align-items:center;padding:0 12px;gap:12px;font-size:13px;background:${dark ? '#35363a' : '#fff'}">
      <span style="opacity:.6">←  →  ⟳</span>
      <span style="flex:1;border-radius:999px;padding:6px 14px;background:${dark ? '#202124' : '#f1f3f4'}">https://account.example.com/settings/appearance</span>
    </div>
    <div style="position:absolute;left:131px;top:188px;font-size:12px;font-weight:600;color:${muted};padding-left:20px">SETTINGS</div>
    ${items}
    <div style="position:absolute;left:347px;top:188px;width:1px;height:580px;background:${line}"></div>
    <div style="position:absolute;left:363px;top:200px;font-size:24px;font-weight:700">Appearance</div>
    <div style="position:absolute;left:363px;top:236px;font-size:14px;color:${muted}">Choose how the site looks to you.</div>
    <div style="position:absolute;left:363px;top:270px;font-size:14px;font-weight:600">Theme</div>
    ${theme('Light', 363, true, '#ffffff', '#c9d1db')}
    ${theme('Dark', 539, false, '#1f2329', '#4a5260')}
    ${theme('System', 715, false, 'linear-gradient(90deg,#fff 50%,#1f2329 50%)', '#8a94a3')}
    <div style="position:absolute;left:363px;top:440px;font-size:14px;font-weight:600">Font size</div>
    <div style="position:absolute;left:363px;top:466px;width:220px;height:34px;border:1px solid ${line};border-radius:6px;line-height:34px;padding-left:12px;font-size:14px">Medium (default)  ▾</div>
    <div style="position:absolute;left:363px;top:530px;font-size:14px;font-weight:600">Motion</div>
    <div style="position:absolute;left:363px;top:556px;font-size:14px">Reduce motion <span style="display:inline-block;width:34px;height:18px;border-radius:9px;background:${line};vertical-align:-4px;margin-left:12px"></span></div>`;
}

/** Draw a stand-in app under the stage, and a desktop behind it. */
export async function standIn(
  page: Page,
  kind: StandIn,
  mode: 'light' | 'dark',
) {
  const dark = mode === 'dark';
  const html =
    kind === 'sheet'
      ? sheet(dark)
      : kind === 'settings'
        ? settings(dark)
        : outlook(dark, kind === 'reply');
  await page.addStyleTag({
    content: `
      html[data-surface] { background: ${dark ? 'linear-gradient(135deg,#1b2333,#2c2140)' : 'linear-gradient(135deg,#bcd0ea,#e4d3ec)'} !important; }
      .review-app { position: fixed; left: 115px; top: 108px; width: 893px; height: 666px; border-radius: 10px;
        background: ${dark ? '#1f232a' : '#fff'}; color: ${dark ? '#e6e9ee' : '#1f2328'};
        box-shadow: 0 18px 50px rgb(0 0 0 / .35); overflow: hidden; z-index: -1;
        font-family: 'Segoe UI', system-ui, sans-serif; }
      .review-app > * { margin: 0; }
      .review-app .si-title { position: absolute; left: 115px; top: 108px; width: 893px; height: 36px;
        box-sizing: border-box; display: flex; align-items: center; padding-left: 14px; font-size: 13px; }`,
  });
  await page.evaluate((content) => {
    const app = document.createElement('div');
    app.className = 'review-app';
    // Children are placed in display pixels: the window's own box starts at its corner.
    app.innerHTML = `<div style="position:absolute;left:-115px;top:-108px;width:1440px;height:900px">${content}</div>`;
    document.body.prepend(app);
  }, html);
}
