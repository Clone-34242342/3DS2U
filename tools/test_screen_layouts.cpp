// port/wiiu/screen_layouts.h on every TV size a Wii U gives (480p, 720p, 1080p) and its GamePad: every screen a layout shows lies inside the
// display with its own shape, the two never overlap, the part of the GamePad a screen paints around it holds it and no part of the other
// screen's, the two parts cover the GamePad, a touch's corners land on the bottom screen's own, and the menu steps through every TV layout
// once. Built and run by tools/selftest.py.
#include <cstdio>
#include <cstdlib>

#include "screen_layouts.h"
#include "overlay_rows.h"

using screens::Rect;
static int failures;
#define CHECK(c, ...)                                  \
    do {                                               \
        if (!(c)) {                                    \
            printf("FAILED %s: ", #c);                 \
            printf(__VA_ARGS__);                       \
            printf("\n");                              \
            failures++;                                \
        }                                              \
    } while (0)

static bool inside(const Rect &r, unsigned w, unsigned h) { return r.w && r.h && r.x <= w && r.y <= h && r.w <= w - r.x && r.h <= h - r.y; }
static bool overlap(const Rect &a, const Rect &b) { return a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h; }
// the 3DS's top screen is 400x240, its bottom one 320x240: a rect of either keeps that shape within a pixel or two of rounding
static bool shaped(const Rect &r, int which) { return abs((int)(r.w * 240) - (int)(r.h * (which ? 320 : 400))) <= 2 * 240; }

int main() {
    const unsigned tvs[][2] = {{640, 480}, {854, 480}, {1280, 720}, {1920, 1080}};
    for (const auto &tv : tvs)
        for (int layout = 0; layout < screens::kTvLayouts; layout++) {
            Rect r[2];
            bool shown[2];
            for (int which = 0; which < 2; which++) {
                shown[which] = screens::tv_rect(layout, which, tv[0], tv[1], r[which]);
                if (shown[which]) {
                    CHECK(inside(r[which], tv[0], tv[1]), "TV %ux%u layout %d screen %d at %u,%u %ux%u", tv[0], tv[1], layout, which, r[which].x, r[which].y, r[which].w, r[which].h);
                    if (layout == 6)  // the top screen stretched: the whole TV
                        CHECK(!r[which].x && !r[which].y && r[which].w == tv[0] && r[which].h == tv[1], "TV %ux%u layout 6 is %ux%u", tv[0], tv[1], r[which].w, r[which].h);
                    else
                        CHECK(shaped(r[which], which), "TV %ux%u layout %d screen %d is %ux%u", tv[0], tv[1], layout, which, r[which].w, r[which].h);
                }
            }
            CHECK(shown[0] == (layout != 4) && shown[1] == (layout != 0 && layout != 6), "TV layout %d shows top %d bottom %d", layout, shown[0], shown[1]);
            if (shown[0] && shown[1]) CHECK(!overlap(r[0], r[1]), "TV %ux%u layout %d: the screens overlap", tv[0], tv[1], layout);
        }

    Rect top_4x3;
    CHECK(screens::tv_rect(0, 0, 640, 480, top_4x3) &&
          top_4x3.x == 0 && top_4x3.y == 48 && top_4x3.w == 640 && top_4x3.h == 384,
          "4:3 top-only should center the largest aspect-correct image");

    const unsigned dw = 854, dh = 480;
    for (int layout = 0; layout < screens::kPadLayouts; layout++) {
        Rect r[2], own[2];
        bool shown[2];
        for (int which = 0; which < 2; which++) {
            shown[which] = screens::pad_rect(layout, which, dw, dh, r[which], own[which]);
            if (!shown[which]) continue;
            const Rect &a = r[which], &o = own[which];
            CHECK(inside(a, dw, dh), "GamePad layout %d screen %d at %u,%u %ux%u", layout, which, a.x, a.y, a.w, a.h);
            if (layout == 4)
                CHECK(!a.x && !a.y && a.w == dw && a.h == dh, "GamePad 16:9 does not fill the display: %u,%u %ux%u", a.x, a.y, a.w, a.h);
            else
                CHECK(shaped(a, which), "GamePad layout %d screen %d is %ux%u", layout, which, a.w, a.h);
            CHECK(inside(o, dw, dh) && o.x <= a.x && o.y <= a.y && a.x + a.w <= o.x + o.w && a.y + a.h <= o.y + o.h, "GamePad layout %d screen %d outside its part %u,%u %ux%u",
                  layout, which, o.x, o.y, o.w, o.h);
        }
        CHECK(shown[0] == (layout != 0) && shown[1] == (layout != 1 && layout != 4), "GamePad layout %d shows top %d bottom %d", layout, shown[0], shown[1]);
        if (shown[0] && shown[1]) {
            CHECK(!overlap(r[0], r[1]), "GamePad layout %d: the screens overlap", layout);
            CHECK(!overlap(own[0], own[1]), "GamePad layout %d: one screen paints over the other's part", layout);
        }
        if (layout == 3)  // side by side: one scale for both, touching, on one line
            CHECK(r[0].y == r[1].y && r[0].h == r[1].h && r[0].x + r[0].w == r[1].x, "GamePad side by side: top %u,%u %ux%u, bottom %u,%u %ux%u", r[0].x,
                  r[0].y, r[0].w, r[0].h, r[1].x, r[1].y, r[1].w, r[1].h);
        unsigned area = 0;  // the parts cover the GamePad, so nothing an earlier layout or the menu left there stays
        for (int which = 0; which < 2; which++) area += shown[which] ? own[which].w * own[which].h : 0;
        CHECK(area == dw * dh, "GamePad layout %d: its parts cover %u of %u pixels", layout, area, dw * dh);

        unsigned tx, ty;
        if (shown[1]) {
            const Rect &b = r[1];
            CHECK(screens::pad_touch(layout, b.x, b.y, dw, dh, tx, ty) && tx == 0 && ty == 0, "GamePad layout %d: the bottom screen's corner is %u,%u", layout, tx, ty);
            CHECK(screens::pad_touch(layout, b.x + b.w - 1, b.y + b.h - 1, dw, dh, tx, ty) && tx == 319 && ty == 239, "GamePad layout %d: the far corner is %u,%u",
                  layout, tx, ty);
            CHECK(!screens::pad_touch(layout, b.x + b.w, b.y, dw, dh, tx, ty), "GamePad layout %d: a touch right of the bottom screen counts", layout);
            if (b.x) CHECK(!screens::pad_touch(layout, b.x - 1, b.y, dw, dh, tx, ty), "GamePad layout %d: a touch left of the bottom screen counts", layout);
            if (b.y) CHECK(!screens::pad_touch(layout, b.x, b.y - 1, dw, dh, tx, ty), "GamePad layout %d: a touch above the bottom screen counts", layout);
        } else {
            for (unsigned y = 0; y < dh; y += 7)
                for (unsigned x = 0; x < dw; x += 7) CHECK(!screens::pad_touch(layout, x, y, dw, dh, tx, ty), "GamePad layout %d touches at %u,%u", layout, x, y);
        }
    }

    // the menu's TV line: every layout once each way round, back where it started; a number no layout has goes to the first
    for (int dir : {1, -1}) {
        bool seen[screens::kTvLayouts] = {};
        int layout = 0;
        for (int i = 0; i < screens::kTvLayouts; i++) {
            CHECK(layout >= 0 && layout < screens::kTvLayouts && !seen[layout], "the TV line (step %d) comes to %d twice", dir, layout);
            if (layout >= 0 && layout < screens::kTvLayouts) seen[layout] = true;
            layout = screens::next_tv_layout(layout, dir);
        }
        CHECK(layout == 0, "the TV line (step %d) ends at %d", dir, layout);
    }
    CHECK(screens::next_tv_layout(9, 1) == screens::kTvOrder[0], "an unknown layout steps to %d", screens::next_tv_layout(9, 1));

    for (int dir : {1, -1}) {
        bool seen[screens::kPadLayouts] = {};
        int layout = 0;
        for (int i = 0; i < screens::kPadLayouts; i++) {
            CHECK(layout >= 0 && layout < screens::kPadLayouts && !seen[layout], "the GamePad line (step %d) comes to %d twice", dir, layout);
            if (layout >= 0 && layout < screens::kPadLayouts) seen[layout] = true;
            layout = screens::next_pad_layout(layout, dir);
        }
        CHECK(layout == 0, "the GamePad line (step %d) ends at %d", dir, layout);
    }
    CHECK(screens::next_pad_layout(1, 1) == 4 && screens::next_pad_layout(4, -1) == 1,
          "the GamePad 16:9 choice must follow the top screen without renumbering saved layouts");
    CHECK(screens::next_pad_layout(9, 1) == screens::kPadOrder[0], "an unknown GamePad layout steps to %d", screens::next_pad_layout(9, 1));

    for (bool cap : {false, true})
        for (bool states : {false, true})
            for (bool home : {false, true}) {
                const wiiu::overlay::Rows modern(cap, states, true, home);
                const wiiu::overlay::Rows classic(cap, states, false, home);
                CHECK(classic.count() == 10 + cap + 2 * states + home, "classic menu rows shifted");
                CHECK(classic.smooth == -1 && modern.states == modern.smooth + 1,
                      "the actions do not follow the screen filter");
                CHECK(modern.quit == modern.network + 1 + home, "the remaining actions overlap");
                CHECK(modern.home == (home ? modern.quit - 1 : -1), "HOME visibility is wrong");
                CHECK(modern.network == modern.states + 2 * states, "checkpoint controls overlap another action");
                const wiiu::overlay::Rows debug(cap, states, true, home, true, true);
                CHECK(debug.dsp_test == debug.smooth + 1 && debug.states == debug.dsp_test + 1,
                      "the DSP test overlaps another setting");
                CHECK(debug.hit(427, int(debug.top(debug.dsp_test) + debug.height() / 2)) == debug.dsp_test,
                      "tap missed the DSP test");
                for (int row = 0; row < modern.count(); ++row) {
                    const int middle = (int)(modern.top(row) + modern.height() / 2);
                    CHECK(modern.hit(427, middle) == row, "tap missed menu row %d", row);
                    CHECK(modern.hit(814, middle) < 0, "tap outside the panel selected row %d", row);
                    CHECK(modern.hit(427, (int)(modern.top(row) + modern.height() + 2)) < 0,
                          "tap in a gap selected an action after row %d", row);
                }
            }

    for (bool classic : {false, true}) {
        const wiiu::overlay::Rows profile(true, true, !classic, true, true, true, true);
        CHECK(profile.render_mode == 9 && profile.dsp_test > profile.render_mode,
              "rendering mode overlaps the frame limiter or DSP setting");
        for (int row = 8; row < profile.count(); ++row)
            CHECK(profile.hit(427, int(profile.top(row) + profile.height() / 2)) == row,
                  "tap missed profile menu row %d", row);
    }

    if (failures) {
        printf("%d checks failed\n", failures);
        return 1;
    }
    printf("screen layouts: all TV and GamePad layouts right\n");
    return 0;
}
