# Editorial Recipe Contract

## Purpose

Recipe version 2 adds the viewer decision to Videofy's technical preflight. It
does not attempt to predict virality. It prevents a new production recipe from
rendering when the intended audience, opening promise, payoff, viewer value, or
music clearance has not been made explicit.

Use `recipe_version: 2` for all new work. Recipes without a version remain valid
for migration compatibility but emit a `legacy_editorial_contract` warning.

## Required structure

```yaml
recipe_version: 2

editorial:
  audience:
    primary: "International students adjusting to life away from home"
    awareness: "cold" # cold, warm, or mixed
  content_pillar: "migration_identity"
  viewer_promise: "Show why the quiet after relocation is a normal transition."
  hook:
    primary: "I moved 5,000 miles; the hardest part came after landing."
    alternatives:
      - "Nobody warned me about the silence after moving abroad."
      - "Two suitcases carried my life, but they could not carry home."
  payoff: "Solitude can become space for rebuilding identity."
  viewer_value:
    type: "emotional_insight"
    takeaway: "Early isolation after relocation is not a personal failure."
  target_duration_seconds: 50

music: "example.mp3"
music_rights:
  asset: "example.mp3"
  license_type: "licensed"
  commercial_use: true
  evidence: "licenses/example-invoice.pdf"
```

## Controlled values

Content pillars:

- `migration_identity`
- `reflective_local_travel`
- `hidden_history_perspective`
- `practical_solo_living`

Viewer-value types:

- `emotional_insight`
- `historical_fact`
- `practical_action`
- `travel_recommendation`

Supported music licence types:

- `cc0`
- `cc_by`
- `licensed`
- `original`
- `platform_licensed`
- `public_domain_recording`
- `royalty_free`

`commercial_use` must be explicitly true. The evidence field must identify the
licence record, agreement, invoice, or internal catalogue entry. A composition
being in the public domain does not prove that a particular recording is free to
use; the evidence must cover the recording used by the project.

## Validation behaviour

Errors stop rendering. Examples include a missing editorial block, an unknown
pillar, missing hook alternatives, absent viewer value, unsupported licence,
asset/licence mismatch, or music not cleared for commercial use.

Warnings allow rendering but identify migration or retention risks:

- Legacy recipe without the v2 contract.
- Primary hook longer than 15 words.
- Portrait target longer than 60 seconds.
- Render duration more than five seconds above the editorial target.

Validate a recipe without rendering:

```bash
python render_template.py --project projects/example.yaml --validate
```

## Migration sequence

1. Add `recipe_version: 2`.
2. Select one content pillar from `editorial/strategy.yaml`.
3. Write the cold-audience promise, three distinct hooks, and payoff.
4. State one concrete viewer-value type and takeaway.
5. Set a realistic target duration.
6. Add rights metadata for the exact music asset.
7. Run preflight and resolve all errors before rendering.

Phase 1 migrates the canonical portrait template and four Phase 0 baseline
projects. Remaining legacy recipes continue to render with warnings and should
be migrated when they next enter active production.
