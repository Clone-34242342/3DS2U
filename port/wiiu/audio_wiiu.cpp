// Audio output: two looping AX voices (left and right) play ring buffers that the DSP HLE fills, on the TV and the GamePad.
#include <coreinit/cache.h>
#include <malloc.h>
#include <sndcore2/core.h>
#include <sndcore2/device.h>
#include <sndcore2/voice.h>

#include <algorithm>
#include <atomic>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <mutex>

#include "audio/host.h"
#include "audio/dsp_hle.h"
#include "audio_iface.h"
#include "wiiu.h"
#include "audio_ring.h"

namespace {
constexpr u32 RING = 8192;     // samples per channel
constexpr u32 CUSHION = 1600;  // aimed distance from what plays to what is written: about 50 ms
s16 *ring[2];
AXVoice *voice[2];
AXVoice *click_voice;
alignas(64) s16 click_pcm[768];
u32 write_pos;
bool playing;
bool initialized;
std::atomic<float> gain{1.0f};
u32 queue_min = RING, queue_max, wrapped_reads, low_recoveries, wrapped_recoveries;
std::mutex output_mutex;
// Bound diagnostic copy time. This is a capture limit, independent of title
// and of the full guest buffer length.
constexpr u32 kAdpcmProbeSamples = 14 * 1024;
constexpr size_t kAdpcmProbeBytes = kAdpcmProbeSamples / 14 * 8;
std::atomic<bool> adpcm_probe_armed{false};
AXVoice *adpcm_probe_voice;
u8 *adpcm_probe_buffer;
constexpr unsigned kProbeAux = 2;
constexpr unsigned kProbeAxFrameSamples = 144;
bool adpcm_probe_capture, adpcm_probe_audible, ring_audition_muted;

void set_ring_audition_mute(bool muted) {
    if (ring_audition_muted == muted) return;
    ring_audition_muted = muted;
    AXVoiceVeData volume{};
    volume.volume = muted ? 0 : 0x8000;
    for (auto *v : voice) {
        if (!v) continue;
        AXVoiceBegin(v);
        AXSetVoiceVe(v, &volume);
        AXVoiceEnd(v);
    }
}

std::atomic<unsigned> adpcm_probe_capture_samples{0};
std::atomic<unsigned> adpcm_probe_capture_peak{0};
constexpr unsigned kProbeCompareSamples = kProbeAxFrameSamples * 3;
constexpr unsigned kProbeCaptureCapacity =
    ((kAdpcmProbeSamples + kProbeAxFrameSamples - 1) / kProbeAxFrameSamples + 1) * kProbeAxFrameSamples;
std::atomic<s32> adpcm_probe_hardware[kProbeCaptureCapacity];
std::atomic<unsigned> adpcm_probe_written{0};
audio::hle::Sample adpcm_probe_reference[kAdpcmProbeSamples];
std::array<s16, 16> adpcm_probe_coefficients;
audio::hle::AdpcmState adpcm_probe_history;
unsigned adpcm_probe_reference_count;
uintptr_t adpcm_probe_source;
struct VerifiedAdpcm {
    std::array<u8, kAdpcmProbeBytes> bytes{};
    std::array<s16, 16> coefficients{};
    std::array<s16, kAdpcmProbeSamples> pcm{};
    audio::hle::AdpcmState initial_history{};
    unsigned count = 0;
    unsigned first_ax_sample = 0;
};
VerifiedAdpcm verified_adpcm;
std::atomic<unsigned> verified_adpcm_count{0};
std::atomic<uintptr_t> verified_adpcm_source{0};
std::atomic<bool> adpcm_probe_busy{false};
std::atomic<bool> verified_adpcm_enabled{false};
std::atomic<bool> adpcm_ahead_enabled{false};
bool adpcm_ahead_pending, adpcm_decoder_calibrated;
unsigned adpcm_calibration_matches;
int adpcm_verified_shift;
u32 verified_adpcm_samples;

void adpcm_probe_aux(void *channels, void *prefetch) {
    // This diagnostic owns the left TV channel of its dedicated aux bus.
    // Clear the samples before AX returns the bus to the audible mix.
    auto **pcm = static_cast<s32 **>(channels);
    auto *left = pcm[0];
    unsigned nonzero = 0;
    unsigned peak = 0;
    const unsigned start = adpcm_probe_written.load(std::memory_order_relaxed);
    if (prefetch) {
        // The verifier consumes raw PCM. Peak and nonzero counts are only
        // useful for manual diagnostics and do not belong on the AX thread.
        s32 any = 0;
        if (start < kProbeCaptureCapacity) {
            for (unsigned i = 0; i < kProbeAxFrameSamples; ++i) {
                const s32 value = left[i];
                any |= value;
                adpcm_probe_hardware[start + i].store(value, std::memory_order_relaxed);
            }
            if (start || any)
                adpcm_probe_written.store(start + kProbeAxFrameSamples, std::memory_order_release);
        }
        memset(left, 0, kProbeAxFrameSamples * sizeof(*left));
        return;
    }
    for (unsigned i = 0; i < kProbeAxFrameSamples; ++i) {
        const s32 value = left[i];
        peak = std::max(peak, (unsigned)(value < 0 ? -(s64)value : value));
        nonzero += value != 0;
        if (start < kProbeCaptureCapacity)
            adpcm_probe_hardware[start + i].store(value, std::memory_order_relaxed);
        left[i] = 0;
    }
    if (start < kProbeCaptureCapacity && (start || nonzero))
        adpcm_probe_written.store(start + kProbeAxFrameSamples, std::memory_order_release);
    if (nonzero) {
        adpcm_probe_capture_samples.fetch_add(nonzero, std::memory_order_relaxed);
        auto previous = adpcm_probe_capture_peak.load(std::memory_order_relaxed);
        while (peak > previous &&
               !adpcm_probe_capture_peak.compare_exchange_weak(previous, peak, std::memory_order_relaxed)) {}
    }
}

void report_adpcm_match() {
    const unsigned expected = adpcm_probe_reference_count;
    const unsigned captured = adpcm_probe_written.load(std::memory_order_acquire);
    if (!expected || captured < expected) return;
    auto history = adpcm_probe_history;
    const unsigned checked = adpcm_ahead_pending ? std::min(expected, kProbeCompareSamples) : expected;
    audio::hle::decode_adpcm(adpcm_probe_buffer, checked, adpcm_probe_coefficients.data(),
                             history, adpcm_probe_reference);
    // Compare the middle AX window, allowing one block of alignment in either
    // direction. Report exact unity-gain matches and error in PCM sample units.
    u64 best_error = ~u64{0};
    int best_shift = 0;
    const auto alignment_error = [&](unsigned start) {
        u64 error = 0;
        for (unsigned i = 0; i < kProbeAxFrameSamples; ++i) {
            const s64 delta = (s64)adpcm_probe_hardware[kProbeAxFrameSamples + i].load(std::memory_order_relaxed)
                            - adpcm_probe_reference[start + i][0];
            const u64 magnitude = delta < 0 ? -delta : delta;
            error += magnitude;

        }
        return error;
    };
    if (checked >= kProbeCompareSamples && captured >= kProbeCompareSamples) {
        if (adpcm_ahead_pending) {
            best_shift = adpcm_verified_shift;
            best_error = alignment_error(unsigned(best_shift + int(kProbeAxFrameSamples)));
        }
        for (unsigned start = 0; best_error && start <= kProbeAxFrameSamples * 2; ++start) {
            const u64 error = alignment_error(start);
            if (error < best_error) {
                best_error = error;
                best_shift = int(start) - int(kProbeAxFrameSamples);
            }
        }
    }
    // Use the inferred offset over the whole captured range. A comparison
    // that starts late is reported as partial even if all overlapping samples match.
    const unsigned first_ax = best_shift < 0 ? unsigned(-best_shift) : 0;
    const unsigned first_reference = best_shift > 0 ? unsigned(best_shift) : 0;
    const unsigned total = std::min(captured - first_ax, checked - first_reference);
    unsigned exact = 0;
    u64 peak = 0;
    for (unsigned i = 0; i < total; ++i) {
        const s64 delta = (s64)adpcm_probe_hardware[first_ax + i].load(std::memory_order_relaxed) -
                          adpcm_probe_reference[first_reference + i][0];
        const u64 magnitude = delta < 0 ? -delta : delta;
        peak = std::max(peak, magnitude);
        exact += delta == 0;
    }
    LOG("[audio] AX ADPCM %s comparison: shift %d, exact %u/%u of %u samples, peak error %llu\n",
        adpcm_ahead_pending ? "prefetch prefix" : "full", best_shift, exact, total, expected,
        (unsigned long long)peak);
    const unsigned missing_tail = expected - std::min(expected, captured - first_ax + first_reference);
    const bool verified_window = total >= kProbeAxFrameSamples && exact == total;
    if (verified_window && (!adpcm_ahead_pending || adpcm_decoder_calibrated)) {
        adpcm_verified_shift = best_shift;
        if (!adpcm_ahead_pending && expected >= kProbeCompareSamples &&
            total + kProbeAxFrameSamples >= expected) {
            // AX can omit an initial silent callback block. Two exact full
            // overlaps still qualify, while the unobserved prefix stays on CPU.
            adpcm_decoder_calibrated = !best_shift && total == expected
                ? true : ++adpcm_calibration_matches >= 2;
        }
        const unsigned kept = expected - missing_tail;
        const size_t bytes = ((kept + 13) / 14) * 8;
        std::copy_n(adpcm_probe_buffer, bytes, verified_adpcm.bytes.begin());
        verified_adpcm.coefficients = adpcm_probe_coefficients;
        verified_adpcm.initial_history = adpcm_probe_history;
        for (unsigned i = 0; i < first_reference; ++i)
            verified_adpcm.pcm[i] = adpcm_probe_reference[i][0];
        for (unsigned i = first_reference; i < kept; ++i)
            verified_adpcm.pcm[i] = (s16)adpcm_probe_hardware[first_ax + i - first_reference].load(std::memory_order_relaxed);
        verified_adpcm.first_ax_sample = first_reference;
        verified_adpcm.count = kept;
        verified_adpcm_source.store(adpcm_probe_source, std::memory_order_relaxed);
        verified_adpcm_count.store(kept, std::memory_order_relaxed);
    } else if (adpcm_ahead_pending && !verified_window) {
        // Require a new full comparison before trusting another prefix.
        adpcm_decoder_calibrated = false;
        adpcm_calibration_matches = 0;
    }
    adpcm_probe_reference_count = 0;
}

void clear_adpcm_probe_locked() {
    if (adpcm_probe_voice) AXFreeVoice(adpcm_probe_voice);
    adpcm_probe_voice = nullptr;
    adpcm_probe_busy.store(false, std::memory_order_relaxed);
    set_ring_audition_mute(false);
    adpcm_probe_audible = false;
    adpcm_ahead_pending = false;
    if (adpcm_probe_capture) {
        AXRegisterAuxCallback(AX_DEVICE_TYPE_TV, 0, kProbeAux, nullptr, nullptr);
        adpcm_probe_capture = false;
    }
    free(adpcm_probe_buffer);
    adpcm_probe_buffer = nullptr;
}

void start_voices() {
    for (int c = 0; c < 2; c++) {
        AXVoiceBegin(voice[c]);
        AXSetVoiceState(voice[c], AX_VOICE_STATE_PLAYING);
        AXVoiceEnd(voice[c]);
    }
    playing = true;
}

u32 play_pos() {
    AXVoiceOffsets off;
    AXGetVoiceOffsets(voice[0], &off);
    return off.currentOffset % RING;
}

void configure_ring_voice(AXVoice *target, int c, u32 offset) {
    AXVoiceBegin(target);
    AXSetVoiceType(target, 0);
    AXVoiceVeData ve{};
    ve.volume = 0x8000;
    AXSetVoiceVe(target, &ve);
    // channel 0 is left, channel 1 is right, on both devices
    AXVoiceDeviceMixData mix[6];
    memset(mix, 0, sizeof mix);
    mix[c].bus[0].volume = 0x8000;
    AXSetVoiceDeviceMix(target, AX_DEVICE_TYPE_TV, 0, mix);
    AXSetVoiceDeviceMix(target, AX_DEVICE_TYPE_DRC, 0, mix);
    AXVoiceOffsets off{};
    off.dataType = AX_VOICE_FORMAT_LPCM16;
    off.loopingEnabled = AX_VOICE_LOOP_ENABLED;
    off.loopOffset = 0;
    off.endOffset = RING - 1;
    off.currentOffset = offset;
    off.data = ring[c];
    AXSetVoiceOffsets(target, &off);
    AXSetVoiceSrcType(target, AX_VOICE_SRC_TYPE_LINEAR);
    AXSetVoiceSrcRatio(target, 32728.0f / AXGetInputSamplesPerSec());
    AXVoiceEnd(target);
}

constexpr int MENU_VOICES = 8;  // the DS Virtual Console menu's (play_menu_sound)
AXVoice *menu_voice[MENU_VOICES];
int menu_next;

// The caller owns output_mutex, including rollback from partially completed startup.
void cleanup_locked() {
    playing = false;
    adpcm_probe_armed = false;
    verified_adpcm_enabled = false;
    adpcm_ahead_enabled = false;
    adpcm_decoder_calibrated = false;
    adpcm_calibration_matches = 0;
    verified_adpcm.count = verified_adpcm_samples = 0;
    verified_adpcm_count.store(0, std::memory_order_relaxed);
    clear_adpcm_probe_locked();
    for (AXVoice *&v : menu_voice)
        if (v) AXFreeVoice(v), v = nullptr;
    AXVoice *const mine[2] = {voice[0], voice[1]};
    voice[0] = voice[1] = nullptr;
    for (AXVoice *v : mine)
        if (v) AXFreeVoice(v);
    if (click_voice) {
        AXFreeVoice(click_voice);
        click_voice = nullptr;
    }
    if (initialized) AXQuit();
    initialized = false;
    for (s16 *&buffer : ring) {
        free(buffer);
        buffer = nullptr;
    }
    write_pos = 0;
}
}  // namespace

