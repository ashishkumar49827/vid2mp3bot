/* tinyasr_cli: transcribe a raw float32 mono 16 kHz file.
 * usage: tinyasr_cli MODEL.tzf VAD.onnx LANG AUDIO.f32 [THREADS]
 * prints one JSON array of {"text","start","end"} per line on stdout.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "tinyasr.h"

static float *read_f32(const char *path, size_t *n) {
    FILE *f = fopen(path, "rb");
    if (!f) return NULL;
    fseek(f, 0, SEEK_END);
    long sz = ftell(f);
    fseek(f, 0, SEEK_SET);
    if (sz <= 0) { fclose(f); return NULL; }
    float *buf = (float *)malloc((size_t)sz);
    if (!buf) { fclose(f); return NULL; }
    size_t got = fread(buf, 1, (size_t)sz, f);
    fclose(f);
    *n = got / sizeof(float);
    return buf;
}

int main(int argc, char **argv) {
    if (argc < 5) {
        fprintf(stderr, "usage: %s MODEL.tzf VAD.onnx LANG AUDIO.f32 [THREADS]\n", argv[0]);
        return 2;
    }
    const char *model = argv[1], *vad = argv[2], *lang = argv[3], *audio = argv[4];
    int threads = argc > 5 ? atoi(argv[5]) : 1;
    if (threads < 1) threads = 1;

    char err[512] = {0};
    tinyasr_models *m = tinyasr_load_file(model, vad, err, sizeof err);
    if (!m) { fprintf(stderr, "load failed: %s\n", err); return 3; }
    tinyasr_set_threads(m, (uint32_t)threads);

    size_t n = 0;
    float *pcm = read_f32(audio, &n);
    if (!pcm || n == 0) { fprintf(stderr, "no audio\n"); tinyasr_free(m); return 4; }

    tinyasr_file *f = tinyasr_file_new(m, lang, 0, err, sizeof err);
    if (!f) { fprintf(stderr, "session failed: %s\n", err); free(pcm); tinyasr_free(m); return 5; }

    const size_t chunk = 16000 * 10;          /* 10 s of audio per push */
    for (size_t i = 0; i < n; i += chunk) {
        size_t len = (n - i < chunk) ? (n - i) : chunk;
        tinyasr_file_push(f, pcm + i, len);
        const char *out;
        while ((out = tinyasr_file_next(f)) != NULL) { printf("%s\n", out); fflush(stdout); }
    }
    tinyasr_file_finish(f);
    const char *out;
    while ((out = tinyasr_file_next(f)) != NULL) { printf("%s\n", out); fflush(stdout); }

    tinyasr_file_free(f);
    free(pcm);
    tinyasr_free(m);
    return 0;
}
