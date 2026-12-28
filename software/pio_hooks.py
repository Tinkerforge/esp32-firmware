import sys
import configparser
import os
import shutil
import subprocess
import time
import re
import json
import glob
import pathlib
import hashlib
from base64 import b64encode
from collections import namedtuple
import tomllib
import tree_sitter
import tree_sitter_typescript
import tinkerforge_util as tfutil
import util
from pyphen import Pyphen
from hyphenations import hyphenations, allowed_missing
from web.tfpp import tfpp_lines, tfpp_paths

env = None

Import("env")

FrontendComponent = namedtuple('FrontendComponent', 'module component mode')
FrontendStatusComponent = namedtuple('FrontendStatusComponent', 'module component')

def check_call(*args, **kwargs):
    try:
        subprocess.check_call(*args, **kwargs)
    except Exception as e:
        print(f'Error: Command failed: {e}')
        sys.exit(1)

def get_changelog_version(product_id):
    path = f'changelog_{product_id}.txt'
    versions = []

    with open(path, 'r', encoding='utf-8') as f:
        for i, line in enumerate(f.readlines()):
            line = line.rstrip()

            if len(line) == 0:
                continue

            if re.match(r'^(?:- [A-Z0-9\(]|  ([A-Za-z0-9\(\"]|--hide-payload)).*$', line) != None:
                continue

            m = re.match(r'^(?:<unknown>|20[0-9]{2}-[0-9]{2}-[0-9]{2}): ([0-9]+)\.([0-9]+)\.([0-9]+)(?:-beta\.([0-9]+))? \((?:<unknown>|[a-f0-9]+)\)$', line)

            if m == None:
                raise Exception('Invalid line {} in {}: {}'.format(i + 1, path, line))

            version = (int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4)) if m.group(4) != None else 255)

            if version[0] not in [0, 1, 2]:
                raise Exception('Invalid major version in {}: {}'.format(path, version))

            if len(versions) > 0 and (version[2] < 90 and versions[-1][2] < 90) or (version[2] >= 90 and versions[-1][2] >= 90):
                if versions[-1] >= version:
                    raise Exception('Invalid version order in {}: {} -> {}'.format(path, versions[-1], version))

                if versions[-1][0] == version[0] and versions[-1][1] == version[1] and versions[-1][2] + 1 != version[2]:
                    raise Exception('Invalid version jump in {}: {} -> {}'.format(path, versions[-1], version))

                if versions[-1][0] == version[0] and versions[-1][1] != version[1] and versions[-1][1] + 1 != version[1]:
                    raise Exception('Invalid version jump in {}: {} -> {}'.format(path, versions[-1], version))

                if versions[-1][1] != version[1] and version[2] != 0:
                    raise Exception('Invalid version jump in {}: {} -> {}'.format(path, versions[-1], version))

                if versions[-1][0] != version[0] and (version[1] != 0 or version[2] != 0):
                    raise Exception('Invalid version jump in {}: {} -> {}'.format(path, versions[-1], version))

                # FIXME: validate optional beta part

            versions.append(version)

    if len(versions) == 0:
        raise Exception('No version found in {}'.format(path))

    version_oldest = (str(versions[0][0]), str(versions[0][1]), str(versions[0][2]), str(versions[0][3]))
    version = (str(versions[-1][0]), str(versions[-1][1]), str(versions[-1][2]), str(versions[-1][3]))
    return version_oldest, version

def generate_module_dependencies(info_path, module, modules, all_modules_upper):
    def get_and_check_duplicates(config, config_key):
        m = config['Dependencies'].get(config_key, "")
        if m is None:
            return None

        m = m.splitlines()

        if '*' in m:
            if len(m) > 1:
                print(f"List of '{config_key}' modules for module '{module_name}' contains * and other entries. Use either * or a specifix list.", file=sys.stderr)
                sys.exit(1)
            m = [x.space for x in modules if x.space != module_name]

        s = set(m)
        if len(s) != len(m):
            print(f"List of '{config_key}' modules for module '{module_name}' contains duplicates.", file=sys.stderr)
            m = sorted(s)
        return m

    if module:
        module_name = module.space
    else:
        module_name = f'[{info_path}]'

    has_dependencies = False
    wants_module_list = False
    fail = False
    dep_modules = []
    all_optional_modules_upper = []

    if os.path.exists(info_path):
        config = configparser.ConfigParser(inline_comment_prefixes=('#', ';'))
        config.read(info_path)
        if config.has_section('Dependencies'):
            has_dependencies = True
            wants_module_list = config['Dependencies'].getboolean('ModuleList', False)
            required_modules = []
            available_optional_modules = []

            known_keys = set(['requires', 'optional', 'conflicts', 'after', 'before', 'modulelist'])
            unknown_keys = set(config['Dependencies'].keys()).difference(known_keys)
            if len(unknown_keys) > 0:
                print(f"Dependency error: '{module.under}/module.ini contains unknown keys {unknown_keys}  ", file=sys.stderr)
                fail = True

            requires = get_and_check_duplicates(config, 'Requires')
            for req_name in requires:
                req_module, _ = find_module_space(modules, req_name)
                if not req_module:
                    if '_'.join(req_name.split(' ')).upper() in all_modules_upper:
                        print(f"Dependency error: Module '{module_name}' requires module '{req_name}', which is available but not enabled for this environment.", file=sys.stderr)
                    else:
                        print(f"Dependency error: Module '{module_name}' requires module '{req_name}', which does not exist.", file=sys.stderr)
                    fail = True
                required_modules.append(req_module)

            optional = get_and_check_duplicates(config, 'Optional')
            if optional is not None:
                for opt_name in optional:
                    if opt_name == module_name:
                        print(f"Dependency error: Module '{module_name}' cannot list itself as optional.", file=sys.stderr)
                        fail = True
                    opt_name_upper = '_'.join(opt_name.split(' ')).upper()
                    opt_module, _ = find_module_space(modules, opt_name)
                    if not opt_module:
                        if opt_name_upper not in all_modules_upper:
                            print(f"Dependency error: Optional module '{opt_name}' wanted by module '{module_name}' does not exist.", file=sys.stderr)
                            fail = True
                    else:
                        if opt_module in required_modules:
                            print(f"Dependency error: Optional module '{opt_name}' wanted by module '{module_name}' is already listed as required.", file=sys.stderr)
                            fail = True
                        available_optional_modules.append(opt_module)
                    all_optional_modules_upper.append(opt_name_upper)

            conflicts = get_and_check_duplicates(config, 'Conflicts')
            if conflicts is not None:
                for conflict_name in conflicts:
                    if conflict_name == module_name:
                        print(f"Dependency error: Module '{module_name}' cannot list itself as conflicting.", file=sys.stderr)
                        fail = True
                    conflict_module, index = find_module_space(modules, conflict_name)
                    if index < 0:
                        if '_'.join(conflict_name.split(' ')).upper() not in all_modules_upper:
                            print(f"Dependency error: Module '{conflict_name}' in 'Conflicts' list of module '{module_name}' does not exist.", file=sys.stderr)
                            fail = True
                    elif conflict_module:
                        print(f"Dependency error: Module '{module_name}' conflicts with module '{conflict_name}'.", file=sys.stderr)
                        fail = True

            if module:
                cur_module_index = modules.index(module)

            after = get_and_check_duplicates(config, 'After')
            if after is not None:
                for after_name in after:
                    if after_name == module_name:
                        print(f"Dependency error: Module '{module_name}' cannot require to be loaded after itself.", file=sys.stderr)
                        fail = True
                    _, index = find_module_space(modules, after_name)
                    if index < 0:
                        if '_'.join(after_name.split(' ')).upper() not in all_modules_upper:
                            print(f"Dependency error: Module '{after_name}' in 'After' list of module '{module_name}' does not exist.", file=sys.stderr)
                            fail = True
                    elif index > cur_module_index:
                        print(f"Dependency error: Module '{module_name}' must be loaded after module '{after_name}'.", file=sys.stderr)
                        fail = True

            before = get_and_check_duplicates(config, 'Before')
            if before is not None:
                for before_name in before:
                    if before_name == module_name:
                        print(f"Dependency error: Module '{module_name}' cannot require to be loaded before itself.", file=sys.stderr)
                        fail = True
                    _, index = find_module_space(modules, before_name)
                    if index < 0:
                        if '_'.join(before_name.split(' ')).upper() not in all_modules_upper:
                            print(f"Dependency error: Module '{before_name}' in 'Before' list of module '{module_name}' does not exist.", file=sys.stderr)
                            fail = True
                    elif index < cur_module_index:
                        print(f"Dependency error: Module '{module_name}' must be loaded before module '{before_name}'.", file=sys.stderr)
                        fail = True

            dep_modules = required_modules + available_optional_modules

    if fail:
        sys.exit(1)

    return has_dependencies, wants_module_list, dep_modules, all_optional_modules_upper

def generate_backend_module_dependencies_header(info_path, header_path_prefix, backend_module, backend_modules, all_backend_modules_upper, backend_module_instance_names):
    has_dependencies, wants_module_list, dep_modules, all_optional_modules_upper = generate_module_dependencies(info_path, backend_module, backend_modules, all_backend_modules_upper)

    if has_dependencies:
        backend_modules_upper = [x.upper for x in backend_modules]

        defines  = ''.join(['#define MODULE_{}_AVAILABLE() {}\n'.format(x, "1" if x in backend_modules_upper else "0") for x in all_optional_modules_upper])
        undefs   = ''.join(['#undef MODULE_{}_AVAILABLE\n'.format(x) for x in all_optional_modules_upper])
        includes = ''.join([f'#include "modules/{x.under}/{x.under}.h"\n' for x in dep_modules])
        decls    = ''.join([f'extern {x.camel} {backend_module_instance_names[x.space]};\n' for x in dep_modules])

        available_h_content  = f'// WARNING: This file is generated from "{info_path}" by pio_hooks.py\n\n'
        available_h_content += '#ifdef MODULE_DEPENDENCIES_H_INCLUDED\n'
        available_h_content += '#error "Any module available header (transitively?) included after module_dependencies.h include! Swap order!"\n'
        available_h_content += '#endif\n\n'
        available_h_content += '#ifdef MODULE_AVAILABLE_H\n'
        available_h_content += '#error "Overlapping module available header includes! include module_available_end.h at the end of headers including module_available.h!"\n'
        available_h_content += '#endif\n\n'
        available_h_content += '#define MODULE_AVAILABLE_H\n'

        if defines:
            available_h_content += '\n' + defines

        available_end_h_content  = f'// WARNING: This file is generated from "{info_path}" by pio_hooks.py\n\n'
        available_end_h_content += '#undef MODULE_AVAILABLE_H\n'

        if undefs:
            available_end_h_content += '\n' + undefs

        dependencies_h_content  = f'// WARNING: This file is generated from "{info_path}" by pio_hooks.py\n\n'
        dependencies_h_content += '#if __INCLUDE_LEVEL__ > 1\n'
        dependencies_h_content += f'#error "Don\'t include {os.path.split(header_path_prefix)[-1]}dependencies.h in headers, only in sources! Use {os.path.split(header_path_prefix)[-1]}available.h in headers if you want to check whether a module is compiled in"\n'
        dependencies_h_content += '#endif\n'

        if includes:
            dependencies_h_content += '\n' + includes

        if decls:
            dependencies_h_content += '\n' + decls

        dependencies_h_content += f'\n#include "{os.path.split(header_path_prefix)[-1]}available.h"\n\n'
        dependencies_h_content += '#define MODULE_DEPENDENCIES_H_INCLUDED\n'

        if wants_module_list:
            dependencies_h_content += '\n'
            dependencies_h_content += '#include "config.h"\n'
            dependencies_h_content += 'extern Config modules;\n'

        util.write_generated_file(header_path_prefix + 'available.h', available_h_content)
        util.write_generated_file(header_path_prefix + 'dependencies.h', dependencies_h_content)
        util.write_generated_file(header_path_prefix + 'available_end.h', available_end_h_content)
    else:
        try:
            os.remove(header_path_prefix + 'available.h')
        except FileNotFoundError:
            pass

        try:
            os.remove(header_path_prefix + 'dependencies.h')
        except FileNotFoundError:
            pass

