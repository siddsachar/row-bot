import {
  Bot,
  BadgeCheck,
  BookOpen,
  Brain,
  Calculator,
  Calendar,
  Camera,
  ChartColumn,
  Clapperboard,
  Clock,
  CloudSun,
  Cpu,
  FilePen,
  FileText,
  Folder,
  FolderCode,
  GitBranch,
  GitPullRequest,
  Globe,
  Image,
  LayoutTemplate,
  Mail,
  MessageCircleQuestion,
  MessageSquareShare,
  MessagesSquare,
  Monitor,
  MousePointerClick,
  Palette,
  Plug,
  Scissors,
  Search,
  Send,
  Smartphone,
  Terminal,
  Trash2,
  Video,
  Wrench,
  Zap,
  type LucideIcon,
  PackageOpen,
  Upload,
  Download,
} from 'lucide-react';
import type {
  TranscriptTraceGroup,
  TranscriptTraceItem,
} from '../../api/types';
import { humanizeToken } from '../../ui/format';

/** Public trace status, as the server reports it. */
export type StepStatus = TranscriptTraceItem['status'];

type Verb = {
  /** Past tense, shown once the step has finished. */
  done: string;
  /** Present participle, shown while the step runs ("Searching the web"). */
  running: string;
  icon: LucideIcon;
};

const verb = (done: string, running: string, icon: LucideIcon): Verb => ({
  done,
  running,
  icon,
});

