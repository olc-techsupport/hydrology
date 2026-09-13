# Data sources and release provenance

Every released table, figure, or geospatial file should be traceable to a source notebook and configuration revision.

| Source | Use | Spatial interpretation |
|---|---|---|
| Census TIGER AIANNH | Reproducible Pine Ridge statistical boundary | Not a legal or OST-defined jurisdictional boundary |
| USGS Water Data APIs/NWIS | Streamflow and groundwater monitoring | Sites may be adjacent or hydrologically relevant; verify each location |
| Water Quality Portal | Public water-quality context | Coverage and reporting practices vary by organization and period |
| USGS NHD/WBD | Streams and watershed boundaries | Hydrologic units cross political and territorial boundaries |
| NOAA climate divisions | Historical PDSI | Division 7 is a regional proxy, not a Reservation-specific observation |
| MACAv2-METDATA | Downscaled climate projections | Scenario/model output, not a forecast or local monitoring record |
| Carter and Heakin (2007), USGS SIM 2993 | Historical Pine Ridge/Bennett well inventory | Historical inventory, not current monitoring coverage |

## Required artifact metadata

For every committed release artifact, record:

- generating notebook and git commit;
- source dataset and source URL;
- retrieval date or cached-source date;
- analysis period;
- territorial boundary and hydrologic context used;
- included site IDs and off-boundary rationale;
- units and transformations;
- known missingness and limitations; and
- review status.

Generated outputs are not automatically release artifacts. Notebook execution should write to `outputs/`; maintainers should review the diff and commit only products intended for distribution.

The repository-level artifact inventory is [`../outputs/provenance_manifest.csv`](../outputs/provenance_manifest.csv). Update the manifest in the same change that regenerates an artifact. Future retrieval dates should be recorded by the loader or notebook rather than inferred later.

## Interpretation boundary

The source registry describes provenance and known limitations. It must not assert why a monitoring gap exists, characterize a program's performance, identify a contaminant source, or make a health, regulatory, or management conclusion unless the claim is supported by cited evidence and has received the applicable review. Use neutral descriptions of coverage until then.


## Implemented provenance

The per-notebook `outputs/provenance_XX.json` manifests replace the previous manually maintained manifest. They record exact query-cache and static-source hashes, code/configuration hashes, output/dependency hashes, retrieval/run time and method metadata. Downstream notebooks validate dependencies. Model caches retain units, calendar and selected grid coordinates. WQP result exports retain source metadata and exclusion reasons. See `corrections_2026_09.md`.
