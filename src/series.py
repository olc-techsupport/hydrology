"""Reproducible teaching workflows shared by the seven notebooks."""
from pathlib import Path
import json
import numpy as np
import pandas as pd
import geopandas as gpd
import matplotlib.pyplot as plt
from src.config import load_config, streamflow_site_ids, streamflow_site_names
from src.constants import OUTPUTS_DIR, FIGURES_DIR, CACHE_DIR, REPO_ROOT
from src.loaders import load_tribal_boundaries,load_carter_2007_inventory,load_pdsi
from src.public_data import (context_bbox,load_nhd_flowlines,load_huc_boundary,load_usgs_groundwater_sites,
    load_usgs_groundwater_levels,load_streamflow,load_water_quality,load_wqp_stations,ogc)
from src.reproducibility import cached_query,publish,require,atomic_text
from src.metrics import annual_flow,compute_baseflow,classify_drought_stage,normalize_0_1,compute_compound_stress_index
from src.indicators import theilsen_trend,classify_stress_level

def configuration():
    c=load_config(); b=load_tribal_boundaries([c['study_area']['census_boundary_name']])
    return c,b,context_bbox(b,c['study_area']['context_buffer_km'])

def save_table(d,name):
    p=OUTPUTS_DIR/name; atomic_text(p,d.to_csv(index=False)); return p

def save_figure(fig,name):
    p=FIGURES_DIR/name; fig.tight_layout(); fig.savefig(p,dpi=150,bbox_inches='tight'); plt.show(); plt.close(fig); return p

def geo_export(d,name):
    p=OUTPUTS_DIR/name
    atomic_text(p,d.to_crs(4326).to_json(drop_id=True,default=str)); return p

def spatial_context(sites,boundary):
    sites=sites.to_crs(4326).copy(); geom=boundary.geometry.union_all()
    sites['inside_reservation']=sites.geometry.map(geom.covers)
    polygon=boundary.to_crs(5070).geometry.union_all()
    sites['distance_to_reservation_km']=sites.to_crs(5070).distance(polygon)/1000
    sites['spatial_context']=np.where(sites.inside_reservation,'Inside Census boundary','Outside: hydrologic context')
    return sites

