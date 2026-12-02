#!/usr/bin/env -S uv run --group tests --script

from urllib.error import HTTPError
from uuid import uuid4

from tinkerforge.bricklet_nfc import BrickletNFC
import tinkerforge_util as tfutil

tfutil.create_parent_module(__file__, 'software')
from software.test_runner.test_context import run_testsuite, TestContext


CONFIG_PATH = 'nfc/config'
AUTHORIZED_TAGS_PATH = f'{CONFIG_PATH}/authorized_tags'


def suite_setup(tc: TestContext) -> None:
    if 'nfc' not in tc.api('info/modules'):
        tc.skip('The NFC module is not available')


def setup(tc: TestContext) -> None:
    tc.restore_before_teardown(CONFIG_PATH)


def authorized_tag(tag_id: str, user_id: int = 0, *, tag_type: int = BrickletNFC.TAG_TYPE_TYPE2) -> dict[str, str | int]:
    return {'tag_type': tag_type, 'tag_id': tag_id, 'user_id': user_id}


def set_authorized_tags(tc: TestContext, *tags: dict[str, str | int]) -> None:
    tc.api(f'{CONFIG_PATH}_update', {**tc.api(CONFIG_PATH), 'authorized_tags': list(tags)})


def assert_authorized_tags_rejected(tc: TestContext, *tags: dict[str, str | int]) -> None:
    original_config = tc.api(CONFIG_PATH)
    try:
        set_authorized_tags(tc, *tags)
    except HTTPError as error:
        tc.assert_eq(400, error.code)
    else:
        tc.fail(f'Expected authorized tags to be rejected: {tags}')

    tc.assert_eq(original_config, tc.api(CONFIG_PATH))


def test_lowercase_authorized_tag_id_is_normalized(tc: TestContext) -> None:
    set_authorized_tags(tc, authorized_tag('04:a1:b2:c3'))

    tc.assert_eq([authorized_tag('04:A1:B2:C3')], tc.api(AUTHORIZED_TAGS_PATH))


def test_duplicate_tag_id_and_type_are_rejected(tc: TestContext) -> None:
    assert_authorized_tags_rejected(tc, authorized_tag('04:a1:b2:c3'), authorized_tag('04:A1:B2:C3'))


def test_same_uid_with_different_tag_types_is_accepted(tc: TestContext) -> None:
    tag_id = '04:A1:B2:C3:D4:E5:F6'
    tags = [
        authorized_tag(tag_id, tag_type=BrickletNFC.TAG_TYPE_TYPE2),
        authorized_tag(tag_id, tag_type=BrickletNFC.TAG_TYPE_TYPE4),
    ]

    set_authorized_tags(tc, *tags)

    tc.assert_eq(tags, tc.api(AUTHORIZED_TAGS_PATH))


def test_tag_with_unknown_user_is_rejected(tc: TestContext) -> None:
    configured_user_ids = {user['id'] for user in tc.api('users/config/users')}
    unknown_user_id = next(user_id for user_id in range(1, 256) if user_id not in configured_user_ids)

    assert_authorized_tags_rejected(tc, authorized_tag('04:A1:B2:C3', unknown_user_id))


def test_removing_user_removes_only_their_tags(tc: TestContext) -> None:
    user_id = tc.api('users/config/next_user_id')
    if user_id == 0:
        tc.skip('No free user ID for the NFC mapping test')

    tc.api('users/add', {
        'id': user_id,
        'roles': 0,
        'current': 6000,
        'display_name': 'NFC test user',
        'username': f'nfc-test-{uuid4().hex[:12]}',
        'digest_hash': '',
    })

    retained_tag = authorized_tag('04:A1:B2:C3')
    tags = [authorized_tag('04:A1:B2:C4', user_id), authorized_tag('04:A1:B2:C5', user_id), retained_tag]
    try:
        set_authorized_tags(tc, *tags)
        tc.assert_eq(tags, tc.api(AUTHORIZED_TAGS_PATH))
    finally:
        tc.api('users/remove', {'id': user_id})

    tc.assert_eq([retained_tag], tc.api(AUTHORIZED_TAGS_PATH))


if __name__ == '__main__':
    run_testsuite(locals())
