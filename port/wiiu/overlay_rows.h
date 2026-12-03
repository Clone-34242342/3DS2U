#pragma once

namespace wiiu::overlay {
struct Rows {
    int smooth, keyboard, states, network, backup, restore, restart, quit;

    constexpr Rows(bool cap, bool resumable, bool modern, bool reload)
        : smooth(modern ? (cap ? 9 : 8) : -1), keyboard(modern ? smooth + 1 : -1),
          states((cap ? 9 : 8) + 2 * modern), network(states + 2 * resumable),
          backup(modern ? network + 1 : -1),
          restore(modern ? network + 2 : -1),
          restart(modern && reload ? network + 3 : -1),
          quit(network + (modern ? 3 + reload : 1)) {}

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
