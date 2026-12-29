// arslan-mouth: the voice of a call that is made on this Mac. It turns the sounds of one sentence at a time into speech with
// Kokoro, through ONNX Runtime. Arslan's server starts it in mouth.sb's sandbox when a call starts and the voice has been
// downloaded; it ends when its input closes. It gets numbers of sounds and never sees a word.
//
//   arslan-mouth MODEL VOICES SPEAKER
// stdin, one after the other:   uint32 id, uint32 count, float speed, count int32 sounds (little-endian)
// stdout, one after the other:  uint32 id, uint32 count, count int16 of 24 kHz mono sound; a count of 0: it could not be made
#include "onnxruntime_c_api.h"
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

#define LONGEST 510         // sounds in one go, and as many styles has a speaker: one for each length
#define STYLE 256
#define THREADS 4           // a first value

static const OrtApi *ort;

static bool failed(OrtStatus *status) {
    if (!status) return false;
    fprintf(stderr, "arslan-mouth: %s\n", ort->GetErrorMessage(status));
    ort->ReleaseStatus(status);
    return true;
}

/// While the model loads or works nobody reads the input, so its end alone would be noticed late.
static void *leave_with_the_server(void *unused) {
    (void)unused;
    while (getppid() != 1) sleep(1);
    _exit(0);
}

static float styles[LONGEST][STYLE];

/// Writes the speech of `count` sounds, which stand from ids[1] on: the model wants an empty one before and behind them.
static bool say(OrtSession *session, OrtMemoryInfo *memory, uint32_t id, int64_t *ids, uint32_t count, float speed, bool aloud) {
    const char *names[] = {"tokens", "style", "speed"}, *made[] = {"audio"};
    const int64_t shape[] = {1, count + 2}, style[] = {1, STYLE}, one[] = {1};
    OrtValue *in[3] = {0}, *out = NULL;
    OrtTensorTypeAndShapeInfo *info = NULL;
    float *sound = NULL;
    size_t size = 0;
    ONNXTensorElementDataType type = ONNX_TENSOR_ELEMENT_DATA_TYPE_UNDEFINED;
    ids[0] = ids[count + 1] = 0;
    bool good = !failed(ort->CreateTensorWithDataAsOrtValue(memory, ids, (count + 2) * sizeof *ids, shape, 2, ONNX_TENSOR_ELEMENT_DATA_TYPE_INT64, &in[0]))
        && !failed(ort->CreateTensorWithDataAsOrtValue(memory, styles[count], sizeof styles[0], style, 2, ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT, &in[1]))
        && !failed(ort->CreateTensorWithDataAsOrtValue(memory, &speed, sizeof speed, one, 1, ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT, &in[2]))
        && !failed(ort->Run(session, NULL, names, (const OrtValue *const *)in, 3, made, 1, &out))
        && !failed(ort->GetTensorTypeAndShape(out, &info)) && !failed(ort->GetTensorShapeElementCount(info, &size))
        && !failed(ort->GetTensorElementType(info, &type)) && type == ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT
        && !failed(ort->GetTensorMutableData(out, (void **)&sound));
    if (aloud) {
        uint32_t head[] = {id, good ? (uint32_t)size : 0};
        int16_t *pcm = malloc(size * sizeof *pcm + 1);
        if (!pcm) return false;
        for (size_t i = 0; i < head[1]; i++) {
            float x = sound[i] > 1 ? 1 : sound[i] < -1 ? -1 : sound[i];
            pcm[i] = (int16_t)(x * 32767);
        }
        fwrite(head, sizeof head[0], 2, stdout);
        fwrite(pcm, sizeof *pcm, head[1], stdout);
        free(pcm);
        if (fflush(stdout)) return false;                            // nobody hears it any more
    }
    if (info) ort->ReleaseTensorTypeAndShapeInfo(info);
    if (out) ort->ReleaseValue(out);
    for (int i = 0; i < 3; i++) if (in[i]) ort->ReleaseValue(in[i]);
    return aloud || good;
}

static int speak(const char *model, const char *voices, long speaker) {
    pthread_t watch;
    if (pthread_create(&watch, NULL, leave_with_the_server, NULL)) return 1;
    FILE *file = fopen(voices, "rb");
    if (!file || fseek(file, speaker * (long)sizeof styles, SEEK_SET) || fread(styles, sizeof styles, 1, file) != 1) return 1;
    fclose(file);
    OrtEnv *env = NULL;
    OrtSessionOptions *options = NULL;
    OrtSession *session = NULL;
    OrtMemoryInfo *memory = NULL;
    ort = OrtGetApiBase()->GetApi(ORT_API_VERSION);
    if (!ort || failed(ort->CreateEnv(ORT_LOGGING_LEVEL_ERROR, "arslan-mouth", &env)) || failed(ort->DisableTelemetryEvents(env))
        || failed(ort->CreateSessionOptions(&options)) || failed(ort->SetIntraOpNumThreads(options, THREADS))
        || failed(ort->CreateSession(env, model, options, &session))
        || failed(ort->CreateCpuMemoryInfo(OrtArenaAllocator, OrtMemTypeDefault, &memory))) return 1;

    static int64_t ids[LONGEST + 2];
    static int32_t sounds[LONGEST];
    for (int i = 0; i < 40; i++) ids[i] = 16;                        // the first run is slow, so one that nobody hears comes first
    if (!say(session, memory, 0, ids, 20, 1, false)) return 1;
    struct { uint32_t id, count; float speed; } head;
    while (fread(&head, sizeof head, 1, stdin) == 1) {
        if (head.count == 0 || head.count >= LONGEST || fread(sounds, sizeof *sounds, head.count, stdin) != head.count) return 1;
        for (uint32_t i = 0; i < head.count; i++) ids[i + 1] = sounds[i];
        if (!say(session, memory, head.id, ids, head.count, head.speed, true)) return 1;
    }
    return 0;
}

int main(int argc, char **argv) {
    _exit(argc == 4 ? speak(argv[1], argv[2], atol(argv[3])) : 2);
}
