// Production Wii U audio host with an allocator/AX boundary only; no queue algorithm is copied.
#include <algorithm>
#include <atomic>
#include <cassert>
#include <cstdarg>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <malloc.h>
#include <unordered_map>
#include <thread>
#ifdef _WIN32
#include <windows.h>
#endif
#include "rt.h"
#include "fake_audio_sdk.h"

extern "C" { u8 *g_mem; }

namespace hal {
std::unordered_map<void *, size_t> blocks;
size_t allocated, peak, voices, full_flushes;
AXVoice *channels[8]{};
int fail_alloc_at, fail_voice_at, alloc_attempts, voice_attempts, init_calls, quit_calls;
uint64_t now, stop, consumed, fraction, supplied;
int ppm;
bool quitting_clock, dsp_trial, default_mixer_override;
unsigned mixer;
std::atomic<bool> hold_offsets{}, entered_offsets{}, release_offsets{};
void *allocate(size_t align, size_t size) {
    if (++alloc_attempts == fail_alloc_at) return nullptr;
#ifdef _WIN32
    void *pointer = _aligned_malloc(size, align);
#else
    void *pointer = nullptr;
    if (posix_memalign(&pointer, align, size)) return nullptr;
#endif
    assert(pointer);
    blocks[pointer] = size;
    allocated += size;
    peak = std::max(peak, allocated);
    return pointer;
}
void release(void *pointer) {
    if (!pointer) return;
    const auto found = blocks.find(pointer);
    assert(found != blocks.end());
    allocated -= found->second;
    blocks.erase(found);
#ifdef _WIN32
    _aligned_free(pointer);
#else
    std::free(pointer);
#endif
}
}
void rt_log(const char *format, ...) { va_list args; va_start(args, format); vfprintf(stderr, format, args); va_end(args); }
[[noreturn]] void rt_fatal(const char *format, ...) { va_list args; va_start(args, format); vfprintf(stderr, format, args); va_end(args); abort(); }

#define memalign hal::allocate
#define free hal::release
#ifndef AUDIO_HOST_SOURCE
#define AUDIO_HOST_SOURCE "port/wiiu/audio_wiiu.cpp"
#endif
#include AUDIO_HOST_SOURCE
#undef free
#undef memalign

bool wiiu::debug_flag(const char *name) {
    if (!strcmp(name, "ax-dsp-mixer")) return hal::dsp_trial;
    if (!strcmp(name, "ax-default-mixer")) return hal::default_mixer_override;
    return false;
}

void audio::report_dsp_timing() {}

void AXInitWithParams(const AXInitParams *) {
    hal::init_calls++;
    hal::mixer = AX_VOICE_RENDERER_AUTO;
}
int AXSetDefaultMixerSelect(unsigned mixer) {
    const unsigned previous = hal::mixer;
    hal::mixer = mixer;
    return previous;
}
void AXQuit() { hal::quit_calls++; }
AXVoice *AXAcquireVoice(unsigned, void *, void *) {
    if (++hal::voice_attempts == hal::fail_voice_at) return nullptr;
    auto *voice = new AXVoice{};
    voice->renderer = hal::mixer;
    for (auto &channel : hal::channels)
        if (!channel) { channel = voice; hal::voices++; return voice; }
    assert(false && "HAL voice limit exceeded");
    return voice;
}
void AXFreeVoice(AXVoice *voice) {
    assert(voice && hal::voices);
    for (auto &channel : hal::channels) if (channel == voice) channel = nullptr;
    hal::voices--; delete voice;
}
void AXVoiceBegin(AXVoice *voice) { assert(voice); }
void AXVoiceEnd(AXVoice *voice) { assert(voice); }
AXAuxCallback fake_aux_callback;
int AXGetAuxCallback(unsigned, unsigned, unsigned, AXAuxCallback *fn, void **context) {
    *fn = fake_aux_callback;
    *context = nullptr;
    return 0;
}
int AXRegisterAuxCallback(unsigned, unsigned, unsigned, AXAuxCallback fn, void *) {
    fake_aux_callback = fn;
    return 0;
}
unsigned AXGetInputSamplesPerFrame() { return 144; }
bool AXIsVoiceRunning(AXVoice *v) { return v->playing; }
void AXSetVoiceType(AXVoice *, unsigned) {}
void AXSetVoiceAdpcm(AXVoice *, AXVoiceAdpcm *) {}
void AXSetVoiceState(AXVoice *voice, unsigned state) { voice->playing = state == AX_VOICE_STATE_PLAYING; }
void AXSetVoiceVe(AXVoice *, const AXVoiceVeData *) {}
void AXSetVoiceDeviceMix(AXVoice *, unsigned, unsigned, const AXVoiceDeviceMixData *) {}
void AXSetVoiceOffsets(AXVoice *voice, const AXVoiceOffsets *offsets) { voice->offsets = *offsets; }
void AXGetVoiceOffsets(AXVoice *voice, AXVoiceOffsets *offsets) {
    assert(voice);
    if (hal::hold_offsets) {
        hal::entered_offsets = true;
        while (!hal::release_offsets) std::this_thread::yield();
    }
    *offsets = voice->offsets;
}
void AXSetVoiceSrcType(AXVoice *, unsigned) {}
void AXSetVoiceSrcRatio(AXVoice *voice, float ratio) {
    if (voice == click_voice || (voice == adpcm_probe_voice && !adpcm_probe_audible)) assert(ratio == 1.0f);
    else assert(ratio > 0.68f && ratio < 0.69f);
}
unsigned AXGetInputSamplesPerSec() { return 48000; }
void DCFlushRange(void *pointer, unsigned bytes) {
    if (pointer == click_pcm) {
        assert(bytes == sizeof click_pcm);
        return;
    }
    if (bytes == 8192 * 2) hal::full_flushes++;
    const auto address = (uintptr_t)pointer;
    for (const auto &[base, size] : hal::blocks)
        if (address >= (uintptr_t)base && address + bytes <= (uintptr_t)base + size) return;
    assert(false && "cache flush outside allocated ring");
}

