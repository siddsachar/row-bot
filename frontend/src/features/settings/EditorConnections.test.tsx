import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import type {
  EditorConfigPreview,
  EditorView,
  EditorsClient,
} from '../../api/editors';
import { OverlayProvider } from '../../ui/overlays';
import EditorConnections from './EditorConnections';

const editors: EditorView[] = [
  {
    id: 'claude-code',
    name: 'Claude Code',
    writes_config: false,
    connected: false,
    connected_at: null,
    last_used_at: null,
  },
  {
    id: 'cursor',
    name: 'Cursor',
    writes_config: true,
    connected: true,
    connected_at: '2026-11-14T09:00:00Z',
    last_used_at: '2026-11-15T08:00:00Z',
  },
  {
    id: 'codex',
    name: 'Codex',
    writes_config: true,
    connected: false,
    connected_at: null,
    last_used_at: null,
  },
  {
    id: 'zed',
    name: 'Zed',
    writes_config: false,
    connected: false,
    connected_at: null,
    last_used_at: null,
  },
];
const snippet = {
  path: '/home/person/.codex/config.toml',
  format: 'json' as const,
  text: '{\n  "mcpServers": {\n    "row-bot": {}\n  }\n}\n',
};
const preview: EditorConfigPreview = {
  path: '/home/person/.codex/config.toml',
  exists: true,
  fingerprint: 'f'.repeat(64),
  format: 'json',
  action: 'add',
  problem: null,
  before: null,
  after: '{\n  "row-bot": {}\n}',
};

function fixture(list = editors): EditorsClient {
  return {
    list: vi.fn().mockResolvedValue(list),
    connect: vi.fn(async (id) => ({
      editor: { ...list.find((item) => item.id === id)!, connected: true },
      snippet,
    })),
    snippet: vi.fn().mockResolvedValue(snippet),
    preview: vi.fn().mockResolvedValue(preview),
    write: vi.fn().mockResolvedValue({
      path: preview.path,
      backup_path:
        '/home/person/.codex/config.toml.row-bot-backup-20261115-090000',
      changed: true,
    }),
    revoke: vi.fn().mockResolvedValue(undefined),
  };
}

function show(client = fixture()) {
  const writeClipboard = vi.fn().mockResolvedValue({ status: 'ok' });
  render(
    <OverlayProvider>
      <EditorConnections client={client} writeClipboard={writeClipboard} />
    </OverlayProvider>,
  );
  return { client, writeClipboard };
}

it('lists connected editors with their last use, and icon actions with names', async () => {
  show();
  const list = await screen.findByRole('list', { name: 'Connected editors' });
  const [row] = within(list).getAllByRole('listitem');
  expect(row).toHaveTextContent('Cursor');
  expect(row).toHaveTextContent('Last used');
  expect(
    within(row).getByRole('button', { name: 'Add Row-Bot to Cursor' }),
  ).toBeVisible();
  expect(
    within(row).getByRole('button', { name: 'Disconnect Cursor' }),
  ).toBeVisible();
  expect(
    screen.getByRole('button', { name: 'Connect an editor' }),
  ).toBeVisible();
});

it('offers to connect one when none is connected', async () => {
  show(fixture(editors.map((editor) => ({ ...editor, connected: false }))));
  expect(await screen.findByText('No editors connected.')).toBeVisible();
  expect(
    screen.getByRole('button', { name: 'Connect an editor' }),
  ).toBeVisible();
});

it('connects an editor, shows its settings and writes them only after the change is shown', async () => {
  const { client, writeClipboard } = show();
  fireEvent.click(
    await screen.findByRole('button', { name: 'Connect an editor' }),
  );
  const sheet = await screen.findByRole('dialog', {
    name: 'Connect an editor',
  });
  const connect = within(sheet).getByRole('button', { name: 'Connect' });
  expect(connect).toBeDisabled();
  fireEvent.click(within(sheet).getByRole('radio', { name: /Codex/ }));
  fireEvent.click(connect);

  const settings = await screen.findByRole('dialog', {
    name: 'Add Row-Bot to Codex',
  });
  expect(client.connect).toHaveBeenCalledWith('codex');
  expect(settings).toHaveTextContent('/home/person/.codex/config.toml');
  expect(settings).toHaveTextContent(
    'These settings contain no password or key.',
  );
  fireEvent.click(
    within(settings).getByRole('button', { name: 'Copy settings' }),
  );
  await waitFor(() =>
    expect(writeClipboard).toHaveBeenCalledWith(snippet.text),
  );

  fireEvent.click(
    within(settings).getByRole('button', { name: /Add it for me/ }),
  );
  const review = await screen.findByRole('dialog', {
    name: 'Add Row-Bot to Codex',
  });
  expect(
    await within(review).findByText(/adds its entry to this file/),
  ).toBeVisible();
  expect(review).toHaveTextContent(
    'A copy of the file is kept beside it first.',
  );
  expect(client.write).not.toHaveBeenCalled();
  fireEvent.click(
    within(review).getByRole('button', { name: 'Change the file' }),
  );
  await waitFor(() =>
    expect(client.write).toHaveBeenCalledWith('codex', preview.fingerprint),
  );
  expect(await screen.findByText(/Restart Codex to use Row-Bot/)).toBeVisible();
  expect(
    screen.getByText(
      '/home/person/.codex/config.toml.row-bot-backup-20261115-090000',
    ),
  ).toBeVisible();
});

