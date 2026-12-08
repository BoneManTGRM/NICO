#include "reader.h"

enum nico_coverage_read nico_coverage_next(
    struct nico_coverage_reader *reader,
    char output[NICO_COVERAGE_LINE_CAP],
    size_t *length)
{
    size_t used = 0;
    *length = 0;
    for (;;) {
        const int value = fgetc(reader->stream);
        if (value == EOF) {
            return used == 0 && !ferror(reader->stream)
                ? NICO_COVERAGE_EOF : NICO_COVERAGE_BAD;
        }
        if (reader->consumed >= NICO_COVERAGE_MAX_INPUT_BYTES) {
            return NICO_COVERAGE_BAD;
        }
        ++reader->consumed;
        if (value == '\n') {
            output[used] = '\0';
            *length = used;
            return NICO_COVERAGE_LINE;
        }
        if ((value != '\t' && (value < 32 || value > 126))
            || used >= NICO_COVERAGE_LINE_CAP - 1u) {
            return NICO_COVERAGE_BAD;
        }
        output[used++] = (char)value;
    }
}
