"""Versioned query caches and verifiable output dependencies."""
from pathlib import Path
from datetime import datetime, timezone
import hashlib
import json
import os
import requests
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type
from src.constants import CACHE_DIR, REPO_ROOT, OUTPUTS_DIR

def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()

def code_hash():
    return hashlib.sha256(''.join(digest(p) for p in sorted((REPO_ROOT/'src').glob('*.py'))).encode()).hexdigest()

def atomic_text(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(text, encoding='utf-8', newline='\n')
    tmp.replace(path)

@retry(stop=stop_after_attempt(3), wait=wait_exponential(min=2,max=10),
       retry=retry_if_exception_type((requests.ConnectionError, requests.Timeout)), reraise=True)
def get(url, **kwargs):
    if os.environ.get('HYDROLOGY_OFFLINE') == '1':
        raise RuntimeError(f'Offline cache miss: {url}. Run online to populate the validated query cache.')
    response = requests.get(url, timeout=kwargs.pop('timeout',120), **kwargs)
    if response.status_code in (429,500,502,503,504):
        raise requests.ConnectionError(f'Transient service failure {response.status_code}: {url}')
    response.raise_for_status()
    return response

def cached_query(kind, query, fetch, force=False):
    identity = {'schema':3, 'kind':kind, **query}
    key = hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()[:24]
    path = CACHE_DIR/f'{kind}_{key}.json'
    if path.exists() and not force:
        doc = json.loads(path.read_text(encoding='utf-8'))
        if doc['query'] != identity or not doc['complete']:
            raise RuntimeError(f'Invalid cache: {path}')
        return doc['data']
    data = fetch()
    atomic_text(path,json.dumps({'query':identity,'retrieved_at':datetime.now(timezone.utc).isoformat(),
                                'complete':True,'data':data},allow_nan=False))
    return data

def publish(step, paths, dependencies=(), metadata=None):
    record = {'step':step,'generated_at':datetime.now(timezone.utc).isoformat(),
              'config_sha256':digest(REPO_ROOT/'config/config.yaml'),'code_sha256':code_hash(),
              'outputs':{str(Path(p).relative_to(REPO_ROOT)):digest(p) for p in paths},
              'dependencies':{str(Path(p).relative_to(REPO_ROOT)):digest(p) for p in dependencies},
              'metadata':metadata or {}}
    record['query_caches'] = {p.name:digest(p) for p in sorted(CACHE_DIR.glob('*.json'))}
    record['static_source_caches'] = {p.name:digest(p) for p in [CACHE_DIR/'tl_2023_us_aiannh.geojson',
        CACHE_DIR/'noaa_pdsi_climdiv.txt', CACHE_DIR/'carter_2007_pine_ridge_inventory.xls'] if p.exists()}
    atomic_text(OUTPUTS_DIR/f'provenance_{step}.json',json.dumps(record,indent=2))
    return record

def require(step, filename):
    manifest = OUTPUTS_DIR/f'provenance_{step}.json'
    if not manifest.exists():
        raise RuntimeError(f'Run notebook {step} first: missing provenance.')
    d = json.loads(manifest.read_text())
    if d['config_sha256'] != digest(REPO_ROOT/'config/config.yaml') or d['code_sha256'] != code_hash():
        raise RuntimeError(f'Notebook {step} outputs are stale; rerun the series in order.')
    for name, sha in {**d['outputs'],**d['dependencies']}.items():
        p = REPO_ROOT/name
        if not p.exists() or digest(p) != sha:
            raise RuntimeError(f'Stale/missing dependency: {name}; rerun notebook {step}.')
    return OUTPUTS_DIR/filename