def watershed_context():
    import folium
    c,b,bbox=configuration(); streams=load_nhd_flowlines(bbox); huc=load_huc_boundary(bbox)
    sites=spatial_context(load_usgs_groundwater_sites(bbox),b)
    if streams.empty: raise RuntimeError('Successful stream query returned no features; investigate before publication')
    clipped=gpd.clip(streams,b,keep_geom_type=True)
    area=b.to_crs(5070).area.sum()/1e6
    summary=pd.DataFrame([dict(area_km2=area,context_buffer_km=c['study_area']['context_buffer_km'],
        inventory_sites_inside=int(sites.inside_reservation.sum()),contextual_inventory_sites=int((~sites.inside_reservation).sum()),
        inventory_density_per_1000km2=sites.inside_reservation.sum()/area*1000,
        note='Site inventory presence is not evidence of current monitoring; see notebook 02.')])
    hp=huc.to_crs(5070); bp=b.to_crs(5070)
    huc['overlap_km2']=hp.intersection(bp.geometry.union_all()).area/1e6
    huc=huc[huc.overlap_km2>0].copy()
    paths=[geo_export(b,'pine_ridge_census_boundary.geojson'),geo_export(streams,'pine_ridge_context_streams.geojson'),
           geo_export(clipped,'pine_ridge_reservation_streams.geojson'),geo_export(huc,'pine_ridge_huc8.geojson'),
           geo_export(sites,'pine_ridge_gw_inventory.geojson'),save_table(summary,'pine_ridge_monitoring_coverage.csv')]
    m=folium.Map(tiles='CartoDB positron',control_scale=True,prefer_canvas=True)
    # Display-only simplification: original full-resolution GIS exports remain intact.
    for name,network,color,show in [('Context streams',streams,'#7299ae',False),('Reservation streams',clipped,'#246a99',True)]:
        display=network[['gnis_name','streamorde','geometry']].copy().to_crs(5070)
        display.geometry=display.geometry.simplify(30,preserve_topology=True)
        folium.GeoJson(display.to_crs(4326).to_json(),name=name,show=show,
            style_function=lambda f,color=color:dict(color=color,weight=1),
            tooltip=folium.GeoJsonTooltip(fields=['gnis_name','streamorde'],aliases=['Stream','Order'])).add_to(m)
    folium.GeoJson(huc[['name','overlap_km2','geometry']].to_json(),name='HUC-8 watersheds',show=False,
        style_function=lambda f:dict(color='#88713c',fillOpacity=.02,weight=2),
        tooltip=folium.GeoJsonTooltip(fields=['name','overlap_km2'])).add_to(m)
    from folium.plugins import MarkerCluster
    cluster=MarkerCluster(name='USGS well inventory (not active monitoring)',show=False).add_to(m)
    import html
    for _,r in sites.iterrows():
        folium.Marker([r.geometry.y,r.geometry.x],tooltip=html.escape(str(r.station_nm)),
                      popup=html.escape(f'{r.site_no}: {r.spatial_context}')).add_to(cluster)
    folium.GeoJson(b[['NAME','geometry']].to_json(),name='Pine Ridge Census boundary',
        style_function=lambda f:dict(color='#a32c2e',weight=3,fillOpacity=0)).add_to(m)
    west,south,east,north=b.total_bounds; m.fit_bounds([[south,west],[north,east]])
    folium.LayerControl(collapsed=False).add_to(m)
    m.get_root().html.add_child(folium.Element('<div style="position:fixed;bottom:20px;left:15px;z-index:9999;background:white;padding:10px;max-width:330px">Pine Ridge hydrologic context<br>Red: Census boundary. Blue: NHD streams.<br>Full-resolution GIS exports accompany this map.<br>Public inventory locations do not establish active monitoring.</div>'))
    map_path=OUTPUTS_DIR/'01_interactive_hydrology_map.html'; atomic_text(map_path,m.get_root().render()); paths.append(map_path)
    fig,ax=plt.subplots(figsize=(10,7)); clipped.to_crs(5070).plot(ax=ax,color='#246a99',linewidth=.3)
    b.to_crs(5070).boundary.plot(ax=ax,color='#a32c2e',linewidth=1.5)
    ax.set_title('Pine Ridge: complete query coverage, streams clipped to Census boundary'); ax.set_axis_off()
    paths.append(save_figure(fig,'01_reservation_streams.png'))
    publish('01',paths,metadata={'bbox':list(bbox),'source_boundary':'Census TIGER 2023 AIANNH','stream_count':len(streams),
        'clipped_count':len(clipped),'display_simplification_m':30,'supersedes':'nhd_streams_primary.geojson'})
    return summary,m

