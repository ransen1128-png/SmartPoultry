"""Apply the fixed spur rule, and the photo-only model, to the 15 outside birds with documented ages.

usage: python -I outside15_test.py FOLDER_FROM_outside15_download
Rule fixed before this test: long or long_curved = over 12 months; bud or short = 12 months or under; unclear = cannot tell.
"""
import csv, json, sys
from pathlib import Path
from scipy.stats import beta
HERE = Path(__file__).resolve(); src = (HERE.parent/'offline_test.py').read_text(encoding='utf8')
exec(compile(src.split("R['A_photo_to_over12']")[0].replace('__file__', repr(str(HERE))), 'offline_test_head', 'exec'))
D = Path(sys.argv[1]); key = json.loads((D/'key.json').read_text(encoding='utf8'))
src_rows = {r['chicken_id']: r for r in csv.DictReader(open(ROOT/'reports/unseen_evaluation/external_candidate_predictions.csv', encoding='utf-8-sig'))}
rate = {r['code']: r for r in csv.DictReader(open(OUT/'outside15_ratings.csv', encoding='utf8'))}; codes = sorted(key)
assert codes == sorted(rate) and len(codes) == 15
months = {c: float(src_rows[key[c]['chicken_id']]['age_months']) for c in codes}
live = {c: float(src_rows[key[c]['chicken_id']]['prediction_months']) for c in codes}
answer = {c: {'bud': 'under', 'short': 'under', 'long': 'over', 'long_curved': 'over', 'unclear': 'cannot tell'}[rate[c]['stage']] for c in codes}
# photo-only model: trained on all 151 photos; its one setting is chosen inside those 151 only, as in offline_test.py
keep = L; L = [{'photo': str(next((D/c).glob('photo.*')))} for c in codes]; Z = embed(); L = keep
mk = lambda C: make_pipeline(StandardScaler(), LogisticRegression(C=C, class_weight='balanced', max_iter=3000)); Cs = (1e-4, 1e-3, 1e-2, 1e-1)
fit = {C: mk(C).fit(X, over, logisticregression__sample_weight=W) for C in Cs}
pr = {C: m.predict_proba(Z)[:, list(m.classes_).index('over')] for C, m in fit.items()}; picked = []
for s in SEEDS:
    sc = {}
    for C in Cs:
        q = np.empty(len(over), dtype=object)
        for a, b in StratifiedGroupKFold(4, shuffle=True, random_state=s).split(X, over, G): q[b] = mk(C).fit(X[a], over[a], logisticregression__sample_weight=W[a]).predict(X[b])
        sc[C] = score(over, q, W, two)[1]
    picked.append(max(sc, key=sc.get))
p = np.mean([pr[C] for C in picked], 0); photo = {c: 'over' if p[i] >= .5 else 'under' for i, c in enumerate(codes)}
truth = {c: 'over' if months[c] > 12 else 'under' for c in codes}
low = lambda k, n: round(float(beta.ppf(.025, k, n-k+1)), 3) if k else 0.0
def tally(pred, use=codes):
    out = {}
    for g in two:
        a = [c for c in use if truth[c] == g and pred[c] != 'cannot tell']; k = sum(pred[c] == g for c in a)
        out[g] = {'birds': sum(truth[c] == g for c in use), 'answered': len(a), 'correct': k, 'lower_95': low(k, len(a)) if a else None}
    n = sum(v['answered'] for v in out.values()); out['all'] = f"{sum(out[g]['correct'] for g in two)} of {n} answered, {len(use)-n} cannot tell"; return out
seen_before = [c for c in codes if key[c].get('source') == 'copy already in the project']
R = {'rule': tally(answer), 'photo_only_model': tally(photo), 'photo_only_model_without_the_2_seen_before': tally(photo, [c for c in codes if c not in seen_before]),
     'live_month_model': tally({c: 'over' if live[c] > 12 else 'under' for c in codes}), 'always_under': tally({c: 'under' for c in codes}),
     'rule_without_low_confidence': tally({c: 'cannot tell' if rate[c]['confidence'] == 'low' else answer[c] for c in codes}),
     'rule_on_birds_the_photo_model_also_answered': tally(photo, [c for c in codes if answer[c] != 'cannot tell']),
     'photo_only_settings_picked': {str(C): picked.count(C) for C in Cs}, 'photo_only_correct_by_setting': {str(C): int(sum((pr[C][i] >= .5) == (truth[c] == 'over') for i, c in enumerate(codes))) for C in Cs}}
w = csv.writer(open(OUT/'outside15_results.csv', 'w', newline='', encoding='utf8'))
w.writerow(['code','bird','documented_months','truth','spur_stage','confidence','rule_answer','rule_correct','photo_model_prob_over12','photo_model_answer','live_model_months','page'])
for i, c in enumerate(codes):
    w.writerow([c, key[c]['chicken_id'], round(months[c], 1), truth[c], rate[c]['stage'], rate[c]['confidence'], answer[c], '' if answer[c] == 'cannot tell' else answer[c] == truth[c], round(float(p[i]), 2), photo[c], live[c], src_rows[key[c]['chicken_id']]['source_page']])
(OUT/'outside15_results.json').write_text(json.dumps(R, indent=2), encoding='utf8'); print(json.dumps(R, indent=1))
