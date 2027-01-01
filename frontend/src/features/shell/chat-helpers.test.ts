import { describe, expect, it } from 'vitest';
import type {
  EventRecord,
  ModelChoice,
  TranscriptRow,
  TranscriptTraceGroup,
} from '../../api/types';
import { chartLayout, figureTable } from './chart-embed';
import {
  groupModels,
  matchesModel,
  modelRefName,
  splitModelLabel,
} from './model-choices';
import {
  languageForFile,
  languageLabel,
  resolveLanguage,
} from './syntax-languages';
import {
  activityLabel,
  approvalAction,
  approvalQuestion,
  formatElapsed,
  imperative,
  keyArgument,
  plainApprovalReason,
  stepVerb,
  summarizeActivity,
} from './tool-activity';
import {
  browserOffers,
  buildTranscript,
  finishedLiveSteps,
  liveMedia,
  liveTurn,
  settleFinishedSteps,
} from './transcript-model';
import { cardKey, liveCards } from './TranscriptCards';
import { stoppedMarker } from './TranscriptMessage';
import { turnError } from './turn-errors';

function trace(
  name: string,
  status: TranscriptTraceGroup['status'] = 'succeeded',
  extra: Partial<TranscriptTraceGroup['items'][number]> = {},
): TranscriptTraceGroup {
  return {
    group_id: `group-${name}`,
    name,
    kind: 'generic',
    group_order: 0,
    status,
    counts: { [status]: 1 },
    items: [
      {
        item_id: `item-${name}`,
        group_id: `group-${name}`,
        call_id: `call-${name}`,
        call_order: 0,
        group_order: 0,
        canonical_name: name,
        group_name: name,
        group_kind: 'generic',
        status,
        safe_summary: '',
        summary_truncated: false,
        ...extra,
      },
    ],
  };
}

