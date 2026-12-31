/**
 * Settings navigation: six groups ordered by how often people visit them.
 * Leaf ids are stable deep links; legacy ids and pages that moved redirect to
 * their new home, optionally to one row on that page (`#anchor`). Goals
 * belong to one conversation, so `goals` leaves Settings for the thread's
 * Context (see THREAD_SETTINGS).
 */
export const settingsGroups = [
  {
    id: 'general',
    label: 'General',
    leaves: ['preferences', 'appearance', 'buddy', 'learning', 'proactive'],
  },
  { id: 'models', label: 'Models', leaves: ['models', 'voice'] },
  {
    id: 'knowledge',
    label: 'Knowledge',
    leaves: ['knowledge', 'tracker'],
  },
  {
    id: 'capabilities',
    label: 'Capabilities',
    leaves: ['tools', 'skills', 'payments'],
  },
  {
    id: 'connections',
    label: 'Connections',
    // Accounts and channels are apps too (Apps › Google, Apps › Telegram).
    leaves: ['apps'],
  },
  {
    id: 'system',
    label: 'System',
    leaves: ['system', 'activity', 'access', 'updates', 'storage', 'data'],
  },
] as const;

export type SettingsGroupId = (typeof settingsGroups)[number]['id'];
export type SettingsLeafId = (typeof settingsGroups)[number]['leaves'][number];

const leafLabels: Record<SettingsLeafId, string> = {
  preferences: 'Preferences',
  appearance: 'Appearance',
  buddy: 'Buddy',
  learning: 'Learning',
  proactive: 'Proactive',
  models: 'Models',
  voice: 'Voice',
  knowledge: 'Memory & documents',
  tracker: 'Tracker',
  tools: 'Tools',
  skills: 'Skills',
  payments: 'Payments',
  apps: 'Apps',
  system: 'System',
  activity: 'Activity',
  access: 'Devices & remote access',
  updates: 'Updates',
  storage: 'Storage',
  data: 'Data',
};

/** Words people use for a page that are not in its name. */
export const settingsKeywords: Record<SettingsLeafId, string> = {
  preferences: 'identity name personality launch window dream cycle',
  appearance: 'theme dark light accent colour color density transparency',
  buddy: 'companion avatar pack motion desktop',
  learning:
    'learn improve personal model training teach skills create quiet hours limit',
  proactive:
    'proactive speak first moments for you morning brief quiet hours focus drafts follow-ups meeting prep rules activity why',
  models:
    'main model default brain thinking reasoning catalog star favourite vision camera image video reading limit context steps helpers providers api key credentials ollama openai anthropic claude chatgpt codex grok xai gemini subscription sign in cloud connect',
  voice: 'dictation talk speech microphone tts read aloud whisper',
  knowledge:
    'knowledge memory memories remember documents files upload pdf library embedding index search model wiki graph vault obsidian markdown',
  tracker: 'habits tracking health',
  tools:
    'utilities built-in search web research custom tools api key tavily you.com searchapi wolfram',
  skills: 'skill library slash commands instructions clawhub create import',
  payments:
    'pay buy purchase checkout card link stripe allowance monthly limit spend pause receipts',
  apps: 'integrations mcp plugins packages connectors servers marketplace discover connect catalogs runtimes accounts github google gmail calendar x twitter outlook microsoft office 365 oauth channels telegram discord slack sms whatsapp messaging',
  system:
    'shell commands browser computer use workspace folder logging logs files blocked privacy telemetry',
  activity:
    'actions audit log history approvals approved denied blocked reviewer hands-off who allowed export csv clear always allow rules standing',
  access:
    'access remote tunnel invitations sessions tailscale mobile phone qr pair wifi public editor mcp claude code cursor codex zed',
  updates: 'version upgrade release channel beta',
  storage:
    'disk space free up size drive folder models runtimes downloads move location',
  data: 'migration import hermes openclaw danger delete',
};

export type SettingsLeaf = {
  id: SettingsLeafId;
  label: string;
  group: SettingsGroupId;
  category: string;
  href: string;
};

