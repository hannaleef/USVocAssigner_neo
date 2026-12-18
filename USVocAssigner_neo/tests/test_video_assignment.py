import unittest

import pandas as pd

from video.track_data import with_reviewed_poses
from voc_assign.voc_assign import _find_tracked_pair


class VideoAssignmentTests(unittest.TestCase):
    mapping = {"upper": "A", "lower": "B"}

    def track(self, frame, key, x, y):
        return dict(frame_idx=frame, time_video_s=frame/30, track_id=key,
                    nose_x=x, nose_y=y, torso_x=x+2, torso_y=y+4)

    def pair(self, rows):
        table = pd.DataFrame(rows).sort_values("time_video_s")
        return _find_tracked_pair(table, table.time_video_s.to_numpy(), 1.0,
                                  self.mapping, ("A", "B"), True)

    def test_nearest_complete_same_frame_within_tolerance(self):
        a = self.track(30, "upper", 10, 15)
        b = self.track(31, "lower", 25, 32)
        self.assertIsNone(self.pair([a, b])[0])
        pair, note = self.pair([a, b, self.track(31, "upper", 11, 15)])
        self.assertIsNotNone(pair)
        self.assertIn("frame=31;", note)
        self.assertIsNone(self.pair([self.track(32, "upper", 1, 5),
                                     self.track(32, "lower", 6, 4)])[0])

    def test_ambiguous_identity_is_rejected(self):
        a = self.track(30, "upper", 10, 15)
        b = self.track(30, "lower", 25, 32)
        self.assertIsNone(self.pair([a, a, b])[0])

    def test_review_is_scoped_to_frame_video_fps_and_mapped_subject(self):
        tracks = pd.DataFrame([self.track(30, "upper", 8, 10), self.track(31, "upper", 9, 10)])
        point = dict(self.track(30, "upper", 77, 50), subject_id="A")
        review = dict(video="example.mp4", fps=30, points=[point])
        new = with_reviewed_poses(tracks, review, "example.mp4", self.mapping, 30)
        self.assertEqual(dict(zip(new.frame_idx, new.nose_x)), {30: 77, 31: 9})
        self.assertEqual(tracks.nose_x.tolist(), [8, 9])
        for video, fps, mapping in [("other.mp4", 30, self.mapping),
                                    ("example.mp4", 60, self.mapping),
                                    ("example.mp4", 30, {"upper": "B"})]:
            self.assertIs(with_reviewed_poses(tracks, review, video, mapping, fps), tracks)
