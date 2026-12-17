/* One direct H.264 decoder-create attempt. No GetDecoderCaps call or gate.
 * Public NVDEC ABI from pinned nv-codec-headers; normal driver APIs only. */
#include <dynlink_cuda.h>
#include <dynlink_cuviddec.h>
#include <dlfcn.h>
#include <stdio.h>
#include <string.h>

_Static_assert(sizeof(void *) == 8 && sizeof(unsigned long) == 8, "Linux LP64 required");
_Static_assert(sizeof(CUVIDDECODECREATEINFO) == 176, "NVDEC ABI size");
_Static_assert(offsetof(CUVIDDECODECREATEINFO, CodecType) == 24, "codec offset");
_Static_assert(offsetof(CUVIDDECODECREATEINFO, OutputFormat) == 88, "output offset");
_Static_assert(offsetof(CUVIDDECODECREATEINFO, vidLock) == 120, "lock offset");
_Static_assert(offsetof(CUVIDDECODECREATEINFO, enableHistogram) == 136, "tail offset");

#define LOAD(lib, fn) t##fn *fn = (t##fn *)dlsym(lib, #fn); \
    if (!fn) { fprintf(stderr, "missing %s\n", #fn); return 2; }
#define OK(call) do { CUresult status = (call); if (status != CUDA_SUCCESS) { \
    fprintf(stderr, "%s status=%d\n", #call, status); return 3; } } while (0)

int main(int argc, char **argv) {
    setbuf(stdout, NULL);
    if (argc == 2 && !strcmp(argv[1], "--describe")) {
        printf("{\"size\":%zu,\"codec_offset\":%zu,\"output_offset\":%zu,"
               "\"vidlock_offset\":%zu,\"histogram_offset\":%zu,\"gpu_api_called\":false}\n",
               sizeof(CUVIDDECODECREATEINFO), offsetof(CUVIDDECODECREATEINFO, CodecType),
               offsetof(CUVIDDECODECREATEINFO, OutputFormat), offsetof(CUVIDDECODECREATEINFO, vidLock),
               offsetof(CUVIDDECODECREATEINFO, enableHistogram));
        return 0;
    }
    if (argc != 3 || strcmp(argv[1], "--run")) {
        fprintf(stderr, "usage: nvdec_create --describe | --run EXPECTED_PCI_BUS\n"); return 2;
    }
    void *cuda = dlopen("libcuda.so.1", RTLD_NOW | RTLD_LOCAL);
    if (!cuda) { fprintf(stderr, "%s\n", dlerror()); return 2; }
    void *cuvid = dlopen("libnvcuvid.so.1", RTLD_NOW | RTLD_LOCAL);
    if (!cuvid) { fprintf(stderr, "%s\n", dlerror()); return 2; }
    LOAD(cuda, cuInit); LOAD(cuda, cuDeviceGetByPCIBusId); LOAD(cuda, cuDeviceGetPCIBusId);
    LOAD(cuda, cuCtxCreate_v2); LOAD(cuda, cuCtxDestroy_v2); LOAD(cuda, cuGetErrorName);
    LOAD(cuvid, cuvidCreateDecoder); LOAD(cuvid, cuvidDestroyDecoder);
    OK(cuInit(0));
    CUdevice device;
    OK(cuDeviceGetByPCIBusId(&device, argv[2]));
    char pci[32] = {0};
    OK(cuDeviceGetPCIBusId(pci, sizeof(pci), device));
    if (strcmp(pci, argv[2])) {
        fprintf(stderr, "expected canonical PCI address %s, driver returned %s\n", argv[2], pci);
        return 3;
    }
    CUcontext context = NULL; OK(cuCtxCreate_v2(&context, CU_CTX_SCHED_BLOCKING_SYNC, device));
    CUVIDDECODECREATEINFO info = {0};
    info.ulWidth = info.ulMaxWidth = info.ulTargetWidth = 640;
    info.ulHeight = info.ulMaxHeight = info.ulTargetHeight = 480;
    info.ulNumDecodeSurfaces = 20;
    info.CodecType = cudaVideoCodec_H264; info.ChromaFormat = cudaVideoChromaFormat_420;
    info.ulCreationFlags = cudaVideoCreate_PreferCUVID;
    info.OutputFormat = cudaVideoSurfaceFormat_NV12;
    info.DeinterlaceMode = cudaVideoDeinterlaceMode_Weave;
    info.ulNumOutputSurfaces = 2;
    info.display_area.right = 640; info.display_area.bottom = 480;
    info.target_rect.right = 640; info.target_rect.bottom = 480;
    printf("{\"phase\":\"before_create\",\"pci\":\"%s\","
           "\"caps_called\":false,\"width\":640,\"height\":480,\"decode_surfaces\":20,"
           "\"output_surfaces\":2,\"creation_flags\":%lu,\"abi_size\":%zu}\n",
           pci, info.ulCreationFlags, sizeof(info));
    CUvideodecoder decoder = NULL;
    CUresult created = cuvidCreateDecoder(&decoder, &info);
    const char *error_name = NULL;
    CUresult named = cuGetErrorName(created, &error_name);
    printf("{\"phase\":\"create_result\",\"status\":%d,\"status_name\":\"%s\","
           "\"error_name_status\":%d,\"handle_nonnull\":%s,\"frames_decoded\":0}\n",
           created, error_name ? error_name : "unavailable", named, decoder ? "true" : "false");
    int cleanup_ok = (created == CUDA_SUCCESS) == (decoder != NULL);
    if (created == CUDA_SUCCESS) {
        if (!decoder) cleanup_ok = 0;
        else {
            CUresult destroyed = cuvidDestroyDecoder(decoder);
            printf("{\"phase\":\"destroy_decoder\",\"status\":%d}\n", destroyed);
            cleanup_ok = destroyed == CUDA_SUCCESS;
        }
    }
    CUresult destroyed_context = cuCtxDestroy_v2(context);
    printf("{\"phase\":\"destroy_context\",\"status\":%d}\n", destroyed_context);
    dlclose(cuvid); dlclose(cuda);
    return cleanup_ok && destroyed_context == CUDA_SUCCESS ? 0 : 4;
}
