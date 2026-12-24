// SPDX-License-Identifier: GPL-2.0-only
// Linux userspace, NVIDIA R580 public headers. Each engine uses a separate GET
// so an unsupported route cannot invalidate another engine's result.
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <unistd.h>

#include "nvos.h"
#include "nv_escape.h"
#include "nv-ioctl-numbers.h"
#include "class/cl0073.h"
#include "class/cl0080.h"
#include "class/cl2080.h"
#include "class/cl2080_notification.h"
#include "ctrl/ctrl0000/ctrl0000gpu.h"
#include "ctrl/ctrl2080/ctrl2080flcn.h"
#include "ctrl/ctrl2080/ctrl2080gpu.h"
#include "ctrl/ctrl2080/ctrl2080bus.h"
#include "ctrl/ctrl2080/ctrl2080gr.h"
#include "ctrl/ctrl0080/ctrl0080gpu.h"
#include "ctrl/ctrl0080/ctrl0080bsp.h"
#include "ctrl/ctrl0080/ctrl0080msenc.h"

typedef struct { int os_error; NvU32 rm_status; } Result;

static Result control(int fd, NvHandle client, NvHandle object, NvU32 cmd,
                      void *params, size_t size)
{
    NVOS54_PARAMETERS req = {.hClient = client, .hObject = object, .cmd = cmd,
                             .params = params, .paramsSize = size};
    int rc = ioctl(fd, _IOWR(NV_IOCTL_MAGIC, NV_ESC_RM_CONTROL, NVOS54_PARAMETERS), &req);
    return (Result){rc < 0 ? errno : 0, req.status};
}

static int ok(Result r) { return !r.os_error && !r.rm_status; }

static NvHandle alloc_child(int fd, NvHandle root, NvHandle parent, NvU32 cls,
                            void *params, size_t size)
{
    NVOS64_PARAMETERS req = {.hRoot = root, .hObjectParent = parent, .hClass = cls,
                             .pAllocParms = params, .paramsSize = size};
    if (ioctl(fd, _IOWR(NV_IOCTL_MAGIC, NV_ESC_RM_ALLOC, NVOS64_PARAMETERS), &req) < 0) {
        perror("RM allocation");
        return 0;
    }
    if (req.status) fprintf(stderr, "RM allocation 0x%x status=0x%x\n", cls, req.status);
    return req.status ? 0 : req.hObjectNew;
}

static void print_status(Result r)
{
    printf("\"os_error\":%d,\"rm_status\":", r.os_error);
    if (r.os_error) fputs("null", stdout);
    else printf("%u", r.rm_status);
}

static void print_caps(Result status, const NvU8 *bytes, size_t count)
{
    print_status(status);
    fputs(",\"caps_hex\":", stdout);
    if (!ok(status)) {
        fputs("null", stdout);
        return;
    }
    putchar('"');
    for (size_t i = 0; i < count; ++i) printf("%02x", (unsigned)bytes[i]);
    putchar('"');
}

// A late host query has different provenance from a passive import log.
// Ask for each index separately to retain partial results on older chips.
static void gr_caps(int fd, NvHandle client, NvHandle device, NvHandle sub, const char *bdf)
{
    static const struct { const char *name; NvU32 index; } fields[] = {
        {"shader_pipe_count", NV2080_CTRL_GR_INFO_INDEX_SHADER_PIPE_COUNT},
        {"shader_pipe_sub_count", NV2080_CTRL_GR_INFO_INDEX_SHADER_PIPE_SUB_COUNT},
        {"gpu_core_count", NV2080_CTRL_GR_INFO_INDEX_GPU_CORE_COUNT},
        {"rt_core_count", NV2080_CTRL_GR_INFO_INDEX_RT_CORE_COUNT},
        {"tensor_core_count", NV2080_CTRL_GR_INFO_INDEX_TENSOR_CORE_COUNT}
    };
    printf("{\"schema\":\"nvhw.gr-caps.v1\",\"bdf\":\"%s\",\"gr\":{", bdf);
    for (size_t i = 0; i < sizeof(fields)/sizeof(*fields); ++i) {
        NV2080_CTRL_GR_INFO info = {.index = fields[i].index};
        NV2080_CTRL_GR_GET_INFO_PARAMS args = {.grInfoListSize = 1, .grInfoList = &info};
        Result r = control(fd, client, sub, NV2080_CTRL_CMD_GR_GET_INFO, &args, sizeof(args));
        printf("%s\"%s\":{\"index\":%u,", i ? "," : "", fields[i].name, fields[i].index);
        print_status(r);
        fputs(",\"value\":", stdout);
        if (ok(r) && info.index == fields[i].index && args.grInfoListSize == 1)
            printf("%u", info.data);
        else fputs("null", stdout);
        putchar('}');
    }
    NV0080_CTRL_BSP_GET_CAPS_PARAMS_V2 bsp = {0};
    NV0080_CTRL_MSENC_GET_CAPS_V2_PARAMS msenc = {0};
    fputs("},\"bsp\":{", stdout);
    Result dec = control(fd, client, device, NV0080_CTRL_CMD_BSP_GET_CAPS_V2, &bsp, sizeof(bsp));
    print_caps(dec, bsp.capsTbl, sizeof(bsp.capsTbl));
    fputs("},\"msenc\":{", stdout);
    Result enc = control(fd, client, device, NV0080_CTRL_CMD_MSENC_GET_CAPS_V2, &msenc, sizeof(msenc));
    print_caps(enc, msenc.capsTbl, sizeof(msenc.capsTbl));
    puts("},\"codec_execution\":\"not_measured\"}");
}