namespace audio {
void init() {
    std::lock_guard lock(output_mutex);
    if (initialized) return;
    AXInitParams params{};
    params.renderer = AX_INIT_RENDERER_48KHZ;
    params.pipeline = AX_INIT_PIPELINE_SINGLE;
    AXInitWithParams(&params);
    initialized = true;
    FILE *trial_marker = std::fopen("fs:/vol/content/ax-dsp-mixer", "rb");
    const bool packaged_trial = trial_marker != nullptr;
    if (trial_marker) std::fclose(trial_marker);
    const bool dsp_mixer_trial = (packaged_trial || wiiu::debug_flag("ax-dsp-mixer")) &&
                                 !wiiu::debug_flag("ax-default-mixer");
    if (dsp_mixer_trial) {
        // AX copies the default mixer into a voice when it acquires it.
        // The guest DSP HLE still produces the samples on the audio thread.
        const auto previous = AXSetDefaultMixerSelect(AX_VOICE_RENDERER_DSP);
        LOG("[audio] AX DSP mixer requested (previous mixer %d)\n", static_cast<int>(previous));
    }
    for (int c = 0; c < 2; c++) {
        ring[c] = (s16 *)memalign(64, RING * 2);
        if (!ring[c]) {
            LOG("[audio] cannot allocate ring buffer\n");
            cleanup_locked();
            return;
        }
        memset(ring[c], 0, RING * 2);
        DCFlushRange(ring[c], RING * 2);
        voice[c] = AXAcquireVoice(31, nullptr, nullptr);
        if (!voice[c]) {
            LOG("[audio] no voice available\n");
            cleanup_locked();
            return;
        }
        configure_ring_voice(voice[c], c, 0);
    }
    if (dsp_mixer_trial)
        LOG("[audio] AX voice renderers L=%u R=%u (0=DSP, 1=CPU, 2=auto)\n",
            voice[0]->renderer, voice[1]->renderer);
    write_pos = CUSHION;
}
bool set_output_renderer(bool dsp) {
    std::lock_guard lock(output_mutex);
    if (!initialized || !voice[0] || !voice[1] || ring_audition_muted) return false;
    const unsigned renderer = dsp ? AX_VOICE_RENDERER_DSP : AX_VOICE_RENDERER_CPU;
    if (voice[0]->renderer == renderer && voice[1]->renderer == renderer) return true;
    AXVoice *replacement[2]{};
    const int previous = AXSetDefaultMixerSelect(renderer);
    for (auto &v : replacement) v = AXAcquireVoice(31, nullptr, nullptr);
    AXSetDefaultMixerSelect(previous);
    if (!replacement[0] || !replacement[1] ||
        replacement[0]->renderer != renderer || replacement[1]->renderer != renderer) {
        for (auto *v : replacement) if (v) AXFreeVoice(v);
        return false;
    }
    const u32 offset = playing ? play_pos() : 0;
    for (int c = 0; c < 2; ++c) configure_ring_voice(replacement[c], c, offset);
    for (int c = 0; c < 2; ++c) {
        AXFreeVoice(voice[c]);
        voice[c] = replacement[c];
    }
    if (playing) start_voices();
    LOG("[audio] AX ring output switched to %s at sample %u\n", dsp ? "DSP" : "CPU", offset);
    return true;
}
static bool set_adpcm_probe_locked(bool armed, bool audible, bool prefetch = false) {
    adpcm_probe_armed = false;
    clear_adpcm_probe_locked();
    if (!armed) return true;
    if (!initialized || (audible && (!playing || gain.load(std::memory_order_relaxed) <= 0))) return false;
    adpcm_probe_buffer = (u8 *)memalign(64, kAdpcmProbeBytes);
    if (!adpcm_probe_buffer) return false;
    const int previous = AXSetDefaultMixerSelect(AX_VOICE_RENDERER_DSP);
    adpcm_probe_voice = AXAcquireVoice(8, nullptr, nullptr);
    AXSetDefaultMixerSelect(previous);
    if (!adpcm_probe_voice || adpcm_probe_voice->renderer != AX_VOICE_RENDERER_DSP) {
        clear_adpcm_probe_locked();
        return false;
    }
    // Keep the original muted cursor test if the callback bus is unavailable.
    AXAuxCallback current = nullptr;
    void *context = nullptr;
    adpcm_probe_capture_samples = 0;
    adpcm_probe_capture_peak = 0;
    adpcm_probe_written = 0;
    adpcm_probe_reference_count = 0;
    adpcm_probe_audible = audible;
    if (!audible && AXGetInputSamplesPerFrame() == kProbeAxFrameSamples &&
        AXGetAuxCallback(AX_DEVICE_TYPE_TV, 0, kProbeAux, &current, &context) == 0 && !current)
        adpcm_probe_capture = AXRegisterAuxCallback(AX_DEVICE_TYPE_TV, 0, kProbeAux, adpcm_probe_aux,
                                                   prefetch ? &adpcm_probe_written : nullptr) == 0;
    adpcm_probe_busy.store(true, std::memory_order_relaxed);
    adpcm_probe_armed = true;
    return true;
}

bool set_adpcm_probe(bool armed, bool audible = false) {
    std::lock_guard lock(output_mutex);
    return set_adpcm_probe_locked(armed, audible);
}

static void submit_adpcm_probe_locked(const u8 *data, u32 samples, const s16 coeffs[16],
                                      s16 yn1, s16 yn2, bool prefetch = false) {
    adpcm_probe_armed = false;
    adpcm_probe_source = prefetch ? reinterpret_cast<uintptr_t>(data) : 0;
    const u32 captured = std::min(samples, kAdpcmProbeSamples);
    const size_t bytes = ((captured + 13) / 14) * 8;
    memcpy(adpcm_probe_buffer, data, bytes);
    DCFlushRange(adpcm_probe_buffer, bytes);
    if (adpcm_probe_capture) {
        adpcm_probe_reference_count = captured;
        std::copy_n(coeffs, adpcm_probe_coefficients.size(), adpcm_probe_coefficients.begin());
        adpcm_probe_history = {yn1, yn2};
    }
    auto *v = adpcm_probe_voice;
    AXVoiceBegin(v);
    AXSetVoiceState(v, AX_VOICE_STATE_STOPPED);
    AXVoiceDeviceMixData routes[6]{};
    if (adpcm_probe_audible) routes[0].bus[0].volume = routes[1].bus[0].volume = 0x8000;
    AXSetVoiceDeviceMix(v, AX_DEVICE_TYPE_DRC, 0, routes);
    if (adpcm_probe_capture) routes[0].bus[kProbeAux + 1].volume = 0x8000;
    AXSetVoiceDeviceMix(v, AX_DEVICE_TYPE_TV, 0, routes);
    AXVoiceOffsets offsets{};
    offsets.dataType = AX_VOICE_FORMAT_ADPCM;
    offsets.loopingEnabled = AX_VOICE_LOOP_DISABLED;
    offsets.currentOffset = 2;
    offsets.endOffset = ((captured - 1) / 14) * 16 + (captured - 1) % 14 + 2;
    offsets.data = adpcm_probe_buffer;
    AXSetVoiceOffsets(v, &offsets);
    AXVoiceAdpcm state{};
    memcpy(state.coefficients, coeffs, sizeof(state.coefficients));
    state.predScale = data[0];
    state.prevSample[0] = yn1;
    state.prevSample[1] = yn2;
    AXSetVoiceAdpcm(v, &state);
    // Compare raw decoder samples, with both rate conversion and audible routing disabled.
    AXVoiceVeData ve{};
    ve.volume = adpcm_probe_audible
        ? (u16)(0x4000 * std::clamp(gain.load(std::memory_order_relaxed), 0.0f, 1.0f)) : 0x8000;
    AXSetVoiceVe(v, &ve);
    AXSetVoiceSrcType(v, adpcm_probe_audible ? AX_VOICE_SRC_TYPE_LINEAR : AX_VOICE_SRC_TYPE_NONE);
    AXSetVoiceSrcRatio(v, adpcm_probe_audible ? 32728.0f / AXGetInputSamplesPerSec() : 1.0f);
    if (adpcm_probe_audible) set_ring_audition_mute(true);
    AXSetVoiceState(v, AX_VOICE_STATE_PLAYING);
    AXVoiceEnd(v);
    LOG("[audio] AX ADPCM %s submitted %u of %u samples, end nibble %u\n",
        adpcm_probe_audible ? "audition" : "shadow", captured, samples, offsets.endOffset);
}

void probe_adpcm_buffer(const u8 *data, u32 samples, const s16 coeffs[16],
                        s16 yn1, s16 yn2) {
    if (!samples || !adpcm_probe_armed.load(std::memory_order_relaxed)) return;
    std::unique_lock lock(output_mutex, std::try_to_lock);
    if (lock && adpcm_probe_armed)
        submit_adpcm_probe_locked(data, samples, coeffs, yn1, yn2);
}

bool set_adpcm_ahead(bool enabled) {
    std::lock_guard lock(output_mutex);
    if (!enabled && adpcm_ahead_pending) clear_adpcm_probe_locked();
    adpcm_ahead_enabled = enabled;
    return true;
}

bool adpcm_ahead_requested() {
    return adpcm_ahead_enabled.load(std::memory_order_relaxed) &&
           verified_adpcm_enabled.load(std::memory_order_relaxed);
}

void set_debug_dsp_test(bool enabled) {
    std::lock_guard lock(output_mutex);
    verified_adpcm_enabled = enabled;
    adpcm_ahead_enabled = enabled;
    if (!enabled && adpcm_probe_voice && adpcm_probe_source) {
        adpcm_probe_armed = false;
        clear_adpcm_probe_locked();
    }
    LOG("[audio] debug DSP test %s\n", enabled ? "enabled" : "disabled");
}

bool adpcm_ahead_can_submit() {
    return !adpcm_probe_busy.load(std::memory_order_relaxed);
}

bool prepare_adpcm_ahead(const u8 *data, u32 samples, const s16 coeffs[16], s16 yn1, s16 yn2) {
    if (!adpcm_ahead_requested() || samples < kProbeAxFrameSamples || samples > kAdpcmProbeSamples) return false;
    std::unique_lock lock(output_mutex, std::try_to_lock);
    if (!lock || !adpcm_ahead_requested() || adpcm_probe_voice) return false;
    const size_t bytes = ((samples + 13) / 14) * 8;
    if (verified_adpcm.count == samples && verified_adpcm.initial_history.yn1 == yn1 &&
        verified_adpcm.initial_history.yn2 == yn2 &&
        !memcmp(coeffs, verified_adpcm.coefficients.data(), sizeof(verified_adpcm.coefficients)) &&
        !memcmp(data, verified_adpcm.bytes.data(), bytes)) {
        verified_adpcm_source.store(reinterpret_cast<uintptr_t>(data), std::memory_order_relaxed);
        return true;
    }
    // Bound the DSP predictor accumulation to signed 32-bit range.
    for (unsigned i = 0; i < 16; i += 2)
        if (abs((int)coeffs[i]) + abs((int)coeffs[i + 1]) > 32768) return true;
    for (size_t i = 0; i < bytes; i += 8)
        if ((data[i] & 15) > 12) return true;
    if (!set_adpcm_probe_locked(true, false, true) || !adpcm_probe_capture) {
        adpcm_probe_armed = false;
        clear_adpcm_probe_locked();
        return false;
    }
    adpcm_ahead_pending = adpcm_decoder_calibrated;
    submit_adpcm_probe_locked(data, samples, coeffs, yn1, yn2, true);
    return true;
}

bool set_verified_adpcm_reuse(bool enabled) {
    verified_adpcm_enabled.store(enabled, std::memory_order_relaxed);
    return true;
}

bool read_verified_adpcm(const u8 *data, unsigned first, size_t count, const s16 coeffs[16],
                         hle::AdpcmState &history, hle::Sample *out) {
    if (!verified_adpcm_enabled.load(std::memory_order_relaxed) || !count || first % 14) return false;
    const unsigned available = verified_adpcm_count.load(std::memory_order_relaxed);
    if (first > available || count > available - first) return false;
    const size_t start_byte = (first / 14) * 8;
    // Address is a fast rejection hint only. Guest memory can change under
    // the same address, so the compressed bytes and history still must match.
    const uintptr_t source = verified_adpcm_source.load(std::memory_order_relaxed);
    if (source && reinterpret_cast<uintptr_t>(data) != source + start_byte) return false;
    std::unique_lock lock(output_mutex, std::try_to_lock);
    if (!lock || first < verified_adpcm.first_ax_sample || first > verified_adpcm.count ||
        count > verified_adpcm.count - first) return false;
    const auto &cache = verified_adpcm;
    const s16 prev1 = first ? cache.pcm[first - 1] : cache.initial_history.yn1;
    const s16 prev2 = first > 1 ? cache.pcm[first - 2] :
        (first ? cache.initial_history.yn1 : cache.initial_history.yn2);
    const size_t span = ((count + 13) / 14) * 8;
    const unsigned predictor = (data[0] >> 4) & 7;
    const bool independent = coeffs[predictor * 2] == 0 && coeffs[predictor * 2 + 1] == 0;
    if ((!independent && (history.yn1 != prev1 || history.yn2 != prev2)) ||
        memcmp(coeffs, cache.coefficients.data(), sizeof(cache.coefficients)) ||
        memcmp(data, cache.bytes.data() + start_byte, span)) return false;
    for (size_t i = 0; i < count; ++i) out[i][0] = out[i][1] = cache.pcm[first + i];
    history.yn2 = count > 1 ? out[count - 2][0] : history.yn1;
    history.yn1 = out[count - 1][0];
    verified_adpcm_samples += count;
    return true;
}

void set_volume(float v) { gain = v; }

// The DS Virtual Console menu's sounds: voices of their own, a few, taken in turn and kept; a mono sound in both ears, a stereo one a voice
// an ear. Each plays once, at its own rate, at the menu's volume times the options menu's.
void play_menu_sound(const MenuSound &s, float volume) {
    std::lock_guard lock(output_mutex);
    if (!initialized || !s.frames || !s.data[0]) return;
    const float v = std::clamp(volume * gain, 0.0f, 1.0f);
    for (int c = 0; c < s.channels; c++) {
        AXVoice *&voice = menu_voice[menu_next];
        menu_next = (menu_next + 1) % MENU_VOICES;
        if (!voice) voice = AXAcquireVoice(30, nullptr, nullptr);
        if (!voice) return;
        AXVoiceBegin(voice);
        AXSetVoiceState(voice, AX_VOICE_STATE_STOPPED);
        AXSetVoiceType(voice, 0);
        AXVoiceVeData ve{};
        ve.volume = (u16)(0x8000 * v);
        AXSetVoiceVe(voice, &ve);
        AXVoiceDeviceMixData mix[6];
        memset(mix, 0, sizeof mix);
        if (s.channels == 1) mix[0].bus[0].volume = mix[1].bus[0].volume = 0x8000;  // both ears
        else mix[c].bus[0].volume = 0x8000;
        AXSetVoiceDeviceMix(voice, AX_DEVICE_TYPE_TV, 0, mix);
        AXSetVoiceDeviceMix(voice, AX_DEVICE_TYPE_DRC, 0, mix);
        AXVoiceOffsets off{};
        off.dataType = AX_VOICE_FORMAT_LPCM16;
        off.loopingEnabled = AX_VOICE_LOOP_DISABLED;
        off.loopOffset = 0;
        off.endOffset = s.frames - 1;
        off.currentOffset = 0;
        off.data = s.data[c];
        AXSetVoiceOffsets(voice, &off);
        AXSetVoiceSrcType(voice, AX_VOICE_SRC_TYPE_LINEAR);
        AXSetVoiceSrcRatio(voice, (float)s.rate / AXGetInputSamplesPerSec());
        AXSetVoiceState(voice, AX_VOICE_STATE_PLAYING);
        AXVoiceEnd(voice);
    }
}
void stop_menu_sounds() {
    std::lock_guard lock(output_mutex);
    for (AXVoice *voice : menu_voice)
        if (voice) {
            AXVoiceBegin(voice);
            AXSetVoiceState(voice, AX_VOICE_STATE_STOPPED);
            AXVoiceEnd(voice);
        }
}
void menu_click() {
    const float volume = gain.load(std::memory_order_relaxed);
    if (volume <= 0) return;
    std::unique_lock lock(output_mutex, std::try_to_lock);
    if (!lock || !initialized) return;
    if (!click_voice) {
        click_voice = AXAcquireVoice(8, nullptr, nullptr);
        if (!click_voice) return;
        for (unsigned i = 0; i < std::size(click_pcm); ++i) {
            const float x = (float)i / (std::size(click_pcm) - 1);
            click_pcm[i] = (s16)(3800.0f * sinf(100.0f * x) * x * (1 - x) * (1 - x) * 6.75f);
        }
        DCFlushRange(click_pcm, sizeof click_pcm);
    }
    AXVoiceBegin(click_voice);
    AXSetVoiceState(click_voice, AX_VOICE_STATE_STOPPED);
    AXVoiceVeData ve{};
    ve.volume = (u16)(0x8000 * volume);
    AXSetVoiceVe(click_voice, &ve);
    AXVoiceDeviceMixData mix[6]{};
    mix[0].bus[0].volume = mix[1].bus[0].volume = 0x6000;
    AXSetVoiceDeviceMix(click_voice, AX_DEVICE_TYPE_TV, 0, mix);
    AXSetVoiceDeviceMix(click_voice, AX_DEVICE_TYPE_DRC, 0, mix);
    AXVoiceOffsets off{};
    off.dataType = AX_VOICE_FORMAT_LPCM16;
    off.loopingEnabled = AX_VOICE_LOOP_DISABLED;
    off.endOffset = std::size(click_pcm) - 1;
    off.data = click_pcm;
    AXSetVoiceOffsets(click_voice, &off);
    AXSetVoiceSrcType(click_voice, AX_VOICE_SRC_TYPE_LINEAR);
    AXSetVoiceSrcRatio(click_voice, 1.0f);
    AXSetVoiceState(click_voice, AX_VOICE_STATE_PLAYING);
    AXVoiceEnd(click_voice);
}
#ifdef RECOMP_RESUMABLE
void checkpoint_clear_output() {
    std::lock_guard lock(output_mutex);
    // AX work and cached PCM are derived from the pre-restore guest timeline.
    // The restored guest decoder supplies the history for new work.
    adpcm_probe_armed = false;
    clear_adpcm_probe_locked();
    verified_adpcm.count = 0;
    verified_adpcm_count.store(0, std::memory_order_relaxed);
    for (int c = 0; c < 2; c++) if (ring[c]) {
        memset(ring[c], 0, RING * 2); DCFlushRange(ring[c], RING * 2);
    }
    write_pos = playing ? (play_pos() + CUSHION) % RING : CUSHION;
}
#endif

// silence while the HOME Menu is up: the voices would otherwise repeat what's in the ring
void pause(bool on) {
    std::lock_guard lock(output_mutex);
    if (on && adpcm_probe_audible) {
        adpcm_probe_armed = false;
        clear_adpcm_probe_locked();
    }
    if (on && click_voice) {
        AXVoiceBegin(click_voice);
        AXSetVoiceState(click_voice, AX_VOICE_STATE_STOPPED);
        AXVoiceEnd(click_voice);
    }
    if (!playing || !voice[0] || !voice[1]) return;
    for (int c = 0; c < 2; c++) {
        AXVoiceBegin(voice[c]);
        AXSetVoiceState(voice[c], on ? AX_VOICE_STATE_STOPPED : AX_VOICE_STATE_PLAYING);
        AXVoiceEnd(voice[c]);
    }
}
// Safe with the audio thread still running: host_output and pause do nothing once the voices are gone
void shutdown() {
    std::lock_guard lock(output_mutex);
    cleanup_locked();
}

namespace hle {
void host_output(const Sample *samples, size_t n) {
    std::lock_guard lock(output_mutex);
    if (!voice[0] || !voice[1]) return;
    if (adpcm_ahead_enabled && adpcm_probe_voice && !adpcm_probe_armed &&
        adpcm_probe_capture && !AXIsVoiceRunning(adpcm_probe_voice) &&
        adpcm_probe_written.load(std::memory_order_acquire) >= adpcm_probe_reference_count) {
        report_adpcm_match();
        clear_adpcm_probe_locked();
    }
    if (ring_audition_muted && !AXIsVoiceRunning(adpcm_probe_voice)) {
        clear_adpcm_probe_locked();
        LOG("[audio] AX ADPCM audition finished, normal audio restored\n");
    }
    if (playing) {
        // keep a steady distance: on an underrun or a pile-up, jump to where the cushion should be
        const u32 distance = audio_ring::distance(write_pos, play_pos(), RING);
        if (distance < 160 || distance > RING / 2) {
            if (distance > RING / 2) wrapped_recoveries++;
            else low_recoveries++;
            // what lies between the voices and the new place is old sound: silence, not a repeat of it
            for (int c = 0; c < 2; c++) {
                memset(ring[c], 0, RING * 2);
                DCFlushRange(ring[c], RING * 2);
            }
            write_pos = (play_pos() + CUSHION) % RING;
        }
    }
    const float g = gain;
    for (size_t i = 0; i < n; i++) {
        const u32 at = write_pos;
        ring[0][at] = g == 1.0f ? samples[i][0] : (s16)(samples[i][0] * g);
        ring[1][at] = g == 1.0f ? samples[i][1] : (s16)(samples[i][1] * g);
        write_pos = (write_pos + 1) % RING;
    }
    // the written span, which may wrap
    const u32 end = write_pos, start = (end + RING - (u32)n) % RING;
    for (int c = 0; c < 2; c++) {
        if (start < end) {
            DCFlushRange(ring[c] + start, n * 2);
        } else {
            DCFlushRange(ring[c] + start, (RING - start) * 2);
            DCFlushRange(ring[c], end * 2);
        }
    }
    if (!playing && write_pos >= CUSHION * 2) start_voices();
}
int host_queued() {
    std::lock_guard lock(output_mutex);
    if (!playing) return -1;
    const u32 raw = audio_ring::distance(write_pos, play_pos(), RING);
    const u32 ready = audio_ring::queued(raw, RING);
    queue_min = std::min(queue_min, ready);
    queue_max = std::max(queue_max, ready);
    wrapped_reads += raw > RING / 2;
    return (int)ready;
}
}  // namespace hle

// Called only by the audio producer, outside its tick. No AX callback, net
// thread, file write or cross-thread ring inspection is introduced.
void report_output_timing() {
    {
        std::unique_lock lock(output_mutex, std::try_to_lock);
        if (lock && verified_adpcm_samples) {
            LOG("[audio] reused %u verified AX ADPCM samples\n", verified_adpcm_samples);
            verified_adpcm_samples = 0;
        }
        if (lock && adpcm_probe_voice && !adpcm_probe_armed) {
            AXVoiceOffsets offsets{};
            AXGetVoiceOffsets(adpcm_probe_voice, &offsets);
            const bool running = AXIsVoiceRunning(adpcm_probe_voice);
            LOG("[audio] AX ADPCM shadow nibble %u running %u, capture %u (%u nonzero samples, peak %u)\n",
                offsets.currentOffset, unsigned(running), unsigned(adpcm_probe_capture),
                adpcm_probe_capture_samples.load(std::memory_order_relaxed),
                adpcm_probe_capture_peak.load(std::memory_order_relaxed));
            // The aux path delivers the previous AX frame. Give it another
            // reporting interval after retirement if the captured tail is short.
            if (!running && adpcm_probe_written.load(std::memory_order_acquire) >= adpcm_probe_reference_count) {
                report_adpcm_match();
                clear_adpcm_probe_locked();
            } else if (!running && offsets.currentOffset == 0 && !adpcm_probe_written.load(std::memory_order_acquire)) {
                LOG("[audio] AX ADPCM capture produced no audible samples\n");
                clear_adpcm_probe_locked();
            }
        }
    }
    LOG("[audio-ring] queued min/max %u/%u samples; low recoveries %u, wrapped recoveries %u, wrapped observations %u\n",
        queue_min == RING ? 0 : queue_min, queue_max, low_recoveries, wrapped_recoveries, wrapped_reads);
    queue_min = RING;
    queue_max = low_recoveries = wrapped_recoveries = wrapped_reads = 0;
}
}  // namespace audio
