/**
 * `fetch` that keeps what `describeRequestError()` needs. A thrown error (no
 * response, unreadable body) has the axios shape; a parsed body remembers its
 * request, so `requestFailure(data)` can describe an answer that reports a failure.
 */

export interface RequestFailure {
  message: string;
  config: { method: string; url: string };
  response?: { status?: number; statusText?: string; data?: unknown };
}

const FAILURE = Symbol("requestFailure");

export async function apiFetch(url: string, init?: RequestInit) {
  const config = { method: init?.method ?? "GET", url };
  let response: Response;
  try {
    response = await (init ? fetch(url, init) : fetch(url));
  } catch (error) {
    throw { config, message: error instanceof Error ? error.message : String(error) } as RequestFailure;
  }
  const answer = { status: response.status, statusText: response.statusText };
  return {
    ok: response.ok,
    status: response.status,
    json: async (): Promise<any> => {
      let data: any;
      try {
        data = await response.json();
      } catch (error) {
        throw {
          config,
          response: answer,
          message: `Nieczytelna odpowiedź serwera: ${error instanceof Error ? error.message : String(error)}`,
        } as RequestFailure;
      }
      if (data && typeof data === "object") {
        const failure: RequestFailure = { config, response: { ...answer, data }, message: "Serwer zgłosił niepowodzenie" };
        Object.defineProperty(data, FAILURE, { value: failure, configurable: true });
      }
      return data;
    },
  };
}

export function requestFailure(data: unknown): RequestFailure | undefined {
  return data && typeof data === "object" ? (data as { [FAILURE]?: RequestFailure })[FAILURE] : undefined;
}
