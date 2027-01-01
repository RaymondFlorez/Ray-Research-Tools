import type { Layer as DeckLayer } from '@deck.gl/core';
import {
  BitmapLayer,
  ColumnLayer,
  GeoJsonLayer,
  PathLayer,
  ScatterplotLayer,
} from '@deck.gl/layers';
import { HeatmapLayer } from '@deck.gl/aggregation-layers';
import { MVTLayer, TileLayer } from '@deck.gl/geo-layers';
import { DataFilterExtension } from '@deck.gl/extensions';
import type { Layer } from '@geoglobe/scene-schema';
import { buildLayerSpec, type BuildOptions, type DeckLayerSpec } from './spec';

/* eslint-disable @typescript-eslint/no-explicit-any -- deck.gl layer props are loosely typed here */

const CONSTRUCTORS = {
  GeoJsonLayer,
  ScatterplotLayer,
  ColumnLayer,
  HeatmapLayer,
  PathLayer,
  MVTLayer,
  TileLayer,
} as const;

/** Turn a pure `DeckLayerSpec` into a live deck.gl layer instance. */
export function specToDeckLayer(spec: DeckLayerSpec): DeckLayer {
  const props: Record<string, unknown> = { ...spec.props };

  // A filter spec (attribute/time) needs the DataFilterExtension wired in.
  if ('getFilterValue' in props) {
    props.extensions = [new DataFilterExtension({ filterSize: (props.filterSize as 1 | 2) ?? 1 })];
  }

  if (spec.raster) {
    return new TileLayer({
      ...props,
      renderSubLayers: (subProps: any) => {
        const { boundingBox } = subProps.tile;
        return new BitmapLayer(subProps, {
          data: undefined,
          image: subProps.data,
          bounds: [boundingBox[0][0], boundingBox[0][1], boundingBox[1][0], boundingBox[1][1]],
        });
      },
    });
  }

  const Ctor = CONSTRUCTORS[spec.type];
  return new Ctor(props as any);
}

/** True once a geo-query layer's data has been fetched and injected. */
function isRenderable(layer: Layer, opts: BuildOptions): boolean {
  if (layer.source.kind === 'geo-query') {
    return opts.resolvedData?.[layer.id] !== undefined;
  }
  return true;
}

/**
 * Build live deck.gl layers from canonical Scene State layers. Geo-query layers whose
 * data hasn't resolved yet are skipped (they render on the next pass once fetched), so a
 * pending backend never crashes the globe.
 */
export function buildDeckLayers(
  layers: readonly Layer[],
  opts: BuildOptions & { onLayerError?: (layerId: string, message: string) => void } = {},
): DeckLayer[] {
  const built: DeckLayer[] = [];
  for (const layer of layers) {
    if (!isRenderable(layer, opts)) continue;
    // One layer that can't be built (bad encoding, unsupported combination) must not
    // take the whole globe down: skip it and report why.
    try {
      built.push(specToDeckLayer(buildLayerSpec(layer, opts)));
    } catch (err) {
      opts.onLayerError?.(layer.id, err instanceof Error ? err.message : String(err));
    }
  }
  return built;
}
