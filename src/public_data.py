"""Complete public-data queries with exact cache identities and offline replay."""
import io
import json
import numpy as np
import pandas as pd
import geopandas as gpd
from shapely.geometry import box
from src.constants import CACHE_DIR, NHD_FLOWLINE_URL, USGS_FIELD_MEASUREMENTS_URL, USGS_MONITORING_LOCATIONS_URL, USGS_NWIS_DV_URL
from src.reproducibility import cached_query, get

def context_bbox(boundary, buffer_km=20):
    if boundary.empty or boundary.crs is None: raise ValueError('A nonempty georeferenced boundary is required')
    buffered=boundary.to_crs(5070).buffer(buffer_km*1000)
    b=tuple(gpd.GeoSeries(buffered,crs=5070).to_crs(4326).total_bounds)
    if not boundary.to_crs(4326).geometry.map(box(*b).covers).all(): raise ValueError('Context does not contain boundary')
    return b

def _feature_id(f):
    p=f.get('properties',{})
    return f.get('id') or p.get('objectid') or p.get('OBJECTID') or p.get('permanent_identifier')

def arcgis(url,bbox,where='1=1',fields='*'):
    """Request ordered pages; reject errors and repeats, including empty truncated pages."""
    features=[]; offset=0; seen=set()
    while True:
        p=dict(where=where,outFields=fields,f='geojson',returnGeometry='true',outSR=4326,inSR=4326,
               geometry=','.join(map(str,bbox)),geometryType='esriGeometryEnvelope',spatialRel='esriSpatialRelIntersects',
               orderByFields='objectid ASC',resultOffset=offset,resultRecordCount=2000)
        d=get(url,params=p).json()
        if 'error' in d or 'features' not in d: raise RuntimeError(f'Invalid ArcGIS response: {str(d)[:300]}')
        page=d['features']; truncated=d.get('exceededTransferLimit',False) or d.get('properties',{}).get('exceededTransferLimit',False)
        if not page:
            if truncated: raise RuntimeError('Empty truncated page')
            break
        ids=[_feature_id(f) for f in page]
        if any(i is None for i in ids): raise RuntimeError('ArcGIS response lacks stable feature IDs')
        if any(i in seen for i in ids) or len(set(ids))!=len(ids): raise RuntimeError('Repeated ArcGIS page/feature')
        seen.update(ids); features.extend(page); offset+=len(page)
        if len(page)<2000 and not truncated: break
    return features

def _geo(features):
    return gpd.GeoDataFrame.from_features(features,crs=4326) if features else gpd.GeoDataFrame(geometry=[],crs=4326)

def load_nhd_flowlines(bbox,min_stream_order=1,force_refresh=False):
    from src.loaders import _bbox_tiles
    result=[]
    for tile in _bbox_tiles(bbox,max_span_degrees=.4):
        q={'url':NHD_FLOWLINE_URL,'bbox':list(tile),'min_stream_order':min_stream_order,'crs':4326}
        result.extend(cached_query('nhd_tile',q,lambda:arcgis(NHD_FLOWLINE_URL,tile,
            f'streamorde >= {min_stream_order}','objectid,permanent_identifier,reachcode,gnis_name,streamorde,lengthkm'),force_refresh))
    unique={_feature_id(f):f for f in result}
    return _geo(list(unique.values()))

def load_huc_boundary(bbox,huc_level=8,force_refresh=False):
    levels={2:1,4:2,6:3,8:4,10:5,12:6}
    if huc_level not in levels: raise ValueError('Unsupported HUC level')
    url=f'https://hydro.nationalmap.gov/arcgis/rest/services/wbd/MapServer/{levels[huc_level]}/query'
    return _geo(cached_query('wbd',{'url':url,'bbox':list(bbox),'crs':4326},lambda:arcgis(url,bbox),force_refresh))

def ogc(url,params):
    rows=[]; seen=set(); seen_pages=set()
    params={'f':'json','limit':1000,**params}
    while url:
        signature=(url,json.dumps(params,sort_keys=True))
        if signature in seen_pages: raise RuntimeError('Repeated OGC next-page link')
        seen_pages.add(signature)
        d=get(url,params=params).json()
        if 'features' not in d: raise RuntimeError('Invalid OGC response')
        for f in d['features']:
            key=f.get('id')
            if key is not None and key in seen: raise RuntimeError('Repeated OGC feature')
            if key is not None: seen.add(key)
            rows.append(f)
        url=next((l['href'] for l in d.get('links',[]) if l.get('rel')=='next'),None); params={}
    return rows

def load_usgs_groundwater_sites(bbox,force_refresh=False):
    params={'bbox':','.join(map(str,bbox)),'site_type_code':'GW'}
    features=cached_query('gw_sites',{'url':USGS_MONITORING_LOCATIONS_URL,**params},lambda:ogc(USGS_MONITORING_LOCATIONS_URL,params),force_refresh)
    d=_geo(features)
    if not d.empty:
        d['monitoring_location_id']=d['id']
        d['site_no']=d.monitoring_location_id.str.replace('USGS-','',regex=False)
        d['station_nm']=d.get('monitoring_location_name',d.site_no)
    return d