describe('tool activity', () => {
  it('speaks human verbs for running, finished and failed steps', () => {
    expect(stepVerb('web_search', 'pending')).toBe('Searching the web');
    expect(stepVerb('duckduckgo_search', 'succeeded')).toBe('Searched the web');
    expect(stepVerb('watch_video', 'pending')).toBe('Watching a video');
    expect(stepVerb('watch_video', 'succeeded')).toBe('Watched a video');
    expect(stepVerb('row_bot_docs', 'succeeded')).toBe('Read the guides');
    expect(stepVerb('row_bot_reject_proposal', 'succeeded')).toBe(
      'Turned down a proposed change',
    );
    expect(stepVerb('row_bot_verify_proposal', 'pending')).toBe(
      'Confirming a change worked',
    );
    expect(stepVerb('developer_preview_patch', 'succeeded')).toBe(
      'Checked a patch',
    );
    expect(stepVerb('wikipedia', 'pending')).toBe('Searching Wikipedia');
    // Failed or denied steps never read as done.
    expect(stepVerb('read_file', 'failed')).toBe("Couldn't read a file");
    // Cut off while it ran: neither done nor failed.
    expect(stepVerb('send_gmail_message', 'uncertain')).toBe(
      'Sending an email · may have gone through',
    );
    expect(
      stepVerb('mcp_post_send', 'uncertain', {
        name: 'Post',
        tool: 'Send parcel',
      }),
    ).toBe('Send parcel · may have gone through');
    expect(stepVerb('workspace_file_delete', 'cancelled')).toBe(
      "Didn't delete a file",
    );
    expect(stepVerb('send_gmail_message', 'blocked')).toBe(
      "Didn't send an email",
    );
    expect(stepVerb('frobnicate_widget', 'failed')).toBe(
      'Frobnicate widget failed',
    );
    expect(stepVerb('frobnicate_widget', 'cancelled')).toBe(
      'Frobnicate widget skipped',
    );
    expect(stepVerb('developer_commit_changes', 'succeeded')).toBe(
      'Committed changes',
    );
    expect(stepVerb('get_current_datetime', 'succeeded')).toBe(
      'Checked the time',
    );
    // Unknown tools fall back to sentence case, never snake_case.
    expect(stepVerb('frobnicate_widget', 'succeeded')).toBe(
      'Frobnicate widget',
    );
    expect(stepVerb('frobnicate_widget', 'pending')).toBe(
      'Running frobnicate widget',
    );
    // Live steps may carry a display label with an emoji.
    expect(stepVerb('🖥️ shell', 'pending')).toBe('Running a command');
    expect(stepVerb('🧩 frobnicate', 'succeeded')).toBe('Frobnicate');
    expect(stepVerb('workspace_write_file', 'succeeded')).toBe('Wrote a file');
    expect(stepVerb('workspace_edit_file', 'succeeded')).toBe('Edited a file');
    expect(stepVerb('create_code_folder', 'pending')).toBe(
      'Creating a code folder',
    );
    expect(stepVerb('create_design', 'succeeded')).toBe('Created a design');
    expect(stepVerb('request_connection', 'blocked')).toBe(
      "Didn't ask to connect",
    );
    expect(stepVerb('use_code_folder', 'pending')).toBe(
      'Opening a code folder',
    );
    expect(stepVerb('use_code_folder', 'cancelled')).toBe(
      "Didn't open a code folder",
    );
    expect(stepVerb('clone_repository', 'succeeded')).toBe(
      'Cloned a repository',
    );
    expect(stepVerb('clone_repository', 'failed')).toBe(
      "Couldn't clone a repository",
    );
    expect(stepVerb('row_bot_update_setting', 'pending')).toBe(
      'Changing a setting',
    );
    expect(stepVerb('workspace_list_directory', 'pending')).toBe(
      'Listing files',
    );
    expect(stepVerb('workspace_find', 'succeeded')).toBe('Looked for files');
  });

  it('asks approval questions in the imperative', () => {
    expect(imperative('Sending an email')).toBe('Send an email');
    expect(imperative('Running a command')).toBe('Run a command');
    expect(imperative('Committing changes')).toBe('Commit changes');
    expect(imperative('Saving a memory')).toBe('Save a memory');
    expect(imperative('Scrolling')).toBe('Scroll');
    expect(approvalQuestion('send_gmail_message')).toBe('Send an email?');
    // A tool this doesn't know is never said to only check the email or the calendar.
    expect(approvalQuestion('send_email')).toBe('Allow Send email?');
    expect(approvalAction('delete_calendar_series')).toBe(
      'Delete calendar series',
    );
    expect(approvalAction('get_gmail_thread')).toBe('Check email');
    expect(approvalQuestion('fixture_action')).toBe('Allow Fixture action?');
    expect(approvalQuestion('developer_create_pull_request')).toBe(
      'Open a pull request?',
    );
    expect(approvalQuestion('developer_import_sandbox_changes')).toBe(
      'Apply the container changes?',
    );
    // F10: never "Allow Row bot apply proposal?".
    expect(approvalQuestion('row_bot_apply_proposal')).toBe(
      'Apply a proposed change?',
    );
    // An app's tool reads as a verb only when its title begins with one.
    const app = { item_id: 'mcp:x', name: 'GitHub', icon: 'letter:G' };
    expect(approvalQuestion('mcp_x', { ...app, tool: 'Get commit' })).toBe(
      'Allow GitHub to get a commit?',
    );
    expect(approvalQuestion('mcp_x', { ...app, tool: 'List commits' })).toBe(
      'Allow GitHub to list commits?',
    );
    expect(approvalQuestion('mcp_x', { ...app, tool: 'Get data' })).toBe(
      'Allow GitHub to get data?',
    );
    expect(
      approvalQuestion('mcp_x', { ...app, tool: 'Add issue comment' }),
    ).toBe('Allow GitHub to add issue comment?');
    // The server names an app tool's app; one it can't reads in words, never "MCP" or its raw name, and
    // never guesses an app (two connections can make one name) (B388).
    expect(
      approvalQuestion('mcp_stripe_create_product', {
        ...app,
        name: 'Stripe',
        tool: 'Create product',
      }),
    ).toBe('Allow Stripe to create a product?');
    expect(approvalQuestion('mcp_stripe_create_product')).toBe(
      'Allow “Stripe create product”?',
    );
    expect(approvalAction('mcp_stripe_create_product')).toBe(
      'Stripe create product',
    );
    // Its step row too, never "Running MCP stripe create product" (B391).
    expect(stepVerb('mcp_stripe_create_product', 'pending')).toBe(
      'Running stripe create product',
    );
    expect(stepVerb('mcp_stripe_create_product', 'failed')).toBe(
      'Stripe create product failed',
    );
    expect(
      approvalQuestion('mcp_x', { ...app, name: 'Counter', tool: 'Counter' }),
    ).toBe('Allow Counter to use “Counter”?');
    // A verb by itself doesn't say what: the action is named, as a sentence.
    expect(
      approvalQuestion('mcp_redis_set', {
        name: 'Redis',
        tool: 'Set',
      }),
    ).toBe('Allow Redis to use “Set”?');
    expect(approvalQuestion('tracker_delete')).toBe('Delete tracker entries?');
    expect(approvalQuestion('task_delete')).toBe('Delete a workflow?');
    expect(approvalAction('workspace_file_delete')).toBe('Delete a file');
    expect(approvalAction('fixture_action')).toBe('Fixture action');
  });

  it("reads the agent's approval line in plain words (U22)", () => {
    expect(plainApprovalReason("Delete file: file_path='notes.txt'")).toBe(
      'Delete file: notes.txt',
    );
    expect(
      plainApprovalReason(
        "Move / rename file: source='a.txt', destination=\"it's b.txt\"",
      ),
    ).toBe("Move / rename file: source a.txt · destination it's b.txt");
    // A list the agent wrote in words, and a yes/no option.
    expect(
      plainApprovalReason(
        "Save orders: orders='sku A1, qty 2; sku B2, qty 1', rush=True",
      ),
    ).toBe('Save orders: orders sku A1, qty 2; sku B2, qty 1 · rush yes');
    expect(plainApprovalReason('Delete task: 🗓️ Weekly brief')).toBe(
      'Delete task: 🗓️ Weekly brief',
    );
    expect(plainApprovalReason('Delete a file in the workspace.')).toBe(
      'Delete a file in the workspace.',
    );
    // A cut-off or unusual argument list is shown as it is.
    expect(plainApprovalReason("Send email: to='a@b.c', body='Hello…")).toBe(
      "Send email: to='a@b.c', body='Hello…",
    );
  });

  it('shows the one argument that matters, bounded and without markup', () => {
    expect(keyArgument('{"query": "local models", "max": 3}')).toBe(
      '“local models”',
    );
    expect(keyArgument('{"url": "https://www.example.test/docs/page"}')).toBe(
      'example.test/docs/page',
    );
    expect(keyArgument('{"path": "src/app.ts", "limit": 3}')).toBe(
      'src/app.ts',
    );
    expect(keyArgument('{"limit": 3, "offset": 1}')).toBe('');
    // A setting is named in words, not by its ID (F5).
    expect(keyArgument('{"setting": "tool_toggle"}')).toBe('Tools');
    expect(keyArgument('{"setting": "image_gen_model"}')).toBe('Image model');
    expect(keyArgument('plain bounded input')).toBe('plain bounded input');
    expect(keyArgument(`"${'x'.repeat(300)}"`)).toHaveLength(140);
    expect(keyArgument(undefined)).toBe('');
  });

  it('summarises a turn in one line with distinct glyphs and failures', () => {
    const summary = summarizeActivity([
      trace('web_search'),
      trace('read_url'),
      trace('read_file', 'failed'),
    ]);
    expect(activityLabel(summary)).toBe('Used 3 tools · 1 failed');
    expect(
      activityLabel(
        summarizeActivity([
          trace('read_file', 'failed'),
          trace('file_delete', 'cancelled'),
        ]),
      ),
    ).toBe('Used 2 tools · 1 failed · 1 skipped');
    expect(
      activityLabel(summarizeActivity([trace('file_delete', 'cancelled')])),
    ).toBe('1 tool skipped');
    expect(
      activityLabel(
        summarizeActivity([
          trace('read_file', 'failed'),
          trace('send_gmail_message', 'uncertain'),
        ]),
      ),
    ).toBe('Used 2 tools · 1 failed · 1 may have gone through');
    expect(summary.icons).toHaveLength(2);
    expect(summary.current).toBeNull();
    const running = summarizeActivity([trace('web_search', 'pending')]);
    expect(running.pending).toBe(1);
    expect(running.current?.canonical_name).toBe('web_search');
    expect(activityLabel(summarizeActivity([trace('calculate')]))).toBe(
      'Used 1 tool',
    );
  });

  it('formats durations compactly', () => {
    expect(formatElapsed(820)).toBe('0.8s');
    expect(formatElapsed(8400)).toBe('8.4s');
    expect(formatElapsed(42_000)).toBe('42s');
    expect(formatElapsed(72_000)).toBe('1m 12s');
    expect(formatElapsed(59_600)).toBe('1m');
    expect(formatElapsed(419_600)).toBe('7m');
    expect(formatElapsed(-1)).toBe('');
  });
});

