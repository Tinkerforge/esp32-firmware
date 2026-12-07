import glob
import os
import subprocess

RUST_TARGETS = {
    'esp32': 'xtensa-esp32-espidf',
    'esp32s2': 'xtensa-esp32s2-espidf',
    'esp32s3': 'xtensa-esp32s3-espidf',
}

def defined_symbols(nm, archives):
    output = subprocess.run([nm, '--defined-only', '--extern-only', '--print-file-name', *archives], capture_output=True, text=True, check=True).stdout
    symbols = {}

    for line in output.splitlines():
        location, _, symbol = line.rpartition(' ')
        symbols.setdefault(symbol, os.path.basename(location.split(':', 1)[0]))

    return symbols

# Rust std uses FreeRTOS, newlib and lwip from the firmware's ESP-IDF. A crate that
# brings its own copy of ESP-IDF (for example esp-idf-sys) would start a second FreeRTOS.
def check_no_duplicate_esp_idf(env, archive, mcu):
    nm = env.subst('$CC').removesuffix('gcc') + 'nm'
    idf_libs = glob.glob(os.path.join(env.PioPlatform().get_package_dir('framework-arduinoespressif32-libs'), mcu, 'lib', '*.a'))

    if len(idf_libs) == 0:
        print('Found no ESP-IDF libraries to check the Rust library against')
        return 1

    idf_symbols = defined_symbols(nm, idf_libs)
    duplicates = sorted(f'{symbol} ({idf_symbols[symbol]})' for symbol in defined_symbols(nm, [archive]) if symbol in idf_symbols)

    if len(duplicates) > 0:
        print('The Rust library defines symbols of the firmware\'s ESP-IDF. Remove crates that bundle ESP-IDF or FreeRTOS:')
        print('\n'.join('    ' + x for x in duplicates[:20]))
        return 1

    return 0

def add_rust_build(env, backend_modules):
    features = [x.under for x in backend_modules if os.path.exists(os.path.join('src', 'modules', x.under, 'Cargo.toml'))]

    if len(features) == 0:
        return

    mcu = env.BoardConfig().get('build.mcu')
    rust_target = RUST_TARGETS.get(mcu)

    if rust_target is None:
        raise Exception(f'Rust modules {features} are not supported on {mcu}')

    target_dir = os.path.join(env.subst('$BUILD_DIR'), 'cargo')
    archive = os.path.join(target_dir, rust_target, 'release', 'libfirmware_rust.a')
    cmd = ['cargo', 'build', '--release', '--target', rust_target, '--target-dir', target_dir, '--features', ','.join(features)]

    def build_rust(target, source, env):
        result = subprocess.call(cmd, cwd=env.subst('$PROJECT_DIR'))

        if result != 0:
            return result

        return check_no_duplicate_esp_idf(env, archive, mcu)

    rust_lib = env.Command(archive, [], env.VerboseAction(build_rust, 'Building Rust modules: ' + ', '.join(features)))
    # Let Cargo check for changes and keep its existing output for incremental builds.
    env.AlwaysBuild(rust_lib)
    env.Precious(rust_lib)
    env.NoCache(rust_lib)
    env.Append(LIBS=rust_lib)