def generate_frontend_module_available_file(info_path, file_path_prefix, frontend_module, frontend_modules, all_frontend_modules_upper):
    has_dependencies, wants_module_list, dep_modules, all_optional_modules_upper = generate_module_dependencies(info_path, frontend_module, frontend_modules, all_frontend_modules_upper)

    if has_dependencies:
        frontend_modules_upper = [x.upper for x in frontend_modules]
        defines = ''.join(['//#define MODULE_{}_AVAILABLE {}\n'.format(x, "1" if x in frontend_modules_upper else "0") for x in all_optional_modules_upper])
        available_inc_content = f'// WARNING: This file is generated from "{info_path}" by pio_hooks.py\n'

        if defines:
            available_inc_content += '\n' + defines

        util.write_generated_file(file_path_prefix + 'available.inc', available_inc_content)
    else:
        try:
            os.remove(file_path_prefix + 'available.inc')
        except FileNotFoundError:
            pass

def update_translation(translation, update, override=False, parent_key=None):
    if parent_key == None:
        parent_key = []

    assert isinstance(translation, dict), '.'.join(parent_key)
    assert isinstance(update, dict), '.'.join(parent_key)

    for key, value in update.items():
        if not isinstance(value, dict) or key not in translation:
            if override:
                try:
                    if translation[key] != None:
                        pass #raise Exception('.'.join(parent_key + [key]) + ' cannot override non-null translation')
                except KeyError:
                    print('Ignoring unused translation override', '.'.join(parent_key + [key]))
                    continue
            elif key in translation:
                raise Exception('.'.join(parent_key + [key]) + ' cannot replace existing translation')

            translation[key] = value
        else:
            update_translation(translation[key], value, override=override, parent_key=parent_key + [key])

# Header that is expected to be found in translation_*.tsx files
TSX_HEADER = """/** @jsxImportSource preact */
import { h } from "preact";
let x = """

# Additional lines that are allowed in translation_*.tsx files
TSX_ADDITIONAL_HEADER_LINES = [
    'import { toLocaleFixed } from "../../ts/util";',
    'import { toLocaleFixed } from "./src/ts/util";',
    'import { __ } from "../../ts/translation";',
    'import { __ } from "./src/ts/translation";',
    'import * as options from "../../options";',
    'import * as options from "./src/options";',
    re.compile(r'import \{ [^\s\}]+ \} from "modules/[^"]+\.enum";\n'),
]

additional_imports = set()

TSX_LINE_COMMENT_PATTERN = re.compile(r'^[ \t]*//.*$', re.MULTILINE)

TSX_FRAGMENT_PATTERN = re.compile(r'<>.*?</>', re.MULTILINE | re.DOTALL)
TSX_FUNCTION_PATTERN = re.compile(r'/\*[SF]FN\*/.*?/\*NF\*/', re.MULTILINE | re.DOTALL)
TSX_BACKTICK_PATTERN = re.compile(r'`.*?`', re.MULTILINE | re.DOTALL)

TSX_FUNCTION_ARGS_PATTERN = re.compile(r'FN\*/\s*\(([^\)]*)\)', re.MULTILINE | re.DOTALL)

TSX_JSON_REPLACEMENTS = [
    # Escape nested fragments in functions
    ('<>', '***START_FRAGMENT***'),
    ('</>', '***END_FRAGMENT***'),

    # Escape backticks
    ('`', '***BACKTICK***')
]

def tsx_to_json(match):
    s = match.group(0)

    for old, new in TSX_JSON_REPLACEMENTS:
        s = s.replace(old, new)

    return json.dumps(s)

def json_to_tsx(s):
    for old, new in TSX_JSON_REPLACEMENTS:
        s = s.replace(new, old)

    return s

def collect_translation(path, override=False):
    translation = {}

    tsxs = glob.glob(os.path.join(path, 'translation_*.tsx'))
    jsons = glob.glob(os.path.join(path, 'translation_*.json'))

    if len(jsons) > 0:
        print(f"Warning: Found translation_*.json in module ({path})! Support for json translations will be removed, please convert to tsx translations!", file=sys.stderr)

    if len(tsxs) > 0 and len(jsons) > 0:
        print(f"Found translation_*.tsx and translation_*.json in same module ({path})! Use either tsx or json translations!")
        sys.exit(1)

    for translation_path in tsxs + jsons:
        m = re.match(r'translation_([a-z]+){0}\.(tsx|json)'.format('_override' if override else ''), os.path.split(translation_path)[-1])

        if m == None:
            continue

        language = m.group(1)
        is_tsx = m.group(2) == "tsx"

        with open(translation_path, 'r', encoding='utf-8') as f:
            content = f.read()
            if is_tsx:
                for x in TSX_ADDITIONAL_HEADER_LINES:
                    if isinstance(x, re.Pattern):
                        global additional_imports
                        additional_imports.update(x.findall(content))
                        content = x.sub("", content)
                    else:
                        content = content.replace(x + "\n", "", 1)
                content = content.replace(TSX_HEADER, "", 1)
                content = re.sub(TSX_LINE_COMMENT_PATTERN, "", content)
                content = re.sub(TSX_FUNCTION_PATTERN, tsx_to_json, content)
                content = re.sub(TSX_FRAGMENT_PATTERN, tsx_to_json, content)
                content = re.sub(TSX_BACKTICK_PATTERN, tsx_to_json, content)
            try:
                translation[language] = json.loads(content)
            except:
                with open("/tmp/out.json", "w", encoding='utf-8') as f:
                    f.write(content)
                print('JSON error in', translation_path)
                raise

    return translation

def check_translation(translation, parent_key=None):
    if parent_key == None:
        parent_key = []

    assert isinstance(translation, dict), '.'.join(parent_key)

    for key, value in translation.items():
        assert isinstance(value, (dict, str)), '.'.join(parent_key + [key]) + ' has unexpected type ' + type(value).__name__

        if isinstance(value, dict):
            check_translation(value, parent_key=parent_key + [key])

HYPHENATE_THRESHOLD = 8

missing_hyphenations = {}

def hyphenate(text, lang):
    if '\u00AD' in text:
        print("Found unicode soft hyphen in translation value: {}".format(text.replace('\u00AD', "___HERE___")))
        sys.exit(1)

    if '&shy;' in text:
        print("Found HTML entity soft hyphen in translation value: {}".format(text))
        sys.exit(1)

    def repl(m: re.Match):
        word = m.group(0)
        replacement = hyphenations[lang].get(word)

        if replacement != None:
            return replacement

        if len(word) > HYPHENATE_THRESHOLD and word not in allowed_missing:
            missing_hyphenation = missing_hyphenations.setdefault(lang, [])

            if word not in missing_hyphenation:
                missing_hyphenation.append(word)

        return word

    return re.sub(r'\w+', repl, text)

def print_missing_hyphenations():
    dicts = {
        # pyphen ignores the two-level format (NEXTLEVEL) of its bundled de_DE dictionary, use a single-level dictionary instead
        'de': Pyphen(filename='hyph_de_1996.dic'),
        'en': Pyphen(lang='en_US'),
    }
    missing_en = set(x.lower() for x in missing_hyphenations.get('en', []))
    identifiers = []

    def find_existing_hyphenation(word, lang):
        candidates = [v.replace('\u00AD', '-') for k, v in hyphenations[lang].items() if k.lower() == word.lower()]

        if len(candidates) == 0:
            return None

        return max(candidates, key=lambda x: x.count('-'))

    def apply_hyphenation(word, hyphenation):
        letters = iter(word)

        return ''.join(x if x == '-' else next(letters) for x in hyphenation)

    def print_suggestion(suggestion, comment):
        line = '    "{}",'.format(suggestion)

        print('{:<40} # {}'.format(line, comment) if comment != None else line)

    print("Missing hyphenations detected. Add those to hyphenations.py!")

    for lang, words in missing_hyphenations.items():
        print("  {}".format(lang))

        for word in words:
            existing = find_existing_hyphenation(word, lang)

            if existing != None:
                print_suggestion(apply_hyphenation(word, existing), 'from existing "{}"'.format(existing))
                continue

            if re.search(r'[_\d]|\w[A-Z]', word) != None:
                if word not in identifiers:
                    identifiers.append(word)

                continue

            suggestion = dicts[lang].inserted(word)
            comment = None

            # The German dictionary produces wrong hyphenations for English words. If a word
            # is also used in the English translation then show the English hyphenation as well
            if lang == 'de':
                english = find_existing_hyphenation(word, 'en')

                if english != None:
                    english = apply_hyphenation(word, english)
                elif word.lower() in missing_en:
                    english = dicts['en'].inserted(word)

                if english != None and english != suggestion:
                    comment = 'en: "{}"'.format(english)

            print_suggestion(suggestion, comment)

    if len(identifiers) > 0:
        print("  identifiers (?)")

        for word in identifiers:
            hyphenated = re.sub(r'(?<=[a-zäöüß])(?=[A-ZÄÖÜ])', '-', word)
            has_alternative = hyphenated != word and re.search(r'[_\d]', word) == None

            print_suggestion(word, 'or "{}"'.format(hyphenated) if has_alternative else None)

def hyphenate_translation(translation, language):
    translation = translation.encode('utf-8')
    translation_rows = translation.split(b'\n')
    last_end_point_ref = [tree_sitter.Point(0, 0)]
    tree = tree_sitter.Parser(tree_sitter.Language(tree_sitter_typescript.language_tsx())).parse(translation, encoding='utf8')

    def get_text(start_point, end_point):
        rows = []

        for row in range(start_point.row, end_point.row + 1):
            if row == start_point.row and row == end_point.row:
                rows.append(translation_rows[row][start_point.column:end_point.column])
            elif row == start_point.row:
                rows.append(translation_rows[row][start_point.column:])
            elif row == end_point.row:
                rows.append(translation_rows[row][:end_point.column])
            else:
                rows.append(translation_rows[row])

        return b'\n'.join(rows).decode('utf-8')

    def get_parent_types(node):
        parent = node.parent
        parent_types = []

        while parent != None:
            parent_types.append(parent.type)
            parent = parent.parent

        return list(reversed(parent_types))

    def process_node(node, last_end_point_ref, do_hyphenate):
        output = []

        if node.child_count == 0:
            prefix = get_text(last_end_point_ref[0], node.start_point)
            text = get_text(node.start_point, node.end_point)
            last_end_point_ref[0] = node.end_point

            if (node.type == 'string_fragment' and do_hyphenate) or node.type == 'jsx_text':
                text = hyphenate(text, language)

            output += [prefix, text]
        else:
            do_hyphenate_children = do_hyphenate \
                                    or (node.type == 'object' \
                                    and get_parent_types(node) == ['program', 'lexical_declaration', 'variable_declarator', 'as_expression'] \
                                    and node.parent.parent.children[0].type == 'identifier' \
                                    and node.parent.parent.children[0].text in [b'translation_de', b'translation_en'])

            for i, child in enumerate(node.children):
                do_hyphenate_child = do_hyphenate_children

                if do_hyphenate_child:
                    if node.type == 'pair' and node.parent.type == 'object' and i == 0 and child.type == 'string':
                        # don't hyphenate object string keys
                        do_hyphenate_child = False
                    elif node.type == 'string' and node.parent.type == 'subscript_expression':
                        # don't hyphenate object subscripts with string keys
                        do_hyphenate_child = False
                    elif child.type in ['call_expression', 'jsx_attribute', 'literal_type']:
                        # don't hyphenate string arguments for function call and strings in JSX attributes and literal types
                        do_hyphenate_child = False

                output += process_node(child, last_end_point_ref, do_hyphenate_child)

        return output

    return ''.join(process_node(tree.root_node, last_end_point_ref, False)) + get_text(last_end_point_ref[0], tree.root_node.end_point)

def remove_files(path, filenames):
    path = os.path.abspath(path)

    for filename in filenames:
        try:
            os.remove(os.path.join(path, filename))
        except FileNotFoundError:
            pass

