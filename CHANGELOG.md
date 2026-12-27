# Changelog

## 2026-12-27: repository cleanup

- Restored the deleted main level scene and its project startup reference from repository history.
- Removed disabled spherical water and underwater placeholders from the main scene and environment preview.
- Replaced SurfaceSystem's deleted UV-mask compatibility path with an explicit Surface ID gameplay map.
- Replaced three duplicated full-level preview scenes with one compact scene that instances the main level.
- Removed stale preview generators and one-off fix scripts; moved reusable migration tools into `environment/migrations/`.
- Removed generated reports, outdated AI profile notes and unused source assets.
- Retained resources that are still referenced by the legacy production vegetation system or the active Surface ID pipeline.

## Environment objects: Stage 1–10

The staged environment pipeline is documented in `doc/PROJECT_STATUS_RU.md`: placement database, spatial partition, merged regional meshes, typed collision profiles, near/far LOD, far clusters and screen-space cross-fade.
