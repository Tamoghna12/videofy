# Viewer Quality Baseline

## Purpose

This document defines Phase 0 of Videofy's viewer-quality programme. It creates a
repeatable starting point before the renderer begins making automated editorial
decisions. It does not claim that an internal score predicts platform success.

The machine-readable strategy is stored in `editorial/strategy.yaml`; the initial
assessment is stored in `editorial/baselines/viewer_baseline_2026-09-30.yaml`.

## Audience and positioning

The primary audience is international students and early-career researchers who
are living away from home. The secondary audience is viewers who enjoy reflective
travel and slow-living content.

The product's editorial position is:

> Cinematic short-form stories about place, migration, solitude, and growth that
> leave the viewer with one concrete insight worth remembering or saving.

The four initial content pillars are migration and identity, reflective local
travel, hidden history and perspective, and practical solo living. Each pillar has
a required form of viewer value in the strategy file.

## What is measured

Each video receives a score from 1 to 10 in four equally weighted dimensions:

1. Visual and technical quality.
2. Engagement and retention potential.
3. Music and sound contribution.
4. Viewer usefulness.

The scoring anchors in `editorial/strategy.yaml` define what low, adequate,
publishable, and exceptional performance mean. A weighted score below 8.0 is below
the intended release threshold. The programme target is 8.5.

## Current baseline

The initial four-video baseline is an expert-proxy assessment. It deliberately
records its limitations and must not be presented as target-audience research.
It exists to make the starting judgment explicit and reproducible.

Run it from the repository root:

```bash
python -m video_templates.core.editorial_baseline \
  editorial/baselines/viewer_baseline_2026-09-30.yaml \
  --check-assets
```

For machine-readable output:

```bash
python -m video_templates.core.editorial_baseline \
  editorial/baselines/viewer_baseline_2026-09-30.yaml \
  --format json
```

The baseline is expected to move only when reviews are added or corrected. Product
changes should be assessed in a new dated baseline rather than overwriting history.

## Target-viewer panel protocol

Recruit at least five people who match the primary or secondary audience. Record
their audience segment and anonymised reviewer identifier. Do not tell reviewers
which version is expected to perform better.

1. Randomise the video order for each reviewer.
2. Show each video once on a phone at normal feed size.
3. Allow the reviewer to use sound as they normally would.
4. Collect the four numeric scores before discussing the video.
5. Ask where interest began, where it dropped, and what the viewer retained.
6. Ask whether the video was worth saving, sharing, or following.
7. Add the review to the relevant video's `reviews` list.
8. Re-run the baseline command and retain the raw answers.

Do not average creator, engineering, and target-viewer ratings together without
preserving reviewer type. The target-audience median is the product north star;
expert scores are diagnostic evidence.

## Platform measurement protocol

After publication, capture metrics at consistent observation windows. At minimum,
record the opening hold rate, average watch time, completion rate, rewatch rate,
saves per view, shares per view, and meaningful comments per view.

Compare cohort medians rather than a single best-performing post. Maintain the
same definition and observation window across a comparison. Platform analytics
should inform later editorial rules, but they should not silently rewrite the
human review record.

## Phase 1 entry criteria

Phase 1 can begin when:

- The strategy and baseline pass automated validation.
- All four baseline videos and project recipes are resolvable locally.
- At least one reviewer score exists for every baseline video.
- The limitations of the expert-proxy baseline remain visible.
- The audience, content pillars, release threshold, and target are agreed.

Phase 1 will extend project recipes with explicit audience, promise, payoff,
viewer-value, target-duration, and music-rights fields, then validate those fields
before rendering.