describe('transcript model', () => {
  const user = (id: string, text = 'Question'): TranscriptRow => ({
    id,
    message_id: id,
    role: 'user',
    blocks: [{ type: 'text', text }],
  });
  const assistant = (
    id: string,
    text: string,
    traces: TranscriptTraceGroup[] = [],
  ): TranscriptRow => ({
    id,
    message_id: id,
    role: 'assistant',
    blocks: text ? [{ type: 'text', text }] : [],
    traces,
  });

  it('merges tool-only rows into one activity row and hoists media once (B22)', () => {
    const image = trace('generate_image', 'succeeded', {
      safe_input: '{"prompt": "a lighthouse at dusk"}',
      specialization: {
        kind: 'media',
        media_kind: 'image',
        media: [{ media_ref: 'media-a', mime_type: 'image/png' }],
      },
    });
    const items = buildTranscript([
      user('u1'),
      assistant('a1', '', [trace('web_search')]),
      assistant('a2', '', [image]),
      {
        id: 'tool-1',
        role: 'tool',
        trace_parent_id: 'a2',
        blocks: [
          {
            id: 'chart-1',
            type: 'chart',
            figure_json: '{"data":[],"layout":{}}',
            text: 'Chart',
          },
        ],
      },
      assistant('a3', 'Here is the lighthouse.'),
    ]);
    expect(items.map((item) => item.row.id)).toEqual(['u1', 'a1', 'a3']);
    expect(items[1].traces).toHaveLength(2);
    expect(items[1].media).toEqual([
      {
        reference: 'media-a',
        mime: 'image/png',
        caption: 'a lighthouse at dusk',
      },
    ]);
    expect(items[1].embeds).toHaveLength(1);
    expect(items[2].media).toEqual([]);
  });

  it('offers the browser pane once per reply that used it, at its last row (U16)', () => {
    const browser = (name: string) => ({
      ...trace(name),
      kind: 'browser' as const,
    });
    const items = buildTranscript([
      user('u1'),
      assistant('a1', 'Opening the page.', [browser('Browser Navigate')]),
      assistant('a2', 'Clicking through.', [browser('Browser Click')]),
      assistant('a3', 'Here it is.'),
      user('u2'),
      assistant('a4', 'No browser this time.', [trace('web_search')]),
      user('u3'),
      assistant('a5', 'Back to it.', [browser('Browser Navigate')]),
    ]);
    expect(
      items
        .filter((_, index) => browserOffers(items)[index])
        .map((item) => item.row.id),
    ).toEqual(['a2', 'a5']);
  });

  it('keeps text rows separate and skips empty assistant rows', () => {
    const items = buildTranscript([
      user('u1'),
      assistant('a1', 'I will check.', [trace('read_file')]),
      assistant('a2', ''),
      assistant('a3', 'Done.'),
    ]);
    expect(items.map((item) => item.row.id)).toEqual(['u1', 'a1', 'a3']);
  });

  it('shows live media only until a settled row renders it', () => {
    const record = (ref: string) =>
      ({
        cursor: '1',
        event: {
          type: 'media.available',
          event_id: ref,
          payload: { media_ref: ref, mime_type: 'image/png' },
        },
      }) as unknown as EventRecord;
    expect(
      liveMedia([record('a'), record('b'), record('b')], new Set(['a'])),
    ).toEqual([{ reference: 'b', mime: 'image/png' }]);
  });

  it('says that a step was refused as soon as the live turn says so (U69)', () => {
    const event = (state: string, more: object) =>
      ({
        cursor: '2',
        event: {
          type: 'tool.activity',
          event_id: state,
          payload: {
            state,
            tool_call_id: 'call-developer_write_file',
            tool_name: 'developer_write_file',
            ...more,
          },
        },
      }) as unknown as EventRecord;
    const done = event('tool_done', {
      status: 'blocked',
      refused: 'block',
      safe_summary:
        "Nothing was changed: this chat is on Block, so it can't change files.",
    });
    const said = "Didn't write a file · this chat is on Block";
    // Its saved row still waits…
    const saved = settleFinishedSteps(
      [
        user('u1'),
        assistant('a1', '', [trace('developer_write_file', 'pending')]),
      ],
      finishedLiveSteps([done]),
    );
    expect(activityLabel(summarizeActivity(saved[1].traces!))).toBe(said);
    // …or there is none yet.
    expect(activityLabel(summarizeActivity(liveTurn([], [done]).all))).toBe(
      said,
    );
  });

  it('settles a question answered in the live turn in its own row, before the reply (N4)', () => {
    const answered = {
      kind: 'question_answered',
      outcome: 'answered',
      answers: [{ header: 'Beta timing', answer: 'Beta.1 now' }],
    } as const;
    const done = {
      cursor: '2',
      event: {
        type: 'tool.activity',
        event_id: 'done',
        payload: {
          state: 'tool_done',
          tool_call_id: 'call-ask_person',
          tool_name: 'ask_person',
          status: 'succeeded',
          safe_summary: 'You chose: Beta.1 now',
          specialization: answered,
        },
      },
    } as unknown as EventRecord;
    const rows = [
      user('u1'),
      assistant('a1', '', [trace('ask_person', 'pending')]),
    ];
    const finished = finishedLiveSteps([done]);
    const items = buildTranscript(settleFinishedSteps(rows, finished));
    const step = items[1].traces[0].items[0];
    expect(step.status).toBe('succeeded');
    expect(activityLabel(summarizeActivity(items[1].traces))).toBe(
      'Asked you a question',
    );
    expect(items[1].cards.map(cardKey)).toEqual(['answer:call-ask_person']);
    // The live copy after the reply gives way to the one in place.
    expect(liveCards([done], new Set(items[1].cards.map(cardKey)))).toEqual([]);
    // Nothing finished live: the saved rows are used as they are.
    expect(settleFinishedSteps(rows, new Map())).toBe(rows);
  });

  it('turns the runtime stop marker into a chip label', () => {
    const stopped = stoppedMarker([
      {
        id: 'block-1',
        type: 'markdown',
        text: 'Partial answer.\n\n⏹️ *[Stopped]*',
      },
    ]);
    expect(stopped.label).toBe('Stopped');
    expect(stopped.blocks).toEqual([
      { id: 'block-1', type: 'markdown', text: 'Partial answer.' },
    ]);
    expect(
      stoppedMarker([{ type: 'text', text: '*[Browser task stopped]*' }]),
    ).toEqual({ blocks: [], label: 'Browser task stopped' });
    expect(stoppedMarker([{ type: 'text', text: 'Ordinary.' }]).label).toBe('');
  });
});

