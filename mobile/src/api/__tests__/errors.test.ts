import { AxiosError, AxiosHeaders, type InternalAxiosRequestConfig } from 'axios';

process.env.EXPO_PUBLIC_API_BASE_URL = 'https://example.ngrok-free.app';
// eslint-disable-next-line @typescript-eslint/no-require-imports
const { toApiError } = require('../errors') as typeof import('../errors');

function axiosError(status?: number, data?: unknown, headers?: Record<string, string>): AxiosError {
  const config = { headers: new AxiosHeaders() } as InternalAxiosRequestConfig;
  if (status === undefined) {
    return new AxiosError('Network Error', AxiosError.ERR_NETWORK, config);
  }
  return new AxiosError(
    `Request failed with status code ${status}`,
    AxiosError.ERR_BAD_RESPONSE,
    config,
    undefined,
    { status, statusText: '', headers: headers ?? {}, config, data },
  );
}

test('network error shows connection message', () => {
  expect(toApiError(axiosError())).toMatchObject({
    error_code: 'NETWORK_ERROR',
    message: 'Cannot reach the server. Check your internet connection and try again.',
  });
});

test('502 without backend JSON shows connection message', () => {
  expect(toApiError(axiosError(502, '<html>Bad Gateway</html>'))).toMatchObject({
    error_code: 'NETWORK_ERROR',
    message: 'Cannot reach the server. Check your internet connection and try again.',
  });
});

test('500 shows server error message', () => {
  expect(toApiError(axiosError(500, 'Internal Server Error'))).toMatchObject({
    error_code: 'INTERNAL_ERROR',
    message: 'Server error, please try again later.',
  });
  expect(toApiError(axiosError(500, { error_code: 'INTERNAL_ERROR', message: 'traceback' }))).toMatchObject({
    error_code: 'INTERNAL_ERROR',
    message: 'Server error, please try again later.',
  });
});

test('backend 503 JSON message stays', () => {
  expect(
    toApiError(axiosError(503, { error_code: 'SERVICE_UNAVAILABLE', message: 'Database maintenance in progress.' })),
  ).toEqual({
    error_code: 'SERVICE_UNAVAILABLE',
    message: 'Database maintenance in progress.',
  });
});
