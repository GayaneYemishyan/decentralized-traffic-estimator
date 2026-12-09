import json
import cv2
import pytest
import numpy as np
from pathlib import Path
from cv_module.replay import analyze_video
from cv_module.validator import validate_metrics

from unittest.mock import patch


from cv_module.replay import replay_video


requires_sample_video = pytest.mark.skipif(
    not Path("videos/traffic.mp4").is_file(),
    reason="Sample video is not available"
)

def test_invalid_video_path():
    with pytest.raises(ValueError, match="Cannot open video"):
        replay_video("nonexistent_video.mp4")

@requires_sample_video
def test_video_replay():
    with patch.object(cv2, "imshow"), \
     patch.object(cv2, "waitKey", return_value=-1), \
     patch.object(cv2, "destroyAllWindows"):

        replay_video("videos/traffic.mp4", loop=False)

@requires_sample_video
def test_invalid_target_fps():
    with pytest.raises(ValueError, match="Target FPS"):
        replay_video("videos/traffic.mp4", target_fps=-5)

@requires_sample_video
def test_analyze_video_ndjson(capsys):
    with patch(
        "cv_module.detector.VehicleDetector"
    ) as detector:
        detector.return_value.detect_and_track.return_value = []

        result = analyze_video(
            video_path="videos/traffic.mp4",
            interval=5,
            node_id="test-node"
        )

    captured = capsys.readouterr()

    messages = [
        json.loads(line)
        for line in captured.out.splitlines()
    ]

    assert len(messages) == 5
    assert result["processed_frames"] == 401

    for seq, payload in enumerate(messages):
        validate_metrics(payload)

        assert payload["schema_version"] == "0.2.0"
        assert payload["source"] == "replay"
        assert payload["node_id"] == "test-node"
        assert payload["seq"] == seq

        assert len(payload["lanes"]) == 1

        lane = payload["lanes"][0]

        assert lane["vehicle_count"] == 0
        assert lane["flow_rate_vph"] == 0
        assert lane["avg_occupancy"] == 0

    for previous, current in zip(messages, messages[1:]):
        assert previous["interval_end"] == current["interval_start"]

def test_analyze_video_dropped_frame(capsys):
    frame = np.zeros((100, 100, 3), dtype=np.uint8)

    with patch.object(cv2, "VideoCapture") as capture, \
         patch("cv_module.detector.VehicleDetector") as detector:

        video = capture.return_value
        video.isOpened.return_value = True

        properties = {
            cv2.CAP_PROP_FPS: 1.0,
            cv2.CAP_PROP_FRAME_WIDTH: 100,
            cv2.CAP_PROP_FRAME_HEIGHT: 100,
            cv2.CAP_PROP_FRAME_COUNT: 4
        }

        video.get.side_effect = lambda prop: properties.get(prop, 0)

        video.read.side_effect = [
            (True, frame),
            (False, None),
            (True, frame),
            (True, frame),
            (False, None)
        ]

        video.set.return_value = True

        detector.return_value.detect_and_track.return_value = []

        result = analyze_video(
            video_path="mock_video.mp4",
            interval=2
        )

    captured = capsys.readouterr()

    messages = [
        json.loads(line)
        for line in captured.out.splitlines()
    ]

    assert result["processed_frames"] == 3
    assert "Dropped frames: 1" in captured.err
    assert len(messages) == 2

    video.set.assert_called_once_with(
        cv2.CAP_PROP_POS_FRAMES, 2
    )

    for payload in messages:
        validate_metrics(payload)

    assert messages[0]["interval_end"] == messages[1]["interval_start"]


def test_analyze_video_empty_interval(capsys):
    frame = np.zeros((100, 100, 3), dtype=np.uint8)

    with patch.object(cv2, "VideoCapture") as capture, \
         patch("cv_module.detector.VehicleDetector") as detector:

        video = capture.return_value
        video.isOpened.return_value = True

        properties = {
            cv2.CAP_PROP_FPS: 1.0,
            cv2.CAP_PROP_FRAME_WIDTH: 100,
            cv2.CAP_PROP_FRAME_HEIGHT: 100,
            cv2.CAP_PROP_FRAME_COUNT: 6
        }

        video.get.side_effect = lambda prop: properties.get(prop, 0)

        video.read.side_effect = [
            (True, frame),
            (True, frame),
            (False, None),
            (False, None),
            (True, frame),
            (True, frame),
            (False, None)
        ]

        video.set.return_value = True

        detector.return_value.detect_and_track.return_value = []

        result = analyze_video(
            video_path="mock_video.mp4",
            interval=2
        )

    captured = capsys.readouterr()

    messages = [
        json.loads(line)
        for line in captured.out.splitlines()
    ]

    assert result["processed_frames"] == 4
    assert "Dropped frames: 2" in captured.err
    assert len(messages) == 3

    for seq, payload in enumerate(messages):
        validate_metrics(payload)
        assert payload["seq"] == seq

    empty_lane = messages[1]["lanes"][0]

    assert empty_lane["vehicle_count"] == 0
    assert empty_lane["flow_rate_vph"] == 0
    assert empty_lane["avg_occupancy"] == 0

    for previous, current in zip(messages, messages[1:]):
        assert previous["interval_end"] == current["interval_start"]