def remove_old_generated_files():
    remove_files("src/modules/meters_modbus_tcp", [
        "Modbus Value Type.uint8.enum",
        "meter_modbus_tcp_specs.h",
        "meter_modbus_tcp_specs.cpp",
        "meter_modbus_tcp_virtual_meter_enums.h",
        "meter_modbus_tcp_is.inc",
        "meter_modbus_tcp_is.cpp",
    ])

    remove_files("web/src/modules/meters_modbus_tcp", [
        "meter_modbus_tcp_specs.ts",
        "meter_modbus_tcp_specific_table_ids.rpl",
    ])

    remove_files("src/modules/meters_sun_spec", [
        "sun_spec_model_id.cpp",
        "sun_spec_model_id.h",
        "sun_spec_model_specs.h",
        "sun_spec_model_specs.cpp",
    ])

    remove_files("web/src/modules/meters_sun_spec", [
        "sun_spec_model_specs.ts",
    ])

    remove_files("src/modules/modbus_tcp_client", [
        "Modbus Value Type.uint8.enum",
    ])

    remove_files("src/modules/batteries_modbus_tcp", [
        "battery_modbus_tcp_specs.h",
        "battery_modbus_tcp_specs.cpp",
        "battery_modbus_tcp_setup.inc",
        "batteries_modbus_tcp_test.inc",
    ])

    remove_files("web/src/modules/batteries_modbus_tcp", [
        "battery_modbus_tcp_specs.ts",
        "battery_modbus_tcp_specific_table_ids.rpl",
    ])

    remove_files("src/modules/meters_api", [
        "presets.inc",
    ])

    remove_files("web/src/modules/meters_api", [
        "presets.ts",
    ])

    remove_files("src/modules/meters", [
        "meter_value_id.h",
        "meter_value_id.cpp",
        "meter_value_id.py",
        "meter_value_imexdiff.cpp",
    ])

    remove_files("web/src/modules/meters", [
        "meter_value_id.ts",
    ])

    remove_files("src/modules/pwa", [
        "manifest.json",
    ])

    remove_files("src/modules/ocpp", [
        "mvid_to_measurand.h",
        "mvid_to_measurand.cpp",
    ])

    remove_files("src/modules/mqtt_auto_discovery", [
        "mqtt_discovery_topics.h",
        "mqtt_discovery_topics.cpp",
    ])

    remove_files("src/modules/em_v1", [
        "energy_manager_debug.cpp",
    ])

    remove_files("src/modules/em_v2", [
        "energy_manager_debug.cpp",
    ])

    remove_files("src/modules/power_manager", [
        "power_manager_debug.cpp",
    ])

    remove_files("src/modules/network", [
        "unsafe_ports.cpp",
    ])

    for path in glob.glob("src/modules/*/module.cpp") + \
                glob.glob("src/modules/*/module_dependencies.h") + \
                glob.glob("src/modules/*/module_available.h") + \
                glob.glob("src/modules/*/module_available_end.h") + \
                glob.glob("src/modules/*/*.digest") + \
                glob.glob("src/modules/*/*.embedded.h") + \
                glob.glob("src/modules/*/*.embedded.cpp") + \
                glob.glob("web/src/modules/*/module_available.inc") + \
                glob.glob("web/src/modules/*/*.digest") + \
                glob.glob("web/src/modules/*/*.embedded.ts"):
        try:
            os.remove(path)
        except FileNotFoundError:
            pass


def remove_orphaned_enum_files():
    for path in glob.glob("src/modules/*/*.enum.previous") + \
                glob.glob("src/modules/*/*.enum.cpp") + \
                glob.glob("src/modules/*/*.enum.h") + \
                glob.glob("web/src/modules/*/*.enum.ts"):
        try:
            os.remove(path)
        except FileNotFoundError:
            pass

def remove_orphaned_union_files():
    for path in glob.glob("src/modules/*/*.union.cpp") + \
                glob.glob("src/modules/*/*.union.h") + \
                glob.glob("web/src/modules/*/*.union.ts"):
        try:
            os.remove(path)
        except FileNotFoundError:
            pass

def find_module_space(modules, name_space):
    index = 0
    for module in modules:
        if module.space == name_space:
            return module, index
        index += 1

    name_upper = '_'.join(name_space.split(' ')).upper()
    for module in modules:
        if module.upper == name_upper:
            print(f"Dependency error: Encountered incorrectly capitalized module '{name_space}'", file=sys.stderr)
            sys.exit(1)

    return None, -1

def get_finalized_list(list_name):
    injections = {}

    for entry in env.GetProjectOption(list_name + '_injections').splitlines():
        entry = entry.strip()

        if len(entry) == 0:
            continue

        placeholder, replacements = entry.split(':', 1)
        placeholder = placeholder.strip()
        replacements = [x.strip() for x in replacements.strip().split(',')]

        injections.setdefault(placeholder, []).extend(replacements)

    entries = []

    for entry in env.GetProjectOption(list_name).splitlines():
        entry = entry.strip()

        if len(entry) == 0:
            continue

        entry = entry.strip()
        m = re.match(r'^<([^>]+)>$', entry)

        if m == None:
            entries.append(entry)
        else:
            entries += injections.get(m.group(1), [])

    return entries

def preprocess_web(frontend_modules_under):
    with tfutil.ChangedDirectory('web'):
        try:
            shutil.rmtree('src_tfpp')
        except FileNotFoundError:
            pass

        for root, dirs, files in os.walk('src', followlinks=True):
            for name in files:
                src_path = pathlib.Path(root) / name

                if src_path.parts[:2] == ('src', 'modules') and src_path.parts[2] not in frontend_modules_under:
                    continue

                src_tfpp_path = pathlib.Path('src_tfpp', *src_path.parts[1:])

                if src_path.suffix in ['.ts', '.tsx']:
                    try:
                        tfpp_paths(src_path, src_tfpp_path)
                    except Exception as e:
                        print(f'Error: {e}', file=sys.stderr)
                        exit(42)
                else:
                    src_tfpp_path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src_path, src_tfpp_path)

def build_web(js_source_map, css_source_map, no_minify):
    with tfutil.ChangedDirectory(pathlib.Path('web', 'src_tfpp')):
        js_analyze = False

        build_dir = pathlib.Path('..', 'build')

        html_minifier_terser_options = [
            '--collapse-boolean-attributes',
            '--collapse-inline-tag-whitespace',
            '--collapse-whitespace',
            '--conservative-collapse',
            '--decode-entities',
            '--no-include-auto-generated-tags',
            '--minify-urls',
            '--prevent-attributes-escaping',
            '--process-conditional-comments',
            '--remove-attribute-quotes',
            '--remove-comments',
            '--remove-empty-attributes',
            '--remove-optional-tags',
            '--remove-redundant-attributes',
            '--remove-script-type-attributes',
            '--remove-style-link-type-attributes',
            '--sort-attributes',
            '--sort-class-name',
            '--trim-custom-fragments',
            '--use-short-doctype'
        ]

        try:
            shutil.rmtree(str(build_dir))
        except FileNotFoundError:
            pass

        build_dir.mkdir(parents=True)

        if sys.platform != 'win32':
            npx_args = ['uv', 'run', 'npx']
        else:
            npx_args = ['npx']

        print('tsc...')
        check_call(npx_args + [
            'tsc',
            '--build',
            'tsconfig.json'
        ], shell=sys.platform == 'win32')

        print('esbuild...')
        esbuild_args = npx_args + [
            'esbuild',
            'main.tsx',
            f'--metafile={build_dir / "meta.json"}',
            '--bundle',
            '--target=es6',
            '--alias:argon2-browser=../node_modules/argon2-browser/dist/argon2-bundled.min.js',
            '--alias:jquery=../node_modules/jquery/dist/jquery.slim.min',
            f'--outfile={build_dir / "bundle.min.js"}'
        ]

        if js_analyze:
            esbuild_args += ['--analyze']

        if js_source_map:
            esbuild_args += ['--sourcemap=inline']

        if not no_minify:
            esbuild_args += ['--minify']

        check_call(esbuild_args, shell=sys.platform == 'win32')

        print('sass...')
        scss_args = npx_args + [
            'sass',
            '--silence-deprecation',
            'color-functions,import,global-builtin,if-function'  # still used by bootstrap 5
        ]

        if not css_source_map:
            scss_args += ['--no-source-map']

        scss_args += [
            'main.scss',
            str(build_dir / 'main.css')
        ]

        check_call(scss_args, shell=sys.platform == 'win32')

        print('postcss...')
        check_call(npx_args + [
            'postcss',
            str(build_dir / 'main.css'),
            '-o',
            str(build_dir / 'main.min.css')
        ], shell=sys.platform == 'win32')

        if css_source_map:
            css_src = (build_dir / 'main.min.css').read_text(encoding='utf-8')
            css_map = b64encode((build_dir / 'main.min.css.map').read_bytes()).decode('ascii')

            (build_dir / 'main.min.css.map').unlink()

            css_src = css_src.replace('sourceMappingURL=main.min.css.map', f'sourceMappingURL=data:text/json;base64,{css_map}')

            (build_dir / 'main.min.css').write_text(css_src, encoding='utf-8')

        print('html-minifier-terser...')
        check_call(npx_args + [
            'html-minifier-terser'
        ] + html_minifier_terser_options + [
            '-o',
            str(build_dir / 'index.min.html'),
            'index.html'
        ], shell=sys.platform == 'win32')

def get_generated_files_index():
    generated_files = {}

    try:
        with open('generated_files_v2', 'r', encoding='utf-8') as f:
            for entry in f.read().replace('\\', '/').strip().split('\n'):
                parts = entry.split(' ', 1)

                generated_files[parts[1]] = parts[0]
    except FileNotFoundError:
        try:
            with open('generated_files', 'r', encoding='utf-8') as f:
                for generated_file in f.read().replace('\\', '/').strip().split('\n'):
                    generated_files[generated_file] = None
        except FileNotFoundError:
            pass

    return generated_files

def clear_generated_files_index():
    try:
        os.remove('generated_files')
    except FileNotFoundError:
        pass

    try:
        os.remove('generated_files_v2')
    except FileNotFoundError:
        pass

GENERATED_DIR_GLOBS = ['src/generated/*', 'src/modules/*/generated/*', 'web/src/generated/*', 'web/src/modules/*/generated/*']

def remove_all_generated_files():
    generated_files = get_generated_files_index()

    for generated_file in sorted(list(generated_files.keys()) + [x for pattern in GENERATED_DIR_GLOBS for x in glob.glob(pattern)]):
        if os.path.split(generated_file)[-1] == '__pycache__':
            continue

        try:
            os.remove(generated_file)
        except FileNotFoundError:
            pass

    clear_generated_files_index()

def remove_stale_generated_files():
    generated_files = get_generated_files_index()

    for generated_file in sorted([x for pattern in GENERATED_DIR_GLOBS for x in glob.glob(pattern)]):
        generated_file = generated_file.replace('\\', '/')

        if os.path.split(generated_file)[-1] == '__pycache__':
            continue

        if generated_file not in generated_files:
            try:
                os.remove(generated_file)
            except FileNotFoundError:
                pass

def check_generated_files():
    generated_files = get_generated_files_index()

    for generated_file, expected_digest in sorted(generated_files.items()):
        if expected_digest == None:
            continue

        try:
            with open(generated_file, 'rb') as f:
                actual_digest = hashlib.sha256(f.read()).hexdigest()
        except FileNotFoundError:
            print(f'Warning: Previously generated file {generated_file} is missing', file=sys.stderr)
            continue

        if actual_digest != expected_digest:
            print(f'Warning: Previously generated file {generated_file} was modified', file=sys.stderr)

def handle_build_cache():
    workspace_dir = pathlib.Path(env.subst('$PROJECT_WORKSPACE_DIR'))
    build_cache_dir = workspace_dir / 'build_cache'
    build_cache_limit = env.GetProjectOption("custom_build_cache_limit", None)  # < 0: disable, = 0: unlimited, > 0: drop least recently used entries when over this limit in byte, default: 1 GiB

    if build_cache_limit == None:
        build_cache_limit = 1024 * 1024 * 1024
    else:
        build_cache_limit = int(build_cache_limit)

    if build_cache_limit < 0:
        print('Build cache is disabled')

        try:
            shutil.rmtree(build_cache_dir)
        except FileNotFoundError:
            pass
    elif build_cache_limit > 0:
        build_cache_size = 0
        build_cache_entries = []  # (mtime, size, path)

        try:
            build_cache_subdirs = [x for x in build_cache_dir.iterdir() if x.is_dir()]
        except FileNotFoundError:
            build_cache_subdirs = []

        for build_cache_subdir in build_cache_subdirs:
            for root, dirs, files in build_cache_subdir.walk():
                for name in files:
                    path = root / name

                    try:
                        st = path.lstat()
                    except FileNotFoundError:
                        continue

                    build_cache_size += st.st_size

                    # SCons updates the mtime of a cache entry on every cache hit, so the mtime is the last time the entry was used
                    build_cache_entries.append((st.st_mtime, st.st_size, path))

        def format_size(size):
            return f'{int(size / build_cache_limit * 100)}% ({size / 1024 / 1024:.1f} MiB)'

        if build_cache_limit > build_cache_size:
            print(f'Build cache is {format_size(build_cache_size)} in use')
        else:
            build_cache_target = build_cache_limit * 0.9
            build_cache_size_before = build_cache_size
            build_cache_size_after = build_cache_size

            for _, size, path in sorted(build_cache_entries, key=lambda x: x[0]):
                if build_cache_size_after <= build_cache_target:
                    break

                try:
                    path.unlink()
                except FileNotFoundError:
                    pass
                except OSError as e:
                    print(f'Warning: Could not remove build cache entry {path}: {e}', file=sys.stderr)
                    continue

                build_cache_size_after -= size

            print(f'Build cache was {format_size(build_cache_size_before)} in use before, now is {format_size(build_cache_size_after)} in use')

    else:
        print('Build cache is unlimited')

    if build_cache_limit >= 0:
        build_cache_dir.mkdir(parents=True, exist_ok=True)
        env.CacheDir(str(build_cache_dir))


