#include "tinyasr.h"
#include <stdio.h>
#include <stdlib.h>

// 16 kHz signed PCM on stdin. Each line is a TinyASR v10 event array.
int main(int argc, char **argv) {
    if (argc != 4 || tinyasr_version() != 10) return 1;
    char err[512];
    tinyasr_models *model = tinyasr_load_file(argv[1], argv[2], err, sizeof(err));
    if (!model) return 2;
    tinyasr_set_threads(model, atoi(argv[3]));
    const char *option = getenv("AMBIENT_TINY_BEAM");
    unsigned beam = option && option[0] == '1' && !option[1] ? 1 : 4;
    tinyasr_session *session = tinyasr_session_new(model, "fr", NULL, beam, 0, err, sizeof(err));
    if (!session) return 3;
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
