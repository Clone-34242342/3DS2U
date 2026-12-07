#pragma once
#include <string>
#include <vpad/input.h>
namespace swkbd { struct Request; }

namespace wiiu::network_keyboard {
// Games supply their 3DS input rules. Network fields accept printable ASCII.
bool request(const std::string &label,const std::string &initial,unsigned limit,bool secret=false,bool numeric=false,
             const swkbd::Request *game=nullptr);
void input(const VPADStatus &);
bool active();
bool take(std::string &text,bool &accepted);
// GPU thread; tries the native keyboard, false if unavailable. target, if given, readies the TV's (true) or the GamePad's (false)
// buffer before the keyboard is drawn on it (else both go on the bound one)
bool draw(void (*target)(bool tv)=nullptr);
}
