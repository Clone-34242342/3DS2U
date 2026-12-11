#pragma once

namespace wiiu::overlay {
struct Rows {
    int smooth, dsp_test, states, network, home, storage, quit;

    constexpr Rows(bool cap, bool resumable, bool modern, bool converter_home = false,
                   bool shared_storage = false, bool debug_dsp = false)
        : smooth(modern ? (cap ? 9 : 8) : -1),
          dsp_test(debug_dsp ? (cap ? 9 : 8) + modern : -1),
          states((cap ? 9 : 8) + modern + debug_dsp), network(states + 2 * resumable),
          home(converter_home ? network + 1 : -1),
          storage(shared_storage ? network + 1 + converter_home : -1),
          quit(network + 1 + converter_home + shared_storage) {}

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
