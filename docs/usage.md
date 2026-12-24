# Command reference

## Run from this directory

```sh
PYTHONPATH=src python3 -m nvhw_observer profiles
PYTHONPATH=src python3 -m nvhw_observer inventory --output inventory.json
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

`inventory` reads PCI sysfs identity attributes and the driver symlink. It does
not open `config`, `resource*` or `rom`, call a GPU API, change a driver, or access
the network. Outputs omit hostname, IP, serial number and absolute driver path.
Review any report before sharing it; PCI IDs and BDF locations remain in it.

To inspect an existing v6 log, supply the independently recorded build hashes:

```sh
PYTHONPATH=src python3 -m nvhw_observer analyze-v6 vbios-observer-v6.log \
  --efi-sha256 "$EXPECTED_EFI_SHA256" \
  --source-sha256 "$EXPECTED_SOURCE_SHA256" \
  --output observation.json
```

An existing output file is never overwritten. Exit 0 means a complete usable
capture for `analyze-v6`, or an inventory with no reported read errors. Exit 2
means invalid/incomplete evidence, a negative control, or an input/output error;
inspect the JSON for the distinction. A successful parse does not demonstrate
functional acceleration. The four inventory/log results remain `not_measured`.
The v6 decoder is tied to that protocol and TU102 experiment; it must not be used
to interpret arbitrary registers from another GPU.

For a new M1 capture, use the manifest from that exact build:

```sh
PYTHONPATH=src python3 -m nvhw_observer analyze-m1 nvhw-m1-0001.log \
  --manifest build/manifest.json --output observation.json
```

M2 completed its first reference-board run on 2026-11-16. It retains M1's
90 observations and appends `0x21d68`, read by the TU102-selected MSENC helper
in the pinned R580 GSP. This is a status observation, not a codec enable write.
Build it explicitly with `--profile m2`; the default remains M1. Its logs use
`nvhw-m2-NNNN.log` and the same `analyze-m1` protocol decoder with the **M2**
manifest. NVDEC, RT, compute and TOP observations remain in the profile.
All 91 words were valid, PCI restore and compute handoff succeeded, and all
90 shared words matched M1. The new `0x21d68` value was `3`. NVDEC decoder-create
and NVENC session-open remained unsupported. CUDA/CUPTI and Vulkan RT correctness
passed; RM/OptiX still reported zero hardware RT count/version. This qualifies
the observation on one board, not an encoder or dedicated RT unlock.

The existing `hwt.observation.v1` JSON envelope and archived `HWT_*` wire markers
retain their names for compatibility. The project, module and command are now
NVHW-observer, `nvhw_observer` and `nvhw-observer` respectively.

## Codec routing in a pre-OS capture

For a pre-OS comparison, decode the routing fields in an existing GP106 or
TU102 capture using the run ID recorded for that boot.

```sh
nvhw-observer analyze-codec-top GOP.LOG --profile tu102 --run-id "$RUN_ID" --routing
```

`fault_id` identifies the source of a memory fault in TOP. `intr_bit` and
`reset_bit` are bit indices. Each field appears only when its validity bit
is set. Zero is a valid value. Check every record on the same board when
attributing an ID to an engine. The table describes routing at capture time.
Use the H.264 test below to measure whether the engine produces output.
[Nouveau TOP parser](https://github.com/torvalds/linux/blob/v6.12/drivers/gpu/drm/nouveau/nvkm/subdev/top/gk104.c).

This is an offline reader for existing captures. No EFI step is required for the Linux comparison.

## Read GSP import records offline

```sh
nvhw-observer analyze-gsp-import kernel.log --output imports.json
```

This command accepts the HWTGSP1 diagnostic format for the R580.178.04
control layouts. Supply a kernel log from one driver load. An ordinary
driver log without these records has no import evidence. This parser
does not load a module or send any GPU request.

In `nvhw.gsp-import.v1`, inspect each record separately. Match GPU,
boot, driver and firmware to your acquisition notes. The logger's GPU
index alone does not identify a PCI device. `wire` denotes an RPC
attempt and `cache` a local result. Check both transfer and handler
status. Only a complete one-page wire response starting at index 0 can
classify an instance-zero video row as `absent`, `flag_clear` or
`flag_set`. Cache hits, failures and individual pages of a larger table
leave video presence `unknown`. A missing FIFO record gives no result.

The optional `rm_runlists` field uses R580 internal RM engine types
1, 11, 29 and 37 for GR0, CE2, NVDEC0 and NVENC0. These are distinct
from public NV2080 engine IDs. Compare them with the same four fields
in [nvdriver's startup report](https://github.com/nvdriver/nvdriver/blob/330b01cf9bd50972a854e40d6b135a59b52a6c16/src/nvidia/kernel/ga10x.rs#L1898-L1973).
A single matching row preserves its 32-bit runlist, including valid zero.
A missing row is `absent`, more than one match is `ambiguous`, and
0xffffffff is `invalid`. Incomplete and cached responses remain `unknown`.
Use the descriptor-based video field separately to check the owner.

The host-driven word is field 12 of each 100-byte FIFO entry. The
descriptor identifies the owner independently of the queue number.
Compare the separate constructed Falcon list and the result of
`test-h264` on the same device. Successful import alone cannot establish
codec execution. The raw log can contain local identifiers and should
stay private.

Each `gr_fields` item keeps the engine number, array slot, reported
index and value together. For R580 the reported indices 7, 9, 29, 34
and 35 represent shader pipes, shader pipe subunits, GPU cores, RT cores
and Tensor cores. Compare by index for the same engine. Missing or
duplicated indices cannot establish a unique count. The older
`rt_counts` field remains available.

## Four-frame H.264 control

The [December 17 comparison kit](https://github.com/alex-di-96/NVHW-Observer/releases/tag/findings-2026-12-17) includes the exact four-frame input used in the [TU102 report](research/2026-12-17-cmp50hx-fifo.md). Its compare.py produces a compact shareable record. Inspect full CLI output for boot IDs and local paths before posting.

Use the same 640×480 elementary H.264 sample on each GPU. It should contain
at least four distinct 8-bit 4:2:0 frames and fit within 4 MiB. An example
fixture can be generated locally with FFmpeg and libx264.

```sh
ffmpeg -n -v error -f lavfi -i testsrc2=size=640x480:rate=4 -frames:v 4 \
  -pix_fmt yuv420p -c:v libx264 -f h264 control.h264
