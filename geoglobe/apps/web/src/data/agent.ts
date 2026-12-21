import type { PatchOp } from '@geoglobe/scene-schema';
import { API_URL } from './api';
import { getAuthToken, handleUnauthorized } from './auth';

/** Agent socket URL; resolves a relative API_URL (e.g. `/api`) against the page. */
function agentSocketUrl(): string {
  const url = new URL(`${API_URL}/ws/agent`, window.location.href);
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
  return url.toString();
}

export interface AgentEvent {
  type:
    | 'ready'
    | 'text_delta'
    | 'text'
    | 'tool_use'
    | 'patch'
    | 'tool_result'
    | 'usage'
    | 'done'
    | 'error';
  data: {
    text?: string;
    name?: string;
    input?: Record<string, unknown>;
    ops?: PatchOp[];
    result?: string;
    message?: string;
    status?: number;
    subject?: string;
    input_tokens?: number;
    output_tokens?: number;
    cost_usd?: number;
    trace_id?: string;
  };
}

/**
 * Open a WebSocket to the agent, send one query, and stream events to `onEvent` until
 * the agent finishes (`done`), errors, or the socket closes. Resolves when complete.
 */
export function runAgentQuery(query: string, onEvent: (e: AgentEvent) => void): Promise<void> {
  return new Promise((resolve) => {
    let ws: WebSocket;
    try {
      ws = new WebSocket(agentSocketUrl());
    } catch {
      onEvent({ type: 'error', data: { message: 'could not open agent connection' } });
      resolve();
      return;
    }

    const finish = () => {
      try {
        ws.close();
      } catch {
        /* ignore */
      }
      resolve();
    };

    // Browsers can't set headers on a WebSocket handshake. The token goes in the first
    // message rather than the URL, so it never lands in proxy or server access logs.
    const token = getAuthToken();
    ws.onopen = () => {
      if (token) ws.send(JSON.stringify({ type: 'auth', token }));
      ws.send(JSON.stringify({ query }));
    };
    ws.onmessage = (msg) => {
      const event = JSON.parse(msg.data as string) as AgentEvent;
      if (event.type === 'ready') return;
      if (event.type === 'error' && event.data.status === 401) handleUnauthorized(token);
      onEvent(event);
      if (event.type === 'done' || event.type === 'error') finish();
    };
    ws.onerror = () => {
      onEvent({
        type: 'error',
        data: { message: 'agent connection failed (is the backend running?)' },
      });
      finish();
    };
    ws.onclose = () => resolve();
  });
}
