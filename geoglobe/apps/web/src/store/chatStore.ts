import { create } from 'zustand';
import { resetAgentConversation, runAgentQuery } from '../data/agent';
import { resolveAgentOps } from '../data/agentPatch';
import { useSceneStore } from './sceneStore';

export interface ChatMessage {
  role: 'user' | 'assistant' | 'system';
  text: string;
}

export interface ChatStore {
  messages: ChatMessage[];
  busy: boolean;
  send: (query: string) => Promise<void>;
  /** Clear the transcript and start a new agent conversation. */
  reset: () => void;
}

/**
 * Chat with the map agent. The agent remembers the conversation (until `reset`) and gets
 * the current scene with every question, so follow-ups like "make that layer red" work. Streams the agent's text into the transcript and applies its
 * scene patches to the Scene State store through the same validated `applyPatch` path
 * the UI uses — so an NL query and a manual panel edit are indistinguishable downstream.
 */
export const useChatStore = create<ChatStore>((set, get) => ({
  messages: [],
  busy: false,

  send: async (query: string) => {
    if (get().busy || !query.trim()) return;
    set((s) => ({ messages: [...s.messages, { role: 'user', text: query }], busy: true }));

    // A single assistant message we append streamed text to.
    let assistant: ChatMessage = { role: 'assistant', text: '' };
    set((s) => ({ messages: [...s.messages, assistant] }));
    const updateAssistant = (text: string) => {
      assistant = { ...assistant, text };
      set((s) => {
        const next = s.messages.slice();
        next[next.length - 1] = assistant;
        return { messages: next };
      });
    };

    // Text that follows a "· tool" line starts on its own line instead of running into it.
    let afterToolLine = false;
    // Streamed text for the current turn is shown live on top of `settled`; the turn's
    // complete `text` event then replaces it, so the transcript ends up exact.
    let settled = '';
    let streaming = '';
    const prefix = () => settled + (afterToolLine ? '\n' : '');
    const scene = useSceneStore.getState().scene;
    await runAgentQuery(query, scene, (event) => {
      if (event.type === 'text_delta' && event.data.text) {
        if (!streaming) settled = assistant.text;
        streaming += event.data.text;
        updateAssistant(prefix() + streaming);
      } else if (event.type === 'text' && event.data.text) {
        if (!streaming) settled = assistant.text;
        updateAssistant(prefix() + event.data.text);
        streaming = '';
        afterToolLine = false;
      } else if (event.type === 'progress' && event.data.text) {
        // The agent's short note on what it found and what it does next.
        updateAssistant(`${assistant.text}\n${event.data.text}`.trimStart());
        afterToolLine = true;
      } else if (event.type === 'tool_use' && event.data.name) {
        updateAssistant(`${assistant.text}\n· ${event.data.name}`.trimStart());
        afterToolLine = true;
      } else if (event.type === 'patch' && event.data.ops) {
        try {
          const scene = useSceneStore.getState().scene;
          useSceneStore.getState().applyPatch(resolveAgentOps(scene, event.data.ops));
        } catch (err) {
          console.error('agent patch rejected', err);
        }
      } else if (event.type === 'usage' && event.data.cost_usd != null) {
        const { input_tokens, output_tokens, cost_usd } = event.data;
        set((s) => ({
          messages: [
            ...s.messages,
            {
              role: 'system',
              text: `${input_tokens} in / ${output_tokens} out tokens · $${cost_usd?.toFixed(4)}`,
            },
          ],
        }));
      } else if (event.type === 'notice' && event.data.message) {
        set((s) => ({ messages: [...s.messages, { role: 'system', text: event.data.message! }] }));
      } else if (event.type === 'error' && event.data.message) {
        set((s) => ({ messages: [...s.messages, { role: 'system', text: event.data.message! }] }));
      }
    });

    set({ busy: false });
  },

  reset: () => {
    if (get().busy) return;
    resetAgentConversation();
    set({ messages: [] });
  },
}));