// The public constructed-object query is independent of the FIFO lookup.
// Preserve row order and every field. A failed query must never look empty.
static int falcons(int fd, NvHandle client, NvHandle sub, const char *bdf)
{
    NV2080_CTRL_GPU_GET_CONSTRUCTED_FALCON_INFO_PARAMS q = {0};
    Result r = control(fd, client, sub, NV2080_CTRL_CMD_GPU_GET_CONSTRUCTED_FALCON_INFO,
                       &q, sizeof(q));
    if (ok(r) && q.numConstructedFalcons > NV2080_CTRL_GPU_MAX_CONSTRUCTED_FALCONS) {
        fputs("Invalid constructed Falcon count\n", stderr);
        return 2;
    }
    printf("{\"schema\":\"nvhw.falcons.v1\",\"bdf\":\"%s\",\"constructed\":{", bdf);
    print_status(r);
    if (ok(r)) {
        printf(",\"count\":%u,\"rows\":[", q.numConstructedFalcons);
        for (NvU32 i = 0; i < q.numConstructedFalcons; ++i) {
            const NV2080_CTRL_GPU_CONSTRUCTED_FALCON_INFO *row = &q.constructedFalconsTable[i];
            printf("%s{\"eng_desc\":%u,\"ctx_attr\":%u,\"ctx_buffer_size\":%u,"
                   "\"addr_space_list\":%u,\"register_base\":%u}", i ? "," : "",
                   row->engDesc, row->ctxAttr, row->ctxBufferSize, row->addrSpaceList,
                   row->registerBase);
        }
        fputc(']', stdout);
    } else fputs(",\"count\":null,\"rows\":null", stdout);

    // On TU102 PMU can be present in the above list with no FIFO mapping.
    NV2080_CTRL_GPU_GET_ENGINE_FAULT_INFO_PARAMS f = {.engineType = NV2080_ENGINE_TYPE_PMU};
    Result pmu = control(fd, client, sub, NV2080_CTRL_CMD_GPU_GET_ENGINE_FAULT_INFO,
                         &f, sizeof(f));
    printf("},\"pmu_fault_source\":{\"nv2080_type\":%u,", NV2080_ENGINE_TYPE_PMU);
    print_status(pmu);
    fputs(",\"id\":", stdout);
    if (ok(pmu)) printf("%u", f.mmuFaultId);
    else fputs("null", stdout);
    static const struct { const char *name; NvU32 type; } engines[] = {
        {"nvdec0", NV2080_ENGINE_TYPE_NVDEC0}, {"pmu", NV2080_ENGINE_TYPE_PMU},
        {"nvenc0", NV2080_ENGINE_TYPE_NVENC0}, {"sec2", NV2080_ENGINE_TYPE_SEC2}
    };
    fputs("},\"architecture\":{", stdout);
    for (size_t i = 0; i < sizeof(engines)/sizeof(engines[0]); ++i) {
        NV2080_CTRL_FLCN_GET_ENGINE_ARCH_PARAMS a = {.engine = engines[i].type};
        Result arch = control(fd, client, sub, NV2080_CTRL_CMD_FLCN_GET_ENGINE_ARCH,
                              &a, sizeof(a));
        printf("%s\"%s\":{\"nv2080_type\":%u,", i ? "," : "", engines[i].name, engines[i].type);
        print_status(arch);
        fputs(",\"value\":", stdout);
        if (ok(arch)) printf("%u", a.engineArch);
        else fputs("null", stdout);
        putchar('}');
    }
    puts("}}");
    return ok(r) ? 0 : 2;
}

