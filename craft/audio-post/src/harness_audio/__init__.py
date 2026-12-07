"""Shared broadcast audio DSP, verification, slicing, auditing, and recording primitives."""

from .dsp import (
    SR,
    VOCAL_PRESETS,
    MasterTargetError,
    active_rms,
    apply_score_ducking,
    apply_studio_er,
    band_limit_score,
    bandpass,
    compute_lookahead_ducking,
    fade_edges,
    linear_master_24bit,
    load_audio_f64,
    measure_lufs,
    polish_vocal,
    synthesize_room_tone,
    write_wav_24bit,
    write_wav_f32,
)
from .slicer import HotCutError, PhraseAlignmentError, assert_cold_cut, calibrate_clips, slice_phrases
from .verify import verify_audio

__all__ = [
    "SR",
    "VOCAL_PRESETS",
    "HotCutError",
    "MasterTargetError",
    "PhraseAlignmentError",
    "active_rms",
    "apply_score_ducking",
    "apply_studio_er",
    "assert_cold_cut",
    "band_limit_score",
    "bandpass",
    "calibrate_clips",
    "compute_lookahead_ducking",
    "fade_edges",
    "linear_master_24bit",
    "load_audio_f64",
    "measure_lufs",
    "polish_vocal",
    "slice_phrases",
    "synthesize_room_tone",
    "verify_audio",
    "write_wav_24bit",
    "write_wav_f32",
]
