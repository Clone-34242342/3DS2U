#pragma once

namespace wiiu::overlay {
struct Rows {
    int render_mode, smooth, performance, states, network, home, storage, cheats, quit;

    constexpr Rows(bool cap, bool resumable, bool modern, bool converter_home = false,
                   bool shared_storage = false, bool performance_menu = false, bool render_profile = false,
                   bool has_cheats = false)
        : render_mode(render_profile ? 8 + cap : -1),
          smooth(modern ? 8 + cap + render_profile : -1),
          performance(performance_menu ? 8 + cap + render_profile + modern : -1),
          states(8 + cap + render_profile + modern + performance_menu), network(states + 2 * resumable),
          home(converter_home ? network + 1 : -1),
          storage(shared_storage ? network + 1 + converter_home : -1),
          cheats(has_cheats ? network + 1 + converter_home + shared_storage : -1),
          quit(network + 1 + converter_home + shared_storage + has_cheats) {}

    constexpr int count() const { return quit + 1; }
    constexpr bool adjustable(int row) const {
        return (row > 0 && row < states && row != performance) || (cheats >= 0 && row == cheats);
    }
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