def load_usgs_groundwater_levels(site_no,start_date='2000-01-01',force_refresh=False,end_date='2024-12-31'):
    site_no=str(site_no).replace('USGS-','')
    params={'monitoring_location_id':f'USGS-{site_no}','parameter_code':'72019',
            'datetime':f'{start_date}T00:00:00Z/{end_date}T23:59:59Z'}
    features=cached_query('gw_levels',{'url':USGS_FIELD_MEASUREMENTS_URL,**params},lambda:ogc(USGS_FIELD_MEASUREMENTS_URL,params),force_refresh)
    d=pd.DataFrame([f['properties'] for f in features])
    if d.empty: return pd.DataFrame(columns=['site_no','date','water_level_ft'])
    d['date']=pd.to_datetime(d['time'],utc=True,errors='coerce'); d['water_level_ft']=pd.to_numeric(d.value,errors='coerce'); d['site_no']=site_no
    return d[d.date.between(pd.Timestamp(start_date,tz='UTC'),pd.Timestamp(end_date,tz='UTC')+pd.Timedelta(days=1)-pd.Timedelta(microseconds=1))].copy()

def _parse_nwis_rdb(text,value_col='00060_00003_va',value_name='flow_cfs'):
    """Parse repeated RDB headers and preserve per-row qualifier; fail on ambiguous series."""
    code=value_col.replace('_va','').replace('_cd',''); header=None; rows=[]
    for line in text.splitlines():
        if not line or line.startswith('#'): continue
        fields=line.split('\t')
        if fields[0]=='agency_cd': header=fields; continue
        if fields[0]!='USGS': continue
        if header is None or len(fields)!=len(header): raise ValueError('Malformed USGS RDB row')
        row=dict(zip(header,fields))
        matches=[c for c in header if code in c and not c.endswith('_cd') and row[c].strip()]
        if len(matches)>1: raise ValueError('Multiple daily series for a gauge/date; select a series explicitly')
        c=matches[0] if matches else None
        raw=row.get(c,'')
        rows.append({'site_no':row['site_no'],'datetime':row['datetime'],value_name:pd.to_numeric(raw,errors='coerce'),
                     'qualifier':row.get(f'{c}_cd',''),'raw_value':raw})
    return rows

def load_streamflow(site_ids,start_date='2000-01-01',end_date='2024-12-31',force_refresh=False):
    parts=[]
    for site in sorted(map(str,site_ids)):
        params={'format':'rdb','sites':site,'startDT':start_date,'endDT':end_date,'parameterCd':'00060','statCd':'00003'}
        raw=cached_query('daily_flow',{'url':USGS_NWIS_DV_URL,**params},lambda:get(USGS_NWIS_DV_URL,params=params).text,force_refresh)
        parts.extend(_parse_nwis_rdb(raw))
    d=pd.DataFrame(parts,columns=['site_no','datetime','flow_cfs','qualifier','raw_value'])
    d['datetime']=pd.to_datetime(d.datetime,errors='coerce')
    d=d[d.datetime.between(start_date,end_date)].copy()
    if d.duplicated(['site_no','datetime']).any(): raise ValueError('Duplicate daily records')
    return d

def load_water_quality(bbox,start_date='2000-01-01',characteristics=None,force_refresh=False,end_date='2024-12-31'):
    chars=sorted(characteristics or ['Nitrate','pH','Total dissolved solids','Turbidity','Arsenic','Fluoride'])
    url='https://www.waterqualitydata.us/data/Result/search/'
    params={'bBox':','.join(map(str,bbox)),'startDateLo':pd.Timestamp(start_date).strftime('%m-%d-%Y'),
            'startDateHi':pd.Timestamp(end_date).strftime('%m-%d-%Y'),'characteristicName':chars,'mimeType':'csv','dataProfile':'narrowResult'}
    raw=cached_query('wqp_results',{'url':url,**params},lambda:get(url,params=params,timeout=240).text,force_refresh)
    if not raw.strip(): return pd.DataFrame()
    d=pd.read_csv(io.StringIO(raw),dtype=str,low_memory=False)
    if not {'ActivityStartDate','CharacteristicName','ResultMeasureValue'} <= set(d): raise RuntimeError('Unexpected WQP schema')
    d['ActivityStartDate']=pd.to_datetime(d.ActivityStartDate,errors='coerce')
    return d[d.ActivityStartDate.between(start_date,end_date)&d.CharacteristicName.isin(chars)].copy()

def load_wqp_stations(bbox):
    url='https://www.waterqualitydata.us/data/Station/search/'
    params={'bBox':','.join(map(str,bbox)),'mimeType':'csv'}
    raw=cached_query('wqp_stations',{'url':url,**params},lambda:get(url,params=params,timeout=240).text)
    return pd.read_csv(io.StringIO(raw),dtype=str) if raw.strip() else pd.DataFrame()
