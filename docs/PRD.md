# Videofy Production Readiness PRD

## Product intent

Videofy converts local photos, video clips, narration, and declarative YAML recipes into repeatable social and cinematic deliverables. Its primary promise is that the same validated recipe and asset set produces a technically valid video across supported workstations without hand-authoring FFmpeg commands.

## Users and jobs

- A creator needs to turn a folder of travel media into a publishable reel quickly.
- An editor needs frame-accurate control over shot order, grading, overlays, voiceover, and audio.
- An operator needs to batch-render recipes, know why a job failed, and safely retry it.
- A contributor needs to add a preset without breaking existing formats or platforms.

## Version 1.0 scope

1. Load YAML or JSON recipes and validate mandatory inputs before rendering.
2. Support ad-hoc CLI rendering and deterministic preset selection.
3. Produce 9:16 and 16:9 H.264/AAC MP4 deliverables with `faststart` metadata.
4. Provide reusable conforming, grading, overlays, audio, voiceover, hardware acceleration, and QC components.
5. Fail with a non-zero exit status when configuration, rendering, or post-render QC fails.
6. Support CPU everywhere, with best-effort NVIDIA, Intel, AMD/VAAPI, and Apple hardware acceleration.
7. Keep optional computer-vision and voice dependencies out of basic validation and metadata operations.
8. Require new production recipes to declare a viewer-first editorial contract and auditable music rights.

## Out of scope for 1.0

- Multi-tenant or untrusted-media SaaS execution
- Distributed render scheduling
- Browser-based editing
- Guaranteed bit-identical GPU output across vendors
- Automated prediction of virality or creative quality from media alone

## Functional requirements

- Project inputs accept relative paths, absolute paths, and cross-platform glob patterns.
- Validation checks the preset, footage directory, output, shot media, shot timing, duration, voiceover shape, editorial contract, and music-rights declaration.
- Recipe version 2 requires an audience, content pillar, viewer promise, three distinct hooks, payoff, viewer-value takeaway, and target duration.
- Legacy recipes remain executable during migration but produce an explicit warning.
- Invalid batches continue checking remaining recipes and return one failed process status.
- Every render must create a non-empty output and pass structural QC before the CLI reports success.
- Network asset downloads must use HTTPS, allowed hosts, bounded sizes, atomic writes, and optional SHA-256 verification.
- Temporary and output paths must never be inferred from shell text.

## Non-functional requirements

- Reliability: no silent substitution of fabricated probe metadata.
- Security: no shell interpolation, unsafe YAML, or dynamic evaluation of media metadata.
- Portability: unit tests pass on Windows and Linux with Python 3.11 and 3.13.
- Testability: critical validation/security modules maintain at least 55% branch-aware coverage; the current baseline is above 75%.
- Performance: CPU is the correctness baseline; acceleration may improve throughput without changing the output contract.
- Recovery: failed jobs retain logs and never report success for an invalid deliverable.

## Acceptance criteria

- CI compilation, unit matrix, static checks, coverage, and synthetic FFmpeg render all pass.
- A valid absolute recipe path validates with exit code 0.
- Missing footage or shot media validates with a non-zero exit code.
- Smart crop receives real probed dimensions and fails clearly when metadata is unreadable.
- A synthetic portrait render contains H.264 video, AAC audio, correct dimensions, adequate duration, and passes QC.
- Dependency and source security scans run on every change to `main` and weekly.
- A version 2 recipe without its editorial contract or commercial music clearance fails preflight.
- The canonical portrait template and Phase 0 baseline projects pass version 2 validation.

## Success measures

- At least 95% of failures identify the recipe, stage, and actionable cause.
- No release is merged with a failing render smoke test.
- Median preflight time remains under five seconds for 50 local recipes, excluding slow network filesystems.
- User-visible false-success rate is zero.
- Every newly created production recipe uses the current editorial contract.
