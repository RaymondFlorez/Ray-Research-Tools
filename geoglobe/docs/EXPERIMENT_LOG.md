# Experiment log

Hypotheses tested, how, and what the evidence showed, including dead ends, so they are
not repeated without new evidence. Newest first.

## 2027-01-01: viewport query box, antimeridian, arcs

**Viewport bbox missed visible data.** Measured `coarseViewportBbox` against deck.gl's
`GlobeViewport.unproject` on a 60×40 pixel grid:

| View                              | Old box             | Visible samples outside it |
| --------------------------------- | ------------------- | -------------------------- |
| 0°, 0°, z3, 1920×1080             | [-50, -50, 50, 50]  | 1746 / 2501 (70 %)         |
| 0°, 0°, z4, 1920×1080             | [-30, -30, 30, 30]  | 1092 / 2501                |
| 178°, −17°, z4, 1280×800 (Fiji)   | [150, -40, 180, 10] | 1394 / 2501                |
| 20°, 75°, z3.5, 1280×800 (Arctic) | [-20, 40, 60, 90]   | 188 / 2501                 |

Root causes: the span ignored the screen size and the sphere's geometry, was clamped at
±180° instead of crossing the antimeridian, and didn't widen with latitude. The
replacement (visible spherical cap, COORDINATE_SYSTEMS) misses 0 of those samples. Its
first version had a bug caught by the property test: when the corner ray missed the
globe it returned `90° − a` instead of the horizon `acos(r/D)`, underestimating wide
low-zoom views.

**Hypothesis eliminated: camera longitude leaves [-180, 180].** deck.gl's
GlobeController wraps longitude itself (`globe-controller.js`), and auto-rotation wraps
too. No fix needed.

**Arc layer crashed the globe.** A schema-valid `type: 'arc'` layer threw while
building deck layers and unmounted the canvas (canvas count 0). Fix: per-layer
isolation in `buildDeckLayers` (errors reported in the Layer panel) and an arc
implementation.

**ArcLayer renders nothing on GlobeView (unresolved, worked around).** Bare deck.gl
page, green arc, pixel counts validated by a green scatterplot control (440 px):

| Variant                                       | Arc pixels    |
| --------------------------------------------- | ------------- |
| MapView, straight / greatCircle               | 1703 / 1371   |
| GlobeView, greatCircle, with or without ocean | 0             |
| GlobeView, depth test off                     | 0             |
| GlobeView, farZMultiplier 2 / 10              | 0 / 0         |
| GlobeView, height 0 / 0.05 / 0.1 / 0.5        | 0 / 3 / 6 / 2 |
| GlobeView, Atlantic arc (no antimeridian)     | 0             |

Only stubs at the endpoints render. Occlusion, the far plane, `greatCircle` and the
antimeridian are ruled out; the cause (deck.gl globe branch or the headless software
GPU) is not established. Workaround: slerp great-circle paths drawn with PathLayer,
which drew 3351 px. That first run also showed a loop around the globe at the
antimeridian jump; continuous longitudes removed it (1459 px, one clean arc).

**Distances against the ellipsoid.** `haversine_km` versus PostGIS
`ST_Distance(geography)` on 203 pairs: within 0.6 %.
