# GEMINI.md — Videofy Personal Video Automation Engine

## 1. Project Overview

**Videofy** (`d:\vlogging_automation`) is a deterministic, local Python video-editing and narrative-storytelling engine built for **high-production-value travel vlogs, cinematic travel stories, and dynamic social reels**. It automates the full post-production lifecycle around **FFmpeg/FFprobe**, **Qwen3-TTS** (zero-shot first-person voice cloning), and **faster-whisper** (acoustic word-level kinetic subtitle alignment).

Videofy compiles declarative YAML recipes (`projects/*.yaml`) or structured footage directories into mastered **16:9 Full HD** (`1920x1080` @ 24fps) or **9:16 Portrait** (`1080x1920` @ 24fps) MP4 deliverables featuring:
- **Natural, balanced color grading & cross-clip matching** (3D LUTs + geographic/seasonal film-tone presets).
- **Production-level dynamic cuts** (speed ramping, J/L-cuts, alternating wide/tight pacing).
- **In-sync first-person cloned voiceover** (acoustic onset alignment, zero drift, zero duplicate words).
- **Continuous 3-layer sound design** (filtered native camera audio + unbroken ambient soundscape room bed + regional acoustic music with 450ms ducking release, mastered to EBU R128).
- **Zero silent gaps & automated visual QC** (12-frame contact sheets and automated `silencedetect` validation).

---

## 2. Environment & Hardware Rules (Windows + Intel Arc 140V)

- **Primary Python Runtime**: Always use the project-local virtual environment:
  ```powershell
  .\.venv-arc\Scripts\python.exe
  ```
- **Hardware Video Encoding (`h264_qsv`) vs. Speech Synthesis (`cpu`)**:
  - **Video Encoding & Decoding**: Intel Arc 140V Quick Sync (`h264_qsv`) and Direct3D 11 (`-hwaccel d3d11va`) are validated and selected automatically (`--accel auto` or `--accel qsv`).
  - **TTS Inference (`Qwen3-TTS-12Hz-0.6B-Base`)**: Must run on **CPU** (`VIDEOFY_TTS_DEVICE=cpu`) with offline HuggingFace snapshot resolution (`HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`). Both [`synthesize_phrases_batch`](video_templates/core/voiceover.py) and [`generate_voiceover`](video_templates/core/voiceover.py) set these environment defaults automatically when spawning the TTS worker subprocess.
- **Line Endings**: `.gitattributes` enforces `*.py text eol=lf`. Keep all Python and markdown files formatted with `LF` (`\n`) line endings.

---

## 3. Essential Commands

### Validation, Story Planning & Footage Cataloging
```powershell
# Validate a recipe (side-effect free; checks paths, schema, editorial contract, and music_rights)
.\.venv-arc\Scripts\python.exe render_template.py --project projects/<recipe>.yaml --validate

# Inspect narrative beat timing, word budget, and hook/payoff alignment
.\.venv-arc\Scripts\python.exe render_template.py --project projects/<recipe>.yaml --plan

# Score and rank raw footage clips + recommend optimal [start..end] windows
.\.venv-arc\Scripts\python.exe render_template.py --project projects/<recipe>.yaml --catalog --catalog-limit 20
.\.venv-arc\Scripts\python.exe render_template.py --footage "raw_footage/<folder>" --catalog --catalog-limit 20
```

### Fast Draft Iteration (`--preview`) & Final Rendering
```powershell
# Fast Draft preview (960x540 or 540x960 @ 18fps, libx264 ultrafast CRF 30, writes *.preview.mp4)
.\.venv-arc\Scripts\python.exe render_template.py --project projects/<recipe>.yaml --preview

# Fast Draft preview with cloned voiceover + kinetic ASS subtitles (populates VoiceoverCache)
.\.venv-arc\Scripts\python.exe render_template.py --project projects/<recipe>.yaml --preview --preview-voiceover

# Full HD Final Master (1920x1080 or 1080x1920 @ 24fps + 12-frame QC contact sheet)
.\.venv-arc\Scripts\python.exe render_template.py --project projects/<recipe>.yaml

# Automated Lightroom-style batch photo upgrade + 4:5 Instagram/LinkedIn carousel generator
.\.venv-arc\Scripts\python.exe render_template.py --footage "raw_footage/<folder>" --enhance-photos --grade maritime_film --carousel-style gallery_matte
```

