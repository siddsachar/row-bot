import { expect, it } from 'vitest';
import { isPublicAddress } from './endpoint-address';

// The server reads the same addresses the same way: test_model_pill_status.py.
it.each([
  'https://gateway.example.com/v1',
  'https://gateway.example.com./v1',
  'https://box.tailnet.ts.net/v1',
  'http://8.8.8.8:8000/v1',
  'http://100.128.0.1/v1',
  'http://172.32.0.1/v1',
  'http://[2606:4700::1111]/v1',
  'http://[::ffff:8.8.8.8]/v1',
])('%s is on the internet', (url) => {
  expect(isPublicAddress(url)).toBe(true);
});

it.each([
  'http://localhost:1234/v1',
  'http://models.localhost/v1',
  'http://127.0.0.1:8080/v1',
  'http://0.0.0.0:8080/v1',
  'http://10.0.0.5/v1',
  'http://172.16.0.9/v1',
  'http://192.168.1.20:8000/v1',
  'http://100.101.102.103:11434/v1',
  'http://169.254.10.1/v1',
  'http://[::1]:8080/v1',
  'http://[fd7a:115c:a1e0::1]/v1',
  'http://[fe80::1]/v1',
  'http://[::ffff:10.0.0.5]/v1',
  'http://rack:8000/v1',
  'http://rack.local/v1',
  'http://rack.home.arpa/v1',
  'http://host.docker.internal:11434/v1',
  // Not an address yet.
  '',
  'https://',
  'gateway.example.com/v1',
])('%s is not', (url) => {
  expect(isPublicAddress(url)).toBe(false);
});
