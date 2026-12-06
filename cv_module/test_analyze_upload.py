import json
import cv2
import numpy as np
from unittest.mock import patch

from cv_module.analyze_upload import main
from cv_module.detector import Vehicle
from cv_module.validator import validate_metrics


def test_analyze_upload_writes_metrics_and_detections(tmp_path):
    frame = np.zeros((100, 100, 3), dtype=np.uint8)
    seen = [
        [Vehicle(1, "car", (45, 25, 55, 35), 0.9)],
        [Vehicle(1, "car", (45, 65, 55, 75), 0.9)],
        [], [],
    ]
    with patch.object(cv2, "VideoCapture") as capture, patch("cv_module.detector.VehicleDetector") as detector:
        video = capture.return_value
        video.isOpened.return_value = True
        props = {cv2.CAP_PROP_FPS: 1.0, cv2.CAP_PROP_FRAME_WIDTH: 100,
                 cv2.CAP_PROP_FRAME_HEIGHT: 100, cv2.CAP_PROP_FRAME_COUNT: 4}
        video.get.side_effect = lambda p: props.get(p, 0)
        video.read.side_effect = [(True, frame)] * 4 + [(False, None)]
        detector.return_value.detect_and_track.side_effect = seen
        code = main(["--video", "x.mp4", "--out-dir", str(tmp_path), "--interval", "2", "--job-id", "job1"])

    assert code == 0
    lines = (tmp_path / "job1.ndjson").read_text().splitlines()
    assert len(lines) == 2
    for line in lines:
        validate_metrics(json.loads(line))
    det = json.loads((tmp_path / "job1.detections.json").read_text())
    assert det["width"] == 100 and det["classes"][0] == "car" and len(det["frames"]) == 4
    assert det["frames"][0][1] == [[1, 0, 0.45, 0.25, 0.55, 0.35]]
    assert det["frames"][1][2] == [1]          # the crossing is reported on the frame where it happened
    assert not list(tmp_path.glob("*.tmp"))


def test_bad_job_id_rejected(tmp_path):
    import pytest
    with pytest.raises(SystemExit):
        main(["--video", "x.mp4", "--out-dir", str(tmp_path), "--job-id", "../evil"])
