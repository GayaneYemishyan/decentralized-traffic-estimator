
# Computer Vision & Ingestion Module

The Computer Vision (CV) module is responsible for video replay,
synthetic traffic metrics generation, vehicle detection, tracking,
and traffic metrics aggregation.

The module provides a unified, contract-compliant output interface
for integration with the Knowledge Engineering & Inference module.

## CV-1: Video Replay and Synthetic Metrics

The CV module provides video replay and synthetic traffic metrics
generation without requiring a machine learning model.

### Synthetic Mode

Generate traffic metrics every second:

```bash
python -m cv_module --mode synthetic --scenario free --interval 1
```

Available scenarios:

- `free` — Free-flowing traffic.
- `rising` — Gradually increasing congestion.
- `congested` — Sustained congestion.
- `jam` — Sudden traffic jam after five intervals.

The rising scenario gradually increases its target flow rate
and occupancy, reaching an occupancy target of 0.80.

Each output is a JSON object validated against
`contracts/metrics_schema.json`.

Press `Ctrl+C` to stop the generator.

### Multiple Lanes

Generate metrics for three lanes:

```bash
python -m cv_module --mode synthetic --lanes 3 --interval 5
```

### Video Replay Mode

Replay a local traffic video:

```bash
python -m cv_module --mode replay --video videos/traffic.mp4
```

Loop the video and configure playback FPS:

```bash
python -m cv_module --mode replay --video videos/traffic.mp4 --loop --fps 15
```

Press `q` to stop playback.

### Metrics Schema Dependency

The CV module follows the shared contract defined in
`contracts/metrics_schema.json` (schema version `0.2.0`).

This schema is maintained by the Orchestration & Ledger module
and is required for JSON validation.

If the schema has not yet been merged into `main`, it must be
obtained from the `orchestration-ledger` branch.

From the repository root:

```bash
git fetch origin orchestration-ledger
mkdir -p contracts
git show origin/orchestration-ledger:contracts/metrics_schema.json > contracts/metrics_schema.json
```

Once the schema is merged into `main`, this manual step will
no longer be necessary for new checkouts containing the
merged contract.

### Sample Video

Sample videos are not stored in Git.

Download a sample video using:

```bash
bash download_samples.sh "DIRECT_VIDEO_URL"
```

---

## CV-2: Vehicle Detection and Tracking

The CV module supports real vehicle detection and tracking
using YOLOv8-nano and ByteTrack.

### Features

- Detection of cars, motorcycles, buses, and trucks.
- Vehicle tracking with unique track IDs.
- Configurable counting line and crossing direction.
- Configurable polygon-based region of interest (ROI).
- Duplicate crossing prevention per track ID and line.
- Per-interval vehicle counts and flow rate.
- Average ROI occupancy calculation.
- Vehicle counts grouped by class.

### Running Vehicle Detection

```bash
python -m cv_module --mode detect \
    --video videos/traffic.mp4 \
    --config configs/traffic.json \
    --imgsz 960 \
    --show
```

Remove `--show` to run in headless mode.

### Configuration

The configuration file defines:

- `roi_polygon`: polygon representing the monitored road area.
- `counting_line`: line ID, start point, end point,
  and counting direction.

Coordinates are normalized between 0 and 1, allowing
the configuration to adapt to different frame resolutions.

Supported counting directions:

- `both`
- `positive`
- `negative`

Each camera or video may require its own configuration
depending on the road geometry.

The current sample configuration monitors three road lanes
as one aggregated counting region.

### Benchmark

The benchmark was performed on a laptop using CPU
in headless mode with YOLOv8-nano and image size 960.

| Metric | Result |
|---|---:|
| Processed frames | 401 |
| Video FPS | 19.35 |
| Processing FPS | 24.25 |
| Manual vehicle count | 17 |
| Automatic vehicle count | 17 |
| Relative counting error | 0% |

Processing speed was approximately 25.32% faster
than the source video frame rate.

The counting result is specific to the tested video
and counting line. It does not guarantee the same
accuracy on other videos.

### Testing

At the completion of CV-2, 61 automated tests passed.

Tests cover configuration validation, coordinate conversion,
line crossing, duplicate counting prevention, direction
filtering, polygon ROI occupancy, and existing CV functionality.

---

## CV-3: Metrics Aggregation and Contract Integration

The CV module provides a unified metrics output interface
for both synthetic traffic generation and real video analysis.

### Features

- Shared metrics payload construction for synthetic and real video modes.
- NDJSON output compliant with schema version `0.2.0`.
- Schema validation before every message is emitted.
- Sequential message numbering.
- Contiguous interval timestamps.
- Configurable node identifier and aggregation interval.
- Partial interval handling at the end of video processing.
- Dropped frame detection and best-effort recovery.
- Zero-filled metrics for intervals without observations.
- Separation of metrics output (stdout) and diagnostic information (stderr).

### Running Real Video Metrics Generation

```bash
python -m cv_module --mode detect \
    --video videos/traffic.mp4 \
    --config configs/traffic.json \
    --interval 5 \
    --node-id node-a
```

Save metrics as an NDJSON file:

```bash
python -m cv_module --mode detect \
    --video videos/traffic.mp4 \
    --config configs/traffic.json \
    --interval 5 > metrics.ndjson
```

### Metrics Output

