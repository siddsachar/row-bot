import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { ClientController } from '../../api/controller';
import type { VideoProjectView } from '../../api/types';
import type { ClientPlatform } from '../../platform';
import { RuntimeContext } from '../../runtime';
import { OverlayProvider } from '../../ui/overlays';
import VideoPanel from './VideoPanel';
import { forgetVideosOf } from './video-drafts';
import { VideoProjectCard } from './VideoProjectCard';
import { onVideoRequest, type VideoRequest } from './open-video';

const AT = new Date().toISOString();

function view(patch: Partial<VideoProjectView> = {}): VideoProjectView {
  return {
    project_id: 'vid-1a2b3c4d',
    conversation_id: 'conversation-a',
    title: 'Launch demo',
    latest: 2,
    versions: [
      { number: 2, at: AT, by: 'row-bot', note: 'Shorter intro' },
      { number: 1, at: AT, by: 'row-bot', note: 'First cut' },
    ],
    number: 2,
    scenes: [
      {
        scene_id: 's0a0a0a',
        source: 'signup.mp4',
        start: 1,
        end: 4,
        speed: 1,
        zoom: null,
        card: 'Sign up',
        line: 'First, sign up.',
        voiced: true,
        at: 0,
        length: 3,
      },
      {
        scene_id: 's0b0b0b',
        source: 'pricing.mp4',
        start: 0,
        end: null,
        speed: 2,
        zoom: [0.5, 0, 0.5, 0.5],
        card: '',
        line: 'Then pick a plan.',
        voiced: true,
        at: 3,
        length: 2.5,
      },
    ],
    changed: ['s0a0a0a'],
    music: '',
    music_volume: 0.3,
    captions: false,
    voice_lines: true,
    status: 'made',
    problem: '',
    edit: {
      edit_id: 'edit-00000001',
      conversation_id: 'conversation-a',
      kind: 'video',
      summary: 'Joined 2 videos and cut 2 scenes',
      status: 'saved',
      progress: 1,
      download_received: null,
      download_total: null,
      started_at: AT,
      ended_at: AT,
      seconds: 4,
      duration_seconds: 5.5,
      output_name: 'Launch demo v2.mp4',
      media_ref: 'conversation-a:launch',
      mime_type: 'video/mp4',
      size_bytes: 2048,
      frame_count: 0,
      stopped_by: '',
      problem: '',
      detail: '',
      ffmpeg: null,
    },
    checks: [
      'Length 0:05, 1280×720.',
      'Sound: present (average -18 dB, peak -2 dB).',
    ],
    checks_passed: true,
    aspect: '',
    exports: [],
    brand: true,
    ...patch,
  };
}