// Only the AX/OS clock is simulated. This is the production frontend's extracted loop.
using OSTime = long long;
static bool quitting, gpu_pause, audio_parked;
static std::atomic<bool> av_timing{false};
static OSTime OSNanosecondsToTicks(OSTime value) { return value; }
static OSTime OSMillisecondsToTicks(OSTime value) { return value * 1000000; }
static OSTime OSSecondsToTicks(OSTime value) { return value * 1000000000; }
static OSTime OSTicksToMilliseconds(OSTime value) { return value / 1000000; }
static OSTime OSTicksToMicroseconds(OSTime value) { return value / 1000; }
static OSTime OSGetSystemTime() { return hal::now; }
static void OSSleepTicks(OSTime ticks) {
    assert(ticks > 0);
    const u64 next = hal::now + ticks;
    // AX consumes in3ms bursts; fractional sample phase and ±0.5% device skew are retained.
    for (u64 block = hal::now / 3000000; block < next / 3000000; block++) {
        if (!hal::channels[0] || !hal::channels[0]->playing) continue;
        hal::fraction += 32728ull * (1000000 + hal::ppm) * 3000000;
        const u64 samples = hal::fraction / 1000000000000000ull;
        hal::fraction %= 1000000000000000ull;
        hal::consumed += samples;
        for (auto *channel : hal::channels)
            if (channel) channel->offsets.currentOffset = (channel->offsets.currentOffset + samples) % 8192;
    }
    hal::now = next;
    if (hal::stop && hal::now >= hal::stop) quitting = true;
}
namespace kernel {
void dsp_tick() {
    audio::hle::Sample frame[160]{};
    audio::hle::host_output(frame, 160);
    hal::supplied += 160;
}
}
#include "audio_frontend_thread.inc"

static void long_clock(int ppm) {
    quitting = gpu_pause = audio_parked = false;
    hal::now = hal::consumed = hal::fraction = hal::supplied = 0;
    hal::stop = 3600ull * 1000000000;
    hal::ppm = ppm;
    audio::init();
    const size_t initial_flushes = hal::full_flushes;
    audio_thread(0, nullptr);
    assert(audio_parked && hal::full_flushes == initial_flushes);
    const int queued = audio::hle::host_queued();
    assert(queued >= 1400 && queued < 1800);
    assert(1600 + hal::supplied - hal::consumed == (u64)queued);
    printf("{\"clock_ppm\":%d,\"virtual_seconds\":3600,\"supplied\":%llu,\"consumed\":%llu,\"queued\":%d,\"unplanned_resyncs\":0}\n",
        ppm, (unsigned long long)hal::supplied, (unsigned long long)hal::consumed, queued);
    audio::shutdown();
    hal::stop = 0;
}

