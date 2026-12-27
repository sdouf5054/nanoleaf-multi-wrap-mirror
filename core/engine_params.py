"""Parameters passed from the UI to the engine.

EngineParams: immutable snapshot; the engine takes over the latest one before each frame
LayoutParams: mutable, because the engine resets its dirty flag
"""

from dataclasses import dataclass, field
from typing import Tuple


@dataclass(frozen=True)
class EngineParams:
    display_enabled: bool = False
    audio_enabled: bool = False
    media_color_enabled: bool = False  # only has an effect together with display_enabled

    master_brightness: float = 1.0    # 0-1

    smoothing_factor: float = 0.5     # 0 = off
    mirror_n_zones: int = -1          # -1 = per LED
    color_extract_mode: str = "average"  # "average" | "distinctive"
    ignore_black_bars: bool = True    # around films; see black_bars.py

    rainbow: bool = True
    base_color: Tuple[int, int, int] = (255, 0, 80)
    color_effect: str = "static"      # also "gradient_cw", "gradient_ccw", "rainbow_time"; "flowing" while mirroring
    gradient_speed: float = 1.0       # factor
    gradient_hue_range: float = 0.08  # hue shift 0-0.25
    gradient_sv_range: float = 0.5    # 0-1

    audio_mode: str = "pulse"         # pulse, spectrum, bass_detail, wave, dynamic, flowing
    min_brightness: float = 0.02      # 0-1, level without sound
    min_brightness_mode: str = "remap"  # "floor" | "remap"; see audio_render.py
    bass_sensitivity: float = 1.0
    mid_sensitivity: float = 1.0
    high_sensitivity: float = 1.0
    attack: float = 0.5
    release: float = 0.1
    input_smoothing: float = 0.3
    zone_weights: Tuple[int, int, int] = (33, 33, 34)

    wave_speed: float = 1.4

    flowing_interval: float = 3.0     # seconds between palette updates
    flowing_speed: float = 0.08       # perimeters per second
    flowing_glitter: float = 0.0      # 0-1

    media_source_override: str = "auto"  # "auto" | "media" | "mirror"
    media_decision_toggle_count: int = 0  # every change flips the automatic decision

    @property
    def brightness(self) -> float:
        return self.master_brightness

    @property
    def smoothing_enabled(self) -> bool:
        return self.smoothing_factor > 0.0

    @property
    def n_zones(self) -> int:
        return self.mirror_n_zones

    @property
    def use_media_frame(self) -> bool:
        return self.display_enabled and self.media_color_enabled


@dataclass
class LayoutParams:
    """Only accessed while holding BaseEngine._layout_lock."""
    decay_radius: float = 0.3
    parallel_penalty: float = 5.0
    decay_per_side: dict = field(default_factory=dict)
    penalty_per_side: dict = field(default_factory=dict)
    dirty: bool = False
