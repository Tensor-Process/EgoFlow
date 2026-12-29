import { systemMessage, msg } from './format.js';
export class ApiError extends Error {
  constructor(
    message: string,
    readonly code: string,
    readonly status: number,
  ) {
    super(message);
    this.name = 'ApiError';
  }
}

type JsonRequestOptions = {
  body?: object;
  signal?: AbortSignal;
  cache?: RequestCache;
  errorMessage?: string;
};

export async function requestJson<T>(path: string, options: JsonRequestOptions = {}): Promise<T> {
  const { body, signal, cache, errorMessage } = options;
  const init: RequestInit = {
    ...(body === undefined
      ? {}
      : {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        }),
    ...(signal ? { signal } : {}),
    ...(cache ? { cache } : {}),
  };
  const response = await fetch(path, Object.keys(init).length ? init : undefined);
  const value = await response.json();
  if (!response.ok) {
    throw new ApiError(
      systemMessage(value.error, value.code) ||
        errorMessage ||
        `${msg('请求失败 (')}${response.status})`,
      value.code || '',
      response.status,
    );
  }
  return value as T;
}
