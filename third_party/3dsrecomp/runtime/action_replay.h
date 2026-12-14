#pragma once

#include <charconv>
#include <cstdint>
#include <string>
#include <string_view>
#include <vector>
#include <utility>

namespace action_replay {

enum class Operation { Write, Offset, Buttons, End };

struct Instruction {
    Operation operation;
    std::uint32_t address;
    std::uint32_t value;
    unsigned bytes;
};

inline bool hex_word(std::string_view text, std::uint32_t &word) {
    if (text.size() != 8) return false;
    const auto result = std::from_chars(text.data(), text.data() + text.size(), word, 16);
    return result.ec == std::errc{} && result.ptr == text.data() + text.size();
}

// Parses one cheat. The file loader supplies each named block separately.
inline bool parse(std::string_view text, std::vector<Instruction> &instructions) {
    std::vector<Instruction> candidate;
    unsigned depth = 0;
    while (!text.empty()) {
        const auto newline = text.find('\n');
        auto line = text.substr(0, newline);
        text.remove_prefix(newline == text.npos ? text.size() : newline + 1);
        const auto first = line.find_first_not_of(" \t\r");
        if (first == line.npos) continue;
        line.remove_prefix(first);
        if (line.front() == '#' || line.front() == ';') continue;
        line = line.substr(0, line.find_last_not_of(" \t\r") + 1);
        if (line.size() < 17 || (line[8] != ' ' && line[8] != '\t')) return false;
        const auto second = line.find_first_not_of(" \t", 8);
        std::uint32_t word, value;
        if (second == line.npos || !hex_word(line.substr(0, 8), word) ||
            !hex_word(line.substr(second), value) || candidate.size() == 512) return false;
        const unsigned opcode = word >> 28;
        if (opcode <= 2) {
            const unsigned bytes = 4u >> opcode;
            if ((bytes < 4 && value >> (bytes * 8)) != 0) return false;
            candidate.push_back({Operation::Write, word & 0x0fffffff, value, bytes});
        } else if (word == 0xd3000000) {
            candidate.push_back({Operation::Offset, 0, value, 0});
        } else if (word == 0xdd000000 && value && !(value & ~0xfffu) && depth < 8) {
            ++depth;
            candidate.push_back({Operation::Buttons, 0, value, 0});
        } else if (word == 0xd0000000 && !value && depth) {
            --depth;
            candidate.push_back({Operation::End, 0, 0, 0});
        } else {
            return false;
        }
    }
    if (depth || candidate.empty()) return false;
    instructions.swap(candidate);
    return true;
}

struct Cheat {
    std::string name;
    std::vector<Instruction> instructions;
};

struct CheatList {
    std::string program_hash;
    std::vector<Cheat> cheats;
};

// The file starts with a SHA-256 revision line, then named code blocks.
inline bool parse_list(std::string_view text, CheatList &list) {
    constexpr std::string_view hash_prefix = "code.sha256=";
    const auto newline = text.find('\n');
    if (newline == text.npos) return false;
    auto hash = text.substr(0, newline);
    if (!hash.empty() && hash.back() == '\r') hash.remove_suffix(1);
    if (hash.size() != hash_prefix.size() + 64 || hash.substr(0, hash_prefix.size()) != hash_prefix)
        return false;
    hash.remove_prefix(hash_prefix.size());
    if (hash.find_first_not_of("0123456789abcdef") != hash.npos) return false;
    text.remove_prefix(newline + 1);

    CheatList candidate{std::string(hash), {}};
    while (!text.empty()) {
        const auto position = text.find_first_not_of(" \t\r\n");
        if (position == text.npos) break;
        text.remove_prefix(position);
        const auto boundary = text.find('\n');
        if (boundary == text.npos || candidate.cheats.size() == 32) return false;
        auto heading = text.substr(0, boundary);
        while (!heading.empty() && (heading.back() == '\r' || heading.back() == ' ' || heading.back() == '\t'))
            heading.remove_suffix(1);
        if (heading.size() < 3 || heading.size() > 66 || heading.front() != '[' || heading.back() != ']')
            return false;
        const auto name = heading.substr(1, heading.size() - 2);
        if (name.find_first_of("[]") != name.npos || name.find_first_not_of(" \t") == name.npos) return false;
        for (const auto &existing : candidate.cheats)
            if (existing.name == name) return false;

        text.remove_prefix(boundary + 1);
        // A heading begins a new line. Brackets elsewhere still go through
        // the strict instruction parser.
        const auto next = text.find("\n[");
        const auto end = !text.empty() && text.front() == '[' ? 0 :
            next == text.npos ? text.size() : next + 1;
        Cheat entry{std::string(name), {}};
        if (!parse(text.substr(0, end), entry.instructions)) return false;
        candidate.cheats.push_back(std::move(entry));
        text.remove_prefix(end);
    }
    if (candidate.cheats.empty()) return false;
    list = std::move(candidate);
    return true;
}

// Resolve all writes before changing memory. The caller owns the guest lock
// and validates every destination before applying any part of the cheat.
template<class Write>
bool visit_writes(const std::vector<Instruction> &instructions, std::uint32_t buttons, Write write) {
    std::uint32_t offset = 0;
    unsigned depth = 0;
    unsigned inactive = 0;
    for (const auto &instruction : instructions) {
        switch (instruction.operation) {
        case Operation::Buttons:
            ++depth;
            if (!inactive && (buttons & instruction.value) != instruction.value) inactive = depth;
            break;
        case Operation::End:
            if (depth == inactive) inactive = 0;
            --depth;
            break;
        case Operation::Offset:
            if (!inactive) offset = instruction.value;
            break;
        case Operation::Write:
            if (inactive) break;
            const auto address = std::uint64_t(offset) + instruction.address;
            if (address + instruction.bytes > (std::uint64_t{1} << 32) ||
                !write(static_cast<std::uint32_t>(address), instruction.value, instruction.bytes)) return false;
            break;
        }
    }
    return true;
}

} // namespace action_replay
