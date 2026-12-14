#include "converted_module.h"

#include <coreinit/dynload.h>
#include <stddef.h>

extern const GuestEntry guest_entries[];
extern const u32 guest_entry_count;
extern const u32 guest_resumable __attribute__((weak));
extern const GuestCro guest_cros[] __attribute__((weak));
extern const u32 guest_cro_count __attribute__((weak));
extern const GuestClass guest_classes[] __attribute__((weak));
extern const u32 guest_class_count __attribute__((weak));
extern const unsigned char gs_native_table[] __attribute__((weak));
extern const u32 gs_native_count __attribute__((weak));

static const struct ConverterHost *host;
u8 **module_memory;
volatile u32 *module_preempt_flag, *module_checkpoint_requested;
u32 *module_bulk_copy_enabled;

void rt_dispatch(CPU *cpu, u32 entry) { host->dispatch(cpu, entry); }
void rt_svc(CPU *cpu, u32 immediate) { host->svc(cpu, immediate); }
void rt_preempt(CPU *cpu) { host->yield_to_guest(cpu); }
void rt_undefined(CPU *cpu, u32 address, u32 word) { host->undefined_instruction(cpu, address, word); }
#ifdef RECOMP_DSP_READ_PROBE
void rt_probe_dsp_read(u32 address, u32 size) {
    if (host->size >= offsetof(struct ConverterHost, probe_dsp_read) + sizeof(host->probe_dsp_read) &&
        host->probe_dsp_read)
        host->probe_dsp_read(address, size);
}
#endif
void *memcpy(void *out, const void *in, size_t size) {
#ifdef RECOMP_DSP_READ_PROBE
    const uintptr_t source = (uintptr_t)in - (uintptr_t)*module_memory;
    if (source <= UINT32_MAX && size <= UINT32_MAX)
        probe_dsp_read((u32)source, (u32)size);
#endif
    return host->copy(out, in, size);
}
float sqrtf(float x) { return host->sqrt_float(x); }
double sqrt(double x) { return host->sqrt_double(x); }
#ifdef RECOMP_VRAM_PROBE
void rt_probe_vram_write(u32 address, u32 size, int beginning) {
    if (host->size >= offsetof(struct ConverterHost, track_vram_write) + sizeof(host->track_vram_write) && host->track_vram_write)
        host->track_vram_write(address, size, beginning);
    else if (!beginning && host->size >= offsetof(struct ConverterHost, track_vram_write) && host->probe_vram_write)
        host->probe_vram_write(address, size);
}
#endif

const struct ConverterModule *converter_bind(const struct ConverterHost *services)
{
    static struct ConverterModule module;
    if (!services || services->size < offsetof(struct ConverterHost, probe_vram_write) || services->abi != CONVERTER_MODULE_ABI ||
        !services->memory || !services->preempt || !services->checkpoint || !services->bulk_copy ||
        !services->dispatch || !services->svc || !services->yield_to_guest ||
        !services->undefined_instruction || !services->copy || !services->sqrt_float || !services->sqrt_double)
        return NULL;

    host = services;
    module_memory = host->memory;
    module_preempt_flag = host->preempt;
    module_checkpoint_requested = host->checkpoint;
    module_bulk_copy_enabled = host->bulk_copy;
    module = (struct ConverterModule){
        sizeof(module), CONVERTER_MODULE_ABI, CONVERTER_PROGRAM_ID,
        guest_entries, guest_entry_count, &guest_resumable ? guest_resumable : 0,
        guest_cros, &guest_cro_count ? guest_cro_count : 0,
        guest_classes, &guest_class_count ? guest_class_count : 0,
        (const struct gs_native *)gs_native_table, &gs_native_count ? gs_native_count : 0,
#ifdef CONVERTER_TEMP_CHATGPT_MENU
        CONVERTER_MENU_CHATGPT,
#else
        CONVERTER_MENU_3DS2U,
#endif
    };
#ifdef RECOMP_VRAM_PROBE
    if (host->size >= offsetof(struct ConverterHost, track_vram_write) + sizeof(host->track_vram_write) && host->track_vram_write)
        module.capabilities = CONVERTER_TRACKS_VRAM
#ifdef RECOMP_LINEAR_WRITE_PROBE
            | CONVERTER_TRACKS_LINEAR_WRITES
#endif
            ;
#endif
    return &module;
}

int rpl_entry(OSDynLoad_Module module, OSDynLoad_EntryReason reason)
{
    (void)module;
    (void)reason;
    return 0;
}