// Only these indices are queried. In particular, even a GET of LINK_ERRORS
// clears status, so neither LINK_ERRORS nor any *_CLEAR index belongs here.
static void link_info(int fd, NvHandle client, NvHandle sub)
{
    static const struct { const char *name; NvU32 index; } fields[] = {
        {"gpu_caps", NV2080_CTRL_BUS_INFO_INDEX_PCIE_GPU_LINK_CAPS},
        {"root_caps", NV2080_CTRL_BUS_INFO_INDEX_PCIE_ROOT_LINK_CAPS},
        {"board_caps", NV2080_CTRL_BUS_INFO_INDEX_PCIE_BOARD_LINK_CAPS},
        {"gpu_status", NV2080_CTRL_BUS_INFO_INDEX_PCIE_GPU_LINK_CTRL_STATUS},
        {"root_status", NV2080_CTRL_BUS_INFO_INDEX_PCIE_ROOT_LINK_CTRL_STATUS},
        {"board_status", NV2080_CTRL_BUS_INFO_INDEX_PCIE_BOARD_LINK_CTRL_STATUS},
        {"gen_info", NV2080_CTRL_BUS_INFO_INDEX_PCIE_GEN_INFO},
        {"board_gen_info", NV2080_CTRL_BUS_INFO_INDEX_PCIE_BOARD_GEN_INFO},
        {"aslm", NV2080_CTRL_BUS_INFO_INDEX_PCIE_ASLM_STATUS},
        {"width_switch_errors", NV2080_CTRL_BUS_INFO_INDEX_PCIE_LINK_WIDTH_SWITCH_ERROR_COUNT},
        {"speed_switch_errors", NV2080_CTRL_BUS_INFO_INDEX_PCIE_LINK_SPEED_SWITCH_ERROR_COUNT}
    };
    fputs(",\"pcie\":{", stdout);
    for (size_t i = 0; i < sizeof(fields)/sizeof(fields[0]); ++i) {
        NV2080_CTRL_BUS_GET_INFO_V2_PARAMS q = {.busInfoListSize = 1};
        q.busInfoList[0].index = fields[i].index;
        Result r = control(fd, client, sub, NV2080_CTRL_CMD_BUS_GET_INFO_V2, &q, sizeof(q));
        int valid = ok(r) && q.busInfoListSize == 1 && q.busInfoList[0].index == fields[i].index;
        printf("%s\"%s\":{\"index\":%u,", i ? "," : "", fields[i].name, fields[i].index);
        print_status(r);
        fputs(",\"data\":", stdout);
        if (valid) printf("%u", q.busInfoList[0].data);
        else fputs("null", stdout);
        fputc('}', stdout);
    }
    fputc('}', stdout);
}