describe('runtime error rows', () => {
  it('reads the cause and next steps from the runtime wording', () => {
    expect(
      turnError(
        '⚠️ An error occurred: ⚠️ Billing limit reached — please review your plan at the provider dashboard.',
      ),
    ).toEqual({
      cause: 'Billing limit reached',
      detail: 'Please review your plan at the provider dashboard.',
      actions: ['model', 'providers'],
    });
    expect(
      turnError('⚠️ Rate limit reached — please wait a moment and try again.')
        ?.actions,
    ).toEqual(['retry', 'model']);
    expect(
      turnError(
        '⚠️ qwen via Local does not support tool calling — switch to a compatible model in Settings → Models.',
      )?.actions,
    ).toEqual(['model']);
    // The main model and the backup model both failed (#140).
    expect(
      turnError(
        '⚠️ Neither qwen3:8b nor GPT-5 mini answered — Request timed out.',
      ),
    ).toEqual({
      cause: 'Neither qwen3:8b nor GPT-5 mini answered',
      detail: 'Request timed out.',
      actions: ['retry', 'model'],
    });
  });

  it('leaves ordinary answers that mention warnings alone', () => {
    expect(turnError('Billing limit reached for your plan.')).toBeNull();
    expect(
      turnError('⚠️ Heads up: this is a long answer.\n\nWith paragraphs.'),
    ).toBeNull();
    expect(turnError('⚠️ Remember to back up first.')).toBeNull();
  });
});

