import { act, fireEvent, render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import type { ResourceView } from '../../api/types';
import ArtifactDesignPanel from './ArtifactDesignPanel';
import type { DesignControlsState } from './ArtifactDesignControls';
import {
  createArtifactDesignSessions,
  type DesignReceipt,
  type DesignSessionOwner,
} from './artifact-design-sessions';

const resource = {
  available: true,
  resource_revision: 'r1',
  binding: {
    kind: 'artifact',
    resource_id: 'design',
    binding_id: 'binding',
    revision: 'b1',
  },
} as ResourceView;
function fixture(mode = 'deck') {
  const snapshot = {
    identity: 'auth',
    conversationId: 'chat',
    conversationRevision: '1',
    loading: false,
    resources: [resource],
  };
  const listeners = new Set<() => void>();
  const state: DesignControlsState = {
    resource_id: 'design',
    resource_revision: 'r1',
    mode,
    page_id: 'first',
    section: 'elements',
    brand: {
      primary_color: '#112233',
      secondary_color: '#223344',
      accent_color: '#334455',
      bg_color: '#ffffff',
      text_color: '#000000',
      heading_font: 'Inter',
      body_font: 'Inter',
      logo_asset_id: '',
      logo_mode: 'auto',
      logo_scope: 'all',
      logo_position: 'top_right',
      logo_max_height: 72,
      logo_padding: 24,
    },
    element: {
      id: 'heading',
      tag: 'h1',
      styles: {},
      action: '',
      kind: 'text',
      text: 'Heading',
      alt: '',
      asset_id: '',
    },
    items: [],
    item_count: 0,
    next_cursor: null,
  };
  const success = (id: string): DesignReceipt => ({
    command_id: id,
    conversation_id: 'chat',
    binding_id: 'binding',
    binding_revision: 'b1',
    resource_id: 'design',
    status: 'completed',
    artifact_design: {
      resource_id: 'design',
      resource_revision: 'r1',
      operation: 'brand',
      status: 'saved',
      code: '',
    },
  });
  const owner: DesignSessionOwner = {
    getSnapshot: () => snapshot,
    subscribe: (listener) => {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
    load: vi.fn(async (_scope, options) => ({
      ...state,
      section: options.section,
    })),
    assetThumbnail: vi.fn(),
    review: vi.fn(async () => ({
      resource_id: 'design',
      resource_revision: 'r1',
      page_id: 'first',
      scope: 'page' as const,
      heuristic: true,
      score: 80,
      findings: [
        {
          id: 'finding',
          source: 'brand_lint',
          category: 'missing_alt',
          severity: 'low',
          message: 'Missing alternative text',
          suggested_fix: 'Add alt text',
          page_id: 'first',
          auto_fixable: true,
        },
      ],
      finding_count: 1,
      next_cursor: null,
    })),
    draftFix: vi.fn(async () => 'Review this local draft'),
    stageUpload: vi.fn(),
    presetReview: vi.fn(),
    execute: vi.fn(async (_scope, id) => success(id)),
    receipt: vi.fn(async () => null),
  };
  const sessions = createArtifactDesignSessions(owner),
    session = sessions.get('chat', resource),
    onDraftText = vi.fn();
  const props = {
    view: 'brand' as const,
    session,
    resourceRevision: 'r1',
    pageId: 'first',
    selectedElementId: 'heading',
    onSelectElement: vi.fn(),
    onSelectionLost: vi.fn(),
    onReload: vi.fn(),
    visible: true,
    onDraftText,
  };
  return {
    owner,
    state,
    snapshot,
    success,
    session,
    sessions,
    props,
    notify: () => listeners.forEach((listener) => listener()),
  };
}

it.each(['deck', 'document', 'landing', 'app_mockup', 'storyboard'])(
  'opens %s controls passively and retains a brand draft through full remount',
  async (mode) => {
    const f = fixture(mode);
    const first = render(<ArtifactDesignPanel {...f.props} />);
    await screen.findByRole('region', { name: 'Colours' });
    fireEvent.change(screen.getByLabelText('Primary colour'), {
      target: { value: '#445566' },
    });
    first.unmount();
    render(<ArtifactDesignPanel {...f.props} />);
    await screen.findByRole('region', { name: 'Colours' });
    expect(screen.getByLabelText('Primary colour')).toHaveValue('#445566');
    expect(f.owner.execute).not.toHaveBeenCalled();
    expect(f.owner.stageUpload).not.toHaveBeenCalled();
  },
);

it.each(['deck', 'document', 'landing', 'app_mockup', 'storyboard'])(
  'offers an interaction for the selection only where %s designs have them',
  async (mode) => {
    const f = fixture(mode);
    render(<ArtifactDesignPanel {...f.props} view="selection" />);
    await screen.findByText('Heading');
    expect(
      screen.queryByRole('button', { name: 'Apply interaction' }) !== null,
    ).toBe(['landing', 'app_mockup', 'storyboard'].includes(mode));
  },
);

it('retains pending original command through remount and accepts its late completion once', async () => {
  const f = fixture();
  let finish!: (value: DesignReceipt) => void;
  vi.mocked(f.owner.execute).mockReturnValue(
    new Promise((resolve) => {
      finish = resolve;
    }),
  );
  const first = render(<ArtifactDesignPanel {...f.props} />);
  await screen.findByRole('region', { name: 'Colours' });
  fireEvent.change(screen.getByLabelText('Primary colour'), {
    target: { value: '#445566' },
  });
  fireEvent.blur(screen.getByLabelText('Primary colour'));
  const id = f.session.getSnapshot().attempt!.commandId;
  first.unmount();
  render(<ArtifactDesignPanel {...f.props} />);
  await screen.findByText('Your last change is still being saved.');
  expect(screen.getByLabelText('Primary colour')).toBeDisabled();
  await act(async () => finish(f.success(id)));
  await screen.findByText('Saved.');
  expect(screen.queryByText(/last change/)).toBeNull();
  expect(f.owner.execute).toHaveBeenCalledTimes(1);
});

it('keeps uncertainty visible across remount and only explicitly checks the original receipt', async () => {
  const f = fixture();
  vi.mocked(f.owner.execute).mockRejectedValue(new Error('Lost response'));
  const first = render(<ArtifactDesignPanel {...f.props} />);
  await screen.findByRole('region', { name: 'Colours' });
  fireEvent.change(screen.getByLabelText('Primary colour'), {
    target: { value: '#445566' },
  });
  await act(async () =>
    fireEvent.blur(screen.getByLabelText('Primary colour')),
  );
  first.unmount();
  render(<ArtifactDesignPanel {...f.props} />);
  await screen.findByText(/New changes wait until it can/);
  expect(f.owner.receipt).not.toHaveBeenCalled();
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Check now' })),
  );
  expect(f.owner.receipt).toHaveBeenCalledTimes(1);
  expect(f.owner.execute).toHaveBeenCalledTimes(1);
});

it('says once that a lost change never arrived, and one press applies the kept choice', async () => {
  const f = fixture();
  vi.mocked(f.owner.execute).mockRejectedValueOnce(new Error('Lost response'));
  render(<ArtifactDesignPanel {...f.props} />);
  const colour = await screen.findByLabelText('Primary colour');
  fireEvent.change(colour, { target: { value: '#445566' } });
  await act(async () => fireEvent.blur(colour));
  expect(screen.getByText(/couldn't confirm your last change/)).toBeVisible();
  expect(screen.queryByText("That didn't work")).toBeNull();

  await act(async () => f.session.recover(true));

  expect(screen.queryByText(/your last change/)).toBeNull();
  expect(screen.getAllByText(/nothing was changed/)).toHaveLength(1);
  expect(colour).toHaveValue('#445566');
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Apply it again' })),
  );
  expect(f.owner.execute).toHaveBeenCalledTimes(2);
  const [lost, again] = vi.mocked(f.owner.execute).mock.calls;
  expect(again[1]).not.toBe(lost[1]);
  expect(again[3]).toEqual(lost[3]);
  expect(screen.queryByText(/nothing was changed/)).toBeNull();
});

it('says one plain thing about a lost change, whatever becomes of it', async () => {
  const f = fixture();
  vi.mocked(f.owner.execute).mockRejectedValueOnce(new Error('Lost response'));
  const view = render(<ArtifactDesignPanel {...f.props} offline />);
  const colour = await screen.findByLabelText('Primary colour');
  fireEvent.change(colour, { target: { value: '#445566' } });
  await act(async () => fireEvent.blur(colour));
  const id = f.session.getSnapshot().attempt!.commandId;
  const said = () =>
    screen.getByRole('group', { name: 'Your last change' }).textContent;
  // It promises a look by itself only while the lost connection makes for one.
  expect(said()).toContain('It checks by itself once the connection is back');
  expect(said()).not.toContain(id);
  view.rerender(<ArtifactDesignPanel {...f.props} />);
  expect(said()).not.toContain('by itself');

  const check = async () =>
    act(async () =>
      fireEvent.click(screen.getByRole('button', { name: 'Check now' })),
    );
  vi.mocked(f.owner.receipt).mockRejectedValue(new Error('offline'));
  await act(async () => f.session.recover(true));
  // Nobody asked yet.
  expect(said()).toContain("Row-Bot couldn't confirm your last change");
  await check();
  expect(said()).toContain("still can't tell whether your last change was");

  vi.mocked(f.owner.receipt).mockResolvedValueOnce({
    command_id: id,
    status: 'rejected',
    code: 'artifact_busy',
  });
  await check();
  expect(said()).toContain('so nothing was changed');
  expect(screen.queryByText("That didn't work")).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'OK' }));
  expect(colour).toHaveValue('#445566');
  expect(f.owner.execute).toHaveBeenCalledOnce();

  // The choice is still there; this time it is saved, but the answer is lost.
  vi.mocked(f.owner.execute).mockRejectedValueOnce(new Error('Lost response'));
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Apply it again' })),
  );
  vi.mocked(f.owner.receipt).mockImplementationOnce(async (_scope, again) =>
    f.success(again),
  );
  await check();
  expect(await screen.findByText('Your last change was saved.')).toBeVisible();
  expect(f.owner.execute).toHaveBeenCalledTimes(2);
});