nvhw-observer test-h264 --bdf 0000:01:00.0 --sample control.h264 --output video.json
```

The command uses FFprobe and FFmpeg, records the input and CPU reference
digests, and maps the exact PCI address to one NVIDIA GPU using nvidia-smi.
It records the PCI identity and loaded kernel module flavor. A failure to
obtain a GPU handle ends the test with both codecs marked `not_measured`.
With a verified target it restricts CUDA visibility to its UUID, decodes
with `h264_cuvid`, then independently encodes with `h264_nvenc`. It decodes
the resulting bitstream with the CPU decoder and compares all four frames.
Maximum per-sample errors are 1 for CUVID and 4 for the encoder round trip,
with per-frame mean absolute error at most 1 in both cases. Each returned frame
must also be closer in mean absolute error to its own reference than to any
other reference. For an ambiguous match the report gives the zero-based frame
indices. Use a clip with clear motion or distinct patterns for this control.

The report includes the Linux boot ID, module version, SHA-256 of each CPU
reference frame and each complete readback frame, and the digest of any
nonempty encoder output. Independent decoders can differ within the pixel
tolerances above. A partial bitstream can have a digest even when encoding fails.

### Driver engine discovery on the same GPU

Build the optional Linux helper against an NVIDIA R580 open kernel module
source tree. Run from the Observer source directory.

```sh
cc -std=c11 -O2 -I"$NVIDIA_SRC/src/common/sdk/nvidia/inc" \
   -I"$NVIDIA_SRC/src/nvidia/arch/nvalloc/unix/include" \
   tools/codec_routes.c -o codec-routes
./codec-routes 0000:01:00.0 --gr-caps > host-gr-caps.json
./codec-routes 0000:01:00.0 --classes > device-classes.json
nvhw-observer test-h264 --bdf 0000:01:00.0 --sample control.h264 \
   --rm-helper ./codec-routes --output video-with-routes.json
