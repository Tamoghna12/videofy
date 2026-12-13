"""Lazy public API for Videofy's reusable rendering components."""

from importlib import import_module


_EXPORTS = {
    "conform_clip": ("conformer", "conform_clip"),
    "create_polaroid_card": ("polaroids", "create_polaroid_card"),
    "render_photo_motion_segment": ("polaroids", "render_photo_motion_segment"),
    "get_color_filter": ("grading", "get_color_filter"),
    "resolve_lut": ("grading", "resolve_lut"),
    "build_timeline_overlays": ("overlays", "build_timeline_overlays"),
    "clean_text": ("overlays", "clean_text"),
    "resolve_audio": ("audio", "resolve_audio"),
    "build_audio_filter": ("audio", "build_audio_filter"),
    "generate_contact_sheet": ("qc", "generate_contact_sheet"),
    "detect_hardware_encoder": ("accel", "detect_hardware_encoder"),
    "get_encoder_args": ("accel", "get_encoder_args"),
    "get_hardware_info": ("accel", "get_hardware_info"),
    "detect_beats": ("beat_sync", "detect_beats"),
    "snap_timeline_to_beats": ("beat_sync", "snap_timeline_to_beats"),
    "calculate_smart_crop": ("smart_crop", "calculate_smart_crop"),
    "get_crop_filter_expression": ("smart_crop", "get_crop_filter_expression"),
    "SegmentCache": ("render_cache", "SegmentCache"),
    "VoiceoverCache": ("render_cache", "VoiceoverCache"),
    "segment_cache_key": ("render_cache", "segment_cache_key"),
    "voiceover_cache_key": ("render_cache", "voiceover_cache_key"),
    "preview_encoder_args": ("render_cache", "preview_encoder_args"),
    "ClipWindow": ("footage_catalog", "ClipWindow"),
    "select_best_window": ("footage_catalog", "select_best_window"),
    "is_auto_window_shot": ("footage_catalog", "is_auto_window_shot"),
    "SPEED_RAMP_PRESETS": ("conformer", "SPEED_RAMP_PRESETS"),
    "normalize_speed_ramp": ("conformer", "normalize_speed_ramp"),
    "resolve_shot_speed": ("conformer", "resolve_shot_speed"),
    "build_speed_filter": ("conformer", "build_speed_filter"),
    "normalize_silence_trim_config": ("silence_trim", "normalize_silence_trim_config"),
    "detect_silence_intervals": ("silence_trim", "detect_silence_intervals"),
    "trim_clip_silence": ("silence_trim", "trim_clip_silence"),
    "normalize_scene_split_config": ("scene_split", "normalize_scene_split_config"),
    "detect_scenes": ("scene_split", "detect_scenes"),
    "expand_shots_with_scenes": ("scene_split", "expand_shots_with_scenes"),
    "PLATFORM_PROFILES": ("platform_export", "PLATFORM_PROFILES"),
    "resolve_platform_profile": ("platform_export", "resolve_platform_profile"),
    "normalize_platform_export_config": ("platform_export", "normalize_platform_export_config"),
    "export_for_platform": ("platform_export", "export_for_platform"),
    "run_platform_exports": ("platform_export", "run_platform_exports"),
    "PhotoMetrics": ("photo_enhancer", "PhotoMetrics"),
    "PhotoCullDecision": ("photo_enhancer", "PhotoCullDecision"),
    "AutoToneAdjustments": ("photo_enhancer", "AutoToneAdjustments"),
    "SCENE_CATEGORY_PROFILES": ("photo_enhancer", "SCENE_CATEGORY_PROFILES"),
    "compute_dhash": ("photo_enhancer", "compute_dhash"),
    "hamming_distance": ("photo_enhancer", "hamming_distance"),
    "classify_photo_scene": ("photo_enhancer", "classify_photo_scene"),
    "cull_photo_collection": ("photo_enhancer", "cull_photo_collection"),
    "analyze_photo_metrics": ("photo_enhancer", "analyze_photo_metrics"),
    "compute_auto_tone_adjustments": ("photo_enhancer", "compute_auto_tone_adjustments"),
    "apply_auto_tone_pil": ("photo_enhancer", "apply_auto_tone_pil"),
    "enhance_photo": ("photo_enhancer", "enhance_photo"),
    "render_carousel_slide": ("photo_enhancer", "render_carousel_slide"),
    "render_carousel_cover_slide": ("photo_enhancer", "render_carousel_cover_slide"),
    "extract_hero_stills_from_videos": ("photo_enhancer", "extract_hero_stills_from_videos"),
    "generate_before_after_sheet": ("photo_enhancer", "generate_before_after_sheet"),
    "enhance_photo_collection": ("photo_enhancer", "enhance_photo_collection"),
    "categorize_and_enhance_photos": ("photo_enhancer", "categorize_and_enhance_photos"),
    "analyze_audio_track": ("audio_qc", "analyze_audio_track"),
    "critique_audio_mix": ("audio_qc", "critique_audio_mix"),
    "generate_audio_qc_sheet": ("audio_qc", "generate_audio_qc_sheet"),
    "audit_media_audio": ("audio_qc", "audit_media_audio"),
    "analyze_sfx_clip": ("sfx_cues", "analyze_sfx_clip"),
    "compute_cue_start_time": ("sfx_cues", "compute_cue_start_time"),
    "render_sfx_cue_track": ("sfx_cues", "render_sfx_cue_track"),
    "build_automatic_shot_cues": ("sfx_cues", "build_automatic_shot_cues"),
    "search_openverse_audio": ("openverse_audio", "search_openverse_audio"),
    "rank_openverse_candidates": ("openverse_audio", "rank_openverse_candidates"),
    "fetch_verified_openverse_audio": ("openverse_audio", "fetch_verified_openverse_audio"),
}

__all__ = list(_EXPORTS)


def __getattr__(name):
    if name not in _EXPORTS:
        raise AttributeError(name)
    module_name, attribute = _EXPORTS[name]
    value = getattr(import_module(f"{__name__}.{module_name}"), attribute)
    globals()[name] = value
    return value
