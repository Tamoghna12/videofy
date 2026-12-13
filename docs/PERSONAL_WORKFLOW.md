# Personal editing workflow

This workflow is designed to reduce the time between an idea and a watchable draft while keeping the final render reproducible.

## 1. Plan the story

```bash
python render_template.py --project projects/my_video.yaml --plan
```

The report turns the recipe into hook, context, development, insight, and payoff beats. It estimates speech and timeline duration, checks the opening hook and ending payoff against the declared editorial intent, and identifies narration that will require held frames. Add `--report-dir edit/reports` to retain the plan as JSON.

The lexical alignment score is a transparent word-overlap diagnostic, not a claim that the tool understands story quality. Visual-only projects show alignment as not applicable.

## 2. Select footage

```bash
python render_template.py --project projects/my_video.yaml --catalog --catalog-limit 20
```

The catalog ranks media using measurable signals: resolution, sharpness, exposure, contrast, target orientation, motion for video, filename relevance, and near-duplicate penalties. Results for unchanged files are cached, so reopening a large folder is faster. Timestamp-only filenames normally receive zero relevance; rename or tag files when semantic ranking matters.

Use the ranking as a shortlist, not an automatic editorial decision. Human judgment still determines emotional relevance, continuity, performance, and whether a technically imperfect shot is worth keeping.

## 3. Preview quickly

```bash
python render_template.py --project projects/my_video.yaml --preview
```

Supported cinematic and photo presets render at 540x960 for portrait or 960x540 for landscape, at 18 fps with a fast CPU encoder. The draft is written as `name.preview.mp4`, leaving `name.mp4` untouched. Voice synthesis is skipped by default for speed; source ranges provide provisional timing.

When narration timing is important, run:

```bash
python render_template.py --project projects/my_video.yaml --preview --preview-voiceover
```

## 4. Regenerate only what changed

Visual segments are stored under `.videofy_cache/` using a key derived from the source file signature and render-affecting settings. Repeating the same render reuses matching segments. Replacing one source or changing one segment's timing invalidates that segment while unrelated segments remain reusable.

Preview and final segments use different keys because their resolution, frame rate, and encoder policy differ. A preview therefore accelerates preview iteration; repeated final renders accelerate final iteration. The final overlay/audio assembly still runs so global captions, music, loudness, and timing remain coherent.

Useful controls:

```bash
# Put the cache somewhere else
python render_template.py --project projects/my_video.yaml --preview --cache-dir D:/videofy-cache

# Diagnose a cache-related issue by forcing a clean logical render
python render_template.py --project projects/my_video.yaml --preview --no-segment-cache
```

## 5. Render the final master

```bash
python render_template.py --project projects/my_video.yaml
```

The final render keeps the original delivery resolution and quality policy, runs structural QC, and is published atomically only after validation succeeds.

## Recommended loop

1. Declare the audience, promise, hook, payoff, and target duration in the version 2 recipe.
2. Run `--plan`; fix duration and held-frame warnings before rendering.
3. Run `--catalog`; choose the strongest shots and write them into the recipe.
4. Iterate with `--preview` until structure and captions work.
5. Use `--preview-voiceover` once narration is nearly locked.
6. Render the final master, watch it end to end, and record the result in the editorial baseline.
