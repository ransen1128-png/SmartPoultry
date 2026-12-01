# Age-improvement experiments

Executed 12 November 2026 using the existing verified labels and image pixels.
The original checkpoint, images and labels remain unchanged.

## Method and limits

The original fixed source-family split was reused: 130 training, 11 validation
and 10 test photographs. Exact/near-copy families do not cross those boundaries.
Actual chicken identity remains unresolved. The original checkpoint had already
been trained with corpus overlap, so these comparisons do not establish accuracy
on independent chickens. The test partitions were evaluated in prior work;
they are not a newly blinded external test.

The first experiment fitted regularized residual regressions to actual frozen
ResNet image embeddings. Hyperparameters were selected by validation MAE.
Its selected bias correction worsened held-out MAE and was rejected.

The second experiment fine-tuned the original ResNet-18's last residual block
and regression head. Earlier layers and batch-normalization statistics stayed
frozen. Training used the verified labels, inverse-family sampling, horizontal
flips, SmoothL1 loss, gradient clipping and a small prediction-anchoring term.
The random seed was 2026. Validation selected epoch 1; early stopping ended the
run at epoch 9. No filename or ID entered the network as a feature.

| Measurement | Original | Fine-tuned candidate |
| --- | ---: | ---: |
| Validation MAE, 11 images | 1.258 months | 1.249 months |
| Held-out source-family MAE, 10 images | 2.097 months | 2.025 months |
| Held-out within 1 month | 40% | 30% |
| Held-out within 3 months | 80% | 80% |

The mean change is small, and the within-one-month fraction worsened. The
candidate did not meet the predeclared automatic-release improvement threshold.
It is available only as an explicit comparison option; the original model
remains the default. The UI exposes both predictions when comparing models.

## Specific uploaded photo

The exact image uploaded as `4months.jpg` matches the verified 3-month record
`3months (10).jpg`. Original prediction: 8.167 months; selected candidate:
2.479 months, displayed as 2.5. This image belongs to the training partition,
so its improved prediction is not evidence of held-out generalization.

## Artifacts and reproduction

`latest_age_improvement.json` and `latest_age_finetuning.json` point to the
executed experiment directories, checkpoint hashes, validation histories,
per-age metrics and prediction/error CSVs. `spur_age/models/age_candidates.json`
registers the checksum-verified comparison checkpoint without replacing the
original weights. New photos can be analyzed with either explicitly selected
model. Stored estimates retain the chosen model and both predictions.

```powershell
.\.venv\Scripts\python.exe tools\improve_spur_age.py
.\.venv\Scripts\python.exe tools\finetune_spur_age.py
```

Re-running creates new experiment directories; it does not promote a model or
change the active/default checkpoint. Thirty-one targeted estimator and vision
tests pass, including checking that a renamed copy of the known photo receives
the same image-based candidate result and preserves the original checkpoint.

## Panel evaluation target

The panel's target is 90% of independent test photos within one month of verified age, inclusive. The evaluation reports this percentage, the number of photos and birds, mean absolute error, and results by age group. Use photographs of verified-age
chickens excluded from all training and tuning. Provide their age and identity
manifest and provenance register to `tools/evaluate_unseen_chickens.py` using
`--manifest` and `--provenance`. The available local photo set did not qualify
for an independent evaluation.

### Defense verification rerun

Independent evaluation status: blocked before model scoring. The corpus contains
151 distinct known-age photo hashes. All 46 local source photos screened in
this run were already represented in the known corpus. The qualifying
independent sample size is **0 birds and 0 images**. The approved tolerance is one month, inclusive. With an empty independent sample, the measured percentage, mean absolute error, and pass/fail result are unavailable. A verified age and capture register is required to evaluate the target.


### Dataset folder review and deployed-runtime diagnostic

`spur_age/dataset/images` contains 15,205 photos. Every file matched an exact
SHA-256 in the known labeled corpus. The accompanying `metadata.csv` provides
ages and identifiers for that corpus. It supplies zero independent test photos.

