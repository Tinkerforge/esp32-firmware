#!/usr/bin/env -S uv run --group tests --script

import random

import tinkerforge_util as tfutil
tfutil.create_parent_module(__file__, "software")
from software.test_runner.test_context import run_testsuite, TestContext

INJECT_TAG_PATH = "nfc/inject_tag"
SEEN_TAGS_PATH = "nfc/seen_tags"

def suite_setup(tc: TestContext):
    features = tc.api("info/modules")
    if "evse_common" not in features:
        tc.skip("evse_common not available. FIXME: Move tag injection API into its own module.")

def test_inject_tags(tc: TestContext):
    id0 = [random.randint(0, 255) for _ in range(7)]
    id1 = [random.randint(0, 255) for _ in range(7)]
    id0_str = bytes(id0).hex(':').upper()
    id1_str = bytes(id1).hex(':').upper()

    for i in range(3):
        # Inject tag 0
        tc.api(INJECT_TAG_PATH, {"tag_type": 4, "tag_id": id0_str})

        # Wait for tag 0
        tc.wait_for(lambda: tc.assert_eq(id0_str, tc.api(SEEN_TAGS_PATH)[0]["tag_id"]))

        # After looping, expect tag 1 in the history
        if i > 0:
            tc.assert_eq(id1_str, tc.api(SEEN_TAGS_PATH)[1]["tag_id"])

        # Inject tag 1
        tc.api(INJECT_TAG_PATH, {"tag_type": 4, "tag_id": id1_str})

        # Wait for tag 1
        tc.wait_for(lambda: tc.assert_eq(id1_str, tc.api(SEEN_TAGS_PATH)[0]["tag_id"]))

        # Expect tag 0 in the history
        tc.assert_eq(id0_str, tc.api(SEEN_TAGS_PATH)[1]["tag_id"])

if __name__ == "__main__":
    run_testsuite(locals())