// Exact tool names first; prefix and pattern rules below cover families.
const EXACT: Record<string, Verb> = {
  read_url: verb('Read page', 'Reading page', Globe),
  // Each says what it does, so an approval does too ("Delete tracker entries?", not "Update notes?").
  tracker_log: verb('Logged to a tracker', 'Logging to a tracker', ChartColumn),
  tracker_query: verb('Read a tracker', 'Reading a tracker', ChartColumn),
  tracker_delete: verb(
    'Deleted tracker entries',
    'Deleting tracker entries',
    ChartColumn,
  ),
  task_create: verb('Created a workflow', 'Creating a workflow', Zap),
  task_update: verb('Changed a workflow', 'Changing a workflow', Zap),
  task_delete: verb('Deleted a workflow', 'Deleting a workflow', Zap),
  task_run_now: verb('Ran a workflow', 'Running a workflow', Zap),
  task_list: verb('Listed workflows', 'Listing workflows', Zap),
  browser_navigate: verb('Opened page', 'Opening page', Globe),
  browser_click: verb('Clicked in the browser', 'Clicking', MousePointerClick),
  browser_type: verb('Typed in the browser', 'Typing', MousePointerClick),
  browser_select: verb(
    'Chose an option',
    'Choosing an option',
    MousePointerClick,
  ),
  browser_press: verb('Pressed a key', 'Pressing a key', MousePointerClick),
  browser_mouse: verb('Used the mouse', 'Using the mouse', MousePointerClick),
  browser_scroll: verb('Scrolled the page', 'Scrolling', MousePointerClick),
  browser_wait_for: verb('Read the page', 'Reading the page', Globe),
  browser_extract: verb('Read the page', 'Reading the page', Globe),
  browser_tabs: verb('Used the tabs', 'Using the tabs', Globe),
  browser_upload: verb('Uploaded a file', 'Uploading a file', Upload),
  browser_download: verb('Downloaded a file', 'Downloading a file', Download),
  browser_screenshot: verb('Took a screenshot', 'Taking a screenshot', Camera),
  browser_viewport: verb(
    'Changed the page size',
    'Changing the page size',
    Smartphone,
  ),
  browser_record: verb('Recorded the browser', 'Recording the browser', Video),
  computer: verb('Used the computer', 'Using the computer', Monitor),
  // A turn's computer steps, grouped ("Computer activity").
  computer_activity: verb('Used the computer', 'Using the computer', Monitor),
  computer_record: verb('Recorded the screen', 'Recording the screen', Video),
  // Conversations from before 5.3.
  computer_use: verb('Used the computer', 'Using the computer', Monitor),
  wikipedia: verb('Searched Wikipedia', 'Searching Wikipedia', BookOpen),
  arxiv: verb('Searched arXiv', 'Searching arXiv', BookOpen),
  youtube_search: verb('Searched YouTube', 'Searching YouTube', Clapperboard),
  youtube_transcript: verb(
    'Read video transcript',
    'Reading video transcript',
    Clapperboard,
  ),
  calculate: verb('Calculated', 'Calculating', Calculator),
  wolfram_alpha: verb(
    'Asked Wolfram Alpha',
    'Asking Wolfram Alpha',
    Calculator,
  ),
  get_current_datetime: verb('Checked the time', 'Checking the time', Clock),
  // weather reads by its days (the server names it as the tool it replaced); bare, before its arguments.
  weather: verb('Checked the weather', 'Checking the weather', CloudSun),
  get_current_weather: verb(
    'Checked the weather',
    'Checking the weather',
    CloudSun,
  ),
  get_weather_forecast: verb(
    'Checked the forecast',
    'Checking the forecast',
    CloudSun,
  ),
  get_system_info: verb('Checked the system', 'Checking the system', Cpu),
  row_bot_status: verb(
    'Checked Row-Bot status',
    'Checking Row-Bot status',
    Cpu,
  ),
  // row_bot_status 'docs' (the server names it so), and the guides tool before it.
  row_bot_docs: verb('Read the guides', 'Reading the guides', BookOpen),
  row_bot_update_setting: verb('Changed a setting', 'Changing a setting', Cpu),
  // row_bot_proposal reads by its action (the server names it as the tool it replaced).
  row_bot_apply_proposal: verb(
    'Applied a proposed change',
    'Applying a proposed change',
    Cpu,
  ),
  row_bot_reject_proposal: verb(
    'Turned down a proposed change',
    'Turning down a proposed change',
    Cpu,
  ),
  row_bot_verify_proposal: verb(
    'Confirmed a change worked',
    'Confirming a change worked',
    Cpu,
  ),
  generate_image: verb('Generated an image', 'Generating an image', Image),
  edit_image: verb('Edited an image', 'Editing an image', Image),
  analyze_image: verb('Looked at an image', 'Looking at an image', Image),
  animate_image: verb('Animated an image', 'Animating an image', Clapperboard),
  generate_video: verb('Generated a video', 'Generating a video', Clapperboard),
  edit_video: verb('Edited a video', 'Editing a video', Scissors),
  watch_video: verb('Watched a video', 'Watching a video', Clapperboard),
  video: verb('Worked on a video', 'Working on a video', Clapperboard),
  send_file: verb('Sent files', 'Sending files', Send),
  present: verb('Presented the result', 'Presenting the result', BadgeCheck),
  create_chart: verb('Created a chart', 'Creating a chart', ChartColumn),
  create_design: verb('Created a design', 'Creating a design', Palette),
  create_code_folder: verb(
    'Created a code folder',
    'Creating a code folder',
    FolderCode,
  ),
  use_code_folder: verb(
    'Opened a code folder',
    'Opening a code folder',
    Folder,
  ),
  clone_repository: verb(
    'Cloned a repository',
    'Cloning a repository',
    GitBranch,
  ),
  // code_folder reads by its action (the server names it as the tool it replaced); this is its fallback.
  code_folder: verb('Used a code folder', 'Using a code folder', FolderCode),
  request_connection: verb('Asked to connect', 'Asking to connect', Plug),
  suggest_apps: verb('Suggested apps', 'Looking for apps', Plug),
  ask_person: verb(
    'Asked you a question',
    'Waiting for your answer',
    MessageCircleQuestion,
  ),
  export_to_pdf: verb('Exported a PDF', 'Exporting a PDF', FileText),
  page_create: verb('Wrote a page', 'Writing a page', LayoutTemplate),
  page_update: verb('Changed a page', 'Changing a page', LayoutTemplate),
  page_read: verb('Read a page', 'Reading a page', LayoutTemplate),
  save_memory: verb('Saved a memory', 'Saving a memory', Brain),
  documents: verb(
    'Looked in your documents',
    'Looking in your documents',
    FileText,
  ),
  search_memory: verb('Searched memory', 'Searching memory', Brain),
  update_memory: verb('Updated a memory', 'Updating a memory', Brain),
  media_delete: verb('Deleted a file', 'Deleting a file', Trash2),
  delete_memory: verb('Deleted a memory', 'Deleting a memory', Brain),
  link_memories: verb('Linked memories', 'Linking memories', Brain),
  list_memories: verb('Listed memories', 'Listing memories', Brain),
  explore_connections: verb(
    'Explored connections',
    'Exploring connections',
    Brain,
  ),
  search_conversations: verb(
    'Searched conversations',
    'Searching conversations',
    MessagesSquare,
  ),
  list_conversations: verb(
    'Listed conversations',
    'Listing conversations',
    MessagesSquare,
  ),
  send_gmail_message: verb('Sent an email', 'Sending an email', Mail),
  create_gmail_draft: verb('Drafted an email', 'Drafting an email', Mail),
  search_gmail: verb('Searched email', 'Searching email', Mail),
  drive_search_files: verb('Searched Drive', 'Searching Drive', Folder),
  drive_read_file: verb('Read a Drive file', 'Reading a Drive file', FileText),
  drive_create_file: verb('Added a Drive file', 'Adding a Drive file', FilePen),
  drive_share_file: verb('Shared a Drive file', 'Sharing a Drive file', Send),
  drive_trash_file: verb('Binned a Drive file', 'Binning a Drive file', Folder),
  docs_read: verb('Read a document', 'Reading a document', FileText),
  docs_append_text: verb(
    'Added to a document',
    'Adding to a document',
    FilePen,
  ),
  docs_replace_text: verb('Edited a document', 'Editing a document', FilePen),
  sheets_get_values: verb(
    'Read a spreadsheet',
    'Reading a spreadsheet',
    ChartColumn,
  ),
  sheets_update_values: verb(
    'Changed a spreadsheet',
    'Changing a spreadsheet',
    ChartColumn,
  ),
  sheets_append_rows: verb(
    'Added spreadsheet rows',
    'Adding spreadsheet rows',
    ChartColumn,
  ),
  tasks_list: verb('Checked tasks', 'Checking tasks', BadgeCheck),
  tasks_list_lists: verb(
    'Checked task lists',
    'Checking task lists',
    BadgeCheck,
  ),
  tasks_create: verb('Added a task', 'Adding a task', BadgeCheck),
  tasks_complete: verb('Completed a task', 'Completing a task', BadgeCheck),
  tasks_delete: verb('Deleted a task', 'Deleting a task', BadgeCheck),
  outlook_search_mail: verb('Searched email', 'Searching email', Mail),
  outlook_read_mail: verb('Read an email', 'Reading an email', Mail),
  outlook_draft_mail: verb('Drafted an email', 'Drafting an email', Mail),
  outlook_send_mail: verb('Sent an email', 'Sending an email', Mail),
  outlook_reply_mail: verb('Replied to an email', 'Replying to an email', Mail),
  outlook_forward_mail: verb('Forwarded an email', 'Forwarding an email', Mail),
  outlook_update_mail: verb('Filed an email', 'Filing an email', Mail),
  outlook_delete_mail: verb('Deleted an email', 'Deleting an email', Mail),
  // Google Calendar's tools, each in its own card's words ("Create …", "Change …", "Move …", "Delete …"),
  // never the family's "Check the calendar" (R1).
  search_events: verb(
    'Searched the calendar',
    'Searching the calendar',
    Calendar,
  ),
  create_calendar_event: verb(
    'Created an event',
    'Creating an event',
    Calendar,
  ),
  create_calendar_events: verb('Created events', 'Creating events', Calendar),
  update_calendar_event: verb(
    'Changed an event',
    'Changing an event',
    Calendar,
  ),
  move_calendar_event: verb('Moved an event', 'Moving an event', Calendar),
  delete_calendar_event: verb(
    'Deleted an event',
    'Deleting an event',
    Calendar,
  ),
  outlook_list_events: verb(
    'Checked the calendar',
    'Checking the calendar',
    Calendar,
  ),
  outlook_find_free_times: verb(
    'Found free times',
    'Finding free times',
    Calendar,
  ),
  outlook_create_event: verb('Added an event', 'Adding an event', Calendar),
  outlook_update_event: verb('Changed an event', 'Changing an event', Calendar),
  outlook_cancel_event: verb(
    'Cancelled an event',
    'Cancelling an event',
    Calendar,
  ),
  outlook_respond_event: verb(
    'Answered an invitation',
    'Answering an invitation',
    Calendar,
  ),
  delegate_work: verb('Delegated work', 'Delegating work', Bot),
  conversation_send: verb(
    'Messaged another chat',
    'Messaging another chat',
    MessageSquareShare,
  ),
  run_command: verb('Ran a command', 'Running a command', Terminal),
  shell: verb('Ran a command', 'Running a command', Terminal),
  read_terminal: verb('Read the terminal', 'Reading the terminal', Terminal),
  start_process: verb(
    'Started a background process',
    'Starting a background process',
    Terminal,
  ),
  check_process: verb(
    'Checked a background process',
    'Checking a background process',
    Terminal,
  ),
  stop_process: verb(
    'Stopped a background process',
    'Stopping a background process',
    Terminal,
  ),
  read_tool_output: verb(
    'Read more of a result',
    'Reading more of a result',
    FileText,
  ),
  read_file: verb('Read a file', 'Reading a file', FileText),
  write_file: verb('Wrote a file', 'Writing a file', FilePen),
  edit_file: verb('Edited a file', 'Editing a file', FilePen),
  list_directory: verb('Listed files', 'Listing files', Folder),
  file_search: verb('Searched files', 'Searching files', Search),
  find: verb('Looked for files', 'Looking for files', Search),
  copy_file: verb('Copied a file', 'Copying a file', Folder),
  move_file: verb('Moved a file', 'Moving a file', Folder),
  file_delete: verb('Deleted a file', 'Deleting a file', Folder),
  delete_file: verb('Deleted a file', 'Deleting a file', Folder),
  tool_search: verb('Found tools', 'Finding tools', Wrench),
  // Said the same in chat steps and Settings › Activity (W19).
  skill_search: verb('Looked for a skill', 'Looking for a skill', BookOpen),
  skill_load: verb('Read a skill', 'Reading a skill', BookOpen),
  agent_wait: verb('Waited for a helper', 'Waiting for a helper', Bot),
  x_post: verb('Posted on X', 'Posting on X', Globe),
  x_read: verb('Read X', 'Reading X', Globe),
  x_engage: verb('Engaged on X', 'Engaging on X', Globe),
  goal_status: verb('Checked its progress', 'Checking its progress', Zap),
  goal_update: verb('Noted its progress', 'Noting its progress', Zap),
  developer_git_status: verb(
    'Checked git status',
    'Checking git status',
    GitBranch,
  ),
  developer_get_diff: verb('Read the diff', 'Reading the diff', GitBranch),
  developer_commit_changes: verb(
    'Committed changes',
    'Committing changes',
    GitBranch,
  ),
  developer_create_branch: verb(
    'Created a branch',
    'Creating a branch',
    GitBranch,
  ),
  developer_switch_branch: verb(
    'Switched branch',
    'Switching branch',
    GitBranch,
  ),
  developer_push_current_branch: verb(
    'Pushed the branch',
    'Pushing the branch',
    GitBranch,
  ),
  developer_create_pull_request: verb(
    'Opened a pull request',
    'Opening a pull request',
    GitPullRequest,
  ),
  developer_import_sandbox_changes: verb(
    'Applied the container changes',
    'Applying the container changes',
    FilePen,
  ),
  developer_prepare_sandbox: verb(
    'Prepared the container',
    'Preparing the container',
    PackageOpen,
  ),
  developer_read_file: verb('Read a file', 'Reading a file', FileText),
  workspace_read_file: verb('Read a file', 'Reading a file', FileText),
  developer_write_file: verb('Wrote a file', 'Writing a file', FilePen),
  developer_apply_patch: verb('Edited files', 'Editing files', FilePen),
  // developer_apply_patch's dry run: the server names it so, as it wrote nothing.
  developer_preview_patch: verb('Checked a patch', 'Checking a patch', FilePen),
  developer_list_files: verb('Listed files', 'Listing files', Folder),
  developer_search: verb('Searched the code', 'Searching the code', Search),
  developer_run_command: verb('Ran a command', 'Running a command', Terminal),
  developer_run_detected_test: verb(
    'Ran the tests',
    'Running the tests',
    Terminal,
  ),
};

