#include "allocator.h"

#include "gcc_warnings.h"

size_t allocated_by_counting_allocator = 0;
size_t overhead_allocated_by_counting_allocator_heap = 0;
