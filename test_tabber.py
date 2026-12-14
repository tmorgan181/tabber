import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

import tabber


class GuitarTuningTests(unittest.TestCase):
    def test_preset_and_custom_tunings(self):
        self.assertEqual(tabber.parse_guitar_tuning("standard"), [40, 45, 50, 55, 59, 64])
        self.assertEqual(tabber.parse_guitar_tuning("drop_d"), [38, 45, 50, 55, 59, 64])
        self.assertEqual(
            tabber.parse_guitar_tuning("D2,A2,D3,G3,B3,E4"),
            [38, 45, 50, 55, 59, 64],
        )
        with self.assertRaisesRegex(ValueError, "ascend"):
            tabber.parse_guitar_tuning("E2,D2,D3,G3,B3,E4")

    def test_drop_d_positions_low_d_and_preserves_repeated_short_notes(self):
        notes = [(0.0, 0.06, 38, 0.9), (0.10, 0.16, 38, 0.8)]
        with patch.object(tabber, "transcribe", return_value=notes):
            result = tabber.run_tracks(
                [("Guitar", "guitar", "unused.wav")],
                guitar_tuning="drop_d",
                short_notes=True,
            )

        track = result["Guitar"]
        self.assertEqual(track["note_count"], 2)
        self.assertEqual(track["tuning"], [38, 45, 50, 55, 59, 64])
        self.assertEqual((track["notes"][0]["string"], track["notes"][0]["fret"]), (0, 0))

    def test_basic_pitch_limits_follow_short_note_setting_and_tuning(self):
        observed = []

        def predict(*args, **kwargs):
            observed.append((kwargs["minimum_note_length"], kwargs["minimum_frequency"]))
            return None, None, []

        basic_pitch = types.ModuleType("basic_pitch")
        basic_pitch.ICASSP_2022_MODEL_PATH = "unused-model"
        inference = types.ModuleType("basic_pitch.inference")
        inference.predict = predict

        with patch.dict(sys.modules, {"basic_pitch": basic_pitch, "basic_pitch.inference": inference}):
            tabber.transcribe(Path("unused.wav"), "guitar", short_notes=False)
            tabber.transcribe(Path("unused.wav"), "guitar", short_notes=True, guitar_tuning="standard")
            tabber.transcribe(Path("unused.wav"), "guitar", short_notes=True, guitar_tuning="drop_d")

        self.assertEqual(observed[0][0], 80)
        self.assertEqual(observed[1][0], 45)
        self.assertEqual(observed[1][1], 75)
        self.assertEqual(observed[2][0], 45)
        self.assertLess(observed[2][1], 73.5)


if __name__ == "__main__":
    unittest.main()
