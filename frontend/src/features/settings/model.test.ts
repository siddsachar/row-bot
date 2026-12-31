import { describe, expect, it } from 'vitest';
import {
  leafShown,
  AGENT_PROFILE_SETTINGS,
  legacyIntegrationHref,
  resolveSetting,
  searchSettings,
  searchSettingsRows,
  settingsGroups,
  settingsHref,
  settingsLeaves,
  settingsLink,
  settingsRedirects,
  settingsRowHref,
  settingsRows,
  THREAD_SETTINGS,
} from './model';

describe('settings navigation metadata', () => {
  it('groups every leaf once, in visit order, with stable deep links', () => {
    expect(settingsGroups.map((group) => group.label)).toEqual([
      'General',
      'Models',
      'Knowledge',
      'Capabilities',
      'Connections',
      'System',
    ]);
    expect(new Set(settingsLeaves.map((leaf) => leaf.id)).size).toBe(
      settingsLeaves.length,
    );
    for (const leaf of settingsLeaves)
      expect(resolveSetting(leaf.id)?.href).toBe(leaf.href);
    expect(settingsLeaves.map((leaf) => leaf.label)).toEqual([
      'Preferences',
      'Appearance',
      'Buddy',
      'Learning',
      'Proactive',
      'Models',
      'Voice',
      'Memory & documents',
      'Tracker',
      'Tools',
      'Skills',
      'Payments',
      'Apps',
      'System',
      'Activity',
      'Devices & remote access',
      'Updates',
      'Storage',
      'Data',
    ]);
    // Every leaf id that existed before the regroup still resolves, except
    // goals, which belong to one conversation and open its Context instead.
    expect(resolveSetting('goals')).toBeUndefined();
    expect(THREAD_SETTINGS.has('goals')).toBe(true);
    // Agent profiles are the sidebar's Agents dialog now; their old links
    // open it (B260).
    for (const id of ['profiles', 'agent-profiles']) {
      expect(resolveSetting(id)).toBeUndefined();
      expect(AGENT_PROFILE_SETTINGS.has(id)).toBe(true);
    }
    for (const id of [
      'providers',
      'models',
      'knowledge',
      'buddy',
      'voice',
      'system',
      'tracker',
      'documents',
      'tools',
      'skills',
      'utilities',
      'mcp',
      'plugins',
      'preferences',
    ])
      expect(resolveSetting(id)).toBeDefined();
  });

  it('shows the Payments page only where the server has the preview', () => {
    expect(leafShown('payments')).toBe(false);
    expect(leafShown('payments', ['client:conversations'])).toBe(false);
    expect(leafShown('payments', ['payments'])).toBe(true);
    expect(leafShown('skills')).toBe(true);
  });

  it('redirects legacy ids and moved pages to their new home and row', () => {
    for (const [alias, target] of [
      ['Cloud', 'models'],
      ['providers', 'models'],
      ['Wiki', 'knowledge'],
      ['Migration', 'data'],
      ['Search', 'tools'],
      ['utilities', 'tools'],
    ])
      expect(resolveSetting(alias)?.id).toBe(target);
    expect(settingsHref('utilities')).toBe('/settings/tools#built-in-tools');
    expect(settingsHref('migration')).toBe('/settings/data#migration');
    expect(settingsHref('wiki')).toBe('/settings/knowledge#wiki-vault');
    expect(settingsHref('skills', 'public-skills')).toBe(
      '/settings/skills#public-skills',
    );
    expect(settingsHref('plugins')).toBe('/settings/apps');
    expect(settingsHref('mcp', 'mcp-runtimes')).toBe(
      '/settings/apps?view=advanced',
    );
    expect(
      legacyIntegrationHref(
        new URLSearchParams('tab=my&type=skill&selected=skill:pdf'),
      ),
    ).toBe('/settings/skills/pdf');
    expect(
      legacyIntegrationHref(new URLSearchParams('type=mcp&selected=mcp:abc')),
    ).toBe('/settings/apps/item?id=mcp%3Aabc');
    expect(legacyIntegrationHref(new URLSearchParams('type=skill'))).toBe(
      '/settings/skills',
    );
    expect(
      legacyIntegrationHref(new URLSearchParams('type=mcp&view=catalogs')),
    ).toBe('/settings/apps?view=advanced');
    // Providers merged into Models: its links land on the connections.
    expect(settingsHref('providers')).toBe('/settings/models#connections');
    // The search model moved from Documents to Models (A1): its old rows land on it.
    expect(settingsHref('documents', 'embedding')).toBe(
      '/settings/models#search-model',
    );
    expect(settingsHref('documents', '#search-model-files')).toBe(
      '/settings/models#search-model-files',
    );
    expect(settingsHref('documents', 'embedding.local_model')).toBe(
      '/settings/models#search-model',
    );
    // Memory and Documents are one page (D1); the documents themselves, and
    // how memories link, are in Knowledge.
    expect(settingsHref('documents')).toBe('/settings/knowledge#documents');
    for (const [page, row, view] of [
      ['documents', 'document-upload', 'documents'],
      ['documents', '#your-documents', 'documents'],
      ['knowledge', 'memory-graph', 'activity'],
      ['memory', 'memory-graph', 'activity'],
    ])
      expect(settingsHref(page, row)).toBe(`/?tab=knowledge&view=${view}`);
    expect(settingsLink('/settings/documents')).toEqual({
      to: '/settings/knowledge',
      label: 'Memory & documents',
    });
    expect(settingsLink('/settings/documents#document-upload')).toEqual({
      to: '/?tab=knowledge&view=documents',
      label: 'Memory & documents › Add documents',
    });
    expect(settingsLink('/settings/documents#embedding')).toEqual({
      to: '/settings/models#search-model',
      label: 'Models › Search model',
    });
    expect(
      settingsLink('/app-v2/settings/documents#search-model-files'),
    ).toEqual({
      to: '/settings/models#search-model-files',
      label: 'Models › Search model files',
    });
    // Accounts and channels are apps: their old pages and rows open the app.
    expect(settingsHref('accounts', 'google')).toBe('/settings/apps/google');
    expect(settingsHref('gmail')).toBe('/settings/apps/google');
    expect(settingsHref('channels', '#telegram')).toBe(
      '/settings/apps/telegram',
    );
    expect(settingsHref('accounts')).toBe('/settings/apps');
    expect(settingsHref('channels')).toBe(
      '/settings/apps?category=communication',
    );
    expect(resolveSetting('unknown')).toBeUndefined();
    for (const redirect of Object.values(settingsRedirects))
      expect(resolveSetting(redirect.leaf)?.id).toBe(redirect.leaf);
  });

  it('searches pages by name, group, keyword and alias', () => {
    expect(searchSettings('gmail').map((leaf) => leaf.id)).toEqual(['apps']);
    expect(searchSettings('theme').map((leaf) => leaf.id)).toEqual([
      'appearance',
    ]);
    expect(searchSettings('system access').map((leaf) => leaf.id)).toEqual([
      'access',
    ]);
    expect(searchSettings('built-in').map((leaf) => leaf.id)).toContain(
      'tools',
    );
  });

  it('searches rows that link to an anchor on their page', () => {
    const rows = searchSettingsRows('dark');
    expect(rows.map((row) => settingsRowHref(row))).toEqual([
      '/settings/appearance#theme',
    ]);
    expect(
      searchSettingsRows('default model').map((row) => row.anchor),
    ).toEqual(['default-model']);
    expect(searchSettingsRows('')).toEqual([]);
    // A page name narrows a row search but never lists a whole page.
    expect(searchSettingsRows('runtimes').map(settingsRowHref)).toEqual([
      '/settings/apps?view=advanced#runtimes',
      '/settings/storage#downloads-location',
    ]);
    // The skills library lands on its installed list.
    expect(searchSettingsRows('find skills').map(settingsRowHref)).toEqual([
      '/settings/skills#skill-library',
    ]);
    expect(searchSettingsRows('logging').map(settingsRowHref)).toEqual([
      '/settings/system#logging.level',
    ]);
    // The old name finds where the browser is set up now (G4).
    for (const query of ['browser automation', 'browser runtime'])
      expect(searchSettingsRows(query).map((row) => row.anchor)).toEqual([
        'browser-computer-use',
      ]);
    for (const row of settingsRows)
      expect(resolveSetting(row.leaf)?.id).toBe(row.leaf);
  });

  it('finds where the approval level is chosen, before the Activity log (audit #9)', () => {
    for (const words of ['approval level', 'hands-off', 'approvals'])
      expect(
        searchSettingsRows(words).map((row) => [row.leaf, row.anchor])[0],
      ).toEqual(['system', 'approval-level']);
  });

  it('finds settings by the words people use, not only their names', () => {
    const found = (query: string) =>
      searchSettingsRows(query).map((row) => row.label);
    expect(found('damaged')).toEqual(['Restored data']);
    // Making or restoring a backup comes before what a restore left.
    expect(found('restore backup')).toEqual([
      'Back up and restore',
      'Restored data',
    ]);
    expect(found('camera')).toEqual(['Vision model']);
    expect(found('claude')).toEqual(['Subscriptions', 'API providers']);
    expect(found('helper levels')).toEqual(['Limits for long work']);
    expect(found('reading limit')).toEqual(['Cloud reading limit']);
    expect(found('blocked')).toEqual(['Blocked commands']);
    expect(found('api key')).toEqual([
      'API providers',
      'Tavily API key',
      'Wolfram Alpha App ID',
      'You.com API key',
      'SearchApi API key',
    ]);
    for (const query of ['camera', 'claude', 'steps', 'blocked'])
      expect(searchSettings(query)).not.toEqual([]);
  });

  it('finds the voice controls by name and by the words people use', () => {
    const href = (query: string) =>
      searchSettingsRows(query).map(settingsRowHref);
    expect(href('when you pause')).toEqual([
      '/settings/voice#runtime.turn_eagerness',
    ]);
    expect(href('push to talk')).toEqual([
      '/settings/voice#runtime.push_to_talk',
    ]);
    expect(href('hotkey')).toEqual(['/settings/voice#runtime.push_to_talk']);
    expect(href('headset')).toEqual(['/settings/voice#devices']);
    expect(href('speak with')).toEqual([
      '/settings/voice#runtime.speech_output_provider',
    ]);
    expect(href('live voice')).toContain('/settings/voice#live-voice');
    expect(href('gemini live')).toEqual(['/settings/voice#live-voice']);
    expect(href('openai realtime')).toEqual(['/settings/voice#live-voice']);
    expect(href('language')).toContain('/settings/voice#language');
  });

  it('names rows as their pages do and keeps the old names findable', () => {
    for (const [old, label] of [
      ['accent', 'Colour theme'],
      ['embedding', 'Search model'],
      ['whisper', 'Speech models'],
      ['log level', 'Log detail'],
      ['shell', 'Run commands'],
      ['graph health', 'How your memories link'],
      ['wiki vault', 'Markdown copy (Obsidian)'],
      ['upload', 'Add documents'],
      ['enable memory', 'Remember and recall'],
    ])
      expect(
        searchSettingsRows(old).map((row) => row.label),
        old,
      ).toContain(label);
  });
});

describe('Learning', () => {
  it('is a page after Buddy; "Learn new skills" is in Skills (D29, audit #9)', () => {
    const ids = settingsLeaves.map((leaf) => leaf.id);
    expect(ids[ids.indexOf('buddy') + 1]).toBe('learning');
    expect(searchSettings('learning').map((leaf) => leaf.id)).toContain(
      'learning',
    );
    expect(
      searchSettingsRows('learn new skills').map((row) => [
        row.leaf,
        row.label,
      ]),
    ).toEqual([['skills', 'Create skills while chatting']]);
    expect(searchSettingsRows('personal model').map((row) => row.leaf)).toEqual(
      ['learning'],
    );
  });

  it('names the switch Row-Bot links to by its Skills row, not the old Learning or Preferences one', () => {
    expect(
      settingsLink('/settings/skills#identity.self_improvement_enabled'),
    ).toEqual({
      to: '/settings/skills#identity.self_improvement_enabled',
      label: 'Skills › Create skills while chatting',
    });
    expect(
      settingsLink('/settings/learning#identity.self_improvement_enabled'),
    ).toBeNull();
    expect(
      settingsLink('/settings/preferences#identity.self_improvement_enabled'),
    ).toBeNull();
  });
});
