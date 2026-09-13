"""Calendar-aware screening metrics; missing observations remain unknown."""
import calendar
import numpy as np
import pandas as pd

def daily_series(df, flow_col='flow_cfs'):
    d = df.copy()
    d['datetime'] = pd.to_datetime(d.datetime, utc=True).dt.tz_convert(None).dt.normalize()
    if d.datetime.duplicated().any():
        raise ValueError('Expected one daily mean per gauge/date; resolve duplicate series first.')
    s = pd.to_numeric(d.set_index('datetime')[flow_col], errors='coerce').sort_index()
    s = s.where(s >= 0)
    if s.empty: return s
    return s.reindex(pd.date_range(f'{s.index.min().year}-01-01',f'{s.index.max().year}-12-31'))

def compute_groundwater_trend(df, level_col='water_level_ft', date_col='date', window_days=365):
    """Mean over elapsed days; 30-day change only where an observation exists within 3 days of the target."""
    d = df.copy().sort_values(date_col).reset_index(drop=True)
    d[date_col] = pd.to_datetime(d[date_col],utc=True)
    if d[date_col].duplicated().any(): raise ValueError('Duplicate groundwater timestamps')
    s = d.set_index(date_col)[level_col]
    d['trend_ft'] = s.rolling(f'{window_days}D',min_periods=2).mean().to_numpy()
    target = pd.DatetimeIndex(d[date_col]-pd.Timedelta(days=30))
    prior = s.reindex(target,method='nearest',tolerance=pd.Timedelta(days=3))
    elapsed = []
    for t in target:
        pos = s.index.get_indexer([t],method='nearest',tolerance=pd.Timedelta(days=3))[0]
        elapsed.append(np.nan if pos < 0 else (t+pd.Timedelta(days=30)-s.index[pos]).total_seconds()/86400)
    d['delta_30d'] = (d[level_col].to_numpy()-prior.to_numpy())*30/np.array(elapsed)
    return d

def classify_groundwater_status(df, level_col='water_level_ft', delta_col='delta_30d', decline_threshold=.5, critical_pct=10.):
    """Educational deepest-tail screening; stable requires a valid change estimate."""
    if not 0 < critical_pct < 100: raise ValueError('critical_pct must be between 0 and 100')
    d=df.copy(); d['status']='Unknown'
    if d[level_col].notna().sum()<10: return d
    if delta_col in d:
        valid=d[level_col].notna() & d[delta_col].notna()
        d.loc[valid,'status']='Stable'
        d.loc[valid & (d[delta_col]>decline_threshold),'status']='Declining'
    d.loc[d[level_col]>=d[level_col].quantile(1-critical_pct/100),'status']='Critical'
    return d

def compute_baseflow(df, flow_col='flow_cfs', window_days=7):
    """Rolling minimum proxy, not a calibrated baseflow separation or groundwater attribution."""
    d=df.copy(); s=daily_series(d,flow_col)
    dates=pd.to_datetime(d.datetime,utc=True).dt.tz_convert(None).dt.normalize()
    d['baseflow_cfs']=s.rolling(window_days,min_periods=window_days).min().reindex(dates).to_numpy()
    d['quickflow_cfs']=(d[flow_col]-d.baseflow_cfs).clip(lower=0)
    d['baseflow_index']=d.baseflow_cfs/d[flow_col].replace(0,np.nan)
    return d

def classify_drought_stage(df, flow_col='flow_cfs', normal_cfs=50., watch_cfs=20., emergency_cfs=5.):
    if not 0 <= emergency_cfs < watch_cfs < normal_cfs: raise ValueError('Thresholds must increase')
    d=df.copy(); s=d[flow_col]
    d['drought_stage']=np.select([s.isna()|(s<0),s<=emergency_cfs,s<=watch_cfs,s<normal_cfs],
                                 ['Unknown','Emergency','Watch','Below normal'],default='Normal')
    d['action']='Educational screening only; no management action is prescribed.'
    return d

