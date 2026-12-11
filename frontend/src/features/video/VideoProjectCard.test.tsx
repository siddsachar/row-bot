import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import type { ClientController } from '../../api/controller';
import type { ClientPlatform } from '../../platform';
import { RuntimeContext } from '../../runtime';
import { onVideoRequest, type VideoRequest } from './open-video';
import { VideoProjectCard } from './VideoProjectCard';

afterEach(() => vi.restoreAllMocks());

const made = {
  project_id: 'vid-00000001',
  title: 'Paper Tide',
  status: 'made',
  number: 1,
  latest: 1,
  versions: [],
  checks_passed: true,
  edit: {
    media_ref: 'conversation-a:edit-paper-tide',
    mime_type: 'video/mp4',
    output_name: 'Paper Tide.mp4',
  },
};

function card(besideFinal: boolean) {
  const controller = {
    subscribe: () => () => undefined,
    getSnapshot: () => ({ projection: null }),
    videoProject: vi.fn(async () => made),
    download: vi.fn(() => new Promise<Blob>(() => undefined)),
  } as unknown as ClientController;
  return render(
    <RuntimeContext.Provider
      value={{ controller, platform: {} as ClientPlatform }}
    >
      <VideoProjectCard
        projectId="vid-00000001"
        conversationId="conversation-a"
        besideFinal={besideFinal}
      />
    </RuntimeContext.Provider>,
  );
}

it('beside its final, a made video’s card has no second player and Open still opens its storyboard (R13)', async () => {
  const asked: VideoRequest[] = [];
  const stop = onVideoRequest((request) => {
    asked.push(request);
    return true;
  });
  try {
    card(true);
    const group = await screen.findByRole('group', {
      name: 'Paper Tide · video',
    });
    const open = await screen.findByRole('button', { name: 'Open' });
    expect(open).toBeEnabled();
    expect(group.querySelector('.recording-card-preview')).toBeNull();
    fireEvent.click(open);
    expect(asked).toEqual([
      {
        conversationId: 'conversation-a',
        projectId: 'vid-00000001',
        title: 'Paper Tide',
      },
    ]);
  } finally {
    stop();
  }
});
