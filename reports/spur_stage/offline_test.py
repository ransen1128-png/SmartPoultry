"""Offline spur-stage / over-12-months test. Reads existing photos only; trains throwaway classifiers; saves no model.
Whole birds / look-alike families are held out. Each family counts equally, so a burst of one bird is not many birds."""
import csv, json, warnings
from pathlib import Path
import numpy as np, torch
from PIL import Image, ImageOps
from scipy.stats import spearmanr
from sklearn.linear_model import LogisticRegression, Ridge
from sklearn.model_selection import StratifiedGroupKFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
warnings.filterwarnings('ignore')
OUT = Path(__file__).resolve().parent; ROOT = OUT.parents[1]; SEEDS = range(10)
L = list(csv.DictReader(open(OUT/'stage_labels_draft.csv', encoding='utf8')))
idx = {x['sha256']: x for x in json.load(open(ROOT/'detection/annotation_views/index.json', encoding='utf8'))}
ann = json.load(open(ROOT/'detection/manual_annotations.json', encoding='utf8'))['images']
code = {l['code']: i for i, l in enumerate(L)}
age = np.array([int(idx[l['sha256']]['age_months']) for l in L])
stage = np.array([(l['your_correction'] or l['draft_stage']).strip() for l in L])
grp = np.array([l['field_bird'] or idx[l['sha256']]['source_family'] for l in L], dtype=object)
for a, b in (('P053', 'P073'), ('P065', 'P142')):       # same photo cropped / same-looking bird and floor
    grp[grp == grp[code[b]]] = grp[code[a]]
G = np.unique(grp, return_inverse=True)[1]; N = len(set(G))

def embed():
    from transformers import AutoModel
    snap = next((Path.home()/'.cache/huggingface/hub/models--facebook--dinov2-small/snapshots').iterdir())
    m = AutoModel.from_pretrained(snap, local_files_only=True).eval(); X = []
    mean, std = torch.tensor([.485,.456,.406])[:,None,None], torch.tensor([.229,.224,.225])[:,None,None]
    for l in L:
        im = ImageOps.pad(ImageOps.exif_transpose(Image.open(ROOT/l['photo'])).convert('RGB'), (448, 448), color=(124,116,104))
        t = (torch.from_numpy(np.array(im)).permute(2,0,1).float()/255 - mean)/std
        with torch.no_grad(): h = m(torch.stack([t, t.flip(-1)])).last_hidden_state
        X.append(torch.cat([h[:,0], h[:,1:].mean(1)], 1).mean(0).numpy())
    return np.array(X)

def weights(g): c = {k: (g == k).sum() for k in set(g)}; return np.array([1/c[k] for k in g])
def score(y, p, w, classes):
    rec = [np.average(p[y == c] == c, weights=w[y == c]) for c in classes if (y == c).any()]
    return float(np.average(p == y, weights=w)), float(np.mean(rec))
def boot(y, p, g, classes, n=2000):
    r = np.random.default_rng(0); gs = np.unique(g); w = weights(g); at = {k: np.flatnonzero(g == k) for k in gs}; out = []
    for _ in range(n):
        i = np.concatenate([at[k] for k in r.choice(gs, len(gs))])
        if len(set(y[i])) == len(classes): out.append(score(y[i], p[i], w[i], classes)[1])
    return [round(float(v), 3) for v in np.percentile(out, [2.5, 97.5])]
