#pragma once
#include <string>
#include <vpad/input.h>
namespace wiiu::network_keyboard {
// unicode: the text is UTF-8 both ways (a game's), else only printable ASCII comes back (the network menu's)
void request(const std::string &label,const std::string &initial,unsigned limit,bool secret=false,bool numeric=false,bool unicode=false);
void input(const VPADStatus &);
bool active();
bool take(std::string &text,bool &accepted);
// GPU thread; tries the native keyboard, false if unavailable. target, if given, readies the TV's (true) or the GamePad's (false)
// buffer before the keyboard is drawn on it (else both go on the bound one)
bool draw(void (*target)(bool tv)=nullptr);
bool fallback_pending();
void fallback_finish(const std::string &,bool);
std::string label();
std::string initial();
unsigned limit();
bool secret();
bool numeric();
}