// "Checked" is said only of a tool whose name reads: one that sends or deletes ("send_email") keeps its own words.
const PATTERNS: Array<[RegExp, Verb]> = [
  [
    /(^|_)web_search$|^(duckduckgo|youcom|searchapi|tavily|brave|serp|google)(_|$)/,
    verb('Searched the web', 'Searching the web', Globe),
  ],
  [/^browser_/, verb('Used the browser', 'Using the browser', Globe)],
  [
    /^calendars?$|^(check|find|get|list|read|search|view)_.*calendar/,
    verb('Checked the calendar', 'Checking the calendar', Calendar),
  ],
  [
    /^(gmail|emails?)$|^(check|find|get|list|read|search|view)_.*(gmail|email)/,
    verb('Checked email', 'Checking email', Mail),
  ],
  [/^task_/, verb('Updated workflows', 'Updating workflows', Zap)],
  [/^agent_/, verb('Coordinated an agent', 'Coordinating an agent', Bot)],
  [
    /^developer_/,
    verb('Worked in the code folder', 'Working in the code folder', GitBranch),
  ],
  [
    /^designer_/,
    verb('Worked on the design', 'Working on the design', Palette),
  ],
  [/^(wiki|tracker)_/, verb('Updated notes', 'Updating notes', BookOpen)],
  [/memor/, verb('Used memory', 'Using memory', Brain)],
  [/search$/, verb('Searched', 'Searching', Search)],
];