```

The optional `--classes` mode reads the ordered device-wide class list
using R580 `NV0080_CTRL_CMD_GPU_GET_CLASSLIST_V2`. IDs are decimal.
Failures and counts beyond the fixed array capacity yield `classes: null`
and exit 2. An empty successful list yields `[]`. Keep both older and
newer IDs when comparing boards. For example, one TU102 CMP exposed
both C361 and C461 and both C36F and C46F. The presence of a class alone
does not establish engine availability or successful frame processing.
Use the regular per-engine counts and the H.264 test alongside this list.

The optional `--gr-caps` mode reads five GR indices separately and
queries BSP and MSENC capabilities on the selected GPU. Check each
`os_error` and `rm_status`. Failed requests yield null data. A successful
zero is a measured value. These are late host queries. The driver may
serve them from cached state. Record the boot, device and driver load
when comparing with an import log. A count alone cannot identify the
execution backend used for ray tracing or video.

The helper resolves the PCI device's UUID to the NVIDIA RM device and
subdevice, then queries GR0, CE2, NVDEC0 and NVENC0. Each row records membership
in the driver's engine list, a separate class count, and the runlist query for
each listed engine. Zero is a valid queue number. A null route means no query
was issued. A null ID inside a route means the operation returned an error or
an invalid ID. The OS and RM status fields distinguish these outcomes from a
successful zero. Driver permissions can affect this query. On a 70HX under
R580.178.04, an ordinary account could obtain membership and class counts,
and administrative access also returned the GR0 and CE2 queue numbers.
To capture just this stage, run `./codec-routes 0000:01:00.0`. The four-frame
test attempts both codecs independently of the list and of helper failure.
The queue IDs apply to the observed device and driver.
[NVIDIA public control definitions](https://github.com/NVIDIA/open-gpu-kernel-modules/blob/580.178.04/src/common/sdk/nvidia/inc/ctrl/ctrl2080/ctrl2080gpu.h)
· [GA104 field report](https://github.com/nvdriver/nvdriver/issues/737).

### Additional video engines and PCIe observations

Rebuild the helper above before using the extended mode. Use it once per
configuration. On R580 a missing MMU mapping can produce one kernel log
message containing `GPU_GET_ENGINE_INFO failed` for each absent engine.
The helper looks up fault source IDs without injecting faults.

```sh
nvhw-observer test-h264 --bdf 0000:01:00.0 --sample control.h264 \
   --rm-helper ./codec-routes --rm-extended --output video-extended.json
./codec-routes 0000:01:00.0 --extended
./codec-routes 0000:01:00.0 --link-only
```

The first two commands are alternatives for extended discovery. The first
also runs the frame tests. Both cover the R580 identifiers NVDEC0–7 and
NVENC0–3 (including NVENC3 at 63), GR0, CE2 and SEC2. The SEC2 control checks
whether the driver can resolve a source ID for an engine missing from the
client list. These are driver identifiers.
The number of physical blocks is unknown. Inspect `fault_source` alongside
`listed`, `classes` and `route`. For example, RM status 0x57 with a null ID
means the lookup found no object. A successful ID of 0 is valid. If
`os_error` is nonzero, the RM status is unavailable.

For repeated PCIe sampling use only the last command. It skips engine
discovery and returns the same eleven `pcie` fields with individual query
statuses. It skips clear-on-read link errors and does not change link speed
or width. In R580 `gen_info.data`, bits 15–12, 19–16 and 23–20 give GEN,
CURR_LEVEL and GPU_GEN, each starting at zero for Gen1. Compare them with
the actual link speed and width in sysfs during traffic. The board and GPU
fields can share a source on a single-GPU board. See the
[R580 bus definitions](https://github.com/NVIDIA/open-gpu-kernel-modules/blob/580.178.04/src/common/sdk/nvidia/inc/ctrl/ctrl2080/ctrl2080bus.h).

### Sampling Falcon objects during the H.264 test

Rebuild the R580 helper for this option. It includes the extended discovery
above and runs three additional sets of queries, before CUVID, after CUVID
and after NVENC. Each sample is taken outside the FFmpeg process.

```sh
nvhw-observer test-h264 --bdf 0000:01:00.0 --sample control.h264 \
   --rm-helper ./codec-routes --rm-falcons --output video-falcons.json
