"""Tests for the small decisions in deploy/drill/upload_drill.py.

The drill reads what two S3 buckets show for a key, and refuses to touch profile 1. A wrong
answer from either would make a drill report a pass it hadn't earned, so they are pinned here.
"""

import importlib.util
import sys
from pathlib import Path

import pytest

_TOOL = Path(__file__).resolve().parents[3] / "deploy" / "drill" / "upload_drill.py"
sys.path.insert(0, str(_TOOL.parent))
SPEC = importlib.util.spec_from_file_location("upload_drill", _TOOL)
assert SPEC is not None and SPEC.loader is not None, f"cannot load {_TOOL}"
drill_tool = importlib.util.module_from_spec(SPEC)
sys.modules["upload_drill"] = drill_tool
SPEC.loader.exec_module(drill_tool)


class FakeS3:
    def __init__(self, versions=(), markers=()):
        self.versions, self.markers = list(versions), list(markers)

    def list_object_versions(self, Bucket, Prefix):  # noqa: N803 - boto3's argument names
        return {"Versions": self.versions, "DeleteMarkers": self.markers}


def v(key, latest):
    return {"Key": key, "IsLatest": latest}


def test_key_from_a_presigned_s3_url_is_decoded():
    url = "https://b.s3.us-east-1.amazonaws.com/abc_p%20x.jpg?X-Amz-Signature=1&X-Amz-Expires=3600"
    assert drill_tool.key_from_url(url) == "abc_p x.jpg"


def test_key_from_the_local_app_path():
    assert drill_tool.key_from_url("/api/uploads/abc_p.jpg") == "abc_p.jpg"


def test_a_key_that_is_nowhere_is_absent():
    assert drill_tool.bucket_state(FakeS3(), "b", "k") == "absent"


def test_a_newest_version_is_live():
    assert drill_tool.bucket_state(FakeS3([v("k", True)]), "b", "k") == "LIVE"


def test_a_newest_delete_marker_is_hidden_and_counts_the_kept_versions():
    s3 = FakeS3([v("k", False), v("k", False)], [v("k", True)])
    assert drill_tool.bucket_state(s3, "b", "k") == "hidden (2 old version kept)"


def test_a_file_made_again_after_a_delete_is_live_again():
    s3 = FakeS3([v("k", True), v("k", False)], [v("k", False)])
    assert drill_tool.bucket_state(s3, "b", "k") == "LIVE"


def test_a_marker_with_no_old_version_is_still_hidden():
    assert (
        drill_tool.bucket_state(FakeS3([], [v("k", True)]), "b", "k")
        == "hidden (0 old version kept)"
    )


def test_another_key_that_shares_the_prefix_is_ignored():
    s3 = FakeS3([v("k-longer", True)], [])
    assert drill_tool.bucket_state(s3, "b", "k") == "absent"


def test_profile_one_is_refused():
    with pytest.raises(SystemExit):
        drill_tool.profile_id({"profile_id": 1})
    with pytest.raises(SystemExit):
        drill_tool.profile_id({})
    assert drill_tool.profile_id({"profile_id": 2}) == 2