export const settingsLeaves: SettingsLeaf[] = settingsGroups.flatMap((group) =>
  group.leaves.map((id) => ({
    id,
    label: leafLabels[id],
    group: group.id,
    category: group.label,
    href: `/settings/${id}`,
  })),
);

/**
 * Pages only some builds have, and the handshake capability that shows them:
 * Payments is a preview (ROW_BOT_PAYMENTS_PREVIEW).
 */
const PREVIEW_LEAVES: Partial<Record<SettingsLeafId, string>> = {
  payments: 'payments',
};

/** Whether this Row-Bot has the page (`capabilities` from its handshake). */
export function leafShown(
  id: SettingsLeafId,
  capabilities: readonly string[] = [],
) {
  const needs = PREVIEW_LEAVES[id];
  return !needs || capabilities.includes(needs);
}

/** Legacy ids and moved pages: where they live now. */
export const settingsRedirects: Record<
  string,
  { leaf: SettingsLeafId; anchor?: string }
> = {
  integrations: { leaf: 'apps' },
  plugins: { leaf: 'apps' },
  mcp: { leaf: 'apps' },
  wiki: { leaf: 'knowledge', anchor: 'wiki-vault' },
  memory: { leaf: 'knowledge' },
  // Memory and Documents became one page (D1).
  documents: { leaf: 'knowledge', anchor: 'documents' },
  cloud: { leaf: 'models', anchor: 'connections' },
  // Providers merged into Models (5.3.3).
  providers: { leaf: 'models', anchor: 'connections' },
  migration: { leaf: 'data', anchor: 'migration' },
  backup: { leaf: 'data', anchor: 'backup' },
  search: { leaf: 'tools', anchor: 'search-tools' },
  utilities: { leaf: 'tools', anchor: 'built-in-tools' },
  theme: { leaf: 'appearance' },
  update: { leaf: 'updates' },
  'remote-access': { leaf: 'access' },
  sessions: { leaf: 'access', anchor: 'devices' },
  devices: { leaf: 'access', anchor: 'devices' },
};

/**
 * Rows that moved to another page (`page#row`), and where they are now: the
 * search model serves memories and documents, so it's in Models (A1); the
 * documents themselves are in Knowledge (C1).
 */
export const movedSettingsRows: Record<
  string,
  { leaf: SettingsLeafId; anchor: string }
> = {
  'documents#document-upload': { leaf: 'knowledge', anchor: 'your-documents' },
  'documents#your-documents': { leaf: 'knowledge', anchor: 'your-documents' },
  'documents#embedding': { leaf: 'models', anchor: 'search-model' },
  'documents#search-model-files': {
    leaf: 'models',
    anchor: 'search-model-files',
  },
  ...Object.fromEntries(
    ['provider', 'local_model', 'cloud_model', 'auto_unload', 'dimension'].map(
      (field) => [
        `documents#embedding.${field}`,
        {
          leaf: 'models' as const,
          anchor:
            field === 'dimension' ? 'embedding.dimension' : 'search-model',
        },
      ],
    ),
  ),
};

/**
 * Where a row that isn't on its old page is now ("/settings/models#search-model",
 * or a place in Home such as Knowledge › Activity), or undefined.
 */