describe('model choices', () => {
  const model = (
    provider: string,
    ref: string,
    label: string,
    available = true,
  ): ModelChoice => ({
    provider_id: provider,
    model_ref: ref,
    label,
    available,
    execution_location: provider === 'ollama' ? 'local' : 'cloud',
  });

  it('groups by provider with connected providers first', () => {
    const groups = groupModels([
      model('openrouter', 'or/a', 'Kimi K3 - OpenRouter', false),
      model('ollama', 'ollama/qwen', 'qwen3.8:27b - Ollama Local'),
      model('anthropic', 'a/opus', 'Claude Opus - Anthropic API'),
      model('ollama', 'ollama/llama', 'llama4 - Ollama Local'),
    ]);
    expect(groups.map((group) => [group.label, group.connected])).toEqual([
      ['Ollama Local', true],
      ['Anthropic API', true],
      ['OpenRouter', false],
    ]);
    expect(groups.map((group) => group.local)).toEqual([true, false, false]);
    expect(groups[0].models).toHaveLength(2);
  });

  it('splits labels, names bare references and matches every search term', () => {
    expect(splitModelLabel('Z.ai: GLM 5.2 - OpenRouter')).toEqual({
      name: 'Z.ai: GLM 5.2',
      provider: 'OpenRouter',
    });
    expect(splitModelLabel('solo')).toEqual({ name: 'solo', provider: '' });
    expect(modelRefName('model:ollama:qwen3.8:27b')).toBe('qwen3.8:27b');
    expect(modelRefName('fixture/legacy')).toBe('fixture/legacy');
    const qwen = model('ollama', 'ollama/qwen', 'qwen3.8:27b - Ollama Local');
    expect(matchesModel(qwen, 'qwen local')).toBe(true);
    expect(matchesModel(qwen, 'qwen cloud')).toBe(false);
  });
});