def groundwater():
    c,b,bbox=configuration(); boundary_path=require('01','pine_ridge_census_boundary.geojson')
    sites=spatial_context(load_usgs_groundwater_sites(bbox),b); sel=c['groundwater_selection']; q=c['quality']; a=c['analysis']
    url='https://api.waterdata.usgs.gov/ogcapi/v0/collections/field-measurements-metadata/items'
    params={'bbox':','.join(map(str,bbox)),'parameter_code':'72019'}
    features=cached_query('gw_metadata',{'url':url,**params},lambda:ogc(url,params))
    meta=pd.DataFrame([f['properties'] for f in features])
    if meta.empty: raise RuntimeError('No measurement metadata in selected context; no candidate panel can be assessed')
    meta['end']=pd.to_datetime(meta['end'],utc=True,errors='coerce'); meta['begin']=pd.to_datetime(meta['begin'],utc=True,errors='coerce')
    candidates=sites.merge(meta[['monitoring_location_id','begin','end']].sort_values('end').drop_duplicates('monitoring_location_id',keep='last'),on='monitoring_location_id',validate='one_to_one')
    candidates=candidates[(candidates['end']>=pd.Timestamp(sel['recent_since'],tz='UTC')) &
        (candidates['begin']<pd.Timestamp(f"{a['end_year']+1}-01-01",tz='UTC')) &
        (candidates.distance_to_reservation_km<=sel['maximum_distance_km'])].copy()
    if sel['mode']=='configured': candidates=candidates[candidates.site_no.isin(c['usgs_groundwater_sites'])]
    elif sel['mode']!='discovery': raise ValueError('Groundwater selection must be configured or discovery')
    candidates=candidates.sort_values(['inside_reservation','begin','site_no'],ascending=[False,True,True]).head(sel['maximum_wells']).copy()
    parts=[]
    for _,r in candidates.iterrows():
        d=load_usgs_groundwater_levels(r.site_no,f"{a['start_year']}-01-01",end_date=f"{a['end_year']}-12-31")
        d['site_name']=r.station_nm; d['spatial_context']=r.spatial_context; parts.append(d)
    levels=pd.concat(parts,ignore_index=True) if parts else pd.DataFrame(columns=['site_no','date','water_level_ft','site_name','spatial_context'])
    levels['date']=pd.to_datetime(levels.date,utc=True); levels['year']=levels.date.dt.year
    annual=levels.groupby(['site_no','year']).water_level_ft.agg(['median','count']).reset_index().rename(columns={'median':'depth_ft','count':'n_observations'})
    annual.loc[annual.n_observations<q['minimum_groundwater_observations_per_year'],'depth_ft']=np.nan
    records=[]
    for site,g in annual.groupby('site_no'):
        tr=theilsen_trend(g.depth_ft.to_numpy(),g.year.to_numpy()); tr.update(site_no=site,n_years=int(g.depth_ft.notna().sum()))
        records.append(tr)
    trends=pd.DataFrame(records,columns=['site_no','n_years','slope','slope_per_decade','p_value','significant','direction'])
    candidates['selection_reason']=f"{sel['mode']}: recent metadata, boundary distance, earliest measurement start; actual record completeness reported separately"
    paths=[save_table(levels,'usgs_groundwater_levels.csv'),save_table(annual,'groundwater_annual.csv'),
           save_table(trends,'groundwater_trends.csv'),save_table(pd.DataFrame(candidates.drop(columns='geometry')),'groundwater_selected_sites.csv')]
    inventory=load_carter_2007_inventory()
    paths.append(geo_export(inventory,'carter_2007_historical_inventory.geojson'))
    fig,ax=plt.subplots(figsize=(11,5))
    for site,g in annual.groupby('site_no'): ax.plot(g.year,g.depth_ft,marker='.',label=site)
    ax.invert_yaxis(); ax.set(xlabel='Year',ylabel='Depth below land surface (ft)',title='Selected USGS wells: annual medians; gaps remain unknown')
    if len(annual): ax.legend(fontsize=7)
    else: ax.text(.5,.5,'No eligible records',transform=ax.transAxes,ha='center')
    paths.append(save_figure(fig,'02_groundwater_timeseries.png'))
    publish('02',paths,[boundary_path],{'selection':sel,'minimum_observations_per_year':q['minimum_groundwater_observations_per_year'],
        'trend_method':'Theil–Sen; tie-corrected exploratory Mann–Kendall, no serial-correlation correction','historical_inventory_not_current_monitoring':True})
    return candidates.drop(columns='geometry'),trends