static void engine(int fd, NvHandle client, NvHandle sub, NvU32 type,
                   const NV2080_CTRL_GPU_GET_ENGINES_V2_PARAMS *list, int list_valid, int extended)
{
    int found = 0;
    for (unsigned i = 0; list_valid && i < list->engineCount; i++)
        if (list->engineList[i] == type) found = 1;
    printf("{\"nv2080_type\":%u,\"listed\":%s,\"route\":", type,
           list_valid ? (found ? "true" : "false") : "null");
    if (found) {
        NV2080_CTRL_GPU_GET_ENGINE_RUNLIST_PRI_BASE_PARAMS q = {0};
        q.engineList[0] = type;
        q.runlistId[0] = NV2080_CTRL_GPU_GET_ENGINE_RUNLIST_INVALID;
        Result r = control(fd, client, sub, NV2080_CTRL_CMD_GPU_GET_ENGINE_RUNLIST_PRI_BASE,
                           &q, sizeof(q));
        fputc('{', stdout);
        print_status(r);
        fputs(",\"raw_runlist_id\":", stdout);
        if (ok(r)) printf("%u", q.runlistId[0]);
        else fputs("null", stdout);
        fputs(",\"runlist_id\":", stdout);
        if (ok(r) && q.runlistId[0] != NV2080_CTRL_GPU_GET_ENGINE_RUNLIST_INVALID &&
            q.runlistId[0] != NV2080_CTRL_GPU_GET_ENGINE_RUNLIST_ERROR)
            printf("%u", q.runlistId[0]);
        else fputs("null", stdout);
        fputc('}', stdout);
    } else fputs("null", stdout);

    // A null list asks for the published class count, independently of GET_ENGINES_V2.
    NV2080_CTRL_GPU_GET_ENGINE_CLASSLIST_PARAMS cls = {.engineType = type};
    Result r = control(fd, client, sub, NV2080_CTRL_CMD_GPU_GET_ENGINE_CLASSLIST, &cls, sizeof(cls));
    fputs(",\"classes\":{", stdout);
    print_status(r);
    fputs(",\"count\":", stdout);
    if (ok(r)) printf("%u", cls.numClasses);
    else fputs("null", stdout);
    fputc('}', stdout);
    if (extended) {
        // This is a lookup of the MMU source ID. No fault is injected.
        NV2080_CTRL_GPU_GET_ENGINE_FAULT_INFO_PARAMS f = {.engineType = type};
        Result query = control(fd, client, sub, NV2080_CTRL_CMD_GPU_GET_ENGINE_FAULT_INFO,
                               &f, sizeof(f));
        fputs(",\"fault_source\":{", stdout);
        print_status(query);
        fputs(",\"id\":", stdout);
        if (ok(query)) printf("%u", f.mmuFaultId);
        else fputs("null", stdout);
        fputc('}', stdout);
    }
    fputc('}', stdout);
}

// Device-wide list in driver order. A class can be listed alongside older
// classes. Do not deduplicate, translate, or infer engine presence from it.
static void print_ids(const NvU32 *ids, NvU32 count)
{
    fputc('[', stdout);
    for (NvU32 i = 0; i < count; ++i) printf("%s%u", i ? "," : "", ids[i]);
    fputc(']', stdout);
}

static int device_classes(int fd, NvHandle client, NvHandle device, const char *bdf,
                          NV0080_CTRL_GPU_GET_CLASSLIST_V2_PARAMS *list)
{
    Result r = control(fd, client, device, NV0080_CTRL_CMD_GPU_GET_CLASSLIST_V2,
                       list, sizeof(*list));
    int complete = ok(r) && list->numClasses <= NV0080_CTRL_GPU_CLASSLIST_MAX_SIZE;
    printf("{\"schema\":\"nvhw.device-classes.v1\",\"bdf\":\"%s\","
           "\"command\":%u,", bdf, (unsigned)NV0080_CTRL_CMD_GPU_GET_CLASSLIST_V2);
    print_status(r);
    fputs(",\"count\":", stdout);
    if (ok(r)) printf("%u", list->numClasses);
    else fputs("null", stdout);
    fputs(",\"classes\":", stdout);
    if (complete) print_ids(list->classList, list->numClasses);
    else fputs("null", stdout);
    fputc('}', stdout);
    return complete ? 0 : 2;
}

static int class_list(int fd, NvHandle client, NvHandle device, const char *bdf)
{
    NV0080_CTRL_GPU_GET_CLASSLIST_V2_PARAMS list = {0};
    int status = device_classes(fd, client, device, bdf, &list);
    fputc('\n', stdout);
    return status;
}

static int contains_id(const NvU32 *values, unsigned count, NvU32 id)
{
    for (unsigned i = 0; i < count; ++i)
        if (values[i] == id) return 1;
    return 0;
}

