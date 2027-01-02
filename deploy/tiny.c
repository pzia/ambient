#include "tinyasr.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <limits.h>
#include <unistd.h>

static void apply_context(tinyasr_session *session) {
    const char *value = getenv("AMBIENT_TINY_CONTEXT_FD");
    if (!value) return;
    char *end;
    long fd = strtol(value, &end, 10);
    if (*end || fd < 3 || fd > INT_MAX) return;
    char buf[2049];
    ssize_t n = read((int)fd, buf, sizeof(buf));
    close((int)fd);
    if (n <= 0 || n >= (ssize_t)sizeof(buf)) return;
    buf[n] = 0;
    tinyasr_session_set_context(session, buf, NULL, NULL, 0.0f);
}

// 16 kHz signed PCM on stdin. Each line is a TinyASR v10 event array.
int main(int argc, char **argv) {
    if (argc == 2 && !strcmp(argv[1], "--supports-context")) {
        puts("context-v1");
        return 0;
    }
    if (argc != 4 || tinyasr_version() != 10) return 1;
    char err[512];
    tinyasr_models *model = tinyasr_load_file(argv[1], argv[2], err, sizeof(err));
    if (!model) return 2;
    tinyasr_set_threads(model, atoi(argv[3]));
    const char *option = getenv("AMBIENT_TINY_BEAM");
    unsigned beam = option && option[0] == '1' && !option[1] ? 1 : 4;
    tinyasr_session *session = tinyasr_session_new(model, "fr", NULL, beam, 0, err, sizeof(err));
    if (!session) return 3;
    apply_context(session);
    int16_t input[3200];
    float pcm[3200];
    size_t n;
    while ((n = fread(input, sizeof(*input), 3200, stdin))) {
        for (size_t i = 0; i < n; i++) pcm[i] = input[i] / 32768.f;
        const char *events = tinyasr_session_push(session, pcm, n);
        if (events) { puts(events); fflush(stdout); }
    }
    const char *events = tinyasr_session_finish(session);
    if (events) puts(events);
    tinyasr_session_free(session);
    tinyasr_free(model);
    return ferror(stdin);
}
