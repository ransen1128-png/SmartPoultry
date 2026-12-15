"""Apply the same fixed spur rule, and the photo-only model, to the older roosters found by searching written descriptions.

usage: python -I older_test.py FOLDER_FROM_older_download
Rule (unchanged): long or long_curved = over 12 months; bud or short = 12 months or under; unclear = cannot tell.
Only birds whose age is documented count in the main result. Probable ones are listed but not counted.
A photo that turns out to be one of the 151 is not an outside bird, so it is listed as "in the 151" and not counted.
"""
import csv, json, sys
from pathlib import Path
from scipy.stats import beta
HERE = Path(__file__).resolve(); src = (HERE.parent/'offline_test.py').read_text(encoding='utf8')
exec(compile(src.split("R['A_photo_to_over12']")[0].replace('__file__', repr(str(HERE))), 'offline_test_head', 'exec'))
D = Path(sys.argv[1]); key = json.loads((D/'key.json').read_text(encoding='utf8')); codes = sorted(key)
rows = lambda f: list(csv.DictReader(open(OUT/f, encoding='utf-8-sig')))
cand = {r['id']: r for r in rows('older_candidates.csv') if r['decision'] == 'accepted'}; rate = {r['code']: r for r in rows('older_ratings.csv')}
assert codes == sorted(rate) and all(key[c]['ok'] for c in codes)
RULE = {'bud': 'under', 'short': 'under', 'long': 'over', 'long_curved': 'over', 'unclear': 'cannot tell'}
group = {c: 'young' if key[c]['kind'] == 'young' else cand[key[c]['id']]['evidence'] for c in codes}   # young, documented, probable
truth = {c: 'under' if group[c] == 'young' else 'over' for c in codes}; answer = {c: RULE[rate[c]['stage']] for c in codes}
# photo-only model, exactly as in outside15_test.py: trained on the 151 photos, one setting chosen inside them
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
# is any new photo already one of the 151? look-alikes are found by embedding, then confirmed by matching points in both pictures
import cv2
unit = lambda A: A/np.linalg.norm(A, axis=1, keepdims=True); M = unit(Z) @ unit(X).T; same = {}
def matched_points(f1, f2):
    ims = [cv2.cvtColor(np.array(ImageOps.contain(ImageOps.exif_transpose(Image.open(f)).convert('RGB'), (1000, 1000))), cv2.COLOR_RGB2GRAY) for f in (f1, f2)]
    (k1, d1), (k2, d2) = [cv2.SIFT_create(3000).detectAndCompute(i, None) for i in ims]
    good = [m for m, n in cv2.BFMatcher().knnMatch(d1, d2, k=2) if m.distance < .7*n.distance]
    if len(good) < 8: return 0, len(good)
    _, mask = cv2.findHomography(np.float32([k1[m.queryIdx].pt for m in good]), np.float32([k2[m.trainIdx].pt for m in good]), cv2.RANSAC, 5.0)
    return int(mask.sum()) if mask is not None else 0, len(good)
for i, c in enumerate(codes):
    j = int(M[i].argmax()); f2 = Path(L[j]['photo']); hit = matched_points(next((D/c).glob('photo.*')), f2 if f2.is_absolute() else ROOT/f2)
    same[c] = {'most_similar_dataset_photo': Path(L[j]['photo']).name, 'its_label_months': int(age[j]), 'similarity': round(float(M[i, j]), 3), 'points_that_line_up': hit[0], 'points_matched': hit[1]}
    if hit[0] >= 50: group[c] = 'in the 151'
ci = lambda k, n: [round(float(beta.ppf(.025, k, n-k+1)) if k else 0.0, 3), round(float(beta.ppf(.975, k+1, n-k)) if k < n else 1.0, 3)]
def tally(pred, use):
    a = [c for c in use if pred[c] != 'cannot tell']; k = sum(pred[c] == truth[c] for c in a)
    return {'birds': len(use), 'answered': len(a), 'correct': k, 'range_95': ci(k, len(a)) if a else None, 'cannot_tell': len(use)-len(a)}