// Live steps can carry a display label such as "🖥️ shell"; match on the name.
function bareName(name: string) {
  return name.replace(/^[^\p{L}\p{N}_]+/u, '').trim();
}

function describe(name: string): Verb | null {
  // Settled steps carry the canonical name ("Browser Navigate" for browser_navigate).
  const key = bareName(name).toLowerCase().replace(/\s+/g, '_');
  if (Object.hasOwn(EXACT, key)) return EXACT[key];
  // Workspace file tools mirror the plain ones: workspace_write_file.
  const inner = key.replace(/^workspace_/, '');
  if (inner !== key && Object.hasOwn(EXACT, inner)) return EXACT[inner];
  for (const [pattern, value] of PATTERNS) if (pattern.test(key)) return value;
  return null;
}

/** The app behind a step or approval, and the tool's readable title in it ("Delete page"). */
type ToolApp = { name: string; tool?: string } | null | undefined;

// A done step whose result says there was nothing to do reads as that, never as done ("Prepared
// the container" when commands run on this computer). Older chats said "sandbox" (X9).
const NOTHING_TO_DO: Record<string, [RegExp, string][]> = {
  developer_prepare_sandbox: [
    [
      /^This code folder runs commands on this computer, not in (a container|the Docker sandbox)/i,
      'No container to prepare',
    ],
  ],
  developer_import_sandbox_changes: [
    [
      /^There are no (container|sandbox) changes waiting to import/i,
      'No container changes to import',
    ],
  ],
};

/** A step nobody knows the outcome of. */
const UNSURE = 'may have gone through';

/** "Searched the web", "Searching the web" or "Web search failed"; an app's tool reads as its own
 * title ("Delete page", shown after the app's name). With the step's result, a step that had
 * nothing to do says so ("No container to prepare"). */
export function stepVerb(
  name: string,
  status: StepStatus,
  app?: ToolApp,
  result?: string,
): string {
  const tool = app?.tool;
  if (tool) {
    if (status === 'failed') return `${tool} failed`;
    if (status === 'uncertain') return `${tool} · ${UNSURE}`;
    if (status === 'blocked' || status === 'cancelled')
      return `${tool} skipped`;
    return tool;
  }
  const known = describe(name);
  // An app's tool with no app named reads as its words, never "MCP …" (B391).
  const fallback =
    (!known && unnamedAppTool(name)) || humanizeToken(bareName(name)) || 'Tool';
  if (status === 'pending')
    return known?.running ?? `Running ${midSentence(fallback)}`;
  // Cut off while it ran: neither done nor failed (U201).
  if (status === 'uncertain')
    return `${known?.running ?? fallback} · ${UNSURE}`;
  // A step that failed or never ran must not read as done ("Deleted a file").
  const action = known && midSentence(imperative(known.running));
  if (status === 'failed')
    return action ? `Couldn't ${action}` : `${fallback} failed`;
  if (status === 'blocked' || status === 'cancelled')
    return action ? `Didn't ${action}` : `${fallback} skipped`;
  const nothing = result?.trim()
    ? NOTHING_TO_DO[bareName(name).toLowerCase().replace(/\s+/g, '_')]?.find(
        ([said]) => said.test(result.trim()),
      )
    : undefined;
  return nothing?.[1] ?? known?.done ?? fallback;
}

// A denial's result leads with its approval line; older rows kept only the
// tool's refusal.
const DENIED =
  /^(approval: asked; denied|(action|command) cancelled by user|install cancelled)/i;

/** Why a cancelled step never ran or finished: you denied it, or stopped the turn. */
export function skipReason(
  step: TranscriptTraceItem,
): 'Denied' | 'Stopped' | null {
  if (step.status !== 'cancelled') return null;
  return DENIED.test(step.safe_summary) ? 'Denied' : 'Stopped';
}

const DENIED_BY_YOU = { why: 'you said no', tag: 'Denied' };

/** Who refused a step, said after what it didn't do, and as its own tag. */
const REFUSALS: Record<
  NonNullable<TranscriptTraceItem['refused']>,
  { why: string; tag: string }
