import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { ClientController } from '../../api/controller';
import type { VideoScene, VideoSceneWrite } from '../../api/types';
import type { ClientPlatform } from '../../platform';
import { RuntimeContext } from '../../runtime';
import { LivePreview } from './LivePreview';

beforeEach(() => {
  vi.stubGlobal('URL', {
    ...URL,
    createObjectURL: (blob: Blob) =>
      blob.type === 'video/webm' ? 'blob:webm' : 'blob:mp4',
    revokeObjectURL: () => undefined,
  });
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

it("plays a clip from its WebM copy when the browser can't play its H.264 (G1)", async () => {
  const controller = {
    download: vi.fn(async () => new Blob(['h264'], { type: 'video/mp4' })),
    attachmentWebm: vi.fn(
      async () => new Blob(['vp9'], { type: 'video/webm' }),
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
      />
    </RuntimeContext.Provider>,
  );
  // "Scene 1" is a placeholder until the clip is fetched, then its player.
  await waitFor(() =>
    expect(screen.getByLabelText('Scene 1')).toHaveAttribute('src', 'blob:mp4'),
  );
  const clip = screen.getByLabelText('Scene 1');

  fireEvent.error(clip);

  await waitFor(() =>
    expect(screen.getByLabelText('Scene 1')).toHaveAttribute(
      'src',
      'blob:webm',
    ),
  );
  expect(controller.attachmentWebm).toHaveBeenCalledExactlyOnceWith(
    'conversation-a:tour-g1',
    expect.any(AbortSignal),
  );
});