def cv(X, y, g, classes):
    """Repeated 5-fold, family held out; C chosen inside the training part only."""
    runs = []; w = weights(g); prob = np.zeros((len(y), len(classes)))
    mk = lambda C: make_pipeline(StandardScaler(), LogisticRegression(C=C, class_weight='balanced', max_iter=3000))
    for s in SEEDS:
        p = np.empty(len(y), dtype=object)
        for tr, te in StratifiedGroupKFold(5, shuffle=True, random_state=s).split(X, y, g):
            best = None
            for C in (1e-4, 1e-3, 1e-2, 1e-1):
                q = np.empty(len(tr), dtype=object)
                for a, b in StratifiedGroupKFold(4, shuffle=True, random_state=s).split(X[tr], y[tr], g[tr]):
                    q[b] = mk(C).fit(X[tr][a], y[tr][a], logisticregression__sample_weight=w[tr][a]).predict(X[tr][b])
                v = score(y[tr], q, w[tr], classes)[1]
                if best is None or v > best[0]: best = (v, C)
            m = mk(best[1]).fit(X[tr], y[tr], logisticregression__sample_weight=w[tr]); p[te] = m.predict(X[te])
            pr = m.predict_proba(X[te])
            for j, c in enumerate(m.classes_): prob[te, classes.index(c)] += pr[:, j]/len(SEEDS)
        runs.append((p, score(y, p, w, classes)))
    ba = np.array([r[1][1] for r in runs]); ac = np.array([r[1][0] for r in runs])
    final = np.array(classes, dtype=object)[prob.argmax(1)]
    return {'accuracy': round(float(ac.mean()), 3), 'balanced_accuracy': round(float(ba.mean()), 3), 'balanced_sd_over_seeds': round(float(ba.std()), 3),
            'balanced_ci95_family_bootstrap': boot(y, final, g, classes), 'n_photos': len(y), 'n_families': len(set(g))}, prob, final

def ratio(x):
    """Longest spur centre line / leg width, after undoing the 600x600 squash. Box short side ~ leg width."""
    a = ann.get(str(x['index'])) or {}; s = np.array([x['width']/600, x['height']/600])
    if not a.get('legs') or not a.get('spurs') or a.get('complete') is False: return np.nan
    leg = np.median([min((b[2]-b[0])*s[0], (b[3]-b[1])*s[1]) for b in a['legs']]); best = 0
    for poly in a['spurs']:
        p = np.array(poly, float)*s; d = np.linalg.norm(p[:,None]-p[None], axis=-1); i, j = sorted(np.unravel_index(d.argmax(), d.shape))
        ln = lambda q: np.linalg.norm(np.diff(q, axis=0), axis=1).sum()
        best = max(best, (ln(p[i:j+1]) + ln(np.vstack([p[j:], p[:i+1]])))/2)
    return best/leg

R = {'photos': len(L), 'independent_families_used': N}
over = np.where(age > 12, 'over', 'under').astype(object); two = ['under', 'over']; W = weights(G)
R['label_counts'] = {'over12': int((age > 12).sum()), 'under_or_12': int((age <= 12).sum()), 'stage': {s: int((stage == s).sum()) for s in set(stage)}}
R['families_with_month_label_spread_over_1'] = {str(g): sorted(set(age[grp == g].tolist())) for g in set(grp) if np.ptp(age[grp == g]) > 1}
X = embed()
R['A_photo_to_over12'], pA, fA = cv(X, over, G, two)
R['A_always_under'] = dict(zip(('accuracy', 'balanced_accuracy'), [round(v, 3) for v in score(over, np.full(len(L), 'under', object), W, two)]))
k = stage != 'unclear'; four = ['bud', 'short', 'long', 'long_curved']
R['B_photo_to_stage4'], pB, fB = cv(X[k], stage[k].astype(object), G[k], four)
maj = max(four, key=lambda c: W[k][stage[k] == c].sum())
R['B_always_majority'] = {'class': maj, **dict(zip(('accuracy', 'balanced_accuracy'), [round(v, 3) for v in score(stage[k], np.full(k.sum(), maj, object), weights(G[k]), four)]))}
R['B_confusion_rows_true'] = {t: {p: int(((stage[k] == t) & (fB == p)).sum()) for p in four} for t in four}
s2 = np.where(np.isin(stage, ['long', 'long_curved']), 'long', 'short').astype(object)
R['C_photo_to_stage2_short_vs_long'], pC, fC = cv(X[k], s2[k], G[k], ['short', 'long'])
# fixed rule, no fitting: long or long_curved => over 12 months
rule = np.where(s2 == 'long', 'over', 'under').astype(object); a, b = score(over[k], rule[k], weights(G[k]), two)
R['D_human_stage_rule_over12'] = {'accuracy': round(a, 3), 'balanced_accuracy': round(b, 3), 'ci95': boot(over[k], rule[k], G[k], two), 'n_photos': int(k.sum()), 'n_families': len(set(G[k])), 'cannot_tell_photos': int((~k).sum())}
rule4 = np.where(stage == 'long_curved', 'over', 'under').astype(object); a, b = score(over[k], rule4[k], weights(G[k]), two)
R['D2_only_curved_is_over12'] = {'accuracy': round(a, 3), 'balanced_accuracy': round(b, 3)}
r = np.array([ratio(idx[l['sha256']]) for l in L]); h = ~np.isnan(r); yr, rr, gr = over[h], r[h], G[h]
p = np.empty(h.sum(), dtype=object)
for g in set(gr):                                         # leave one family out; cutoff from the others
    tr = gr != g; cuts = np.unique(rr[tr]); best = max(cuts, key=lambda c: score(yr[tr], np.where(rr[tr] >= c, 'over', 'under').astype(object), weights(gr[tr]), two)[1])
    p[~tr] = np.where(rr[~tr] >= best, 'over', 'under')
