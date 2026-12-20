"""Built-in EQ presets."""

# 10-band graphic EQ for the headset (centre frequencies in Hz).
HEADSET_FREQS = [32, 64, 125, 250, 500, 1000, 2000, 4000, 8000, 16000]
HEADSET_Q = 1.41  # roughly one octave per band

HEADSET_PRESETS = {
    "Flat":          [0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
    "Bass Boost":    [6, 5, 4, 2, 0, 0, 0, 0, 0, 0],
    "FPS Footsteps": [-4, -3, -2, -1, 0, 2, 4, 5, 3, 0],
    "Music":         [4, 3, 1, 0, -1, -1, 0, 2, 3, 3],
    "Movie":         [4, 3, 2, 0, 0, 1, 2, 2, 1, 0],
    "Voice Clarity": [-3, -2, -1, 0, 2, 3, 3, 2, 0, -1],
    "Treble Boost":  [0, 0, 0, 0, 0, 1, 2, 4, 5, 5],
}

# 3-band voice EQ for the mic: (low shelf, presence, air) in dB.
MIC_EQ = {
    "low":  {"freq": 150,  "q": 0.7},   # bq_lowshelf
    "mid":  {"freq": 3000, "q": 1.0},   # bq_peaking (presence)
    "high": {"freq": 9000, "q": 0.7},   # bq_highshelf (air)
}

MIC_PRESETS = {
    "Flat":      (0, 0, 0),
    "Broadcast": (3, 3, 2),
    "Warm":      (4, -1, -2),
    "Bright":    (-2, 3, 4),
    "Podcast":   (2, 2, 1),
    "Clear":     (-3, 4, 2),
}