./codec-routes 0000:01:00.0 --falcons
```

The standalone command returns a single snapshot. In the full test, compare
`falcons_before`, `falcons_after_decode` and `falcons_after_encode` in
`stages`. The monotonic timestamps bracket each command on the Linux host.
Each observation records three independent sources of information.

- `constructed` preserves every field and the order of the rows returned by
  the driver's constructed Falcon query. The row descriptors are opaque.
- `architecture` requests the architecture for NVDEC0, PMU, NVENC0 and SEC2
  individually using the [R580 Falcon controls](https://github.com/NVIDIA/open-gpu-kernel-modules/blob/580.178.04/src/common/sdk/nvidia/inc/ctrl/ctrl2080/ctrl2080flcn.h).
- `pmu_fault_source` requests the PMU fault source ID. A missing mapping may
  add a kernel log message on each sample, even when PMU has a valid
  architecture and appears in the constructed list.

For a completed sequence, `falcon_rows_equal` compares the three ordered
tables, including all five fields per row. A changed table yields `false`.
A missing, invalid or failed table yields `null` and exit 2. Individual
architecture and MMU query failures retain their status and a null value.
The frame tests run independently of those observations. Matching snapshots
leave transient changes inside an API call and earlier boot events unknown.

The same report includes `falcon_comparison`. To recompute it from a saved
report without a GPU, run

```sh
nvhw-observer analyze-falcons video-falcons.json --output comparison.json
```

The offline command accepts up to 2 MiB of JSON. It checks the verified target
flag, PCI address and order of the five timed stages, and ignores stored
comparisons. All available observations must use the same helper format.
Older reports without architecture queries give `architecture_collected: false`.
The output includes a digest of the original bytes and the checkpoint order.

- `constructed.ordered_equal` includes row order. `contents_equal` ignores
  order and counts duplicates. `changed_descriptors` identifies differences
  in row content or multiplicity. Incomplete tables give null for all three.
- Each architecture and PMU fault query has separate `[os_error, rm_status]`
  and value series. Three matching errors can yield `status_equal: true` with
  `values_equal: null`. A successful zero is a measured value.
- Exit 0 means a comparison was produced. Exit 2 indicates invalid input or
  an I/O error. Use the original frame results to evaluate codec execution.

### Direct CUVID decoder creation

If FFmpeg stops at its codec-support check, the standalone Linux LP64 helper
can call `cuvidCreateDecoder` directly. Build it with the SDK 13.0
`nv-codec-headers` include directory containing `dynlink_cuda.h` and
`dynlink_cuviddec.h`. The PCI argument is checked against CUDA before creating
the context. The JSON lines record the creation status, handle and cleanup.
An exit code of zero means the probe completed and cleanup succeeded. Use the
`create_result` status and handle to assess creation, and the four-frame test
above to assess decoding.

```sh
cc -std=c11 -O2 -I/path/to/include/ffnvcodec tools/h264_create.c -ldl -o h264-create
./h264-create --describe
./h264-create --run 0000:01:00.0
```

To compare more creation modes, build `tools/cuvid_create_matrix.c` with
the same headers and `-ldl`. Run `./cuvid-create-matrix --describe` to list
the 31 indexed cases. Run one case per process with
`./cuvid-create-matrix --run 0000:01:00.0 INDEX`. Inspect the
`create_result` event for driver status and handle. Creating a decoder
does not submit a frame. The JPEG case may use CUDA kernels.

On Linux with glibc the matrix loads `libcuda.so.1` and `libnvcuvid.so.1` via
the dynamic linker. Capture stderr alongside the JSON lines on stdout. It
records the resolved library paths and the build numbers in their filenames.
These names provide provenance only. A plain ABI filename yields `unknown`.
For repeatable comparisons, append `--require-version 580.178.04` to the
`--run` command to require that exact suffix on both files. Unknown builds
fail this explicit check. Exit 2 covers invalid arguments and loading errors.
Exit 3 covers missing symbols, different known builds, or a failed version
requirement. Neither exit establishes a decoder failure. Review local paths
before sharing stderr. The `--describe` command loads neither driver library.

### Verify FFV1 on Vulkan compute

This Linux test requires exactly one NVIDIA GPU bound to the NVIDIA driver.
Supply an FFmpeg build with the FFV1 Vulkan encoder and decoder, plus an
FFmpeg build with CPU FFV1 support. The two paths can refer to one binary.
FFmpeg 9.1 was tested with the CPU reference provided by 6.1.1.

```sh
nvhw-observer test-vulkan-ffv1 --bdf 0000:01:00.0 \
  --ffmpeg /path/to/ffmpeg --reference-ffmpeg /usr/bin/ffmpeg \
  --output ffv1-compute.json
