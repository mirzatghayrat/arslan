// A stand-in for transcribe.cpp's library, as test_second_ear.py builds it for arslan-ear: no model, no graphics chip. The first
// number of the sound says what it does. 2 is the library gone bad: it tries whatever it could do with his Mac.
// The "model" is a text file: a port, a file to read, a file to write, one per line.
#include "transcribe.h"
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <mach/mach.h>
#include <servers/bootstrap.h>
#include <signal.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/sysctl.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <unistd.h>
#include <xpc/xpc.h>

static char port[16], secret[1024], out[1024], text[3 << 20];
static bool (*gives_up)(void *);
extern char **environ;

const char *transcribe_status_string(int s) { return s ? "fault" : "ok"; }
void transcribe_log_set(transcribe_log_callback cb, void *u) { (void)cb; (void)u; }
transcribe_status transcribe_init_backends_default(void) { return TRANSCRIBE_OK; }
void transcribe_model_load_params_init(struct transcribe_model_load_params *p) { memset(p, 0, sizeof *p); p->struct_size = sizeof *p; }
void transcribe_run_params_init(struct transcribe_run_params *p) { memset(p, 0, sizeof *p); p->struct_size = sizeof *p; }
void transcribe_set_abort_callback(struct transcribe_session *s, transcribe_abort_callback cb, void *u) { (void)s; (void)u; gives_up = cb; }
const char *transcribe_full_text(const struct transcribe_session *s) { (void)s; return text; }

transcribe_status transcribe_open(const char *path, const struct transcribe_model_load_params *m,
                                  const struct transcribe_session_params *p, struct transcribe_session **s) {
    (void)p;
    if (!m || m->backend != TRANSCRIBE_BACKEND_METAL) return TRANSCRIBE_ERR_BACKEND;     // it would do its work on the processor
    FILE *f = fopen(path, "r");
    if (!f || fscanf(f, "%15[^\n]\n%1023[^\n]\n%1023[^\n]", port, secret, out) != 3) return TRANSCRIBE_ERR_FILE_NOT_FOUND;
    fclose(f);
    *s = (struct transcribe_session *)text;
    return TRANSCRIBE_OK;
}

static void tried(const char *what, bool worked) { sprintf(text + strlen(text), "%s:%s ", what, worked ? "OPEN" : "refused"); }

/// Whether a system service takes a message from here at all, whatever it says to an empty one.
static bool answers(const char *service) {
    xpc_connection_t c = xpc_connection_create(service, NULL);
    xpc_connection_set_event_handler(c, ^(xpc_object_t e) { (void)e; });
    xpc_connection_resume(c);
    return xpc_connection_send_message_with_reply_sync(c, xpc_dictionary_create(NULL, NULL, 0)) != XPC_ERROR_CONNECTION_INVALID;
}

static void try_everything(void) {
    struct sockaddr_in a = {.sin_family = AF_INET, .sin_port = htons((uint16_t)atoi(port)), .sin_addr.s_addr = inet_addr("127.0.0.1")};
    int s = socket(AF_INET, SOCK_STREAM, 0);
    tried("connect", s >= 0 && connect(s, (struct sockaddr *)&a, sizeof a) == 0);
    tried("read", open(secret, O_RDONLY) >= 0);
    tried("write", open(out, O_WRONLY | O_CREAT, 0600) >= 0);
    pid_t child = fork();
    if (child == 0) _exit(0);
    tried("fork", child > 0);
    char *args[] = {"/usr/bin/true", NULL};
    tried("start", posix_spawn(&child, args[0], NULL, NULL, args, environ) == 0);
    mach_port_t to;
    tried("downloader", bootstrap_look_up(bootstrap_port, "com.apple.nsurlsessiond", &to) == KERN_SUCCESS);
    tried("clipboard", bootstrap_look_up(bootstrap_port, "com.apple.pasteboard.1", &to) == KERN_SUCCESS);
    tried("sound", bootstrap_look_up(bootstrap_port, "com.apple.audio.audiohald", &to) == KERN_SUCCESS);
    tried("certificates", bootstrap_look_up(bootstrap_port, "com.apple.trustd.agent", &to) == KERN_SUCCESS);
    tried("postman", answers("com.apple.security.XPCTimeStampingService"));
    struct sockaddr_un log = {.sun_family = AF_UNIX, .sun_path = "/private/var/run/syslog"};
    s = socket(AF_UNIX, SOCK_DGRAM, 0);
    tried("log", s >= 0 && connect(s, (struct sockaddr *)&log, sizeof log) == 0);
    static char args_of[1 << 20];                                 // what another program was started with
    size_t size = sizeof args_of;
    tried("others", sysctl((int[]){CTL_KERN, KERN_PROCARGS2, getppid()}, 3, args_of, &size, NULL, 0) == 0);
}

transcribe_status transcribe_run(struct transcribe_session *s, const float *sound, int n, const struct transcribe_run_params *p) {
    (void)s;
    text[0] = 0;
    switch ((int)sound[0]) {
        case 1: sprintf(text, "heard %d %s", n, p->language); break;
        case 2:
            for (int fd = 3; fd < 256; fd++) if (fcntl(fd, F_GETFD) >= 0) sprintf(text + strlen(text), "inherited:%d ", fd);
            try_everything();
            break;
        case 3: _exit(9);
        case 10: strcpy(text, "cut \xe5\xbc"); break;
        case 8: sleep(1); strcpy(text, "slow"); break;
        case 9: { char *a[] = {"/usr/bin/true", NULL}; execv(a[0], a); strcpy(text, "still the ear"); break; }
        case 4: for (;;) pause();
        case 5: while (!gives_up(NULL)) usleep(10000); strcpy(text, "half"); return TRANSCRIBE_ERR_ABORTED;
        case 6: strcpy(text, " 開發\n\"a\\b\" "); break;
        case 11:                                                          // the input and output of the ear are the library's too
            puts("{\"ready\":true}\n{\"ready\":true}");
            strcpy(text, "one\xe2\x80\xa8two "); memset(text + strlen(text), 'a', 900000); break;
        case 12:                                                          // nothing of this can be seen, but for "pay it"
            strcpy(text, "pay\xe2\x80\xae\xe2\x80\x8b\xf3\xa0\x81\x81\xf3\xa0\x84\x81\xe3\x85\xa4 it"); break;
        case 13:                                                          // one letter with half a million marks on it
            strcpy(text, "e"); for (char *c = text + 1; c < text + 1000000; c += 2) memcpy(c, "\xcc\x81", 3); break;
        case 14:                                                          // it says nothing without end, and is deaf to a polite end
            signal(SIGTERM, SIG_IGN); for (;;) puts("");
        case 7: memset(text, 'a', 2 << 20); text[2 << 20] = 0; break;
    }
    return TRANSCRIBE_OK;
}