beforeEach(() => {
  vi.stubGlobal('URL', {
    ...URL,
    createObjectURL: () => 'blob:launch',
    revokeObjectURL: () => undefined,
  });
});
afterEach(() => {
  sessionStorage.clear();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function controllerFor(shown: VideoProjectView) {
  const current = { value: shown };
  const controller = {
    subscribe: () => () => {},
    getSnapshot: () => ({
      status: 'ready',
      conversation: { id: 'conversation-a', revision: '7' },
    }),
    videoProject: vi.fn(async () => current.value),
    changeVideoProject: vi.fn(async (_id: string, change) => {
      current.value = view({
        number: 3,
        latest: 3,
        status: 'voicing',
        scenes: change.scenes.map(
          (scene: VideoProjectView['scenes'][number]) => ({
            ...shown.scenes.find((item) => item.scene_id === scene.scene_id)!,
            ...scene,
          }),
        ),
      });
      return current.value;
    }),
    restoreVideoProject: vi.fn(async () => view({ number: 3, latest: 3 })),
    download: vi.fn(async () => new Blob(['mp4'], { type: 'video/mp4' })),
    mediaAddress: vi.fn(
      async (reference: string, _signal?: AbortSignal, webm = false) =>
        `/media/${reference}${webm ? '-webm' : ''}`,
    ),
    videoSceneFrame: vi.fn(async () => new Blob(['jpeg'])),
    controlsSettled: vi.fn(async () => undefined),
    workspaceFor: vi.fn(async () => ({
      revision: '7',
      controls: {
        model_selection: { provider_id: 'fixture', model_ref: 'fixture::m' },
      },
    })),
    intent: vi.fn(async () => ({ status: 'accepted' })),
    showLatest: vi.fn(),
    outputs: vi.fn(async (filter: { conversation_id?: string }) => ({
      items: filter.conversation_id
        ? [{ name: 'our song.mp3' }]
        : [
            {
              name: 'our song.mp3',
              conversation_id: 'conversation-a',
              ref: 'conversation-a:1',
            },
            {
              name: 'road trip.mp3',
              conversation_id: 'conversation-b',
              ref: 'conversation-b:2',
            },
            {
              name: 'road trip.mp3',
              conversation_id: 'conversation-c',
              ref: 'conversation-c:3',
            },
          ],
    })),
    upload: vi.fn(async (_conversation: string, file: File) => ({
      name: file.name,
    })),
    settingsSnapshot: vi.fn(async () => ({
      voice: {
        tts_voice_options: [
          { value: 'af_bella', label: 'Bella (American Female)' },
          { value: 'bf_emma', label: 'Emma (British Female)' },
        ],
      },
    })),
  } as unknown as ClientController & Record<string, ReturnType<typeof vi.fn>>;
  return { controller };
}

function setup(
  shown: VideoProjectView = view(),
  platform = {} as ClientPlatform,
) {
  const { controller } = controllerFor(shown);
  render(
    <RuntimeContext.Provider value={{ controller, platform }}>
      <OverlayProvider>
        <VideoPanel
          conversationId="conversation-a"
          projectId="vid-1a2b3c4d"
          visible
        />
      </OverlayProvider>
    </RuntimeContext.Provider>,
  );
  return { controller };
}

it('plays the made video above its scenes, each with its line, speed and what changed', async () => {
  setup();
  const panel = await screen.findByRole('region', {
    name: 'Launch demo video',
  });
  await waitFor(() =>
    expect(
      within(panel).getByLabelText('Launch demo, version 2'),
    ).toHaveAttribute('src', '/media/conversation-a:launch'),
  );
  const scenes = within(panel).getAllByRole('listitem').slice(0, 2);
  expect(scenes[0]).toHaveAttribute('data-changed', 'true');
  expect(scenes[1]).not.toHaveAttribute('data-changed');
  expect(within(scenes[1]).getByText('2.5 s')).toBeVisible();
  expect(within(scenes[1]).getByLabelText('Scene 2 speed')).toHaveValue('2');
  expect(within(scenes[0]).getByLabelText('Scene 1 line')).toHaveValue(
    'First, sign up.',
  );
  expect(
    within(panel).getByRole('region', { name: 'Review' }),
  ).toHaveTextContent('Ready to share');
});

it('saves edits as a new version made on the one shown, and offers nothing until something changed', async () => {
  const { controller } = setup();
  const line = await screen.findByLabelText('Scene 2 line');
  expect(
    screen.queryByRole('group', { name: 'Unsaved changes' }),
  ).not.toBeInTheDocument();
  await userEvent.clear(line);
  // Pasted: typed key by key, each keystroke renders the whole panel again.
  await userEvent.paste('Then pick the plan that fits.');
  await userEvent.click(
    screen.getByRole('button', { name: 'Move scene 2 up' }),
  );
  await userEvent.click(screen.getByRole('button', { name: 'Save and make' }));
  expect(controller.changeVideoProject).toHaveBeenCalledWith('vid-1a2b3c4d', {
    base: 2,
    brand: true,
    captions: false,
    voice: '',
    note: 'Edited in the panel',
    scenes: [
      expect.objectContaining({
        scene_id: 's0b0b0b',
        line: 'Then pick the plan that fits.',
      }),
      expect.objectContaining({ scene_id: 's0a0a0a', line: 'First, sign up.' }),
    ],
  });
  expect(await screen.findByText('Voicing')).toBeVisible();
});

it('a scene’s shot is picked on its card and sent, the others kept (V15)', async () => {
  const { controller } = setup();
  const shot = await screen.findByLabelText('Scene 1 shot');
  expect(shot).toHaveValue('');
  await userEvent.selectOptions(shot, 'Close');
  await userEvent.click(screen.getByRole('button', { name: 'Save and make' }));
  expect(controller.changeVideoProject).toHaveBeenCalledWith(
    'vid-1a2b3c4d',
    expect.objectContaining({
      scenes: [
        expect.objectContaining({ scene_id: 's0a0a0a', shot: 'close' }),
        expect.objectContaining({ scene_id: 's0b0b0b', shot: '' }),
      ],
    }),
  );
});

it('goes back a version in one tap, and Post to X asks Row-Bot in the chat', async () => {
  const { controller } = setup();
  await userEvent.click(
    await screen.findByRole('button', { name: 'Back to the version before' }),
  );
  expect(controller.restoreVideoProject).toHaveBeenCalledWith(
    'vid-1a2b3c4d',
    1,
  );
  await userEvent.click(
    await screen.findByRole('button', { name: 'Post to X' }),
  );
  await waitFor(() => expect(controller.intent).toHaveBeenCalled());
  const [conversation, kind, body] = (
    controller.intent as unknown as ReturnType<typeof vi.fn>
  ).mock.calls[0];
  expect([conversation, kind]).toEqual([
    'conversation-a',
    'conversation.submit',
  ]);
  expect(body.text).toContain('(vid-1a2b3c4d) to X. Show me the post first.');
});

it("the chat's card says how the video stands, plays it, and opens it beside the chat", async () => {
  const opened: VideoRequest[] = [];
  const stop = onVideoRequest((request) => {
    opened.push(request);
    return true;
  });
  const mediaAddress = vi.fn(
    async (reference: string) => `/media/${reference}`,
  );
  const controller = {
    subscribe: () => () => {},
    getSnapshot: () => ({ status: 'ready' }),
    videoProject: vi.fn(async () => view()),
    mediaAddress,
  } as unknown as ClientController;
  const { container } = render(
    <RuntimeContext.Provider
      value={{ controller, platform: {} as ClientPlatform }}
    >
      <OverlayProvider>
        <VideoProjectCard
          projectId="vid-1a2b3c4d"
          conversationId="conversation-a"
        />
      </OverlayProvider>
    </RuntimeContext.Provider>,
  );
  const card = await screen.findByRole('group', {
    name: 'Launch demo · video',
  });
  expect(card).toHaveTextContent('Made');
  expect(card).toHaveTextContent('Version 2 of 2');
  // The made version plays in the card: the draft is looked at in the chat.
  await waitFor(() =>
    expect(container.querySelector('video')).toHaveAttribute(
      'src',
      `/media/${view().edit?.media_ref}`,
    ),
  );
  await userEvent.click(within(card).getByRole('button', { name: 'Open' }));
  expect(opened).toEqual([
    {
      conversationId: 'conversation-a',
      projectId: 'vid-1a2b3c4d',
      title: 'Launch demo',
    },
  ]);
  stop();
});

it("the chat's card follows what is made in the panel, also once the panel is closed (U74)", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    let now: VideoProjectView = storyboard({
      title: 'Launch demo',
      scenes: view().scenes,
    });
    const { controller } = controllerFor(now);
    const rendering = view({ number: 1, latest: 1, status: 'rendering' });
    vi.mocked(controller.videoProject).mockImplementation(async () => now);
    controller.makeVideoProject = vi.fn(async () => (now = rendering));
    const both = (panel: boolean) => (
      <RuntimeContext.Provider
        value={{ controller, platform: {} as ClientPlatform }}
      >
        <OverlayProvider>
          <VideoProjectCard
            projectId="vid-1a2b3c4d"
            conversationId="conversation-a"
          />
          {panel && (
            <VideoPanel
              conversationId="conversation-a"
              projectId="vid-1a2b3c4d"
              visible
            />
          )}
        </OverlayProvider>
      </RuntimeContext.Provider>
    );
    const { rerender } = render(both(true));
    const card = await screen.findByRole('group', {
      name: 'Launch demo · video',
    });
    await waitFor(() => expect(card).toHaveTextContent('Storyboard'));
    fireEvent.click(await screen.findByRole('button', { name: 'Make video' }));
    await waitFor(() => expect(card).toHaveTextContent('Making'));
    rerender(both(false));
    now = view({ number: 1, latest: 1 });
    await vi.advanceTimersByTimeAsync(2600);
    await waitFor(() => expect(card).toHaveTextContent('Made'));
    expect(card.querySelector('.recording-card-preview')).not.toBeNull();
  } finally {
    vi.useRealTimers();
  }
});

it('a version narrated as a whole shows its narration on the timeline, not each scene’s line', async () => {
  vi.spyOn(window, 'matchMedia').mockImplementation(
    (query: string) =>
      ({
        matches: query === '(min-width: 768px)',
        media: query,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      }) as unknown as MediaQueryList,
  );
  setup(view({ number: 5, latest: 5, narration: 'launch-script.wav' }));
  await userEvent.click(await screen.findByRole('radio', { name: 'Timeline' }));
  const timeline = screen.getByRole('application', { name: /^Timeline/ });
  expect(within(timeline).getByLabelText('Narration')).toHaveTextContent(
    'launch-script.wav',
  );
  expect(within(timeline).queryByLabelText('Voice')).not.toBeInTheDocument();
});

it('a title card scene sets how long it shows, with no speed or trim', async () => {
  const card = {
    ...view().scenes[0],
    scene_id: 's0c0c0c',
    source: '',
    start: 0,
    end: 3,
    card: 'Row-Bot 5.3',
    line: '',
  };
  // A version no earlier test left unsaved edits on.
  const { controller } = setup(
    view({ number: 5, latest: 5, scenes: [card, view().scenes[1]] }),
  );
  const seconds = await screen.findByLabelText('Scene 1 lasts, in seconds');
  expect(seconds).toHaveValue(3);
  expect(screen.queryByLabelText('Scene 1 speed')).not.toBeInTheDocument();
  expect(screen.getByText('A title card on your brand colour')).toBeVisible();
  expect(screen.getByLabelText('Scene 2 speed')).toHaveValue('2');
  fireEvent.change(seconds, { target: { value: '4' } });
  await userEvent.click(screen.getByRole('button', { name: 'Save and make' }));
  expect(controller.changeVideoProject).toHaveBeenCalledWith(
    'vid-1a2b3c4d',
    expect.objectContaining({
      scenes: [
        expect.objectContaining({ scene_id: 's0c0c0c', source: '', end: 4 }),
        expect.objectContaining({ scene_id: 's0b0b0b' }),
      ],
    }),
  );
});

