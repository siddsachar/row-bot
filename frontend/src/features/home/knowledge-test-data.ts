/** Knowledge's test data and helpers, shared by its component tests. */
import { act, screen, within } from '@testing-library/react';
import type userEvent from '@testing-library/user-event';
import { onTestFinished, vi } from 'vitest';
import type {
  KnowledgeDreamState,
  KnowledgeGraphNode,
  KnowledgeGraphSnapshot,
  KnowledgeHomeProps,
  KnowledgeNodeDetail,
} from './KnowledgeHome';
import { PHONE_LAYOUT } from '../../ui/use-media';

export const revision = 'a'.repeat(64);

/**
 * Browsers compute the absolutely positioned `.visually-hidden` as a block, so
 * its words stay apart from the text beside them in an accessible name. jsdom
 * has no layout, so this models that for the rest of the current test.
 */
export function blockVisuallyHidden() {
  const style = document.createElement('style');
  style.textContent = '.visually-hidden { display: block; }';
  document.head.append(style);
  onTestFinished(() => style.remove());
}

export const populated: KnowledgeGraphSnapshot = {
  schema_version: 1,
  availability: 'available',
  revision,
  nodes: [
    {
      id: 'user',
      revision,
      subject: 'User',
      description: 'The user hub',
      entity_type: 'person',
      source: 'manual',
      updated_at: '2026-09-19T10:00:00Z',
      relation_count: 1,
      orphan: false,
      is_user: true,
      status: 'active',
      tier: 'core',
    },
    {
      id: 'alpha',
      revision,
      subject: 'Alpha project',
      description: 'A saved project fact',
      entity_type: 'fact',
      source: 'extraction',
      updated_at: '2026-09-18T10:00:00Z',
      relation_count: 1,
      orphan: false,
      is_user: false,
      status: 'needs_review',
      tier: 'episodic',
    },
    {
      id: 'quiet',
      revision,
      subject: 'Quiet preference',
      description: 'An isolated document memory',
      entity_type: 'preference',
      source: 'document',
      updated_at: '2026-05-01T10:00:00Z',
      relation_count: 0,
      orphan: true,
      is_user: false,
      status: 'archived',
      tier: 'resource',
    },
  ],
  edges: [
    {
      id: 'user-alpha',
      source_id: 'user',
      target_id: 'alpha',
      relation_type: 'works_on',
      updated_at: '2026-09-19T10:00:00Z',
    },
  ],
  total_entities: 3,
  total_relations: 1,
  shown_entities: 3,
  shown_relations: 1,
  truncated: false,
  center_id: 'user',
  entity_types: ['fact', 'person', 'preference'],
  sources: ['document', 'extraction', 'manual'],
  status_counts: { active: 1, needs_review: 1, superseded: 0, archived: 1 },
  project: '',
  saved_entities: 3,
  project_counts: {},
  left_out: 0,
};

/** Every saved memory, counted as the server counts them. */
export function savedMemories(
  nodes: KnowledgeGraphNode[],
): KnowledgeGraphSnapshot {
  const counts: Record<string, number> = {};
  for (const id of nodes.flatMap((node) => node.project_ids ?? []))
    counts[id] = (counts[id] ?? 0) + 1;
  return {
    ...populated,
    nodes,
    total_entities: nodes.length,
    shown_entities: nodes.length,
    saved_entities: nodes.length,
    project_counts: counts,
    left_out: nodes.filter((node) => node.project_ids === null).length,
  };
}

export const empty: KnowledgeGraphSnapshot = {
  ...populated,
  nodes: [],
  edges: [],
  total_entities: 0,
  total_relations: 0,
  shown_entities: 0,
  shown_relations: 0,
  center_id: null,
  entity_types: [],
  sources: [],
  status_counts: {},
  saved_entities: 0,
};

export const idleDream: KnowledgeDreamState = {
  available: true,
  enabled: true,
  state: 'idle',
  message: '',
};

