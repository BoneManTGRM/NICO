#include "reader.h"

#include <algorithm>
#include <array>
#include <cstdio>
#include <new>
#include <string_view>
#include <vector>

namespace {

constexpr std::size_t id_width = 64;
constexpr std::size_t max_paths = 100000;
constexpr std::string_view header_prefix = "NICO-COVERAGE-1\t1282576027\tcomprun_";

bool lower_hex(std::string_view value, std::size_t width)
{
    return value.size() == width &&
        std::all_of(value.begin(), value.end(), [](char c) {
            return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f');
        });
}

bool valid_header(std::string_view value)
{
    if (value.size() < header_prefix.size()
        || value.substr(0, header_prefix.size()) != header_prefix) {
        return false;
    }
    value.remove_prefix(header_prefix.size());
    return value.size() == 114
        && lower_hex(value.substr(0, 32), 32) && value[32] == '\t'
        && lower_hex(value.substr(33, 40), 40) && value[73] == '\t'
        && lower_hex(value.substr(74), 40);
}

bool valid_row(std::string_view value)
{
    return value.size() == id_width + 2 && value[id_width] == '\t'
        && lower_hex(value.substr(0, id_width), id_width);
}

struct Entry {
    std::array<char, id_width> id;
    bool eligible;
};

int fail(const char *reason)
{
    std::fprintf(stderr, "nico_coverage_unverified:%s\n", reason);
    return 1;
}

int verify(bool inventory_only)
{
    nico_coverage_reader input{stdin, 0};
    char line[NICO_COVERAGE_LINE_CAP];
    std::size_t length = 0;
    if (nico_coverage_next(&input, line, &length) != NICO_COVERAGE_LINE
        || !valid_header({line, length})) {
        return fail("inventory_binding");
    }
    std::array<char, NICO_COVERAGE_LINE_CAP> binding{};
    const auto binding_length = length;
    std::copy_n(line, length, binding.begin());
    std::vector<Entry> inventory;
    for (;;) {
        if (nico_coverage_next(&input, line, &length) != NICO_COVERAGE_LINE) {
            return fail("inventory_incomplete");
        }
        if (length == 0) {
            break;
        }
        if (!valid_row({line, length}) || inventory.size() == max_paths
            || (line[id_width + 1] != 'E' && line[id_width + 1] != 'X')) {
            return fail("inventory_row");
        }
        Entry entry{};
        std::copy_n(line, id_width, entry.id.begin());
        if (!inventory.empty() && !(inventory.back().id < entry.id)) {
            return fail("inventory_order_or_duplicate");
        }
        entry.eligible = line[id_width + 1] == 'E';
        inventory.push_back(entry);
    }
    if (inventory.empty()) {
        return fail("empty_inventory");
    }
    if (inventory_only) {
        if (nico_coverage_next(&input, line, &length) != NICO_COVERAGE_EOF) {
            return fail("unexpected_inventory_only_evidence");
        }
        const auto eligible = static_cast<std::size_t>(std::count_if(
            inventory.begin(), inventory.end(), [](const Entry &entry) { return entry.eligible; }));
        if (std::printf(
                "{\"schema\":\"nico.coverage-inventory-counts.v1\","
                "\"eligible\":%zu,\"supported\":%zu,\"excluded\":%zu,"
                "\"analyzer_membership_verified\":false}\n",
                eligible, inventory.size(), inventory.size() - eligible) < 0
            || std::fflush(stdout) == EOF) {
            return fail("output");
        }
        return 0;
    }
    if (nico_coverage_next(&input, line, &length) != NICO_COVERAGE_LINE
        || std::string_view(line, length) != std::string_view(binding.data(), binding_length)) {
        return fail("evidence_binding");
    }

    std::size_t analyzed = 0;
    std::size_t sampled_without_result = 0;
    std::size_t unsampled = 0;
    std::size_t excluded = 0;
    for (const auto &entry : inventory) {
        if (nico_coverage_next(&input, line, &length) != NICO_COVERAGE_LINE
            || !valid_row({line, length})
            || !std::equal(entry.id.begin(), entry.id.end(), line)) {
            return fail("evidence_membership");
        }
        const char state = line[id_width + 1];
        if (!entry.eligible) {
            if (state != 'X') {
                return fail("eligibility_mismatch");
            }
            ++excluded;
        } else {
            switch (state) {
            case 'A': ++analyzed; break;
            case 'N': ++sampled_without_result; break;
            case 'U': ++unsampled; break;
            default: return fail("eligible_evidence_state");
            }
        }
    }
    if (nico_coverage_next(&input, line, &length) != NICO_COVERAGE_EOF) {
        return fail("trailing_or_invalid_evidence");
    }
    const auto eligible = analyzed + sampled_without_result + unsampled;
    const auto supported = inventory.size();
    if (std::printf(
            "{\"schema\":\"nico.coverage-counts.v1\","
            "\"analyzed\":%zu,\"sampled_without_result\":%zu,"
            "\"unsampled\":%zu,\"excluded\":%zu,"
            "\"eligible\":%zu,\"supported\":%zu,"
            "\"eligible_fraction_applicable\":%s}\n",
            analyzed, sampled_without_result, unsampled, excluded, eligible, supported,
            eligible == 0 ? "false" : "true") < 0 || std::fflush(stdout) == EOF) {
        return fail("output");
    }
    return 0;
}

} // namespace

int main(int argc, char **argv)
{
    const bool inventory_only = argc == 2 && std::string_view(argv[1]) == "--inventory-only";
    if (argc != 1 && !inventory_only) {
        return fail("invalid_arguments");
    }
    try {
        return verify(inventory_only);
    } catch (const std::bad_alloc &) {
        return fail("allocation");
    }
}