```

Use `--icd` for a different NVIDIA Vulkan ICD manifest location. The
default is `/usr/share/vulkan/icd.d/nvidia_icd.json`. The probe generates
four distinct 640×512 YUV420P frames in a temporary directory. The aligned
height avoids an FFV1 version 3 subsampling restriction in the Vulkan encoder.
One test decodes a CPU-produced stream on the GPU. The other independently
encodes the input on the GPU for CPU decoding. Both require exact frame
bytes, device identification and shader evidence. For full-length output,
`matching_planes` reports one boolean per frame for each of Y, U and V.
`distinct_frames` counts unique output frames. An unfamiliar FFmpeg
log format may yield an unverified result. Exit 0 requires both directions.
This test measures compute shaders. It does not establish Vulkan Video,
NVDEC, NVENC, H.264 or real-time throughput.

### Vulkan video profiles

The Vulkan helper queries one NVIDIA PCI device for queue families and H.264
Baseline, Main and High profiles (8-bit 4:2:0, progressive decode). It reports
the driver's result for each profile and the coded extent limits on success.
Without `VK_KHR_video_queue`, the helper can still report ordinary queue
flags. It prints `video_ops=unqueried` for the omitted Vulkan Video property.
Build it with Vulkan headers that include the ratified video encode extensions
and the Vulkan loader. The optional Vulkan 1.3 queue check creates a logical
device for one advertised queue family and immediately destroys it. Read the
reported Vulkan status for the operation. Actual frame processing requires a
separate workload.

```sh
cc -std=c11 -O2 tools/vk_h264_profiles.c -lvulkan -o vk-h264-profiles
./vk-h264-profiles 0000:01:00.0
./vk-h264-profiles 0000:01:00.0 --check-queue decode
```

## Display ownership and device classes

On Linux, build the [R580 helper](#driver-engine-discovery-on-the-same-gpu) from this revision. Use a fresh output directory, the full PCI address of your NVIDIA card and a four-frame sample such as the [December 19 control](https://github.com/alex-di-96/NVHW-Observer/releases/tag/findings-2026-12-19). Run each command on the same boot and keep its exit code. An unavailable check need not prevent the other measurements.

```sh
nvhw-observer inspect-display --output kms.json
./codec-routes 0000:01:00.0 --display-classes > pair.json
nvhw-observer test-h264 --bdf 0000:01:00.0 --sample control.h264 \
    --rm-helper ./codec-routes --rm-extended --output video.json
```

- `inspect-display` opens Linux primary DRM nodes read-only and uses `libdrm.so.2` getters. Match the owner to your PCI address. It collects resource IDs, counts, size limits and configured CRTC sizes. It never sets a mode or copies framebuffer pixels. Display encoders here are KMS objects. Use the H.264 test for NVENC.
- A successful zero count is a measurement. If a node is inaccessible, changes identity, or returns inconsistent resources, expect exit 2 and inspect the error. Affected nodes have `kms: null`. The two resource reads cannot detect every mode change during sampling.
- `--display-classes` runs the count and fill requests and the V2 request on the same device handle. The helper reports `nv04_display_common` for ID 115 (0x73) only when both lists are complete and match in order. An empty initial count, an incomplete reply or a mismatch yields null and exit 2. If device setup fails, there may be no JSON.
- Include `--rm-extended` for MMU IDs. A plain `--rm-helper` run omits that field. Extended queries may produce driver messages for missing engines. The H.264 command can return 2 with a complete report if a codec is unsupported.
- In the H.264 report, compare `fault_source` separately from `route` for each engine. Keep both OS and RM statuses. Share only the board, driver, module flavor, display ownership and a summary of the results in [issue #1](https://github.com/alex-di-96/NVHW-Observer/issues/1). Keep boot IDs and raw logs private.

To exercise the class comparison without a GPU, compile [the mock](../tests/display_classes_mock.c) in place of `tools/codec_routes.c` with the same include paths plus `-I.` from the repository root. It runs nine cases. Only the first two produce a boolean for `nv04_display_common`, first true and then false.

## OpenGL functional check

Each EGL frame reports the total pixel mismatches and the first 16 mismatched
`[x, y]` coordinates in row order. OpenGL places the origin at the lower left.

```sh
PYTHONPATH=src python3 -m nvhw_observer test-opengl \
  --bdf 0000:01:00.0 --timeout 30 --output opengl.json
