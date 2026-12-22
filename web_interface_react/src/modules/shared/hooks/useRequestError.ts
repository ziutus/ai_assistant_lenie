import React from "react";
import { probeBackend } from "../utils/backendProbe";
import { describeRequestError, type RequestErrorInfo } from "../utils/requestError";

/**
 * Error state of a page: `setError("")` clears, `setError("Zaznacz…")` shows a
 * plain message, `setError("Błąd scalania", cause)` adds the reason and the
 * copyable technical details. `cause` is an axios or `apiFetch` failure, or any
 * other Error (for example the message of a failed background job).
 */
export function useRequestError(apiUrl: string, context: Record<string, string | number | null | undefined>) {
  const [error, setState] = React.useState<RequestErrorInfo>({ summary: "", details: "" });
  const latest = React.useRef(0);
  const contextRef = React.useRef(context);
  contextRef.current = context;

  const setError = React.useCallback((message: string, cause?: unknown) => {
    const id = ++latest.current;
    if (cause === undefined) {
      setState({ summary: message, details: "" });
      return;
    }
    const isRequest = Boolean(cause && typeof cause === "object" && "config" in cause);
    const info = describeRequestError(cause, message, { context: contextRef.current });
    if (!isRequest) {
      const text = cause instanceof Error ? cause.message : String(cause);
      info.summary = text ? `${message}: ${text}` : message;
    }
    setState(info);
    if (isRequest && !(cause as { response?: unknown }).response) {
      void probeBackend(apiUrl).then((lines) => {
        if (latest.current === id) setState({ ...info, details: [info.details, ...lines].join("\n") });
      });
    }
  }, [apiUrl]);

  return [error, setError] as const;
}
