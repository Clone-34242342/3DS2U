// One DSP voice: configuration parsing, buffer queue, decoding, resampling, filters, gains.
// The status semantics (buffer ids, dirty flag, position, enable) follow Citra/Azahar's DSP HLE,
// which applications have been observed to depend on.
#include <algorithm>

#include "dsp_hle.h"

#ifdef __WIIU__
namespace wiiu { bool av_timing_enabled(); }
namespace audio {
void probe_adpcm_buffer(const u8 *, u32, const s16[16], s16, s16);
bool adpcm_ahead_requested();
bool adpcm_ahead_can_submit();
bool prepare_adpcm_ahead(const u8 *, u32, const s16[16], s16, s16);
bool read_verified_adpcm(const u8 *, unsigned, size_t, const s16[16], hle::AdpcmState &, hle::Sample *);
}
#endif

namespace audio::hle {

static bool silent_gain(const std::array<float, 4> &gains) {
    return std::all_of(gains.begin(), gains.end(), [](float gain) { return gain == 0.0f; });
}

// ---- filters

void SourceFilters::reset_simple() {
    s_y1 = {};
    s_a1 = 0;
    s_b0 = 1 << 15;  // pass-through
}

void SourceFilters::reset_biquad() {
    b_x1 = b_x2 = b_y1 = b_y2 = {};
    b_a1 = b_a2 = b_b1 = b_b2 = 0;
    b_b0 = 1 << 14;  // pass-through
}

void SourceFilters::enable(bool simple, bool biquad) {
    simple_on = simple;
    biquad_on = biquad;
    if (!simple) reset_simple();
    if (!biquad) reset_biquad();
}

void SourceFilters::process(StereoFrame &f) {
    if (simple_on) {
        for (Sample &s : f) {
            for (int c = 0; c < 2; c++) {
                s64 acc = (s64)s_b0 * s[c] + (s64)s_a1 * s_y1[c];
                s32 y = (s32)std::clamp<s64>(acc >> 15, -32768, 32767);
                s_y1[c] = y;
                s[c] = (s16)y;
            }
        }
    }
    if (biquad_on) {
        for (Sample &s : f) {
            for (int c = 0; c < 2; c++) {
                s32 x0 = s[c];
                s64 acc = (s64)b_b0 * x0 + (s64)b_b1 * b_x1[c] + (s64)b_b2 * b_x2[c] +
                          (s64)b_a1 * b_y1[c] + (s64)b_a2 * b_y2[c];
                s32 y = (s32)std::clamp<s64>(acc >> 14, -32768, 32767);
                b_x2[c] = b_x1[c];
                b_x1[c] = x0;
                b_y2[c] = b_y1[c];
                b_y1[c] = y;
                s[c] = (s16)y;
            }
        }
    }
}

// ---- source

void Source::enqueue(const Buffer &b) {
    if (g_verbose >= 3) rt_log("[dsp] src %p queue id=%u paddr=%08x len=%u fmt=%d ch=%u%s enabled=%d\n", (void *)this, b.id, b.paddr, b.length, (int)b.format, b.channels, b.from_queue ? " (queue)" : " (embedded)", (int)st.enabled);
    // Lower buffer ids play first; equal ids keep their insertion order.
    auto it = std::upper_bound(st.queue.begin(), st.queue.end(), b.id,
                               [](u16 id, const Buffer &x) { return id < x.id; });
    st.queue.insert(it, b);
}

void Source::parse_config(SourceConfig &cfg, const s16 coeffs[16]) {
    const u32 d = cfg.dirty;
    if (!d) return;

    if (d & SRC_RESET) reset();
    if (d & SRC_PARTIAL_RESET) st.queue.clear();
    if (d & SRC_ENABLE_DIRTY) {
        st.enabled = cfg.enable != 0;
        if (!st.enabled) st.has_emitted = false;
    }
    if (d & SRC_SYNC_COUNT_DIRTY) st.sync_count = cfg.sync_count;
    if (d & SRC_RATE_DIRTY) {
        st.rate = cfg.rate_multiplier;
        if (!(st.rate > 0.0f) || st.rate > 1000.0f) st.rate = 1.0f;  // firmware outputs garbage
    }
    if (d & SRC_ADPCM_COEFFS_DIRTY) std::copy(coeffs, coeffs + 16, st.adpcm_coeffs.begin());
    for (int m = 0; m < 3; m++) {
        if (d & (SRC_GAIN0_DIRTY << m)) {
            st.gain_ramp_start[m] = st.gain[m];
            st.gain_ramp[m] = true;
            for (int c = 0; c < 4; c++) st.gain[m][c] = cfg.gain[m][c];
        }
    }
    if (d & SRC_FILTERS_ENABLED_DIRTY)
        st.filters.enable(cfg.filters_enabled & 1, (cfg.filters_enabled >> 1) & 1);
    if (d & SRC_SIMPLE_FILTER_DIRTY) {
        st.filters.s_b0 = cfg.simple_b0;
        st.filters.s_a1 = cfg.simple_a1;
    }
    if (d & SRC_BIQUAD_FILTER_DIRTY) {
        st.filters.b_a1 = cfg.biquad_a1;
        st.filters.b_a2 = cfg.biquad_a2;
        st.filters.b_b0 = cfg.biquad_b0;
        st.filters.b_b1 = cfg.biquad_b1;
        st.filters.b_b2 = cfg.biquad_b2;
    }
    if (d & SRC_INTERP_DIRTY) st.interp = (Interp)cfg.interpolation_mode;
    if (d & (SRC_FORMAT_DIRTY | SRC_EMBEDDED_DIRTY)) st.format = cfg.format();
    if (d & (SRC_MONO_STEREO_DIRTY | SRC_EMBEDDED_DIRTY)) st.channels = cfg.channels();

    // The play position only applies to the embedded buffer and defaults to 0.
    const u32 play_position = (d & SRC_PLAY_POSITION_DIRTY) ? cfg.play_position.get() : 0;

    if (d & SRC_PARTIAL_EMBEDDED_DIRTY) {
        // The application extended (or shortened) the buffer being played. PCM is read live from
        // guest memory, so only the bookkeeping changes. (ADPCM partial updates: unsupported.)
        if (st.cur_paddr && st.format != Format::ADPCM && (u8)st.format <= (u8)Format::PCM16 &&
            phys_range(st.cur_paddr & ~3u, 1)) {
            st.cur_length = cfg.length;
            st.cur_channels = st.channels;
            st.cur_format = st.format;
            st.cur_looping = (cfg.flags2 & 2) != 0;
            if (st.pos > st.cur_length) st.pos = 0;
            st.have_buffer = st.pos < st.cur_length;
        }
    }

    if (d & SRC_EMBEDDED_DIRTY) {
        if ((s32)cfg.length.get() >= 0) {  // games sometimes pass underflowed lengths
            Buffer b;
            b.paddr = cfg.paddr;
            b.length = cfg.length;
            b.adpcm_yn[0] = cfg.adpcm_yn[0];
            b.adpcm_yn[1] = cfg.adpcm_yn[1];
            b.adpcm_dirty = cfg.flags2 & 1;
            b.looping = (cfg.flags2 & 2) != 0;
            b.id = cfg.buffer_id;
            b.channels = st.channels;
            b.format = st.format;
            b.from_queue = false;
            b.play_position = play_position;
            enqueue(b);
        }
    }

    if (d & SRC_BUFFER_QUEUE_DIRTY) {
        for (int i = 0; i < 4; i++) {
            if (!(cfg.buffers_dirty & (1 << i))) continue;
            const SourceBuffer &q = cfg.buffers[i];
            if ((s32)q.length.get() < 0) continue;
            Buffer b;
            b.paddr = q.paddr;
            b.length = q.length;
            b.adpcm_yn[0] = q.adpcm_yn[0];
            b.adpcm_yn[1] = q.adpcm_yn[1];
            b.adpcm_dirty = q.adpcm_dirty != 0;
            b.looping = q.is_looping != 0;
            b.id = q.buffer_id;
            b.channels = st.channels;
            b.format = st.format;
            b.from_queue = true;
            enqueue(b);
        }
        cfg.buffers_dirty = 0;
    }

    cfg.dirty = 0;
}

bool Source::dequeue() {
    if (st.queue.empty()) return false;
    Buffer b = st.queue.front();
    st.queue.erase(st.queue.begin());
    if (g_verbose >= 3) rt_log("[dsp] src %p play id=%u\n", (void *)this, b.id);

    if (b.adpcm_dirty) {
        st.adpcm.yn1 = (s16)b.adpcm_yn[0];
        st.adpcm.yn2 = (s16)b.adpcm_yn[1];
    }

    // The DSP's DMA ignores the low two address bits.
    const u32 addr = b.paddr & ~3u;
    const u64 len = b.length;
    u64 bytes = 0;
    switch (b.format) {
    case Format::PCM8: bytes = len * b.channels; break;
    case Format::PCM16: bytes = len * 2 * b.channels; break;
    case Format::ADPCM: bytes = (len + 13) / 14 * 8; break;
    default: bytes = ~0ull; break;
    }
    const u8 *p = bytes != ~0ull ? phys_range(addr, std::max<u64>(bytes, 1)) : nullptr;
    if (!p) {
        VLOG("dsp: source buffer id=%u at paddr %08x (len %u fmt %d) is invalid\n", b.id, b.paddr,
             b.length, (int)b.format);
        st.have_buffer = false;
        return true;
    }
#ifdef __WIIU__
    if (b.format == Format::ADPCM && b.channels == 1 && !b.looping &&
        b.play_position == 0 && st.rate == 1.0f)
        audio::probe_adpcm_buffer(p, b.length, st.adpcm_coeffs.data(), st.adpcm.yn1, st.adpcm.yn2);
#endif
    // ADPCM is decoded incrementally by fetch() (from the start, even with a play position), so a
    // long buffer does not stall one frame; PCM is read straight from guest memory.
    st.decoded.clear();
    st.adpcm_decoded = 0;

    // The first playthrough starts at play_position, loops restart at 0.
    st.pos = b.has_played ? 0 : std::min(b.play_position, b.length);
    st.cur_paddr = b.paddr;
    st.cur_length = b.length;
    st.cur_channels = b.channels;
    st.cur_format = b.format;
    st.cur_looping = b.looping;
    st.current_buffer_id = b.id;
    st.last_buffer_id = 0;
    st.buffer_update = b.from_queue && !b.has_played;
    st.have_buffer = st.pos < st.cur_length;

    if (b.looping) {
        b.has_played = true;
        enqueue(b);
    }
    return true;
}

size_t Source::fetch(Sample *out, size_t max) {
    max = std::min<size_t>(max, cur_remaining());
    if (max == 0) return 0;
    if (st.cur_format == Format::ADPCM) {
        const auto decode = [&](const u8 *data, u32 first, size_t count, AdpcmState &state, Sample *dst) {
#ifdef __WIIU__
            if (audio::read_verified_adpcm(data, first, count, st.adpcm_coeffs.data(), state, dst)) return;
#endif
            decode_adpcm(data, count, st.adpcm_coeffs.data(), state, dst);
        };
#if defined(__WIIU__) && !defined(RECOMP_RESUMABLE)
        // Keep the predictor at the start of the current codec frame.
        // Interpolation may ask for samples it doesn't consume, so decode any
        // look-ahead with a copy of that predictor.
        constexpr u32 frame_samples = 14, frame_bytes = 8;
        const u32 start = st.pos / frame_samples * frame_samples;
        const u32 end = st.pos + static_cast<u32>(max);
        const u8 *data = phys_range(st.cur_paddr & ~3u,
                                     (static_cast<u64>(end) + frame_samples - 1) / frame_samples * frame_bytes);
        if (!data) return 0;
        Sample frame[frame_samples];
        while (st.adpcm_decoded < start) {
            decode(data + st.adpcm_decoded / frame_samples * frame_bytes, st.adpcm_decoded,
                   frame_samples, st.adpcm, frame);
            st.adpcm_decoded += frame_samples;
        }
        auto predictor = st.adpcm;
        const u32 offset = st.pos - start;
        const u32 first_end = std::min(end, start + frame_samples);
        decode(data + start / frame_samples * frame_bytes, start, first_end - start, predictor, frame);
        std::copy_n(frame + offset, first_end - st.pos, out);
        if (first_end < end)
            decode(data + first_end / frame_samples * frame_bytes, first_end, end - first_end,
                   predictor, out + first_end - st.pos);
        // Processing the final sample commits this predictor in generate().
        st.decoded_end = predictor;
#else
        const u32 want = st.pos + (u32)max;
        if (st.adpcm_decoded < want) {
            const u32 upto = (u32)std::min<u64>(st.cur_length, (want + 13ull) / 14 * 14);
            const u8 *p = phys_range(st.cur_paddr & ~3u, ((u64)upto + 13) / 14 * 8);
            if (!p) return 0;
            st.decoded.resize(upto);
            decode(p + st.adpcm_decoded / 14 * 8, st.adpcm_decoded, upto - st.adpcm_decoded,
                   st.adpcm, st.decoded.data() + st.adpcm_decoded);
            st.adpcm_decoded = upto;
        }
        std::copy_n(st.decoded.begin() + st.pos, max, out);
#endif
        return max;
    }
    const u32 bps = (st.cur_format == Format::PCM16 ? 2 : 1) * st.cur_channels;
    const u8 *p = phys_range((st.cur_paddr & ~3u) + (u64)st.pos * bps, (u64)max * bps);
    if (!p) return 0;
    if (st.cur_format == Format::PCM16) decode_pcm16(st.cur_channels, p, max, out);
    else decode_pcm8(st.cur_channels, p, max, out);
    return max;
}

void Source::generate() {
    frame.fill({});
    timing.frames++;

    if (!st.have_buffer) {
        const bool boundary = st.cur_length && st.pos >= st.cur_length;
        if (dequeue()) {
            // Keep first-start latency, but a stream that already played must
            // consume its newly available buffer now. Returning here used to
            // add 160 silent samples after an otherwise recoverable shortage.
            if (!st.has_emitted || !st.have_buffer) {
                timing.blank_starts++;
                timing.boundary_blanks += boundary;
                return;
            }
        } else {
            timing.empty++;
            if (g_verbose >= 3) rt_log("[dsp] src %p empty after id=%u: off\n", (void *)this, st.current_buffer_id);
            st.enabled = false;
            st.has_emitted = false;
            st.buffer_update = true;
            st.last_buffer_id = st.current_buffer_id;
            st.current_buffer_id = 0;
            return;
        }
    }

#ifdef __WIIU__  // no thread-local storage in an RPX; one audio thread
    static std::vector<Sample> scratch;
#else
    thread_local std::vector<Sample> scratch;
#endif
#ifdef __WIIU__
    const bool profile = wiiu::av_timing_enabled();
#else
    const bool profile = g_verbose >= 3;
#endif
    const auto route_silent = [&](int bus) {
        return silent_gain(st.gain[bus]) && (!st.gain_ramp[bus] || silent_gain(st.gain_ramp_start[bus]));
    };
    const bool dry = profile && !st.filters.simple_on && !st.filters.biquad_on &&
        !route_silent(0) && route_silent(1) && route_silent(2);
    bool mono_pcm = profile;
    size_t outi = 0;
    int dequeues = 0;
    while (outi < frame.size()) {
        if (!st.have_buffer) {
            if (++dequeues > 64 || !dequeue()) break;
            continue;
        }
        const size_t need = interp_input_needed(st.interp_state, st.rate, frame.size() - outi);
        const size_t take = std::min<size_t>(need, cur_remaining());
        if (scratch.size() < take) scratch.resize(take);
        if (fetch(scratch.data(), take) != take) {  // memory became invalid: drop the buffer
            st.have_buffer = false;
            continue;
        }
        mono_pcm = mono_pcm && st.cur_channels == 1 &&
            (st.cur_format == Format::PCM8 || st.cur_format == Format::PCM16);
        const size_t used = interpolate(st.interp_state, st.interp, st.rate, scratch.data(), take,
                                        frame.data(), outi, frame.size());
        st.pos += (u32)used;
        if (st.pos >= st.cur_length) {
#if defined(__WIIU__) && !defined(RECOMP_RESUMABLE)
            if (st.cur_format == Format::ADPCM) st.adpcm = st.decoded_end;
#endif
            st.have_buffer = false;
        }
    }

    timing.short_frames += outi < frame.size();
    if (outi && mono_pcm) {
        timing.mono_pcm++;
        if (dry) {
            timing.dry_mono_pcm++;
            timing.dry_mono_pcm_samples += outi;
        }
    }
    if (outi) st.has_emitted = true;
    st.filters.process(frame);
}

void Source::report_timing(unsigned index) {
    if (timing.frames)
        rt_log("[dsp-source] src %u frames %u blank starts %u (boundary %u) empty %u short %u; rate %.6f fmt %u channels %u length %u pos %u queued %u id %u; mono PCM %u dry mono PCM %u (%u output samples)\n",
            index, timing.frames, timing.blank_starts, timing.boundary_blanks, timing.empty, timing.short_frames,
            st.rate, (unsigned)st.cur_format, st.cur_channels, st.cur_length, st.pos, (unsigned)st.queue.size(), st.current_buffer_id,
            timing.mono_pcm, timing.dry_mono_pcm, timing.dry_mono_pcm_samples);
#ifdef __WIIU__
    if (timing.ahead_no_queue || timing.ahead_ineligible || timing.ahead_deadline ||
        timing.ahead_busy || timing.ahead_no_history || timing.ahead_considered)
        rt_log("[dsp-ahead] src %u no queue %u ineligible %u deadline %u busy %u inferred history %u handled %u\n",
               index, timing.ahead_no_queue, timing.ahead_ineligible, timing.ahead_deadline,
               timing.ahead_busy, timing.ahead_no_history, timing.ahead_considered);
#endif
    timing = {};
}

SourceStatus Source::tick(SourceConfig &cfg, const s16 coeffs[16], bool seen, bool publish) {
    if (seen) parse_config(cfg, coeffs);
    if (st.enabled) generate();
#ifdef __WIIU__
    const bool check_ahead = st.enabled && st.have_buffer && audio::adpcm_ahead_requested();
    if (check_ahead && st.queue.empty())
        ++timing.ahead_no_queue;
    if (check_ahead && !st.queue.empty() && !st.queue.front().predecode_considered) {
        Buffer &next = st.queue.front();
        // Large buffers can still use an AX-decoded prefix. End it on a codec
        // frame boundary so CPU decoding can pick up with the same history.
        constexpr u32 max_ahead_samples = 14 * 1024;
        const u32 ahead_samples = std::min(next.length, max_ahead_samples);
        // AX decodes at 48 kHz, with one extra callback frame before the
        // samples are visible. Avoid spending work on a job due too soon.
        const float samples_until_decode = (ahead_samples / 48000.0f + 0.012f) * kSampleRate * st.rate;
        if (next.format != Format::ADPCM || next.channels != 1 ||
            next.looping || next.play_position || ahead_samples < 144) {
            ++timing.ahead_ineligible;
        } else if (cur_remaining() <= samples_until_decode) {
            ++timing.ahead_deadline;
        } else if (!adpcm_ahead_can_submit()) {
            ++timing.ahead_busy;
        } else {
            const auto *data = phys_range(next.paddr & ~3u, ((ahead_samples + 13) / 14) * 8);
            if (data) {
                const auto &coeff = st.adpcm_coeffs;
                // For a continuation, AX can decode ahead with a provisional
                // zero history. Reuse checks the live CPU history against the
                // cached history at each frame boundary before returning PCM.
                next.predecode_considered = audio::prepare_adpcm_ahead(data, ahead_samples, coeff.data(),
                    next.adpcm_dirty ? (s16)next.adpcm_yn[0] : 0,
                    next.adpcm_dirty ? (s16)next.adpcm_yn[1] : 0);
                if (next.predecode_considered) {
                    ++timing.ahead_considered;
                    if (!next.adpcm_dirty) ++timing.ahead_no_history;
                } else {
                    ++timing.ahead_busy;
                }
            }
        }
    }
#endif

    SourceStatus s;
    s.is_enabled = st.enabled;
    // A buffer change is reported in the next status the game is given, however many frames that takes. The game only acts on a
    // status whose "current buffer changed" flag is set: a change lost in a frame it never saw left Luigi's Mansion: Dark Moon, on a
    // stream that ran dry, with the voice off and its last buffers never finished, which it then queued again while they were still
    // in its list (a loop it walked forever).
    st.update_unpublished |= st.buffer_update;
    st.buffer_update = false;
    s.current_buffer_id_dirty = st.update_unpublished ? 1 : 0;
    if (publish) st.update_unpublished = false;
    s.sync_count = st.sync_count;
    s.buffer_position.set(st.pos);
    s.current_buffer_id = st.current_buffer_id;
    s.last_buffer_id = st.last_buffer_id;
    return s;
}

void Source::mix_into(QuadFrame &dst, int mix) {
    const auto &g = st.gain[mix];
    const bool ramp = st.gain_ramp[mix];
    const auto &g0 = st.gain_ramp_start[mix];
    if (!st.enabled || (silent_gain(g) && (!ramp || silent_gain(g0)))) {
        st.gain_ramp_start[mix] = g;
        st.gain_ramp[mix] = false;
        return;
    }
    if (!ramp) {
        for (int c = 0; c < 4; c++) {
            if (g[c] == 0.0f) continue;
            if (g[c] == 1.0f) {
                for (int i = 0; i < kFrameSamples; i++) dst[i][c] += frame[i][c & 1];
            } else {
                for (int i = 0; i < kFrameSamples; i++) dst[i][c] += (s32)(g[c] * frame[i][c & 1]);
            }
        }
        return;
    }
    constexpr float kRampScale = 1.0f / (float)(kFrameSamples - 1);
    for (int i = 0; i < kFrameSamples; i++) {
        float gc[4];
        const float t = (float)i * kRampScale;
        for (int c = 0; c < 4; c++) gc[c] = g0[c] + (g[c] - g0[c]) * t;
        // stereo -> quad: front L/R and back L/R
        dst[i][0] += (s32)(gc[0] * frame[i][0]);
        dst[i][1] += (s32)(gc[1] * frame[i][1]);
        dst[i][2] += (s32)(gc[2] * frame[i][0]);
        dst[i][3] += (s32)(gc[3] * frame[i][1]);
    }
    st.gain_ramp_start[mix] = g;
    st.gain_ramp[mix] = false;
}

}  // namespace audio::hle
