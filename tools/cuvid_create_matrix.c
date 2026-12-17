/* Bounded direct decoder-create probe: no capability query or capability gate.
 * Each process owns one CUDA context, one CUVID lock and at most one decoder.
 * PreferCUDA/JPEG success would NOT establish dedicated NVDEC execution. */
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#include <dynlink_cuda.h>
#include <dynlink_cuviddec.h>
#include <dlfcn.h>
#include <limits.h>
#include <link.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

_Static_assert(sizeof(void *) == 8 && sizeof(unsigned long) == 8, "LP64");
_Static_assert(sizeof(CUVIDDECODECREATEINFO) == 176, "NVDEC ABI");
_Static_assert(offsetof(CUVIDDECODECREATEINFO, CodecType) == 24, "codec ABI");
_Static_assert(offsetof(CUVIDDECODECREATEINFO, OutputFormat) == 88, "output ABI");
_Static_assert(offsetof(CUVIDDECODECREATEINFO, vidLock) == 120, "lock ABI");
_Static_assert(offsetof(CUVIDDECODECREATEINFO, enableHistogram) == 136, "tail ABI");

struct format { const char *name; cudaVideoCodec codec; unsigned depth; };
static const struct format formats[] = {
    {"h264", cudaVideoCodec_H264, 8}, {"hevc8", cudaVideoCodec_HEVC, 8},
    {"hevc10", cudaVideoCodec_HEVC, 10}, {"vp9_8", cudaVideoCodec_VP9, 8},
    {"vp9_10", cudaVideoCodec_VP9, 10}, {"mpeg2", cudaVideoCodec_MPEG2, 8},
    {"mpeg4", cudaVideoCodec_MPEG4, 8}, {"vc1", cudaVideoCodec_VC1, 8},
    {"vp8", cudaVideoCodec_VP8, 8}, {"jpeg", cudaVideoCodec_JPEG, 8}
};
static const unsigned flags[] = {cudaVideoCreate_Default, cudaVideoCreate_PreferCUDA,
                                 cudaVideoCreate_PreferCUVID};