static void in_flight_shutdown() {
    audio::init();
    audio::hle::Sample frame[160]{};
    for (int i = 0; i < 10; i++) audio::hle::host_output(frame, 160);
    hal::hold_offsets = true;
    hal::entered_offsets = hal::release_offsets = false;
    std::thread writer([&] { audio::hle::host_output(frame, 160); });
    while (!hal::entered_offsets) std::this_thread::yield();
    std::atomic<bool> closing{}, closed{};
    std::thread closer([&] { closing = true; audio::shutdown(); closed = true; });
    while (!closing) std::this_thread::yield();
    std::this_thread::sleep_for(std::chrono::milliseconds(10));
    assert(!closed && hal::voices == 2);
    hal::release_offsets = true;
    writer.join(); closer.join();
    hal::hold_offsets = false;
    assert(closed && !hal::voices && !hal::allocated);
}

static void underrun_recovery() {
    hal::now = hal::fraction = hal::consumed = hal::stop = 0;
    hal::ppm = 0;
    audio::init();
    audio::hle::Sample frame[160];
    for (auto &sample : frame) sample = {777, 777};
    for (int i = 0; i < 10; i++) audio::hle::host_output(frame, 160);
    const u32 before = hal::channels[0]->offsets.currentOffset;
    audio::pause(true);
    OSSleepTicks(500000000);
    assert(hal::channels[0]->offsets.currentOffset == before);
    audio::pause(false);
    const size_t initial_flushes = hal::full_flushes;
    OSSleepTicks(200000000);  // Deliberately starve the producer beyond the available queue.
    for (auto &sample : frame) sample = {111, 222};
    audio::hle::host_output(frame, 160);
    assert(hal::full_flushes == initial_flushes + 2);
    assert(audio::hle::host_queued() == 1760);
    for (int channel = 0; channel < 2; channel++) {
        const auto *samples = (const s16 *)hal::channels[channel]->offsets.data;
        u32 fresh = 0;
        for (u32 i = 0; i < 8192; i++) {
            assert(samples[i] == 0 || samples[i] == (channel ? 222 : 111));
            fresh += samples[i] != 0;
        }
        assert(fresh == 160);
    }
    audio::shutdown();
    puts("{\"intentional_starvation_ms\":200,\"recovery_queue\":1760,\"stale_nonzero_samples\":0,\"pause_clock_preserved\":true}");
}

static int startup_probe(const char *kind, int index) {
    if (!strcmp(kind, "alloc")) hal::fail_alloc_at = index;
    else if (!strcmp(kind, "voice")) hal::fail_voice_at = index;
    else assert(!strcmp(kind, "idempotent"));
    audio::init();
    if (strcmp(kind, "idempotent")) {
        const bool clean = !hal::allocated && !hal::voices && hal::init_calls == 1 && hal::quit_calls == 1;
        printf("{\"failure\":\"%s\",\"index\":%d,\"clean_rollback\":%s,\"bytes\":%zu,\"voices\":%zu}\n",
               kind, index, clean ? "true" : "false", hal::allocated, hal::voices);
        if (!clean) return 1;
        audio::shutdown();
        assert(hal::quit_calls == 1);
        hal::fail_alloc_at = hal::fail_voice_at = 0;
        audio::init();
    }
    const int init_calls = hal::init_calls, allocs = hal::alloc_attempts, voices = hal::voice_attempts;
    audio::init();
    const bool idempotent = hal::init_calls == init_calls && hal::alloc_attempts == allocs &&
        hal::voice_attempts == voices && hal::allocated == 32768 && hal::voices == 2;
    if (!idempotent) { puts("{\"idempotent_init\":false}"); return 1; }
    audio::hle::Sample frame[160]{};
    audio::hle::host_output(frame, 160);
    audio::shutdown();
    const int quit_calls = hal::quit_calls;
    audio::shutdown();
    const bool clean = !hal::allocated && !hal::voices && hal::quit_calls == quit_calls;
    printf("{\"retry\":true,\"idempotent_init\":true,\"idempotent_shutdown\":%s,\"pass\":%s}\n",
           clean ? "true" : "false", clean ? "true" : "false");
    return clean ? 0 : 1;
}

int main(int argc, char **argv) {
#ifdef _WIN32
    SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX);
