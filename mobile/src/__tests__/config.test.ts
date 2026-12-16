import type * as Errors from '../api/errors';
import type * as Config from '../config';

const original = process.env.EXPO_PUBLIC_API_BASE_URL;

afterEach(() => {
  if (original === undefined) delete process.env.EXPO_PUBLIC_API_BASE_URL;
  else process.env.EXPO_PUBLIC_API_BASE_URL = original;
});

function load(url?: string) {
  if (url === undefined) delete process.env.EXPO_PUBLIC_API_BASE_URL;
  else process.env.EXPO_PUBLIC_API_BASE_URL = url;
  let config!: typeof Config;
  let errors!: typeof Errors;
  // Loaded again each time, because the URL is read once, when the module loads.
  jest.isolateModules(() => {
    config = jest.requireActual('../config');
    errors = jest.requireActual('../api/errors');
  });
  return { config, errors };
}

test.each(['https://api.test', ' "https://api.test/" ', 'https://api.test/api/mobile/v1'])('accepts %s', (url) => {
  const { config } = load(url);
  expect(config.API_BASE_URL).toBe('https://api.test/api/mobile/v1');
  expect(config.API_URL_PROBLEM).toBeNull();
});

test.each([
  [undefined, 'missing'],
  ['  ', 'missing'],
  ['http://api.test', 'not secure'],
  ['api.test', 'not secure'],
  ['https://', 'not secure'],
])('refuses %s with a clear message', (url, text) => {
  const { config, errors } = load(url);
  expect(config.API_BASE_URL).toBe('');
  const error = errors.toApiError(new Error('x'));
  expect(error.error_code).toBe('NOT_CONFIGURED');
  expect(error.message).toContain(text);
});
