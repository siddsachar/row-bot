import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import {
  canChooseOutput,
  chooseDevice,
  deviceChoice,
  listDevices,
  openMicrophone,
  resetDeviceChoice,
  type DeviceNotice,
} from './devices';
import { BrowserVoiceAudio, CAPTURE_CONSTRAINTS } from './voice-audio';

/** A microphone track; the browser ends it when its device goes away. */
class FakeTrack extends EventTarget {
  kind = 'audio';
  enabled = true;
  stop = vi.fn();
  constructor(readonly deviceId: string) {
    super();
  }
  getSettings() {
    return { deviceId: this.deviceId };
  }
}

type Row = { deviceId: string; kind: MediaDeviceKind; label: string };

/** The system's audio devices, which a test plugs in and pulls out. */
class FakeDevices extends EventTarget {
  rows: Row[] = [
    { deviceId: 'default', kind: 'audioinput', label: 'Default - Laptop mic' },
    { deviceId: 'laptop', kind: 'audioinput', label: 'Laptop mic' },
    { deviceId: 'headset', kind: 'audioinput', label: 'Headset (WH-1000XM5)' },
    {
      deviceId: 'default',
      kind: 'audiooutput',
      label: 'Default - Laptop speakers',
    },
    { deviceId: 'speakers', kind: 'audiooutput', label: 'Laptop speakers' },
    { deviceId: 'phones', kind: 'audiooutput', label: 'Headset (WH-1000XM5)' },
  ];
  asked: MediaTrackConstraints[] = [];
  tracks: FakeTrack[] = [];
  /** Like a browser weighing an `ideal` id against the other settings and choosing another microphone. */
  idealTradedAway = false;
  /** Microphones another app holds, which can't be opened. */
  busy = new Set<string>();
  async enumerateDevices() {
    return this.rows.map((row) => ({ ...row, groupId: '' }));
  }
  async getUserMedia(constraints: { audio: MediaTrackConstraints }) {
    this.asked.push(constraints.audio);
    const inputs = this.rows.filter(
      (row) => row.kind === 'audioinput' && row.deviceId !== 'default',
    );
    if (!inputs.length)
      throw Object.assign(new Error('none'), { name: 'NotFoundError' });
    const asked = constraints.audio.deviceId as
      { ideal?: string; exact?: string } | undefined;
    if (asked?.exact) {
      if (!inputs.some((row) => row.deviceId === asked.exact))
        throw Object.assign(new Error('gone'), {
          name: 'OverconstrainedError',
        });
      if (this.busy.has(asked.exact))
        throw Object.assign(new Error('busy'), { name: 'NotReadableError' });
    }
    const wanted = asked?.exact ?? (this.idealTradedAway ? '' : asked?.ideal);
    const track = new FakeTrack(
      inputs.some((row) => row.deviceId === wanted) ? wanted! : 'laptop',
    );
    this.tracks.push(track);
    return {
      getTracks: () => [track],
      getAudioTracks: () => [track],
    } as unknown as MediaStream;
  }
  unplug(id: string) {
    this.rows = this.rows.filter((row) => row.deviceId !== id);
    this.tracks
      .filter((track) => track.deviceId === id)
      .forEach((track) => track.dispatchEvent(new Event('ended')));
    this.dispatchEvent(new Event('devicechange'));
  }
  plug(row: Row) {
    this.rows.push(row);
    this.dispatchEvent(new Event('devicechange'));
  }
}

/** An audio context that plays nowhere; *sinks* adds Chromium's setSinkId. */
function fakeContexts(sinks: boolean) {
  const node = () => ({
    connect: (next: unknown) => next,
    gain: { value: 1, setTargetAtTime() {}, setValueAtTime() {} },
    fftSize: 512,
    getFloatTimeDomainData() {},
    port: { onmessage: null },
  });
  const sinkIds: string[] = [];
  class Context {
    state = 'running';
    currentTime = 0;
    destination = {};
    audioWorklet = { addModule: async () => undefined };
    createMediaStreamSource = node;
    createGain = node;
    createAnalyser = node;
    createMediaStreamDestination = node;
    resume = async () => undefined;
    close = async () => undefined;
  }
  if (sinks)
    Object.assign(Context.prototype, {
      setSinkId: async (id: string) => {
        sinkIds.push(id);
      },
    });
  vi.stubGlobal('AudioContext', Context);
  vi.stubGlobal(
    'AudioWorkletNode',
    class {
      port = { onmessage: null };
      connect = (next: unknown) => next;
    },
  );
  vi.stubGlobal(
    'requestAnimationFrame',
    vi.fn(() => 0),
  );
  return sinkIds;
}

