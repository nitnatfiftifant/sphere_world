# Stage 10 changelog

- Far mesh bake selects the next-to-deepest available near-region LOD instead of the deepest, preserving more tree silhouette.
- Expected far geometry changes from 55,608 to approximately 129,532 triangles based on the current near-region LOD report.
- Replaced one-frame near/far visibility swaps with a continuous screen-space dither cross-fade.
- Added complementary dither masks to avoid drawing both versions into the same pixels during transition.
- Reused the existing shared ShaderMaterial through per-instance scalar uniforms.
- Kept F7 debug modes and all baked source data / collision data unchanged.
