"""Tests for deploy/west_deletes_to_east.py: apply west's deletes to east at fail-back.

The cases mirror the 2026-12-19 delete drill (TESTING.md section 14, test U20):
  A  made on east, deleted on west          -> must be deleted on east   (the bug)
  B  made on east, kept                      -> untouched
  C  made on east, deleted on east           -> already hidden on east, nothing to do
  D  made on west, deleted on west           -> east never had it, nothing to do
  E  made on west, kept                      -> untouched
No AWS: the S3 clients are small fakes that keep a version history per key.
"""

import importlib.util
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

_TOOL = Path(__file__).resolve().parents[3] / "deploy" / "west_deletes_to_east.py"
SPEC = importlib.util.spec_from_file_location("west_deletes_to_east", _TOOL)
assert SPEC is not None and SPEC.loader is not None, f"cannot load {_TOOL}"
tool = importlib.util.module_from_spec(SPEC)
sys.modules["west_deletes_to_east"] = tool
SPEC.loader.exec_module(tool)

T0 = datetime(2026, 12, 19, 23, 50, 26, tzinfo=UTC)  # west promoted
BEFORE = T0 - timedelta(hours=1)
AFTER = T0 + timedelta(minutes=5)


class FakeS3:
    """A versioned bucket: each key has an ordered history of ('file'|'marker', time)."""

    def __init__(self, history):
        self.history = {k: list(v) for k, v in history.items()}
        self.deleted = []

    def get_paginator(self, name):
        assert name == "list_object_versions"
        outer = self

        class P:
            def paginate(self, Bucket):  # noqa: N803 - boto3's argument name
                versions, markers = [], []
                for key, hist in outer.history.items():
                    for i, (kind, when) in enumerate(hist):
                        entry = {"Key": key, "LastModified": when, "IsLatest": i == len(hist) - 1}
                        (versions if kind == "file" else markers).append(entry)
                yield {"Versions": versions, "DeleteMarkers": markers}

        return P()

    def delete_object(self, Bucket, Key):  # noqa: N803
        self.deleted.append(Key)
        self.history.setdefault(Key, []).append(("marker", AFTER + timedelta(minutes=1)))


def drill_buckets():
    east = FakeS3(
        {
            "A": [("file", BEFORE)],
            "B": [("file", BEFORE)],
            "C": [("file", BEFORE), ("marker", BEFORE + timedelta(minutes=1))],
            "E": [("file", AFTER)],  # copied by reconcile-to-east just before this step
        }
    )
    west = FakeS3(
        {
            "A": [("file", BEFORE), ("marker", AFTER)],
            "B": [("file", BEFORE)],
            "C": [
                ("file", BEFORE),
                ("marker", BEFORE + timedelta(minutes=1)),
            ],  # replicated from east
            "D": [("file", AFTER), ("marker", AFTER + timedelta(minutes=1))],
            "E": [("file", AFTER)],
        }
    )
    return east, west


def run(east, west, apply, limit=25, since=T0):
    out = []
    keys = tool.run(east, west, "e", "w", since, apply, limit, out=out.append)
    return keys, out


def test_the_drill_case_a_is_the_only_key_deleted_on_east():
    east, west = drill_buckets()
    keys, _ = run(east, west, apply=True)
    assert keys == ["A"] and east.deleted == ["A"]


def test_a_dry_run_lists_but_changes_nothing():
    east, west = drill_buckets()
    keys, out = run(east, west, apply=False)
    assert keys == ["A"] and east.deleted == []
    assert any("dry run" in line for line in out)


def test_after_the_delete_east_shows_a_marker_and_keeps_the_old_version():
    east, west = drill_buckets()
    run(east, west, apply=True)
    assert [k for k, _ in east.history["A"]] == ["file", "marker"]  # recoverable, not erased


def test_running_it_twice_deletes_nothing_the_second_time():
    east, west = drill_buckets()
    run(east, west, apply=True)
    keys, _ = run(east, west, apply=True)
    assert keys == [] and east.deleted == ["A"]


def test_a_delete_made_before_promotion_is_not_west_deleting_it():
    east, west = drill_buckets()
    west.history["A"] = [("file", BEFORE), ("marker", BEFORE + timedelta(minutes=2))]
    keys, _ = run(east, west, apply=True)
    assert keys == [] and east.deleted == []


def test_a_key_made_live_again_in_west_is_not_deleted():
    east, west = drill_buckets()
    west.history["A"] = [
        ("file", BEFORE),
        ("marker", AFTER),
        ("file", AFTER + timedelta(minutes=2)),
    ]
    keys, _ = run(east, west, apply=True)
    assert keys == []


def test_a_key_east_never_had_is_ignored():
    east, west = drill_buckets()
    west.history["Z"] = [("file", AFTER), ("marker", AFTER + timedelta(minutes=1))]
    keys, _ = run(east, west, apply=True)
    assert "Z" not in keys and "Z" not in east.deleted


def test_a_key_east_already_hid_is_ignored():
    east, west = drill_buckets()
    west.history["C"].append(("marker", AFTER))  # west also marks C, after promotion
    keys, _ = run(east, west, apply=True)
    assert "C" not in keys


def test_kept_files_are_never_touched():
    east, west = drill_buckets()
    run(east, west, apply=True)
    assert "B" not in east.deleted and "E" not in east.deleted


def test_more_keys_than_the_limit_refuses_and_deletes_nothing():
    east, west = drill_buckets()
    for i in range(30):
        east.history[f"k{i}"] = [("file", BEFORE)]
        west.history[f"k{i}"] = [("file", BEFORE), ("marker", AFTER)]
    with pytest.raises(SystemExit):
        run(east, west, apply=True, limit=25)
    assert east.deleted == []


def test_the_limit_is_inclusive():
    east, west = drill_buckets()
    keys, _ = run(east, west, apply=True, limit=1)
    assert keys == ["A"]


def test_it_fails_loudly_if_a_key_is_still_live_after_the_delete():
    east, west = drill_buckets()
    east.delete_object = lambda Bucket, Key: east.deleted.append(Key)  # noqa: N803 - delete silently does nothing
    with pytest.raises(SystemExit):
        run(east, west, apply=True)


def test_promotion_time_is_parsed_with_a_z_suffix_or_an_offset_or_none():
    assert tool.parse_since("2026-12-19T23:50:26Z") == T0
    assert tool.parse_since("2026-12-19T23:50:26+00:00") == T0
    assert tool.parse_since("2026-12-19T23:50:26") == T0


def test_a_z_suffix_never_reaches_fromisoformat_because_python_3_10_rejects_it():
    """The operator runs Python 3.10, where datetime.fromisoformat("...Z") raises; the tests
    run on 3.12, where it works. Record what the parser is handed so the difference can't hide."""
    seen = []

    class Spy:
        @staticmethod
        def fromisoformat(text):
            seen.append(text)
            return datetime.fromisoformat(text)

    original = tool.datetime
    tool.datetime = Spy
    try:
        tool.parse_since("2026-12-19T23:50:26Z")
    finally:
        tool.datetime = original
    assert seen and not seen[0].endswith("Z")
