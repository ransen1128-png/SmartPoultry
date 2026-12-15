# Offline spur-stage and over/under-12-months test

Run 16 December 2026. Offline only: the app, the live model, the photos and the original month labels were not changed.

## Main results

Balanced accuracy averages the two groups, so always giving one answer scores 50%. Whole birds or look-alike photo
families were held out, and each family counts once (151 photos, 67 families).

| Test | Balanced accuracy | 95% range |
|---|---:|---:|
| Photo only: over or under 12 months | 75% | 69-87% |
| Same, trained and scored on internet photos only | 71% | 63-85% |
| Spur rated by eye by an AI, fixed rule (long or curved = over 12 months) | 89% | 82-96% |
| Spur length / leg width, 42 measured photos | 77% | 63-90% |
| Photo only: short (bud, short) or long (long, curved) spur | 72% | 65-86% |
| Photo only: four spur stages (always one answer = 25%) | 35% | 31-53% |
| Photo only: exact age within 1 month (always the median = 15%, plain accuracy) | 15% | - |

The ranges for the photo-only rows come from the averaged predictions of 10 repeated splits.
These rows measure agreement with the recorded month labels. The outside birds below are the fairer test, and the spur
rule did much worse on them.

## Verdict

**Do not put the spur rule in the app.** On outside birds with documented ages it was right for 12 of 12 young birds but
found only 2 of 6 birds over a year old (95% range 4-78%). That averages 67%, below the 70% target, and every error is an
older bird called young.