def surface_water():
    c=load_config(); a=c['analysis']; q=c['quality']; thresholds=c['thresholds']['streamflow']
    flow=load_streamflow(streamflow_site_ids(c),f"{a['start_year']}-01-01",f"{a['end_year']}-12-31")
    names=streamflow_site_names(c); context={str(s['id']):s['context'] for s in c['usgs_streamflow_sites']}
    rows=[]; processed=[]
    for site,g in flow.groupby('site_no'):
        ann=annual_flow(g,thresholds,q['minimum_daily_coverage'],q['reliability_threshold_cfs'])
        ann['site_no']=site; ann['station_name']=names[site]; ann['spatial_context']=context[site]; rows.append(ann)
        d=classify_drought_stage(compute_baseflow(g),**thresholds); d['station_name']=names[site]; d['spatial_context']=context[site]; processed.append(d)
    if not rows: raise RuntimeError('No successful daily-flow observations for the selected sites')
    annual=pd.concat(rows,ignore_index=True); processed=pd.concat(processed,ignore_index=True)
    # Fixed panel: annual network values require every configured gauge to meet coverage.
    years=range(a['start_year'],a['end_year']+1); panel=annual.set_index(['year','site_no']).reindex(pd.MultiIndex.from_product([years,streamflow_site_ids(c)],names=['year','site_no']))
    summary=panel.groupby('year')[['annual_7q_min','emergency_fraction','reliability']].mean().rename(columns={'reliability':'network_reliability'})
    summary['eligible_gauges']=panel.emergency_fraction.notna().groupby('year').sum()
    summary['required_gauges']=len(streamflow_site_ids(c))
    summary.loc[summary.eligible_gauges<summary.required_gauges,['annual_7q_min','emergency_fraction','network_reliability']]=np.nan
    summary=summary.reset_index()
    paths=[save_table(annual,'flow_reliability.csv'),save_table(summary,'streamflow_annual_summary.csv')]
    p=OUTPUTS_DIR/'streamflow_processed.parquet'; processed.to_parquet(p,index=False); paths.append(p)
    fig,axes=plt.subplots(2,1,figsize=(11,8),sharex=True)
    for site,g in annual.groupby('site_no'):
        axes[0].plot(g.year,g.reliability,label=names[site]); axes[1].plot(g.year,g.annual_7q_min)
    axes[0].set(ylabel='Observed-day reliability',title=f"Per-gauge indicators; annual coverage ≥ {q['minimum_daily_coverage']:.0%}")
    axes[0].legend(fontsize=6,ncol=2); axes[1].set(xlabel='Calendar year',ylabel='Minimum complete seven-day mean (cfs)')
    paths.append(save_figure(fig,'03_surface_water_indicators.png'))
    publish('03',paths,metadata={'year_convention':'calendar year, windows contained within year','fixed_panel':streamflow_site_ids(c),
        'minimum_coverage':q['minimum_daily_coverage'],'thresholds':thresholds,'threshold_status':c['thresholds']['status'],
        'baseflow':'rolling-minimum proxy only; not groundwater attribution'})
    return annual,summary

