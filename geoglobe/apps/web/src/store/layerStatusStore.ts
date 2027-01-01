import { create } from 'zustand';
import type { LoadStatus } from '../data/useResolvedData';

/**
 * Per-layer status, published by the globe and read by the Layer panel: data load
 * status for geo-query layers, and why a layer couldn't be drawn at all.
 */
interface LayerStatusStore {
  status: Record<string, LoadStatus>;
  setStatus: (status: Record<string, LoadStatus>) => void;
  renderErrors: Record<string, string>;
  setRenderErrors: (errors: Record<string, string>) => void;
}

export const useLayerStatusStore = create<LayerStatusStore>((set, get) => ({
  status: {},
  setStatus: (status) => set({ status }),
  renderErrors: {},
  setRenderErrors: (renderErrors) => {
    // Published after every layer build; skip no-op updates so it doesn't re-render.
    const current = get().renderErrors;
    const same =
      Object.keys(current).length === Object.keys(renderErrors).length &&
      Object.entries(renderErrors).every(([id, msg]) => current[id] === msg);
    if (!same) set({ renderErrors });
  },
}));