it('does not resurrect a private draft or pending command after auth loss and late success', async () => {
  const f = fixture();
  let finish!: (value: DesignReceipt) => void;
  vi.mocked(f.owner.execute).mockReturnValue(
    new Promise((resolve) => {
      finish = resolve;
    }),
  );
  render(<ArtifactDesignPanel {...f.props} />);
  await screen.findByRole('region', { name: 'Colours' });
  fireEvent.change(screen.getByLabelText('Primary colour'), {
    target: { value: '#445566' },
  });
  fireEvent.blur(screen.getByLabelText('Primary colour'));
  const id = f.session.getSnapshot().attempt!.commandId;
  act(() => {
    f.snapshot.identity = 'someone-else';
    f.notify();
  });
  await act(async () => finish(f.success(id)));
  expect(screen.getByText('Design access changed')).toBeInTheDocument();
  expect(f.session.getSnapshot().attempt).toBeNull();
  expect(f.session.form.getSnapshot().brand).toBeNull();
});

it('blocks a stale draft until the user explicitly discards it', async () => {
  const f = fixture();
  const view = render(<ArtifactDesignPanel {...f.props} />);
  await screen.findByRole('region', { name: 'Colours' });
  fireEvent.change(screen.getByLabelText('Primary colour'), {
    target: { value: '#445566' },
  });
  f.state.resource_revision = 'r2';
  view.rerender(<ArtifactDesignPanel {...f.props} resourceRevision="r2" />);
  await screen.findByText(/unsaved change belongs to another page/);
  expect(screen.getByLabelText('Primary colour')).toBeDisabled();
  fireEvent.click(
    screen.getByRole('button', { name: 'Discard unsaved change' }),
  );
  await screen.findByRole('region', { name: 'Colours' });
  expect(screen.getByLabelText('Primary colour')).toHaveValue('#112233');
  expect(f.owner.execute).not.toHaveBeenCalled();
});