def water_quality():
    from src.water_quality import harmonize
    c,b,bbox=configuration(); a=c['analysis']; boundary_path=require('01','pine_ridge_census_boundary.geojson')
    raw=load_water_quality(bbox,f"{a['start_year']}-01-01",end_date=f"{a['end_year']}-12-31")
    if raw.empty: raise RuntimeError('WQP returned zero results; no screening proportions can be calculated')
    d=harmonize(raw,c['thresholds']['water_quality']); stations=load_wqp_stations(bbox)
    rows=[]
    for char,g in d.groupby('CharacteristicName'):
        n=int(g.eligible.sum()); flagged=int(g.screening_alert.sum())
        rows.append(dict(characteristic=char,total_results=len(g),eligible_results=n,flagged_results=flagged,
                         flagged_pct=100*flagged/n if n else np.nan,excluded_results=len(g)-n))
    summary=pd.DataFrame(rows)
    # Only stations represented by results. Transform known datums; never relabel an unknown datum.
    matched=stations[stations.MonitoringLocationIdentifier.isin(d.MonitoringLocationIdentifier)].copy()
    frames=[]; excluded=[]
    datum_col='HorizontalCoordinateReferenceSystemDatumName'
    for datum,g in matched.groupby(datum_col,dropna=False):
        crs={'NAD27':4267,'NAD83':4269,'WGS84':4326,'WGS 1984':4326,'NAD 1983':4269}.get(str(datum).upper())
        x=pd.to_numeric(g.LongitudeMeasure,errors='coerce'); y=pd.to_numeric(g.LatitudeMeasure,errors='coerce')
        valid=x.between(-180,180)&y.between(-90,90)
        if crs is None: excluded.extend(g.MonitoringLocationIdentifier.tolist()); continue
        excluded.extend(g.loc[~valid,'MonitoringLocationIdentifier'].tolist())
        frames.append(gpd.GeoDataFrame(g[valid],geometry=gpd.points_from_xy(x[valid],y[valid]),crs=crs).to_crs(4326))
    geo=spatial_context(gpd.GeoDataFrame(pd.concat(frames,ignore_index=True),crs=4326),b) if frames else gpd.GeoDataFrame(geometry=[],crs=4326)
    location=geo[['MonitoringLocationIdentifier','spatial_context']].drop_duplicates() if not geo.empty else pd.DataFrame(columns=['MonitoringLocationIdentifier','spatial_context'])
    if location.MonitoringLocationIdentifier.duplicated().any(): raise ValueError('Conflicting station contexts')
    d=d.merge(location,on='MonitoringLocationIdentifier',how='left',validate='many_to_one'); d['spatial_context']=d.spatial_context.fillna('Unknown coordinates/datum')
    paths=[save_table(d,'wq_public_flagged.csv'),save_table(summary,'water_quality_screening_summary.csv'),
        save_table(d.groupby(['CharacteristicName','assessment_reason'],dropna=False).size().rename('results').reset_index(),'water_quality_exclusions.csv'),
        geo_export(geo,'water_quality_sampled_stations.geojson')]
    fig,axes=plt.subplots(1,2,figsize=(12,5)); eligible=summary[summary.eligible_results>0]
    labels=eligible.apply(lambda r:f"{r.characteristic} (n={r.eligible_results})",axis=1)
    axes[0].barh(labels,eligible.flagged_pct,color='#376d84'); axes[0].set(xlabel='% of eligible results flagged',title='Parameter-specific screening; excluded results omitted')
    b.to_crs(5070).boundary.plot(ax=axes[1],color='#a32c2e')
    if not geo.empty: geo.to_crs(5070).plot(ax=axes[1],markersize=7,color='#376d84')
    axes[1].set_title(f'{len(geo)} mapped stations with selected results'); axes[1].set_axis_off()
    paths.append(save_figure(fig,'04_water_quality_screening.png'))
    publish('04',paths,[boundary_path],{'input_results':len(raw),'unique_results':len(d),'unmapped_station_ids':sorted(set(excluded)),
        'scope':'context envelope, not reservation-only; per-result spatial context exported',
        'benchmarks':'https://www.epa.gov/ground-water-and-drinking-water/national-primary-drinking-water-regulations',
        'secondary':'https://www.epa.gov/sdwa/secondary-drinking-water-standards-guidance-nuisance-chemicals'})
    return summary,d.groupby('assessment_reason').size().rename('results').reset_index()

