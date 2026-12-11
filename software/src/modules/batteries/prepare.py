import tinkerforge_util as tfutil

tfutil.create_parent_module(__file__, 'software')

from software import util

util.generate_generator_lookup_table('Batteries', 'Battery')
