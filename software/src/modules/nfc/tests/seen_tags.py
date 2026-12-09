#!/usr/bin/env -S uv run --group tests --script

from collections.abc import Generator
from contextlib import ExitStack, contextmanager
from time import sleep
from urllib.error import HTTPError
from uuid import uuid4

from tinkerforge.bricklet_nfc import BrickletNFC
import tinkerforge_util as tfutil

tfutil.create_parent_module(__file__, 'software')
from software.test_runner.test_context import run_testsuite, TestContext, random_nfc_tag_id
from software.test_runner.testbox.warp2 import WARP2TestBox
from software.test_runner.testbox.warp4 import WARP4TestBox


RESCAN_WINDOW_MS = 2000
WAIT_TIMEOUT_S = 30


def suite_setup(tc: TestContext) -> None:
    tc.require_modules('nfc')


def wait_for_tag(tc: TestContext, tag_id: str, tag_type: int, *, after: int = 0) -> int:
    def check() -> int:
        tag = tc.api('nfc/seen_tags_at/0')
        tc.assert_eq(tag_id, tag['tag_id'])
        tc.assert_eq(tag_type, tag['tag_type'])
        return tc.assert_gt(after, tag['seen_at'])

    return tc.wait_for(check, timeout=WAIT_TIMEOUT_S)


def inject_tag(tc: TestContext, tag_id: str, *, tag_type: int = BrickletNFC.TAG_TYPE_TYPE2, after: int = 0) -> int:
    tc.api('nfc/inject_tag', {'tag_type': tag_type, 'tag_id': tag_id})
    return wait_for_tag(tc, tag_id, tag_type, after=after)


def injected_tag_auth_timestamps(tc: TestContext, tag_id: str) -> list[int]:
    from software.src.modules.cm_networking.generated.cm_auth_type_enum import CMAuthType

    return [entry['seen_at'] for entry in tc.api('charge_authorization/last_seen')
            if entry['auth_info'][0] == CMAuthType.INJECTED_NFC and entry['auth_info'][1]['tag_id'] == tag_id]


def test_reinjecting_latest_tag_refreshes_timestamp(tc: TestContext) -> None:
    tc.require_modules('nfc_injection')
    tag_id = random_nfc_tag_id()
    seen_at = inject_tag(tc, tag_id)

    age = tc.api('nfc/seen_tags/0/last_seen')
    tc.wait_for(lambda: tc.assert_gt(age, tc.api('nfc/seen_tags/0/last_seen')), timeout=WAIT_TIMEOUT_S)
    tc.assert_eq(seen_at, tc.api('nfc/seen_tags_at/0/seen_at'))

    inject_tag(tc, tag_id, after=seen_at)


def test_rapid_rescan_refreshes_history_without_a_new_auth_event(tc: TestContext) -> None:
    tc.require_modules('charge_authorization', 'cm_networking', 'nfc_injection')

    tag_id = random_nfc_tag_id()
    first_seen_at = inject_tag(tc, tag_id)
    # Give the next scan a distinct millisecond timestamp without leaving the debounce window.
    sleep(0.01)
    second_seen_at = inject_tag(tc, tag_id, after=first_seen_at)
    tc.assert_le(RESCAN_WINDOW_MS, second_seen_at - first_seen_at)
    tc.assert_eq([first_seen_at], injected_tag_auth_timestamps(tc, tag_id))

    sleep(RESCAN_WINDOW_MS / 1000 + 0.1)
    third_seen_at = inject_tag(tc, tag_id, after=second_seen_at)
    tc.assert_gt(RESCAN_WINDOW_MS, third_seen_at - second_seen_at)
    tc.assert_eq([third_seen_at, first_seen_at], injected_tag_auth_timestamps(tc, tag_id))


def test_reinjecting_older_tag_moves_it_to_front(tc: TestContext) -> None:
    tc.require_modules('nfc_injection')
    first_id = random_nfc_tag_id()
    second_id = random_nfc_tag_id()

    first_seen_at = inject_tag(tc, first_id)
    second_seen_at = inject_tag(tc, second_id)
    newest_seen_at = inject_tag(tc, first_id, after=first_seen_at)

    seen = [(tag['tag_id'], tag['seen_at']) for tag in tc.api('nfc/seen_tags_at')
            if tag['tag_id'] in (first_id, second_id)]
    tc.assert_eq([(first_id, newest_seen_at), (second_id, second_seen_at)], seen)


