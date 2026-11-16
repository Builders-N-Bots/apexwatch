import datetime as dt

from apexwatch.detect import MotionDetector, in_schedule
from apexwatch.frames import Frame, make_test_jpeg


def test_detector_static_then_motion():
    d = MotionDetector(analysis_width=160, sensitivity=25, min_changed_percent=1.0, min_frames=2, background_seconds=0.5)
    for i in range(10):
        r = d.process(Frame(make_test_jpeg(640, 360, i, (50, 50)), ts=i / 10))
    assert r is not None and not r.motion
    # move the blob far away for several frames
    results = [d.process(Frame(make_test_jpeg(640, 360, 20 + i, (400, 200)), ts=2 + i / 10)) for i in range(4)]
    assert results[0].changed_percent > 1.0
    assert not results[0].motion          # min_frames = 2
    assert results[1].motion and results[3].motion


def test_zones_exclude_area():
    # blob moves only inside an excluded region -> no motion
    d = MotionDetector(analysis_width=160, min_changed_percent=0.5, min_frames=1,
                       zones=[{"x": 0, "y": 0, "w": 50, "h": 50, "mode": "exclude"}])
    for i in range(5):
        d.process(Frame(make_test_jpeg(640, 360, i, (10, 10)), ts=i))
    r = d.process(Frame(make_test_jpeg(640, 360, 9, (80, 60)), ts=9))
    assert not r.motion


def test_schedule_crossing_midnight():
    sched = [{"days": ["mon", "tue", "wed", "thu", "fri"], "start": "22:00", "end": "06:00"}]
    assert in_schedule(sched, dt.datetime(2026, 11, 16, 23, 0))      # Monday 23:00
    assert in_schedule(sched, dt.datetime(2026, 11, 17, 3, 0))       # Tuesday 03:00 (started Monday)
    assert not in_schedule(sched, dt.datetime(2026, 11, 17, 12, 0))
    assert not in_schedule(sched, dt.datetime(2026, 11, 21, 23, 0))  # Saturday
    assert in_schedule([], dt.datetime(2026, 1, 1, 0, 0))