### Testing & Linting
```powershell
# Run unit test suite (100+ tests)
.\.venv-arc\Scripts\python.exe -m pytest -q

# Run unit + synthetic FFmpeg render smoke tests
$env:VIDEOFY_RUN_RENDER_TESTS='1'; .\.venv-arc\Scripts\python.exe -m pytest -q

# Run Ruff linter
.\.venv-arc\Scripts\python.exe -m ruff check video_templates render_template.py tests
```

---

## 4. Codebase Architecture

### Entry Points & Scripts
- [`render_template.py`](render_template.py): Primary CLI entry point, declarative recipe runner (`render_project`), atomic staging transaction wrapper (`run_render_transaction`), and ad-hoc CLI flag dispatcher.
- [`scripts/render_arc.ps1`](scripts/render_arc.ps1): PowerShell wrapper that runs [`scripts/check_arc.py`](scripts/check_arc.py) hardware preflight before invoking `render_template.py --accel qsv`.
- [`scripts/local_production.py`](scripts/local_production.py): End-to-end production gate runner (renders, verifies codec/audio streams, and drives NLE finishing packages).

### Preset Engines (`video_templates/presets/`)
All presets support `SegmentCache`, `VoiceoverCache`, `--preview`, curated `shots`, and layered audio:
1. [`cinematic_landscape.py`](video_templates/presets/cinematic_landscape.py): Flagship `16:9` (`1920x1080`) or `9:16` (`1080x1920`) narrative preset with audio-driven shot duration expansion, letterbox captions, J/L-cut native audio mixing, and word-highlighted kinetic ASS subtitles.
2. [`cinematic_portrait_reel.py`](video_templates/presets/cinematic_portrait_reel.py): `9:16` vertical reel engine delegating to `cinematic_landscape` with `aspect="9:16"` and smart vertical framing.
3. [`insta_catchy_reel.py`](video_templates/presets/insta_catchy_reel.py): `9:16` viral travel reel interleaving conformed video clips with animated 3D Polaroid photo cards.
4. [`lifestyle_vlog.py`](video_templates/presets/lifestyle_vlog.py): `9:16` aesthetic daily vlog with warm film grading and editorial lower-thirds.
5. [`fast_cuts_short.py`](video_templates/presets/fast_cuts_short.py): `9:16` high-energy beat-synced montage (`1.5s` default clip cuts, punchy contrast grade).
6. [`photo_trendy_reel.py`](video_templates/presets/photo_trendy_reel.py): `9:16` dynamic photo-dump reel with alternating zoom-in/zoom-out motion and shutter SFX.

### Core Library (`video_templates/core/`)
- [`render_cache.py`](video_templates/core/render_cache.py):
  - `SegmentCache`: Content-addressed MP4 segment cache under `.videofy_cache/segments/<hash[:2]>/<hash>.mp4` keyed by source file `(path, size, mtime_ns)` and all visual conform parameters.
  - `VoiceoverCache`: Content-addressed WAV + Whisper word-timestamp JSON cache under `.videofy_cache/voiceover/<hash[:2]>/<hash>.{wav,json}` keyed by phrase text, reference voice signature, speed, TTS backend, and pronunciations.
- [`voiceover.py`](video_templates/core/voiceover.py), [`speech_enhancer.py`](video_templates/core/speech_enhancer.py), & [`qwen_tts_service.py`](video_templates/core/qwen_tts_service.py):
  - `align_tokens_to_whisper`: Greedy subsequence matching aligning script tokens with Whisper word boundaries; handles hyphenated/compound splits without token shifting or duplicate word bugs.
  - `detect_voice_onset`: Analyzes energy in the first 250ms of audio to lock the initial subtitle timestamp to the exact acoustic start of speech.
  - Applies 6-stage broadcast vocal mastering chain (`BROADCAST_VOCAL_FILTER_CHAIN`).
  - Generates word-by-word gold-highlighted `.ass` subtitles (`generate_kinetic_ass_subtitles`).
