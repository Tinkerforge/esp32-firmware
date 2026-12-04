#!/usr/bin/env -S uv run --group tests --script

import random

import tinkerforge_util as tfutil
tfutil.create_parent_module(__file__, "software")
from software.test_runner.test_context import run_testsuite, TestContext

SEEN_TAGS_PATH = "nfc/seen_tags"

def suite_setup(tc: TestContext):
    # Poke card emulator to skip test suite if no emulator is available
    tc.get_testbox().set_emulated_card_id(None)

def suite_teardown(tc: TestContext):
    tc.get_testbox().set_emulated_card_id(None)

def test_emulated_cards(tc: TestContext):
    id0 = [random.randint(0, 255) for _ in range(7)]
    id1 = [random.randint(0, 255) for _ in range(7)]
    id0_str = bytes(id0).hex(':').upper()
    id1_str = bytes(id1).hex(':').upper()

    for i in range(3):
        # Emulate card 0
        tc.get_testbox().set_emulated_card_id(id0)

        # Wait for card 0
        tc.wait_for(lambda: tc.assert_eq(id0_str, tc.api(SEEN_TAGS_PATH)[0]["tag_id"]))

        # After looping, expect card 1 in the history
        if i > 0:
            tc.assert_eq(id1_str, tc.api(SEEN_TAGS_PATH)[1]["tag_id"])

        # Emulate card 1
        tc.get_testbox().set_emulated_card_id(id1)

        # Wait for card 1
        tc.wait_for(lambda: tc.assert_eq(id1_str, tc.api(SEEN_TAGS_PATH)[0]["tag_id"]))

        # Expect card 0 in the history
        tc.assert_eq(id0_str, tc.api(SEEN_TAGS_PATH)[1]["tag_id"])

    # Stop card emulation
    tc.get_testbox().set_emulated_card_id(None)

if __name__ == "__main__":
    run_testsuite(locals())