it('the timeline trims, splits at the playhead, removes and undoes with the keys', async () => {
  vi.spyOn(window, 'matchMedia').mockImplementation(
    (query: string) =>
      ({
        matches: query === '(min-width: 768px)',
        media: query,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      }) as unknown as MediaQueryList,
  );
  setup();
  await userEvent.click(await screen.findByRole('radio', { name: 'Timeline' }));
  const timeline = screen.getByRole('application', { name: /^Timeline/ });
  const video = await screen.findByLabelText('Launch demo, version 2');
  // The playhead 1 s into the first scene: its own video's 2 s (it starts at 1 s).
  Object.defineProperty(video, 'currentTime', {
    value: 1,
    configurable: true,
    writable: true,
  });
  fireEvent.timeUpdate(video);
  await userEvent.click(
    within(timeline).getByRole('button', { name: 'Scene 1, 3.0 s' }),
  );
  timeline.focus();
  await userEvent.keyboard('s');
  expect(
    within(timeline).getByRole('button', { name: 'Scene 1, 1.0 s' }),
  ).toBeVisible();
  expect(
    within(timeline).getByRole('button', { name: 'Scene 2, 2.0 s' }),
  ).toBeVisible();
  await userEvent.keyboard('{Delete}');
  expect(within(timeline).getAllByRole('button')).toHaveLength(2);
  await userEvent.keyboard('{Control>}z{/Control}');
  expect(within(timeline).getAllByRole('button')).toHaveLength(3);
  expect(screen.getByRole('group', { name: 'Unsaved changes' })).toBeVisible();
});

it('Download saves the made video through the app, and says where it went', async () => {
  const save = vi.fn(async () => ({
    status: 'ok' as const,
    value: {
      kind: 'exports' as const,
      fileName: 'Launch demo v2.mp4',
      folder: 'Exports',
      reveal: async () => true,
    },
  }));
  // A version no earlier test left unsaved edits on (they hide the player's tools).
  const made = view().edit!;
  setup(view({ number: 4, latest: 4 }), { save } as unknown as ClientPlatform);
  await userEvent.click(
    await screen.findByRole('button', { name: 'Download' }),
  );
  expect(save).toHaveBeenCalledWith(made.media_ref, made.output_name);
  expect(
    await screen.findByText('Saved Launch demo v2.mp4 to Exports'),
  ).toBeVisible();
  expect(screen.getByRole('button', { name: 'Show in folder' })).toBeVisible();
});

it('a made version offers its other shapes, says where each fits, and downloads the ones made', async () => {
  const made = view().edit!;
  const { controller } = setup(
    view({
      aspect: '16:9',
      exports: [
        {
          shape: 'gif',
          edit: {
            ...made,
            edit_id: 'edit-00000002',
            output_name: 'Launch demo v2.gif',
            mime_type: 'image/gif',
          },
        },
      ],
      edit: { ...made, duration_seconds: 75 },
    }),
  );
  const shapes = await screen.findByRole('list', { name: 'Other shapes' });
  const rows = within(shapes).getAllByRole('listitem');
  expect(rows.map((row) => row.textContent)).toEqual([
    expect.stringContaining(
      'Tall 9:16Shorts, Reels · longer than Shorts allow (1:00)',
    ),
    expect.stringContaining('Square 1:1X, LinkedIn'),
    expect.stringContaining('Portrait 4:5Instagram, Facebook'),
    expect.stringContaining('GIF'),
  ]);
  expect(
    within(rows[3]).getByRole('button', { name: 'Download GIF' }),
  ).toBeVisible();
  controller.exportVideoProject = vi.fn(async () => view());
  await userEvent.click(within(rows[0]).getByRole('button', { name: 'Make' }));
  expect(controller.exportVideoProject).toHaveBeenCalledWith(
    'vid-1a2b3c4d',
    '9:16',
  );
});

it('a tall video keeps its shape as it is edited, saved and made again', async () => {
  const shown = view();
  const { controller } = setup({
    ...shown,
    edit: { ...shown.edit!, width: 1080, height: 1920 },
  });
  const player = await screen.findByLabelText('Launch demo, version 2');
  const place = player.parentElement!;
  const tall = { aspectRatio: `${1080 / 1920}` };
  expect(place).toHaveStyle(tall);
  await userEvent.type(screen.getByLabelText('Scene 1 card'), '!');
  const preview = await screen.findByLabelText('Preview of your edits');
  expect(
    within(preview).getByText('Sign up!').closest('.video-preview-stage'),
  ).toHaveStyle(tall);
  expect(place).toHaveStyle(tall);
  await userEvent.click(screen.getByRole('button', { name: 'Save and make' }));
  await waitFor(() => expect(controller.changeVideoProject).toHaveBeenCalled());
  await waitFor(() => expect(preview).not.toBeInTheDocument());
  // Its new version doesn't say its shape yet.
  expect(place).toBeInTheDocument();
  expect(place).toHaveStyle(tall);
});

it('while edited, the player previews the edits live from each scene’s own video, without making anything', async () => {
  const shown = view();
  shown.scenes = shown.scenes.map((scene, index) => ({
    ...scene,
    source_ref: `conversation-a:${scene.source}`,
    voice_ref: index === 0 ? 'conversation-a:line-1.wav' : null,
  }));
  const { controller } = setup(shown);
  await screen.findByLabelText('Launch demo, version 2');
  await userEvent.type(await screen.findByLabelText('Scene 1 card'), '!');
  const preview = await screen.findByLabelText('Preview of your edits');
  expect(
    screen.queryByLabelText('Launch demo, version 2'),
  ).not.toBeInTheDocument();
  expect(within(preview).getByLabelText('Scene 1')).toHaveAttribute(
    'src',
    '/media/conversation-a:signup.mp4',
  );
  expect(preview).toHaveTextContent('Sign up!');
  expect(preview).toHaveTextContent('Scene 1 of 2');
  await waitFor(() =>
    expect(controller.mediaAddress).toHaveBeenCalledWith(
      'conversation-a:signup.mp4',
      expect.anything(),
    ),
  );
  expect(controller.mediaAddress).toHaveBeenCalledWith(
    'conversation-a:line-1.wav',
    expect.anything(),
  );
  // Played from where they are kept: no clip is read whole first.
  expect(controller.download).not.toHaveBeenCalled();
  expect(controller.changeVideoProject).not.toHaveBeenCalled();
});

function storyboard(patch: Partial<VideoProjectView> = {}): VideoProjectView {
  const scene = view().scenes[0];
  return view({
    title: 'First snow',
    number: 1,
    latest: 1,
    versions: [{ number: 1, at: AT, by: 'row-bot', note: 'First version' }],
    status: 'draft',
    edit: null,
    checks: [],
    checks_passed: null,
    changed: [],
    logline: 'A fox and a town meet winter.',
    scenes: [
      {
        ...scene,
        scene_id: 's0c0c0c',
        source: '',
        start: 0,
        end: 3,
        card: 'Winter',
        footage: 'card',
        at: null,
        length: null,
        voiced: false,
        approved: true,
      },
      {
        ...scene,
        scene_id: 's0f0f0f',
        source: '',
        start: 0,
        end: 4,
        card: '',
        line: 'The fox knew first.',
        footage: 'ai',
        shows: 'a fox in deep snow',
        at: null,
        length: null,
        voiced: false,
      },
      {
        ...scene,
        scene_id: 's0e0e0e',
        source: 'town.mp4',
        start: 0,
        end: 2,
        card: '',
        footage: 'clip',
        has_frame: true,
        at: null,
        length: null,
        voiced: false,
      },
    ],
    ...patch,
  });
}

