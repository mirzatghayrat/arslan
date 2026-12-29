// arslan-ear: the second ear of a call. It turns one finished sentence at a time into text with Transcribe 2, through
// transcribe.cpp, on this Mac. arslan-voice starts it in ear.sb's sandbox when a call starts and the model has been downloaded;
// it ends when its input closes. A fault here costs a better transcript, never the call.
//
//   arslan-ear MODEL LANGUAGE
// stdin, one after the other:  uint32 id, uint32 count, count floats of 16 kHz mono sound (little-endian)
// stdout, one JSON object per line:
//   {"ready":true}
//   {"id":7,"text":"..."}      no text: nothing was understood, or the work failed or took too long
#include "transcribe.h"
#include <stdio.h>
#include <stdlib.h>
#include <pthread.h>
#include <time.h>
#include <unistd.h>

#define LONGEST (130u * 16000u)   // arslan-voice keeps less (Later.swift); more means that the two are out of step
#define PATIENCE 10.0             // seconds of work on one sentence: by then nobody waits for it any more

static double now(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (double)t.tv_sec + (double)t.tv_nsec / 1e9;
}

static double until;
static bool too_long(void *unused) { (void)unused; return now() > until; }

static void warn(transcribe_log_level level, const char *line, void *unused) {
    (void)unused;
    if (level == TRANSCRIBE_LOG_LEVEL_WARN || level == TRANSCRIBE_LOG_LEVEL_ERROR) fputs(line, stderr);
}

static void answer(uint32_t id, const char *text) {
    printf("{\"id\":%u,\"text\":\"", id);
    for (const unsigned char *c = (const unsigned char *)(text ? text : ""); *c; c++) {
        if (*c == '"' || *c == '\\') putchar('\\');
        putchar(*c < 0x20 ? ' ' : *c);
    }
    puts("\"}");
    fflush(stdout);
}

/// While the model loads or works nobody reads the input, so its end alone would be noticed late.
static void *leave_with_the_call(void *unused) {
    (void)unused;
    while (getppid() != 1) sleep(1);
    _exit(0);
}

static int listen(const char *model, const char *language) {
    pthread_t watch;
    if (pthread_create(&watch, NULL, leave_with_the_call, NULL)) return 1;
    transcribe_log_set(warn, NULL);
    struct transcribe_session *session = NULL;
    int status = transcribe_init_backends_default();
    struct transcribe_model_load_params load;
    transcribe_model_load_params_init(&load);
    load.backend = TRANSCRIBE_BACKEND_METAL;     // or none: on the processor it would hold up every sentence and hear less
    if (status == TRANSCRIBE_OK) status = transcribe_open(model, &load, NULL, &session);
    if (status != TRANSCRIBE_OK) {
        fprintf(stderr, "arslan-ear: %s\n", transcribe_status_string(status));
        return 1;
    }
    transcribe_set_abort_callback(session, too_long, NULL);
    struct transcribe_run_params params;
    transcribe_run_params_init(&params);
    params.timestamps = TRANSCRIBE_TIMESTAMPS_NONE;
    params.transcript_style = TRANSCRIBE_TRANSCRIPT_STYLE_CLEAN;
    params.language = language;     // named, not detected: detection put Japanese and Korean words into Chinese sentences

    // The graphics code is compiled at the first run: a second of silence, so that his first sentence need not wait for it.
    float *sound = calloc(LONGEST, sizeof *sound);
    if (!sound) return 1;
    until = now() + 60;
    if (transcribe_run(session, sound, 16000, &params) != TRANSCRIBE_OK) return 1;
    puts("{\"ready\":true}");
    fflush(stdout);

    uint32_t head[2];
    while (fread(head, sizeof head[0], 2, stdin) == 2) {
        if (head[1] == 0 || head[1] > LONGEST || fread(sound, sizeof *sound, head[1], stdin) != head[1]) return 1;
        until = now() + PATIENCE;
        status = transcribe_run(session, sound, (int)head[1], &params);
        answer(head[0], status == TRANSCRIBE_OK ? transcribe_full_text(session) : NULL);
    }
    return 0;
}

int main(int argc, char **argv) {
    _exit(argc == 3 ? listen(argv[1], argv[2]) : 2);     // not `return`: the library's own clean-up at the end aborts
}
