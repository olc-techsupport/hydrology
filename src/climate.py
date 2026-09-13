"""MACA monthly summaries with source metadata and a historical baseline."""
import os
import numpy as np
import pandas as pd
from src.reproducibility import cached_query

def fetch_maca(lat,lon,variable,scenario,model='BNU-ESM',member='r1i1p1'):
    period='1950_2005' if scenario=='historical' else '2006_2099'
    url=f'http://thredds.northwestknowledge.net:8080/thredds/dodsC/agg_macav2metdata_{variable}_{model}_{member}_{scenario}_{period}_CONUS_monthly.nc'
    def fetch():
        if os.environ.get('HYDROLOGY_OFFLINE')=='1': raise RuntimeError('Offline MACA cache miss')
        import xarray as xr
        with xr.open_dataset(url,engine='netcdf4',decode_times=True) as ds:
            wanted={'tasmax':['air_temperature','tasmax'],'pr':['precipitation','pr']}[variable]
            names=[n for n in wanted if n in ds.data_vars]
            if len(names)!=1: raise ValueError(f'Expected one {variable} variable; found {list(ds.data_vars)}')
            x=lon%360 if ds.lon.max()>180 else lon
            point=ds[names[0]].sel(lat=lat,lon=x,method='nearest').load()
            units=str(point.attrs.get('units','')); calendar=str(point.time.encoding.get('calendar','standard'))
            if variable=='tasmax' and units.lower() not in ['k','kelvin']: raise ValueError(f'Unexpected temperature units {units}')
            if variable=='pr' and units.lower() not in ['mm','mm/month','mm month-1']: raise ValueError(f'Expected monthly precipitation total; units={units}')
            times=point.time.values
            records=[]
            for t,v in zip(times,point.values):
                year,month=(t.year,t.month) if hasattr(t,'year') else (pd.Timestamp(t).year,pd.Timestamp(t).month)
                days=30 if calendar=='360_day' else (28 if month==2 and calendar in ['noleap','365_day'] else pd.Period(f'{year}-{month:02d}').days_in_month)
                records.append({'year':int(year),'month':int(month),'value':float(v) if np.isfinite(v) else None,'days_in_month':int(days)})
            return {'records':records,'units':units,'calendar':calendar,'selected_lat':float(point.lat),
                    'selected_lon':float(point.lon),'variable_name':names[0],'resolution':'monthly','model':model,'member':member,'url':url}
    doc=cached_query('maca_monthly',{'url':url,'lat':lat,'lon':lon,'variable':variable,'scenario':scenario,'model':model,'member':member,'resolution':'monthly'},fetch)
    return pd.DataFrame(doc['records']),{k:v for k,v in doc.items() if k!='records'}

def annual_monthly(t,p):
    d=t.rename(columns={'value':'tasmax'}).merge(p[['year','month','value']].rename(columns={'value':'precip_mm'}),on=['year','month'],validate='one_to_one',how='outer')
    rows=[]
    for year,g in d.groupby('year'):
        complete=len(g)==12 and g.month.nunique()==12 and g[['tasmax','precip_mm','days_in_month']].notna().all().all()
        rows.append({'year':year,'valid_months':int(g[['tasmax','precip_mm']].notna().all(axis=1).sum()),
                     'mean_tmax_f':float(np.average(g.tasmax,weights=g.days_in_month)-273.15)*1.8+32 if complete else np.nan,
                     'annual_precip_mm':g.precip_mm.sum() if complete else np.nan})
    return pd.DataFrame(rows)
