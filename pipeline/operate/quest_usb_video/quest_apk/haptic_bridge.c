// Kuavo MR haptic bridge: receives fixed-size UDP/TCP commands over ADB forward
// and calls the Oculus OVRPlugin native haptic API.
//
// Build with Android NDK for arm64-v8a. Loaded from UnityPlayerActivity via
// System.loadLibrary("hapticbridge").

#include <jni.h>
#include <android/log.h>
#include <arpa/inet.h>
#include <dlfcn.h>
#include <errno.h>
#include <netinet/in.h>
#include <poll.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

#define TAG "KuavoHapticBridge"
#define LOGI(...) __android_log_print(ANDROID_LOG_INFO, TAG, __VA_ARGS__)
#define LOGE(...) __android_log_print(ANDROID_LOG_ERROR, TAG, __VA_ARGS__)

// Signature from OVRPlugin:
// public static extern OVRPlugin.Bool ovrp_SetControllerVibration(
//     uint controllerMask, float frequency, float amplitude);
typedef int (*ovrp_set_vibration_t)(uint32_t controllerMask, float frequency, float amplitude);

typedef struct __attribute__((packed)) {
    char magic[4];       // "KHPT"
    uint8_t version;     // 1
    uint8_t controller;  // 1=left, 2=right, 3=both
    uint8_t mode;        // 0=stop, 1=continuous, 2=pulse
    uint8_t reserved;
    float frequency;     // 0.0 .. 1.0
    float amplitude;     // 0.0 .. 1.0
    uint16_t duration_ms;
    uint16_t sequence;
} HapticPacket;

static volatile int g_running = 1;
static ovrp_set_vibration_t g_set_vibration = NULL;
static pthread_t g_server_thread;

static uint64_t now_ms(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000ULL + (uint64_t)ts.tv_nsec / 1000000ULL;
}

static float clampf(float v, float lo, float hi) {
    if (v < lo) return lo;
    if (v > hi) return hi;
    return v;
}

static int load_ovr_plugin(void) {
    if (g_set_vibration != NULL) return 0;

    // Prefer an already-loaded OVRPlugin; otherwise load the app's private lib.
    void *h = dlopen("libOVRPlugin.so", RTLD_NOW | RTLD_LOCAL);
    if (h == NULL) h = dlopen("libOVRPlugin.so", RTLD_NOW);
    if (h == NULL) {
        LOGE("dlopen libOVRPlugin.so failed: %s", dlerror());
        return -1;
    }
    g_set_vibration = (ovrp_set_vibration_t)dlsym(h, "ovrp_SetControllerVibration");
    if (g_set_vibration == NULL) {
        LOGE("dlsym ovrp_SetControllerVibration failed: %s", dlerror());
        return -1;
    }
    LOGI("OVRPlugin vibration API resolved");
    return 0;
}

static void stop_vibration(void) {
    if (g_set_vibration != NULL) {
        g_set_vibration(3, 0.0f, 0.0f); // both Touch controllers
    }
}

static void apply_packet(const HapticPacket *p) {
    if (memcmp(p->magic, "KHPT", 4) != 0 || p->version != 1) return;

    if (p->mode == 0 || p->amplitude <= 0.0f) {
        stop_vibration();
        return;
    }

    uint32_t mask = (uint32_t)(p->controller & 3);
    if (mask == 0) mask = 3; // both
    float freq = clampf(p->frequency, 0.0f, 1.0f);
    float amp  = clampf(p->amplitude, 0.0f, 1.0f);

    if (g_set_vibration == NULL && load_ovr_plugin() != 0) {
        return;
    }
    g_set_vibration(mask, freq, amp);

    if (p->mode == 2) {
        uint16_t ms = p->duration_ms ? p->duration_ms : 100;
        usleep((useconds_t)ms * 1000);
        g_set_vibration(mask, 0.0f, 0.0f);
    }
}

static int read_full(int fd, void *buf, size_t len) {
    size_t off = 0;
    while (off < len) {
        ssize_t n = recv(fd, (char *)buf + off, len - off, 0);
        if (n <= 0) return -1;
        off += (size_t)n;
    }
    return 0;
}

static void handle_client(int fd) {
    HapticPacket p;
    uint8_t active_mask = 0;

    while (g_running) {
        struct pollfd pfd;
        pfd.fd = fd;
        pfd.events = POLLIN;
        pfd.revents = 0;
        int pr = poll(&pfd, 1, 250);
        if (pr == 0) {
            if (active_mask != 0) {
                stop_vibration();
                active_mask = 0;
            }
            continue;
        }
        if (pr < 0) break;
        if (read_full(fd, &p, sizeof(p)) != 0) break;

        if (memcmp(p.magic, "KHPT", 4) != 0 || p.version != 1) continue;
        if (p.mode == 0 || p.amplitude <= 0.0f) {
            stop_vibration();
            active_mask = 0;
            continue;
        }

        if (g_set_vibration == NULL && load_ovr_plugin() != 0) {
            continue;
        }
        uint32_t mask = (uint32_t)(p.controller & 3);
        if (mask == 0) mask = 3;
        g_set_vibration(mask, clampf(p.frequency, 0.0f, 1.0f),
                        clampf(p.amplitude, 0.0f, 1.0f));
        active_mask = (uint8_t)mask;

        if (p.mode == 2) {
            uint16_t ms = p.duration_ms ? p.duration_ms : 100;
            usleep((useconds_t)ms * 1000);
            g_set_vibration(mask, 0.0f, 0.0f);
            active_mask = 0;
        }
    }

    if (active_mask != 0) stop_vibration();
}

static void *server_thread(void *arg) {
    (void)arg;
    int server = -1;
    while (g_running && server < 0) {
        server = socket(AF_INET, SOCK_STREAM | SOCK_CLOEXEC, 0);
        if (server < 0) {
            LOGE("socket failed: %s", strerror(errno));
            usleep(500000);
            continue;
        }
        int one = 1;
        setsockopt(server, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
        struct sockaddr_in addr;
        memset(&addr, 0, sizeof(addr));
        addr.sin_family = AF_INET;
        addr.sin_port = htons(18000);
        addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
        if (bind(server, (struct sockaddr *)&addr, sizeof(addr)) != 0) {
            LOGE("bind 127.0.0.1:18000 failed: %s", strerror(errno));
            close(server);
            server = -1;
            sleep(1);
        }
    }
    if (server < 0) return NULL;

    if (listen(server, 4) != 0) {
        LOGE("listen failed: %s", strerror(errno));
        close(server);
        return NULL;
    }
    LOGI("haptic TCP server listening on 127.0.0.1:18000");

    while (g_running) {
        int client = accept(server, NULL, NULL);
        if (client < 0) {
            if (errno == EINTR) continue;
            usleep(100000);
            continue;
        }
        LOGI("haptic client connected");
        handle_client(client);
        close(client);
        stop_vibration();
        LOGI("haptic client disconnected");
    }
    close(server);
    return NULL;
}

JNIEXPORT jint JNICALL JNI_OnLoad(JavaVM *vm, void *reserved) {
    (void)vm;
    (void)reserved;
    LOGI("JNI_OnLoad");

    // Unity loads libOVRPlugin during startup; retry without blocking the UI.
    if (pthread_create(&g_server_thread, NULL, server_thread, NULL) == 0) {
        pthread_detach(g_server_thread);
    } else {
        LOGE("failed to create haptic server thread");
    }
    return JNI_VERSION_1_6;
}