> = {
  block: { why: 'this chat is on Block', tag: 'This chat is on Block' },
  denied: DENIED_BY_YOU,
  changed: {
    why: 'it changed after it was approved',
    tag: 'Changed after approval',
  },
  nobody: {
    why: 'nobody was there to approve it',
    tag: 'Nobody there to approve it',
  },
  policy: { why: 'not allowed', tag: 'Not allowed' },
};

/**
 * Why a step was refused, so nothing was done (U69), or null for one that ran, failed or was stopped. Row-Bot says
 * who refused it; a step saved before it did is read from its status and its approval line.
 */
export function refusalOf(
  step: TranscriptTraceItem,
): { why: string; tag: string } | null {
  if (step.refused) return REFUSALS[step.refused];
  if (step.status === 'blocked') return REFUSALS.policy;
  return skipReason(step) === 'Denied' ? DENIED_BY_YOU : null;
}

/**
 * An approval-gated result leads with one line saying whether approval was
 * needed, given or refused ("Approval: asked; approved by you").
 */
export function splitApproval(text: string): {
  approval: string;
  body: string;
} {
  const line = /^Approval: ([^\n]*)\n?/.exec(text);
  if (!line) return { approval: '', body: text };
  return {
    approval: line[1].charAt(0).toUpperCase() + line[1].slice(1),
    body: text.slice(line[0].length),
  };
}

/**
 * Who let a step run without the person (A0): the Auto reviewer, or Full
 * autonomy. Its approval line says so ("Approved by the reviewer: …",
 * "Allowed by Hands-off"); the step's row shows a quiet tag for it.
 */
export function approvedWithoutYou(approval: string): string | null {
  if (/^approved by the reviewer\b/i.test(approval)) return 'Reviewer approved';
  if (/^allowed by hands-off\b/i.test(approval)) return 'Hands-off';
  // What the person allowed beforehand (D1): one of their Always allow rules, or for this chat.
  if (/^allowed by your rule\b/i.test(approval)) return 'Your rule';
  if (/^allowed by you for this chat\b/i.test(approval))
    return 'Allowed in this chat';
  // The person lets Row-Bot use one of their sandboxes by itself (5.5.2).
  if (/^allowed by you for this sandbox\b/i.test(approval))
    return 'Allowed in this sandbox';
  return null;
}

/**
 * A computer step Row-Bot took after it paused for the person (R24): its
 * result leads with the pause, and the step's row says it once it ended, in
 * the person's words (`said`), then what the step did after it (`rest`).
 */
export function computerPause(
  name: string,
  summary: string,
): { said: string; rest: string } | null {
  // Settled steps carry the canonical name, "Computer activity".
  const key = bareName(name).toLowerCase().replace(/\s+/g, '_');
  if (!['computer', 'computer_activity', 'computer_use'].includes(key))
    return null;
  const body = splitApproval(summary).body;
  const paused = /^Paused (\d+) s while the person used the computer\.\s*/.exec(
    body,
  );
  if (!paused) return null;
  const rest = body.slice(paused[0].length).trim();
  return {
    said: `Paused ${paused[1]} s while you used the computer`,
    // A step that only looked again after the pause did nothing: its words are the model's, not the person's.
    rest: /^Nothing was done for this call;/.test(rest) ? '' : rest,
  };
}

/**
 * A video a model watched itself on the person's key or plan (5.6 W4, W8):
 * the step's row names that model and the watch's approximate cost ("Astra ·
 * about $0.11", "Gemini · at least $0.002", "Astra · uses your ChatGPT
 * plan"), read from its result's first line.
 */
export function videoWatchCost(name: string, summary: string): string | null {
  const key = bareName(name).toLowerCase().replace(/\s+/g, '_');
  if (key !== 'watch_video') return null;
  const found =
    /^(\S+) watched .*?: \d+ reads?, ((?:about|under|at least) \$\d+\.\d+|uses your ChatGPT plan), sent to /m.exec(
      splitApproval(summary).body,
    );
  return found ? `${found[1]} · ${found[2]}` : null;
}

/** "Frobnicate widget" reads "frobnicate widget" mid-sentence; "MCP" stays. */
function midSentence(label: string) {
  return /^\p{Lu}\p{Ll}/u.test(label)
    ? label[0].toLowerCase() + label.slice(1)
    : label;
}

/**
 * A tool call the model is still writing (B324), in its step's own words:
 * "Writing a page · 3 KB", never the tool's display name or its emoji.
 */
export function writingLabel(name: string, bytes: number): string {
  const size = `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${describe(name)?.running ?? 'Preparing the next step'} · ${size}`;
}

/** A document read in full, section by section (H4): "Reading section 12 of 41". */
export function readingLabel(done = 0, total = 0): string {
  return total > 1
    ? `Reading section ${done} of ${total}`
    : 'Reading the document';
}

export function stepIcon(name: string): LucideIcon {
  return describe(name)?.icon ?? Wrench;
}

const KEY_ARGUMENTS = [
  'query',
  'q',
  'search_query',
  'url',
  'path',
  'file_path',
  'relative_path',
  'command',
  'cmd',
  'prompt',
  'title',
  'expression',
  'input',
  'location',
  'city',
  'subject',
  'to',
  'pattern',
  'task',
  'profile',
  'name',
  'text',
  'content',
  'message',
];