it('a storyboard shows its logline and cards, and Make asks Row-Bot when footage is still to make', async () => {
  const { controller } = setup(storyboard());
  const bar = await screen.findByRole('region', { name: 'Storyboard' });
  expect(screen.getByText('A fox and a town meet winter.')).toBeVisible();
  expect(bar).toHaveTextContent('3 scenes · about 0:09 · 1 of 3 approved');
  expect(bar).toHaveTextContent('1 scene needs its footage');
  expect(
    screen.queryByLabelText('First snow, version 1'),
  ).not.toBeInTheDocument();
  const cards = within(
    screen.getByRole('list', { name: 'Storyboard' }),
  ).getAllByRole('listitem');
  expect(cards.map((card) => card.getAttribute('data-approved'))).toEqual([
    'true',
    null,
    null,
  ]);
  await userEvent.click(
    within(bar).getByRole('button', { name: 'Make video' }),
  );
  await waitFor(() => expect(controller.intent).toHaveBeenCalled());
  const body = (controller.intent as unknown as ReturnType<typeof vi.fn>).mock
    .calls[0][2];
  expect(body.text).toBe(
    'Make the video "First snow" (vid-1a2b3c4d) from its storyboard, version 1.',
  );
  expect(body.video_panel).toEqual({ action: 'make' });
});

it('a storyboard with all its footage is made from the panel, and its scenes are approved one by one', async () => {
  const board = storyboard({ number: 6, latest: 6 });
  board.scenes = board.scenes.filter((scene) => scene.footage !== 'ai');
  const { controller } = setup(board);
  controller.approveVideoScenes = vi.fn(async () => board);
  const making = view({ number: 6, latest: 6, status: 'voicing', edit: null });
  controller.makeVideoProject = vi.fn(async () => {
    vi.mocked(controller.videoProject).mockImplementation(async () => making);
    return making;
  });
  await userEvent.click(
    await screen.findByRole('button', { name: 'Approve scene 2' }),
  );
  expect(controller.approveVideoScenes).toHaveBeenCalledWith('vid-1a2b3c4d', {
    base: 6,
    scene_ids: ['s0e0e0e'],
    approved: true,
  });
  await userEvent.click(screen.getByRole('button', { name: 'Make video' }));
  expect(controller.makeVideoProject).toHaveBeenCalledWith('vid-1a2b3c4d');
  expect(await screen.findByText('Voicing')).toBeVisible();
});

const ask = {
  company: 'ElevenLabs',
  voice: 'George',
  characters: 1312,
  scenes: 2,
  covers: 2624,
  others: false,
};

it('asks before a film’s words go to ElevenLabs, and closing the question sends nothing', async () => {
  const waiting = view({
    number: 21,
    latest: 21,
    status: 'draft',
    edit: null,
    voice_ask: ask,
  });
  const { controller } = setup(waiting);
  controller.makeVideoProject = vi.fn(async () => view({ status: 'voicing' }));
  await userEvent.click(
    await screen.findByRole('button', { name: 'Make video' }),
  );
  const question = await screen.findByRole('dialog', {
    name: 'Send the words to ElevenLabs?',
  });
  expect(question).toHaveAccessibleDescription(
    'George, from ElevenLabs, will say 2 scenes. 1,312 characters go to ElevenLabs and use your ElevenLabs credits.',
  );
  await userEvent.click(
    within(question).getByRole('button', { name: 'Close dialog' }),
  );
  expect(controller.makeVideoProject).not.toHaveBeenCalled();

  await userEvent.click(screen.getByRole('button', { name: 'Make video' }));
  await userEvent.click(
    await screen.findByRole('button', { name: 'Send and make' }),
  );
  expect(controller.makeVideoProject).toHaveBeenCalledWith('vid-1a2b3c4d', {
    voice: 'cloud',
    characters: 1312,
  });
});

it('asks at once when a change to a made film waits for that yes, with Row-Bot’s own voice as the other way on', async () => {
  const { controller } = setup(view({ number: 22, latest: 22 }));
  controller.restoreVideoProject = vi.fn(async () =>
    view({
      number: 23,
      latest: 23,
      status: 'draft',
      edit: null,
      voice_ask: ask,
    }),
  );
  controller.makeVideoProject = vi.fn(async () => view({ status: 'voicing' }));
  await userEvent.click(
    await screen.findByRole('button', { name: 'Back to the version before' }),
  );
  await userEvent.click(
    await screen.findByRole('button', { name: 'Use Row-Bot’s voice' }),
  );
  expect(controller.makeVideoProject).toHaveBeenCalledWith('vid-1a2b3c4d', {
    voice: 'own',
  });
});

it('a film that failed says why and can be tried again', async () => {
  const { controller } = setup(
    view({
      number: 24,
      latest: 24,
      status: 'failed',
      edit: null,
      problem:
        'Your ElevenLabs account doesn’t have enough credits left for this.',
      own_voice_instead: true,
    }),
  );
  controller.makeVideoProject = vi.fn(async () => view({ status: 'voicing' }));
  expect(await screen.findByText(/enough credits left/)).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
  expect(controller.makeVideoProject).toHaveBeenCalledWith('vid-1a2b3c4d');
});

it('a film being voiced or made can be stopped, and made again from there', async () => {
  const { controller } = setup(
    view({ number: 26, latest: 26, status: 'voicing', edit: null }),
  );
  controller.stopVideoProject = vi.fn(async () =>
    view({ number: 26, latest: 26, status: 'stopped', edit: null }),
  );
  controller.makeVideoProject = vi.fn(async () => view({ status: 'voicing' }));
  await userEvent.click(await screen.findByRole('button', { name: 'Stop' }));
  expect(controller.stopVideoProject).toHaveBeenCalledWith('vid-1a2b3c4d', 26);
  await userEvent.click(
    await screen.findByRole('button', { name: 'Make video' }),
  );
  expect(controller.makeVideoProject).toHaveBeenCalledWith('vid-1a2b3c4d');
});

it('a film its cloud voice could not say can use Row-Bot’s own voice in one click', async () => {
  const { controller } = setup(
    view({
      number: 25,
      latest: 25,
      status: 'failed',
      edit: null,
      problem:
        'Your ElevenLabs account doesn’t have enough credits left for this.',
      own_voice_instead: true,
    }),
  );
  controller.makeVideoProject = vi.fn(async () => view({ status: 'voicing' }));
  await userEvent.click(
    await screen.findByRole('button', { name: 'Use Row-Bot’s voice' }),
  );
  expect(controller.makeVideoProject).toHaveBeenCalledWith('vid-1a2b3c4d', {
    voice: 'own',
  });
});

function dialogue(): VideoProjectView {
  const made = view({
    number: 9,
    latest: 9,
    music: 'fit',
    music_mood: 'warm',
    on_beat: true,
    cast: [{ name: 'Maya', voice: 'af_bella' }],
  });
  made.scenes = [
    { ...made.scenes[0], cue: 'quiet', effects: ['rain'] },
    { ...made.scenes[1], speaker: 'Maya', cue: 'storm', effects: ['whoosh'] },
  ];
  return made;
}

it('each character’s voice is chosen beside the storyboard, and only a changed one is sent', async () => {
  const { controller } = setup(dialogue());
  const voices = await screen.findByRole('group', { name: 'Voices' });
  const maya = within(voices).getByLabelText("Maya's voice");
  await waitFor(() => expect(maya).toHaveValue('af_bella'));
  await userEvent.selectOptions(maya, 'bf_emma');
  await userEvent.click(screen.getByRole('button', { name: 'Save and make' }));
  expect(controller.changeVideoProject).toHaveBeenCalledWith(
    'vid-1a2b3c4d',
    expect.objectContaining({
      cast: [{ name: 'Maya', voice: 'bf_emma' }],
      scenes: [
        expect.objectContaining({ speaker: '', effects: ['rain'] }),
        expect.objectContaining({ speaker: 'Maya', effects: ['whoosh'] }),
      ],
    }),
  );
});