#define NFORMATS (sizeof(formats)/sizeof(formats[0]))
#define NCASES (NFORMATS * 3 + 1)
#define LOAD(lib, fn) t##fn *fn = (t##fn *)dlsym(lib, #fn); \
    if (!fn) { fprintf(stderr, "incompatible library: missing %s\n", #fn); return 3; }
#define CHECK(call) do { CUresult s = (call); \
    printf("{\"phase\":\"setup\",\"operation\":\"%s\",\"status\":%d}\n", #call, s); \
    if (s != CUDA_SUCCESS) { good = 0; goto cleanup; } } while (0)

static void parameters(unsigned index, CUVIDDECODECREATEINFO *p, const struct format **fmt) {
    unsigned i = index == NCASES - 1 ? 0 : index / 3;
    *fmt = &formats[i];
    memset(p, 0, sizeof(*p));
    p->ulWidth = p->ulMaxWidth = p->ulTargetWidth = index == NCASES - 1 ? 1920 : 640;
    p->ulHeight = p->ulMaxHeight = p->ulTargetHeight = index == NCASES - 1 ? 1088 : 480;
    p->ulNumDecodeSurfaces = 20; p->ulNumOutputSurfaces = 2;
    p->CodecType = (*fmt)->codec; p->ChromaFormat = cudaVideoChromaFormat_420;
    p->bitDepthMinus8 = (*fmt)->depth - 8;
    p->OutputFormat = p->bitDepthMinus8 ? cudaVideoSurfaceFormat_P016 : cudaVideoSurfaceFormat_NV12;
    p->DeinterlaceMode = cudaVideoDeinterlaceMode_Weave;
    p->ulCreationFlags = index == NCASES - 1 ? 4 : flags[index % 3];
    p->display_area.right = p->ulWidth; p->display_area.bottom = p->ulHeight;
    p->target_rect.right = p->ulWidth; p->target_rect.bottom = p->ulHeight;
}

/* Keep library identity on stderr so existing JSON-lines consumers still work.
 * An unversioned or ABI-only filename cannot prove a driver build. */
static int valid_build(const char *v) {
    size_t n = strlen(v);
    return n >= 3 && n <= NAME_MAX && strchr(v, '.') && !strstr(v, "..") &&
           v[0] != '.' && v[n-1] != '.' && strspn(v, "0123456789.") == n;
}

static int open_driver(const char *stem, const char *required, void **handle,
                       char build[NAME_MAX + 1]) {
    char soname[64];
    snprintf(soname, sizeof(soname), "%s.1", stem);
    *handle = dlopen(soname, RTLD_NOW | RTLD_LOCAL);
    if (!*handle) {
        fprintf(stderr, "cannot load %s: %s\n", soname, dlerror());
        return 2;
    }
    struct link_map *map = NULL;
    char resolved[PATH_MAX];
    if (dlinfo(*handle, RTLD_DI_LINKMAP, &map) || !map || !map->l_name ||
            !realpath(map->l_name, resolved)) {
        fprintf(stderr, "cannot identify %s\n", soname);
        return 2;
    }
    const char *base = strrchr(resolved, '/') + 1;
    size_t len = strlen(stem);
    if (!strncmp(base, stem, len) && base[len] == '.') {
        const char *v = base + len + 1;
        if (valid_build(v)) strcpy(build, v);
    }
    fprintf(stderr, "library=%s resolved=%s filename_build=%s\n",
            soname, resolved, build[0] ? build : "unknown");
    if (required && strcmp(required, build)) {
        fprintf(stderr, "incompatible %s: expected build %s\n", soname, required);
        return 3;
    }
    return 0;
}

int main(int argc, char **argv) {
    setbuf(stdout, NULL);
    if (argc == 2 && !strcmp(argv[1], "--describe")) {
        for (unsigned i = 0; i < NCASES; i++) {
            CUVIDDECODECREATEINFO p; const struct format *f; parameters(i, &p, &f);
            printf("{\"index\":%u,\"codec\":\"%s\",\"codec_enum\":%d,\"depth\":%u,"
                   "\"flags\":%lu,\"width\":%lu,\"height\":%lu,\"output_enum\":%d,"
                   "\"abi_size\":%zu,\"caps_called\":false,\"gpu_api_called\":false}\n",
                   i, f->name, p.CodecType, f->depth, p.ulCreationFlags, p.ulWidth,
                   p.ulHeight, p.OutputFormat, sizeof(p));
        }
        return 0;
    }
    if ((argc != 4 && argc != 6) || strcmp(argv[1], "--run")) return 2;
    const char *required = NULL;
    if (argc == 6) {
        if (strcmp(argv[4], "--require-version") || !valid_build(argv[5])) return 2;
        required = argv[5];
    }
    char *end; unsigned long index = strtoul(argv[3], &end, 10);
    if (!argv[3][0] || *end || index >= NCASES) return 2;
    void *cuda = NULL, *cuvid = NULL;
    char cuda_build[NAME_MAX + 1] = {0}, cuvid_build[NAME_MAX + 1] = {0};
    int rc = open_driver("libcuda.so", required, &cuda, cuda_build);
    if (!rc) rc = open_driver("libnvcuvid.so", required, &cuvid, cuvid_build);
    if (rc) return rc;
    if (cuda_build[0] && cuvid_build[0] && strcmp(cuda_build, cuvid_build)) {
        fprintf(stderr, "incompatible library builds for this comparison\n");
        return 3;
    }
    LOAD(cuda, cuInit); LOAD(cuda, cuDeviceGetByPCIBusId);
    LOAD(cuda, cuDeviceGetPCIBusId);
    LOAD(cuda, cuCtxCreate_v2); LOAD(cuda, cuCtxPopCurrent_v2); LOAD(cuda, cuCtxDestroy_v2);
    LOAD(cuda, cuGetErrorName);
    LOAD(cuvid, cuvidCtxLockCreate); LOAD(cuvid, cuvidCtxLockDestroy);
    LOAD(cuvid, cuvidCtxLock); LOAD(cuvid, cuvidCtxUnlock);
    LOAD(cuvid, cuvidCreateDecoder); LOAD(cuvid, cuvidDestroyDecoder);
    CUcontext ctx = NULL, popped = NULL;
    CUvideoctxlock lock = NULL; CUvideodecoder decoder = NULL;
    int good = 1, held = 0; CUresult created = CUDA_ERROR_UNKNOWN;
    CHECK(cuInit(0));
    CUdevice device; CHECK(cuDeviceGetByPCIBusId(&device, argv[2]));
    char pci[32] = {0};
    CHECK(cuDeviceGetPCIBusId(pci, sizeof(pci), device));
    if (strcmp(pci, argv[2])) { good = 0; goto cleanup; }
    CHECK(cuCtxCreate_v2(&ctx, CU_CTX_SCHED_BLOCKING_SYNC, device));
    CHECK(cuCtxPopCurrent_v2(&popped));
    if (popped != ctx) { good = 0; goto cleanup; }
    CHECK(cuvidCtxLockCreate(&lock, ctx));
    CHECK(cuvidCtxLock(lock, 0)); held = 1;
    CUVIDDECODECREATEINFO p; const struct format *f; parameters(index, &p, &f);
    p.vidLock = lock;
    printf("{\"phase\":\"before_create\",\"index\":%lu,\"codec\":\"%s\",\"flags\":%lu,"
           "\"depth\":%u,\"width\":%lu,\"height\":%lu,\"output_enum\":%d,"
           "\"valid_lock\":true,\"caps_called\":false,\"pci\":\"%s\"}\n",
           index, f->name, p.ulCreationFlags, f->depth, p.ulWidth, p.ulHeight, p.OutputFormat, pci);
    created = cuvidCreateDecoder(&decoder, &p);
    const char *error = NULL; CUresult named = cuGetErrorName(created, &error);
    printf("{\"phase\":\"create_result\",\"status\":%d,\"name\":\"%s\","
           "\"error_name_status\":%d,\"handle_nonnull\":%s,\"frames_decoded\":0}\n",
           created, error ? error : "unknown", named, decoder ? "true" : "false");
    if ((created == CUDA_SUCCESS) != (decoder != NULL)) good = 0;
cleanup:
    if (decoder && created == CUDA_SUCCESS) {
        CUresult s = cuvidDestroyDecoder(decoder);
        printf("{\"phase\":\"destroy_decoder\",\"status\":%d}\n", s); good &= s == CUDA_SUCCESS;
    }
    if (held) {
        CUresult s = cuvidCtxUnlock(lock, 0);
        printf("{\"phase\":\"unlock\",\"status\":%d}\n", s); good &= s == CUDA_SUCCESS;
    }
    if (lock) {
        CUresult s = cuvidCtxLockDestroy(lock);
        printf("{\"phase\":\"destroy_lock\",\"status\":%d}\n", s); good &= s == CUDA_SUCCESS;
    }
    if (ctx) {
        CUresult s = cuCtxDestroy_v2(ctx);
        printf("{\"phase\":\"destroy_context\",\"status\":%d}\n", s); good &= s == CUDA_SUCCESS;
    }
    dlclose(cuvid); dlclose(cuda);
    return good ? 0 : 4;
}