g = lambda name: [c for c in codes if group[c] == name]
doc = g('documented'); stated = [c for c in doc if cand[key[c]['id']]['band'] != 'show class']
# earlier test on 15 outside birds, same rule and same rater
Q = rows('outside15_results.csv'); Qr = {r['code']: r for r in rows('outside15_ratings.csv')}
old2 = [r for r in Q if r['truth'] == 'over' and r['rule_answer'] != 'cannot tell']; yng = [r for r in Q if r['truth'] == 'under' and r['rule_answer'] != 'cannot tell']
def both(use_old, use_young):
    ko = sum(answer[c] == 'over' for c in use_old if answer[c] != 'cannot tell') + sum(r['rule_answer'] == 'over' for r in old2); no = sum(answer[c] != 'cannot tell' for c in use_old) + len(old2)
    ky = sum(answer[c] == 'under' for c in use_young if answer[c] != 'cannot tell') + sum(r['rule_answer'] == 'under' for r in yng); ny = sum(answer[c] != 'cannot tell' for c in use_young) + len(yng)
    return {'older': {'answered': no, 'correct': ko, 'range_95': ci(ko, no)}, 'young': {'answered': ny, 'correct': ky, 'range_95': ci(ky, ny)}, 'balanced': round((ko/no+ky/ny)/2, 3)}
# would another cutoff have helped? spur length / leg width, no visible spur = 0
ratio = lambda r: float(r['spur_px'])/float(r['leg_width_px']) if r['spur_px'] else 0.0
measured = [(truth[c], ratio(rate[c])) for c in doc+g('young') if answer[c] != 'cannot tell'] + [(r['truth'], ratio(Qr[r['code']])) for r in old2+yng]
cut = {str(t): {'older_found': f"{sum(x > t for a, x in measured if a == 'over')} of {sum(a == 'over' for a, _ in measured)}", 'young_right': f"{sum(x <= t for a, x in measured if a == 'under')} of {sum(a == 'under' for a, _ in measured)}"} for t in (.3, .5, .6, .8, 1.0, 1.3, 1.4, 1.5, 1.7)}
R = {'rule_documented_older': tally(answer, doc), 'rule_documented_with_a_stated_age_or_date': tally(answer, stated),
     'rule_probable_older': tally(answer, g('probable')), 'rule_young': tally(answer, g('young')),
     'photo_only_documented_older': tally(photo, doc), 'photo_only_probable_older': tally(photo, g('probable')), 'photo_only_young': tally(photo, g('young')),
     'both_outside_tests': both(doc, g('young')),
     'other_cutoffs_both_tests': cut, 'already_in_the_151': {c: dict(same[c], documented_months=cand[key[c]['id']]['minimum_months']) for c in codes if group[c] == 'in the 151'},
     'most_points_lining_up_for_any_other_photo': max(same[c]['points_that_line_up'] for c in codes if group[c] != 'in the 151')}
w = csv.writer(open(OUT/'older_results.csv', 'w', newline='', encoding='utf8'))
w.writerow(['code','bird','group','minimum_months','spur_stage','confidence','spur_to_leg_ratio','rule_answer','rule_correct','photo_model_prob_over12','photo_model_answer','license','author','page'])
for i, c in enumerate(codes):
    k = cand.get(key[c]['id'], {}); r = rate[c]
    w.writerow([c, key[c]['id'], group[c], k.get('minimum_months', ''), r['stage'], r['confidence'], round(ratio(r), 2) if r['spur_px'] else '', answer[c], '' if answer[c] == 'cannot tell' else answer[c] == truth[c], round(float(p[i]), 2), photo[c], k.get('license', 'see reports/unseen_evaluation/rooster_reference_photos/ATTRIBUTION.md'), k.get('author', ''), k.get('page', '')])
(OUT/'older_results.json').write_text(json.dumps(R, indent=2), encoding='utf8'); print(json.dumps(R, indent=1))
