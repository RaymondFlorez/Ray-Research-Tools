# Next tasks

Highest leverage first. Each has acceptance criteria; evidence for the problems is in
KNOWN_ISSUES and EXPERIMENT_LOG.

1. **Verify HeatmapLayer on the globe.** Render a dense heatmap on GlobeView and compare
   its pixels with the same data on a MapView. Done when it either renders correctly
   (documented) or heatmap requests map to a globe-safe aggregation (e.g. hexagon or
   column density), with a visual test.
2. **Normalise antimeridian-crossing GeoJSON lines and polygons.** Split at ±180° (or
   unwrap for the globe) on load. Done when a test line from 179° to −179° draws as a
   short segment and a polygon spanning the antimeridian fills correctly.
3. **Equal-area point decimation.** Weight grid cells by `cos(lat)` (or use an
   equal-area grid such as H3) so thinning is uniform over the Earth's surface. Done
   when the kept-point density ratio between 0° and 70° latitude is within 10 % on a
   uniform-on-the-sphere sample.
4. **Tighter viewport query box.** Bound the screen rectangle, not a circle around its
   corner, and snap adaptively (e.g. power-of-two grid by cap radius). Done when
   efficiency (visible ÷ box area) is at least 0.5 at zooms 5–8 with the
   differential containment test still passing.
5. **Re-test deck.gl ArcLayer** on a real GPU and the next deck.gl release; switch back
   only if it draws and adds value (colour gradients).