let devices: FakeDevices;

beforeEach(() => {
  localStorage.clear();
  resetDeviceChoice();
  devices = new FakeDevices();
  vi.stubGlobal('navigator', {
    ...navigator,
    userAgent: 'Chrome',
    mediaDevices: devices,
  });
});

afterEach(() => vi.unstubAllGlobals());

async function started(choice = {}) {
  chooseDevice(choice);
  const notices: (DeviceNotice | null)[] = [];
  const audio = new BrowserVoiceAudio();
  await audio.startCapture({
    frame: () => undefined,
    level: () => undefined,
    device: (notice) => notices.push(notice),
  });
  return { audio, notices };
}

it('lists microphones and speakers by their system names, without the default stand-ins', async () => {
  const list = await listDevices(devices as unknown as MediaDevices);
  expect(list.inputs).toEqual([
    { id: 'laptop', label: 'Laptop mic' },
    { id: 'headset', label: 'Headset (WH-1000XM5)' },
  ]);
  expect(list.outputs.map((device) => device.label)).toEqual([
    'Laptop speakers',
    'Headset (WH-1000XM5)',
  ]);
  expect(list).toMatchObject({
    named: true,
    defaults: { input: 'Laptop mic', output: 'Laptop speakers' },
  });
  // Before the microphone is allowed the browser gives no names.
  devices.rows = devices.rows.map((row) => ({ ...row, label: '' }));
  const unnamed = await listDevices(devices as unknown as MediaDevices);
  expect(unnamed.named).toBe(false);
  expect(unnamed.inputs.map((device) => device.label)).toEqual([
    'Microphone 1',
    'Microphone 2',
  ]);
});

it('remembers the choice in this browser, and keeps it for the page when storage is blocked', () => {
  chooseDevice({ input: 'headset' });
  chooseDevice({ output: 'phones' });
  resetDeviceChoice();
  expect(deviceChoice()).toEqual({ input: 'headset', output: 'phones' });
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
    throw new Error('blocked');
  });
  chooseDevice({ input: 'laptop' });
  expect(deviceChoice().input).toBe('laptop');
  vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
    throw new Error('blocked');
  });
  resetDeviceChoice();
  expect(deviceChoice()).toEqual({ input: '', output: '' });
  vi.restoreAllMocks();
});

it('asks for the chosen microphone and says when the default stood in', async () => {
  const media = devices as unknown as MediaDevices;
  const chosen = await openMicrophone(CAPTURE_CONSTRAINTS, 'headset', media);
  expect(devices.asked.at(-1)).toEqual({
    ...CAPTURE_CONSTRAINTS,
    deviceId: { exact: 'headset' },
  });
  expect(chosen.fellBack).toBe(false);
  const gone = await openMicrophone(CAPTURE_CONSTRAINTS, 'usb-mic', media);
  expect(devices.asked.at(-1)).toEqual(CAPTURE_CONSTRAINTS);
  expect(gone.fellBack).toBe(true);
  const plain = await openMicrophone(CAPTURE_CONSTRAINTS, '', media);
  expect(devices.asked.at(-1)).toEqual(CAPTURE_CONSTRAINTS);
  expect(plain.fellBack).toBe(false);
});

it('listens with the chosen microphone while it is plugged in, whatever else the browser would weigh (VF6)', async () => {
  const media = devices as unknown as MediaDevices;
  devices.idealTradedAway = true;
  const opened = await openMicrophone(CAPTURE_CONSTRAINTS, 'headset', media);
  expect(opened.stream.getAudioTracks()[0].getSettings().deviceId).toBe(
    'headset',
  );
  expect(opened.fellBack).toBe(false);
});