export function movedSettingsRow(page: string, anchor = '') {
  const written = anchor.replace(/^#/, '');
  const moved = movedSettingsRows[`${page.toLowerCase()}#${written}`];
  const at = moved ?? { leaf: resolveSetting(page)?.id, anchor: written };
  const row = settingsRows.find(
    (item) => item.leaf === at.leaf && item.anchor === at.anchor,
  );
  if (row?.href?.startsWith('/?')) return row.href;
  return moved && `/settings/${moved.leaf}#${moved.anchor}`;
}

/** Former Settings pages that now live in a conversation's Context card. */
export const THREAD_SETTINGS = new Set(['goals']);

/**
 * Settings › Agent profiles duplicated the sidebar's Agents dialog (B260):
 * its old links, and search for it, open that dialog instead.
 */
export const AGENT_PROFILE_SETTINGS = new Set(['profiles', 'agent-profiles']);
export const agentProfileLibrary = {
  label: 'Agent profile library',
  keywords: 'agents profiles personas delegation',
  href: '/settings/profiles',
};

export function resolveSetting(value: string) {
  const key = value.toLowerCase();
  const target = settingsRedirects[key]?.leaf ?? key;
  return settingsLeaves.find((leaf) => leaf.id === target);
}

/**
 * Where an old Integrations, MCP or Plugins link lands now: Apps, Skills, one
 * item, or Apps › Advanced (catalogs and runtimes).
 */
export function legacyIntegrationHref(search: URLSearchParams, anchor = '') {
  const hash = anchor.replace(/^#/, '');
  const selected = search.get('selected') ?? '';
  if (selected.startsWith('skill:'))
    return `/settings/skills/${encodeURIComponent(selected.slice(6))}`;
  if (selected)
    return `/settings/apps/item?${new URLSearchParams({ id: selected })}`;
  if (search.get('view') === 'catalogs' || hash === 'mcp-runtimes')
    return '/settings/apps?view=advanced';
  if (search.get('type') === 'skill') return '/settings/skills';
  return '/settings/apps';
}

/**
 * Settings › Accounts and › Channels joined Apps: an account or channel is an
 * app's built-in way to connect, so its old link opens that app's page.
 */
const CONNECTION_APPS: Record<string, string> = {
  google: 'google',
  gmail: 'google',
  calendar: 'google',
  github: 'github',
  x: 'x',
  outlook: 'outlook',
  microsoft: 'outlook',
  telegram: 'telegram',
  whatsapp: 'whatsapp',
  discord: 'discord',
  slack: 'slack',
  sms: 'sms',
};
export const CONNECTION_PAGES = new Set([
  'accounts',
  'channels',
  'google',
  'gmail',
  'calendar',
]);

export function connectionHref(key: string, anchor = '') {
  const page = key.toLowerCase();
  const app =
    CONNECTION_APPS[anchor.replace(/^#/, '').split('.')[0]] ??
    CONNECTION_APPS[page];
  if (app) return `/settings/apps/${app}`;
  return page === 'channels'
    ? '/settings/apps?category=communication'
    : '/settings/apps';
}

/** The canonical href for a leaf id, legacy id or moved page. */
export function settingsHref(value: string, anchor = '') {
  const key = value.toLowerCase();
  if (['integrations', 'plugins', 'mcp'].includes(key))
    return legacyIntegrationHref(new URLSearchParams(), anchor);
  if (CONNECTION_PAGES.has(key)) return connectionHref(key, anchor);
  const redirect = settingsRedirects[key];
  const leaf = resolveSetting(key);
  if (!leaf) return undefined;
  const section = anchor || redirect?.anchor;
  const moved = section && movedSettingsRow(key, section);
  if (moved) return moved;
  return section ? `${leaf.href}#${section.replace(/^#/, '')}` : leaf.href;
}

function leafText(leaf: SettingsLeaf) {
  return `${leaf.label} ${leaf.category} ${settingsKeywords[leaf.id]} ${Object.entries(
    settingsRedirects,
  )
    .filter(([, target]) => target.leaf === leaf.id)
    .map(([alias]) => alias)
    .join(' ')}`.toLowerCase();
}

export function searchSettings(query: string) {
  const term = query.trim().toLowerCase();
  return settingsLeaves.filter((leaf) =>
    term
      .split(/\s+/)
      .filter(Boolean)
      .every((word) => leafText(leaf).includes(word)),
  );
}

/**
 * Rows that search can jump to. `anchor` matches a `data-setting-anchor` on
 * the page; the shell opens any collapsed section around it, scrolls to it and
 * highlights it. `label` uses the page's own words; older or technical names
 * stay findable as `keywords`.
 */
export type SettingsRow = {
  leaf: SettingsLeafId;
  anchor: string;
  label: string;
  keywords?: string;
  /** A row that is its own page (an app), or lives in Home (Knowledge's). */
  href?: string;
};

export const settingsRows: SettingsRow[] = [
  {
    leaf: 'preferences',
    anchor: 'identity.name',
    label: 'Assistant name',
    keywords: 'identity call itself',
  },
  {
    leaf: 'preferences',
    anchor: 'identity.personality',
    label: 'Personality',
    keywords: 'behaviour tone',
  },
  {
    leaf: 'preferences',
    anchor: 'window_mode',
    label: 'Open Row-Bot in',
    keywords: 'window mode app native browser launch',
  },
  {
    leaf: 'preferences',
    anchor: 'desktop_notifications',
    label: 'Desktop notifications',
    keywords: 'notify alerts sound toast workflow finished timer approval',
  },
  {
    leaf: 'preferences',
    anchor: 'keep_awake',
    label: 'Keep the computer awake',
    keywords: 'keep going sleep awake power plugged in goal',
  },
  {
    leaf: 'preferences',
    anchor: 'check_larger_jobs',
    label: 'Check larger jobs before answering',
    keywords: 'check verify review double-check request answer tokens slower',
  },
  {
    leaf: 'knowledge',
    anchor: 'dream-cycle',
    label: 'Dream Cycle',
    keywords: 'overnight tidy-up background consolidation hours',
  },
  {
    leaf: 'appearance',
    anchor: 'theme',
    label: 'Light or dark',
    keywords: 'theme appearance dark light system mode',
  },
  {
    leaf: 'appearance',
    anchor: 'accent',
    label: 'Colour theme',
    keywords: 'accent color blue teal violet amber',
  },
  {
    leaf: 'appearance',
    anchor: 'density',
    label: 'Density',
    keywords: 'compact comfortable',
  },
  {
    leaf: 'appearance',
    anchor: 'transparency',
    label: 'Reduce transparency',
    keywords: 'blur glass',
  },
  {
    leaf: 'appearance',
    anchor: 'layout',
    label: 'Reset layout',
    keywords: 'panel sizes',
  },
  { leaf: 'buddy', anchor: 'buddy-visibility', label: 'Show Buddy' },
  {
    leaf: 'buddy',
    anchor: 'buddy-look',
    label: 'Buddy look and motion',
    keywords: 'avatar pack',
  },
  {
    leaf: 'proactive',
    anchor: 'level',
    label: 'Proactive level',
    keywords: 'off quiet balanced eager speak first how much',
  },
  {
    leaf: 'proactive',
    anchor: 'quiet-hours',
    label: 'Do not disturb',
    keywords: 'night do not disturb focus quiet hours',
  },
  {
    leaf: 'proactive',
    anchor: 'desktop-context',
    label: 'Desktop context for timing',
    keywords: 'idle locked call focus activity privacy',
  },
  {
    leaf: 'proactive',
    anchor: 'sources',
    label: 'Sources',
    keywords: 'mail calendar chats memory workflows monitor privacy',
  },
  {
    leaf: 'proactive',
    anchor: 'kinds',
    label: 'What to bring up',
    keywords:
      'follow-ups meeting prep morning brief dates changes workflow ideas quieted',
  },
  {
    leaf: 'proactive',
    anchor: 'wrap',
    label: 'End-of-day wrap',
    keywords: 'evening summary done moved tomorrow day end',
  },
  {
    leaf: 'proactive',
    anchor: 'urgent',
    label: 'Urgent in chat apps',
    keywords: 'telegram slack discord away channel',
  },
  {
    leaf: 'proactive',
    anchor: 'rules',
    label: 'Your rules',
    keywords: 'less like this never about fewer not at time',
  },
  {
    leaf: 'proactive',
    anchor: 'activity',
    label: 'Proactive activity',
    keywords: 'log checks silent planned take over cancel why',
  },
  {
    leaf: 'models',
    anchor: 'providers-local',
    label: 'On this computer',
    keywords: 'ollama local models computer',
  },
  {
    leaf: 'models',
    anchor: 'providers-subscription',
    label: 'Subscriptions',
    keywords: 'claude chatgpt codex grok xai sign in plan account',
  },
  {
    leaf: 'models',
    anchor: 'providers-api',
    label: 'API providers',
    keywords:
      'api key credentials openai anthropic claude gemini google openrouter mistral groq deepseek',
  },
  {
    leaf: 'models',
    // Added from Connected's Add a provider › Your server; saved ones list just below.
    anchor: 'connections',
    label: 'Your servers',
    keywords: 'custom endpoints base url openai compatible self-hosted',
  },
  {
    leaf: 'models',
    anchor: 'default-model',
    label: 'Main model',
    keywords: 'default model chat brain',
  },
  {
    leaf: 'models',
    anchor: 'backup-model',
    label: 'Backup model',
    keywords: 'fallback outage down offline failover',
  },
  {
    leaf: 'models',
    anchor: 'vision-model',
    label: 'Vision model',
    keywords: 'camera images screenshots see look',
  },
  {
    leaf: 'models',
    anchor: 'video-watch',
    label: 'Watch videos with',
    keywords: 'video watch astra native sound',
  },
  {
    leaf: 'models',
    anchor: 'image-model',
    label: 'Image model',
    keywords: 'generation pictures',
  },
  {
    leaf: 'models',
    anchor: 'video-model',
    label: 'Video model',
    keywords: 'clips animate generation',
  },
  {
    leaf: 'models',
    anchor: 'search-model',
    label: 'Search model',
    keywords:
      'embedding engine vectors semantic meaning memories documents search runs cloud free memory when idle',
  },
  {
    leaf: 'models',
    anchor: 'search-model-files',
    label: 'Search model files',
    keywords: 'embedding download repair retry',
  },
  {
    leaf: 'models',
    anchor: 'search-index',
    label: 'Search index',
    keywords:
      'memory index document index rebuild vectors embedding dimensions size',
  },
  {
    leaf: 'models',
    anchor: 'reading-limit',
    label: 'Cloud reading limit',
    keywords: 'context window tokens cloud advanced',
  },
  {
    leaf: 'models',
    anchor: 'long-work',
    label: 'Limits for long work',
    keywords: 'helpers helper levels agents time limit',
  },
  {
    leaf: 'models',
    anchor: 'model-catalog',
    label: 'Model catalog',
    keywords: 'pin models',
  },
  {
    leaf: 'voice',
    anchor: 'talk',
    label: 'Talk',
    keywords: 'listen with microphone deepgram assemblyai cloud speech to text',
  },
  {
    leaf: 'voice',
    anchor: 'runtime.captions_enabled',
    label: 'Live captions',
    keywords: 'subtitles talk',
  },
  {
    leaf: 'voice',
    anchor: 'runtime.turn_eagerness',
    label: 'When you pause',
    keywords: 'turn taking interrupts answers too soon talk',
  },
  {
    leaf: 'voice',
    anchor: 'runtime.push_to_talk',
    label: 'Push to talk',
    keywords: 'hold to talk space hotkey hold a key',
  },
  {
    leaf: 'voice',
    anchor: 'devices',
    label: 'Microphone and speaker',
    keywords: 'input output headset headphones audio device',
  },
  { leaf: 'voice', anchor: 'dictation', label: 'Dictation' },
  {
    leaf: 'voice',
    anchor: 'speech-models',
    label: 'Speech models',
    keywords:
      'whisper sensevoice faster streaming model size transcription download',
  },
  {
    leaf: 'voice',
    anchor: 'read-aloud',
    label: 'Read aloud',
    keywords:
      'text to speech tts kokoro voice elevenlabs cartesia gemini describe a voice',
  },
  {
    leaf: 'voice',
    anchor: 'runtime.speech_output_provider',
    label: 'Speak with',
    keywords: 'cloud voice text to speech elevenlabs cartesia',
  },
  {
    leaf: 'voice',
    anchor: 'language',
    label: 'Language',
    keywords: 'language detect automatically voice notes',
  },
  {
    leaf: 'voice',
    anchor: 'live-voice',
    label: 'Live voice',
    keywords:
      'openai realtime gemini live grok speech to speech realtime voice model',
  },
  {
    leaf: 'knowledge',
    anchor: 'memory_enabled',
    label: 'Remember and recall',
    keywords: 'enable memory on off pause forget',
  },
  {
    leaf: 'knowledge',
    anchor: 'processing_model',
    label: 'Read documents with',
    keywords: 'reading model files pdf extraction',
  },
  {
    leaf: 'knowledge',
    anchor: 'wiki-vault',
    label: 'Markdown copy (Obsidian)',
    keywords: 'wiki vault publish path folder',
  },
  // In Knowledge, found here by the names Settings gave them.
  {
    leaf: 'knowledge',
    anchor: 'your-documents',
    label: 'Add documents',
    keywords: 'upload files drop library remove',
    href: '/?tab=knowledge&view=documents',
  },
  {
    leaf: 'knowledge',
    anchor: 'memory-graph',
    label: 'How your memories link',
    keywords: 'graph health entities relations groups',
    href: '/?tab=knowledge&view=activity',
  },
  {
    leaf: 'tracker',
    anchor: 'tracker.enabled',
    label: 'Track in chat',
    keywords: 'habit tracker habits tracking',
  },
  {
    leaf: 'tools',
    anchor: 'capability-loading',
    label: 'How tools are offered',
    keywords: 'capability loading external tools apps plugins',
  },
  {
    leaf: 'tools',
    anchor: 'search-tools',
    label: 'Search and knowledge tools',
    keywords:
      'web search tavily arxiv duckduckgo you.com youcom searchapi wolfram',
  },
  {
    leaf: 'tools',
    anchor: 'web_search.credential',
    label: 'Tavily API key',
    keywords: 'web search credential',
  },
  {
    leaf: 'tools',
    anchor: 'wolfram_alpha.credential',
    label: 'Wolfram Alpha App ID',
    keywords: 'api key credential',
  },
  {
    leaf: 'tools',
    anchor: 'youcom_search.credential',
    label: 'You.com API key',
    keywords: 'web search credential youcom',
  },
  {
    leaf: 'tools',
    anchor: 'searchapi_search.credential',
    label: 'SearchApi API key',
    keywords: 'web search credential google',
  },
  {
    leaf: 'tools',
    anchor: 'built-in-tools',
    label: 'Built-in tools',
    keywords: 'utilities calculator weather charts url reader',
  },
  {
    leaf: 'tools',
    anchor: 'custom-tools',
    label: 'Custom tools',
    keywords: 'own tools scripts repository folder commands builder',
  },
  {
    leaf: 'skills',
    anchor: 'skill-library',
    label: 'Find or add skills',
    keywords: 'your skills library hub browse discover public clawhub install',
  },
  {
    leaf: 'skills',
    anchor: 'new-skill',
    label: 'Create a skill',
    keywords: 'new write make own',
    href: '/settings/skills/new',
  },
  {
    leaf: 'apps',
    anchor: 'chats',
    label: 'Apps in chats',
    keywords: 'views use apps conversation',
  },
  {
    leaf: 'apps',
    anchor: 'catalogs',
    label: 'App catalogs',
    keywords: 'update registry hermes mcp',
  },
  {
    leaf: 'apps',
    anchor: 'runtimes',
    label: 'Runtimes (Node.js, uv)',
    keywords: 'node python uv mcp',
  },
  {
    leaf: 'apps',
    anchor: 'github',
    label: 'GitHub account',
    href: '/settings/apps/github',
  },
  {
    leaf: 'apps',
    anchor: 'google',
    label: 'Google account',
    keywords: 'gmail calendar',
    href: '/settings/apps/google',
  },
  {
    leaf: 'apps',
    anchor: 'x',
    label: 'X account',
    keywords: 'twitter',
    href: '/settings/apps/x',
  },
  {
    leaf: 'apps',
    anchor: 'outlook',
    label: 'Outlook account',
    keywords: 'microsoft email mail calendar office 365 exchange',
    href: '/settings/apps/outlook',
  },
  {
    leaf: 'apps',
    anchor: 'telegram',
    label: 'Telegram channel',
    keywords: 'messaging channel',
    href: '/settings/apps/telegram',
  },
  {
    leaf: 'apps',
    anchor: 'whatsapp',
    label: 'WhatsApp channel',
    keywords: 'messaging channel',
    href: '/settings/apps/whatsapp',
  },
  {
    leaf: 'apps',
    anchor: 'discord',
    label: 'Discord channel',
    keywords: 'messaging channel',
    href: '/settings/apps/discord',
  },
  {
    leaf: 'apps',
    anchor: 'slack',
    label: 'Slack channel',
    keywords: 'messaging channel',
    href: '/settings/apps/slack',
  },
  {
    leaf: 'apps',
    anchor: 'sms',
    label: 'Text messages channel',
    keywords: 'messaging channel',
    href: '/settings/apps/sms',
  },
  {
    leaf: 'system',
    anchor: 'workspace-folder',
    label: 'Workspace folder',
  },
  {
    leaf: 'system',
    anchor: 'shell.enabled',
    label: 'Run commands',
    keywords: 'shell access terminal',
  },
  {
    leaf: 'system',
    anchor: 'file-operations',
    label: 'Work with files',
    keywords: 'file operations read write delete',
  },
  {
    leaf: 'system',
    anchor: 'browser-computer-use',
    label: 'Browser and computer use',
    // "Browser automation" is the name older replies and docs use (G4).
    keywords: 'websites apps cua automation runtime chromium',
  },
  {
    leaf: 'system',
    anchor: 'logging.level',
    label: 'Log detail',
    keywords: 'log level logging logs diagnostics debug',
  },
  {
    leaf: 'system',
    anchor: 'approval-level',
    label: 'Approval level',
    keywords:
      'approvals ask auto hands-off block shield per chat autonomy default level reviewer',
  },
  {
    leaf: 'system',
    anchor: 'install-stats',
    label: 'Install stats',
    keywords:
      'share install stats privacy telemetry statistics analytics install count delete what was sent',
  },
  {
    leaf: 'system',
    anchor: 'connection-checks',
    label: 'Check connections every hour',
    keywords:
      'hourly connection checks network diagnosis monitor internet providers accounts privacy',
  },
  {
    leaf: 'system',
    anchor: 'contacts',
    label: 'What else Row-Bot contacts',
    keywords:
      'privacy network internet connections phone home updates catalogs',
  },
  {
    leaf: 'system',
    anchor: 'shell.blocked_patterns',
    label: 'Blocked commands',
    keywords: 'shell patterns deny never run',
  },
  {
    leaf: 'access',
    anchor: 'connect',
    label: 'Connect a phone or computer',
    keywords: 'phone pair qr code invitation tablet laptop',
  },
  {
    leaf: 'access',
    anchor: 'devices',
    label: 'Your devices',
    keywords: 'sessions signed in sign out phones computers',
  },
  {
    leaf: 'access',
    anchor: 'notifications',
    label: 'Notifications on this device',
    keywords: 'phone push notifications tablet iphone android',
  },
  {
    leaf: 'access',
    anchor: 'notification-details',
    label: 'Show details in notifications',
    keywords: 'phone push notifications lock screen preview privacy',
  },
  {
    leaf: 'access',
    anchor: 'network',
    label: 'Network access',
    keywords: 'listen wifi lan allowed addresses origins',
  },
  {
    leaf: 'access',
    anchor: 'tunnel',
    label: 'Public link',
    keywords: 'ngrok tunnel internet',
  },
  {
    leaf: 'updates',
    anchor: 'updates.channel',
    label: 'Update channel',
    keywords: 'beta stable',
  },
  {
    leaf: 'data',
    anchor: 'backup',
    label: 'Back up and restore',
    keywords: 'backup restore copy archive move computer',
  },
  {
    leaf: 'data',
    anchor: 'migration',
    label: 'Import from another assistant',
    keywords: 'hermes openclaw migration',
  },
  {
    leaf: 'storage',
    anchor: 'downloads-location',
    label: 'Models and runtimes location',
    keywords: 'move models downloads another drive folder disk space',
  },
  {
    leaf: 'storage',
    anchor: 'storage-areas',
    label: 'What Row-Bot keeps',
    keywords: 'free up space size backups logs caches chats videos sandboxes',
  },
  {
    leaf: 'storage',
    anchor: 'restored-data',
    label: 'Restored data',
    keywords: 'damaged restore backup check repair broken database',
  },
  {
    leaf: 'data',
    anchor: 'sandboxes',
    label: 'Sandboxes',
    keywords: 'sandbox demo try test made-up data second copy',
  },
  // Learning's rows come last, so a search that also finds another page's
  // row ("skills", "model", "limit") lists that page's row first.
  {
    leaf: 'skills',
    anchor: 'identity.self_improvement_enabled',
    label: 'Create skills while chatting',
    keywords: 'learn new skills self-improvement improve',
  },
  {
    leaf: 'learning',
    anchor: 'learning-sources',
    label: 'Learn from',
    keywords: 'chats workflows goals past 30 days',
  },
  {
    leaf: 'learning',
    anchor: 'monthly_token_limit',
    label: 'Learning monthly limit',
    keywords: 'tokens spending budget',
  },
  {
    leaf: 'learning',
    anchor: 'learning-experimental',
    label: 'Experimental learning',
    keywords: 'practice quick question compare methods trials',
  },
  {
    leaf: 'learning',
    anchor: 'personal-model',
    label: 'Personal model',
    keywords: 'train training gpu hugging face download qwen',
  },
  {
    leaf: 'learning',
    anchor: 'learning-data',
    label: 'Delete learning data',
    keywords: 'learning data storage',
  },
];

export function searchSettingsRows(query: string) {
  const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return [];
  return settingsRows.filter((row) => {
    const own = `${row.label} ${row.keywords ?? ''}`.toLowerCase();
    // The page name narrows ("mcp runtime" → MCP › Runtimes), but
    // one word must name the row itself, so "system" lists the page only.
    const text = `${own} ${leafLabels[row.leaf]}`.toLowerCase();
    return (
      words.every((word) => text.includes(word)) &&
      words.some((word) => own.includes(word))
    );
  });
}

export function settingsRowHref(row: SettingsRow) {
  if (row.href) return row.href;
  if (row.leaf === 'apps') return `/settings/apps?view=advanced#${row.anchor}`;
  return (
    settingsHref(row.leaf, row.anchor) ?? `/settings/${row.leaf}#${row.anchor}`
  );
}

/** A Settings row or page a link in a chat names, as its chip shows it. */
export type SettingsLink = { to: string; label: string };

/**
 * Where a link Row-Bot wrote goes in Settings, with the row's own name
 * ("Memory & documents › Dream Cycle"), never the words the model wrote. Accepts
 * `/settings/…` and `/app-v2/settings/…`. Null when the page or row isn't
 * there, so a stale link reads as plain text instead of landing nowhere.
 */
export function settingsLink(href: string): SettingsLink | null {
  const path = href.replace(/^\/app-v2(?=\/settings\/)/, '');
  const match = /^\/settings\/([a-z-]+)(\/[^?#]*)?(\?[^#]*)?(?:#(.+))?$/.exec(
    path,
  );
  if (!match) return null;
  const [, page, rest = '', query = '', written = ''] = match;
  const moved = movedSettingsRows[`${page}#${written}`];
  const leaf = moved
    ? settingsLeaves.find((item) => item.id === moved.leaf)
    : resolveSetting(page);
  const anchor = moved?.anchor ?? written;
  if (!leaf) return null;
  if (rest) {
    const own = settingsRows.find(
      (row) => row.href === `/settings/${page}${rest}`,
    );
    return own
      ? { to: own.href!, label: `${leafLabels[own.leaf]} › ${own.label}` }
      : null;
  }
  if (anchor) {
    const row = settingsRows.find(
      (item) => item.leaf === leaf.id && item.anchor === anchor,
    );
    return row
      ? { to: settingsRowHref(row), label: `${leaf.label} › ${row.label}` }
      : null;
  }
  return { to: `${leaf.href}${query}`, label: leaf.label };
}

/** Whether every word of a search names the Agent profile library. */
export function searchFindsAgentProfiles(query: string) {
  const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const text =
    `${agentProfileLibrary.label} ${agentProfileLibrary.keywords}`.toLowerCase();
  return words.length > 0 && words.every((word) => text.includes(word));
}