it('drafts into the existing composer only after the explicit button and never executes a design command', async () => {
  const f = fixture();
  vi.mocked(f.owner.review).mockImplementation(async () => ({
    resource_id: 'design',
    resource_revision: 'r1',
    page_id: 'first',
    scope: 'page' as const,
    heuristic: true,
    score: 80,
    findings: [
      {
        id: 'finding',
        source: 'critique',
        category: 'hierarchy',
        severity: 'low',
        message: 'Weak hierarchy',
        suggested_fix: 'Make the title larger',
        page_id: 'first',
        auto_fixable: false,
      },
    ],
    finding_count: 1,
    next_cursor: null,
  }));
  render(<ArtifactDesignPanel {...f.props} view="review" />);
  const ask = await screen.findByRole('button', { name: /Ask Row-Bot to fix/ });
  expect(f.props.onDraftText).not.toHaveBeenCalled();
  await act(async () => fireEvent.click(ask));
  expect(f.props.onDraftText).toHaveBeenCalledWith('Review this local draft');
  expect(f.owner.execute).not.toHaveBeenCalled();
});

it('shows every item of a library section across its pages', async () => {
  const f = fixture();
  vi.mocked(f.owner.load).mockImplementation(async (_scope, options) => ({
    ...f.state,
    section: options.section,
    items:
      options.section === 'assets'
        ? Array.from({ length: options.cursor ? 3 : 50 }, (_, index) => ({
            id: `${options.cursor ? 'tail' : 'head'}-${index}`,
            label: `${options.cursor ? 'Later' : 'Earlier'} ${index}`,
            kind: 'video',
            detail: '',
            available: true,
          }))
        : [],
    item_count: options.section === 'assets' ? 53 : 0,
    next_cursor:
      options.section === 'assets' && !options.cursor ? 'next' : null,
  }));
  render(<ArtifactDesignPanel {...f.props} view="library" />);
  fireEvent.click(await screen.findByRole('button', { name: /^Your images/ }));
  expect(await screen.findByText('Later 2')).toBeInTheDocument();
  expect(screen.getByText('Earlier 0')).toBeInTheDocument();
  expect(
    screen.getByRole('list', { name: 'Library items' }).children,
  ).toHaveLength(53);
});

