import sys
import tempfile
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


class DrumTests(unittest.TestCase):
    HITS = [(0.0, 0.1, 36, 0.9), (0.0, 0.1, 42, 0.8), (0.5, 0.6, 38, 0.9), (0.5, 0.6, 42, 0.8)]

    def test_drum_tab_has_a_row_per_part_of_the_kit(self):
        rows = tabber.drum_tab(self.HITS, 120, 4).split("\n")
        self.assertEqual([r[:3] for r in rows], ["CC|", "HH|", "TM|", "SD|", "BD|"])
        self.assertEqual(rows[1], "HH|x---x-----------|")
        self.assertEqual(rows[3], "SD|----x-----------|".replace("x", "o"))
        self.assertEqual(rows[4], "BD|o---------------|")

    def test_drums_have_no_fretboard_and_keep_every_hit(self):
        with patch.object(tabber, "transcribe", return_value=self.HITS):
            result = tabber.run_tracks([("Drums", "drums", "unused.wav")])
        track = result["Drums"]
        self.assertEqual((track["kind"], track["note_count"]), ("drums", 4))
        self.assertNotIn("tuning", track)
        self.assertIn("BD|", track["output"])

    def test_drums_are_written_to_midi_as_a_drum_track(self):
        import pretty_midi
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "kit.mid"
            tabber.write_midi({"Drums": ("drums", self.HITS)}, out)
            inst = pretty_midi.PrettyMIDI(str(out)).instruments[0]
        self.assertTrue(inst.is_drum)
        self.assertEqual(sorted(n.pitch for n in inst.notes), [36, 38, 42, 42])


class SampleSongTests(unittest.TestCase):
    KEY = "954a142ae529cff91725cb95ca5bae61117f9b481b5db777b8353843d1675e54"

    def test_sample_song_is_added_on_first_run_only(self):
        import app
        with tempfile.TemporaryDirectory() as tmp:
            saved = Path(tmp) / "saved"
            self.assertTrue(app.seed_saved(saved, app.EXAMPLES))
            self.assertTrue((saved / f"{self.KEY}.json").is_file())
            self.assertTrue((saved / f"{self.KEY}.audio" / "0.m4a").is_file())
            (saved / f"{self.KEY}.json").unlink()      # the user deleted it
            self.assertFalse(app.seed_saved(saved, app.EXAMPLES))
            self.assertFalse((saved / f"{self.KEY}.json").exists())

    def test_sample_save_belongs_to_the_sample_recording(self):
        import app
        sample = Path(__file__).with_name("examples") / "sample-guitar.m4a"
        self.assertEqual(app.fingerprint([sample]), self.KEY)   # so opening the file finds this save


if __name__ == "__main__":
    unittest.main()