// NVKMS reads the two-call list. Keep both replies and compare with the
// single-call form used by --classes on the same device handle.
static int display_classes(int fd, NvHandle client, NvHandle device, const char *bdf)
{
    NV0080_CTRL_GPU_GET_CLASSLIST_PARAMS old = {0};
    NV0080_CTRL_GPU_GET_CLASSLIST_V2_PARAMS current = {0};
    NvU32 buffer[NV0080_CTRL_GPU_CLASSLIST_MAX_SIZE] = {0};
    const NvU32 cmd = NV0080_CTRL_CMD_GPU_GET_CLASSLIST;
    Result query = control(fd, client, device, cmd, &old, sizeof(old));
    NvU32 count = old.numClasses;
    int attempted = ok(query) && count && count <= NV0080_CTRL_GPU_CLASSLIST_MAX_SIZE;
    Result fill = {0};
    printf("{\"schema\":\"nvhw.display-classes.v1\",\"bdf\":\"%s\","
           "\"command\":%u,\"query\":{", bdf, cmd);
    print_status(query);
    if (ok(query)) printf(",\"count\":%u", count);
    fputs("},\"fill\":", stdout);
    if (attempted) {
        old.classList = buffer;
        fill = control(fd, client, device, cmd, &old, sizeof(old));
        fputc('{', stdout);
        print_status(fill);
        if (ok(fill)) printf(",\"count\":%u", old.numClasses);
        fputc('}', stdout);
    } else fputs("null", stdout);
    int full = attempted && ok(fill) && count == old.numClasses;
    fputs(",\"classes\":", stdout);
    if (full) print_ids(buffer, count);
    else fputs("null", stdout);
    fputs(",\"v2\":", stdout);
    int rc = device_classes(fd, client, device, bdf, &current);
    int same = full && rc == 0 && count == current.numClasses &&
               !memcmp(buffer, current.classList, count * sizeof(*buffer));
    fputs(",\"order_equal\":", stdout);
    fputs(!full || rc ? "null" : (same ? "true" : "false"), stdout);
    fputs(",\"nv04_display_common\":", stdout);
    fputs(!same ? "null" : (contains_id(buffer, count, NV04_DISPLAY_COMMON) ?
                             "true" : "false"), stdout);
    puts("}");
    return same ? 0 : 2;
}