- [`audio.py`](video_templates/core/audio.py) & [`native_audio.py`](video_templates/core/native_audio.py):
  - `build_layered_audio_filter`: True 3-layer audio mixer (Layer 1 native camera audio with 80Hz highpass rumble filter and J/L cross-fades; Layer 2 continuous ambient soundscape with unbroken room bed `sfx_floor = sfx_volume * 0.55` preventing silent dropouts; Layer 3 looped regional acoustic music with smooth 450ms ducking release under voiceover; synchronized 2.0s tail fade-out; EBU R128 loudness mastering).
  - `native_audio`: Probes camera audio tracks, applies dynamic gain normalization up to +24 dB, and detects quiet intervals for ambient bed swelling.
- [`conformer.py`](video_templates/core/conformer.py): Probing (`probe_clip_dimensions`, `probe_clip_duration`), `conform_clip`, constant playback `speed` (`0.2..8.0`), and dynamic speed ramping (`SPEED_RAMP_PRESETS`, `fast_in`, smooth ease-outs). Decimates high-framerate sources (`fps=24`) at the head of the FFmpeg filter graph to save compute.
- [`grading.py`](video_templates/core/grading.py) & [`photo_enhancer.py`](video_templates/core/photo_enhancer.py):
  - `grading`: 3D `.cube` LUT loader (`assets/luts/`) + programmatic color-grade presets (`himalayan_cinema`, `maritime_film`, `autumn_halloween`, `warm_cinema`, `christmas_warmth`, `summer_radiance`, `clean_landscape`, `moody_teal_orange`).
  - `photo_enhancer`: Batch Lightroom-style photo enhancements, 4:5/1:1 carousel cards, and Before/After QC sheets.
- [`silence_trim.py`](video_templates/core/silence_trim.py), [`scene_split.py`](video_templates/core/scene_split.py), & [`platform_export.py`](video_templates/core/platform_export.py): Dead-air trimming, visual cut splitting, and multi-platform reframing/export.
- [`project_validation.py`](video_templates/core/project_validation.py), [`story_planner.py`](video_templates/core/story_planner.py), & [`footage_catalog.py`](video_templates/core/footage_catalog.py): `recipe_version: 2` validation, word budgeting, intra-clip `[start..end]` selection, and zero-held-frame verification.

---

## 5. Travel Vlog Production Standard (Mandatory for All Travel Videos)

Every travel video project must follow this **7-Step Travel Vlog Production Blueprint**. Never apply detached third-person academic or dissertation-style editing to travel footage.

```
                       TRAVEL VLOG PRODUCTION WORKFLOW
 ┌─────────────────┐     ┌─────────────────┐     ┌─────────────────┐
 │ 1. Catalog &    │ ──> │ 2. Story Arc &  │ ──> │ 3. Color Grade  │
 │    Curation     │     │    Narration    │     │    & Matching   │
 └─────────────────┘     └─────────────────┘     └─────────────────┘
                                                           │
 ┌─────────────────┐     ┌─────────────────┐              ▼
 │ 6. Audio Design │ <── │ 5. Voice Clone  │ <── ┌─────────────────┐
 │    & Mastering  │     │    & Subtitles  │     │ 4. Dynamic Cuts │
 └─────────────────┘     └─────────────────┘     │    & Pacing     │
          │                                      └─────────────────┘
          ▼
 ┌─────────────────┐
 │ 7. QC & Export  │
 └─────────────────┘
```

### Step 1: Strict Footage Isolation & Window Micro-Trimming
1. **Folder Separation (Never Mix Streams)**:
   - **Landscape clips (`16:9`)**: Source strictly from the designated landscape directory (e.g. `landscape/` or `raw_footage/<folder>/landscape/`).
   - **Portrait clips (`9:16`)**: Source strictly from the designated portrait directory (e.g. `portrait/` or `raw_footage/<folder>/portrait/`).
   - **Deliverables**: Write strictly to the designated output folder (e.g. `output/` or `edit/`). Never mix aspect ratios or cross-contaminate folders.
2. **Micro-Trimming (`3–8s` Peak Windows)**:
   - Inspect every raw clip with `--catalog` or `select_best_window`. Trim out camera shake, gimbal adjustments, autofocus hunting, and dead moments.
   - Every shot must use a curated `[start..end]` window where the camera movement is intentional and stable.
