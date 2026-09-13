from __future__ import annotations

"""Validated access to the OLC Pine Ridge project configuration."""

from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = REPO_ROOT/"config"/"config.yaml"


def load_config(path: str | Path = CONFIG_PATH) -> dict[str, Any]:
    """Load and minimally validate the single project configuration."""
    config_path = Path(path)
    with config_path.open(encoding="utf-8") as stream:
        config = yaml.safe_load(stream)

    required = {
        "project", "study_area", "analysis", "usgs_streamflow_sites",
        "usgs_groundwater_sites", "usgs_wq_sites", "thresholds",
        "stress_index_weights", "paths", "governance", "quality", "climate", "groundwater_selection",
    }
    missing = sorted(required - set(config or {}))
    if missing:
        raise ValueError(f"Missing config sections: {', '.join(missing)}")

    import math
    buffer_km = float(config['study_area']['context_buffer_km'])
    if not math.isfinite(buffer_km) or not 0 <= buffer_km <= 200:
        raise ValueError('Context buffer must be 0–200 km')
    analysis = config['analysis']
    if not analysis['start_year'] <= analysis['base_period_start'] < analysis['base_period_end'] <= analysis['end_year']:
        raise ValueError('Baseline must lie within the analysis interval')
    if not 0 < config['quality']['minimum_daily_coverage'] <= 1:
        raise ValueError('Daily coverage must be in (0,1]')

    weights = config["stress_index_weights"]
    if any(not math.isfinite(float(v)) or float(v)<0 for v in weights.values()) or abs(sum(float(value) for value in weights.values()) - 1.0) > 1e-9:
        raise ValueError("stress_index_weights must sum to 1.0")

    ids = [str(site["id"]) for site in config["usgs_streamflow_sites"]]
    if len(ids) != len(set(ids)):
        raise ValueError("usgs_streamflow_sites contains duplicate IDs")
    if any(not site.get("context") for site in config["usgs_streamflow_sites"]):
        raise ValueError("Every streamflow site needs an inclusion context")
    if any(not site.isdigit() or len(site)!=8 for site in ids):
        raise ValueError('Streamgage IDs must be eight-digit strings, including leading zeros')
    if config['groundwater_selection']['mode'] not in ('configured','discovery'):
        raise ValueError('Groundwater selection must be configured or discovery')
    if not config['climate']['models']:
        raise ValueError('At least one climate model is required')
    return config


def streamflow_site_ids(config: dict[str, Any] | None = None) -> list[str]:
    """Return configured USGS streamgage IDs."""
    cfg = config or load_config()
    return [str(site["id"]) for site in cfg["usgs_streamflow_sites"]]


def streamflow_site_names(config: dict[str, Any] | None = None) -> dict[str, str]:
    """Map configured USGS streamgage IDs to display names."""
    cfg = config or load_config()
    return {str(site["id"]): site["name"] for site in cfg["usgs_streamflow_sites"]}