def test_same_uid_with_different_tag_types_has_separate_history_entries(tc: TestContext) -> None:
    tc.require_modules('nfc_injection')
    tag_id = random_nfc_tag_id()
    inject_tag(tc, tag_id, tag_type=BrickletNFC.TAG_TYPE_TYPE2)
    inject_tag(tc, tag_id, tag_type=BrickletNFC.TAG_TYPE_TYPE4)

    expected = [BrickletNFC.TAG_TYPE_TYPE4, BrickletNFC.TAG_TYPE_TYPE2]
    for path in ('nfc/seen_tags', 'nfc/seen_tags_at'):
        tc.assert_eq(expected, [tag['tag_type'] for tag in tc.api(path) if tag['tag_id'] == tag_id])


def test_history_keeps_only_the_nine_most_recent_tags(tc: TestContext) -> None:
    tc.require_modules('nfc_injection')
    tag_ids = [random_nfc_tag_id() for _ in range(10)]
    for tag_id in tag_ids:
        inject_tag(tc, tag_id)

    expected = list(reversed(tag_ids[1:]))
    for path in ('nfc/seen_tags', 'nfc/seen_tags_at'):
        tc.assert_eq(expected, [tag['tag_id'] for tag in tc.api(path)])


def test_malformed_tag_ids_are_rejected(tc: TestContext) -> None:
    tc.require_modules('nfc_injection')
    original_history = tc.api('nfc/seen_tags_at')
    for tag_id in ('04:A', '04-A1', '04:G1'):
        try:
            tc.api('nfc/inject_tag', {'tag_type': BrickletNFC.TAG_TYPE_TYPE2, 'tag_id': tag_id})
        except HTTPError as error:
            tc.assert_eq(400, error.code)
        else:
            tc.fail(f'Expected malformed tag ID {tag_id!r} to be rejected')

        tc.assert_eq(original_history, tc.api('nfc/seen_tags_at'))


def test_empty_tag_id_is_ignored(tc: TestContext) -> None:
    tc.require_modules('nfc_injection')
    inject_tag(tc, random_nfc_tag_id())
    original_history = tc.api('nfc/seen_tags_at')

    tc.api('nfc/inject_tag', {'tag_type': BrickletNFC.TAG_TYPE_TYPE2, 'tag_id': ''})

    tc.assert_eq(original_history, tc.api('nfc/seen_tags_at'))


@contextmanager
def emulate_type4_tag(tc: TestContext, uid: bytes) -> Generator[BrickletNFC, None, None]:
    if 'nfc' not in tc.api('info/features'):
        tc.skip('The charger has no NFC reader')

    box = tc.get_testbox()
    if not isinstance(box, (WARP2TestBox, WARP4TestBox)) or box.H is None:
        tc.skip('A WARP2 or WARP4 testbox with an NFC Bricklet is required')
    bricklet = box.H

    original_mode = bricklet.get_mode()
    original_tag = bricklet.cardemu_get_tag_id()

    with ExitStack() as cleanup:
        cleanup.callback(bricklet.set_mode, original_mode)
        cleanup.callback(bricklet.cardemu_set_tag_id, original_tag.tag_id_length, original_tag.tag_id_data)

        # The Bricklet loads the UID when it initializes card emulation.
        bricklet.cardemu_set_tag_id(len(uid), list(uid.ljust(7, b'\0')))
        bricklet.set_mode(BrickletNFC.MODE_CARDEMU)
        tc.wait_for(lambda: tc.assert_eq(BrickletNFC.CARDEMU_STATE_IDLE, bricklet.cardemu_get_state().state),
                    timeout=WAIT_TIMEOUT_S)
        bricklet.cardemu_start_discovery()

        yield bricklet


def test_emulated_type4_tag_is_seen(tc: TestContext) -> None:
    uid = b'\x04' + uuid4().bytes[:6]
    with emulate_type4_tag(tc, uid):
        wait_for_tag(tc, uid.hex(':').upper(), BrickletNFC.TAG_TYPE_TYPE4)


def test_emulated_four_byte_type4_tag_is_ignored(tc: TestContext) -> None:
    uid = b'\x04' + uuid4().bytes[:3]
    tag_id = uid.hex(':').upper()

    with emulate_type4_tag(tc, uid) as bricklet:
        tc.wait_for(lambda: tc.assert_eq(BrickletNFC.CARDEMU_STATE_DISCOVER_READY, bricklet.cardemu_get_state().state),
                    timeout=WAIT_TIMEOUT_S)
        # Discovery confirms RF contact; allow time for the asynchronous reader callback.
        sleep(2)
        for path in ('nfc/seen_tags', 'nfc/seen_tags_at'):
            tc.assert_eq([], [tag for tag in tc.api(path) if tag['tag_id'] == tag_id])


if __name__ == '__main__':
    run_testsuite(locals())