describe('chart embeds', () => {
  it("replaces the tool's template with the app's tokens and drops the duplicated title", () => {
    const styles = {
      getPropertyValue: (name: string) =>
        ({
          '--text-secondary': '#aaa',
          '--chart-series-1': '#111',
          '--chart-series-4': '#444',
        })[name] ?? '',
    } as CSSStyleDeclaration;
    const layout = chartLayout(
      {
        title: { text: 'Revenue' },
        template: { layout: { paper_bgcolor: '#000' } },
        xaxis: { title: 'Month' },
      },
      styles,
    );
    expect(layout.title).toBeUndefined();
    expect(layout.paper_bgcolor).toBe('rgba(0,0,0,0)');
    expect(layout.xaxis).toEqual({ title: 'Month' });
    const template = layout.template as {
      layout: { colorway: string[]; font: { color: string } };
    };
    expect(template.layout.colorway.slice(0, 2)).toEqual(['#111', '#444']);
    expect(template.layout.font.color).toBe('#aaa');
  });

  it('turns traces into one table with a shared x column', () => {
    expect(
      figureTable([
        { name: 'Revenue', x: ['Jan', 'Feb'], y: [120, 135] },
        { name: 'Costs', x: ['Jan', 'Feb'], y: [80, 82.25] },
      ]),
    ).toEqual({
      headers: ['', 'Revenue', 'Costs'],
      rows: [
        ['Jan', '120', '80'],
        ['Feb', '135', '82.25'],
      ],
    });
    expect(
      figureTable([{ labels: ['A', 'B'], values: [1, 2], name: 'Share' }]),
    ).toEqual({
      headers: ['Label', 'Share'],
      rows: [
        ['A', '1'],
        ['B', '2'],
      ],
    });
    expect(figureTable([{ type: 'scatter3d' }])).toBeNull();
  });
});

describe('fence languages', () => {
  it('resolves aliases to bundled grammars and labels them', () => {
    expect(resolveLanguage('ts')).toBe('typescript');
    expect(resolveLanguage('Bash')).toBe('shellscript');
    expect(resolveLanguage('python {title="x"}')).toBe('python');
    expect(resolveLanguage('cobol')).toBeNull();
    expect(languageLabel('ts')).toBe('TypeScript');
    expect(languageLabel('cobol')).toBe('cobol');
    expect(languageLabel('')).toBe('Plain text');
    expect(languageForFile('notes.PY', 'text/plain')).toBe('py');
    expect(languageForFile('data', 'application/json')).toBe('json');
    expect(languageForFile('log.txt', 'text/plain')).toBe('');
  });
});