```

For EGL, add `--save-frames DIR` to keep the raw readbacks and CPU references
for seeds 11 and 83. Choose a new directory with an existing parent and keep
the JSON output outside it. Each completed frame has two 16,384-byte files,
`seed-N-actual.rgba` and `seed-N-expected.rgba`. Each row contains 64 RGBA8
pixels with the bottom row first. The byte offset of pixel (x, y) is
`256*y + 4*x`. The report records file names, hashes and mismatch coordinates.
A pixel mismatch still produces files and exit 2. Check the final status and
both hashes before using partial captures from interrupted runs.

Replace the BDF with the intended NVIDIA GPU. This command executes GPU work;
`inventory` still does not. It needs the installed NVIDIA EGL/OpenGL libraries
and access to their device nodes, with no additional Python dependencies.
It creates an OpenGL 3.3 core context on an EGLDevice pbuffer without connecting
to X/Wayland, draws two 64×64 images with different uniform values, reads RGBA8
pixels and checks every byte against a CPU reference. It does not require a
monitor, change X configuration, or supply a remote desktop.

DRM/sysfs maps the selected device to the requested PCI address. Duplicate EGL
devices from different drivers are distinguished using `EGL_DRIVER_NAME_EXT`;
ambiguous targets and software renderers are rejected. No default GPU index is
assumed. A missing required extension or identity mapping is reported explicitly.

`nvhw.functional.v1` adds `opengl` beside compute, NVDEC, NVENC and hardware RT.
Only OpenGL is measured by this command. The report records target verification,
context creation, shader linking, work submission, readback and pixel validation
separately. A worker process bounds execution (1–120 seconds), preserving the last
checkpoint on timeout/crash. Exit 0 requires a completed successful render; exit
2 includes unsupported, error and timeout results. Existing output is refused
before GPU work. The original four-field `hwt.observation.v1` stays unchanged.

Physical validation on 2026-11-16: CMP 50HX, R580.178.04 B2, NVIDIA EGL 1.5,
OpenGL 3.3 core; **8,192 pixels checked, zero mismatches**. The requested context
version is a test minimum, not a measurement of the GPU's maximum GL version.
This is a small correctness test, not comprehensive OpenGL conformance or a
throughput benchmark. GTX 1060, RTX 3070 and CMP 70HX remain untested.

To test the existing NVIDIA PRIME/GLX path and GL/CUDA interoperability:

```sh
PYTHONPATH=src python3 -m nvhw_observer test-opengl \
  --bdf 0000:01:00.0 --backend glx --display :0 --provider NVIDIA-G0 \
  --interop --output glx.json
```

Run as a user with access to that X session; its normal `XAUTHORITY` is inherited.
Adjust the display and provider for the machine. The subprocess selects the
NVIDIA GLX vendor without changing the parent environment. `cuGLGetDevices`
maps the **current GL context** to CUDA devices, then to PCI addresses; a wrong
or multi-GPU context is rejected before the shader draw. This identity check
requires the CUDA driver library even when `--interop` is omitted. Failure of
that mapping does not prove that OpenGL itself is unavailable.

GLX uses the same shaders and exact pixel oracle as EGL. Both single- and
double-buffered RGBA8 pbuffers are accepted; no buffer swap/window presentation
is performed. `--interop` adds a 64 KiB GL upload, CUDA map/read/verification,
CUDA write, unmap and GL readback/verification. The `gl_cuda_interop` result is
separate from shader correctness and does not claim a CUDA kernel benchmark.
Its boolean flags record reached milestones, not a resource's current ownership.
If requested interop fails, the command exits 2 even when the shader test passes.

Physical GLX 1.4 validation on the same 50HX/R580 B2: 8,192 pixels with zero
mismatches and the 64 KiB round trip passed, including resource cleanup. This
does not create an emulated display or validate desktop capture/remote input.
No X server, driver or display-manager restart is needed by either backend.
