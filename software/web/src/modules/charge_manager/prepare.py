import tinkerforge_util as tfutil

tfutil.create_parent_module(__file__, 'software')

from software import util

meters_max_slots = 64 # TODO: de-hardcode once MAX_CONTROLLED_CHARGERS is an option

with open('api.ts', 'w', encoding='utf-8') as f:
    f.write(tfutil.specialize_template('api.ts.template_header', None, {}) + '\n')

    for i in range(meters_max_slots):
        f.write(tfutil.specialize_template('api.ts.template_fragment', None, {
            "{{{charger_id}}}": str(i),
        }) + '\n')
