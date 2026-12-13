"""
storytelling.py - Narrative Concept Dictionary & Story Arc Engine
Provides structured storytelling frameworks, 3-second viral hooks, emotional arcs,
and audio-visual pairing rules tailored for PhD travel vlogs and video essays.
"""

from pathlib import Path
from typing import Dict, Any, List, Optional

NARRATIVE_CONCEPTS: Dict[str, Dict[str, Any]] = {
    "academic_burnout_coastal_escape": {
        "id": "academic_burnout_coastal_escape",
        "name": "The Antidote to Abstraction (Why Scientists Need the Sea)",
        "scenario_trigger": "Coastal footage, open horizons, piers, lighthouses, waves, low tide, coastal walks.",
        "core_emotion": "Relief from cognitive overload; escaping intellectual tunnel-vision; finding grounding in vast physical boundaries.",
        "hook_templates": [
            "When you spend 60 hours a week behind a screen solving abstract problems, your mind shrinks to the width of a monitor.",
            "Nobody tells you that the hardest part of research isn't the complex theory... it's learning how to escape it.",
            "Sometimes the only way to solve an intractable intellectual puzzle is to walk until the land literally runs out."
        ],
        "narrative_arc": [
            {"beat": "1. The Confession (0-15s)", "goal": "Acknowledge the weight of academic pressure and screen fatigue."},
            {"beat": "2. The Physical Threshold (15-35s)", "goal": "Arrive at the water; contrast digital rush with the ancient rhythm of the tide."},
            {"beat": "3. The Observation (35-55s)", "goal": "Focus on an enduring physical detail (granite pier, pilot boat, breaking wave)."},
            {"beat": "4. The Grounded Return (55-75s)", "goal": "Return with mental clarity; the realization that endurance is built slowly."}
        ],
        "recommended_tone": "Intimate, quiet, unhurried, contemplative scholar voice.",
        "voice_speed": 0.90,
        "voice_profile_tag": "contemplative",
        "recommended_music": ["solas_jamie_duffy.mp3", "experience_einaudi.mp3", "debussy_reverie.mp3"],
        "recommended_sfx": ["ocean_waves_crashing.mp3"],
        "recommended_grade": "maritime_film",
        "aspect_preference": "16:9",
        "black_bars": True,
        "matching_footage_dirs": ["canterbury_to_ramsgate", "folkstone_town", "canterbery_city_to_whitstable"]
    },

    "migration_culture_shock_diaspora": {
        "id": "migration_culture_shock_diaspora",
        "name": "The 5,000-Mile Silence (Migration & The Scholar's Suitcase)",
        "scenario_trigger": "Airport terminals, international transit, train rides, arrival in unfamiliar English towns, brick streets.",
        "core_emotion": "Displacement, cultural contrast, solitude, courage, the bittersweet reality of starting over abroad.",
        "hook_templates": [
            "Nobody prepares you for the silence when you move 5,000 miles across the globe for a doctorate... and your entire life fits into two suitcases.",
            "Coming from Kolkata, silence always felt like an emptiness. In this rainy English town, I learned silence is a presence.",
            "Leaving home doesn't just mean changing your address. It means discovering who you are when nobody from your past is in the room."
        ],
        "narrative_arc": [
            {"beat": "1. The Departure (0-15s)", "goal": "Packing, transit, crossing continents, leaving the warmth of familiar chaos."},
            {"beat": "2. The Arrival (15-35s)", "goal": "Stepping onto quiet damp pavements, unfamiliar lampposts, cold air."},
            {"beat": "3. The Cultural Contrast (35-55s)", "goal": "Comparing sensory memories of home with the austere calm of England."},
            {"beat": "4. The New Equilibrium (55-75s)", "goal": "Claiming the quiet; recognizing that solitude is where deep thinking is born."}
        ],
        "recommended_tone": "Earnest, vulnerable, reflective, personal.",
        "voice_speed": 0.92,
        "voice_profile_tag": "earnest",
        "recommended_music": ["experience_einaudi.mp3", "interstellar_cornfield_chase.mp3", "bach_cello_suite_no1_prelude.mp3"],
        "recommended_sfx": ["train_rolling_ambience.mp3", "gentle_rain_ambience.mp3"],
        "recommended_grade": "moody_contrast",
        "aspect_preference": "9:16",
        "black_bars": True,
        "matching_footage_dirs": ["kolkata_to_lboro", "lboro_town_walks"]
    },

    "solo_sunday_everyday_solitude": {
        "id": "solo_sunday_everyday_solitude",
        "name": "The Art of Solo Sundays (Small-Town Life in Britain)",
        "scenario_trigger": "Ordinary town walks, market squares, brick alleyways, cafe stops, grocery runs, autumn foliage, quiet parks.",
        "core_emotion": "Self-sufficiency, peaceful solitude, observant mindfulness, finding wonder in ordinary domestic moments.",
        "hook_templates": [
            "There is a quiet art to spending a Sunday completely alone in an English market town.",
            "When you live alone in a foreign country, your weekly walk to the market becomes your sacred ritual.",
            "Most people dread quiet days. As a researcher, I live for the hours where nothing is expected of me."
        ],
        "narrative_arc": [
            {"beat": "1. The Morning Stillness (0-15s)", "goal": "Stepping outside into crisp air; empty streets before the town awakens."},
            {"beat": "2. The Sensory Anchor (15-35s)", "goal": "A warm coffee cup, autumn leaves on brick, observing stallholders setting up."},
            {"beat": "3. The Observer's Mind (35-55s)", "goal": "Watching strangers navigate their lives; feeling part of humanity without needing to speak."},
            {"beat": "4. Contentment (55-75s)", "goal": "Returning to your quiet desk with renewed warmth and self-reliance."}
        ],
        "recommended_tone": "Warm, conversational, observant, gentle companion voice.",
        "voice_speed": 0.94,
        "voice_profile_tag": "conversational",
        "recommended_music": ["satie_gymnopedie_no1.mp3", "debussy_arabesque_no1.mp3", "happy_summer.mp3"],
        "recommended_sfx": ["forest_birds_wind.mp3", "gentle_rain_ambience.mp3"],
        "recommended_grade": "clean_landscape",
        "aspect_preference": "9:16",
        "black_bars": True,
        "matching_footage_dirs": ["lboro_town_walks", "canterbury_town_westgate_gardens"]
    },

    "ancient_stone_vs_modern_pressure": {
        "id": "ancient_stone_vs_modern_pressure",
        "name": "The Living Archive (900-Year-Old Stone vs Modern Urgency)",
        "scenario_trigger": "Medieval architecture, cathedral spires, ancient town walls, timber-framed pubs, cobblestones, centuries-old gates.",
        "core_emotion": "Perspective shift; putting modern anxiety, publishing deadlines, and career fear into historical scale.",
        "hook_templates": [
            "Whenever I feel crushed by deadlines and academic anxiety, I take a walk past this 900-year-old stone wall.",
            "I spent four years studying modern algorithms. A medieval timber tavern taught me more about endurance.",
            "Look at these cobblestones. Wars, plagues, empires, and generations walked right here. Your current panic is tiny in comparison."
        ],
        "narrative_arc": [
            {"beat": "1. The Urgent Mind (0-15s)", "goal": "State the frantic modern worry that feels all-consuming."},
            {"beat": "2. The Ancient Encounter (15-35s)", "goal": "Face the medieval gateway or cathedral wall; feel the cold endurance of stone."},
            {"beat": "3. The Historical Scale (35-55s)", "goal": "Recall how many centuries of storms, fires, and forgotten panics this structure survived."},
            {"beat": "4. Quiet Courage (55-75s)", "goal": "Let modern urgency dissolve into quiet, patient persistence."}
        ],
        "recommended_tone": "Reverent, grounded, measured, resonant academic storyteller.",
        "voice_speed": 0.90,
        "voice_profile_tag": "contemplative",
        "recommended_music": ["bach_cello_suite_no1_prelude.mp3", "solas_jamie_duffy.mp3", "beethoven_pathetique_adagio.mp3"],
        "recommended_sfx": ["church_bells_cathedral.mp3"],
        "recommended_grade": "maritime_film",
        "aspect_preference": "16:9",
        "black_bars": True,
        "matching_footage_dirs": ["canterbury_in_chirstmas", "canterbury_town_westgate_gardens", "folkstone_town"]
    },

    "year_end_threshold_reflection": {
        "id": "year_end_threshold_reflection",
        "name": "The Clifftop Countdown (New Year's Eve on the Edge of England)",
        "scenario_trigger": "Sunset silhouettes, winter twilight, purple/crimson horizons, street lanterns igniting, festive light strings, New Year footage.",
        "core_emotion": "Introspection, releasing a difficult year, standing at a literal and figurative threshold, quiet hope.",
        "hook_templates": [
            "While most of the world was counting down in crowded rooms, I spent the final hours of the year standing alone on a coastal cliff.",
            "There is no better place to say goodbye to an exhausting year than watching the sun drown into the cold North Sea.",
            "Standing between the last light of December and the first dark of January, you realize you don't need resolutions—you just need stillness."
        ],
        "narrative_arc": [
            {"beat": "1. The Boundary Line (0-15s)", "goal": "High clifftops at sunset; looking out over the sea as the final day expires."},
            {"beat": "2. The Surrender of the Past (15-35s)", "goal": "Watching the crimson light fade; letting go of the year's griefs and unfinished work."},
            {"beat": "3. The Guiding Lights (35-55s)", "goal": "Entering the town under golden fairy light canopies; seeing human warmth in the cold."},
            {"beat": "4. The Quiet Threshold (55-75s)", "goal": "Stepping into the New Year grounded, watchful, and deeply grateful."}
        ],
        "recommended_tone": "Poetic, atmospheric, breathless, still.",
        "voice_speed": 0.90,
        "voice_profile_tag": "contemplative",
        "recommended_music": ["experience_einaudi.mp3", "solas_jamie_duffy.mp3", "debussy_clair_de_lune.mp3"],
        "recommended_sfx": ["ocean_waves_crashing.mp3", "gentle_rain_ambience.mp3"],
        "recommended_grade": "maritime_film",
        "aspect_preference": "16:9",
        "black_bars": True,
        "matching_footage_dirs": ["folkstone_town", "canterbury_in_chirstmas"]
    },

    "the_pilgrimage_city_to_sea": {
        "id": "the_pilgrimage_city_to_sea",
        "name": "The Road to the Oyster Coast (Following the Path to Water)",
        "scenario_trigger": "Transitions from inland streets to open countryside lanes, reaching pebble beaches, fishing boats, oyster huts.",
        "core_emotion": "Kinetic freedom, curiosity, the elemental pull humans have toward the ocean, shedding institutional walls.",
        "hook_templates": [
            "There’s an ancient seven-mile path in England that takes you from medieval cathedral bells directly to salty oyster beds.",
            "Whenever the university campus feels like a cage, I follow this road until I can smell salt water.",
            "Why do humans always walk until the land runs out? Maybe because the sea is the only place with no boundaries."
        ],
        "narrative_arc": [
            {"beat": "1. Leaving the Walls (0-15s)", "goal": "Departing city gates; transition from paved streets to country paths."},
            {"beat": "2. The Rhythm of Transit (15-35s)", "goal": "Movement along the trail; rhythm of footsteps and rolling wheels."},
            {"beat": "3. The Coastal Revelation (35-55s)", "goal": "The sudden smell of salt air; gravel beaches, wooden groynes, fishing boats."},
            {"beat": "4. Open Horizon (55-75s)", "goal": "Standing by the tide; the feeling of complete mental expansion."}
        ],
        "recommended_tone": "Adventurous, curious, inspiring, kinetic.",
        "voice_speed": 0.95,
        "voice_profile_tag": "conversational",
        "recommended_music": ["can_you_hear_the_music.mp3", "summer_pop_upbeat.mp3", "future_bass_summer.mp3"],
        "recommended_sfx": ["ocean_waves_crashing.mp3", "forest_birds_wind.mp3"],
        "recommended_grade": "clean_landscape",
        "aspect_preference": "9:16",
        "black_bars": True,
        "matching_footage_dirs": ["canterbery_city_to_whitstable", "canterbury_to_ramsgate"]
    },

    "the_viral_beat_photo_dump": {
        "id": "the_viral_beat_photo_dump",
        "name": "The High-Retention Photo Dump (Moments in Focus)",
        "scenario_trigger": "Still photo collections, high-resolution 4K snapshots, rapid travel highlights.",
        "core_emotion": "Vibrant aesthetic energy, high sensory impact, visual diary of a memorable journey.",
        "hook_templates": [
            "24 hours on the Kent coastline captured in 18 seconds.",
            "What a PhD student's weekend really looks like when they finally close the laptop.",
            "Proof that England is breathtaking if you just catch the right twilight train."
        ],
        "narrative_arc": [
            {"beat": "1. The Hook Shot (0-2s)", "goal": "High-impact visual title card with rapid shutter snap."},
            {"beat": "2. The Journey Unfolds (2-14s)", "goal": "Rapid 0.8s beat-synced cuts with alternating Ken Burns drift and shutter flashes."},
            {"beat": "3. The Climax / Golden Frame (14-18s)", "goal": "Most striking architectural or twilight image holding through beat drop."},
            {"beat": "4. Outro Save Call-to-Action (18-22s)", "goal": "Clear travel inspiration CTA and handle badge."}
        ],
        "recommended_tone": "Music-driven with optional punchy single-line spoken hook.",
        "voice_speed": 1.05,
        "voice_profile_tag": "conversational",
        "recommended_music": ["memory_reboot.mp3", "can_you_hear_the_music.mp3", "cyberpunk_high_speed_overdrive.mp3"],
        "recommended_sfx": ["camera_shutter_snap.mp3", "camera_shutter_burst.mp3"],
        "recommended_grade": "maritime_film",
        "aspect_preference": "9:16",
        "black_bars": False,
        "matching_footage_dirs": ["canterbury_to_ramsgate", "folkstone_town"]
    }
}