it('listens with the default when the chosen microphone is busy, and a refused permission still stops', async () => {
  const media = devices as unknown as MediaDevices;
  devices.busy.add('headset');
  const busy = await openMicrophone(CAPTURE_CONSTRAINTS, 'headset', media);
  expect(busy.stream.getAudioTracks()[0].getSettings().deviceId).toBe('laptop');
  expect(busy.fellBack).toBe(true);
  const refused = Object.assign(new Error('no'), { name: 'NotAllowedError' });
  const denied = {
    getUserMedia: vi.fn(async () => {
      throw refused;
    }),
  } as unknown as MediaDevices;
  await expect(
    openMicrophone(CAPTURE_CONSTRAINTS, 'headset', denied),
  ).rejects.toBe(refused);
  expect(denied.getUserMedia).toHaveBeenCalledTimes(1);
});

it('offers a speaker choice only where audio contexts can play to one', () => {
  fakeContexts(false);
  expect(canChooseOutput()).toBe(false);
  fakeContexts(true);
  expect(canChooseOutput()).toBe(true);
});

it('falls back to the default microphone when the chosen one is unplugged mid-session, and goes back when it returns', async () => {
  fakeContexts(true);
  const { audio, notices } = await started({ input: 'headset' });
  expect(devices.asked.at(-1)?.deviceId).toEqual({ exact: 'headset' });
  expect(notices).toEqual([]);
  devices.unplug('headset');
  await vi.waitFor(() => expect(notices).toEqual(['input']));
  // The default took over at once.
  expect(devices.tracks.at(-1)?.deviceId).toBe('laptop');
  devices.plug({
    deviceId: 'headset',
    kind: 'audioinput',
    label: 'Headset (WH-1000XM5)',
  });
  await vi.waitFor(() => expect(notices).toEqual(['input', null]));
  expect(devices.tracks.at(-1)?.deviceId).toBe('headset');
  // The replaced microphone is released.
  expect(devices.tracks[1].stop).toHaveBeenCalled();
  audio.close();
});

it('switches microphone at once when the person chooses another, and keeps a mute', async () => {
  fakeContexts(true);
  const { audio } = await started();
  audio.setMicEnabled(false);
  chooseDevice({ input: 'headset' });
  await vi.waitFor(() =>
    expect(devices.tracks.at(-1)).toMatchObject({
      deviceId: 'headset',
      enabled: false,
    }),
  );
  expect(devices.tracks[0].stop).toHaveBeenCalled();
  audio.close();
});

it('keeps what the person chooses or unplugs while a microphone is still being set up', async () => {
  const sinks = fakeContexts(true);
  const { audio, notices } = await started();
  let ready = () => {};
  const Base = AudioContext as unknown as new () => object;
  vi.stubGlobal(
    'AudioContext',
    class extends Base {
      audioWorklet = {
        addModule: () => new Promise<void>((resolve) => (ready = resolve)),
      };
    },
  );
  const settle = () => new Promise((done) => setTimeout(done, 0));
  const opening = async (deviceId: string, count: number) => {
    await vi.waitFor(() => expect(devices.tracks).toHaveLength(count));
    expect(devices.tracks.at(-1)?.deviceId).toBe(deviceId);
    await settle();
  };

  // A speaker, chosen while the headset's microphone opens, stays chosen.
  chooseDevice({ input: 'headset' });
  await opening('headset', 2);
  chooseDevice({ output: 'phones' });
  ready();
  await settle();
  expect(sinks.at(-1)).toBe('phones');
  expect(notices).toEqual([]);

  // Another microphone, chosen meanwhile, is the one it listens with.
  chooseDevice({ input: 'laptop' });
  await opening('laptop', 3);
  chooseDevice({ input: 'headset' });
  ready();
  await opening('headset', 4);
  expect(devices.tracks[2].stop).toHaveBeenCalled();

  // Unplugged meanwhile: the default takes over and the bar says so.
  devices.unplug('headset');
  ready();
  await opening('laptop', 5);
  ready();
  await vi.waitFor(() => expect(notices).toEqual(['input']));
  expect(devices.tracks[4].stop).not.toHaveBeenCalled();
  audio.close();
});

