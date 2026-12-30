import { expect, it } from 'vitest';
import { plainHttpElsewhere } from './plain-http';

it.each([
  'http://example.com/v1',
  'http://192.0.2.10/mcp',
  ' HTTP://8.8.8.8:8000 ',
  'http://[2001:4860::1]/v1',
  'http://172.32.0.1/v1',
])('a key for %s travels unencrypted elsewhere', (address) => {
  expect(plainHttpElsewhere(address)).toBe(true);
});

it.each([
  'https://example.com/v1',
  'http://localhost:1234/v1',
  'http://127.0.0.1:1234/v1',
  'http://[::1]:1234/v1',
  'http://192.168.1.20:8000/v1',
  'http://10.0.0.4/v1',
  'http://172.16.0.4/v1',
  'http://100.100.1.2/v1',
  'http://[fd12::1]/v1',
  'http://studio.local:8000/v1',
  'not an address',
  '',
])('%s stays on this computer or its network, or is encrypted', (address) => {
  expect(plainHttpElsewhere(address)).toBe(false);
});
