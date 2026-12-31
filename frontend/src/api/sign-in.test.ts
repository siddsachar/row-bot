import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  claimLauncherSignIn,
  forgetSetupCode,
  SIGN_IN_LIMIT_MS,
} from './sign-in';

function fakeWindow(hash: string, extra: Record<string, unknown> = {}) {
  const replaceState = vi.fn();
  const target = {
    location: { hash, pathname: '/app-v2/', search: '?m=1' },
    history: { state: { key: 'k' }, replaceState },
    ...extra,
  } as unknown as Window;
  return { target, replaceState };
}

const reply = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status });

describe('claimLauncherSignIn', () => {
  it('claims the invitation once and removes it from the address', async () => {
    const { target, replaceState } = fakeWindow('#sign-in=rbi_v1.abc%2Edef');
    const request = vi.fn(
      async (url: RequestInfo | URL, _init?: RequestInit) =>
        String(url) === '/api/access/session'
          ? reply({ authenticated: true, may_act: false })
          : reply({ ok: true }),
    );
    await claimLauncherSignIn(target, request as typeof fetch);
    expect(replaceState).toHaveBeenCalledWith({ key: 'k' }, '', '/app-v2/?m=1');
    expect(request).toHaveBeenCalledTimes(2);
    const [url, init] = request.mock.calls[1] as unknown as [
      string,
      RequestInit,
    ];
    expect(url).toBe('/api/access/invitations/claim');
    expect(init).toEqual(
      expect.objectContaining({ method: 'POST', credentials: 'same-origin' }),
    );
    expect(JSON.parse(String(init.body))).toEqual({
      invitation: 'rbi_v1.abc.def',
      display_name: 'Browser on this computer',
    });
  });

  it('names the desktop window and keeps the rest of the address', async () => {
    const { target, replaceState } = fakeWindow('#panel=files&sign-in=tok', {
      pywebview: {},
    });
    const request = vi.fn(
      async (url: RequestInfo | URL, _init?: RequestInit) =>
        String(url) === '/api/access/session'
          ? reply({ authenticated: true, may_act: false })
          : reply({ ok: true }),
    );
    await claimLauncherSignIn(target, request as typeof fetch);
    expect(replaceState).toHaveBeenCalledWith(
      { key: 'k' },
      '',
      '/app-v2/?m=1#panel=files',
    );
    const body = JSON.parse(
      String((request.mock.calls[1][1] as RequestInit).body),
    );
    expect(body.display_name).toBe('Row-Bot window');
  });

  it('leaves the invitation unused when this tab is already signed in', async () => {
    const { target, replaceState } = fakeWindow('#sign-in=tok');
    const request = vi.fn(async () =>
      reply({ authenticated: true, may_act: true }),
    );
    await claimLauncherSignIn(target, request as typeof fetch);
    expect(replaceState).toHaveBeenCalled();
    expect(request).toHaveBeenCalledTimes(1);
  });

  it('does nothing without a sign-in in the address', async () => {
    const { target, replaceState } = fakeWindow('#panel=files');
    const request = vi.fn();
    await claimLauncherSignIn(target, request as unknown as typeof fetch);
    expect(replaceState).not.toHaveBeenCalled();
    expect(request).not.toHaveBeenCalled();
  });

  it('still opens the page when the server cannot be reached', async () => {
    const { target } = fakeWindow('#sign-in=tok');
    const request = vi.fn(async () => {
      throw new TypeError('offline');
    });
    await expect(
      claimLauncherSignIn(target, request as unknown as typeof fetch),
    ).resolves.toBeUndefined();
  });
});

describe('forgetSetupCode', () => {
  it('takes a setup link’s used code out of the address, and keeps the rest (A1)', () => {
    for (const [hash, kept] of [
      ['#code=ABCD-EFGH-JKMN', '/app-v2/?m=1'],
      ['#panel=files&code=ABCD-EFGH-JKMN', '/app-v2/?m=1#panel=files'],
      ['#code=ABCD-EFGH-JKMN&panel=files', '/app-v2/?m=1#panel=files'],
    ]) {
      const { target, replaceState } = fakeWindow(hash);
      forgetSetupCode(target);
      expect(replaceState).toHaveBeenCalledWith({ key: 'k' }, '', kept);
    }
  });

  it('leaves an address without a setup code alone', () => {
    for (const hash of ['', '#panel=files', '#barcode=1', '#sign-in=tok']) {
      const { target, replaceState } = fakeWindow(hash);
      forgetSetupCode(target);
      expect(replaceState).not.toHaveBeenCalled();
    }
  });
});

describe('a sign-in without an answer', () => {
  afterEach(() => vi.useRealTimers());

  /** Never answers the requests `lost` names (by their number); it ends them when they are given up. */
  const losing = (lost: number[], signedIn: () => boolean) => {
    const asked: string[] = [];
    const request = vi.fn(
      async (url: RequestInfo | URL, init?: RequestInit) => {
        asked.push(String(url).split('/').at(-1)!);
        if (lost.includes(asked.length))
          return new Promise<Response>((_, reject) =>
            init!.signal!.addEventListener('abort', () =>
              reject(new DOMException('Cancelled', 'AbortError')),
            ),
          );
        return String(url) === '/api/access/session'
          ? reply({ authenticated: true, may_act: signedIn() })
          : reply({ ok: true });
      },
    );
    return { asked, request: request as unknown as typeof fetch };
  };

  it('is tried again, and signs in', async () => {
    vi.useFakeTimers();
    const { asked, request } = losing([1], () => false);
    const done = claimLauncherSignIn(
      fakeWindow('#sign-in=tok').target,
      request,
    );
    await vi.advanceTimersByTimeAsync(SIGN_IN_LIMIT_MS);
    await done;
    expect(asked).toEqual(['session', 'session', 'claim']);
  });

  it('never claims twice once Row-Bot took the invitation', async () => {
    vi.useFakeTimers();
    let calls = 0;
    const { asked, request } = losing([2], () => ++calls > 1);
    const done = claimLauncherSignIn(
      fakeWindow('#sign-in=tok').target,
      request,
    );
    await vi.advanceTimersByTimeAsync(SIGN_IN_LIMIT_MS);
    await done;
    expect(asked).toEqual(['session', 'claim', 'session']);
  });

  it('lets the page open when no answer comes at all', async () => {
    vi.useFakeTimers();
    const { asked, request } = losing([1, 2, 3], () => false);
    const done = claimLauncherSignIn(
      fakeWindow('#sign-in=tok').target,
      request,
    );
    await vi.advanceTimersByTimeAsync(3 * SIGN_IN_LIMIT_MS);
    await done;
    expect(asked).toHaveLength(3);
    expect(vi.getTimerCount()).toBe(0);
  });
});
