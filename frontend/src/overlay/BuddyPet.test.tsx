import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from '@testing-library/react';
import { useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ClientPlatform } from '../platform';
import type { BuddyPetRequest } from '../platform/types';
import { BuddyPet } from './BuddyPet';

// jsdom lays nothing out: Buddy's box is where the stylesheet puts it.
beforeEach(() => {
  vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(
    function (this: Element) {
      return this.classList.contains('buddy-pet')
        ? new DOMRect(436, 144, 168, 176)
        : new DOMRect(0, 0, 0, 0);
    },
  );
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const bubble = () => screen.queryByRole('region', { name: 'Buddy’s bubble' });
const press = (pet: HTMLElement) => {
  fireEvent.pointerDown(pet, { button: 0, pointerId: 1 });
  fireEvent.pointerUp(pet, { pointerId: 1 });
};

/** The host's answers; `layout` stays unanswered when the host is slow. */
function platform({
  slow = false,
  side = 'left' as 'left' | 'right',
  carries = false,
} = {}) {
  const requests: BuddyPetRequest[] = [];
  const moves: [number, number][] = [];
  const fake = {
    buddyPet: vi.fn(async (request: BuddyPetRequest) => {
      requests.push(request);
      if (request.action === 'layout') {
        if (slow) await new Promise(() => {});
        return { status: 'ok' as const, value: { side } };
      }
      if (request.action === 'state')
        return {
          status: 'ok' as const,
          value: { side, cursor: { x: 10, y: 20, age: 0.1 }, landed: 0 },
        };
      return {
        status: 'ok' as const,
        value: { accepted: request.action !== 'drag' || carries },
      };
    }),
    moveWindow: vi.fn((x: number, y: number) => {
      moves.push([x, y]);
      return true;
    }),
  } as unknown as ClientPlatform;
  return { fake, requests, moves };
}

function Pet({ host }: { host: ClientPlatform }) {
  const [open, setOpen] = useState(false);
  return (
    <BuddyPet
      platform={host}
      pack={null}
      snapshot={null}
      loadMedia={vi.fn()}
      open={open}
      onOpenChange={setOpen}
      onOpenMain={vi.fn()}
      onDock={vi.fn()}
      onHide={vi.fn()}
    >
      <p>Card content</p>
    </BuddyPet>
  );
}

describe('BuddyPet', () => {
  it('reports its layout and click mask, and opens its bubble on a click', async () => {
    const { fake, requests } = platform();
    render(<Pet host={fake} />);
    await act(async () => {});
    expect(requests).toContainEqual({ action: 'layout', expanded: false });
    const mask = requests.find((request) => request.action === 'hit');
    expect(mask).toMatchObject({ pet: [436, 144, 168, 176], bubble: null });
    // Until Buddy's silhouette is read, the whole box takes clicks.
    expect(atob((mask as { cells: string }).cells)).toHaveLength(72);

    const pet = screen.getByRole('button', { name: 'Show Buddy’s bubble' });
    fireEvent.pointerDown(pet, {
      button: 0,
      pointerId: 1,
      screenX: 50,
      screenY: 50,
    });
    fireEvent.pointerUp(pet, { pointerId: 1, screenX: 50, screenY: 50 });
    await act(async () => {});
    expect(screen.getByText('Card content')).toBeInTheDocument();
    expect(requests).toContainEqual({ action: 'layout', expanded: true });
    expect(bubble()).toHaveAttribute('data-side', 'left');

    fireEvent.keyDown(window, { key: 'Escape' });
    await waitFor(() =>
      expect(screen.queryByText('Card content')).not.toBeInTheDocument(),
    );
  });

  it('opens on the side with room, and places Buddy, without waiting for the host', async () => {
    vi.useFakeTimers();
    const { fake, requests } = platform({ slow: true });
    render(<Pet host={fake} />);
    await act(() => vi.advanceTimersByTimeAsync(300));
    const pet = screen.getByRole('button', { name: 'Show Buddy’s bubble' });
    press(pet);
    // At once, with the host's answer still to come; only the stylesheet places Buddy.
    expect(requests).toContainEqual({ action: 'layout', expanded: true });
    expect(bubble()).toHaveAttribute('data-side', 'left');
    expect(pet).not.toHaveAttribute('style');
  });

  it('eases the bubble out, taking no clicks, and drops it at once with reduced motion', async () => {
    vi.useFakeTimers();
    const { fake } = platform();
    const view = render(<Pet host={fake} />);
    const pet = screen.getByRole('button', { name: 'Show Buddy’s bubble' });
    press(pet);
    await act(() => vi.advanceTimersByTimeAsync(0));
    press(pet);
    const leaving = screen.getByText('Card content').parentElement;
    expect(leaving).toHaveAttribute('data-leaving', 'true');
    expect(leaving).toHaveAttribute('inert');
    await act(() => vi.advanceTimersByTimeAsync(200));
    expect(screen.queryByText('Card content')).not.toBeInTheDocument();

    view.unmount();
    vi.stubGlobal('matchMedia', () => ({
      matches: true,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    }));
    render(<Pet host={fake} />);
    const still = screen.getByRole('button', { name: 'Show Buddy’s bubble' });
    press(still);
    expect(screen.getByText('Card content')).toBeInTheDocument();
    press(still);
    expect(screen.queryByText('Card content')).not.toBeInTheDocument();
  });

  it.each([
    ['the page moves the window', false],
    ['the host carries it under the cursor', true],
  ])(
    'turns a press that moves into a drag that ends in a landing, not a click: %s',
    async (_how, carries) => {
      const { fake, requests, moves } = platform({ carries });
      const frame = vi
        .spyOn(window, 'requestAnimationFrame')
        .mockImplementation((callback) => {
          callback(0);
          return 1;
        });
      render(<Pet host={fake} />);
      await act(async () => {});
      const pet = screen.getByRole('button', { name: 'Show Buddy’s bubble' });
      fireEvent.pointerDown(pet, {
        button: 0,
        pointerId: 2,
        clientX: 80,
        clientY: 90,
        screenX: 500,
        screenY: 400,
      });
      fireEvent.pointerMove(pet, { pointerId: 2, screenX: 560, screenY: 380 });
      await act(async () => {});
      fireEvent.pointerUp(pet, { pointerId: 2, screenX: 560, screenY: 380 });
      await act(async () => {});
      expect(requests).toContainEqual({ action: 'drag', phase: 'start' });
      expect(requests).toContainEqual({ action: 'drag', phase: 'end' });
      // One of them moves it, never both.
      expect(moves.at(-1)).toEqual(carries ? undefined : [480, 290]);
      expect(
        requests.filter(
          (request) => request.action === 'drag' && request.phase === 'move',
        ).length > 0,
      ).toBe(carries);
      expect(screen.queryByText('Card content')).not.toBeInTheDocument();
      frame.mockRestore();
    },
  );

  it('says again where Buddy takes clicks when the host missed it', async () => {
    vi.useFakeTimers();
    const { fake, requests } = platform();
    const answer = vi.mocked(fake.buddyPet).getMockImplementation()!;
    const hits = () => requests.filter(({ action }) => action === 'hit').length;
    vi.mocked(fake.buddyPet).mockImplementation(async (request) => {
      const result = await answer(request);
      return request.action === 'hit' && hits() === 1
        ? { status: 'unavailable', reason: 'stale_document' }
        : result;
    });
    render(<Pet host={fake} />);
    await act(() => vi.advanceTimersByTimeAsync(3000));
    expect(hits()).toBe(2);
  });

  it('opens a small menu on right-click', async () => {
    const { fake } = platform();
    render(<Pet host={fake} />);
    await act(async () => {});
    fireEvent.contextMenu(
      screen.getByRole('button', { name: 'Show Buddy’s bubble' }),
    );
    expect(
      screen.getByRole('navigation', { name: 'Buddy menu' }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Dock Buddy' }),
    ).toBeInTheDocument();
  });
});
