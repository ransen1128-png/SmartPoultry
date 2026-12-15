"""Does the over/under-12 result survive without the field photos? Also: retrain on internet photos only."""
import re, json
from pathlib import Path
src = (Path(__file__).resolve().parent/'offline_test.py').read_text(encoding='utf8')
exec(compile(src.split("R['A_photo_to_over12']")[0].replace('__file__', repr(str(Path(__file__).resolve()))), 'offline_test_head', 'exec'))
import pandas as pd
d = pd.read_csv(OUT/'heldout_predictions.csv'); web = ~d.family.str.startswith('field').values; res = {}
def sub(mask, pred):
    a, b = score(over[mask], pred[mask], weights(G[mask]), two); return {'accuracy': round(a,3), 'balanced_accuracy': round(b,3), 'families': len(set(G[mask])), 'photos': int(mask.sum())}
pa = d.predicted_over12.values.astype(object); rule = np.where(np.isin(stage, ['long','long_curved']), 'over', 'under').astype(object); ok = stage != 'unclear'
res['trained_on_all_scored_on_internet_only'] = sub(web, pa)
res['trained_on_all_scored_on_field_only_all_labeled_under'] = {'accuracy': round(float(np.average(pa[~web] == over[~web], weights=weights(G[~web]))),3), 'birds': 8}
res['trained_and_scored_on_internet_only'] = cv(X[web], over[web], G[web], two)[0]
res['human_stage_rule_internet_only'] = {**sub(web & ok, rule), 'ci95': boot(over[web & ok], rule[web & ok], G[web & ok], two)}
res['families_over12'] = len(set(G[over == 'over'])); res['families_under12'] = len(set(G[over == 'under']))
res['photo_model_vs_human_rule_on_same_photos'] = {'photo_model': sub(ok, pa), 'human_rule': sub(ok, rule)}
(OUT/'shortcut_check.json').write_text(json.dumps(res, indent=2), encoding='utf8'); print(json.dumps(res, indent=1))
