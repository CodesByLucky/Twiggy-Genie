export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

type ApiOptions = {
  method?: 'POST' | 'PUT' | 'DELETE';
  token?: string;
  body?: unknown;
  share?: string;
};

async function request(
  path: string,
  { method, token, body, share }: ApiOptions,
  signal?: AbortSignal,
) {
  const headers = new Headers({ Accept: 'application/json' });
  if (token) headers.set('Authorization', `Bearer ${token}`);
  if (share) headers.set('X-Twiggy-Share', share);
  if (body !== undefined) headers.set('Content-Type', 'application/json');

  let response: Response;
  try {
    response = await fetch(`/api${path}`, {
      method,
      headers,
      body: JSON.stringify(body),
      cache: 'no-store',
      signal,
    });
  } catch (error) {
    if (signal?.aborted) throw error;
    throw new Error('Twiggy is unreachable. Check your connection and try again.');
  }

  if (!response.ok) {
    const payload: { detail?: unknown } = await response.json().catch(() => ({}));
    const detail = payload.detail;
    const fallback = 'Twiggy could not complete the request. Try again.';
    const message =
      typeof detail === 'string'
        ? detail
        : Array.isArray(detail)
          ? detail
              .filter((item) => typeof item?.msg === 'string')
              .map((item) => item.msg)
              .join(' ')
          : detail &&
              typeof detail === 'object' &&
              'message' in detail &&
              typeof detail.message === 'string'
            ? detail.message
            : fallback;
    throw new ApiError(message || fallback, response.status);
  }

  return response;
}

export async function api<T>(path: string, options: ApiOptions = {}): Promise<T> {
  const response = await request(path, options);
  if (response.status === 204) return undefined as T;
  return response.json();
}

export function errorMessage(error: unknown) {
  return error instanceof Error ? error.message : 'Something went wrong. Try again.';
}

export async function streamEvents(
  path: string,
  options: ApiOptions,
  receive: (event: string, data: unknown) => void,
  signal?: AbortSignal,
) {
  const response = await request(path, options, signal);
  if (!response.body || !response.headers.get('content-type')?.includes('text/event-stream')) {
    throw new Error('Genie could not open the live stream.');
  }
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let pending = '';
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      pending += value;
      let boundary: number;
      while ((boundary = pending.indexOf('\n\n')) >= 0) {
        const frame = pending.slice(0, boundary);
        pending = pending.slice(boundary + 2);
        const event = frame
          .split('\n')
          .find((line) => line.startsWith('event: '))
          ?.slice(7);
        const data = frame
          .split('\n')
          .find((line) => line.startsWith('data: '))
          ?.slice(6);
        if (event && data) {
          const decoded = JSON.parse(data);
          if (event === 'error') throw new ApiError(decoded.message, decoded.status);
          receive(event, decoded);
        }
      }
    }
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}
