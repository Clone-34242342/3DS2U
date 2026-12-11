#include "network_keyboard.h"
#include "wiiu.h"
#include "swkbd.h"
#include "rt.h"
#include <nn/swkbd.h>
#include <coreinit/filesystem.h>
#include <coreinit/dynload.h>
#include <gx2/event.h>
#include <malloc.h>
#include <mutex>
#include <algorithm>
#include <cstring>
#include <string_view>
namespace wiiu::network_keyboard {
namespace {
std::mutex mutex;
bool requested, opened, closing, finished, ok, native_created;
std::string heading,text,original;
unsigned maximum=128;
bool password, numpad, game_input;
swkbd::Request rules;
VPADStatus pad{};
void *memory;
FSClient *client;
OSDynLoad_Module audio_module{};
// Cemu renders its implementation of the system keyboard in the host UI.
// Its exports omit the Wii U allocator and rendering entry points.
struct HostKeyboard {
    OSDynLoad_Module module{};
    void (*create)(void *, unsigned, unsigned, FSClient *){};
    unsigned (*appear)(const nn::swkbd::AppearArg &){};
    void (*disappear)(){};
    const char16_t *(*value)(){};
    unsigned (*accepted)(bool *){};

    bool bind() {
        return find(create, "SwkbdCreate__3RplFPUcQ3_2nn5swkbd10RegionTypeUiP8FSClient") &&
               find(appear, "SwkbdAppearInputForm__3RplFRCQ3_2nn5swkbd9AppearArg") &&
               find(disappear, "SwkbdDisappearInputForm__3RplFv") &&
               find(value, "SwkbdGetInputFormString__3RplFv") &&
               find(accepted, "SwkbdIsDecideOkButton__3RplFPb");
    }

    template <typename Function>
    bool find(Function &function, const char *name) {
        void *symbol = nullptr;
        if (OSDynLoad_FindExport(module, OS_DYNLOAD_EXPORT_FUNC, name, &symbol) != OS_DYNLOAD_OK || !symbol)
            return false;
        function = reinterpret_cast<Function>(symbol);
        return true;
    }