#endif
    if (argc == 4 && !strcmp(argv[1], "--startup")) return startup_probe(argv[2], atoi(argv[3]));
    audio::init();
    assert(voice[0]->renderer == AX_VOICE_RENDERER_AUTO && voice[1]->renderer == AX_VOICE_RENDERER_AUTO);
    audio::shutdown();
    hal::dsp_trial = true;
    audio::init();
    assert(voice[0]->renderer == AX_VOICE_RENDERER_DSP && voice[1]->renderer == AX_VOICE_RENDERER_DSP);
    audio::shutdown();
    hal::default_mixer_override = true;
    audio::init();
    assert(voice[0]->renderer == AX_VOICE_RENDERER_AUTO && voice[1]->renderer == AX_VOICE_RENDERER_AUTO);
    hal::dsp_trial = hal::default_mixer_override = false;
    assert(audio::set_output_renderer(false));
    assert(hal::voices == 2 && voice[0]->renderer == AX_VOICE_RENDERER_CPU);
    start_voices();
    voice[0]->offsets.currentOffset = 123;
    hal::fail_voice_at = hal::voice_attempts + 2;
    assert(!audio::set_output_renderer(true));
    assert(hal::voices == 2 && voice[0]->renderer == AX_VOICE_RENDERER_CPU && voice[0]->playing);
    assert(audio::set_output_renderer(true));
    assert(hal::voices == 2 && voice[0]->renderer == AX_VOICE_RENDERER_DSP && voice[1]->playing);
    assert(voice[0]->offsets.currentOffset == 123 && voice[1]->offsets.currentOffset == 123);
    assert(audio::set_adpcm_probe(true));
    const u8 adpcm[kAdpcmProbeBytes]{};
    const s16 coefficients[16]{};
    audio::probe_adpcm_buffer(adpcm, kAdpcmProbeSamples, coefficients, 0, 0);
    assert(hal::voices == 3 && adpcm_probe_voice->playing);
    assert(adpcm_probe_voice->offsets.currentOffset == 2 &&
           adpcm_probe_voice->offsets.endOffset == kAdpcmProbeBytes * 2 - 1);
    assert(fake_aux_callback);
    s32 aux[kProbeAxFrameSamples]{};
    s32 *channels[] = {aux};
    aux[3] = -1234;
    fake_aux_callback(channels, nullptr);
    assert(aux[3] == 0 && adpcm_probe_capture_samples == 1 && adpcm_probe_capture_peak == 1234);
    adpcm_probe_written = 0;
    fake_aux_callback(channels, &adpcm_probe_written);
    assert(adpcm_probe_written == 0);
    aux[3] = -1234;
    fake_aux_callback(channels, &adpcm_probe_written);
    assert(aux[3] == 0 && adpcm_probe_written == kProbeAxFrameSamples);
    assert(adpcm_probe_hardware[3] == -1234 && adpcm_probe_capture_samples == 1);
    assert(audio::set_adpcm_probe(false));
    assert(hal::voices == 2 && !fake_aux_callback);
    assert(audio::set_adpcm_probe(true));
    audio::probe_adpcm_buffer(adpcm, 15, coefficients, 0, 0);
    assert(adpcm_probe_voice->offsets.endOffset == 18);
    assert(audio::set_adpcm_probe(false));
    assert(audio::set_adpcm_probe(true));
    audio::probe_adpcm_buffer(adpcm, kAdpcmProbeSamples + 100, coefficients, 0, 0);
    assert(adpcm_probe_voice->offsets.endOffset == kAdpcmProbeBytes * 2 - 1);
    assert(audio::set_adpcm_probe(false));
    assert(audio::set_adpcm_probe(true, true));
    audio::probe_adpcm_buffer(adpcm, kAdpcmProbeSamples, coefficients, 0, 0);
    assert(ring_audition_muted && !fake_aux_callback && adpcm_probe_voice->playing);
    adpcm_probe_voice->playing = false;
    const audio::hle::Sample silent_tick[160]{};
    audio::hle::host_output(silent_tick, 160);
    assert(!ring_audition_muted && hal::voices == 2);
    u8 coded[16]{0, 0x12};
    audio::hle::Sample expected[14]{}, reused[14]{};
    audio::hle::AdpcmState prior{}, expected_history{};
    audio::hle::decode_adpcm(coded, 14, coefficients, expected_history, expected);
    for (unsigned i = 0; i < 14; ++i) verified_adpcm.pcm[i] = expected[i][0];
    std::copy_n(coded, sizeof coded, verified_adpcm.bytes.begin());
    verified_adpcm.count = 14;
    verified_adpcm_count = 14;
    assert(!audio::read_verified_adpcm(coded, 0, 14, coefficients, prior, reused));
    assert(audio::set_verified_adpcm_reuse(true));
    assert(audio::read_verified_adpcm(coded, 0, 14, coefficients, prior, reused));
    assert(std::equal(std::begin(reused), std::end(reused), std::begin(expected)));
    assert(prior.yn1 == expected_history.yn1 && prior.yn2 == expected_history.yn2);
    coded[1] ^= 1;
    prior = {};
    assert(!audio::read_verified_adpcm(coded, 0, 14, coefficients, prior, reused));
    // A provisional history must fall back until the live predictor converges.
    coded[1] ^= 1;
    s16 continuation_coefficients[16]{1024, 0};
    audio::hle::Sample provisional[28]{}, reference[28]{};
    audio::hle::AdpcmState zero{}, live{100, 50}, reference_history = live;
    audio::hle::decode_adpcm(coded, 28, continuation_coefficients, zero, provisional);
    audio::hle::decode_adpcm(coded, 28, continuation_coefficients, reference_history, reference);
    verified_adpcm.initial_history = {};
    std::copy_n(continuation_coefficients, 16, verified_adpcm.coefficients.begin());
    std::copy_n(coded, sizeof coded, verified_adpcm.bytes.begin());
    for (unsigned i = 0; i < 28; ++i) verified_adpcm.pcm[i] = provisional[i][0];
    verified_adpcm.count = 28;
    verified_adpcm_count = 28;
    assert(!audio::read_verified_adpcm(coded, 0, 14, continuation_coefficients, live, reused));
    audio::hle::decode_adpcm(coded, 14, continuation_coefficients, live, reused);
    verified_adpcm_source = reinterpret_cast<uintptr_t>(coded);
    u8 unrelated[8]{};
    assert(!audio::read_verified_adpcm(unrelated, 14, 14, continuation_coefficients, live, reused));
    coded[9] ^= 1;
    assert(!audio::read_verified_adpcm(coded + 8, 14, 14, continuation_coefficients, live, reused));
    coded[9] ^= 1;
    assert(audio::read_verified_adpcm(coded + 8, 14, 14, continuation_coefficients, live, reused));
    assert(std::equal(std::begin(reused), std::end(reused), reference + 14));
    assert(live.yn1 == reference_history.yn1 && live.yn2 == reference_history.yn2);