a, b = score(yr, p, weights(gr), two)
R['E_ratio_over12_leave_family_out'] = {'accuracy': round(a, 3), 'balanced_accuracy': round(b, 3), 'ci95': boot(yr, p, gr, two), 'plain_correct': f'{int((p == yr).sum())}/{int(h.sum())}', 'n_families': len(set(gr)), 'spearman_ratio_vs_month': round(float(spearmanr(rr, age[h])[0]), 3)}
R['E_ratio_median_by_label'] = {f'{lo}-{hi}': [int(((age[h] >= lo) & (age[h] <= hi)).sum()), round(float(np.median(rr[(age[h] >= lo) & (age[h] <= hi)])), 2)] for lo, hi in ((1, 6), (7, 12), (13, 18), (19, 24))}
R['E_ratio_median_by_stage'] = {s: [int((stage[h] == s).sum()), round(float(np.median(rr[stage[h] == s])), 2)] for s in four if (stage[h] == s).any()}
q = np.zeros(len(L))                                       # exact month, same features
for s in SEEDS:
    for tr, te in StratifiedGroupKFold(5, shuffle=True, random_state=s).split(X, over, G):
        q[te] += make_pipeline(StandardScaler(), Ridge(3000)).fit(X[tr], age[tr], ridge__sample_weight=W[tr]).predict(X[te])/len(SEEDS)
med = np.array([np.median([np.median(age[G == g]) for g in set(G) if g != G[i]]) for i in range(len(L))])
f = lambda e: {'within_1_month': round(float(np.average(e <= 1, weights=W)), 3), 'within_3_months': round(float(np.average(e <= 3, weights=W)), 3), 'mae': round(float(np.average(e, weights=W)), 2)}
R['F_photo_to_exact_month'] = f(np.abs(q-age)); R['F_always_median_month'] = f(np.abs(med-age))
ext = [(float(x['age_months']), float(x['prediction_months'])) for x in csv.DictReader(open(ROOT/'reports/unseen_evaluation/external_candidate_predictions.csv', encoding='utf-8-sig')) if x['age_months']]
R['G_live_month_model_on_15_outside_birds_over12'] = {'correct': sum((a > 12) == (b > 12) for a, b in ext), 'n': len(ext), 'under_correct': f"{sum(b <= 12 for a, b in ext if a <= 12)}/{sum(a <= 12 for a, _ in ext)}", 'over_correct': f"{sum(b > 12 for a, b in ext if a > 12)}/{sum(a > 12 for a, _ in ext)}"}
conf = pA.max(1)                                           # abstain curve for photo->over12
R['A_with_cannot_tell'] = {f'answer_if_prob>={t}': {'answered': round(float(np.average(conf >= t, weights=W)), 3), 'balanced_accuracy': round(score(over[conf >= t], fA[conf >= t], W[conf >= t], two)[1], 3)} for t in (.5, .6, .7, .8, .9)}
w = csv.writer(open(OUT/'heldout_predictions.csv', 'w', newline='', encoding='utf8')); w.writerow(['code','photo','family','month_label','draft_stage','over12_label','predicted_over12','prob_over12','predicted_stage','spur_to_leg_ratio'])
j = iter(range(k.sum()))
for i, l in enumerate(L): w.writerow([l['code'], l['photo'], grp[i], age[i], stage[i], over[i], fA[i], round(pA[i, 1], 3), fB[next(j)] if k[i] else '', '' if np.isnan(r[i]) else round(r[i], 3)])
(OUT/'results.json').write_text(json.dumps(R, indent=2), encoding='utf8'); print(json.dumps(R, indent=1))