it('says when no microphone is left, and listens again once one is connected', async () => {
  fakeContexts(true);
  const { audio, notices } = await started();
  devices.unplug('headset');
  devices.unplug('laptop');
  await vi.waitFor(() => expect(notices.at(-1)).toBe('no-input'));
  devices.plug({ deviceId: 'usb', kind: 'audioinput', label: 'USB mic' });
  await vi.waitFor(() => expect(notices.at(-1)).toBe(null));
  expect(devices.tracks.at(-1)?.deviceId).toBe('laptop');
  audio.close();
});

it('plays through the chosen speaker, and the default while it is disconnected', async () => {
  const sinks = fakeContexts(true);
  const { audio, notices } = await started({ output: 'phones' });
  expect(sinks).toEqual(['phones']);
  devices.unplug('phones');
  await vi.waitFor(() => expect(notices).toEqual(['output']));
  expect(sinks.at(-1)).toBe('');
  devices.plug({
    deviceId: 'phones',
    kind: 'audiooutput',
    label: 'Headset (WH-1000XM5)',
  });
  await vi.waitFor(() => expect(notices).toEqual(['output', null]));
  expect(sinks.at(-1)).toBe('phones');
  chooseDevice({ output: 'speakers' });
  await vi.waitFor(() => expect(sinks.at(-1)).toBe('speakers'));
  audio.close();
});

it('never picks a speaker where the browser cannot', async () => {
  fakeContexts(false);
  const { audio, notices } = await started({ output: 'phones' });
  devices.unplug('phones');
  await Promise.resolve();
  expect(notices).toEqual([]);
  audio.close();
});

it('stops following devices once closed', async () => {
  fakeContexts(true);
  const { audio } = await started({ input: 'headset' });
  audio.close();
  const asked = devices.asked.length;
  devices.unplug('headset');
  chooseDevice({ input: 'laptop' });
  await Promise.resolve();
  expect(devices.asked).toHaveLength(asked);
});

it.each(['close', 'pauseCapture'] as const)(
  'lets go of a microphone still being set up (%s)',
  async (stop) => {
    fakeContexts(false);
    let ready = () => {};
    const closed = vi.fn(async () => undefined);
    const Base = AudioContext as unknown as new () => object;
    vi.stubGlobal(
      'AudioContext',
      class extends Base {
        audioWorklet = {
          addModule: () => new Promise<void>((resolve) => (ready = resolve)),
        };
        close = closed;
      },
    );
    const audio = new BrowserVoiceAudio();
    const starting = audio.startCapture({ frame: vi.fn(), level: vi.fn() });
    await vi.waitFor(() => expect(devices.tracks).toHaveLength(1));
    await new Promise((settle) => setTimeout(settle, 0));
    audio[stop]();
    ready();
    await starting;
    expect(devices.tracks[0].stop).toHaveBeenCalled();
    expect(closed).toHaveBeenCalled();
    audio.close();
  },
);

it('starts without the echo loop when WebKit never answers its play()', async () => {
  fakeContexts(false);
  const track = {};
  const Base = AudioContext as unknown as new () => object;
  const connected: unknown[] = [];
  const destination = { name: 'speaker' };
  vi.stubGlobal(
    'AudioContext',
    class extends Base {
      destination = destination;
      createMediaStreamDestination = () => ({
        stream: { getTracks: () => [track] },
      });
      createGain = () => ({
        gain: { value: 1, setValueAtTime() {} },
        connect: (next: unknown) => connected.push(next) && next,
      });
    },
  );
  vi.stubGlobal(
    'RTCPeerConnection',
    class {
      ontrack: ((event: unknown) => void) | null = null;
      addTrack() {}
      createOffer = async () => ({});
      createAnswer = async () => ({});
      setLocalDescription = async () => undefined;
      setRemoteDescription = async () => {
        this.ontrack?.({ streams: [{}], track });
      };
      close() {}
    },
  );
  vi.stubGlobal(
    'Audio',
    class {
      play = () => new Promise(() => undefined);
    },
  );
  vi.stubGlobal('navigator', {
    ...navigator,
    userAgent: 'AppleWebKit Safari',
    mediaDevices: devices,
  });
  const audio = new BrowserVoiceAudio();
  await audio.startCapture({ frame: vi.fn(), level: vi.fn() });
  expect(connected.at(-1)).toBe(destination);
  audio.close();
});