function compactUrl(value: string): string {
  try {
    const url = new URL(value);
    if (!['http:', 'https:'].includes(url.protocol)) return value;
    const path = url.pathname === '/' ? '' : url.pathname;
    return `${url.hostname.replace(/^www\./, '')}${path}`;
  } catch {
    return value;
  }
}

function clip(value: string, limit = 140): string {
  const flat = value.replace(/\s+/g, ' ').trim();
  return flat.length > limit ? `${flat.slice(0, limit - 1)}…` : flat;
}

/** The one argument worth showing inline, from the bounded public input. */
/**
 * The settings Row-Bot may change, in Settings' own words: a step names one
 * while its card is up, never its ID (F5). The finished step's card names it
 * from the change itself (row_bot.self_settings).
 */
const SETTING_NAMES: Record<string, string> = {
  thread_model: "This chat's model",
  default_model: 'Main model',
  vision_model: 'Vision model',
  video_watch_route: 'Watch videos with',
  name: 'Name',
  personality: 'Personality',
  context_size: 'Reading limit',
  cloud_context_size: 'Reading limit',
  dream_cycle: 'Dream Cycle',
  dream_window: 'Dream Cycle hours',
  run_dream_cycle: 'Dream Cycle',
  skill_toggle: 'Skills',
  skill_pin: 'Skills',
  tool_toggle: 'Tools',
  image_gen_model: 'Image model',
  video_gen_model: 'Video model',
  self_improvement: 'Create skills while chatting',
  read_aloud: 'Read aloud',
  live_captions: 'Live captions',
  log_detail: 'Log detail',
  notification_details: 'Notification details',
  desktop_notifications: 'Desktop notifications',
  keep_awake: 'Keep the computer awake',
  check_larger_jobs: 'Check larger jobs before answering',
};

export function keyArgument(
  safeInput: string | undefined,
  limit?: number,
): string {
  const source = (safeInput ?? '').trim();
  if (!source) return '';
  let parsed: unknown;
  try {
    parsed = JSON.parse(source);
  } catch {
    return clip(source, limit);
  }
  if (typeof parsed === 'string') return clip(compactUrl(parsed), limit);
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return '';
  const record = parsed as Record<string, unknown>;
  if (typeof record.setting === 'string' && record.setting)
    return SETTING_NAMES[record.setting] ?? record.setting.replace(/_/g, ' ');
  // A message to another chat names the chat, not its words; an id says nothing.
  if (typeof record.conversation === 'string' && 'message' in record)
    return /^[\da-f-]{8,}$/i.test(record.conversation.trim())
      ? ''
      : clip(record.conversation, limit);
  for (const key of KEY_ARGUMENTS) {
    const value = record[key];
    if (typeof value === 'string' && value.trim())
      return clip(
        key === 'url'
          ? compactUrl(value)
          : key === 'query' || key === 'q'
            ? `“${value.trim()}”`
            : value,
        limit,
      );
    if (typeof value === 'number') return String(value);
  }
  const strings = Object.values(record).filter(
    (value): value is string =>
      typeof value === 'string' && Boolean(value.trim()),
  );
  return strings.length === 1 ? clip(compactUrl(strings[0]), limit) : '';
}

export type ActivitySummary = {
  total: number;
  /** Steps that failed or whose outcome is uncertain. */
  failed: number;
  /** Those of them nobody knows the outcome of (U201). */
  unsure?: number;
  /** Steps that never ran: denied, blocked or cancelled. */
  skipped: number;
  /** Those of them that were refused, by you, the chat's level or a rule (U69). */
  refused?: number;
  /** What the refused steps say when nothing else ran: "Didn't write a file · this chat is on Block". */
  refusal?: string;
  pending: number;
  /** Distinct tool glyphs in call order, at most four. */
  icons: LucideIcon[];
  /** The step that is running now, if any. */
  current: TranscriptTraceItem | null;
  /** Row-Bot's questions to the person among the steps (N4). */
  questions?: number;
};

/** A call the model got wrong and was told to send again (U11): no failure of the turn's. */
export function isCorrected(step: TranscriptTraceItem) {
  return step.specialization?.kind === 'request_corrected';
}

/**
 * The turn's steps in order, as a person reads them: a corrected call is left
 * out once the model sent that tool's call again, so only the last one the
 * model gave up on shows (one quiet line).
 */
export function orderedSteps(groups: TranscriptTraceGroup[]) {
  const steps = [...groups]
    .sort((first, second) => first.group_order - second.group_order)
    .flatMap((group) =>
      [...group.items].sort(
        (first, second) => first.call_order - second.call_order,
      ),
    );
  return steps.filter(
    (step, index) =>
      !isCorrected(step) ||
      !steps.some(
        (other, at) =>
          other !== step &&
          other.canonical_name === step.canonical_name &&
          (!isCorrected(other) || at > index),
      ),
  );
}

const ATTENTION = new Set<StepStatus>([
  'failed',
  'blocked',
  'cancelled',
  'uncertain',
]);

export function isAttention(status: StepStatus) {
  return ATTENTION.has(status);
}

/** "Didn't write a file · this chat is on Block", or "3 tools refused · you said no" when they share why. */
function refusalLine(steps: TranscriptTraceItem[]): string {
  const reasons = steps.map((step) => refusalOf(step)!.why);
  const why = reasons.every((reason) => reason === reasons[0])
    ? reasons[0]
    : '';
  const [step] = steps;
  const what =
    steps.length > 1
      ? `${steps.length} tools refused`
      : [
          step.app?.tool ? step.app.name : '',
          stepVerb(step.canonical_name, step.status, step.app),
        ]
          .filter(Boolean)
          .join(' · ');
  return why ? `${what} · ${why}` : what;
}