**At least one month label is wrong.** `13months (1).jpg` (P047) is a Wikimedia Commons photo that its photographer describes
as the [spur of a four-year-old rooster](https://commons.wikimedia.org/wiki/File:SpornEinesVierJahreAltenHahns.jpg)
(Johannes Schneider, CC BY-SA 3.0). In the two files, 1,050 of 1,054 matched points line up. No other photo in the older
set lines up on more than 5. The label is about three years too low.

## Test on older roosters

Run 16 December 2026, with the same rule and the same rater. Photos were chosen from their written descriptions on Wikimedia
Commons, Openverse and iNaturalist, before any photo was seen. `older_candidates.csv` lists every choice, the words that
document the age, and the main rejections. Eleven photos were downloaded. One turned out to be P047 above, so it is not counted.

| Birds | Number | Legs hidden | Rule right | Photo-only model right |
|---|---:|---:|---:|---:|
| Documented as over 12 months | 6 | 2 | 1 of 4 | 3 of 6 |
| Probably over 12 months, not counted | 4 | 4 | - | 4 of 4 |
| Young birds mixed in (5 to 9 months) | 3 | 1 | 2 of 2 | 1 of 3 |

- The rule missed two Ko Shamo shown as "Althahn" (old cock) at a German breed show. Their spurs are blunt nubs, about half
  as long as the leg is wide. They may have been trimmed, which a photo cannot show.
- It also missed a two-year-old bantam measuring about 1.45 leg widths, just under the 1.5 cutoff (low confidence).
- It was right about a Zwerg-Dresdner that won at a 2012 show and was photographed in March 2014.
- Over both outside tests the photo-only model was right on 7 of 16 young and 4 of 8 older birds, no better than guessing.
- A cutoff of 1.0 instead of 1.5 would have found 4 of the 6 older birds and kept 11 of 12 young ones. That was seen after
  the fact, so it needs new birds before anyone relies on it.
- Only six older birds could be judged so far, so these numbers are rough. They are a reason not to use the rule yet, not
  a precise measurement.
- None of the 15 birds in the earlier outside test matched a photo in the 151.
- The rater was an AI that knew most of the birds were old. The borderline bird was scored against the rule.

### Why spurs cannot give the month

- In 406 Rhode Island Red roosters, all exactly 50 weeks old, spurs averaged about 20 mm. The sampled birds ran from 11 to
  32 mm ([2024 study](https://www.ncbi.nlm.nih.gov/pmc/articles/PMC11200594/)).
- At 12 months, outer spurs of 11-18 mm in Leghorns and 12-16 mm in Orpingtons are reported, growing 10-15 mm a year
  ([2021 review](https://knowledge.lancashire.ac.uk/id/eprint/37551/), citing Louvier 1937).
- In the same review, a spur fused to the leg bone was found in 28% of cockerels at 10-12 months, 33% at 13-15 months and
  85% at 18-24 months. A spur-based age group would be safer at about 18 months than at 12.

## Test on 15 outside birds with documented ages

Run 16 December 2026, before the older-rooster test, on the 15 scored birds in `external_candidate_predictions.csv`. The rule was fixed beforehand:
long or curved spur = over 12 months, bud or short = 12 months or under, unclear = cannot tell.

| Method | 12 months or under (13 birds) | Over 12 months (2 birds) | Cannot tell |
|---|---:|---:|---:|
| Spur rated by eye by an AI, fixed rule | 10 of 10 answered | 1 of 2 | 3 |
| Photo-only model trained on the 151 photos | 6 of 13 | 1 of 2 | 0 |
| Current month model alone, read as over/under | 2 of 13 | 1 of 2 | 0 |
| Always answering "under" | 13 of 13 | 0 of 2 | 0 |

What this shows:

- The rule did not call any young bird old. With 10 birds, the true rate could still be as low as 69% (95% interval).
- It says little about birds over a year, because there are only two (see the older-rooster test above). The rule missed one of them: a 15-month-old
  with a spur about as long as its leg is wide.
- Plain accuracy is misleading here, because always answering "under" gets 13 of 15.
- The photo-only model is no better than guessing on these birds. It should not go into the app.
- An earlier check on 5 outside photos (`outside_check.json`) gave the same warning: the photo-only model was wrong on
  3 to 5 of them, depending on its setting. Two of those photos are also in this set of 15.

Limits of this test:

- The rating was done by an AI, not a person, and it was not blind. The rater had seen the age list and recognized several breeds. `outside15_sheet.jpg` has no
  names or ages, so a second person can rate it in `outside15_your_ratings.csv` before opening the results.
- Four of the 12 answers had low confidence (Q01, Q02, Q09, Q14). Without them the rule is right on 6 of 6 young birds
  and 1 of 2 older birds.
- The correct older bird (Q03) measured about 1.65 leg widths, close to the 1.5 cutoff.
- Q12 is documented as exactly one year old and is counted as 12 months or under.
- Ages come from owners and photographers, and not all have a hatch record.
- Ten photos are the exact files scored earlier. Two are copies already in the project, and three are Wikimedia thumbnails.

### What the estimator page would do with these photos

`outside15_page_check.py` runs the page's own checks from this code, with the Render runtime, no dates and no upload.
The page would refuse 12 of the 15 photos. It would show an age for three, all wrong: 18.8 months for a 5-month-old,
7.3 for a 17-month-old and 11.7 for a 3.7-month-old. No leg is visible in the last photo, yet the detector reported a
spur with a score of 0.83.

### A warning about the month labels

All 32 of the 151 photos labeled over 12 months have long or curved spurs. None has a short spur or bud, although one
of the two outside birds over a year does. Either the labels were estimated from spur size or the photos were chosen
for their long spurs. In both cases the 89% result above is too high for ordinary birds.

## Limits that must be reported

- The tests measure agreement with the recorded month labels, not proven age. Many photos are stock or blog images
  with no hatch record. If their months were estimated from spur size, the 89% and 77% rows are partly circular.
- Some labels are wrong or conflict. P047 is labeled 13 months, but its photographer documents a four-year-old. P053 and P073 are the same photo labeled 6 and 12 months. Field bird B appears in one scene
  labeled 7, 9 and 11 months.
- The 85 field photos show 8 birds or scenes, all labeled 12 months or younger.
- Stage labels are drafts by one AI rater. Months were hidden on the rating sheets, but the rater had seen labeled
  thumbnails earlier. The long/curved rule was fixed after seeing stages against months, so 89% is optimistic.
- 22 photos were marked "unclear" and are excluded from the stage rows.

## Correcting the labels

The photo sheets show other people's photos, so they are kept on the project computer and not in the repository.
Open `photo_sheets/` there, then fill `your_correction` in `stage_labels_draft.csv` with `bud`, `short`, `long`,
`long_curved` or `unclear`. Leave it blank where the draft is right.

- bud: no spur, or a nub shorter than about 0.6 of the leg width
- short: about 0.6 to 1.5 leg widths, mostly straight
- long: more than about 1.5 leg widths, straight or slightly curved
- long_curved: more than about 1.5 leg widths with a clear arc
- unclear: hidden, trimmed, broken or too small to judge

Then run from the project folder, in this order:

    .\.venv\Scripts\python.exe reports\spur_stage\offline_test.py
    .\.venv\Scripts\python.exe reports\spur_stage\shortcut_check.py

Do not rerun `draft_labels.py`; it overwrites corrections.

To repeat the outside test, use a new folder outside the repository, because the photos belong to other people:

    .\.venv\Scripts\python.exe -I reports\spur_stage\outside15_download.py C:\outside15
    .\.venv\Scripts\python.exe -I reports\spur_stage\outside15_test.py C:\outside15
    .\.venv\Scripts\python.exe -I reports\spur_stage\outside15_page_check.py C:\outside15

The older-rooster test works the same way, with its own new folder:

    .\.venv\Scripts\python.exe -I reports\spur_stage\older_download.py C:\older
    .\.venv\Scripts\python.exe -I reports\spur_stage\older_test.py C:\older