it('the look is set beside the storyboard, and only the choices changed are sent', async () => {
  // A version no other test edits: the panel keeps unsaved edits per version.
  const { controller } = setup(
    view({
      number: 7,
      latest: 7,
      versions: [{ number: 7, at: AT, by: 'row-bot', note: 'Film look' }],
      recipe: 'film',
      grade: 'cinematic',
      grain: true,
      letterbox: true,
    }),
  );
  const look = await screen.findByRole('group', { name: 'Look' });
  expect(within(look).getByLabelText('Grade')).toHaveValue('cinematic');
  expect(
    within(look).getByRole('button', { name: 'Film grain' }),
  ).toHaveAttribute('aria-pressed', 'true');
  await userEvent.selectOptions(
    within(look).getByLabelText('Grade'),
    'Black and white',
  );
  await userEvent.click(
    within(look).getByRole('button', { name: 'Crossfade between scenes' }),
  );
  await userEvent.click(screen.getByRole('button', { name: 'Save and make' }));
  const change = vi.mocked(controller.changeVideoProject).mock.calls[0][1];
  expect(change).toMatchObject({ grade: 'bw', transitions: 'crossfade' });
  expect(change).not.toHaveProperty('grain');
  expect(change).not.toHaveProperty('letterbox');
});

it('captions get their style beside the toggle, and a made video’s chapters copy in one tap', async () => {
  const writeText = vi.fn(async () => undefined);
  vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
  const { controller } = setup(
    view({
      number: 8,
      latest: 8,
      versions: [{ number: 8, at: AT, by: 'row-bot', note: 'Captioned' }],
      captions: true,
      caption_style: 'word',
      chapters: [
        { at: 0, title: 'Ten tips' },
        { at: 40, title: 'Pricing' },
        { at: 65, title: 'Wrap up' },
      ],
    }),
  );
  const style = await screen.findByLabelText('Caption style');
  expect(style).toHaveValue('word');
  const chapters = screen.getByRole('list', { name: 'Chapters' });
  expect(within(chapters).getAllByRole('listitem')).toHaveLength(3);
  await userEvent.click(
    screen.getByRole('button', { name: 'Copy the chapters' }),
  );
  expect(writeText).toHaveBeenCalledWith(
    '0:00 Ten tips\n0:40 Pricing\n1:05 Wrap up',
  );
  await userEvent.selectOptions(style, 'Clean');
  await userEvent.click(screen.getByRole('button', { name: 'Save and make' }));
  expect(
    vi.mocked(controller.changeVideoProject).mock.calls[0][1],
  ).toMatchObject({ caption_style: 'clean' });
  vi.unstubAllGlobals();
});

it('a made video is got ready for a platform on request, and its publish kit copies, shows and saves', async () => {
  const writeText = vi.fn(async () => undefined);
  vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
  const save = vi.fn(async () => ({ status: 'cancelled' as const }));
  const { controller } = setup(view({ number: 9, latest: 9 }), {
    save,
  } as unknown as ClientPlatform);
  const kit = await screen.findByRole('region', { name: 'Ready to publish' });
  expect(within(kit).queryByRole('list', { name: 'Thumbnails' })).toBeNull();
  await userEvent.selectOptions(
    within(kit).getByLabelText("Where it's going"),
    'TikTok',
  );
  await userEvent.click(
    within(kit).getByRole('button', { name: 'Get it ready for TikTok' }),
  );
  await waitFor(() => expect(controller.intent).toHaveBeenCalled());
  const body = vi.mocked(controller.intent).mock.calls[0][2] as {
    text: string;
    video_panel?: unknown;
  };
  expect(body.text).toContain(
    'Get version 9 of the video "Launch demo" (vid-1a2b3c4d) ready to publish on TikTok',
  );
  expect(body.video_panel).toBeUndefined();
  vi.unstubAllGlobals();
});

it('a publish kit shows its thumbnails, copies its title and description with chapters, and saves its files', async () => {
  const writeText = vi.fn(async () => undefined);
  vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
  vi.stubGlobal('URL', {
    ...URL,
    createObjectURL: () => 'blob:thumbnail',
    revokeObjectURL: () => undefined,
  });
  const save = vi.fn(async () => ({ status: 'cancelled' as const }));
  setup(
    view({
      number: 10,
      latest: 10,
      versions: [{ number: 10, at: AT, by: 'row-bot', note: 'Made' }],
      publish: {
        platforms: ['youtube', 'reels'],
        title: 'I built a desk',
        description: 'One sheet, no table saw.',
        chapters: [
          { at: 0, title: 'Plywood desk' },
          { at: 12, title: 'Cutting' },
          { at: 30, title: 'Finish' },
        ],
        thumbnails: [
          {
            shape: '16:9',
            name: 'Desk thumbnail 16x9.jpg',
            ref: 'conversation-a:wide',
          },
          {
            shape: '9:16',
            name: 'Desk thumbnail 9x16.jpg',
            ref: 'conversation-a:tall',
          },
        ],
        subtitles: [
          { format: 'srt', name: 'Desk.srt', ref: 'conversation-a:srt' },
          { format: 'vtt', name: 'Desk.vtt', ref: 'conversation-a:vtt' },
        ],
      },
    }),
    { save } as unknown as ClientPlatform,
  );
  const kit = await screen.findByRole('region', { name: 'Ready to publish' });
  expect(
    within(kit).getByRole('heading', {
      name: 'Ready to publish · YouTube, Instagram Reels',
    }),
  ).toBeVisible();
  expect(within(kit).getByLabelText("Where it's going")).toHaveValue('youtube');
  const thumbnails = within(kit).getByRole('list', { name: 'Thumbnails' });
  expect(
    await within(thumbnails).findByRole('img', { name: 'Thumbnail, 16:9' }),
  ).toHaveAttribute('src', 'blob:thumbnail');
  await userEvent.click(
    within(kit).getByRole('button', { name: 'Copy the title' }),
  );
  expect(writeText).toHaveBeenLastCalledWith('I built a desk');
  await userEvent.click(
    within(kit).getByRole('button', { name: 'Copy the description' }),
  );
  expect(writeText).toHaveBeenLastCalledWith(
    'One sheet, no table saw.\n\n0:00 Plywood desk\n0:12 Cutting\n0:30 Finish',
  );
  expect(await screen.findByText('Description copied.')).toBeVisible();
  await userEvent.click(
    within(kit).getByRole('button', { name: 'Download the 9:16 thumbnail' }),
  );
  expect(save).toHaveBeenLastCalledWith(
    'conversation-a:tall',
    'Desk thumbnail 9x16.jpg',
  );
  await userEvent.click(
    within(kit).getByRole('button', { name: 'Download subtitles (SRT)' }),
  );
  expect(save).toHaveBeenLastCalledWith('conversation-a:srt', 'Desk.srt');
  vi.unstubAllGlobals();
});

it('a new character given a line joins the voices, picked for them until chosen', async () => {
  setup(view());
  expect(
    await screen.findByLabelText('Scene 1: who says its line'),
  ).toBeVisible();
  expect(
    screen.queryByRole('group', { name: 'Voices' }),
  ).not.toBeInTheDocument();
  await userEvent.type(
    screen.getByLabelText('Scene 1: who says its line'),
    'Sam',
  );
  const voices = screen.getByRole('group', { name: 'Voices' });
  expect(within(voices).getByLabelText("Sam's voice")).toHaveValue('');
  expect(within(voices).getByLabelText("Sam's voice")).toHaveTextContent(
    'Picked for them',
  );
});