export function summarizeActivity(
  groups: TranscriptTraceGroup[],
): ActivitySummary {
  const steps = orderedSteps(groups);
  const icons: LucideIcon[] = [];
  for (const step of steps) {
    const icon = stepIcon(step.canonical_name);
    if (!icons.includes(icon) && icons.length < 4) icons.push(icon);
  }
  const refused = steps.filter((step) => refusalOf(step));
  return {
    total: steps.length,
    failed: steps.filter(
      (step) =>
        (step.status === 'failed' && !isCorrected(step)) ||
        step.status === 'uncertain',
    ).length,
    unsure: steps.filter((step) => step.status === 'uncertain').length,
    skipped: steps.filter(
      (step) => step.status === 'blocked' || step.status === 'cancelled',
    ).length,
    refused: refused.length,
    refusal: refused.length ? refusalLine(refused) : '',
    pending: steps.filter((step) => step.status === 'pending').length,
    icons,
    current:
      [...steps].reverse().find((step) => step.status === 'pending') ?? null,
    questions: steps.filter(
      (step) => step.canonical_name === 'ask_person' && !isCorrected(step),
    ).length,
  };
}

/** "Used 3 tools", "Used 2 tools · 1 failed · 1 refused" (of three), "Didn't write a file · you said no", "1 tool skipped". */
export function activityLabel(summary: ActivitySummary): string {
  const noun = summary.total === 1 ? 'tool' : 'tools';
  const { refused = 0, unsure = 0 } = summary;
  // Every step was refused: the closed line says what wasn't done, and why (U69).
  if (summary.total && refused === summary.total && summary.refusal)
    return summary.refusal;
  // Nothing ran: every step was denied, blocked or cancelled.
  if (summary.total && summary.skipped === summary.total)
    return `${summary.total} ${noun} skipped`;
  // A turn that only asked the person reads as what it did (N4).
  if (
    summary.total &&
    summary.questions === summary.total &&
    !summary.failed &&
    !summary.skipped &&
    !summary.pending
  )
    return summary.total === 1 ? 'Asked you a question' : 'Asked you questions';
  // What was refused never ran, so it isn't among the tools used.
  const used = summary.total - refused;
  return [
    `Used ${used} ${used === 1 ? 'tool' : 'tools'}`,
    summary.failed > unsure ? `${summary.failed - unsure} failed` : '',
    unsure ? `${unsure} ${UNSURE}` : '',
    refused ? `${refused} refused` : '',
    summary.skipped > refused ? `${summary.skipped - refused} skipped` : '',
  ]
    .filter(Boolean)
    .join(' · ');
}

/** Compact elapsed time: "0.8s", "8.4s", "1m 12s". */
export function formatElapsed(ms: number): string {
  if (!Number.isFinite(ms) || ms < 0) return '';
  if (ms < 10_000) return `${(ms / 1000).toFixed(1)}s`;
  // Whole seconds first, so 6m 59.6s reads 7m, never 6m 60s.
  const total = Math.round(ms / 1000);
  if (total < 60) return `${total}s`;
  const minutes = Math.floor(total / 60);
  const seconds = total % 60;
  return seconds ? `${minutes}m ${seconds}s` : `${minutes}m`;
}

/**
 * How long a step ran, as this client watched it, or null when that is not
 * known. Under a tenth of a second the client only saw the step as it
 * finished (its start and end arrived together), so "0.0s" would be wrong.
 */
export function stepElapsed(
  span: { start: number; end?: number } | undefined,
): number | null {
  if (span?.end === undefined) return null;
  const ms = span.end - span.start;
  return ms >= 100 ? ms : null;
}

// Stems whose present participle dropped a silent "e" ("Saving" → "Save").
const SILENT_E = new Set([
  'analyz',
  'animat',
  'calculat',
  'chang',
  'clon',
  'coordinat',
  'creat',
  'delegat',
  'delet',
  'engag',
  'explor',
  'generat',
  'mov',
  'prepar',
  'sav',
  'typ',
  'updat',
  'us',
  'writ',
]);

/** "Sending an email" → "Send an email", for approval questions. */
export function imperative(participle: string): string {
  const [first, ...rest] = participle.split(' ');
  if (!/ing$/i.test(first)) return participle;
  let stem = first.slice(0, -3);
  const lower = stem.toLowerCase();
  if (SILENT_E.has(lower)) stem += 'e';
  // "Cancelling" doubles its "l"; most "-lling" words don't ("Telling").
  else if (lower === 'cancell') stem = stem.slice(0, -1);
  // A consonant doubled after one short vowel ("Running" → "Run"), never a word's own ("Adding" → "Add").
  else if (/[^aeiou][aeiou]([bdgmnprt])\1$/i.test(stem))
    stem = stem.slice(0, -1);
  return [stem, ...rest].join(' ');
}

// How app tools' titles usually begin ("Get commit"). A title that begins otherwise is named, never read as a verb.
const TOOL_VERBS = new Set(
  (
    'add append approve archive assign book cancel change check close comment copy create decrement delete ' +
    'download draft duplicate edit export fetch find generate get import increment insert invite list lock ' +
    'mark merge move open pay post publish query read refund reject remove rename reopen reply request reset ' +
    'resolve restore retrieve run save schedule search send set share start stop submit summarize sync tag ' +
    'transfer unlock update upload upsert write'
  ).split(' '),
);

// Nouns that take no "a" ("get data", not "get a data").
const UNCOUNTED = new Set(
  (
    'access analytics code content data feedback health help history info information mail media ' +
    'metadata money music news software status text usage weather work'
  ).split(' '),
);