3. **A-Roll & B-Roll Hierarchy**:
   - **A-Roll**: Key narrative anchor moments (reaching a landmark, viewpoint arrival, focal experiences).
   - **B-Roll**: Sensory cutaways (flowing river, mountain road passing, swirling mist, wheels turning, local street food, prayer flags).

### Step 2: First-Person Personal Diary Storytelling & Scripting
1. **First-Person Authentic Voice**:
   - Always write in the **first person (*"I"*, *"we"*)**.
   - Anchor the story in personal lived experience: specific dates, weather, altitude, physical sensations, and spontaneous realizations.
   - **Strictly Prohibited**: Detached 3rd-person travel brochure narrator tone, academic thesis language, or generic Wikipedia facts.
2. **4-Act Travel Vlog Narrative Arc**:
   - **Act I: The Hook & Departure (0–6s)**: Immediate visual grab + punchy spoken hook (`<18` words). Establish where we are heading and why.
   - **Act II: The Journey & Texture (7–40s)**: Road atmosphere, transit motion, tactile sounds, local roadside stops.
   - **Act III: Sensory & Atmospheric Shift (40–75s)**: Transition in elevation, light (twilight/golden hour), weather (rain/fog/snow), or energy.
   - **Act IV: Payoff & Personal Reflection (75–95s)**: The destination reached, reflective realization, emotional lingering thought.
3. **Word Budgeting & Breathing Room**:
   - Keep spoken lines to **12–18 words per shot** (`voiceover_speed: 0.92–0.94`).
   - Leave 1.0s–1.5s of clean breathing space per shot so the footage and sound design breathe between narration lines.

### Step 3: Natural Color Correction & Cross-Clip Matching
1. **Exposure & Dynamic Range Normalization**:
   - Tame clipped skies and highlights; gently lift shadows to recover mid-tone detail without washing out blacks.
2. **Natural, Balanced Saturation**:
   - Eliminate harsh digital saturation, artificial magenta casts, or neon greens. Keep skin tones, foliage, and sky naturally balanced.
3. **Cohesive Geography-Matched Film Grade**:
   - Apply a unified tone grade across all clips so action-cam, phone, and drone footage intercut seamlessly:
     - **Himalayan / Mountain / Alpine / Mist**: `himalayan_cinema` (cool shadows, lifted blacks, crisp natural contrast)
     - **Golden Hour / Autumn / Historic Market Towns**: `autumn_halloween` or `warm_cinema`
     - **Coastal / Seafront / Harbor**: `maritime_film`
     - **Lush Valley / Riverbank / Summer Greenery**: `summer_radiance`
     - **Transit / Night Drive / Moody Urban**: `moody_teal_orange` or `interstellar`
   - Pair with `lut: "JD_DLOG_M_CONVERSION_0.CUBE"` **only** for 10-bit log footage; smartphone/Rec.709 clips use `lut: null`.

### Step 4: Production-Level Editorial Cuts & Motion
1. **Speed Ramping on Transit**:
   - Use `speed_ramp: "fast_in"` or dynamic 2-point ramps on driving, railway, walking, or transit shots for energetic momentum.
2. **J-Cuts & L-Cuts (Audio Leads Picture)**:
   - Let location audio lead the visual cut by **0.4s–0.5s** so scene transitions feel fluid, continuous, and organic.
3. **Visual Pacing & Shot Variety**:
   - Alternate between wide establishing vistas and intimate tight details (hands, wheels, steam, signs) to maintain high viewer engagement.
4. **Clean Travel-Diary Typography**:
   - Use minimalist typography: clean location + elevation/date stamps (`DARJEELING // 6,700 FT`).
   - Avoid intrusive borders, heavy banner boxes, or distracting act badges.

### Step 5: Cloned Voiceover & Subtitle Acoustic Synchronization
1. **Zero-Shot Voice Cloning**:
   - Clone the creator's voice via Qwen3-TTS using `conversational` archetype calibrated to a relaxed `0.92–0.94x` cadence.
   - Use inline `[[phonetic]]` overrides for regional place names and `[pause 350ms]` tags for natural human cadence.
2. **Acoustic Word Alignment (Whisper)**:
   - Token boundaries must be aligned using `align_tokens_to_whisper` and anchored to acoustic voice onset (`detect_voice_onset`).
   - **Zero Tolerance for**: Subtitle drift, out-of-sync audio/text, or duplicated words caused by token-splitting.
