#!/usr/bin/env -S /bin/sh -c 'uv run --project "$(dirname "$0")" --script "$0" "$@"'

import shutil
import subprocess
import sys
import os
from contextlib import ExitStack
from pathlib import Path
import tinkerforge_util as tfutil

if len(sys.argv) != 3:
    print("Usage: {} path/to/esp32-arduino-lib-builder path/to/defconfig".format(sys.argv[0]))
    sys.exit(1)

root = sys.argv[1]
secure_patches = Path(__file__).resolve().parents[1] / 'patches' / 'lib-builder-secure'

if not os.path.isfile(os.path.join(root, "configs", "defconfig.esp32")):
    print("defconfig not found. Is the lib-builder root correct?")
    sys.exit(1)

shutil.move(os.path.join(root, "configs", "defconfig.esp32"), os.path.join(root, "configs", "defconfig.esp32vanilla"))
try:
    shutil.copy(os.path.join(sys.argv[2]), os.path.join(root, "configs", "defconfig.esp32"))
    with tfutil.ChangedDirectory(root), ExitStack() as cleanup:
        if '#define MBEDTLS_ED448_C' in Path('esp-idf/components/mbedtls/port/include/mbedtls/esp_config.h').read_text():
            sys.exit('Secure patches already present. Start with a builder containing only the common patches.')

        if 'CONFIG_SECURE_BOOT=y' in Path('configs/defconfig.esp32').read_text().splitlines():
            patches = sorted(secure_patches.rglob('*.patch')) + sorted(secure_patches.rglob('*.rawpatch'))
            if not patches:
                sys.exit(f'No secure patches found in {secure_patches}')

            for patch in patches:
                directory = patch.parent.relative_to(secure_patches)
                cmd = ['git', 'apply', '--no-index', '--whitespace=nowarn', f'--directory={directory}']
                if patch.suffix == '.rawpatch':
                    cmd.append('--unidiff-zero')
                print(f'Applying {patch.name}')
                subprocess.check_call([*cmd, patch])
                cleanup.callback(subprocess.check_call, [*cmd, '--reverse', patch])

        env = os.environ

        # Drop uv environment
        env['PATH'] = ':'.join(path for path in env['PATH'].split(':') if not path.startswith(env['VIRTUAL_ENV']))
        del env['UV']
        del env['UV_RUN_RECURSION_DEPTH']
        del env['VIRTUAL_ENV']

        # Update embedded certificate bundle because the repository version is usually outdated.
        # Use curl with ETags to avoid bothering the source too much.
        curl_path = shutil.which('curl')
        if not curl_path:
            print("Not updating embedded certificate bundle: System curl not available", file=sys.stderr)
        else:
            bundle_dir  = os.path.join('esp-idf', 'components', 'mbedtls', 'esp_crt_bundle')
            etag_path   = os.path.join(bundle_dir, 'cacrt_all_etag.txt')
            bundle_path = os.path.join(bundle_dir, 'cacrt_all.pem')

            subprocess.check_call([curl_path, '-sS', '--etag-compare', etag_path, '--etag-save', etag_path, '-o', bundle_path, 'https://curl.se/ca/cacert.pem'], stdin=sys.stdin, stdout=sys.stdout, stderr=sys.stderr, env=env)

        subprocess.check_call(['bash', '-c', '. esp-idf/export.sh && ./build.sh -s -t esp32'], stdin=sys.stdin, stdout=sys.stdout, stderr=sys.stderr, env=env)

finally:
    shutil.move(os.path.join(root, "configs", "defconfig.esp32vanilla"), os.path.join(root, "configs", "defconfig.esp32"))