def get_concept(scenario_id: str) -> Optional[Dict[str, Any]]:
    """Retrieve a narrative concept framework by ID."""
    return NARRATIVE_CONCEPTS.get(scenario_id.lower().strip())


def list_all_concepts() -> List[Dict[str, Any]]:
    """Return all available storytelling concepts."""
    return list(NARRATIVE_CONCEPTS.values())


def suggest_concepts_for_footage(footage_dir_name: str) -> List[Dict[str, Any]]:
    """Suggest matching narrative concepts based on a raw footage folder name or path."""
    name = Path(footage_dir_name).name.lower()
    matches = []
    for concept in NARRATIVE_CONCEPTS.values():
        for match_dir in concept["matching_footage_dirs"]:
            if match_dir in name or name in match_dir:
                matches.append(concept)
                break
    return matches or list(NARRATIVE_CONCEPTS.values())


def format_concept_card(concept_id: str) -> str:
    """Format a concept into a clean, human-readable terminal/markdown card."""
    c = get_concept(concept_id)
    if not c:
        return f"Unknown concept '{concept_id}'"
    
    bullet_char = "*"
    hooks = "\n".join(f"     {bullet_char} \"{h}\"" for h in c['hook_templates'])
    arc = "\n".join(f"     {b['beat']}: {b['goal']}" for b in c['narrative_arc'])
    
    return f"""
================================================================================
[Concept] {c['name']} (ID: {c['id']})
================================================================================
* Scenario Trigger : {c['scenario_trigger']}
* Core Emotion    : {c['core_emotion']}
* Voice Archetype : {c['voice_profile_tag'].upper()} (speed={c['voice_speed']}x) - {c['recommended_tone']}
* Music Pairings  : {', '.join(c['recommended_music'])}
* Ambience / SFX  : {', '.join(c['recommended_sfx'])}
* Color Grade     : {c['recommended_grade']} | Aspect: {c['aspect_preference']} (Black Bars: {c['black_bars']})

[3-Second Viral Hook Options]
{hooks}

[Narrative Arc]
{arc}
================================================================================
"""
