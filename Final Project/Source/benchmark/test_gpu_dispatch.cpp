#include "gpu_dispatch.hpp"

#include <cassert>
#include <iostream>

int main() {
    assert(!gpu_dispatch(32, 32, 32, 0).tiled);
    assert(!gpu_dispatch(256, 256, 256, 1).tiled);
    assert(!gpu_dispatch(127, 129, 131, 17).tiled);
    const auto single = gpu_dispatch(512, 512, 512, 1);
    assert(single.tiled && single.bz == 4);
    const auto regular = gpu_dispatch(256, 256, 256, 10);
    assert(regular.tiled && regular.bz == 16);
    const auto short_x = gpu_dispatch(32, 1024, 1024, 10);
    assert(short_x.tiled && short_x.bz == 8);
    const auto short_y = gpu_dispatch(1024, 32, 1024, 10);
    assert(short_y.tiled && short_y.bz == 16);
    const auto irregular = gpu_dispatch(255, 257, 259, 17);
    assert(irregular.tiled && irregular.bz == 16);
    const auto large = gpu_dispatch(100000, 100000, 3, 2);
    assert(large.tiled && (large.bz == 8 || large.bz == 16));
    std::cout << "GPU dispatcher regression checks passed\n";
}
