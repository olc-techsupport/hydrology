"""Conservative result-level WQP harmonization with explicit exclusions."""
import numpy as np
import pandas as pd

def harmonize(results,thresholds):
    d=results.copy().reset_index(drop=True)
    # Only exact duplicate source result IDs are removed; activities/replicates remain separate.
    keys=[c for c in ['OrganizationIdentifier','ResultIdentifier'] if c in d]
    if len(keys)==2:
        known=d[keys].notna().all(axis=1)
        duplicate=d[known].duplicated(keys,keep=False)
        for _,g in d[known].loc[duplicate].groupby(keys):
            if len(g.drop_duplicates())>1: raise ValueError('Conflicting records share a WQP result ID')
        d=pd.concat([d[known].drop_duplicates(keys),d[~known]],ignore_index=True)
    rows=[]
    for _,r in d.iterrows():
        char=str(r.get('CharacteristicName',''))
        unit=str(r.get('ResultMeasure/MeasureUnitCode','')).strip().lower().replace('µ','u').replace('μ','u')
        fraction=str(r.get('ResultSampleFractionText','')).lower()
        censor=str(r.get('ResultDetectionConditionText','')).lower()
        raw=pd.to_numeric(r.get('ResultMeasureValue'),errors='coerce')
        p=None; value=np.nan; reason='Unsupported or ambiguous unit/analyte basis'
        if char=='Arsenic' and unit in ['ug/l','mg/l']:
            p='arsenic_ugl'; value=raw*(1000 if unit=='mg/l' else 1)
        elif char=='Nitrate':
            if unit in ['mg/l as n','mg n/l','mg n/l******','mg/l asn']:
                p='nitrate_mgl'; value=raw
            elif unit.replace(' ','') in ['mg/lasno3','mg/lno3']:
                p='nitrate_mgl'; value=raw*14.0067/62.0049
            elif unit=='mg/l' and str(r.get('USGSPCode','')).zfill(5) in ['00618','00620']:
                p='nitrate_mgl'; value=raw  # USGS nitrate as N parameter definitions
        elif char=='Total dissolved solids' and unit=='mg/l': p='tds_mgl'; value=raw
        elif char=='Fluoride' and unit=='mg/l': p='fluoride_mgl'; value=raw
        elif char=='pH' and unit in ['std units','standard units','ph units','su']:
            p='ph'; value=raw
        elif char=='Turbidity': reason='No universal ambient-water turbidity drinking-water compliance comparison'
        if p: reason='Eligible'
        if any(x in fraction for x in ['sediment','tissue']): reason='Non-water sample fraction'
        if censor not in ['nan','none','','not applicable']: reason='Censored/unreported result; not treated as an exact concentration'
        if pd.isna(raw): reason='No numeric measurement'
        if pd.notna(raw) and (raw<0 or (p=='ph' and not 0<=raw<=14)): reason='Invalid physical range'
        if reason!='Eligible': value=np.nan
        flag=pd.NA
        if reason=='Eligible':
            flag=bool(value<thresholds['ph_min'] or value>thresholds['ph_max']) if p=='ph' else bool(value>thresholds[p])
        rows.append({'parameter':p,'normalized_value':value,'eligible':reason=='Eligible',
                     'assessment_reason':reason,'screening_alert':flag})
    normalized=pd.DataFrame(rows,index=d.index)
    out=pd.concat([d,normalized],axis=1)
    out['screening_alert']=out.screening_alert.astype('boolean')
    return out