#ifdef RECOMP_RESUMABLE
    assert(audio::set_adpcm_probe(true));
    audio::probe_adpcm_buffer(coded, 28, continuation_coefficients, 0, 0);
    assert(adpcm_probe_voice && hal::voices == 3);
    audio::checkpoint_clear_output();
    assert(!adpcm_probe_voice && !fake_aux_callback && hal::voices == 2);
    assert(!verified_adpcm_count && !adpcm_probe_armed);
#endif
    assert(!audio::adpcm_ahead_requested());
    audio::set_debug_dsp_test(true);
    assert(audio::adpcm_ahead_requested());
    audio::set_debug_dsp_test(false);
    assert(!audio::adpcm_ahead_requested() && !verified_adpcm_enabled);
    audio::set_verified_adpcm_reuse(false);
    audio::set_volume(0);
    audio::menu_click();
    assert(hal::voices == 2);
    audio::set_volume(1);
    audio::menu_click();
    assert(hal::voices == 3 && click_voice->playing);
    assert(click_voice->offsets.loopingEnabled == AX_VOICE_LOOP_DISABLED);
    audio::pause(true);
    assert(!click_voice->playing);
    audio::menu_click();
    assert(hal::voices == 3 && click_voice->playing);
    audio::shutdown();
    assert(!click_voice && hal::voices == 0);
    for (int ppm : {-5000, 0, 5000}) long_clock(ppm);
    audio::hle::Sample samples[160]{};
    for (int cycle = 0; cycle < 256; cycle++) {
        audio::init();
        for (int frame = 0; frame < 10; frame++) audio::hle::host_output(samples, 160);
        audio::pause(true);
        audio::pause(false);
        audio::shutdown();
        assert(hal::voices == 0);
        audio::hle::host_output(samples, 160);
        audio::pause(true);
        audio::shutdown();
    }
    printf("{\"cycles\":256,\"live_ring_bytes\":%zu,\"peak_ring_bytes\":%zu,\"live_voices\":%zu,\"pass\":%s}\n",
           hal::allocated, hal::peak, hal::voices, hal::allocated == 0 ? "true" : "false");
    if (hal::allocated) return 1;
    underrun_recovery();
    in_flight_shutdown();
    printf("{\"in_flight_shutdown\":\"serialized\",\"live_ring_bytes\":%zu,\"pass\":true}\n", hal::allocated);
    return 0;
}