it('replaces review pages without hiding later findings and exposes First findings page', async () => {
  const f = fixture();
  vi.mocked(f.owner.review).mockImplementation(async (_scope, options) => ({
    resource_id: 'design',
    resource_revision: 'r1',
    page_id: 'first',
    scope: 'page',
    heuristic: true,
    score: 80,
    findings: Array.from({ length: 50 }, (_, index) => ({
      id: `${options.cursor ? 'later' : 'first'}-${index}`,
      source: 'brand_lint',
      category: 'spacing',
      severity: 'low',
      message: `${options.cursor ? 'Later' : 'First'} finding ${index}`,
      suggested_fix: 'Review layout',
      page_id: 'first',
      auto_fixable: false,
    })),
    finding_count: 100,
    next_cursor: options.cursor ? null : 'next',
  }));
  render(<ArtifactDesignPanel {...f.props} view="review" />);
  await act(async () =>
    fireEvent.click(
      await screen.findByRole('button', { name: 'Next findings page' }),
    ),
  );
  expect(screen.queryByText('First finding 0')).not.toBeInTheDocument();
  expect(screen.getAllByRole('listitem')).toHaveLength(50);
  await act(async () =>
    fireEvent.click(
      screen.getByRole('button', { name: 'First findings page' }),
    ),
  );
  expect(screen.getByText('First finding 0')).toBeInTheDocument();
  expect(screen.queryByText('Later finding 0')).not.toBeInTheDocument();
});

it('preserves the selected local asset and name through remount without uploading', async () => {
  const f = fixture();
  const first = render(<ArtifactDesignPanel {...f.props} view="library" />);
  fireEvent.click(await screen.findByRole('button', { name: /^Your images/ }));
  const file = new File(['123'], 'local.png', { type: 'image/png' });
  await screen.findByLabelText('Choose asset');
  fireEvent.change(screen.getByLabelText('Choose asset'), {
    target: { files: [file] },
  });
  first.unmount();
  render(<ArtifactDesignPanel {...f.props} view="library" />);
  fireEvent.click(await screen.findByRole('button', { name: /^Your images/ }));
  await screen.findByLabelText('Choose asset');
  expect(f.session.form.getSnapshot().file).toBe(file);
  expect(screen.getByText('Chosen: local.png')).toBeInTheDocument();
  expect(f.owner.stageUpload).not.toHaveBeenCalled();
  expect(screen.getByRole('button', { name: 'Add asset' })).toBeEnabled();
});

it('does not discard an unrelated unsaved brand draft when an asset upload succeeds', async () => {
  const f = fixture();
  vi.mocked(f.owner.stageUpload).mockResolvedValue({
    upload_id: 'owned',
    size_bytes: 3,
    sha256: 'a'.repeat(64),
  });
  vi.mocked(f.owner.execute).mockImplementation(async (_scope, id) => ({
    ...f.success(id),
    artifact_design: {
      ...f.success(id).artifact_design!,
      operation: 'asset_upload',
    },
  }));
  const view = render(<ArtifactDesignPanel {...f.props} />);
  await screen.findByRole('region', { name: 'Colours' });
  fireEvent.change(screen.getByLabelText('Primary colour'), {
    target: { value: '#445566' },
  });
  view.rerender(<ArtifactDesignPanel {...f.props} view="library" />);
  fireEvent.click(await screen.findByRole('button', { name: /^Your images/ }));
  await screen.findByLabelText('Choose asset');
  fireEvent.change(screen.getByLabelText('Choose asset'), {
    target: { files: [new File(['123'], 'asset.png')] },
  });
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Add asset' })),
  );
  view.rerender(<ArtifactDesignPanel {...f.props} view="brand" />);
  expect(await screen.findByLabelText('Primary colour')).toHaveValue('#445566');
  expect(f.session.form.getSnapshot().dirtyFields).toEqual(['brand']);
  expect(f.session.form.getSnapshot().dirtySource).not.toBeNull();
});