def main():
    if env.IsCleanTarget():
        remove_all_generated_files()
        return

    build = len(COMMAND_LINE_TARGETS) == 0 or any(x in COMMAND_LINE_TARGETS for x in ['upload', 'erase_upload', 'coredump', 'metrics', 'size'])

    if 'compiledb' in COMMAND_LINE_TARGETS:
        return

    handle_build_cache()

    # Enable this for class_size script
    #env.Append(CXXFLAGS=["-fdump-lang-class"])

    check_generated_files()
    clear_generated_files_index()
    remove_old_generated_files()
    remove_orphaned_enum_files()
    remove_orphaned_union_files()

    check_call(['uv', 'run', 'update_packages.py'])

    build_flags = env.GetProjectOption("build_flags")
    product_id = env.GetProjectOption("custom_product_id", None)
    options = env.GetProjectOption("custom_options", "")

    old_style_options = {}

    for key in ['name', 'manufacturer', 'manufacturer_full', 'manufacturer_user_agent', 'config_type', 'host_prefix', 'display_name', 'display_name_user_agent_override',
                'manual_url', 'apidoc_url', 'doc_base_url', 'firmware_url', 'firmware_update_url', 'remote_access_host', 'support_email', 'day_ahead_price_api_url',
                'solar_forecast_api_url', 'require_firmware_info']:
        value = env.GetProjectOption('custom_' + key, None)

        if value != None:
            old_style_options[key] = value

    if len(old_style_options) > 0:
        print('Warning: Use of old-style custom_* options detected! Trying to auto-convert to new-style custom_options!', file=sys.stderr)
        print('  ' + '\n  '.join([f'{key} = {value}' for key, value in old_style_options.items()]))

        product_id = old_style_options['name']
        del old_style_options['name']

        old_style_options.pop('manufacturer_user_agent', None)

        old_style_options['hostname_prefix'] = old_style_options['host_prefix']
        del old_style_options['host_prefix']

        old_style_options['product_name'] = old_style_options['display_name']
        del old_style_options['display_name']

        old_style_options.pop('display_name_user_agent_override', None)

        old_style_options['mqtt_api_doc_url'] = old_style_options['apidoc_url']
        del old_style_options['apidoc_url']

        old_style_options['warp_doc_base_url'] = old_style_options['doc_base_url']
        del old_style_options['doc_base_url']

        old_style_options['firmware_update_latest_url'] = old_style_options['firmware_url']
        del old_style_options['firmware_url']

        if 'firmware_update_url' in old_style_options:
            old_style_options['firmware_update_update_url'] = old_style_options['firmware_update_url']
            del old_style_options['firmware_update_url']

        if 'remote_access_host' not in old_style_options:
            old_style_options['remote_access_host'] = 'my.warp-charger.com'

    for key, value in old_style_options.items():
        if key not in ('require_firmware_info',):
            value = json.dumps(value)

        options += '\n' + key + ' = ' + value

    old_style_build_flags = {}

    for key in ['FIRMWARE_UPDATE_ENABLE_ROLLBACK', 'METERS_SLOTS', 'METERS_SLOT_0_DEFAULT_CLASS', 'POWER_MANAGER_DEFAULT_METER_SLOT', 'CHARGE_TRACKER_PDF_LOGO']:
        for build_flag in build_flags:
            if key in build_flag:
                old_style_build_flags[key.lower()] = build_flag.split(key + '=')[-1]

    if len(old_style_build_flags) > 0:
        print('Warning: Use of old-style build_flags detected! Trying to auto-convert to new-style custom_options!')
        print('  ' + '\n  '.join([f'{key} = {value}' for key, value in old_style_build_flags.items()]))

        if 'charge_tracker_pdf_logo' not in old_style_build_flags:
            old_style_build_flags['charge_tracker_pdf_logo'] = 'CHARGE_TRACKER_PDF_LOGO_WARP'

        for key, value in old_style_build_flags.items():
            if key == 'meters_slots':
                key = 'meters_max_slots'

            options += '\n' + key + ' = ' + value

    web_build_flags = env.GetProjectOption("custom_web_build_flags", "")
    old_style_web_build_flags = {}

    for key_value in web_build_flags.split('\n'):
        if len(key_value) == 0:
            continue

        key, value = key_value.split('=', 1)
        old_style_web_build_flags[key.strip().lower()] = value.strip()

    if len(old_style_web_build_flags) > 0:
        print('Warning: Use of old-style web_build_flags detected! Trying to auto-convert to new-style custom_options!', file=sys.stderr)
        print('  ' + '\n  '.join([f'{key} = {value}' for key, value in old_style_web_build_flags.items()]), file=sys.stderr)

        for key, value in old_style_web_build_flags.items():
            if key == 'meters_slots':
                key = 'meters_max_slots'

            options += '\n' + key + ' = ' + value

    build_timestamp = int(time.time())
    branding = env.GetProjectOption("custom_branding")
    frontend_debug = env.GetProjectOption("custom_frontend_debug") == "true"
    web_only = env.GetProjectOption("custom_web_only") == "true"
    prepare_only = "-DPREPARE_ONLY" in build_flags
    signature_preset = env.GetProjectOption("custom_signature_preset")
    split_esptool_ota = env.GetProjectOption("custom_split_esptool_ota") == "true"
    secure_boot = env.GetProjectOption("custom_secure_boot", "").replace('"', '')
    provisioning = env.GetProjectOption("custom_provisioning") == "true"
    monitor_speed = env.GetProjectOption("monitor_speed")
    nightly = "-DNIGHTLY" in build_flags

    if build:
        symlinks_to_remove = [
            f'build/{product_id}_firmware_latest.elf',
            f'build/{product_id}_firmware_latest_merged.bin',
            f'build/{product_id}_firmware_latest_esptool.bin',
            f'build/{product_id}_firmware_latest_ota.bin',
            'build/firmware_latest.elf',
            'build/firmware_latest_merged.bin',
            'build/firmware_latest_esptool.bin',
            'build/firmware_latest_ota.bin',
        ]

        glob_patterns_to_remove = [
            f'build/{product_id}_firmware_latest_esptool_secure_*.bin',
            'build/firmware_latest_esptool_secure_*.bin',
        ]

        for symlink in symlinks_to_remove:
            try:
                os.remove(symlink)
            except FileNotFoundError:
                pass

        for glob_pattern in glob_patterns_to_remove:
            symlinks = glob.glob(glob_pattern)

            for symlink in symlinks:
                try:
                    os.remove(symlink)
                except FileNotFoundError:
                    pass

    is_release = len(subprocess.run(["git", "tag", "--contains", "HEAD"], check=True, capture_output=True).stdout) > 0
    is_dirty = len(subprocess.run(["git", "diff", "HEAD"], check=True, capture_output=True).stdout) > 0
    dirty_suffix = ""
    git_url = subprocess.run(["git", "config", "--get", "remote.origin.url"], check=True, capture_output=True).stdout.decode("utf-8").strip()
    git_commit_id = subprocess.run(["git", "rev-parse", "--short=15", "HEAD"], check=True, capture_output=True).stdout.decode("utf-8").strip()
    git_commit_id_full = subprocess.run(["git", "rev-parse", "HEAD"], check=True, capture_output=True).stdout.decode("utf-8").strip()
    branch_name = subprocess.run(["git", "branch", "--show-current"], check=True, capture_output=True).stdout.decode("utf-8").strip()

    if is_dirty or not is_release:
        if branch_name == "master":
            dirty_suffix = '_' + git_commit_id
        else:
            # This is needed in order to be able to build on branches that contain slashes e.g. dependabot pull-requests
            safe_branch_name = re.sub(r'[^A-Za-z0-9.-]+', '-', branch_name)
            dirty_suffix = '_' + git_commit_id + "_" + safe_branch_name

    try:
        changelog_id = env.GetProjectOption("custom_changelog_id_override", product_id)
        version_oldest, version = get_changelog_version(changelog_id)
    except Exception as e:
        print('Error: Could not get changelog version: {0}'.format(e))
        sys.exit(1)

    beta = version[3] != "255"

    build_src_filter = ['+<*>', '-<empty.cpp>', '-<modules/*/tests/>']

    if not os.path.isdir("build"):
        os.makedirs("build")

    # Open <project_name>_wifi.json (example: esp32_ethernet_wifi.json) for custom default WIFI configuration.
    # If default_wifi.json is available it is used for all projects instead of <project_name>_wifi.json.
    # If no *_wifi.json is available the default as defined in Wifi::setup in the wifi.c is used.
    not_for_distribution = False
    is_from_default_wifi_json = False
    try:
        with open(os.path.join('default_wifi.json'), 'r', encoding='utf-8') as f:
            custom_wifi = json.loads(f.read())
            is_from_default_wifi_json = True
    except FileNotFoundError:
        try:
            with open(os.path.join(product_id + '_wifi.json'), 'r', encoding='utf-8') as f:
                custom_wifi = json.loads(f.read())
        except FileNotFoundError:
            custom_wifi = {}

    if 'mqtt_enable' in custom_wifi:
        build_flags.append('-DDEFAULT_MQTT_ENABLE={0}'.format(custom_wifi['mqtt_enable']))

    if 'mqtt_broker_host' in custom_wifi:
        build_flags.append('-DDEFAULT_MQTT_BROKER_HOST=\\"{0}\\"'.format(custom_wifi['mqtt_broker_host']))

    if 'mqtt_broker_port' in custom_wifi:
        build_flags.append('-DDEFAULT_MQTT_BROKER_PORT={0}'.format(custom_wifi['mqtt_broker_port']))

    if 'mqtt_broker_username' in custom_wifi:
        build_flags.append('-DDEFAULT_MQTT_BROKER_USERNAME=\\"{0}\\"'.format(custom_wifi['mqtt_broker_username']))

    if 'mqtt_broker_password' in custom_wifi:
        build_flags.append('-DDEFAULT_MQTT_BROKER_PASSWORD=\\"{0}\\"'.format(custom_wifi['mqtt_broker_password']))

    if 'ap_enable' in custom_wifi:
        build_flags.append('-DDEFAULT_WIFI_AP_ENABLE={0}'.format(custom_wifi['ap_enable']))

    if 'ap_fallback_only' in custom_wifi:
        build_flags.append('-DDEFAULT_WIFI_AP_FALLBACK_ONLY={0}'.format(custom_wifi['ap_fallback_only']))

    if 'ap_ssid' in custom_wifi:
        build_flags.append('-DDEFAULT_WIFI_AP_SSID="\\"{0}\\""'.format(custom_wifi['ap_ssid']))

    if 'ap_passphrase' in custom_wifi:
        # If password comes from the default_wifi.json it is not for distribution and the file is renamed accordingly
        not_for_distribution = is_from_default_wifi_json
        build_flags.append('-DDEFAULT_WIFI_AP_PASSPHRASE="\\"{0}\\""'.format(custom_wifi['ap_passphrase']))

    if 'sta_enable' in custom_wifi:
        build_flags.append('-DDEFAULT_WIFI_STA_ENABLE={0}'.format(custom_wifi['sta_enable']))

    if 'sta_ssid' in custom_wifi:
        build_flags.append('-DDEFAULT_WIFI_STA_SSID="\\"{0}\\""'.format(custom_wifi['sta_ssid']))

    if 'sta_passphrase' in custom_wifi:
        # If password comes from the default_wifi.json it is not for distribution and the file is renamed accordingly
        not_for_distribution = is_from_default_wifi_json
        build_flags.append('-DDEFAULT_WIFI_STA_PASSPHRASE="\\"{0}\\""'.format(custom_wifi['sta_passphrase']))

    if 'debug_fs_enable' in custom_wifi:
        build_flags.append('-DDEBUG_FS_ENABLE="\\"{0}\\""'.format(custom_wifi['debug_fs_enable']))

    if 'w_error' in custom_wifi and custom_wifi['w_error']:
        build_flags.append('-Werror')

    if any('-DDEBUG_FS_ENABLE' in f for f in build_flags):
        # Force not for distribution if file system access is enabled.
        # This is too dangerous to distribute, as one can access for example stored wifi passphrases
        # via /debug/fs/config/wifi_sta_config
        not_for_distribution = True

    env.Replace(BUILD_FLAGS=build_flags)

    if '-m32' in build_flags:
        # When compiling with -m32 then -m32 also needs to be passed to the linker.
        # Only passing -Wl,-melf_i386 is not enough to make the linker pick up the
        # correct versions of the system libraries
        env.Prepend(LINKFLAGS=['-m32'])

    version_str = "{}.{}.{}{}".format(*version[:3], f"-beta.{version[3]}" if version[3] != "255" else "")
    version_full_str = "{}+{:x}".format(version_str, build_timestamp)

    build_lines = []
    build_lines.append('#pragma once')
    build_lines.append('#include <stddef.h>')
    build_lines.append('#include <stdint.h>')
    build_lines.append('#define BUILD_VERSION_OLDEST_MAJOR {}'.format(version_oldest[0]))
    build_lines.append('#define BUILD_VERSION_OLDEST_MINOR {}'.format(version_oldest[1]))
    build_lines.append('#define BUILD_VERSION_OLDEST_PATCH {}'.format(version_oldest[2]))
    build_lines.append('#define BUILD_VERSION_OLDEST_BETA {}'.format(version_oldest[3]))
    build_lines.append('#define BUILD_VERSION_MAJOR {}'.format(version[0]))
    build_lines.append('#define BUILD_VERSION_MINOR {}'.format(version[1]))
    build_lines.append('#define BUILD_VERSION_PATCH {}'.format(version[2]))
    build_lines.append('#define BUILD_VERSION_BETA {}'.format(version[3]))
    build_lines.append('#define BUILD_VERSION_STRING "{}.{}.{}"'.format(*version))
    build_lines.append('#define BUILD_MONITOR_SPEED {}'.format(monitor_speed))
    build_lines.append('uint32_t build_timestamp();')
    build_lines.append('const char *build_timestamp_hex_str();')
    build_lines.append('const char *build_version_str();')
    build_lines.append('constexpr size_t build_version_str_len = {};'.format(len(version_str)))
    build_lines.append('const char *build_version_full_str();')
    build_lines.append('constexpr size_t build_version_full_str_len = {};'.format(len(version_full_str)))
    build_lines.append('const char *build_version_full_str_upper();')
    build_lines.append('const char *build_environment_name();')
    build_lines.append('const char *build_info_str();')
    build_lines.append('const char *build_filename_str();')
    build_lines.append('const char *build_commit_id_str();')
    build_lines.append('#define BUILD_CUSTOM_APP_DESC_MAGIC 0xBCDE6543')
    build_lines.append('#define BUILD_CUSTOM_APP_DESC_VERSION 1')
    build_lines.append('typedef struct {')
    build_lines.append('    uint32_t magic; // BUILD_CUSTOM_APP_DESC_MAGIC')
    build_lines.append('    uint8_t version; // BUILD_CUSTOM_APP_DESC_VERSION')
    build_lines.append('    uint8_t padding[3];')
    build_lines.append('    uint8_t fw_version_major;')
    build_lines.append('    uint8_t fw_version_minor;')
    build_lines.append('    uint8_t fw_version_patch;')
    build_lines.append('    uint8_t fw_version_beta;')
    build_lines.append('    uint32_t fw_build_timestamp;')
    build_lines.append('} build_custom_app_desc_t;')
    tfutil.write_file_if_different(os.path.join('src', 'build.h'), '\n'.join(build_lines))

    firmware_basename = '{}_firmware{}{}{}{}_{}_{:x}{}'.format(
        product_id,
        "-PROVISIONING" if provisioning else "",
        "-UNSIGNED" if len(signature_preset) == 0 else "",
        "-NIGHTLY" if nightly else "",
        "-WITH-WIFI-PASSPHRASE-DO-NOT-DISTRIBUTE" if not_for_distribution else "",
        "{}_{}_{}{}".format(*version[:3], f"_beta_{version[3]}" if version[3] != "255" else ""),
        build_timestamp,
        dirty_suffix,
    )

    build_lines = []
    build_lines.append('#include "build.h"')
    build_lines.append('uint32_t build_timestamp() {{ return {}; }}'.format(build_timestamp))
    build_lines.append('const char *build_timestamp_hex_str() {{ return "{:x}"; }}'.format(build_timestamp))
    build_lines.append('const char *build_version_str() {{ return "{}"; }}'.format(version_str))
    build_lines.append('const char *build_version_full_str() {{ return "{}"; }}'.format(version_full_str))
    build_lines.append('const char *build_version_full_str_upper() {{ return "{}"; }}'.format(version_full_str.upper()))
    build_lines.append('const char *build_environment_name() {{ return "{}"; }}'.format(env['PIOENV']))

    main_branch_info = ""
    if branch_name not in ["master", "main"]:
        try:
            # This fails if we are on a detached HEAD or an unpushed branch.
            main_branch_name = subprocess.run(["git", "symbolic-ref", "refs/remotes/origin/HEAD"], check=True, capture_output=True).stdout.decode("utf-8").strip().split('/')[-1]
            # For some reason we use 15 char long commit ids above? When in Rome...
            main_commit = subprocess.run(["git", "merge-base", "--fork-point", main_branch_name], check=True, capture_output=True).stdout.decode("utf-8").strip()[:15]
            main_branch_info = f";{main_branch_name}@{main_commit}"
        except subprocess.CalledProcessError:
            print("Failed to fetch main branch name or commit. Skipping")

    build_lines.append('const char *build_info_str() {{ return "{};{}@{}{}"; }}'.format(git_url, branch_name, git_commit_id, main_branch_info))
    build_lines.append('const char *build_filename_str() {{ return "{}"; }}'.format(firmware_basename))
    build_lines.append('const char *build_commit_id_str() {{ return "{}"; }}'.format(git_commit_id))
    build_lines.append('static_assert(sizeof(build_custom_app_desc_t) == 16, "build_custom_app_desc_t has wrong size");')
    build_lines.append('extern const __attribute__((section(".rodata_custom_desc"))) build_custom_app_desc_t build_custom_app_desc = {')
    build_lines.append('    BUILD_CUSTOM_APP_DESC_MAGIC,')
    build_lines.append('    BUILD_CUSTOM_APP_DESC_VERSION,')
    build_lines.append('    {0, 0, 0},')
    build_lines.append('    BUILD_VERSION_MAJOR,')
    build_lines.append('    BUILD_VERSION_MINOR,')
    build_lines.append('    BUILD_VERSION_PATCH,')
    build_lines.append('    BUILD_VERSION_BETA,')
    build_lines.append('    {},'.format(build_timestamp))
    build_lines.append('};')
    tfutil.write_file_if_different(os.path.join('src', 'build.cpp'), '\n'.join(build_lines))
    del build_lines

    frontend_modules = [util.FlavoredName(x).get() for x in ['Web Server'] + get_finalized_list('custom_frontend_modules')]

    if nightly or beta:
        for frontend_module in frontend_modules:
            if frontend_module.space == "Debug":
                break
        else:
            frontend_modules.append(util.FlavoredName("Debug").get())

    branding_module = util.FlavoredName('Branding ' + branding).get()
    frontend_modules.append(branding_module)
    branding_mod_path = os.path.join('web', 'src', 'modules', branding_module.under)

    if not os.path.exists(branding_mod_path):
        print(f'Error: Branding module {branding} Branding missing')
        sys.exit(1)

    for filename in ['branding.ts', 'logo.png', 'favicon.png']:
        if not os.path.exists(os.path.join(branding_mod_path, filename)):
            print(f'Error: Branding module {branding} Branding does not contain {filename}')
            sys.exit(1)

    frontend_components = []
    for entry in get_finalized_list('custom_frontend_components'):
        m = re.match(r'^\s*([^|\$]+)(?:\s*\|\s*([^|\$]+))?(?:\s*\$\s*(Open|Close))?\s*$', entry)

        if m == None:
            print('Error: Invalid custom_frontend_components entry:', entry)
            sys.exit(1)

        module = util.FlavoredName(m.group(1).strip()).get()

        if module not in frontend_modules:
            print('Error: Unknown module in custom_frontend_components entry:', module.space)
            sys.exit(1)

        if m.group(2) != None:
            component = util.FlavoredName(m.group(2).strip()).get()
        else:
            component = module

        mode = m.group(3)

        frontend_components.append(FrontendComponent(module, component, mode))

    if nightly or beta:
        for frontend_component in frontend_components:
            if frontend_component.module.space == "Debug" and frontend_component.component.space == "Debug":
                break
        else:
            module = util.FlavoredName("Debug").get()
            component = module
            frontend_components.append(FrontendComponent(module, component, None))

    frontend_status_components = []
    for entry in get_finalized_list('custom_frontend_status_components'):
        parts = [x.strip() for x in entry.split('|')]

        if len(parts) == 1:
            module = util.FlavoredName(parts[0]).get()
            component = util.FlavoredName(parts[0] + ' Status').get()
        elif len(parts) == 2:
            module = util.FlavoredName(parts[0]).get()
            component = util.FlavoredName(parts[1]).get()
        else:
            print('Error: Invalid custom_frontend_status_components entry:', entry)
            sys.exit(1)

        if module not in frontend_modules:
            print('Error: Unknown module in custom_frontend_status_components entry:', module.space)
            sys.exit(1)

        frontend_status_components.append(FrontendStatusComponent(module, component))

    # Build ordered list of status provider IDs from frontend_components
    status_provider_order = []
    for fc in frontend_components:
        if fc.mode is not None:  # Skip group markers
            continue
        if fc.component.under not in status_provider_order:  # Avoid duplicates
            status_provider_order.append(fc.component.under)

    # Handle backend modules
    excluded_backend_modules = list(os.listdir('src/modules'))
    # The order 'Task Scheduler', 'Event Log', 'API' must be exactly this one:
    # API::setup migrates the config and expects that tasks can be scheduled and the logger is initialized
    backend_modules = [util.FlavoredName(x).get() for x in ['Task Scheduler', 'Event Log', 'API', 'Web Server', 'Rtc'] + get_finalized_list('custom_backend_modules')]

    if nightly or beta:
        for backend_module in backend_modules:
            if backend_module.space == "Debug":
                break
        else:
            backend_modules.append(util.FlavoredName("Debug").get())

    with tfutil.ChangedDirectory('src'):
        excluded_bindings = [pathlib.PurePath(x).as_posix() for x in glob.glob('bindings/brick_*') + glob.glob('bindings/bricklet_*')]

    excluded_bindings.remove('bindings/bricklet_unknown.h')
    excluded_bindings.remove('bindings/bricklet_unknown.c')

    def include_bindings(path):
        if not path.endswith('.h') and not path.endswith('.c') and not path.endswith('.cpp'):
            return

        with open(path, 'r', encoding='utf-8') as f:
            for line in f.readlines():
                m = p.match(line)

                if m != None:
                    binding = m.group(1)

                    if binding + '.h' in excluded_bindings:
                        excluded_bindings.remove(binding + '.h')

                    if binding + '.c' in excluded_bindings:
                        excluded_bindings.remove(binding + '.c')

    p = re.compile(r'#\s*include\s+[<"](bindings/brick(?:let)?_.*)\.h[>"]')

    deduplicated_modules = set()

    for backend_module in backend_modules:
        mod_path = os.path.join('src', 'modules', backend_module.under)

        if not os.path.exists(mod_path) or not os.path.isdir(mod_path):
            print("Backend module '{}' not found.".format(backend_module.space))
            sys.exit(1)

        if backend_module.space in deduplicated_modules:
            print(f"Duplicate backend module '{backend_module.space}' in environment", file=sys.stderr)
            sys.exit(1)
        else:
            deduplicated_modules.add(backend_module.space)

        for root, dirs, files in os.walk(mod_path, followlinks=True):
            for filename in files:
                include_bindings(os.path.join(root, filename))

        excluded_backend_modules.remove(backend_module.under)

    del deduplicated_modules

    for root, dirs, files in os.walk('src', followlinks=True):
        root_path = pathlib.PurePath(root)
        root_parents = [root_path] + list(root_path.parents)

        if pathlib.PurePath('src', 'bindings') in root_parents or pathlib.PurePath('src', 'modules') in root_parents:
            continue

        for filename in files:
            include_bindings(os.path.join(root, filename))

    for excluded_backend_module in excluded_backend_modules:
        build_src_filter.append('-<modules/{0}/*>'.format(excluded_backend_module))

    for excluded_binding in excluded_bindings:
        build_src_filter.append('-<{0}>'.format(excluded_binding))

    env.Replace(SRC_FILTER=[' '.join(build_src_filter)])

    all_backend_modules_upper = []
    for existing_backend_module in os.listdir(os.path.join('src', 'modules')):
        if not os.path.isdir(os.path.join('src', 'modules', existing_backend_module)):
            continue

        all_backend_modules_upper.append(existing_backend_module.upper())

    identifier_blacklist = ["system"]

    util.log("Generating module_dependencies.h from module.ini", flush=True)

    backend_module_instance_names = {}

    for backend_module in backend_modules:
        mod_path = os.path.join('src', 'modules', backend_module.under)
        info_path = os.path.join(mod_path, 'module.ini')
        instance_name = backend_module.under

        backend_module_instance_names[backend_module.space] = backend_module.under

        if not os.path.exists(info_path):
            print(f'Warning: {backend_module.under} has no module.ini file', file=sys.stderr)
        else:
            config = configparser.ConfigParser(inline_comment_prefixes=('#', ';'))
            config.read(info_path)

            if config.has_section('Common'):
                known_keys = set(['instancename'])
                unknown_keys = set(config['Common'].keys()).difference(known_keys)

                if len(unknown_keys) > 0:
                    print(f"Module error: '{backend_module.under}/module.ini contains unknown keys {unknown_keys}  ", file=sys.stderr)
                    sys.exit(1)

                instance_name = config['Common'].get('InstanceName', instance_name)

        if instance_name in identifier_blacklist:
            instance_name += '_'

        backend_module_instance_names[backend_module.space] = instance_name

        module_cpp  = f'// WARNING: This file is generated from "{info_path}" by pio_hooks.py\n\n'
        module_cpp += '#include <new>\n'
        module_cpp += '#include <type_traits>\n'
        module_cpp += '#include <utility>\n\n'
        module_cpp += f'#include "../{backend_module.under}.h"\n\n'
        module_cpp += 'template <class T> class no_destroy {\n'
        module_cpp += '  alignas(T) std::byte data[sizeof(T)];\n'
        module_cpp += 'public:\n'
        module_cpp += '  no_destroy() { new (data) T(); }\n'
        module_cpp += '};\n\n'
        module_cpp += f'no_destroy<{backend_module.camel}> {instance_name};\n'
        module_cpp += f'static_assert(sizeof({backend_module.camel}) == sizeof({instance_name}));\n\n'
        module_cpp += '// Enforce that all back-end modules implement the IModule interface.\n'
        module_cpp += '// If the static assertion below fails, you have to add the IModule\n'
        module_cpp += '// interface to your back-end module\'s class declaration:\n'
        module_cpp += '//\n'
        module_cpp += '// class MyModule final : public IModule\n'
        module_cpp += '// {\n'
        module_cpp += '//     // content here\n'
        module_cpp += '// }\n'
        module_cpp += f'static_assert(std::is_base_of_v<IModule, {backend_module.camel}>);\n'
        module_cpp += f'static_assert(std::is_final_v<{backend_module.camel}>);\n'

        util.write_generated_file(os.path.join(mod_path, 'generated', 'module.cpp'), module_cpp)

    for backend_module in backend_modules:
        mod_path = os.path.join('src', 'modules', backend_module.under)
        info_path = os.path.join(mod_path, 'module.ini')
        header_path_prefix = os.path.join(mod_path, 'generated', 'module_')

        generate_backend_module_dependencies_header(info_path, header_path_prefix, backend_module, backend_modules, all_backend_modules_upper, backend_module_instance_names)

    generate_backend_module_dependencies_header('src/main_dependencies.ini', 'src/main_', None, backend_modules, all_backend_modules_upper, backend_module_instance_names)

    tfutil.specialize_template("modules.cpp.template", os.path.join("src", "modules.cpp"), {
        '{{{imodule_extern_decls}}}': '\n'.join([f'extern IModule {backend_module_instance_names[x.space]};' for x in backend_modules]),
        '{{{imodules_count}}}': str(len(backend_modules)),
        '{{{imodules_array}}}': '\n    '.join([f'{{&{backend_module_instance_names[x.space]}, "{x.camel}"}},' for x in backend_modules]),
        '{{{module_init_config}}}': ',\n        '.join(f'{{"{x.under}", Config::Bool({backend_module_instance_names[x.space]}.initialized)}}' for x in backend_modules if not x.under.startswith("hidden_")),
    })

    # Generate options
    options_value = {}
    options_origin = {}

    def collect_module_options(module_type, mod_path_prefix, module):
        mod_path = os.path.join(mod_path_prefix, module.under)

        if not os.path.exists(mod_path) or not os.path.isdir(mod_path):
            print(f"{module_type.capitalize()} module {module.space} not found")
        else:
            info_path = os.path.join(mod_path, 'module.ini')

            if os.path.exists(info_path):
                config = configparser.ConfigParser(inline_comment_prefixes=('#', ';'))
                config.read(info_path)

                if config.has_section('Options'):
                    for key in config['Options']:
                        if not key.startswith(f'{module.under}_'):
                            print(f"{module_type.capitalize()} module {module.under} option {key} does not have module name prefix", file=sys.stderr)
                            sys.exit(1)

                        value = config['Options'][key]

                        if key in options_origin:
                            print(f"{module_type.capitalize()} module {module.under} redefines option {key} already defined in {options_origin[key]}", file=sys.stderr)
                            sys.exit(1)

                        options_value[key] = value
                        options_origin[key] = f'{module_type} module {module.under}'

    for backend_module in backend_modules:
        collect_module_options('backend', 'src/modules', backend_module)

    for frontend_module in frontend_modules:
        collect_module_options('frontend', 'web/src/modules', frontend_module)

    if len(options) > 0:
        for key_value in options.split('\n'):
            if len(key_value) == 0:
                continue

            if '=' not in key_value:
                print(f"Option {repr(key_value)} in environment is not <key>=<value>", file=sys.stderr)
                sys.exit(1)

            key, value = key_value.split('=', 1)
            key = key.strip()
            value = value.strip()

            if len(key) == 0:
                print(f"Option {key} in environment has empty key", file=sys.stderr)
                sys.exit(1)

            options_value[key] = value
            options_origin[key] = 'environment'

    assert 'product_id' not in options_value

    options_value['product_id'] = json.dumps(product_id)
    options_origin['product_id'] = 'pio_hooks.py'

    for suffix in ['warp', 'warp2', 'warp3', 'warp4', 'warp4_provisioning', 'energy_manager', 'energy_manager_v2', 'smart_energy_broker', 'eltako']:
        key = f'product_id_is_{suffix}'

        assert key not in options_value

        options_value[key] = '1' if product_id == suffix else '0'
        options_origin[key] = 'pio_hooks.py'

    options_value['product_id_is_warp_any'] = '1' if product_id in ['warp', 'warp2', 'warp3', 'warp4'] else '0'
    options_origin['product_id_is_warp_any'] = 'pio_hooks.py'

    options_value['build_is_signed'] = '1' if len(signature_preset) > 0 else '0'
    options_origin['build_is_signed'] = 'pio_hooks.py'

    assert 'manufacturer_upper' not in options_value

    options_value['manufacturer_upper'] = options_value['manufacturer'].upper()
    options_origin['manufacturer_upper'] = 'pio_hooks.py'

    manufacturer_user_agent = json.loads(options_value['manufacturer']).replace("²", "2").replace(" ", "_")
    manufacturer_user_agent.encode('ascii')

    assert re.match(r'^[ !#$%&\'\*+\.\^_`\|~0-9a-zA-Z-]+$', manufacturer_user_agent), manufacturer_user_agent
    assert 'manufacturer_user_agent' not in options_value

    options_value['manufacturer_user_agent'] = json.dumps(manufacturer_user_agent)
    options_origin['manufacturer_user_agent'] = 'pio_hooks.py'

    assert 'product_name_upper' not in options_value

    options_value['product_name_upper'] = options_value['product_name'].upper()
    options_origin['product_name_upper'] = 'pio_hooks.py'

    product_name_user_agent = json.loads(options_value['product_name']).replace("/", " ").replace(" ", "_")
    product_name_user_agent.encode('ascii')

    assert re.match(r'^[ !#$%&\'\*+\.\^_`\|~0-9a-zA-Z-]+$', product_name_user_agent), product_name_user_agent
    assert 'product_name_user_agent' not in options_value

    options_value['product_name_user_agent'] = json.dumps(product_name_user_agent)
    options_origin['product_name_user_agent'] = 'pio_hooks.py'

    options_value['under_construction'] = '1' if nightly or beta else '0'
    options_origin['under_construction'] = 'pio_hooks.py'

    for key, value in sorted(options_value.items()):
        if len(value) == 0:
            print(f"Option {key} in {options_origin[key]} has no value", file=sys.stderr)
            sys.exit(1)

    options_h = [
        '#ifdef OPTIONS_H',
        '#error "Overlapping options header includes! include options_end.h at the end of headers including options.h!"',
        '#endif\n',
        '#define OPTIONS_H\n',
        '#if defined(__GNUC__)',
        '#pragma GCC diagnostic push',
        '#pragma GCC diagnostic error "-Wundef"',
        '#endif\n',
    ]
    options_end_h = [
        '#if defined(__GNUC__)',
        '#pragma GCC diagnostic pop',
        '#endif\n',
        '#undef OPTIONS_H\n',
    ]
    options_ts = []
    options_inc = []
    options_key_ljust = max([len(key) for key in options_value.keys()])
    options_value_ljust = max([len(key) for key in options_value.values()])

    util.log('Options:')

    for key, value in sorted(options_value.items()):
        util.log(f'  {key.ljust(options_key_ljust)} = {str(value).ljust(options_value_ljust)} // from {options_origin[key]}')

        options_h.append(f'// from {options_origin[key]}')
        options_h.append(f'#define OPTIONS_{key.upper()}() {value}\n')

        options_end_h.append(f'#undef OPTIONS_{key.upper()}')

        if value in ['0', '1']:
            options_inc.append(f'// from {options_origin[key]}')
            options_inc.append(f'//#define OPTIONS_{key.upper()} {value}\n')

        if re.match(r'^(-?\d+|".*")$', value) == None:
            value = json.dumps(value)

        options_ts.append(f'// from {options_origin[key]}')
        options_ts.append(f'export const {key.upper()} = {value};\n')

    # Add STATUS_PROVIDER_ORDER to options.ts (generated from custom_frontend_components)
    options_ts.append('// Status provider order (generated from custom_frontend_components)')
    options_ts.append(f'export const STATUS_PROVIDER_ORDER: string[] = {json.dumps(status_provider_order)};\n')

    tfutil.write_file_if_different(os.path.join('src', 'options.h'), '// WARNING: This file is generated by pio_hooks.py\n\n' + '\n'.join(options_h))
    tfutil.write_file_if_different(os.path.join('src', 'options_end.h'), '// WARNING: This file is generated by pio_hooks.py\n\n' + '\n'.join(options_end_h))
    tfutil.write_file_if_different(os.path.join('web', 'src', 'options.ts'), '// WARNING: This file is generated by pio_hooks.py\n\n' + '\n'.join(options_ts))
    tfutil.write_file_if_different(os.path.join('web', 'src', 'options.inc'), '// WARNING: This file is generated by pio_hooks.py\n\n' + '\n'.join(options_inc))

    firmware_info_product_id_override = json.loads(options_value['firmware_info_product_id_override'])

    if len(firmware_info_product_id_override) > 0:
        firmware_info_product_id = firmware_info_product_id_override
    else:
        firmware_info_product_id = product_id

    firmware_info_product_name_override = json.loads(options_value['firmware_info_product_name_override'])

    if len(firmware_info_product_name_override) > 0:
        firmware_info_product_name = firmware_info_product_name_override
    else:
        firmware_info_product_name = json.loads(options_value['product_name'])

    # Handle frontend modules
    main_ts_entries = []
    pre_scss_paths = []
    post_scss_paths = []
    translation = collect_translation('web')

    all_frontend_modules_upper = []
    for existing_frontend_module in os.listdir(os.path.join('web', 'src', 'modules')):
        if not os.path.isdir(os.path.join('web', 'src', 'modules', existing_frontend_module)):
            continue

        all_frontend_modules_upper.append(existing_frontend_module.upper())

    deduplicated_modules = set()

    for frontend_module in frontend_modules:
        if frontend_module.space in deduplicated_modules:
            print(f"Duplicate frontend module '{frontend_module.space}' in environment", file=sys.stderr)
            sys.exit(1)
        else:
            deduplicated_modules.add(frontend_module.space)

        mod_path = os.path.join('web', 'src', 'modules', frontend_module.under)
        info_path = os.path.join(mod_path, 'module.ini')
        file_path_prefix = os.path.join(mod_path, 'generated', 'module_')

        generate_frontend_module_available_file(info_path, file_path_prefix, frontend_module, frontend_modules, all_frontend_modules_upper)

    del deduplicated_modules

    # Collect metadata
    options_dict = {}

    for key, value in options_value.items():
        if re.match(r'^(-?\d+|".*")$', value) != None:
            value = json.loads(value)

        options_dict[key] = value

    metadata = json.dumps({
        'product_id': product_id,
        'project_dir': env.subst('$PROJECT_DIR'),
        'build_dir': env.subst('$BUILD_DIR'),
        'firmware_basename': firmware_basename,
        'signature_preset': signature_preset,
        'split_esptool_ota': split_esptool_ota,
        'secure_boot': secure_boot,
        'backend_modules': [backend_module.under for backend_module in backend_modules],
        'frontend_modules': [frontend_module.under for frontend_module in frontend_modules],
        'branding_mod_path': os.path.abspath(branding_mod_path),
        'options': options_dict,
        'firmware_info_product_id': firmware_info_product_id,
        'firmware_info_product_name': firmware_info_product_name,
        'version': version,
        'version_full_str': version_full_str,
        'build_timestamp': build_timestamp,
        'pio_env': env['PIOENV'],
        'git_url': git_url,
        'git_commit': git_commit_id_full,
        'git_dirty': is_dirty,
    }, separators=(',', ':'))

    with open(os.path.join(env.subst('$BUILD_DIR'), 'metadata.json'), 'w', encoding='utf-8') as f:
        f.write(metadata)

    # Prepare backend modules
    for backend_module in backend_modules:
        mod_path = os.path.join('src', 'modules', backend_module.under)

        if os.path.exists(os.path.join(mod_path, "prepare.py")):
            util.log('Preparing backend module:', backend_module.space)

            with tfutil.ChangedDirectory(mod_path):
                check_call(['uv', 'run', 'prepare.py'], env=os.environ | {'PLATFORMIO_METADATA': metadata})

    # Prepare frontend modules
    for frontend_module in frontend_modules:
        mod_path = os.path.join('web', 'src', 'modules', frontend_module.under)

        if os.path.exists(os.path.join(mod_path, "prepare.py")):
            util.log('Preparing frontend module:', frontend_module.space)

            with tfutil.ChangedDirectory(mod_path):
                check_call(['uv', 'run', 'prepare.py'], env=os.environ | {'PLATFORMIO_METADATA': metadata})

    # API
    api_imports = []
    api_config_map_entries = []
    api_cache_entries = []
    module_counter = 0
    exported_interface_pattern = re.compile("export interface ([A-Za-z0-9$_]+)")
    exported_type_pattern = re.compile("export type ([A-Za-z0-9$_]+)")
    api_path_pattern = re.compile("//APIPath:([^\n]*)\n")

    for frontend_module in frontend_modules:
        mod_path = os.path.join('web', 'src', 'modules', frontend_module.under)

        if os.path.exists(os.path.join(mod_path, 'main.ts')) or os.path.exists(os.path.join(mod_path, 'main.tsx')):
            main_ts_entries.append(frontend_module.under)

        if os.path.exists(os.path.join(mod_path, 'api.ts')):
            api_path = os.path.join(mod_path, 'api.ts')

            with open(api_path, 'r', encoding='utf-8') as f:
                content = tfpp_lines(api_path, f.readlines())

            api_path = frontend_module.under + "/"

            found_api_exports = False

            for line in content:
                match = api_path_pattern.match(line)
                if match is not None:
                    api_path = match.group(1).strip()
                    continue

                match = exported_interface_pattern.match(line)
                if match is None:
                    match = exported_type_pattern.match(line)
                    if match is None:
                        continue

                found_api_exports = True

                type_ = match.group(1)
                api_suffix = type_.split("___")[0]

                api_config_map_entries.append("'{}{}': module_{}.{},".format(api_path, api_suffix, module_counter, type_))
                api_cache_entries.append("'{}{}': undefined as any,".format(api_path, api_suffix))

            if found_api_exports:
                api_module = "module_{}".format(module_counter)
                module_counter += 1

                api_imports.append("import * as {} from '../modules/{}/api';".format(api_module, frontend_module.under))

        for phase, scss_paths in [('pre', pre_scss_paths), ('post', post_scss_paths)]:
            scss_path = os.path.join(mod_path, phase + '.scss')

            if os.path.exists(scss_path):
                scss_paths.append(os.path.relpath(scss_path, 'web/src'))

        update_translation(translation, collect_translation(mod_path))
        update_translation(translation, collect_translation(mod_path, override=True), override=True)

    check_translation(translation)

    for path in glob.glob(os.path.join('web', 'src', 'ts', 'translation_*.ts')):
        os.remove(path)

    if len(translation) == 0:
        print('Error: Translation missing')
        sys.exit(1)

    tfutil.write_file_if_different(os.path.join('web', 'src', 'ts', 'translation.json'), json.dumps(translation, indent=4, ensure_ascii=False))

    with open(os.path.join(branding_mod_path, 'favicon.png'), 'rb') as f:
        favicon = b64encode(f.read()).decode('ascii')

    with open(os.path.join(branding_mod_path, 'logo.png'), 'rb') as f:
        logo_base64 = b64encode(f.read()).decode('ascii')

    with open(os.path.join(branding_mod_path, 'branding.ts'), 'r', encoding='utf-8') as f:
        branding_ts = f.read()

    with open(os.path.join(branding_mod_path, 'pre.scss'), 'r', encoding='utf-8') as f:
        color = f.read().split('\n')[1].split(' ')[1]
        if color.endswith(';'):
            color = color[:-1]

    with open(os.path.join('web', 'src', 'under_construction.gif'), 'rb') as f:
        under_construction_base64 = b64encode(f.read()).decode('ascii')

    tfutil.specialize_template(os.path.join("web", "index.html.template"), os.path.join("web", "src", "index.html"), {
        '{{{favicon}}}': favicon,
        '{{{theme_color}}}': color
    })

    navbar = []
    navbar_nesting = 0
    navbar_group = None
    navbar_mapping = []

    for frontend_component in frontend_components:
        if frontend_component[2] == 'Open':
            navbar.append(f'<{frontend_component[1].camel}Navbar group_ref={{this.{frontend_component[1].under}_ref}}>')
            navbar_nesting += 1
            navbar_group = frontend_component
        elif frontend_component[2] == 'Close':
            navbar.append(f'</{frontend_component[1].camel}Navbar>')
            navbar_nesting -= 1
            navbar_group = None
        else:
            navbar.append(f'{"   " * navbar_nesting}<{frontend_component[1].camel}Navbar />')

            if navbar_group != None:
                navbar_mapping.append((frontend_component[1].under, f'{navbar_group[1].under}_ref'))

    def has_status_component(x):
        return (x.component.space + " Status") in [y.component.space for y in frontend_status_components]

    def has_subpage_component(x):
        return (x.component.space.endswith(" Status") and x.component.space.removesuffix(" Status") in [y.component.space for y in frontend_components])

    tfutil.specialize_template(os.path.join("web", "app.tsx.template"), os.path.join("web", "src", "app.tsx"), {
        '{{{logo_base64}}}': logo_base64,
        '{{{under_construction_base64}}}': under_construction_base64,
        '{{{navbar_imports}}}': '\n'.join([f'import {{ {x.component.camel}Navbar }} from "./modules/{x.module.under}/main";' for x in frontend_components if x.mode != 'Close']),
        '{{{navbar}}}': '\n                                    '.join(navbar),
        '{{{navbar_refs}}}': '\n    '.join([f'{x.component.under}_ref = createRef();' for x in frontend_components if x.mode == 'Open']),
        '{{{navbar_refs_mapping}}}': '\n            '.join([f'{repr(x[0])}: this.{x[1]},' for x in navbar_mapping]),
        '{{{content_imports}}}': '\n'.join([f'import {{ {x.component.camel} }} from "./modules/{x.module.under}/main";' for x in frontend_components if x.mode == None]),
        '{{{content}}}': '\n                            '.join([f'<{x.component.camel}{f" status_ref={{this.{x.component.under}_status_ref}}" if has_status_component(x) else ""} />' for x in frontend_components if x.mode == None]),
        '{{{status_imports}}}': '\n'.join([f'import {{ {x.component.camel} }} from "./modules/{x.module.under}/main";' for x in frontend_status_components]),
        '{{{status}}}': '\n                                '.join([f'<{x.component.camel}{f" ref={{this.{x.component.under}_ref}}" if has_subpage_component(x) else "" } />' for x in frontend_status_components]),
        '{{{status_refs}}}': '\n    '.join([f'{x.component.under}_ref = createRef();' for x in frontend_status_components if has_subpage_component(x)]),
    })

    tfutil.specialize_template(os.path.join("web", "main.tsx.template"), os.path.join("web", "src", "main.tsx"), {
        '{{{module_imports}}}': '\n'.join(['import * as {0} from "./modules/{0}/main";'.format(x) for x in main_ts_entries]),
        '{{{modules}}}': ', '.join([x for x in main_ts_entries]),
        '{{{preact_debug}}}': 'import "preact/debug";' if frontend_debug else ''
    })

    tfutil.specialize_template(os.path.join("web", "main.scss.template"), os.path.join("web", "src", "main.scss"), {
        '{{{module_pre_imports}}}': '\n'.join(['@import "{0}";'.format(x.replace('\\', '/')) for x in pre_scss_paths]),
        '{{{module_post_imports}}}': '\n'.join(['@import "{0}";'.format(x.replace('\\', '/')) for x in post_scss_paths])
    })

    tfutil.specialize_template(os.path.join("web", "api_defs.ts.template"), os.path.join("web", "src", "ts", "api_defs.ts"), {
        '{{{imports}}}': '\n'.join(api_imports),
        '{{{module_interface}}}': ',\n    '.join('{}: boolean'.format(x.under) for x in backend_modules),
        '{{{config_map_entries}}}': '\n    '.join(api_config_map_entries),
        '{{{api_cache_entries}}}': '\n    '.join(api_cache_entries),
    })

    tfutil.specialize_template(os.path.join("web", "branding.ts.template"), os.path.join("web", "src", "ts", "branding.ts"), {
        '{{{logo_base64}}}': logo_base64,
        '{{{branding}}}': branding_ts,
    })

    translation_str = ''

    def format_translation(language, subtranslation, type_only, indent):
        output = ['{\n']

        assert isinstance(subtranslation, (dict, str)), type(subtranslation)

        for key, value in sorted(subtranslation.items()):
            output += [indent + '    ', key, ': ']

            if isinstance(value, dict):
                output += format_translation(language, value, type_only, indent + '    ')
            else:
                is_fragment = value.startswith("***START_FRAGMENT***") and value.endswith("***END_FRAGMENT***")
                is_string_function = value.startswith("/*SFN*/") and value.endswith("/*NF*/")
                is_fragment_function = value.startswith("/*FFN*/") and value.endswith("/*NF*/")
                is_backtick = value.startswith("***BACKTICK***") and value.endswith("***BACKTICK***")
                is_string = not is_fragment and not is_string_function and not is_fragment_function and not is_backtick

                if type_only:
                    if is_fragment:
                        output += ['VNode,\n']
                    elif is_string_function or is_fragment_function:
                        args = re.search(TSX_FUNCTION_ARGS_PATTERN, value).group(1)
                        result = "string" if is_string_function else "VNode"
                        output += ['({}) => {},\n'.format(args, result)]
                    else:
                        output += ['string,\n']
                else:
                    if is_fragment:
                        string = json_to_tsx(value)
                    elif is_string_function or is_fragment_function:
                        string = json_to_tsx(value)
                    elif is_backtick:
                        string = json_to_tsx(value)
                    else:
                        string = '"{0}"'.format(value.replace('"', '\\"'))

                    if is_string or is_string_function:
                        if match := re.search(r"<[^>]*>", value):
                            print("Found HTML tag {} in non-fragment value {}".format(match.group(0), value))

                    subtranslation[key] = string
                    output += [string, ',\n']

        output += [indent, '}']

        if len(indent) > 0:
            output += [',\n']

        return output

    def replace_placeholders_in_placeholders(language, output):
        replacement_made = True

        def lookup_translation(language, match):
            nonlocal replacement_made
            replacement_made = True
            path: list = match.group(1).split(".")
            tr = translation[language]

            while len(path) > 0:
                tr = tr[path.pop(0)]

            return tr

        while replacement_made:
            replacement_made = False
            for i, x in enumerate(output):
                x = re.sub(r'__\("([^"]+)"\)(?=[^\(])', lambda match: lookup_translation(language, match), x)
                # Simplify "a" + "b" to "ab"
                x = x.replace('" + "', '')

                # Simplify <>{"abc"}</> to abc
                x = re.sub(r'{<>\"([^"{]*)\"</>}', r'\g<1>', x)

                # Simplify {<>abc</>} to abc
                x = re.sub(r'{<>([^<{]*)</>}', r'\g<1>', x)

                # Simplify {"a"} to a
                x = re.sub(r'{\"([^"]*)\"}', r'\g<1>', x)

                output[i] = x
        return output

    translation_str += 'type Translation = ' + ''.join(format_translation('en', translation['en'], True, '')) + '\n\n'

    for language in sorted(translation):
        formatted = format_translation(language, translation[language], False, '')
        formatted = replace_placeholders_in_placeholders(language, formatted)
        formatted = 'const translation_{0}: Translation = {1} as const\n\n'.format(language, ''.join(formatted))
        translation_str += hyphenate_translation(formatted, language)

    translation_str += 'const translation: {[index: string]: Translation} = {\n'

    for language in sorted(translation):
        translation_str += '    "{0}": translation_{0},\n'.format(language)

    translation_str += '} as const\n'

    global additional_imports
    tfutil.specialize_template(os.path.join("web", "translation.tsx.template"), os.path.join("web", "src", "ts", "translation.tsx"), {
        '{{{additional_imports}}}': "".join(sorted(additional_imports)),
        '{{{translation}}}': translation_str,
    })

    if len(missing_hyphenations) > 0:
        print_missing_hyphenations()

    # Generate enums
    def generate_enums(directory, backend_module):
        for filename in os.listdir(directory):
            if not filename.endswith(".enum"):
                continue

            try:
                enum_name, enum_type, enum_values, enum_comments = util.parse_enum_spec(os.path.join(directory, filename))
            except Exception as e:
                print(f'Error: {e}')
                sys.exit(1)

            util.generate_enum(filename, backend_module, enum_name, enum_type, enum_values, ''.join(enum_comments))

    generate_enums('src', None)

    for backend_module in backend_modules:
        mod_path = os.path.join('src', 'modules', backend_module.under)

        if not os.path.exists(mod_path) or not os.path.isdir(mod_path):
            print("Backend module {} not found.".format(backend_module.space))
        else:
            generate_enums(mod_path, backend_module)

    # Generate unions
    for backend_module in backend_modules:
        mod_path = os.path.join('src', 'modules', backend_module.under)

        if not os.path.exists(mod_path) or not os.path.isdir(mod_path):
            print("Backend module {} not found.".format(backend_module.space))
        else:
            for filename in os.listdir(mod_path):
                if not filename.endswith(".union.py"):
                    continue

                filename_parts = filename.split('.')

                if len(filename_parts) != 3:
                    print('Error: Invalid union file "{}" in backend {}'.format(filename, mod_path))
                    sys.exit(1)

                union_name = util.FlavoredName(filename_parts[0]).get()

                spec: util.Union = util.import_from_path(f"{backend_module.under}_{union_name.under}", os.path.join(mod_path, filename)).spec
                spec.generate(backend_module)

    remove_stale_generated_files()

    # We assume all generated files are generated by this point
    if not build:
        return

    if env.GetProjectOption('custom_generate_compiledb', 'false') == 'true' and 'compiledb' not in COMMAND_LINE_TARGETS:
        print("Generating compile_commands.json")
        subprocess.run(["uv", "run", "pio", "run", "-s", "-e", env.subst('$PIOENV'), "-t", "compiledb"], check=True)

        print("Patching compile_commands.json")
        toolchain_dir = str(pathlib.Path(shutil.which('xtensa-esp32-elf-g++')).parent)

        replaced = re.sub(
             '\n        "command": "xtensa',
            f'\n        "command": "{toolchain_dir}{os.sep}xtensa',
            pathlib.Path('compile_commands.json').read_text())

        pathlib.Path('compile_commands.json').write_text(replaced)

    # Preprocessing web interface
    util.log('Preprocessing web interface')

    preprocess_web([x.under for x in frontend_modules])

    # Check translation completeness
    util.log('Checking translation completeness')

    with tfutil.ChangedDirectory('web'):
        check_call(['uv', 'run', 'check_translation_completeness.py'] + [x.under for x in frontend_modules])

    # Check translation override completeness
    util.log('Checking translation override completeness')

    with tfutil.ChangedDirectory('web'):
        check_call(['uv', 'run', 'check_override_completeness.py'])

    if prepare_only:
        print("Stopping build after prepare")
        sys.exit(0)

    # Build web interface
    util.log('Checking web interface dependencies')

    with open('pyproject.toml', 'rb') as f:
        pyproject_toml = tomllib.load(f)

    requires_node = pyproject_toml['tool']['pio-hooks']['requires-node']
    requires_npm = pyproject_toml['tool']['pio-hooks']['requires-npm']

    node_modules_src_paths = ['web/package-lock.json']

    # FIXME: Scons runs this script using exec(), resulting in __file__ being not available
    #node_modules_src_paths.append(__file__)

    node_modules_src_datas = [requires_node.encode('utf-8'), requires_npm.encode('utf-8')]

    node_modules_needs_update, node_modules_reason, node_modules_digest = util.check_digest(node_modules_src_paths, node_modules_src_datas, 'web', 'node_modules', env=env)
    node_modules_digest_paths = util.get_digest_paths('web', 'node_modules', env=env)

    if not node_modules_needs_update and os.path.exists('web/node_modules/tinkerforge.marker'):
        util.log('Web interface dependencies are up-to-date')
    else:
        if not os.path.exists('web/node_modules/tinkerforge.marker'):
            node_modules_reason = 'marker file missing'

        print('Web interface dependencies are not up-to-date ({0}), updating now'.format(node_modules_reason))

        util.remove_digest('web', 'node_modules', env=env)

        def clear_directory(path):
            if not os.path.exists(path):
                return

            with os.scandir(path) as entries:
                for entry in entries:
                    if entry.is_dir() and not entry.is_symlink():
                        shutil.rmtree(entry.path)
                    else:
                        os.remove(entry.path)

            if len(os.listdir(path)) == 0:
                return

            raise Exception('Failed to clear ' + path)

        # On Windows, for some unknown reason, sometimes a directory
        # stays or becomes non-empty during the shutil.rmtree call and
        # cannot be removed anymore. If that happens, just try again.
        #
        # Only clear (not remove) the node_modules directory,
        # in case it is a mount point, soft-, hardlink or in some other way special.
        attempts = 10
        for i in range(attempts):
            try:
                clear_directory('web/node_modules')
                break
            except:
                time.sleep(0.5)

                if i == attempts - 1:
                    raise

        with tfutil.ChangedDirectory('web'):
            if sys.platform != 'win32':
                node_version = None
                npm_version = None

                if shutil.which('node') != None:
                    try:
                        node_version = subprocess.check_output(['uv', 'run', 'node', '--version'], shell=sys.platform == 'win32', encoding='utf-8').split('\n')[0].lstrip('v').strip()
                    except subprocess.CalledProcessError:
                        pass

                if shutil.which('npm') != None:
                    try:
                        npm_version = subprocess.check_output(['uv', 'run', 'npm', '--version'], shell=sys.platform == 'win32', encoding='utf-8').split('\n')[0].strip()
                    except subprocess.CalledProcessError:
                        pass

                if node_version != requires_node or npm_version != requires_npm:
                    print(f'Found Node.js/NPM {node_version}/{npm_version}, requiring {requires_node}/{requires_npm}, installing {requires_node}/{requires_npm} now')

                    check_call(['uv', 'run', 'nodeenv', '-p', '-n', requires_node, '--with-npm', '--npm', requires_npm])

                check_call(['uv', 'run', 'npm', 'ci', '--audit=false', '--fund=false'], shell=sys.platform == 'win32')
            else:
                npm_version = subprocess.check_output(['npm', '--version'], shell=sys.platform == 'win32', encoding='utf-8').strip()

                m = re.fullmatch(r'(\d+)\.\d+\.\d+', npm_version)

                if m == None:
                    print('Error: npm version has unexpected format: {0}'.format(npm_version))
                    sys.exit(1)

                if int(m.group(1)) < 9:
                    print('Error: npm >= 9 required, found npm {0}'.format(npm_version))
                    sys.exit(1)

                check_call(['npm', 'ci', '--audit=false', '--fund=false'], shell=sys.platform == 'win32')

        with open('web/node_modules/tinkerforge.marker', 'wb') as f:
            pass

        util.store_digest(node_modules_digest, 'web', 'node_modules', env=env)

    util.log('Checking web interface')

    index_html_src_paths = []
    index_html_src_datas = []

    for filename in sorted(os.listdir('web')):
        path = os.path.join('web', filename)

        if os.path.isfile(path):
            index_html_src_paths.append(path)

    for root, dirs, files in sorted(os.walk('web/src', followlinks=True)):
        for filename in sorted(files):
            index_html_src_paths.append(os.path.join(root, filename))

    index_html_src_paths += node_modules_digest_paths

    for frontend_module in frontend_modules: # ensure changes to the frontend modules change the digest
        index_html_src_datas.append(frontend_module.under.encode('utf-8'))

    # FIXME: Scons runs this script using exec(), resulting in __file__ being not available
    #index_html_src_paths.append(__file__)

    index_html_needs_update, index_html_reason, index_html_digest = util.check_digest(index_html_src_paths, index_html_src_datas, 'src', 'index_html', env=env)

    if not index_html_needs_update and os.path.exists('src/index_html.embedded.h') and os.path.exists('src/index_html.embedded.cpp'):
        util.log('Web interface is up-to-date')
    else:
        if not os.path.exists('src/index_html.embedded.h') or not os.path.exists('src/index_html.embedded.cpp'):
            index_html_reason = 'embedded file missing'

        print('Web interface is not up-to-date ({0}), building now'.format(index_html_reason))

        util.remove_digest('src', 'index_html', env=env)

        try:
            shutil.rmtree('web/build')
        except FileNotFoundError:
            pass

        js_source_map = False
        css_source_map = False
        no_minify = False

        if frontend_debug:
            js_source_map = True
            css_source_map = True
            no_minify = True

        build_web(js_source_map, css_source_map, no_minify)

        with open('web/build/main.min.css', 'r', encoding='utf-8') as f:
            css = f.read()

        with open('web/build/bundle.min.js', 'r', encoding='utf-8') as f:
            js = f.read()

        with open('web/build/index.min.html', 'r', encoding='utf-8') as f:
            html = f.read()

        html = html.replace('<link href=css/main.css rel=stylesheet>', '<style rel=stylesheet>{0}</style>'.format(css))
        html = html.replace('<script src=js/bundle.js></script>', '<script>{0}</script>'.format(js))
        html_bytes = html.encode('utf-8')

        with open('web/build/index.standalone.html', 'wb') as f:
            f.write(html_bytes)

        util.embed_data(util.gzip_compress(html_bytes), 'src', 'index_html', 'char', 'size_t')
        util.store_digest(index_html_digest, 'src', 'index_html', env=env)

    if web_only:
        print('Stopping build after web')
        sys.exit(0)

main()