def compute_flow_reliability(df, flow_col='flow_cfs', threshold_cfs=1., min_coverage=.9):
    s=daily_series(df,flow_col); rows=[]
    for year,g in s.groupby(s.index.year):
        valid=g.notna().sum(); expected=366 if calendar.isleap(year) else 365
        observed=float((g.dropna()>threshold_cfs).mean()) if valid else np.nan
        rows.append(dict(year=year,days_flowing=int((g>threshold_cfs).sum()),days_total=int(valid),
                         expected_days=expected,coverage=valid/expected,observed_day_reliability=observed,
                         reliability=observed if valid/expected>=min_coverage else np.nan))
    return pd.DataFrame(rows)

def annual_flow(df, thresholds, min_coverage=.9, threshold_cfs=1.):
    s=daily_series(df); a=compute_flow_reliability(df,threshold_cfs=threshold_cfs,min_coverage=min_coverage).set_index('year')
    q=s.rolling(7,min_periods=7).mean()
    # Calendar-year statistic: windows must be entirely within the same year.
    q=q.where(q.index.year==(q.index-pd.Timedelta(days=6)).year)
    a['annual_7q_min']=q.groupby(q.index.year).min()
    a['emergency_days']=(s<=thresholds['emergency_cfs']).groupby(s.index.year).sum()
    a['emergency_fraction']=a.emergency_days/a.days_total.replace(0,np.nan)
    a.loc[a.coverage<min_coverage,['annual_7q_min','emergency_fraction']]=np.nan
    return a.reset_index()

def flag_water_quality_exceedances(df, thresholds=None):
    limits=thresholds or {'nitrate_mgl':10.,'arsenic_ugl':10.,'tds_mgl':500.,'ph':(6.5,8.5),'fluoride_mgl':4.}
    d=df.copy(); alerts=[]
    for p,limit in limits.items():
        if p not in d: continue
        if p=='ph':
            lo,hi=limit if isinstance(limit,(tuple,list)) else (limits.get('ph_min',6.5),limits.get('ph_max',8.5))
            flag=(d[p]<lo)|(d[p]>hi)
        elif limit is not None: flag=d[p]>limit
        else: continue
        d[p+'_alert']=flag.astype('boolean').mask(d[p].isna()); alerts.append(p+'_alert')
    d['any_alert']=d[alerts].any(axis=1).astype('boolean').mask(d[alerts].isna().all(axis=1)) if alerts else pd.Series(pd.NA,index=d.index,dtype='boolean')
    return d

def normalize_0_1(series,invert=False,baseline=None):
    """Baseline-relative min/max scale, clipped outside baseline; constant baseline is uninformative."""
    b=series if baseline is None else baseline
    lo,hi=b.min(),b.max()
    if pd.isna(lo) or hi==lo: return pd.Series(np.nan,index=series.index)
    result=((series-lo)/(hi-lo)).clip(0,1)
    return 1-result if invert else result

def compute_compound_stress_index(groundwater_stress=None,streamflow_stress=None,drought_stress=None,
                                  gw_weight=.4,flow_weight=.3,drought_weight=.3):
    """Fixed weights; suppress years missing any positively weighted component."""
    w=np.array([gw_weight,flow_weight,drought_weight],float)
    if not np.isfinite(w).all() or (w<0).any() or not np.isclose(w.sum(),1): raise ValueError('Nonnegative weights must sum to one')
    series=[groundwater_stress,streamflow_stress,drought_stress]
    idx=pd.Index([])
    for s in series:
        if s is not None: idx=idx.union(s.index)
    d=pd.DataFrame({i:s.reindex(idx) if s is not None else np.nan for i,s in enumerate(series)},index=idx)
    if ((d<0)|(d>1)).any().any(): raise ValueError('Components must be in [0,1]')
    active=np.flatnonzero(w>0)
    return d.mul(w).sum(axis=1).where(d[active].notna().all(axis=1)).rename('cwsi')