it('says why a file Row-Bot will not change is left alone, and offers no write', async () => {
  const client = fixture();
  client.preview = vi.fn().mockResolvedValue({
    ...preview,
    action: 'unavailable',
    problem: 'config_not_plain',
    after: null,
  });
  show(client);
  fireEvent.click(
    await screen.findByRole('button', { name: 'Add Row-Bot to Cursor' }),
  );
  const settings = await screen.findByRole('dialog', {
    name: 'Add Row-Bot to Cursor',
  });
  fireEvent.click(
    await within(settings).findByRole('button', { name: /Add it for me/ }),
  );
  const review = await screen.findByRole('dialog', {
    name: 'Add Row-Bot to Cursor',
  });
  expect(await within(review).findByRole('alert')).toHaveTextContent(
    "won't change this file",
  );
  expect(
    within(review).queryByRole('button', { name: 'Change the file' }),
  ).toBeNull();
});

it('revokes an editor after a confirmation', async () => {
  const { client } = show();
  fireEvent.click(
    await screen.findByRole('button', { name: 'Disconnect Cursor' }),
  );
  const alert = await screen.findByRole('alertdialog', {
    name: 'Disconnect Cursor?',
  });
  expect(client.revoke).not.toHaveBeenCalled();
  fireEvent.click(within(alert).getByRole('button', { name: 'Disconnect' }));
  await waitFor(() => expect(client.revoke).toHaveBeenCalledWith('cursor'));
});

it('shows Zed its settings to paste, with no offer to write them', async () => {
  const client = fixture(
    editors.map((editor) =>
      editor.id === 'zed' ? { ...editor, connected: true } : editor,
    ),
  );
  show(client);
  fireEvent.click(
    await screen.findByRole('button', {
      name: 'Show how to add Row-Bot to Zed',
    }),
  );
  const settings = await screen.findByRole('dialog', {
    name: 'Add Row-Bot to Zed',
  });
  expect(await within(settings).findByText(/Copy this into/)).toBeVisible();
  expect(
    within(settings).queryByRole('button', { name: /Add it for me/ }),
  ).toBeNull();
});

it('shows Claude Code its own command to run, and never offers to change its file', async () => {
  const client = fixture();
  const command = {
    path: '',
    format: 'command' as const,
    text: 'claude mcp add --scope user --transport stdio row-bot -- row-bot mcp --editor claude-code\n',
  };
  client.connect = vi.fn(async () => ({
    editor: { ...editors[0], connected: true },
    snippet: command,
  }));
  const { writeClipboard } = show(client);
  fireEvent.click(
    await screen.findByRole('button', { name: 'Connect an editor' }),
  );
  const sheet = await screen.findByRole('dialog', {
    name: 'Connect an editor',
  });
  fireEvent.click(within(sheet).getByRole('radio', { name: /Claude Code/ }));
  fireEvent.click(within(sheet).getByRole('button', { name: 'Connect' }));

  const settings = await screen.findByRole('dialog', {
    name: 'Add Row-Bot to Claude Code',
  });
  expect(
    await within(settings).findByText(
      /Run this in a terminal, then restart Claude Code/,
    ),
  ).toBeVisible();
  expect(settings).toHaveTextContent('No password or key is in it.');
  expect(within(settings).getByLabelText('Command to run')).toHaveTextContent(
    'claude mcp add --scope user',
  );
  fireEvent.click(
    within(settings).getByRole('button', { name: 'Copy command' }),
  );
  await waitFor(() =>
    expect(writeClipboard).toHaveBeenCalledWith(command.text),
  );
  expect(
    within(settings).queryByRole('button', { name: /Add it for me/ }),
  ).toBeNull();
  expect(client.preview).not.toHaveBeenCalled();
});
