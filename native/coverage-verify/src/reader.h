#ifndef NICO_COVERAGE_READER_H
#define NICO_COVERAGE_READER_H

#include <stddef.h>
#include <stdio.h>

#ifdef __cplusplus
extern "C" {
#endif

#define NICO_COVERAGE_LINE_CAP 192
#define NICO_COVERAGE_MAX_INPUT_BYTES (16u * 1024u * 1024u)

enum nico_coverage_read {
    NICO_COVERAGE_BAD = -1,
    NICO_COVERAGE_EOF = 0,
    NICO_COVERAGE_LINE = 1
};

struct nico_coverage_reader {
    FILE *stream;
    size_t consumed;
};

/* Reads one bounded, LF-terminated ASCII line. No partial lines on EOF. */
enum nico_coverage_read nico_coverage_next(
    struct nico_coverage_reader *reader,
    char output[NICO_COVERAGE_LINE_CAP],
    size_t *length);

#ifdef __cplusplus
}
#endif

#endif