it('the timeline shows who says each line, each scene’s effects and the music’s sections', async () => {
  vi.spyOn(window, 'matchMedia').mockImplementation(
    (query: string) =>
      ({
        matches: query === '(min-width: 768px)',
        media: query,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      }) as unknown as MediaQueryList,
  );
  setup(dialogue());
  await userEvent.click(await screen.findByRole('radio', { name: 'Timeline' }));
  const timeline = screen.getByRole('application', { name: /^Timeline/ });
  expect(within(timeline).getByLabelText('Voice')).toHaveTextContent(
    'Maya: Then pick a plan.',
  );
  expect(within(timeline).getByLabelText('Effects')).toHaveTextContent(
    'RainWhoosh',
  );
  const music = within(timeline).getByLabelText('Music');
  expect(music).toHaveTextContent('Made to fit · warm');
  expect(music).toHaveTextContent('Scene 2');
});

it('a storyboard says what music it has, where it changes and that it cuts on the beat', async () => {
  setup({ ...dialogue(), status: 'draft', edit: null, checks: [] });
  expect(
    await screen.findByRole('region', { name: 'Storyboard' }),
  ).toHaveTextContent(
    'Made to fit · warm · changes at scene 2 · cut on the beat',
  );
});

it('an edit to a storyboard is saved without making it, and nothing above it opens or goes', async () => {
  const { controller } = setup(storyboard({ number: 7, latest: 7 }));
  const card = await screen.findByLabelText('Scene 1 card');
  const preview = screen.getByLabelText('Preview of the storyboard');
  expect(preview).toHaveTextContent('Winter');
  expect(preview).toHaveTextContent('Scene 1 of 3 · lines aren’t said yet');
  const make = screen.getByRole('button', { name: 'Make video' });
  const approve = screen.getByRole('button', { name: 'Scene 1 approved' });
  expect(approve).toBeEnabled();
  await userEvent.type(card, '!');
  // The preview was there all along, and shows the letter; what waits for Save is off, not gone.
  expect(screen.getByLabelText('Preview of the storyboard')).toBe(preview);
  expect(preview).toHaveTextContent('Winter!');
  expect(make).toBeDisabled();
  expect(approve).toBeDisabled();
  expect(screen.getByText('Approved')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: 'Save' }));
  expect(controller.changeVideoProject).toHaveBeenCalledWith(
    'vid-1a2b3c4d',
    expect.objectContaining({ base: 7 }),
  );
});

it.each([
  ['Save', 3],
  ['Discard', 7],
])(
  'after %s from the keyboard its place stays at the scene (U66)',
  async (button, version) => {
    const { controller } = setup(storyboard({ number: 7, latest: 7 }));
    vi.mocked(controller.changeVideoProject).mockImplementation(async () =>
      storyboard({ number: version, latest: version }),
    );
    const line = await screen.findByLabelText('Scene 1 line');
    await userEvent.type(line, ' Now.');
    screen.getByRole('button', { name: button }).focus();
    await userEvent.keyboard('{Enter}');
    await waitFor(() =>
      expect(
        screen.queryByRole('group', { name: 'Unsaved changes' }),
      ).not.toBeInTheDocument(),
    );
    expect(controller.changeVideoProject).toHaveBeenCalledTimes(
      button === 'Save' ? 1 : 0,
    );
    expect(screen.getByLabelText('Scene 1 line')).toHaveFocus();
  },
);

it('a save from the keyboard that fails leaves its place on Save (U66)', async () => {
  const { controller } = setup(storyboard({ number: 7, latest: 7 }));
  vi.mocked(controller.changeVideoProject).mockRejectedValue({
    code: 'network_error',
  });
  await userEvent.type(await screen.findByLabelText('Scene 1 line'), ' Now.');
  screen.getByRole('button', { name: 'Save' }).focus();
  await userEvent.keyboard('{Enter}');
  expect(await screen.findByRole('alert')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Save' })).toHaveFocus();
});

it('says why Make video did nothing beside the button, until it is pressed again', async () => {
  const { controller } = setup(
    storyboard({ number: 7, latest: 7, scenes: view().scenes }),
  );
  const make = vi.fn().mockRejectedValue({
    code: 'video_project_needs_ffmpeg',
  });
  controller.makeVideoProject = make;
  const bar = await screen.findByRole('region', { name: 'Storyboard' });
  const button = within(bar).getByRole('button', { name: 'Make video' });
  button.focus();
  await userEvent.keyboard('{Enter}');
  expect(await within(bar).findByRole('alert')).toHaveTextContent(/ffmpeg/i);
  expect(screen.getAllByRole('alert')).toHaveLength(1);
  expect(button).toHaveFocus();
  // Something else is written: the reason stays.
  await userEvent.type(screen.getByLabelText('Scene 1 line'), '!');
  expect(within(bar).getByRole('alert')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: 'Discard' }));
  let answer = (_made: VideoProjectView) => {};
  make.mockReturnValue(new Promise((resolve) => (answer = resolve)));
  await userEvent.click(button);
  expect(screen.queryByRole('alert')).toBeNull();
  const making = view({ status: 'rendering' });
  vi.mocked(controller.videoProject).mockResolvedValue(making);
  answer(making);
  expect(await screen.findByRole('button', { name: 'Stop' })).toBeVisible();
  expect(screen.queryByRole('alert')).toBeNull();
});

it('says what failed at the part of the panel that was pressed', async () => {
  const { controller } = setup(storyboard({ number: 7, latest: 7 }));
  controller.approveVideoScenes = vi
    .fn()
    .mockRejectedValue({ code: 'network_error' });
  vi.mocked(controller.changeVideoProject).mockRejectedValue({
    code: 'network_error',
  });
  const approve = await screen.findByRole('button', {
    name: 'Scene 1 approved',
  });
  await userEvent.click(approve);
  expect(
    await within(approve.closest('li')!).findByRole('alert'),
  ).toBeVisible();
  await userEvent.type(screen.getByLabelText('Scene 1 line'), ' Now.');
  await userEvent.click(screen.getByRole('button', { name: 'Save' }));
  expect(
    await within(
      screen.getByRole('group', { name: 'Unsaved changes' }),
    ).findByRole('alert'),
  ).toBeVisible();
  expect(screen.getAllByRole('alert')).toHaveLength(1);
});

it('a panel made anew while a line is typed goes on at once: its text, its cursor and the way back', async () => {
  const { controller } = controllerFor(storyboard({ number: 8, latest: 8 }));
  const at = (full: boolean) => (
    <RuntimeContext.Provider
      value={{ controller, platform: {} as ClientPlatform }}
    >
      <OverlayProvider>
        {full ? (
          <main key="full">
            <VideoPanel
              conversationId="conversation-a"
              projectId="vid-1a2b3c4d"
              visible
            />
          </main>
        ) : (
          <aside key="side">
            <VideoPanel
              conversationId="conversation-a"
              projectId="vid-1a2b3c4d"
              visible
            />
          </aside>
        )}
      </OverlayProvider>
    </RuntimeContext.Provider>
  );
  const page = render(at(false));
  const beside = await screen.findByLabelText<HTMLInputElement>('Scene 1 card');
  await userEvent.type(beside, 'First ', {
    initialSelectionStart: 0,
    initialSelectionEnd: 0,
  });
  // The next read never answers: what was there is enough to go on.
  vi.mocked(controller.videoProject).mockImplementation(
    () => new Promise(() => undefined),
  );
  page.rerender(at(true));
  const full = screen.getByLabelText<HTMLInputElement>('Scene 1 card');
  expect(full).not.toBe(beside);
  expect(full).toHaveFocus();
  expect(full).toHaveValue('First Winter');
  expect(full.selectionStart).toBe('First '.length);
  await userEvent.keyboard('cold ');
  expect(full).toHaveValue('First cold Winter');
  expect(
    screen.getByRole('group', { name: 'Unsaved changes' }),
  ).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: 'Discard' }));
  // Closed and opened again later, it starts at the beginning.
  page.unmount();
  render(at(false));
  expect(screen.getByText('Opening the video')).toBeInTheDocument();
  expect(document.body).toHaveFocus();
});

