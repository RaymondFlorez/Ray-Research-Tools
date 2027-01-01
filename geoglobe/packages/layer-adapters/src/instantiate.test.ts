import { describe, expect, it } from 'vitest';
import type { Layer } from '@geoglobe/scene-schema';
import { buildDeckLayers } from './instantiate';
import { buildLayerSpec } from './spec';

function layer(partial: Partial<Layer> & Pick<Layer, 'id' | 'type' | 'source'>): Layer {
  return { encoding: {}, visible: true, opacity: 1, ...partial } as Layer;
}

const flows = layer({
  id: 'flows',
  type: 'arc',
  source: { kind: 'json', url: '/flows.json' },
  encoding: { fill: [255, 0, 0, 255], line: [0, 0, 255, 255] },
});

describe('arc layers', () => {
  it('draw lifted great-circle paths from source/target [lng, lat]', () => {
    const spec = buildLayerSpec(flows);
    expect(spec.type).toBe('PathLayer');
    const record = { source: [139.7, 35.7], target: [-122.4, 37.8] }; // Tokyo -> SF
    const path = (spec.props.getPath as (d: unknown) => number[][])(record);
    expect(path[0]).toEqual([139.7, 35.7, 0]);
    expect(path.length).toBeGreaterThan(30); // ~75 deg in segments of at most 2 deg
    expect(Math.max(...path.map((p) => p[2]))).toBeGreaterThan(0); // lifted in the middle
    expect(spec.props.getColor).toEqual([255, 0, 0, 255]);
  });

  it('become live deck.gl layers', () => {
    const [deckLayer] = buildDeckLayers([flows]);
    expect(deckLayer.constructor.name).toBe('PathLayer');
  });
});

describe('buildDeckLayers', () => {
  it('skips and reports a layer that cannot be built, keeping the rest', () => {
    const broken = layer({
      id: 'broken',
      type: 'no-such-type' as Layer['type'],
      source: { kind: 'json', url: '/x.json' },
    });
    const errors: [string, string][] = [];
    const built = buildDeckLayers([broken, flows], {
      onLayerError: (id, message) => errors.push([id, message]),
    });
    expect(built.map((l) => l.id)).toEqual(['flows']);
    expect(errors).toEqual([['broken', expect.stringContaining('no-such-type')]]);
  });
});