Each emitted message contains the following fields:

| Field | Description |
|---|---|
| `schema_version` | Shared contract version |
| `node_id` | Identifier of the traffic monitoring node |
| `seq` | Sequential message number, starting from zero |
| `interval_start` | Start timestamp of the aggregation interval |
| `interval_end` | End timestamp of the aggregation interval |
| `source` | Metrics source, such as synthetic or replay |
| `lanes` | List of lane-level traffic metrics |

Each lane contains:

| Field | Description |
|---|---|
| `lane_id` | Identifier of the monitored lane or region |
| `vehicle_count` | Number of recorded vehicle crossings |
| `flow_rate_vph` | Estimated traffic flow in vehicles per hour |
| `avg_occupancy` | Average normalized ROI occupancy (0–1) |
| `counts_by_class` | Vehicle counts grouped by class |

Supported vehicle classes:

- `car`
- `motorcycle`
- `bus`
- `truck`

The total vehicle count must equal the sum of the individual
vehicle class counts.

### Flow Rate and Occupancy

Traffic flow is calculated using:

```text
flow_rate_vph = vehicle_count * 3600 / interval_seconds
```

Average occupancy represents the mean fraction of the
configured ROI covered by detected vehicle bounding boxes
across successfully processed frames.

Occupancy is calculated independently of line-crossing counts,
allowing stopped vehicles to contribute to occupancy even
when traffic flow is zero.

### Interval Handling

Traffic metrics are aggregated over configurable time intervals.

For real video analysis, interval timing is based on the
video frame rate and frame positions rather than processing speed.

The module emits metrics for completed intervals and handles
the remaining partial interval at the end of video processing.

Sequence numbers increase with each emitted message, and
consecutive intervals share matching boundary timestamps.

### Dropped Frames and Empty Intervals

The module attempts to recover from failed frame reads while
preserving the video-relative aggregation timeline.

Recovery depends on video metadata and OpenCV seeking capabilities.

Processing stops when recovery is unsuccessful or the
consecutive failure limit is reached.

Intervals without observations produce zero-filled lane metrics
to maintain contract compatibility:

- Vehicle count: 0
- Flow rate: 0
- Average occupancy: 0
- Vehicle class counts: 0

These values represent a fallback and do not necessarily
indicate an empty road.

### Inference Integration

Compatibility with the Knowledge Engineering & Inference
module was verified using both real video and synthetic metrics.

The integration workflow is:

```text
Video / Synthetic Generator
            |
            v
Computer Vision & Ingestion
            |
            v
Metrics Aggregation
            |
            v
Schema Validation
            |
            v
NDJSON Output
            |
            v
Knowledge Engineering & Inference
            |
            v
Traffic State and Congestion Score
```

Integration testing results:

| Integration test | Result |
|---|---:|
| Real video metrics processed | 5/5 |
| Synthetic rising metrics processed | 12/12 |
| Synthetic state schema validation | 12/12 |
| Metrics validation errors | 0 |

All five real video messages were successfully processed
by the inference module, producing the `moderate` traffic state.

The tested synthetic rising scenario progressed through
the following traffic states:

| Traffic state | Number of intervals |
|---|---:|
| Free | 3 |
| Moderate | 7 |
| Congested | 2 |
| Jam | 0 |

The congestion score increased from 0.283 to 0.7544
during the observed run.

These results demonstrate compatibility between the CV
and Inference modules at the metrics interface level.

Synthetic results may vary between runs due to randomized
traffic generation.

### Final Video Processing Results

The final CV-3 video processing run produced:

| Metric | Result |
|---|---:|
| Processed frames | 401 |
| Dropped frames | 0 |
| Total vehicle crossings | 17 |
| Video FPS | 19.35 |
| Processing FPS | 22.96 |
| Emitted metrics messages | 5 |

The module processed the tested video faster than its
source frame rate.

---

## Automated Testing

Run all automated tests from the repository root:

```bash
python -m pytest -v
```

For a shorter test summary:

```bash
python -m pytest -q
```

Final test results: **65 passed**.

The test suite covers:

- Synthetic traffic scenarios.
- Metrics schema validation.
- CLI argument validation.
- Video replay.
- Configuration validation.
- Coordinate conversion.
- Vehicle line crossing.
- Duplicate crossing prevention.
- Counting direction filtering.
- Polygon ROI occupancy.
- Traffic metrics aggregation.
- Stopped vehicle behavior.
- NDJSON output.
- Sequence numbering.
- Interval continuity.
- Dropped frame recovery.
- Empty interval handling.

---

## Limitations

- Vehicle detection and tracking accuracy depend on video
  quality, camera position, and model performance.
- Camera-specific ROI and counting line configuration may
  be required.
- Real video analysis currently uses one configured counting
  region, which may represent multiple physical road lanes.
- Dropped frame recovery is best-effort and does not guarantee
  recovery from corrupted video files.
- Zero-filled metrics cannot distinguish missing observations
  from an empty road under the current contract.
- Processing performance and counting accuracy may vary
  across hardware and video sources.
- Integration testing covers the CV and Inference modules
  rather than the complete distributed system.

---

## Technologies

- Python
- OpenCV
- YOLOv8-nano
- ByteTrack
- NumPy
- JSON Schema
- Pytest
- Git and GitHub