    void close() {
        OSDynLoad_Release(module);
        *this = {};
    }
};
HostKeyboard host;

char16_t initial_text[513]{}, hint_text[129]{}, ok_text[33]{};
void release_native() {
    if(native_created){GX2DrawDone();nn::swkbd::Destroy();}
    native_created=false;
    if(client){FSDelClient(client,FS_ERROR_FLAG_NONE);free(client);client=nullptr;}
    free(memory);memory=nullptr;
}
}
namespace {
// UTF-8 to UTF-16 units, at most `limit` of them (a pair is never split)
void widen(const std::string &in,char16_t *out,unsigned limit) {
    unsigned n=0;
    for(size_t i=0;i<in.size();){
        const unsigned char c=in[i];
        const int len=c<0x80?1:(c>>5)==6?2:(c>>4)==14?3:(c>>3)==30?4:1;
        unsigned cp=len==1?c:len==2?c&0x1f:len==3?c&0x0f:c&0x07;
        for(int k=1;k<len&&i+k<in.size();k++)cp=cp<<6|((unsigned char)in[i+k]&0x3f);
        i+=len;
        if(cp>=0x10000){if(n+2>limit)break;cp-=0x10000;out[n++]=char16_t(0xd800|cp>>10);out[n++]=char16_t(0xdc00|(cp&0x3ff));}
        else{if(n+1>limit)break;out[n++]=char16_t(cp);}
    }
}
// UTF-16 to UTF-8, control characters left out
std::string narrow(const char16_t *p,unsigned limit) {
    std::string s;
    for(unsigned i=0;p&&i<limit&&p[i];i++){
        unsigned cp=p[i];
        if(cp>=0xd800&&cp<0xdc00&&i+1<limit&&p[i+1]>=0xdc00&&p[i+1]<0xe000)cp=0x10000+((cp-0xd800)<<10)+(p[++i]-0xdc00);
        if(cp<32||cp==127)continue;
        if(cp<0x80)s+=char(cp);
        else if(cp<0x800){s+=char(0xc0|cp>>6);s+=char(0x80|(cp&0x3f));}
        else if(cp<0x10000){s+=char(0xe0|cp>>12);s+=char(0x80|(cp>>6&0x3f));s+=char(0x80|(cp&0x3f));}
        else{s+=char(0xf0|cp>>18);s+=char(0x80|(cp>>12&0x3f));s+=char(0x80|(cp>>6&0x3f));s+=char(0x80|(cp&0x3f));}
    }
    return s;
}
}
bool request(const std::string &title, const std::string &value, unsigned length, bool hidden,
             bool digits, const swkbd::Request *game) {
    std::lock_guard lock(mutex);
    if (requested || opened || finished) return false;
    heading = title;
    original = value;
    maximum = std::min(512u, length);
    password = hidden;
    numpad = digits;
    game_input = game != nullptr;
    rules = game ? *game : swkbd::Request{};
    requested = true;
    ok = false;
    pad = {};
    return true;
}
void input(const VPADStatus &p){std::lock_guard lock(mutex);const auto trigger=pad.trigger;pad=p;pad.trigger|=trigger;}
bool active(){std::lock_guard lock(mutex);return requested||opened;}
bool take(std::string &out,bool &accepted){std::lock_guard lock(mutex);if(!finished)return false;out=text;accepted=ok;finished=false;return true;}
bool draw(void (*target)(bool)){
    std::lock_guard lock(mutex);
    if(!requested&&!opened)return false;
    if(requested){
        requested=false;
        // WUT dynamically loads swkbd.rpl and restores its temporary allocator.
        const auto unavailable = [] {
            LOG("[swkbd] Wii U system keyboard unavailable; cancelled\n");
            opened = false;
            finished = true;
            text.clear();
            return false;
        };
        OSDynLoad_Module module{};
        if (OSDynLoad_Acquire("swkbd.rpl", &module) != OS_DYNLOAD_OK) return unavailable();
        void *entry = nullptr;
        const bool native = OSDynLoad_FindExport(module, OS_DYNLOAD_EXPORT_FUNC,
            "SwkbdDestroy__3RplFv", &entry) == OS_DYNLOAD_OK && entry;
        if (!native) {
            host.module = module;
            if (!host.bind()) {
                host.close();
                return unavailable();
            }
            host.create(nullptr, unsigned(nn::swkbd::RegionType::USA), 0, nullptr);
        } else {
            OSDynLoad_Release(module);
            // The keyboard releases its audio dependency on Destroy. AX can
            // still have an active interrupt thread using sndcore2.
            if (!audio_module && OSDynLoad_Acquire("sndcore2.rpl", &audio_module) != OS_DYNLOAD_OK)
                return unavailable();
            const auto bytes=nn::swkbd::GetWorkMemorySize(0);
            // WUT reports 25.5 MiB on retail Wii U. Let the allocator decide
            // whether the system keyboard's full workspace fits.
            if (bytes) memory = memalign(64, bytes);
            if (!memory) {
                LOG("[swkbd] native work allocation failed (%u bytes)\n", unsigned(bytes));
                return unavailable();
            }
            client=static_cast<FSClient*>(memalign(64,sizeof(FSClient)));
            if (!client) {
                release_native();
                return unavailable();
            }
            std::memset(client,0,sizeof *client);
            if(FSAddClient(client,FS_ERROR_FLAG_NONE)<0){free(client);client=nullptr;free(memory);memory=nullptr;return unavailable();}
            nn::swkbd::CreateArg create;create.workMemory=memory;create.fsClient=client;create.regionType=nn::swkbd::RegionType::USA;
            native_created=nn::swkbd::Create(create);
            if(!native_created){release_native();return unavailable();}
        }
        nn::swkbd::AppearArg appear{};
        appear.keyboardArg.configArg.keyboardMode=numpad?nn::swkbd::KeyboardMode::Numpad:nn::swkbd::KeyboardMode::Utf8;
        appear.keyboardArg.configArg.disableNewLine=true;
        appear.keyboardArg.configArg.showWordSuggestions=false;
        appear.inputFormArg.maxTextLength=maximum;
        appear.inputFormArg.passwordMode=password?nn::swkbd::PasswordMode::Hide:nn::swkbd::PasswordMode::Clear;
        appear.inputFormArg.higlightInitialText=true;
        std::fill(std::begin(initial_text), std::end(initial_text), 0);
        std::fill(std::begin(hint_text), std::end(hint_text), 0);
        std::fill(std::begin(ok_text), std::end(ok_text), 0);
        widen(original, initial_text, maximum);
        widen(heading, hint_text, std::size(hint_text) - 1);
        widen(rules.ok, ok_text, std::size(ok_text) - 1);
        appear.inputFormArg.initialText = initial_text;
        if (hint_text[0]) appear.inputFormArg.hintText = hint_text;
        if (ok_text[0]) appear.keyboardArg.configArg.okString = ok_text;
        if (host.appear) {
            if (!host.appear(appear)) {
                host.close();
                return unavailable();
            }
            LOG("[swkbd] emulator system keyboard opened\n");
        } else if (!nn::swkbd::AppearInputForm(appear)) {
            release_native();
            return unavailable();
        }
        opened=true;
        closing=false;
    }
    if (host.appear) {
        const bool accepted = host.accepted(nullptr);
        const bool canceled = (!game_input || rules.can_cancel) && (pad.trigger & VPAD_BUTTON_B) != 0;
        pad.trigger = 0;
        if (accepted || canceled) {
            text = accepted ? narrow(host.value(), maximum) : std::string{};
            ok = accepted;
            host.disappear();
            host.close();
            opened = false;
            finished = true;
            LOG("[swkbd] emulator system keyboard %s\n", ok ? "accepted" : "cancelled");
        }
        return true;
    }
    VPADStatus input = pad;
    if (closing) input = {};
    if (game_input && !rules.can_cancel) {
        input.hold &= ~VPAD_BUTTON_B;
        input.trigger &= ~VPAD_BUTTON_B;
        input.release &= ~VPAD_BUTTON_B;
    }
    nn::swkbd::ControllerInfo info;info.vpad=&input;
    if (game_input && !closing) {
        const char16_t *current = nn::swkbd::GetInputFormString();
        const std::u16string_view value(current ? current : u"");
        const bool nonblank = value.find_first_not_of(u' ') != std::u16string_view::npos;
        const bool length_ok = value.size() <= maximum &&
            (rules.valid != 1 || !value.empty()) &&
            (rules.valid != 2 || nonblank) &&
            (rules.valid != 3 || value.empty() || nonblank) &&
            (rules.valid != 4 || value.size() == maximum);
        const auto digits = std::count_if(value.begin(), value.end(), [](char16_t c) { return c >= u'0' && c <= u'9'; });
        const bool characters_ok = (!rules.no_at || value.find(u'@') == std::u16string_view::npos) &&
            (!rules.no_percent || value.find(u'%') == std::u16string_view::npos) &&
            (!rules.no_backslash || value.find(u'\\') == std::u16string_view::npos) &&
            (!rules.digits_limited || digits <= rules.max_digits);
        nn::swkbd::SetEnableOkButton(length_ok && characters_ok);
    }
    // The native keyboard reads tpNormal directly for key hit testing in
    // its 1280x720 coordinate space. It calibrates the filtered samples
    // itself for the controller pointer, so leave those samples raw.
    if (input.tpNormal.touched) {
        VPADTouchData calibrated{};
        VPADGetTPCalibratedPoint(VPAD_CHAN_0, &calibrated, &input.tpNormal);
        input.tpNormal = calibrated;
    }
    nn::swkbd::Calc(info);pad.trigger=0;
    if(nn::swkbd::IsNeedCalcSubThreadFont())nn::swkbd::CalcSubThreadFont();
    if(nn::swkbd::IsNeedCalcSubThreadPredict())nn::swkbd::CalcSubThreadPredict();
    const bool accept=!closing && nn::swkbd::IsDecideOkButton(nullptr);
    if(!closing && (accept || ((!game_input || rules.can_cancel) && nn::swkbd::IsDecideCancelButton(nullptr)))){
        text.clear();
        if(accept&&game_input)text=narrow(nn::swkbd::GetInputFormString(),maximum);
        else if(accept){const char16_t *p=nn::swkbd::GetInputFormString();for(unsigned i=0;p&&i<maximum&&p[i];i++){unsigned c=p[i];if(c>=32&&c<127)text+=char(c);}}
        ok=accept;
        closing=true;
        nn::swkbd::DisappearInputForm();
        return true;
    }
    if (closing && nn::swkbd::GetStateInputForm() == nn::swkbd::State::Hidden &&
        nn::swkbd::GetStateKeyboard() == nn::swkbd::State::Hidden) {
        release_native();
        closing=false;
        opened=false;
        finished=true;
        return true;
    }
    if(target)target(true);
    nn::swkbd::DrawTV();
    if(target)target(false);
    nn::swkbd::DrawDRC();pad.trigger=0;return true;
}
}