it('after a make that reused unchanged scenes, the panel says which were drawn again', async () => {
  const made = view({ number: 8, latest: 8 });
  made.scenes = made.scenes.map((scene, index) => ({
    ...scene,
    made: index ? 'new' : 'reused',
  }));
  setup(made);
  expect(
    await screen.findByText('Made again: 1 changed scene drawn, 1 reused.'),
  ).toBeVisible();
  const cards = within(
    screen.getByRole('list', { name: 'Storyboard' }),
  ).getAllByRole('listitem');
  expect(cards[0]).toHaveTextContent('Reused');
  expect(cards[1]).toHaveTextContent('Made again');
  expect(
    screen.queryByRole('button', { name: 'Approve scene 1' }),
  ).not.toBeInTheDocument();
});

it('puts the person’s own music under the video: a track of the chat, or one added here (V12)', async () => {
  const { controller } = setup();
  const music = await screen.findByRole('combobox', {
    name: 'Music for this video',
  });
  await waitFor(() =>
    expect(
      within(music).getByRole('option', { name: 'our song.mp3' }),
    ).toBeInTheDocument(),
  );
  expect(controller.outputs).toHaveBeenCalledWith(
    { conversation_id: 'conversation-a', show: 'uploads', kind: 'audio' },
    expect.anything(),
  );
  await userEvent.selectOptions(music, 'our song.mp3');
  await userEvent.click(screen.getByRole('button', { name: 'Save and make' }));
  expect(controller.changeVideoProject).toHaveBeenLastCalledWith(
    'vid-1a2b3c4d',
    expect.objectContaining({ music: 'our song.mp3' }),
  );

  const track = new File(['ID3'], 'theme.mp3', { type: 'audio/mpeg' });
  const picker = screen
    .getByRole('group', { name: 'Music' })
    .querySelector('input[type="file"]') as HTMLInputElement;
  await userEvent.upload(picker, track);
  expect(controller.upload).toHaveBeenCalledWith('conversation-a', track);
  await waitFor(() =>
    expect(
      screen.getByRole('combobox', { name: 'Music for this video' }),
    ).toHaveValue('theme.mp3'),
  );
});

it('No sound is chosen beside the music, which is kept and not heard, and a storyboard says so', async () => {
  const { controller } = setup(view({ music: 'our song.mp3' }));
  const music = await screen.findByRole('combobox', {
    name: 'Music for this video',
  });
  const quiet = screen.getByRole('switch', { name: 'No sound' });
  expect(quiet).not.toBeChecked();
  const note = 'Lines and music are kept, not heard.';
  expect(screen.queryByText(note)).toBeNull();
  await userEvent.click(quiet);
  expect(screen.getByText(note)).toBeVisible();
  expect(music).toBeDisabled();
  expect(music).toHaveValue('our song.mp3');
  expect(
    screen.getByRole('combobox', { name: 'Voice for this video' }),
  ).toBeDisabled();
  await userEvent.click(screen.getByRole('button', { name: 'Save and make' }));
  const sent = vi.mocked(controller.changeVideoProject).mock.lastCall?.[1];
  expect(sent).toMatchObject({ silent: true });
  expect(sent).not.toHaveProperty('music');
});

it('a storyboard asked for without sound says No sound instead of its music', async () => {
  setup({ ...storyboard(), music: 'fit', silent: true });
  const bar = await screen.findByRole('region', { name: 'Storyboard' });
  expect(bar).toHaveTextContent('No sound');
  expect(bar).not.toHaveTextContent('Made to fit');
  expect(screen.getByRole('switch', { name: 'No sound' })).toBeChecked();
});

it('offers the person’s tracks from their other chats once each, and sends the one picked to be copied in (V15)', async () => {
  const { controller } = setup();
  const music = await screen.findByRole('combobox', {
    name: 'Music for this video',
  });
  const library = await within(music).findByRole('group', {
    name: 'Your other tracks',
  });
  expect(
    within(library)
      .getAllByRole('option')
      .map((option) => option.textContent),
  ).toEqual(['road trip.mp3']);
  await userEvent.selectOptions(music, 'conversation-b:2');
  expect(music).toHaveValue('conversation-b:2');
  await userEvent.click(screen.getByRole('button', { name: 'Save and make' }));
  const sent = vi.mocked(controller.changeVideoProject).mock.lastCall?.[1];
  expect(sent).toMatchObject({ music_from: 'conversation-b:2' });
  expect(sent).not.toHaveProperty('music');
});

it('plays the made video from its WebM copy in a browser without H.264 (G1)', async () => {
  const { controller } = setup(
    view({ edit: { ...view().edit!, media_ref: 'conversation-a:g1' } }),
  );
  const player = await screen.findByLabelText('Launch demo, version 2');
  await waitFor(() =>
    expect(player).toHaveAttribute('src', '/media/conversation-a:g1'),
  );

  fireEvent.error(player);

  await waitFor(() =>
    expect(screen.getByLabelText('Launch demo, version 2')).toHaveAttribute(
      'src',
      '/media/conversation-a:g1-webm',
    ),
  );
  expect(controller.mediaAddress).toHaveBeenLastCalledWith(
    'conversation-a:g1',
    expect.any(AbortSignal),
    true,
  );
});

it('a shape that couldn’t be made says why under its name, with Make to try again', async () => {
  // It went back to Make and said nothing, like a button that does nothing.
  const reason =
    "Footage can't be found: scene 1 (signup.mp4). Put it back and try again, or give it other footage.";
  const failed = view({ export_problems: [{ shape: '9:16', reason }] });
  const { controller } = setup(failed); // As read after a reload.
  const shapes = await screen.findByRole('list', { name: 'Other shapes' });
  const tall = within(shapes).getByText('Tall 9:16').closest('li')!;
  expect(within(tall).getByRole('alert')).toHaveTextContent(reason);
  expect(within(shapes).getAllByRole('alert')).toHaveLength(1);

  const starting = view({ exports_starting: ['9:16'] });
  Object.assign(controller, {
    exportVideoProject: vi.fn(async () => starting),
    videoProject: vi
      .fn(async () => failed)
      .mockImplementationOnce(async () => starting),
  });
  await userEvent.click(within(tall).getByRole('button', { name: 'Make' }));
  expect(await within(tall).findByText('Making')).toBeVisible();
  expect(within(tall).queryByRole('alert')).toBeNull();
  // It fails again: the reason is back by itself.
  expect(
    await within(tall).findByRole('alert', {}, { timeout: 4000 }),
  ).toHaveTextContent(reason);
  expect(within(tall).getByRole('button', { name: 'Make' })).toBeEnabled();
});

it('another shape shows Making at once, also after the panel opens again, and its file by itself', async () => {
  // Make showed nothing: the answer came before the export's edit was saved, and nothing read it again.
  const made = {
    ...view().edit!,
    edit_id: 'edit-00000009',
    output_name: 'Launch demo v2 9x16.mp4',
    media_ref: 'conversation-a:tall',
  };
  const starting = view({ exports_starting: ['9:16'] });
  const { controller } = setup();
  const tall = async () =>
    (await screen.findByText('Tall 9:16')).closest('li') as HTMLElement;
  Object.assign(controller, {
    exportVideoProject: vi.fn(async () => starting),
    videoProject: vi
      .fn(async () => view({ exports: [{ shape: '9:16', edit: made }] }))
      .mockImplementationOnce(async () => starting),
  });
  await userEvent.click(
    within(await tall()).getByRole('button', { name: 'Make' }),
  );
  expect(await within(await tall()).findByText('Making')).toBeVisible();
  expect(
    within(await tall()).queryByRole('button', { name: 'Make' }),
  ).toBeNull();
  expect(
    await screen.findByRole(
      'button',
      { name: 'Download Tall 9:16' },
      { timeout: 4000 },
    ),
  ).toBeVisible();

  cleanup();
  setup(starting); // Opened while it's being made.
  expect(await within(await tall()).findByText('Making')).toBeVisible();
});

