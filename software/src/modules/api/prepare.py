import sys
import tinkerforge_util as tfutil

tfutil.create_parent_module(__file__, 'software')

from software import util

# Collect all backend modules included in this firmware that implement the IAPIBackend interface
backends = []

for backend_module in util.get_env_metadata()['backend_modules']:
    class_name = util.find_backend_module_interface_implementation(backend_module, 'IAPIBackend', 'API backend')

    if class_name != None:
        backends.append((backend_module, class_name, util.get_backend_module_instance_name(backend_module)))

if len(backends) == 0:
    print('Firmware includes no API backend module', file=sys.stderr)
    sys.exit(1)

# The index of an API backend is used as bit index into the uint8_t updated flags of a Config
if len(backends) > 8:
    print(f'Firmware includes {len(backends)} API backend modules, but at most 8 are supported: {", ".join([backend_module for backend_module, _, _ in backends])}', file=sys.stderr)
    sys.exit(1)

file_lines = []
file_lines.append('// WARNING: This file is generated.\n\n')
file_lines.append('#pragma once\n\n')
file_lines.append('class IAPIBackend;\n\n')
file_lines.append(f'#define API_BACKEND_COUNT {len(backends)}\n\n')
file_lines.append(''.join([f'#define API_BACKEND_FLAG_{backend_module.upper()} (1 << {i})\n' for i, (backend_module, _, _) in enumerate(backends)]))
file_lines.append(f'#define API_BACKEND_FLAG_ALL ({" | ".join([f"API_BACKEND_FLAG_{backend_module.upper()}" for backend_module, _, _ in backends])})\n')
file_lines.append('\n')
file_lines.append('extern IAPIBackend *const api_backends[API_BACKEND_COUNT];\n')

util.write_generated_file('generated/api_backends.h', ''.join(file_lines))

file_lines = []
file_lines.append('// WARNING: This file is generated.\n\n')
file_lines.append('#include "api_backends.h"\n\n')
file_lines.append(''.join([f'#include "modules/{backend_module}/{backend_module}.h"\n' for backend_module, _, _ in backends]))
file_lines.append('\n')
file_lines.append(''.join([f'extern {class_name} {instance_name};\n' for _, class_name, instance_name in backends]))
file_lines.append('\n')
file_lines.append('extern IAPIBackend *const api_backends[API_BACKEND_COUNT] = {\n')
file_lines.append(''.join([f'    &{instance_name},\n' for _, _, instance_name in backends]))
file_lines.append('};\n')

util.write_generated_file('generated/api_backends.cpp', ''.join(file_lines))
