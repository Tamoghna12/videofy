# Drift finishing integration

Status: Phase 3 pilot validated and gated on 2026-10-04. Drift is an optional
finishing backend; Videofy recipes remain the source of truth. See
`docs/PHASE3_GATE.md` and `editorial/baselines/phase3_gate.json` for evidence.

## Pinned runtime

- Product: CutWire Drift portable for Windows
- Version: 0.7.0 stable
- Executable: `tools/drift-0.7.0/Drift/drift.exe`
- Upstream archive: `Drift-Portable-0.7.0-x64.zip`
- Verified SHA-256: `9cd0ec6b647f3a99277ad6eb4fdaa0737c081a79a6cda99f0b20e49fd9424c2c`
- License: GPLv3; Drift runs as a separate application and is not copied into
  Videofy's source distribution.

The portable binary, downloaded archive and generated Drift workspaces are
excluded from Git. Set `DRIFT_EXECUTABLE` to use a different installed build.

## Workflow

For the complete personal production flow, use:

```powershell
python scripts/local_production.py `
  --project projects/phase2/lboro_town_walks_solo_sunday.yaml
```

The lower-level packaging and project commands below remain useful for diagnosis
and custom workflows.

Enable a finishing package in a recipe:

```yaml
drift:
  package_dir: phase3/drift-workspaces/my_project_package
```

Render normally. The final render publishes:

- the reference mix;
- a clean conformed master;
- one clean conformed video per shot;
- narration, music and ambience as separate files;
- the generated ASS captions;
- `videofy-drift.json`, containing portable relative paths and exact timeline and
  voiceover cue times.

Build the editable project:

```powershell
python scripts/create_drift_project.py `
  --manifest phase3/drift-workspaces/my_project_package/videofy-drift.json `
  --output phase3/drift-workspaces/my_project.drift
```

The adapter starts Drift in headless stdio mode, creates the portrait canvas,
imports and places every clean segment, creates separate narration/music/ambience
tracks, creates editable subtitle cues, saves the project and confirms that the
saved path is clean.
Music and ambience receive conservative starting levels. The music track also
gets editable ducking keyframes around every narration cue.

## Ownership and recovery

The YAML recipe and finishing manifest are authoritative. The `.drift` file is a
derived finishing artifact. If it becomes corrupt or an agent edit is unwanted,
delete only that generated `.drift` workspace and recreate it from the manifest.
Do not overwrite the Phase 2 reference MP4 during experimentation. Drift batches
are undoable but not atomic, so inspect each operation's response and use Drift's
history before continuing after a partial failure.

## Security boundary

- Headless Drift communicates over subprocess stdio; no network MCP listener is
  opened by this integration.
- Every request has a 30-second response timeout.
- Manifest assets must use relative paths, must remain inside the finishing
  package after path resolution and must already exist.
- The executable is discovered only from `DRIFT_EXECUTABLE`, pinned project-local
  installations, standard Program Files locations or `PATH`.
- Generated logs can contain local paths and remain inside the ignored workspace.
- Drift marketplace and cloud voice operations are not used.

## Deliberate limitations

The editable timeline starts from Videofy's already conformed and graded shot
segments. It is suitable for trimming, typography, transitions, audio refinement
and final review, but it is not a lossless reconstruction from camera originals.
The reference mix stays in the media bin and is not placed over the editable
timeline. Default Drift caption styling does not reproduce Videofy's kinetic ASS
styling; the ASS file is retained as a visual reference.

The current machine uses Intel Quick Sync for Videofy encoding. Drift also
completed the gated export using its advertised `h264_qsv` encoder. The MP4
container does not retain an encoder implementation tag; the gate records the
offered encoder, explicit export request and successful job completion.