it("starts when the browser closes the voice's audio before it resumes, with no stray error (Firefox)", async () => {
  fakeContexts(false);
  const Base = AudioContext as unknown as new () => object;
  vi.stubGlobal(
    'AudioContext',
    class extends Base {
      state = 'suspended';
      resume = () =>
        Promise.reject(
          new DOMException(
            'Closed before resume completed',
            'InvalidStateError',
          ),
        );
    },
  );
  const stray: unknown[] = [];
  const note = (reason: unknown) => stray.push(reason);
  process.on('unhandledRejection', note);
  try {
    const { audio } = await started();
    await new Promise((settle) => setTimeout(settle, 0));
    expect(devices.tracks).toHaveLength(1); // The microphone still opens.
    audio.close();
  } finally {
    process.off('unhandledRejection', note);
  }
  expect(stray).toEqual([]);
});

/** Collect unhandled rejections while *run* goes, and a turn after it. */
async function strays(run: () => Promise<void>) {
  const stray: unknown[] = [];
  const note = (reason: unknown) => stray.push(reason);
  process.on('unhandledRejection', note);
  try {
    await run();
    await new Promise((settle) => setTimeout(settle, 0));
  } finally {
    process.off('unhandledRejection', note);
  }
  return stray;
}

it("ignores WebKit's echo loop candidates that come after the loop closed, with no stray error", async () => {
  fakeContexts(false);
  const Base = AudioContext as unknown as new () => object;
  vi.stubGlobal(
    'AudioContext',
    class extends Base {
      createMediaStreamDestination = () => ({
        stream: { getTracks: () => [{}] },
      });
    },
  );
  const peers: {
    onicecandidate: ((event: { candidate: object | null }) => void) | null;
    added: number;
  }[] = [];
  vi.stubGlobal(
    'RTCPeerConnection',
    class {
      closed = false;
      added = 0;
      onicecandidate = null;
      ontrack: ((event: unknown) => void) | null = null;
      // Not a vi.fn: a spy handles the promises it returns, hiding a stray one.
      addIceCandidate = async () => {
        this.added++;
        if (this.closed)
          throw new DOMException('The peer is closed', 'InvalidStateError');
      };
      constructor() {
        peers.push(this);
      }
      addTrack() {}
      createOffer = async () => ({});
      createAnswer = async () => ({});
      setLocalDescription = async () => undefined;
      setRemoteDescription = async () => {
        this.ontrack?.({ streams: [{}], track: {} });
      };
      close() {
        this.closed = true;
      }
    },
  );
  // The loop gives up (as when it times out) and closes both peers.
  vi.stubGlobal(
    'Audio',
    class {
      play = () => Promise.reject(new Error('loopback_timeout'));
    },
  );
  vi.stubGlobal('navigator', {
    ...navigator,
    userAgent: 'AppleWebKit Safari',
    mediaDevices: devices,
  });

  const stray = await strays(async () => {
    const audio = new BrowserVoiceAudio();
    await audio.startCapture({ frame: vi.fn(), level: vi.fn() });
    // Each side's last candidate arrives late, for a peer already closed.
    peers.forEach((peer) => peer.onicecandidate?.({ candidate: {} }));
    peers.forEach((peer) => peer.onicecandidate?.({ candidate: null }));
    audio.close();
  });

  expect(peers).toHaveLength(2);
  expect(peers.map((peer) => peer.added)).toEqual([1, 1]);
  expect(stray).toEqual([]);
});

it('gives up on a microphone whose audio could not be set up, with no stray error from closing it', async () => {
  fakeContexts(false);
  const Base = AudioContext as unknown as new () => object;
  vi.stubGlobal(
    'AudioContext',
    class extends Base {
      audioWorklet = {
        addModule: () => Promise.reject(new Error('no_worklet')),
      };
      close = () =>
        Promise.reject(new DOMException('Already closed', 'InvalidStateError'));
    },
  );

  const stray = await strays(async () => {
    await expect(started()).rejects.toThrow('no_worklet');
  });

  expect(devices.tracks[0].stop).toHaveBeenCalled();
  expect(stray).toEqual([]);
});