int main(int argc, char **argv)
{
    unsigned domain, bus, slot, fn;
    char canonical[32], path[128], line[512], uuid[50] = "";
    int minor = -1;
    int extended = argc == 3 && !strcmp(argv[2], "--extended");
    int link_only = argc == 3 && !strcmp(argv[2], "--link-only");
    int objects = argc == 3 && !strcmp(argv[2], "--falcons");
    int capabilities = argc == 3 && !strcmp(argv[2], "--gr-caps");
    int display = argc == 3 && !strcmp(argv[2], "--display-classes");
    int classes = argc == 3 && !strcmp(argv[2], "--classes");
    if ((argc != 2 && !extended && !link_only && !objects && !capabilities && !classes && !display) || strlen(argv[1]) != 12 ||
        sscanf(argv[1], "%4x:%2x:%2x.%1x", &domain, &bus, &slot, &fn) != 4 ||
        slot > 31 || fn > 7) return 2;
    snprintf(canonical, sizeof(canonical), "%04x:%02x:%02x.%x", domain, bus, slot, fn);
    if (strcmp(canonical, argv[1])) return 2;

    snprintf(path, sizeof(path), "/proc/driver/nvidia/gpus/%s/information", canonical);
    FILE *info = fopen(path, "r");
    if (!info) { perror("NVIDIA PCI information"); return 2; }
    while (fgets(line, sizeof(line), info)) {
        if (!strncmp(line, "GPU UUID:", 9)) sscanf(line + 9, "%49s", uuid);
        if (!strncmp(line, "Device Minor:", 13)) sscanf(line + 13, "%d", &minor);
    }
    fclose(info);
    if (minor < 0 || strlen(uuid) != 40 || strncmp(uuid, "GPU-", 4)) {
        fputs("Missing NVIDIA PCI identity\n", stderr); return 2;
    }
    snprintf(path, sizeof(path), "/dev/nvidia%d", minor);
    int fd = open("/dev/nvidiactl", O_RDWR | O_CLOEXEC);
    int gpu = open(path, O_RDWR | O_CLOEXEC);
    if (fd < 0 || gpu < 0) { perror("NVIDIA device"); return 2; }
    if (ioctl(gpu, _IOWR(NV_IOCTL_MAGIC, NV_ESC_REGISTER_FD, int), &fd) < 0) {
        perror("register device fd"); return 2;
    }

    NVOS21_PARAMETERS root = {0};
    if (ioctl(fd, _IOWR(NV_IOCTL_MAGIC, NV_ESC_RM_ALLOC, NVOS21_PARAMETERS), &root) < 0) {
        perror("RM client"); return 2;
    }
    if (root.status || !root.hObjectNew) {
        fprintf(stderr, "RM client status=0x%x\n", root.status); return 2;
    }
    NvHandle client = root.hObjectNew;
    NV0000_CTRL_GPU_GET_UUID_INFO_PARAMS id = {0};
    memcpy(id.gpuUuid, uuid, strlen(uuid) + 1);
    Result mapped = control(fd, client, client, NV0000_CTRL_CMD_GPU_GET_UUID_INFO, &id, sizeof(id));
    if (!ok(mapped)) {
        fprintf(stderr, "RM UUID lookup errno=%d status=0x%x\n", mapped.os_error, mapped.rm_status);
        return 2;
    }
    NV0080_ALLOC_PARAMETERS dev = {.deviceId = id.deviceInstance};
    NvHandle device = alloc_child(fd, client, client, NV01_DEVICE_0, &dev, sizeof(dev));
    if (!device) return 2;
    if (classes || display) {
        int status = display ? display_classes(fd, client, device, canonical) :
                               class_list(fd, client, device, canonical);
        close(gpu);
        close(fd);
        return status;
    }
    NV2080_ALLOC_PARAMETERS subparams = {.subDeviceId = id.subdeviceInstance};
    NvHandle sub = alloc_child(fd, client, device, NV20_SUBDEVICE_0, &subparams, sizeof(subparams));
    if (!sub) return 2;

    if (capabilities) {
        gr_caps(fd, client, device, sub, canonical);
        close(gpu);
        close(fd);
        return 0;
    }
    if (objects) {
        int status = falcons(fd, client, sub, canonical);
        close(gpu);
        close(fd);
        return status;
    }
    if (link_only) {
        printf("{\"schema\":\"nvhw.pcie.v1\",\"bdf\":\"%s\"", canonical);
        link_info(fd, client, sub);
        puts("}");
        close(gpu);
        close(fd);
        return 0;
    }

    NV2080_CTRL_GPU_GET_ENGINES_V2_PARAMS list = {0};
    Result r = control(fd, client, sub, NV2080_CTRL_CMD_GPU_GET_ENGINES_V2, &list, sizeof(list));
    if (ok(r) && list.engineCount > NV2080_GPU_MAX_ENGINES_LIST_SIZE) {
        fputs("Invalid engine count\n", stderr); return 2;
    }
    printf("{\"schema\":\"nvhw.codec-routes.v1\",\"bdf\":\"%s\",\"engine_list\":{", canonical);
    print_status(r);
    fputs(",\"nv2080_types\":", stdout);
    if (ok(r)) {
        fputc('[', stdout);
        for (unsigned i = 0; i < list.engineCount; i++)
            printf("%s%u", i ? "," : "", list.engineList[i]);
        fputc(']', stdout);
    } else fputs("null", stdout);
    fputs("},\"engines\":{", stdout);
    const struct { const char *name; NvU32 type; } targets[] = {
        {"gr0", NV2080_ENGINE_TYPE_GRAPHICS}, {"ce2", NV2080_ENGINE_TYPE_COPY2},
        {"nvdec0", NV2080_ENGINE_TYPE_NVDEC0}, {"nvenc0", NV2080_ENGINE_TYPE_NVENC0}
    };
    for (size_t i = 0; i < sizeof(targets)/sizeof(targets[0]); i++) {
        printf("%s\"%s\":", i ? "," : "", targets[i].name);
        engine(fd, client, sub, targets[i].type, &list, ok(r), extended);
    }
    if (extended) {
        // SEC2 may have a FIFO/MMU mapping without being listed for clients.
        fputs(",\"sec2\":", stdout);
        engine(fd, client, sub, NV2080_ENGINE_TYPE_SEC2, &list, ok(r), 1);
        for (unsigned i = 1; i < NV2080_ENGINE_TYPE_NVDEC_SIZE; ++i) {
            printf(",\"nvdec%u\":", i);
            engine(fd, client, sub, NV2080_ENGINE_TYPE_NVDEC(i), &list, ok(r), 1);
        }
        // R580 NVENC3 is not contiguous with NVENC0..2.
        for (unsigned i = 1; i < NV2080_ENGINE_TYPE_NVENC_SIZE; ++i) {
            printf(",\"nvenc%u\":", i);
            engine(fd, client, sub, NV2080_ENGINE_TYPE_NVENC(i), &list, ok(r), 1);
        }
    }
    fputc('}', stdout);
    if (extended) link_info(fd, client, sub);
    puts("}");
    close(gpu);
    close(fd);
    return ok(r) ? 0 : 2;
}