export function detail(id = 'alpha'): KnowledgeNodeDetail {
  if (id === 'user')
    return {
      id,
      revision,
      subject: 'User',
      description: 'The person Row-Bot works for',
      entity_type: 'person',
      source: 'manual',
      updated_at: '2026-09-19T10:00:00Z',
      relation_count: 1,
      status: 'active',
      tier: 'core',
      relations: [
        {
          relation_type: 'works_on',
          direction: 'outgoing',
          peer_id: 'alpha',
          peer_subject: 'Alpha project',
        },
      ],
    };
  return {
    id,
    revision,
    subject: id === 'alpha' ? 'Alpha project' : 'Quiet preference',
    description: '<img src=x onerror=sentinel()>',
    entity_type: id === 'alpha' ? 'fact' : 'preference',
    source: id === 'alpha' ? 'chat' : 'document:notes.txt',
    updated_at: '2026-09-19T10:00:00Z',
    relation_count: 1,
    status: 'active',
    tier: 'episodic',
    confidence: 0.82,
    aliases: ['Project A'],
    tags: ['important'],
    relations: [
      { relation_type: 'owned_by', peer_id: 'user', peer_subject: 'User' },
    ],
  };
}

export function props(
  overrides: Partial<KnowledgeHomeProps> = {},
): KnowledgeHomeProps {
  return {
    snapshot: populated,
    loading: false,
    error: '',
    reload: vi.fn(),
    loadDetail: vi.fn(async (id) => detail(id)),
    onEdit: vi.fn(),
    dream: idleDream,
    onDream: vi.fn(),
    ...overrides,
  };
}

/** Memory names listed in the table, in order (header and spacers excluded). */
export function listedMemories() {
  const table = screen.getByRole('table', { name: 'Knowledge entities' });
  const [, body] = within(table).getAllByRole('rowgroup');
  return within(body)
    .queryAllByRole('button')
    .map((button) => button.textContent);
}

export function stats() {
  return screen.getByLabelText('Knowledge statistics');
}

export async function openFilters(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByRole('button', { name: 'Filters' }));
  return screen.findByRole('dialog', { name: 'Memory filters' });
}

/** The items of one of the header's menus (Add or More Knowledge actions). */
export async function openMenu(
  user: ReturnType<typeof userEvent.setup>,
  name: 'Add' | 'More Knowledge actions',
) {
  await user.click(screen.getByRole('button', { name }));
  return screen.findByRole('menu');
}

/** Choose one item of a header menu. */
export async function chooseFrom(
  user: ReturnType<typeof userEvent.setup>,
  name: 'Add' | 'More Knowledge actions',
  item: string,
) {
  const menu = await openMenu(user, name);
  await user.click(within(menu).getByRole('menuitem', { name: item }));
}

/** Switch Knowledge to one of its views. */
export async function openView(
  user: ReturnType<typeof userEvent.setup>,
  name: 'Memories' | 'Documents' | 'Review' | 'Activity',
) {
  const views = screen.getByRole('radiogroup', { name: 'Knowledge view' });
  await user.click(within(views).getByRole('radio', { name }));
}

export async function openMemory(
  user: ReturnType<typeof userEvent.setup>,
  subject: string,
) {
  await user.click(screen.getByRole('button', { name: subject }));
  return screen.findByRole('dialog', { name: subject });
}

/** The window's width as `usePhone` reads it; changing it tells listeners. */
export function windowWidth(initial: number) {
  const media = vi.mocked(window.matchMedia);
  const original = media.getMockImplementation();
  const listeners = new Set<() => void>();
  let width = initial;
  media.mockImplementation(
    (query: string) =>
      ({
        get matches() {
          return query === PHONE_LAYOUT && width < 768;
        },
        media: query,
        addEventListener: (_: string, listener: () => void) =>
          listeners.add(listener),
        removeEventListener: (_: string, listener: () => void) =>
          listeners.delete(listener),
      }) as unknown as MediaQueryList,
  );
  onTestFinished(() => {
    media.mockImplementation(original!);
  });
  return (next: number) =>
    act(() => {
      width = next;
      listeners.forEach((listener) => listener());
    });
}

/** The phone list's rows, by memory name, in order. */
export function phoneRows() {
  const list = screen.getByRole('list', { name: 'Memories' });
  return within(list)
    .getAllByRole('listitem')
    .map((row) => row.querySelector('.phone-row-title')?.textContent);
}

export const imported: KnowledgeGraphSnapshot = {
  ...populated,
  nodes: [
    ...populated.nodes,
    {
      id: 'metric',
      revision,
      subject: 'Prefers metric units',
      description: 'Kilometres and Celsius',
      entity_type: 'preference',
      source: 'import',
      source_label: 'ChatGPT',
      updated_at: '2026-09-20T10:00:00Z',
      relation_count: 0,
      orphan: true,
      is_user: false,
      status: 'active',
      tier: 'semantic',
    },
  ],
  total_entities: 4,
  sources: ['document', 'extraction', 'import', 'manual'],
};