The Render ONNX export associated with the registered fine-tuned checkpoint
was run on the 10 historical source-family diagnostic photos. Three of 10
estimates were within one month (30%) and mean absolute error was 2.02 months.
The largest errors were overestimates on the youngest photos. These photos
have unresolved bird identity and original-training overlap, so this result
cannot be used as the independent panel score or to choose a replacement model.

The independent evaluator now defaults to the Render ONNX age runtime and
records the checkpoint, export, and preprocessing checksums. It measures the
age output for eligible photographs with verified subjects. A fresh dataset
should include identified birds across ages, with particular attention to
younger birds. Keep birds used for training or tuning out of the final test.

```powershell
.\.venv\Scripts\python.exe tools\evaluate_unseen_chickens.py --screen-folder spur_age/dataset/images
.\.venv\Scripts\python.exe tools\evaluate_unseen_chickens.py --manifest PATH_TO_MANIFEST.csv --provenance PATH_TO_HATCH_AND_CAPTURE_REGISTER
```

### External candidate-photo benchmark — 30 November 2026

The age model exported for the Render ONNX runtime scored one photo each of 15
birds from the two supplied candidate lists. Ages came from farm records or
photographer and owner descriptions. Day and week labels were converted using
365.2425 days per year divided by 12. The test ran the age model directly.

**1 of 15 estimates (6.7%) was within one month.** The mean absolute error was
**10.58 months**, and the average signed error was **+9.02 months**. The
benchmark fell below the 90% target, with the largest mean error among the
youngest birds.

| Documented age at capture | Birds | Within one month | Mean absolute error |
| --- | ---: | ---: | ---: |
| 1 to under 7 months | 9 | 0 | 13.12 months |
| 7 to under 13 months | 4 | 1 | 7.25 months |
| 13 to under 19 months | 2 | 0 | 5.85 months |
| 19 to 24 months | 0 | — | — |

All 18 candidates were screened against 15,265 decodable entries in the
audited image inventory. The screen found zero exact file or pixel matches
and zero difference-hash matches at the six-bit review threshold. Three
candidates were excluded before calculating accuracy. Max had only a hatch
month, Orville's photo showed two birds and had inconsistent week labels, and
Jerry's reported age lacked a capture-date link. Three scored inputs came from
the supplied Word document because the original image URLs could not be
retrieved. Source links, input hashes, model hashes and exclusions are in the
[benchmark report](unseen_evaluation/external_candidate_benchmark.json) and
[prediction table](unseen_evaluation/external_candidate_predictions.csv).

The benchmark is preliminary. Image similarity screening cannot establish
that the same birds were absent from all training and tuning. Some ages are
owner-reported, and the sample has limited leg close-ups and no birds aged 19
to 24 months. A confirmed independent test requires a bird-level provenance
check. The observed overestimation on young birds gives a concrete improvement
target. Collect documented young-bird and mature-bird leg photos for training or
calibration, and reserve different birds for the next independent test.

### One-day-old chick regression

The reported case failed when the estimator displayed 7.2 months for a
one-day-old chick. The age checkpoint supports rooster photos labeled from
1 to 24 months. A body or spur candidate cannot establish the bird's age.

For the retest, submit the original photo in full and quick mode with both
dates blank. The result should show no numeric age estimate, including when
reopened from Saved Estimates. Then submit it with the hatch date and photo
date one day apart. The result should show one day calculated from the dates,
with no model estimate or spur detection. The automated regression simulates
positive detector outputs and a 7.2-month prediction. Retesting the exact
photo requires the original image.

The local Render-style ONNX workflow also passed all four combinations of
full or quick mode and unknown or one-day age using
[a day-old chick photo by Uberprutser](https://commons.wikimedia.org/wiki/File:Portret_of_a_1_day_old_chicken.jpg).
No model age was displayed or saved. The dated submissions displayed one day
and saved no spur detections.
