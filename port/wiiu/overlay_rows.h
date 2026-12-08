#pragma once

namespace wiiu::overlay {
struct Rows {
    int smooth, states, network, backup, restore, restart, home, storage, quit;

    constexpr Rows(bool cap, bool resumable, bool modern, bool reload, bool converter_home = false, bool shared_storage = false)
        : smooth(modern ? (cap ? 9 : 8) : -1),
          states((cap ? 9 : 8) + modern), network(states + 2 * resumable),
          backup(modern ? network + 1 : -1),
          restore(modern ? network + 2 : -1),
          restart(modern && reload ? network + 3 : -1),
          home(converter_home ? network + (modern ? 3 + reload : 1) : -1),
          storage(shared_storage ? network + (modern ? 3 + reload : 1) + converter_home : -1),
          quit(network + (modern ? 3 + reload : 1) + converter_home + shared_storage) {}

    constexpr int count() const { return quit + 1; }
    constexpr float height() const { return (330.0f - (count() - 1) * gap) / count(); }
    constexpr float top(int row) const { return first + row * (height() + gap); }

    constexpr int hit(int x, int y) const {
        if (x < 40 || x >= 814 || y < first) return -1;
        const int row = int((y - first) / (height() + gap));
        return row < count() && y < top(row) + height() ? row : -1;
    }

    static constexpr float first = 82, gap = 5;
};
}
