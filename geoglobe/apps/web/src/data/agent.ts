import type { PatchOp, SceneState } from '@geoglobe/scene-schema';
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
    | 'progress'
    | 'tool_use'
    | 'patch'
    | 'tool_result'
    | 'notice'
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

interface PendingQuery {
  onEvent: (e: AgentEvent) => void;
  resolve: () => void;
}

/**
 * One socket is one agent conversation: the server remembers earlier questions for as
 * long as it stays open. It opens on the first question, is reused for follow-ups, and
 * is replaced when the signed-in token changes or `resetAgentConversation()` is called.
 */
let socket: WebSocket | null = null;
let socketToken: string | null = null;
let pending: PendingQuery | null = null;

function settle(event?: AgentEvent): void {
  const current = pending;
  if (!current) return;
  pending = null;
  if (event) current.onEvent(event);
  current.resolve();
}

function openSocket(token: string | null): Promise<WebSocket> {
  return new Promise((resolve) => {
    let ws: WebSocket;
    try {
      ws = new WebSocket(agentSocketUrl());
    } catch {
      settle({ type: 'error', data: { message: 'could not open agent connection' } });
      return;
    }
    socket = ws;
    socketToken = token;
    let opened = false;

    // Browsers can't set headers on a WebSocket handshake. The token goes in the first
    // message rather than the URL, so it never lands in proxy or server access logs.
    ws.onopen = () => {
      opened = true;
      if (token) ws.send(JSON.stringify({ type: 'auth', token }));
      resolve(ws);
    };
    ws.onmessage = (msg) => {
      if (socket !== ws) return; // a replaced socket's late messages
      const event = JSON.parse(msg.data as string) as AgentEvent;
      if (event.type === 'ready') return;
      if (event.type === 'error' && event.data.status === 401) handleUnauthorized(token);
      if (event.type === 'done' || event.type === 'error') settle(event);
      else pending?.onEvent(event);
    };
    ws.onerror = () => {
      if (!opened && socket === ws) {
        settle({
          type: 'error',
          data: { message: 'agent connection failed (is the backend running?)' },
        });
      }
    };
    ws.onclose = () => {
      if (socket !== ws) return; // replaced or reset on purpose
      socket = null;
      settle(
        opened
          ? { type: 'error', data: { message: 'agent connection closed' } }
          : {
              type: 'error',
              data: { message: 'agent connection failed (is the backend running?)' },
            },
      );
    };
  });
}

/**
 * Ask the agent one question in the current conversation, with the scene as the user
 * sees it, streaming events to `onEvent` until the agent finishes (`done`), errors, or
 * the socket closes. Resolves when complete.
 */
export function runAgentQuery(
  query: string,
  scene: SceneState | null,
  onEvent: (e: AgentEvent) => void,
): Promise<void> {
  return new Promise((resolve) => {
    pending = { onEvent, resolve };
    const token = getAuthToken();
    const reuse = socket !== null && socket.readyState === WebSocket.OPEN && socketToken === token;
    if (!reuse) socket?.close();
    const ready = reuse ? Promise.resolve(socket as WebSocket) : openSocket(token);
    void ready.then((ws) => ws.send(JSON.stringify({ query, scene })));
  });
}

/** Start a new conversation: the next question opens a fresh socket. */
export function resetAgentConversation(): void {
  const ws = socket;
  socket = null;
  ws?.close();
}
