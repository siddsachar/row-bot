import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import TraceEngineSignIn from './TraceEngineSignIn';

const runtime = vi.hoisted(() => ({
  controller: {
    startTraceEngineSignIn: vi.fn(),
    traceEngineSignIn: vi.fn(),
    cancelTraceEngineSignIn: vi.fn(),
  },
}));
vi.mock('../../runtime', () => ({ useRuntime: () => runtime }));

const { controller } = runtime;
const flow = (phase: string, more = {}) => ({
  schema_version: 1,
  flow_id: 'trace-flow',
  phase,
  user_code: null,
  message: '',
  ...more,
});
const connect = () =>
  act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Connect Trace' }));
  });
const nextRead = () => act(() => vi.advanceTimersByTimeAsync(1000));

beforeEach(() => {
  vi.useFakeTimers();
  vi.resetAllMocks();
  controller.startTraceEngineSignIn.mockResolvedValue(flow('starting'));
  controller.cancelTraceEngineSignIn.mockResolvedValue(flow('cancelled'));
});
afterEach(() => vi.useRealTimers());

it('shows the code to approve, then says it is connected', async () => {
  const onConnected = vi.fn();
  render(<TraceEngineSignIn onConnected={onConnected} />);
  await connect();
  controller.traceEngineSignIn.mockResolvedValue(
    flow('waiting', { user_code: 'TULIP-42' }),
  );
  await nextRead();
  expect(screen.getByLabelText('Trace Engine code')).toHaveTextContent(
    'TULIP-42',
  );
  controller.traceEngineSignIn.mockResolvedValue(flow('done'));
  await nextRead();
  expect(onConnected).toHaveBeenCalledOnce();
  expect(screen.getByRole('status')).toHaveTextContent('is connected');
});

it('cancels before there is a code, and a late answer changes nothing', async () => {
  const onConnected = vi.fn();
  render(<TraceEngineSignIn onConnected={onConnected} />);
  await connect();
  let answer: (value: unknown) => void = () => {};
  controller.traceEngineSignIn.mockReturnValue(
    new Promise((resolve) => {
      answer = resolve;
    }),
  );
  await nextRead();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
  });
  expect(controller.cancelTraceEngineSignIn).toHaveBeenCalledWith('trace-flow');
  await act(async () => answer(flow('done')));
  expect(onConnected).not.toHaveBeenCalled();
  expect(screen.getByRole('button', { name: 'Connect Trace' })).toBeEnabled();
});

it('cancels when it is closed, even before the start has answered', async () => {
  const waiting = render(<TraceEngineSignIn onConnected={vi.fn()} />);
  await connect();
  waiting.unmount();
  expect(controller.cancelTraceEngineSignIn).toHaveBeenCalledTimes(1);

  let started: (value: unknown) => void = () => {};
  controller.startTraceEngineSignIn.mockReturnValue(
    new Promise((resolve) => {
      started = resolve;
    }),
  );
  const starting = render(<TraceEngineSignIn onConnected={vi.fn()} />);
  await connect();
  starting.unmount();
  await act(async () => started(flow('starting')));
  expect(controller.cancelTraceEngineSignIn).toHaveBeenCalledTimes(2);
});

it('says why it did not connect and offers to try again', async () => {
  render(<TraceEngineSignIn onConnected={vi.fn()} />);
  await connect();
  controller.traceEngineSignIn.mockResolvedValue(
    flow('missing', { message: 'Trace Engine isn’t open on this computer.' }),
  );
  await nextRead();
  expect(screen.getByRole('alert')).toHaveTextContent('isn’t open');
  expect(screen.getByRole('button', { name: 'Connect Trace' })).toBeEnabled();
  expect(
    screen.getByRole('link', { name: 'Get Trace Engine' }),
  ).toHaveAttribute('href', 'https://www.yourtraceapp.com/engine/');
});