/** The same panel again, as after closing it or a reload: nothing but the window's own storage is left. */
function openAgain(controller: ClientController) {
  cleanup();
  render(
    <RuntimeContext.Provider
      value={{ controller, platform: {} as ClientPlatform }}
    >
      <OverlayProvider>
        <VideoPanel
          conversationId="conversation-a"
          projectId="vid-1a2b3c4d"
          visible
        />
      </OverlayProvider>
    </RuntimeContext.Provider>,
  );
}
const newer = (
  shown: VideoProjectView,
  patch: Partial<VideoProjectView> = {},
) =>
  view({
    ...shown,
    number: 3,
    latest: 3,
    versions: [
      { number: 3, at: AT, by: 'row-bot', note: 'New ending' },
      ...shown.versions,
    ],
    scenes: [
      shown.scenes[0],
      { ...shown.scenes[1], line: 'Pick any plan you like.' },
    ],
    ...patch,
  });

it('unsaved changes and an unsent comment are there when the panel opens again, until discarded or saved', async () => {
  const { controller } = setup();
  const line = await screen.findByLabelText('Scene 2 line');
  await userEvent.type(line, ' Today.');
  await userEvent.click(
    screen.getAllByRole('button', { name: /Comment on scene 1/ })[0],
  );
  await userEvent.type(document.activeElement!, 'Warmer');

  openAgain(controller);
  expect(await screen.findByLabelText('Scene 2 line')).toHaveValue(
    'Then pick a plan. Today.',
  );
  expect(screen.getByDisplayValue('Warmer')).toBeVisible();
  const bar = screen.getByRole('group', { name: 'Unsaved changes' });
  // The last thing in the panel, so it stays at its foot wherever the person is.
  expect(bar.nextElementSibling).toBeNull();
  await userEvent.click(within(bar).getByRole('button', { name: 'Discard' }));

  openAgain(controller);
  expect(await screen.findByLabelText('Scene 2 line')).toHaveValue(
    'Then pick a plan.',
  );
  expect(screen.queryByRole('group', { name: 'Unsaved changes' })).toBeNull();

  await userEvent.type(screen.getByLabelText('Scene 2 line'), '!');
  await userEvent.click(screen.getByRole('button', { name: 'Save and make' }));
  await waitFor(() =>
    expect(controller.changeVideoProject).toHaveBeenCalledOnce(),
  );
  openAgain(controller);
  expect(await screen.findByLabelText('Scene 2 line')).toHaveValue(
    'Then pick a plan.!',
  );
  expect(screen.queryByRole('group', { name: 'Unsaved changes' })).toBeNull();
});

it('a newer version from the chat takes nothing: the person keeps theirs, on it, or the new one', async () => {
  const shown = view();
  const { controller } = setup(shown);
  await userEvent.type(await screen.findByLabelText('Scene 1 card'), ' now');
  vi.mocked(controller.videoProject).mockResolvedValue(newer(shown));

  openAgain(controller);
  expect(await screen.findByText(/also changed somewhere else/)).toBeVisible();
  expect(screen.getByLabelText('Scene 1 card')).toHaveValue('Sign up now');
  // Nothing can be saved over it unasked.
  expect(screen.queryByRole('button', { name: 'Save and make' })).toBeNull();
  await userEvent.click(
    screen.getByRole('button', { name: 'Choose which to keep' }),
  );
  let question = screen.getByRole('dialog', {
    name: 'Which do you want to keep?',
  });
  expect(question).toHaveTextContent('Version 3 · Row-Bot · New ending');
  expect(
    within(within(question).getByRole('region', { name: 'What you changed' }))
      .getAllByRole('listitem')
      .map((item) => item.textContent),
  ).toEqual(['Scene 1']);
  await userEvent.click(
    within(question).getByRole('button', { name: 'Keep what I changed here' }),
  );
  await userEvent.click(screen.getByRole('button', { name: 'Save and make' }));
  await waitFor(() =>
    expect(controller.changeVideoProject).toHaveBeenCalledWith(
      'vid-1a2b3c4d',
      expect.objectContaining({
        base: 3,
        scenes: [
          expect.objectContaining({ card: 'Sign up now' }),
          expect.objectContaining({ line: 'Then pick a plan.' }),
        ],
      }),
    ),
  );

  cleanup();
  sessionStorage.clear();
  const again = setup(shown);
  await userEvent.type(await screen.findByLabelText('Scene 1 card'), ' now');
  vi.mocked(again.controller.videoProject).mockResolvedValue(newer(shown));
  openAgain(again.controller);
  await userEvent.click(
    await screen.findByRole('button', { name: 'Choose which to keep' }),
  );
  question = screen.getByRole('dialog', { name: 'Which do you want to keep?' });
  await userEvent.click(
    within(question).getByRole('button', { name: 'Keep version 3' }),
  );
  expect(screen.getByLabelText('Scene 1 card')).toHaveValue('Sign up');
  expect(screen.getByLabelText('Scene 2 line')).toHaveValue(
    'Pick any plan you like.',
  );
  expect(screen.queryByRole('group', { name: 'Unsaved changes' })).toBeNull();
  expect(again.controller.changeVideoProject).not.toHaveBeenCalled();
});

it('a save refused for a newer version asks which to keep, and a scene it dropped is still what it was', async () => {
  const shown = storyboard({ number: 2, latest: 2 });
  const { controller } = setup(shown);
  await userEvent.type(await screen.findByLabelText('Scene 1 card'), '!');
  vi.mocked(controller.changeVideoProject).mockRejectedValueOnce({
    code: 'video_project_stale',
  });
  vi.mocked(controller.videoProject).mockResolvedValue(
    newer(shown, { scenes: [shown.scenes[0], shown.scenes[2]] }),
  );
  await userEvent.click(screen.getByRole('button', { name: 'Save' }));
  await userEvent.click(
    await screen.findByRole('button', { name: 'Choose which to keep' }),
  );
  await userEvent.click(
    screen.getByRole('button', { name: 'Keep what I changed here' }),
  );
  await userEvent.click(screen.getByRole('button', { name: 'Save' }));
  await waitFor(() =>
    expect(controller.changeVideoProject).toHaveBeenLastCalledWith(
      'vid-1a2b3c4d',
      expect.objectContaining({
        base: 3,
        scenes: [
          expect.objectContaining({ card: 'Winter!' }),
          expect.objectContaining({
            scene_id: 's0f0f0f',
            footage: 'ai',
            shows: 'a fox in deep snow',
          }),
          expect.objectContaining({ scene_id: 's0e0e0e' }),
        ],
      }),
    ),
  );
});

it('nothing unsaved stays of a deleted chat’s video, and another chat’s stays', async () => {
  const { controller } = setup();
  await userEvent.type(await screen.findByLabelText('Scene 1 card'), '!');
  forgetVideosOf('conversation-b');
  openAgain(controller);
  expect(await screen.findByLabelText('Scene 1 card')).toHaveValue('Sign up!');
  forgetVideosOf('conversation-a');
  expect(sessionStorage).toHaveLength(0);
});