def drought():
    c=load_config(); a=c['analysis']; division=c['study_area']['climate_division']; t=c['thresholds']['drought']
    monthly=load_pdsi(start_year=a['start_year'],end_year=a['end_year']); monthly=monthly[monthly.division==division].copy()
    expected=pd.date_range(f"{a['start_year']}-01-01",f"{a['end_year']}-12-01",freq='MS')
    monthly=monthly.set_index('date').reindex(expected).rename_axis('date').reset_index(); monthly['year']=monthly.date.dt.year
    monthly['division']=division
    annual=monthly.groupby('year').pdsi.agg(mean_pdsi='mean',valid_months='count').reset_index()
    counts=monthly.assign(months_drought=monthly.pdsi<=t['moderate'],months_severe=monthly.pdsi<=t['severe']).groupby('year')[['months_drought','months_severe']].sum()
    annual=annual.merge(counts,on='year',validate='one_to_one'); annual.loc[annual.valid_months<12,['mean_pdsi','months_drought','months_severe']]=np.nan
    fp=require('03','streamflow_annual_summary.csv'); flow=pd.read_csv(fp)
    paired=annual.merge(flow,on='year',validate='one_to_one').dropna(subset=['mean_pdsi','emergency_fraction'])
    corr=np.nan
    if len(paired)>=6 and paired.mean_pdsi.nunique()>1 and paired.emergency_fraction.nunique()>1:
        corr=paired[['mean_pdsi','emergency_fraction']].corr().iloc[0,1]
    trend=theilsen_trend(annual.months_drought.to_numpy(),annual.year.to_numpy())
    fig,axes=plt.subplots(2,1,figsize=(11,8)); axes[0].plot(monthly.date,monthly.pdsi,color='#376d84')
    for v in t.values(): axes[0].axhline(v,color='#a32c2e',ls=':',alpha=.5)
    axes[0].set(ylabel='PDSI',title=f'NOAA South Dakota division {division}: regional proxy')
    axes[1].scatter(paired.mean_pdsi,paired.emergency_fraction); axes[1].set(xlabel='Annual PDSI',ylabel='Mean emergency-screening fraction',title=f'Complete fixed-panel years: n={len(paired)}, descriptive r={corr:.2f}')
    paths=[save_table(monthly,f'pine_ridge_pdsi_division{division}.csv'),save_table(annual,'pdsi_annual_summary.csv'),save_table(paired,'pdsi_flow_crosswalk.csv'),save_figure(fig,'05_drought_context.png')]
    publish('05',paths,[fp],{'division':division,'annual_required_months':12,'correlation':None if pd.isna(corr) else corr,'trend':{k:None if isinstance(v,float) and not np.isfinite(v) else v for k,v in trend.items()},'interpretation':'Regional proxy and exploratory associations; no causal inference'})
    return annual,pd.DataFrame([trend])

def compound():
    c=load_config(); a=c['analysis']; q=c['quality']; weights=c['stress_index_weights']; years=pd.Index(range(a['start_year'],a['end_year']+1),name='year')
    gp=require('02','groundwater_annual.csv'); fp=require('03','streamflow_annual_summary.csv'); dp=require('05','pdsi_annual_summary.csv')
    wells=pd.read_csv(gp,dtype={'site_no':str}); flow=pd.read_csv(fp).set_index('year'); pdsi=pd.read_csv(dp).set_index('year')
    panel=wells.pivot(index='year',columns='site_no',values='depth_ft').reindex(years)
    baseline=panel.loc[a['base_period_start']:a['base_period_end']]
    eligible=baseline.count()>=q['minimum_groundwater_years']; panel=panel.loc[:,eligible]
    anomalies=panel-baseline.loc[:,eligible].median()
    # A fixed well panel is required in every reported year.
    gw=anomalies.mean(axis=1).where(anomalies.notna().all(axis=1)) if len(panel.columns) else pd.Series(np.nan,index=years)
    raw=pd.DataFrame({'groundwater':gw,'streamflow':flow.emergency_fraction.reindex(years),'drought':-pdsi.mean_pdsi.reindex(years)},index=years)
    components=raw.apply(lambda s:normalize_0_1(s,baseline=s.loc[a['base_period_start']:a['base_period_end']]))
    cwsi=compute_compound_stress_index(components.groundwater,components.streamflow,components.drought,**dict(gw_weight=weights['groundwater'],flow_weight=weights['streamflow'],drought_weight=weights['drought']))
    out=components.copy(); out['cwsi']=cwsi; out['stress_class']=classify_stress_level(cwsi).astype('string').fillna('Unknown')
    out['available_components']=components.notna().sum(axis=1)
    for name,w in weights.items(): out[f'{name}_contribution']=(components[name]*w).where(cwsi.notna())
    sensitivity=[]
    for gw_w,fl_w in [(0.4,0.3),(1/3,1/3),(.5,.25),(.25,.5),(.25,.25)]:
        s=compute_compound_stress_index(components.groundwater,components.streamflow,components.drought,gw_w,fl_w,1-gw_w-fl_w)
        sensitivity.append(pd.DataFrame({'year':years,'groundwater_weight':gw_w,'flow_weight':fl_w,'drought_weight':1-gw_w-fl_w,'cwsi':s.to_numpy()}))
    fig,axes=plt.subplots(2,1,figsize=(11,8),sharex=True); axes[0].plot(years,cwsi,marker='o',color='#a32c2e'); axes[0].set(ylabel='Experimental index (0–1)',title='Fixed baseline, fixed panels and weights; incomplete years suppressed')
    for name in weights: axes[1].plot(years,out[f'{name}_contribution'],label=name)
    axes[1].set(xlabel='Year',ylabel='Contribution to reported score'); axes[1].legend()
    paths=[save_table(out.reset_index(),'compound_water_stress_index.csv'),save_table(raw.reset_index(),'compound_raw_components.csv'),
        save_table(anomalies.reset_index(),'groundwater_panel_anomalies.csv'),save_table(pd.concat(sensitivity),'compound_weight_sensitivity.csv'),save_figure(fig,'06_compound_water_stress.png')]
    publish('06',paths,[gp,fp,dp],{'well_panel':panel.columns.tolist(),'weights':weights,'baseline':[a['base_period_start'],a['base_period_end']],
        'missing_policy':'all positive-weight components required; no zero fill or weight redistribution','interpretation':'Experimental screening index, not a validated risk forecast'})
    return out.reset_index()