3. **Kinetic Gold Subtitles**:
   - Render readable, modern subtitle clauses with active word-by-word gold (`&H0045D1FD&`) highlighting.

### Step 6: Multi-Track Soundscape & Mastering (Zero Silent Gaps Rule)
Audio must **never drop to dead silence** at any point in the video:
1. **Layer 1 (Native Camera Audio)**:
   - Extract authentic location sounds (river roar, engine purr, prayer bells, market chatter), filter with an 80Hz highpass filter to eliminate microphone wind rumble, and normalize to -28 dB.
2. **Layer 2 (Continuous Ambient Soundscape / Room Tone Bed)**:
   - Maintain an unbroken ambient soundscape (mountain wind, alpine birds, rustling trees) running through **100% of the timeline**.
   - Even when speech ducks music, the ambient bed stays audible (`sfx_floor = sfx_volume * 0.55`) ensuring **zero silent dropouts**.
3. **Layer 3 (Regional Acoustic Background Music)**:
   - Feature royalty-free acoustic instrumentation matching the destination culture (e.g. sarod, acoustic guitar, bamboo flute, sitar).
   - Auto-loop background music (`aloop`) to cover the entire timeline duration.
   - Smoothly duck music by ~40% under voiceover with a fast **450ms release** when speech pauses.
4. **Mastering & Tail Fade**:
   - Synchronize audio fade-out with a clean **2.0s tail fade** matching visual fade to black.
   - Master to EBU R128 loudness standards: **-16 LUFS** for 16:9 widescreen, **-14 LUFS** for 9:16 vertical reels.

### Step 7: Automated QC Inspection & Deliverable Export
1. **Automated Silence Detection**:
   - Run FFmpeg `silencedetect` (threshold: -30dB, duration: 0.5s) to guarantee **zero silent gaps**.
2. **12-Frame Visual QC Sheet**:
   - Generate a 12-frame contact sheet verifying color consistency, subtitle framing, and letterboxing across the narrative arc.
3. **Deliverable Verification**:
   - Verify resolution (`1920x1080` or `1080x1920`), 24fps, audio/video stream integrity, and atomic delivery to the target output directory.

---

## 6. Social Media Target Platforms & Distribution Matrix

| Platform | Target Format & Aspect | Target Duration | Travel Vlog Strategy |
| :--- | :--- | :--- | :--- |
| **YouTube** *(Primary Landscape Master)* | `16:9` Full HD (`1920x1080` @ `24fps`)<br>`cinematic_landscape` | `80s–120s` | Widescreen travel diary. Rewards searchable destinations, rich multi-track soundscapes, and high completion rates on personal micro-documentaries. |
| **Instagram Reels & TikTok** *(Primary Vertical Master)* | `9:16` Portrait (`1080x1920` @ `24fps`)<br>`cinematic_portrait_reel` | `45s–75s` | High-energy personal travel reel. Sourced strictly from vertical `portrait/` footage; kinetic subtitles and punchy audio hooks drive watch-time and shares. |
| **YouTube Shorts** *(Discovery Channel)* | `9:16` Portrait (`1080x1920` @ `24fps`)<br>`cinematic_portrait_reel` | `45s–60s` | Fast-paced highlight cut pointing viewers to the full widescreen travel story on the main channel. |
| **LinkedIn** *(Personal Milestone / Creator Journey)* | `16:9` Full HD (`1920x1080`) with kinetic ASS subtitles | `60s–90s` | Reflections on solo travel, endurance, cultural perspective, and creative storytelling; burned-in kinetic subtitles capture silent feeds. |

---

## 7. Declarative Travel Vlog `recipe_version: 2` YAML Template

