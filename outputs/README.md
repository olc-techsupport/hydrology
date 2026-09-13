# Generated hydrology outputs

Current artifacts are listed and hashed in `provenance_01.json` through `provenance_07.json`. `notebook_execution.json` records fresh-kernel execution; `release_verification.json` records numerical and spatial checks. These establish technical reproducibility, not scientific or governance approval.

Start with `01_interactive_hydrology_map.html`. Red is the Census Pine Ridge boundary; stream layers distinguish context from reservation-clipped reaches. Well inventory is optional and does not establish active monitoring. Browser basemaps and JavaScript require network access; static figures and GIS exports remain independently usable.

Each notebook publishes numbered figures plus tables and metadata. WQ flags are result-level screening with explicit exclusions. Climate CSVs contain annual summaries of monthly data, not daily extreme counts. Missing compound scores remain Unknown.

Superseded artifacts are retained under `superseded_pre_2026_09/` only for traceability and must not be mixed into current analysis. Raw caches remain separate from releases.