def climate():
    from src.climate import fetch_maca,annual_monthly
    c=load_config(); cc=c['climate']; point=c['study_area']['centroid']; tables=[]; metadata=[]
    for model in cc['models']:
        annuals={}
        for scenario in ['historical']+cc['scenarios']:
            t,tm=fetch_maca(point['lat'],point['lon'],'tasmax',scenario,model,cc['member'])
            p,pm=fetch_maca(point['lat'],point['lon'],'pr',scenario,model,cc['member'])
            annuals[scenario]=annual_monthly(t,p); metadata.extend([tm,pm])
        hist=annuals['historical']; baseline=hist[hist.year.between(cc['baseline_start'],cc['baseline_end'])]
        if baseline[['mean_tmax_f','annual_precip_mm']].isna().any().any() or len(baseline)!=cc['baseline_end']-cc['baseline_start']+1: raise ValueError('Incomplete climate baseline')
        means=baseline[['mean_tmax_f','annual_precip_mm']].mean()
        for scenario,d in annuals.items():
            d['model']=model; d['scenario']=scenario; d['tmax_anomaly_f']=d.mean_tmax_f-means.mean_tmax_f
            d['precip_anomaly_pct']=100*(d.annual_precip_mm/means.annual_precip_mm-1); tables.append(d)
    all_data=pd.concat(tables,ignore_index=True); paths=[save_table(all_data,'maca_monthly_derived_annual.csv')]
    for scenario in cc['scenarios']: paths.append(save_table(all_data[all_data.scenario==scenario],f'maca_{scenario}_annual.csv'))
    fig,axes=plt.subplots(2,1,figsize=(11,8),sharex=True)
    for scenario,color in zip(cc['scenarios'],['#257b9e','#ae4c36']):
        future=all_data[all_data.scenario==scenario]
        for metric,ax in zip(['tmax_anomaly_f','precip_anomaly_pct'],axes):
            panel=future.pivot(index='year',columns='model',values=metric).rolling(20,min_periods=20).mean()
            ax.plot(panel.index,panel.mean(axis=1),color=color,label=scenario)
            if len(cc['models'])>1: ax.fill_between(panel.index,panel.min(axis=1),panel.max(axis=1),alpha=.15,color=color)
    axes[0].set(ylabel='Annual mean Tmax anomaly (°F)',title=f"MACA monthly summaries: trailing 20-year means vs {cc['baseline_start']}–{cc['baseline_end']}")
    axes[1].set(xlabel='Year',ylabel='Annual precipitation anomaly (%)'); axes[0].legend()
    paths.append(save_figure(fig,'07_climate_projections.png'))
    publish('07',paths,metadata={'sources':metadata,'models':cc['models'],'baseline':[cc['baseline_start'],cc['baseline_end']],
        'resolution':'monthly','indicators':'calendar-weighted mean annual Tmax; total annual precipitation; no daily extreme counts',
        'band':'range of selected models, not a confidence interval or full ensemble uncertainty'})
    return all_data