```yaml
recipe_version: 2
name: "Destination — First-Person Travel Story"
description: "A first-person travel diary capturing the road journey, local atmosphere, and reflections."
preset: "cinematic_landscape"
aspect: "16:9" # Use "9:16" with preset: cinematic_portrait_reel for vertical reels
black_bars: true

editorial:
  audience:
    primary: "Travel and adventure seekers"
    awareness: "cold"
  content_pillar: "reflective_local_travel"
  viewer_promise: "Experience the sights, sounds, and personal atmosphere of the road to Destination."
  hook:
    primary: "Opening personal hook sentence (<18 words) introducing the journey."
    alternatives:
      - "Alternative hook 1"
  payoff: "Closing personal realization and lingering takeaway."
  viewer_value:
    type: "emotional_insight"
    takeaway: "The real destination isn't the map coordinate; it's the rhythm of the road."
  target_duration_seconds: 90

footage_dir: "F:/TravelProject/Videos/landscape" # Strictly isolated folder
output_file: "F:/TravelProject/Videos/output/destination_landscape.mp4"
qc_file: "F:/TravelProject/Videos/output/qc_sheet_destination_landscape.png"

grade: "himalayan_cinema" # himalayan_cinema | autumn_halloween | maritime_film | warm_cinema | summer_radiance | clean_landscape
lut: null # Set to "JD_DLOG_M_CONVERSION_0.CUBE" for 10-bit D-Log M drone footage; null for smartphone

voice_sample: "conversational"
voiceover_speed: 0.93

# Continuous 3-Layer Audio Design
music: "regional_acoustic_journey.mp3" # Layer 3: Regional acoustic music
sfx: "mountain_wind_ambient_loop.mp3"  # Layer 2: Continuous ambient soundscape room bed (ZERO silent dropouts)
native_audio: true                     # Layer 1: Filtered camera audio with J/L cross-fades
music_rights:
  asset: "regional_acoustic_journey.mp3"
  license_type: "royalty_free_documented"
  commercial_use: true
  evidence: "assets/audio/AUDIO_LICENSES.md#regional-travel-catalog"
max_duration: 95.0

title: "DESTINATION"
subtitle: "A Personal Journey // State or Country 📍"
outro_title: "WHERE NEXT?"
outro_subtitle: "Follow the journey • @tamoghna.travels"
handle: "@tamoghna.travels"

shots:
  - file: "MVI_001.MP4"
    start: 2.0
    end: 8.5
    speed_ramp: "fast_in" # Dynamic speed ramp for movement shots
    caption: "DEPARTURE // 6:30 AM"
    voiceover: "We left before sunrise, watching the morning mist cling to the hillside."

  - file: "MVI_002.MP4"
    start: 1.5
    end: 7.0
    caption: "THE MOUNTAIN PASS"
    voiceover: "At every hairpin turn, the air grew thinner and noticeably colder."
```

---

## 8. Engineering Invariants (Strict System Rules)

1. **Zero Silent Gaps Invariant**: Audio must never drop to complete silence. Layer 2 ambient room tone (`sfx_floor`) and background music must cover 100% of the timeline duration, backed by automated `silencedetect` verification.
2. **Strict Folder & Aspect Separation**: Never mix landscape and portrait footage. Landscape sources go to 16:9 (`1920x1080`); portrait sources go to 9:16 (`1080x1920`). Output deliverables and QC sheets must write strictly to the specified `output/` directory.
3. **First-Person Narrative Invariant**: Travel narration must always be written in the first person (*"I"*, *"we"*), grounded in personal experience, sensory details, and real moments. Never generate third-person academic or dissertation-style scripts for travel footage.
4. **Whisper Token Alignment Invariant**: Always use `align_tokens_to_whisper` and `detect_voice_onset` to ensure subtitles match acoustic voice onset with zero drift and zero duplicate words.
5. **Zero Held-Frame Rule**: Run `render_template.py --project <recipe.yaml> --validate --plan` before every render. Every shot's `[start..end]` source window must be at least as long as its spoken narration plus lead/tail padding (`spoken_seconds + 1.2s`) and within physical clip duration.
6. **Pre-Screen Orientation & Framing**: Before curating a `shots` list, inspect clip dimensions/thumbnails so rotated handheld clips are excluded or reframed.
7. **Atomic Staging Transactions**: Deliverables and cached segments must be written to temporary `.partial.mp4` files and promoted via atomic replacement with retry handling (`_safe_replace`) to protect against Windows filesystem lock delays.
8. **Subprocess Safety**: Never use `shell=True`; pass argument lists to `subprocess.run` and specify `encoding="utf-8"` when capturing text output on Windows.
