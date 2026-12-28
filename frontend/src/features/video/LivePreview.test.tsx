import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import type { ClientController } from '../../api/controller';
import type { VideoScene, VideoSceneWrite } from '../../api/types';
import type { ClientPlatform } from '../../platform';
import { RuntimeContext } from '../../runtime';
import { LivePreview, placed } from './LivePreview';

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

/** The part of its clip a frame shows, 0–1 across and down it: [left, top, right, bottom]. */
function seen(style: ReturnType<typeof placed>) {
  const wide = parseFloat(style.width) / 100;
  const tall = parseFloat(style.height) / 100;
  const [scale, across, down] = style.transform.match(/-?[\d.]+/g)!.map(Number);
  const [x, y] = [-across / 100, -down / 100];
  const [w, h] = [1 / (wide * scale), 1 / (tall * scale)];
  return [x - w / 2, y - h / 2, x + w / 2, y + h / 2];
}

it('a clip fills the frame as in the made video, never past its edge', () => {
  const near = (parts: number[], expected: number[]) =>
    parts.forEach((part, index) => expect(part).toBeCloseTo(expected[index]));
  const [wide, tall] = [16 / 9, 9 / 16];
  near(seen(placed(null, wide, wide)), [0, 0, 1, 1]);
  // A wide clip in a tall video, and the other way round: its middle, no bars.
  near(seen(placed(null, wide, tall)), [0.342, 0, 0.658, 1]);
  near(seen(placed(null, tall, wide)), [0, 0.342, 1, 0.658]);
  // Zoomed in on a corner: that corner, in either shape.
  near(seen(placed([0.5, 0, 0.5, 0.5], wide, wide)), [0.5, 0, 1, 0.5]);
  near(seen(placed([0.5, 0, 0.5, 0.5], wide, tall)), [0.671, 0, 0.829, 0.5]);
  // Off the edge of the clip there is nothing to show.
  near(seen(placed([0.9, 0.9, 0.1, 0.5], wide, wide)), [0.5, 0.5, 1, 1]);
});

it("plays a clip from its WebM copy when the browser can't play its H.264 (G1)", async () => {
  const controller = {
    mediaAddress: vi.fn(
      async (reference: string, _signal?: AbortSignal, webm = false) =>
        `/media/${reference}${webm ? '-webm' : ''}`,
    ),
  } as unknown as ClientController & Record<string, ReturnType<typeof vi.fn>>;
  const scene = {
    scene_id: 's1',
    source: 'tour.mp4',
    source_ref: 'conversation-a:tour-g1',
    start: 0,
    end: 3,
  } as unknown as VideoScene;
  render(
    <RuntimeContext.Provider
      value={{ controller, platform: {} as ClientPlatform }}
    >
      <LivePreview
        scenes={[scene as unknown as VideoSceneWrite]}
        shown={[scene]}
        captions={false}
        shape={16 / 9}
        projectId="vid-1a2b3c4d"
        version={1}
      />
    </RuntimeContext.Provider>,
  );
  // "Scene 1" is a placeholder until the clip is fetched, then its player.
  await waitFor(() =>
    expect(screen.getByLabelText('Scene 1')).toHaveAttribute(
      'src',
      '/media/conversation-a:tour-g1',
    ),
  );
  const clip = screen.getByLabelText('Scene 1');

  fireEvent.error(clip);

  await waitFor(() =>
    expect(screen.getByLabelText('Scene 1')).toHaveAttribute(
      'src',
      '/media/conversation-a:tour-g1-webm',
    ),
  );
  expect(controller.mediaAddress).toHaveBeenLastCalledWith(
    'conversation-a:tour-g1',
    expect.any(AbortSignal),
    true,
  );
});

it('a title card scene shows its title alone, and a scene still to make says so', () => {
  const card = { scene_id: 's1', start: 0, end: 3, card: 'Winter' };
  const preview = (scene: object) => (
    <RuntimeContext.Provider
      value={{
        controller: {} as ClientController,
        platform: {} as ClientPlatform,
      }}
    >
      <LivePreview
        scenes={[scene as VideoSceneWrite]}
        shown={[scene as VideoScene]}
        captions={false}
        shape={16 / 9}
        projectId="vid-1a2b3c4d"
        version={1}
      />
    </RuntimeContext.Provider>
  );
  const { rerender } = render(preview(card));
  expect(screen.getByText('Winter')).toBeVisible();
  expect(screen.queryByText(/shows once the video is made/)).toBeNull();
  rerender(preview({ ...card, card: '' }));
  expect(screen.getByText(/shows once the video is made/)).toBeVisible();
});

it('before the video is made each scene shows its picture, with its title and caption, as long as it lasts', async () => {
  const scenes = [
    {
      scene_id: 'p1',
      source: 'box.png',
      end: 5,
      card: 'A red box',
      line: 'It is red.',
    },
    { scene_id: 'p2', source: 'walk.mp4', end: 4, card: '', line: 'It moves.' },
    { scene_id: 'p3', source: '', end: 2, card: 'The end', line: '' },
    { scene_id: 'p4', source: 'gone.mp4', end: 2, card: 'Lost', line: '' },
  ].map((scene) => ({
    ...scene,
    start: 0,
    speed: 1,
    source_ref: null,
    has_frame: Boolean(scene.source),
  })) as unknown as VideoScene[];
  const controller = {
    videoSceneFrame: vi.fn(async (_id: string, scene: string) =>
      scene === 'p4' ? undefined : `/frame/${scene}`,
    ),
  } as unknown as ClientController & Record<string, ReturnType<typeof vi.fn>>;
  vi.useFakeTimers();
  render(
    <RuntimeContext.Provider
      value={{ controller, platform: {} as ClientPlatform }}
    >
      <LivePreview
        scenes={scenes as unknown as VideoSceneWrite[]}
        shown={scenes}
        captions
        shape={9 / 16}
        storyboard
        projectId="vid-frames01"
        version={1}
      />
    </RuntimeContext.Provider>,
  );
  const pass = (seconds: number) =>
    act(() => vi.advanceTimersByTimeAsync(seconds * 1000));
  await pass(0);
  expect(screen.getByAltText('Scene 1')).toHaveAttribute('src', '/frame/p1');
  expect(screen.getByText('A red box')).toBeVisible();
  expect(screen.getByText('It is red.')).toBeVisible();
  // One scene ahead, not the whole storyboard.
  expect(
    vi.mocked(controller.videoSceneFrame).mock.calls.map(([, scene]) => scene),
  ).toEqual(['p1', 'p2']);

  fireEvent.click(screen.getByRole('button', { name: 'Play the preview' }));
  await pass(4.9);
  // Its title is over the first seconds only; the scene lasts its five.
  expect(screen.getByAltText('Scene 1')).toBeVisible();
  expect(screen.queryByText('A red box')).toBeNull();
  await pass(0.2);
  expect(screen.getByAltText('Scene 2')).toHaveAttribute('src', '/frame/p2');
  await pass(4);
  expect(screen.getByText('The end')).toBeVisible();
  expect(screen.queryByText(/shows once the video is made/)).toBeNull();
  await pass(2);
  // Nothing to show of it, and it says so, also under a title.
  expect(screen.getByText('Lost')).toBeVisible();
  expect(screen.getByText(/shows once the video is made/)).toBeVisible();
  await pass(2);
  expect(screen.getByAltText('Scene 1')).toBeVisible();
  expect(
    screen.getByRole('button', { name: 'Play the preview' }),
  ).toBeVisible();
});
