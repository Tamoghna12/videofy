# Phase 2 candidate comparison

Status: all three rewritten candidates regenerated and objectively measured on
2026-10-03. Engineering comparison complete; human listening and paired viewer
validation remain pending. Phase 3 has not started.

## Measured results

| Project | Original duration | Candidate duration | Reduction | LUFS | True peak |
| --- | ---: | ---: | ---: | ---: | ---: |
| Loughborough | 83.83 s | 43.75 s | 47.8% | -16.0 | -2.4 dBTP |
| Canterbury | 70.96 s | 47.08 s | 33.6% | -15.8 | -2.1 dBTP |
| Kolkata | 66.04 s | 41.46 s | 37.2% | -16.7 | -1.5 dBTP |

All three candidates are 1080x1920, 24 fps, H.264/AAC, below 55 seconds, and have
no story-plan warnings. Their encoder tags explicitly identify `h264_qsv`.
Independent transcription recovers each closing sentence. Full measurements,
hashes and transcripts are in
[`phase2_measurements.json`](../editorial/baselines/phase2_measurements.json).
The test suite reports **52 passed, 1 opt-in smoke test skipped**; the three real
render jobs succeeded separately.

**Verdict:** the candidates demonstrably reduce runtime and script density, and
the narration timing defect is fixed. The scripts now offer a concrete action
and avoid the unsupported Canterbury age claim. These are engineering/editorial
improvements, not measured gains in viewer engagement. Music suitability, vocal
naturalness, usefulness to real viewers and overall quality have not been proven
better. Do not replace the historical audience-proxy score or call these
release-perfect until the review items below are checked.

## Scope

The original recipes and MP4s remain the reference. Three revised recipes live in
`projects/phase2/` and produce separate narrated masters in `edit/phase2/`.
The four-video score in `editorial/baselines/viewer_baseline_2026-09-30.yaml`
is historical expert-proxy opinion. It is not overwritten by this experiment.

## Editorial changes

| Project | Previous script words | Candidate words | Change |
| --- | ---: | ---: | --- |
| Loughborough | 144 | 81 | Open with a familiar-route hook; end with a repeatable Sunday ritual. |
| Canterbury | 112 | 84 | Replace unsupported age claims with a personal walk-and-return-to-work account. |
| Kolkata | 129 | 86 | Open after landing, then show the journey; end with a meal, a call home and a walk. |

Word counts refer to current recipe text after synthesis annotations are removed.
The original MP4s may predate their current recipes. The comparison report records
recipe and MP4 hashes independently so these sources are not mistaken for an exact
historical render manifest.

Each candidate retains the existing portrait treatment, music choice, grading,
voice profile and subtitle engine. Narration lead/tail gaps are reduced to 0.1/0.2
seconds. There are eight scenes per candidate. Loughborough replaces the checkout
ending with a return to the town square; Kolkata omits the dark cabin shot.
Canterbury is now a personal reflection, not a sourced history explainer.

## Reproduce

```powershell
python render_template.py --project 'projects/phase2/*.yaml' --validate --plan
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/render_arc.ps1 --project 'projects/phase2/*.yaml' --no-segment-cache
python scripts/compare_phase2.py --output editorial/baselines/phase2_measurements.json --transcribe
```

Use `--voiceover-speed 1.0` explicitly: the current render CLI otherwise applies
concept-specific speed defaults while the planner reads the recipe speed. Qwen
does not time-stretch its output; measured runtime remains authoritative.

The local speech stack requires access to its dependency cache. On this machine,
an offline model-metadata lookup also prevented tokenizer startup even though
weights were cached. The speech adapter now raises the original model-load error
immediately rather than hiding it behind a later missing-model exception.

Initial render validation found a real timing defect: the audio assembler added
an extra 0.85-second gap after every phrase despite receiving explicit scene
timings. This pushed the last Canterbury line beyond the video end. Explicit
timelines now preserve their supplied gaps; automatically spaced narration keeps
the default breath gap. Regression tests cover both behaviours. Final comparison
must use regenerated renders, not the initial outputs with this defect.

## Evaluation rules

- Require three real 1080x1920 narrated candidate MP4s, with duration at most 55s.
- Compare measured duration, script length, codec/resolution, loudness and true peak.
- Inspect before/after contact sheets for shot choice, legibility and visual regressions.
- Independently transcribe candidate mixes to look for missing or garbled narration.
- Treat hook/payoff word overlap as a script diagnostic, not proof of storytelling quality.
- Do not infer audience retention or raise the historical 7.12 score from runtime reductions.
- Keep actual audience validation pending until matched viewers rate both versions.

## Visual and listening review limitations

Canterbury's regenerated contact sheet retains clear location imagery and the
new task-oriented opening/closing cards. It also exposes an existing subtitle
engine issue: chunk lead-ins and tail extensions can overlap briefly, producing
two lines at a transition. Subtitle size is still small in the black lower band.
The overlap logic is inside the unchanged chunk renderer, not the rewritten
script. These are recorded visual limitations, not claims of release-perfect
typography. Music selection and grading were retained, so this experiment does
not demonstrate improved music suitability or visual polish.

Kolkata's sheet confirms that the dark cabin shot is gone and the arrival-first
structure is present. It still relies heavily on airport/station footage and a
bus-window reflection. Independent ASR recovers the closing sentence, but reads
"a familiar meal" as "a family of meal". This is a listening-review flag, not
proof of a synthesis error. ASR timestamps are approximate (one segment extends
beyond the file duration); they are not sample-accurate timing validation.
Canterbury similarly has an ASR substitution of "steering" for "staring".
Loughborough ends back at the town square, replacing the checkout ending, but
still contains a hand obscuring a pedestrian shot and ordinary shop/street
footage. ASR spells the place name "Lafbra"; pronunciation needs human checking.
All three before/after contact sheets were inspected. No human listening panel,
continuous-motion viewing session or target-viewer rating is represented here.

## Audience review handoff

Compare only these three narrated videos as a matched cohort; the fourth, music-only
Ramsgate reel has no candidate in this experiment. Show original and candidate in
random order to at least five target viewers. Collect the four existing scorecard
dimensions independently before revealing the version. Report per-video changes
and the median paired change; retain individual reviews and disagreement.
No new audience scores are supplied by the automated comparison script.
