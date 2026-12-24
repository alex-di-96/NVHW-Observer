// Compile with the codec_routes.c include paths and -I. from the project root.
#define _GNU_SOURCE
#include <assert.h>
#include <stdarg.h>
#define main helper_main
#define ioctl mock_ioctl
#include "tools/codec_routes.c"
#undef ioctl
#undef main

static int scenario;
static unsigned calls;

int mock_ioctl(int fd, unsigned long operation, ...)
{
    assert(fd == 32 && operation == _IOWR(NV_IOCTL_MAGIC, NV_ESC_RM_CONTROL, NVOS54_PARAMETERS));
    va_list args;
    va_start(args, operation);
    NVOS54_PARAMETERS *req = va_arg(args, NVOS54_PARAMETERS *);
    va_end(args);
    assert(req->hClient == 81 && req->hObject == 43);
    const NvU32 ids[] = {0x80, scenario == 1 ? 0xc56f : NV04_DISPLAY_COMMON};
    ++calls;
    if (req->cmd == NV0080_CTRL_CMD_GPU_GET_CLASSLIST_V2) {
        NV0080_CTRL_GPU_GET_CLASSLIST_V2_PARAMS *d = req->params;
        assert(req->paramsSize == sizeof(*d));
        if (scenario == 7) req->status = 87;
        d->numClasses = 2;
        memcpy(d->classList, ids, sizeof(ids));
        if (scenario == 2) d->classList[1] = 0xc56f;
    } else {
        assert(req->cmd == NV0080_CTRL_CMD_GPU_GET_CLASSLIST);
        NV0080_CTRL_GPU_GET_CLASSLIST_PARAMS *d = req->params;
        assert(req->paramsSize == sizeof(*d));
        if (!d->classList) {
            assert(calls == 1 && d->numClasses == 0);
            d->numClasses = scenario == 5 ? 201 : scenario == 6 ? 0 : 2;
            if (scenario == 3) req->status = 87;
        } else {
            assert(calls == 2 && d->numClasses == 2);
            if (scenario == 4) { errno = EIO; return -1; }
            memcpy(d->classList, ids, sizeof(ids));
            if (scenario == 8) d->numClasses = 1;
        }
    }
    return 0;
}

int main(void)
{
    for (scenario = 0; scenario < 9; scenario++) {
        calls = 0;
        int rc = display_classes(32, 81, 43, "0000:01:00.0");
        assert(rc == (scenario < 2 ? 0 : 2));
        assert(calls == (scenario == 3 || scenario == 5 || scenario == 6 ? 2 : 3));
    }
    return 0;
}
