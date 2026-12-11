#pragma once
#include <cstdint>
struct AXInitParams { unsigned renderer{}, pipeline{}; };
struct AXVoiceOffsets {
    unsigned dataType{}, loopingEnabled{}, loopOffset{}, endOffset{}, currentOffset{};
    void *data{};
};
struct AXVoiceAdpcm { int16_t coefficients[16]{}, prevSample[2]{}; uint16_t predScale{}; };
struct AXVoice { AXVoiceOffsets offsets; bool playing{}; unsigned renderer{}; };
struct AXVoiceVeData { unsigned volume{}; };
struct AXVoiceDeviceMixData { struct Bus { unsigned volume{}; } bus[4]; };
enum { AX_INIT_RENDERER_48KHZ, AX_INIT_PIPELINE_SINGLE, AX_DEVICE_TYPE_TV, AX_DEVICE_TYPE_DRC,
       AX_VOICE_STATE_PLAYING, AX_VOICE_STATE_STOPPED, AX_VOICE_FORMAT_LPCM16,
       AX_VOICE_LOOP_ENABLED, AX_VOICE_SRC_TYPE_LINEAR };
constexpr unsigned AX_VOICE_LOOP_DISABLED = 0;
constexpr unsigned AX_VOICE_FORMAT_ADPCM = 99;
constexpr unsigned AX_VOICE_SRC_TYPE_NONE = 99;
void AXInitWithParams(const AXInitParams *);
enum { AX_VOICE_RENDERER_DSP, AX_VOICE_RENDERER_CPU, AX_VOICE_RENDERER_AUTO };
void AXQuit();
int AXSetDefaultMixerSelect(unsigned);
AXVoice *AXAcquireVoice(unsigned, void *, void *);
void AXFreeVoice(AXVoice *);
void AXVoiceBegin(AXVoice *);
void AXVoiceEnd(AXVoice *);
void AXSetVoiceAdpcm(AXVoice *, AXVoiceAdpcm *);
void AXSetVoiceType(AXVoice *, unsigned);
void AXSetVoiceState(AXVoice *, unsigned);
void AXSetVoiceVe(AXVoice *, const AXVoiceVeData *);
void AXSetVoiceDeviceMix(AXVoice *, unsigned, unsigned, const AXVoiceDeviceMixData *);
void AXSetVoiceOffsets(AXVoice *, const AXVoiceOffsets *);
void AXGetVoiceOffsets(AXVoice *, AXVoiceOffsets *);
void AXSetVoiceSrcType(AXVoice *, unsigned);
void AXSetVoiceSrcRatio(AXVoice *, float);
unsigned AXGetInputSamplesPerSec();
void DCFlushRange(void *, unsigned);

using AXAuxCallback = void (*)(void *, void *);
int AXGetAuxCallback(unsigned, unsigned, unsigned, AXAuxCallback *, void **);
int AXRegisterAuxCallback(unsigned, unsigned, unsigned, AXAuxCallback, void *);
unsigned AXGetInputSamplesPerFrame();
bool AXIsVoiceRunning(AXVoice *);
