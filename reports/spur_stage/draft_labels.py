"""Blind draft spur-stage labels. Codes are shuffled photo numbers; month labels were not shown while rating."""
import csv, json, sys
from pathlib import Path
OUT = Path(__file__).resolve().parent; ROOT = OUT.parents[1]
# Field photos: bursts of 8 visually distinct birds/scenes. (codes, stage, confidence, note)
FIELD = {
 'field_A': ([3,7,11,12,26,29,31,45,61,75,117,118,122,131,135], 'unclear', 'low', 'spur hidden by angle, tie or glare'),
 'field_B': ([8,10,19,30,35,36,64,69,93,108,109,125,137,147], 'short', 'medium', 'straight spur about as long as leg is wide'),
 'field_C': ([9,14,15,17,23,27,56,58,71,77,112,120,126,138,145], 'bud', 'low', 'only a small bump visible; far from camera'),
 'field_D': ([20,25,28,43,49,55,67,68,128,134,139], 'bud', 'high', 'rounded nub'),
 'field_E': ([37,48,60,85,99,103,105,110,119,141], 'bud', 'medium', 'small nub'),
 'field_F': ([34,54,57,72,81,91,96,114,150], 'short', 'low', 'small pointed spur partly behind leg'),
 'field_G': ([79,115,121], 'unclear', 'low', 'spur not resolved'),
 'field_H': ([2,59,86,92,107,113,129,130], 'bud', 'medium', 'small nub'),
}
WEB = {
 'bud': {1:'high',5:'high',22:'medium',38:'medium',74:'high',78:'high',102:'medium',146:'high'},
 'short': {33:'high',42:'high',51:'high',52:'high',63:'high',83:'high',98:'high',101:'high',104:'low',106:'medium',111:'high',132:'high',140:'high'},
 'long': {16:'high',21:'medium',32:'medium',39:'medium',47:'medium',50:'low',53:'high',70:'medium',73:'high',84:'high',89:'medium',90:'low',95:'high',100:'medium',133:'medium'},
 'long_curved': {6:'high',13:'high',18:'high',40:'medium',41:'high',44:'high',46:'low',62:'high',65:'high',66:'high',76:'high',80:'medium',82:'low',87:'high',88:'high',94:'high',97:'high',116:'medium',124:'high',127:'high',142:'high',143:'high',144:'high',148:'high',149:'medium',151:'high'},
 'unclear': {4:'trimmed',24:'spur not visible',123:'cut or broken stub',136:'trimmed'},
}
key = json.load(open(sys.argv[1]))
idx = {x['sha256']: x for x in json.load(open(ROOT/'detection/annotation_views/index.json', encoding='utf8'))}
rows = {}
for g, (codes, st, conf, note) in FIELD.items():
    for c in codes: rows[c] = (st, conf, note, g)
for st, d in WEB.items():
    for c, v in d.items():
        assert c not in rows, c
        rows[c] = (st, 'low', v, '') if st == 'unclear' else (st, v, '', '')
assert sorted(rows) == list(range(1, 152)), set(range(1, 152)) - set(rows)
with open(OUT/'stage_labels_draft.csv', 'w', newline='', encoding='utf8') as f:
    w = csv.writer(f); w.writerow(['code','photo','sha256','field_bird','draft_stage','confidence','note','your_correction'])
    for c in sorted(rows):
        st, conf, note, g = rows[c]; x = idx[key[f'P{c:03d}']]
        w.writerow([f'P{c:03d}', Path(x['image']).relative_to(ROOT).as_posix(), x['sha256'], g, st, conf, note, ''])