/** "create product" → "create a product": a verb and one thing reads as a sentence (B388). */
function withArticle(phrase: string): string {
  const [verb, noun, ...rest] = phrase.split(' ');
  if (rest.length || !noun || !TOOL_VERBS.has(verb.toLowerCase()))
    return phrase;
  if (!/^[a-z]+$/.test(noun) || /s$/.test(noun) || UNCOUNTED.has(noun))
    return phrase;
  return `${verb} ${/^[aeiou]/.test(noun) ? 'an' : 'a'} ${noun}`;
}

/** "Allow Stripe to create a product?" for an app's tool, or "Allow Stripe to use “Balance”?". */
function appQuestion(app: string, tool: string): string {
  const phrase = midSentence(tool);
  // A verb alone says nothing about what ("Allow Redis to set?"): the action is named instead.
  if (!phrase.includes(' ')) return `Allow ${app} to use “${tool}”?`;
  return TOOL_VERBS.has(phrase.split(' ')[0].toLowerCase())
    ? `Allow ${app} to ${withArticle(phrase)}?`
    : `Allow ${app} to use “${tool}”?`;
}

/** An app tool's runtime name the server named no app for ("mcp_stripe_create_product"): its words, without
 * claiming an app (two connections can make one name), so never "MCP"; the name itself stays under Details. */
function unnamedAppTool(name: string): string {
  const found = /^mcp_([a-z0-9_]+)$/.exec(bareName(name));
  const words = found ? found[1].replaceAll('_', ' ').trim() : '';
  return words ? words[0].toUpperCase() + words.slice(1) : '';
}

/** "Send an email?" for a canonical tool name awaiting approval; "Allow Granola to delete a page?" for an app's. */
export function approvalQuestion(name: string, app?: ToolApp): string {
  if (app?.tool) return appQuestion(app.name, app.tool);
  if (!describe(name)) {
    const words = unnamedAppTool(name);
    if (words) return `Allow “${words}”?`;
    return `Allow ${humanizeToken(bareName(name)) || 'this action'}?`;
  }
  return `${imperative(stepVerb(name, 'pending'))}?`;
}

/** The runtime name of an app's tool, shown under Details only ("mcp_stripe_create_product"). */
export function rawToolName(name: string): string {
  const bare = bareName(name);
  return /^mcp_[a-z0-9_]+$/.test(bare) ? bare : '';
}

/** The action itself, for a label: "Delete a file", "Fixture action", or "Granola · Delete page". */
export function approvalAction(name: string, app?: ToolApp): string {
  if (app?.tool) return `${app.name} · ${app.tool}`;
  const words = !describe(name) && unnamedAppTool(name);
  if (words) return words;
  if (!describe(name)) return humanizeToken(bareName(name)) || 'This action';
  return imperative(stepVerb(name, 'pending'));
}

// One `key=value` argument as the agent writes it (Python repr).
const ARGUMENT =
  /(\w+)=('(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*"|[^,'"]*)(?:, (?=\w+=)|$)/y;

/**
 * A tool argument in words: `[{"sku": "A1", "qty": 2}]` reads "sku A1, qty 2". Every value is kept, an empty
 * one too (it is still sent: it can clear a field), and a list item holding a separator is quoted.
 */
export function readableValue(value: unknown, nested = false): string {
  if (Array.isArray(value)) {
    const structured = value.some((item) => item && typeof item === 'object');
    const text = value
      .map((item) =>
        typeof item === 'string' && /[,;]/.test(item)
          ? `"${item}"`
          : readableValue(item),
      )
      .join(structured ? '; ' : ', ');
    return nested && structured ? `(${text})` : text;
  }
  if (value && typeof value === 'object') {
    const text = Object.entries(value)
      .filter(([, item]) => item !== undefined)
      .map(
        ([key, item]) =>
          `${key.replace(/_/g, ' ')} ${readableValue(item, true)}`,
      )
      .join(', ');
    return nested ? `(${text})` : text;
  }
  if (typeof value === 'boolean') return value ? 'yes' : 'no';
  return value === null ? 'empty' : String(value ?? '');
}

function unquote(value: string): string {
  // Python's True and False, as the agent writes a yes/no option.
  if (value === 'True' || value === 'False')
    return value === 'True' ? 'yes' : 'no';
  const quoted = /^(['"])([\s\S]*)\1$/.exec(value);
  if (!quoted) return value;
  return quoted[2].replace(/\\(.)/g, (_match, character: string) =>
    character === 'n' ? ' ' : character,
  );
}

/**
 * "Delete file: file_path='notes.txt'" reads "Delete file: notes.txt".
 * Anything that is not that shape is shown as it is.
 */
export function plainApprovalReason(reason: string): string {
  const match = /^([^:\n]{1,80}): ([\s\S]+)$/.exec(reason.trim());
  if (!match) return reason;
  const pairs: [string, string][] = [];
  ARGUMENT.lastIndex = 0;
  while (ARGUMENT.lastIndex < match[2].length) {
    const start = ARGUMENT.lastIndex;
    const pair = ARGUMENT.exec(match[2]);
    if (!pair || ARGUMENT.lastIndex === start) return reason;
    pairs.push([pair[1], unquote(pair[2].trim())]);
  }
  if (!pairs.length) return reason;
  const values =
    pairs.length === 1
      ? pairs[0][1]
      : pairs
          .map(([key, value]) => `${midSentence(humanizeToken(key))} ${value}`)
          .join(' · ');
  return `${match[1]}: ${values}`;
}
