# Sources and acknowledgements

This bibliography covers the development preview and the research that informed
it, through **2026-12-24**. Thank you to the upstream authors and maintainers who
published source, specifications and reproducible experiments.

Links with a commit or version identify the revision examined in our research;
unversioned links are project/documentation entry points. A reference is not a
claim that its code is bundled or that its results apply to our board. Code
lineage and retained notices are recorded in [NOTICE.md](../NOTICE.md).

## Code lineage and early UEFI work

| Source | Role in NVHW-observer and the preceding research |
|---|---|
| [physicsdolphin/nv-uefi-unlocker](https://github.com/physicsdolphin/nv-uefi-unlocker/tree/62a3c7a13d3a0e87ced5ec3fd70a6ec8b36f08dd) — initial examined revision `62a3c7a` | Upstream foundation of the laboratory's Rust compute loader and early UEFI diagnostics. The Rust loader and its GPU transaction are not included in this preview. This revision identifies the initial review, not every later laboratory modification. |
| [xrip/cmp50hx-unlock](https://github.com/xrip/cmp50hx-unlock/tree/b630a493b7877fbd4472113dcb960a93749c0a78) — `b630a49` | TU102/CMP 50HX compute, driver-policy, memory-board and tuning comparisons; part of the Turing lineage referenced by the upstream UEFI project. Its patchers are not bundled. |
| [nlzy/turing-unlock](https://github.com/nlzy/turing-unlock) | Turing compute work credited by the upstream UEFI payload; examined as part of that lineage. Not a codec or dedicated-RT activation result. |
| HW_Tune host parsers and C diagnostic frontend | Our preceding laboratory implementation. The v6 extraction hashes are in [legacy-v6-provenance.json](../legacy-v6-provenance.json). The public C observer adapts the frontend's log transport and scoped PCI access; its [MIT notice](../LICENSES/MIT.txt) is retained. |

The public M1/M2 observer is a passive observation and handoff implementation.
Its relationship to a compute loader does not make that loader part of this
distribution. See [EFI scope and build instructions](../uefi/README.md).

## Primary technical references

| Reference | What we used it for |
|---|---|
| [NVIDIA open-gpu-kernel-modules, R580.178.04](https://github.com/NVIDIA/open-gpu-kernel-modules/tree/c8e699821c23e4335bf23330a54a23d15cfb95e9) — `c8e6998` | Public RM control ABI, engine enumeration and HAL/register definitions used to interpret observations. This is source-reference identity, not a claim that the reference stand runs unmodified modules. |
| [TU102 fuse definitions](https://github.com/NVIDIA/open-gpu-kernel-modules/blob/c8e699821c23e4335bf23330a54a23d15cfb95e9/src/common/inc/swref/published/turing/tu102/dev_fuse.h) | Register names and field layouts. A header's access annotation does not establish that an override works on the physical board. |
| Linux/Nouveau v6.8: [TU102 NVDEC](https://github.com/torvalds/linux/blob/v6.8/drivers/gpu/drm/nouveau/nvkm/engine/nvdec/tu102.c), [TU102 NVENC](https://github.com/torvalds/linux/blob/v6.8/drivers/gpu/drm/nouveau/nvkm/engine/nvenc/tu102.c), [TOP parsing](https://github.com/torvalds/linux/blob/v6.8/drivers/gpu/drm/nouveau/nvkm/subdev/top/gk104.c) | Independent public implementations for engine identity, topology and initialization comparisons. Not a tested replacement driver in this release. |
| [NVIDIA NVDEC programming guide, SDK 13.0](https://docs.nvidia.com/video-technologies/video-codec-sdk/13.0/nvdec-video-decoder-api-prog-guide/index.html) | Capability queries, decoder creation and frame processing as separate stages in laboratory tests. |
| [NVIDIA NVENC programming guide, SDK 13.0](https://docs.nvidia.com/video-technologies/video-codec-sdk/13.0/nvenc-video-encoder-api-prog-guide/index.html) | Encoder sessions, capability queries and actual encoded output as separate evidence. |
| [NVIDIA CUDA Driver API: OpenGL interoperability](https://docs.nvidia.com/cuda/cuda-driver-api/cuda_driver_api/group__CUDA__GL.html) | Current-context device identification and GL/CUDA buffer exchange in the public functional test. |
| [NVIDIA CUPTI](https://docs.nvidia.com/cupti/) | Recording executed CUDA kernels in the broader laboratory work, including the CUDA-assisted JPEG result. CUPTI workloads are not portable commands in this preview. |
| [NVIDIA OptiX](https://developer.nvidia.com/rtx/ray-tracing/optix) | Ray-tracing workloads and device-property investigation. A successful rendered result alone does not establish dedicated RT-core execution. |
| Khronos [OpenGL registry](https://registry.khronos.org/OpenGL/), [EGL device query](https://registry.khronos.org/EGL/extensions/EXT/EGL_EXT_device_query.txt) and [EGL device platform](https://registry.khronos.org/EGL/extensions/EXT/EGL_EXT_platform_device.txt) | OpenGL/GLX behavior and EGL operation on an explicitly selected device without a window system. |
| [Khronos Vulkan registry](https://registry.khronos.org/vulkan/) | Vulkan ray-tracing and video API investigation in the laboratory. Those workloads are not shipped CLI adapters yet. |
| [UEFI Specification 2.10](https://uefi.org/specs/UEFI/2.10/) | EFI protocols, PCI I/O, file logging and image handoff used by the C backend. |

## External tools

- [GNU-EFI](https://github.com/ncroxon/gnu-efi): external headers, startup and
  libraries for the C EFI build; not vendored. Its notices apply separately.
- [QEMU](https://www.qemu.org/documentation/) and
  [TianoCore EDK II / OVMF](https://github.com/tianocore/edk2): firmware test
  environment for the public mock controls. These runs do not emulate a TU102
  or prove that its hardware features work.
- [envytools / envydis](https://github.com/envytools/envytools/tree/f102b82381f3f11cee113d16374c87091db039d9),
  revision `f102b82`: Falcon instruction analysis in the preceding firmware
  research. Not bundled or required by the public host CLI.

## Community projects examined for hypotheses

These entries acknowledge comparative research, not additional dependencies or
patches automatically applied by NVHW-observer. Descriptions refer to the
examined snapshots; they do not promise current compatibility.

| Project / examined revision | Question it helped investigate |
|---|---|
| [amoghmunikote/cmpunlocker](https://github.com/amoghmunikote/cmpunlocker/tree/2c7e2ecd7944e791fec040d2680036beb4a9327b) — `2c7e2ec` | CMP compute and GA100 memory paths; separating architecture-specific memory changes from TU102 behavior. |
| [Icyoung/cmpunlocker GR tool](https://github.com/Icyoung/cmpunlocker/blob/bb2ae3fe2d8f5e7d6574e2a15311f2589dda33bc/tools/gr_unlock/README.md) — `bb2ae3f` | CMP 70HX/90HX graphics-policy comparisons; graphics, compute and codec enablement are distinct questions. |
| [WildFlash1st/cmp90hx-unlock](https://github.com/WildFlash1st/cmp90hx-unlock/blob/76940ae583281daa2b883518a2e89b56c11d3a46/STATUS.md) — `76940ae` | Early state, driver handoff and documented negative experiments on another CMP family. |
| [vnadein/cmp90hx_deploy](https://github.com/vnadein/cmp90hx_deploy/blob/72c31d6f41fe5dd8ee280d2283f92c78541fd444/FINAL_TEST.md) — `72c31d6` | Compute validation and deployment comparisons on CMP 90HX. |
| [DualCoder/vgpu_unlock](https://github.com/DualCoder/vgpu_unlock) and [mbilker/vgpu_unlock-rs](https://github.com/mbilker/vgpu_unlock-rs/tree/b9eedca3e4f567051bbb818e00c613fa50e0a598) — Rust snapshot `b9eedca` | vGPU identity, profile-policy fields and ABI comparisons. A virtual profile's encoder capacity is not proof of a working physical encoder. |
| [keylase/nvidia-patch](https://github.com/keylase/nvidia-patch/tree/620c4aa29cbff9ea32a0b1e29dad60eb62b9dba5) — `620c4aa` | Distinguishing NVENC session limits and NvFBC capture policy from engine availability and NVDEC decoding. |
| [dartraiden/NVIDIA-patcher](https://github.com/dartraiden/NVIDIA-patcher/tree/857547313869458f39c1abed55a2601c4459d964) — `8575473`, and [forkProj/cmppatcher](https://github.com/forkProj/cmppatcher/blob/e2ecbab9390685de0d8b4f2af01b31452de05d33/src/patcher.py) — `e2ecbab` | Windows/CMP driver-policy and codec-package comparisons, not validation on our Linux stand. |

The memory/tuning survey also examined
[RomanKern89/cmp50hx-unlock](https://github.com/RomanKern89/cmp50hx-unlock),
[cachenetics/170tune](https://github.com/cachenetics/170tune),
[PixelML/club-170hx](https://github.com/PixelML/club-170hx),
[duggasco/CMP100-210](https://github.com/duggasco/CMP100-210),
[Consensus-Protocol/cmp170hx](https://github.com/Consensus-Protocol/cmp170hx) and
[pearlfortune/cmpunlocker](https://github.com/pearlfortune/cmpunlocker).
Physical memory modifications, memory-clock tuning and capacity overrides on
other architectures must not be conflated with extra memory on our 10 GiB TU102.

## Our observations and their limits

The [2026-11-18 lifecycle M3 update](research/2026-11-18-lifecycle-m3.md) adds
first-party measurements using the existing laboratory loader and API tools.
Its [structured summary](research/2026-11-18-lifecycle-m3-summary.json) records
selected values; it is not an independently reproduced upstream result.


The dated [reference-board findings](reference-results.md) are our own
author-reported measurements. Upstream documentation supplies API definitions
and comparison points; it does not independently verify those measurements.
The public suite contains synthetic inputs rather than the private raw captures.

This preview does not establish NVDEC/NVENC or dedicated-RT activation. CUDA
compute, OpenGL/interop, rendered ray-tracing output and CUDA-assisted JPEG
decoding are recorded separately from the execution backend. Contributions
should preserve that distinction and cite the exact source revision or capture
that supports a new result.

## December 2026 codec observations

- [NVIDIA R580 GPU controls](https://github.com/NVIDIA/open-gpu-kernel-modules/blob/580.178.04/src/common/sdk/nvidia/inc/ctrl/ctrl2080/ctrl2080gpu.h) and [engine type definitions](https://github.com/NVIDIA/open-gpu-kernel-modules/blob/580.178.04/src/common/sdk/nvidia/inc/class/cl2080_notification.h) define the public queries and the noncontiguous NVENC IDs.
- [R580 FIFO lookup and comparison notes](research/2026-12-17-cmp50hx-fifo.md#why-compare-these-queries) link each observation to its driver source.
- [FFmpeg nv-codec-headers 13.0](https://github.com/FFmpeg/nv-codec-headers/tree/n13.0.19.0) supplies the headers for the optional CUVID creation probes.

## Display and video controls

Thanks to [stantheman0128](https://github.com/stantheman0128) for the [RTX 3070 Ti class inventory on Windows](https://github.com/nvdriver/nvdriver-windows/issues/109) and to the nvdriver contributors for the [related discussion](https://github.com/nvdriver/nvdriver/issues/2134). We count these as one external observation. It let us check the GA104 identifiers independently of our Linux 70HX runs.

- NVIDIA R580.178.04 defines [NV04_DISPLAY_COMMON](https://github.com/NVIDIA/open-gpu-kernel-modules/blob/580.178.04/src/common/sdk/nvidia/inc/class/cl0073.h#L32) and associates classes with engines in the [generated class table](https://github.com/NVIDIA/open-gpu-kernel-modules/blob/580.178.04/src/nvidia/generated/g_gpu_class_list.c#L988-L1051).
- The [class-list handlers](https://github.com/NVIDIA/open-gpu-kernel-modules/blob/580.178.04/src/nvidia/src/kernel/gpu/device_ctrl.c#L55-L92) share data. The [client list](https://github.com/NVIDIA/open-gpu-kernel-modules/blob/580.178.04/src/nvidia/src/kernel/gpu/gpu_resource_desc.c#L264-L333) can be filtered.
- [NVKMS probe order](https://github.com/NVIDIA/open-gpu-kernel-modules/blob/580.178.04/src/nvidia-modeset/src/nvkms-rm.c#L1695-L1751), [device allocation](https://github.com/NVIDIA/open-gpu-kernel-modules/blob/580.178.04/src/nvidia-modeset/kapi/src/nvkms-kapi.c#L459-L478) and [device resources](https://github.com/NVIDIA/open-gpu-kernel-modules/blob/580.178.04/src/nvidia-modeset/kapi/src/nvkms-kapi.c#L1151-L1197) informed our distinction between zero resources and a failed query.

## Video comparisons and community credits

Thank you to the engineers who shared implementation details, tests and results from real boards. These are the specific ideas we used in the December 19 comparison.

| People and project | What we learned and how we applied it |
|---|---|
| [old-llm and the nvdriver team](https://github.com/nvdriver/nvdriver/pull/1894) · [ebjerk01's TU117 test](https://github.com/nvdriver/nvdriver/pull/1894#issuecomment-7839752637) | Comparing the local class mapping with the complete driver response prompted the same-boot TU102 V1/V2 check. We retained the older channel and usermode IDs. |
| [ThingsCouldGetDicey](https://github.com/nvdriver/nvdriver/commit/ff295caa19b8d51adaf0afb09919487467b07d4d) · [agorevski's TU102 tree](https://github.com/agorevski/nvdriver-tu102-only/blob/d429660143b399cad4776045a038b765ec3bea2b/tools/cuda_nvdec_nvenc_bitstream_parity.c#L671-L688) | We found the PCI address round trip in the TU102 tree and traced the change to nvdriver. Our lab validated the selected CUDA device before starting YOLO. |
| [ThingsCouldGetDicey's FIFO decoder](https://github.com/nvdriver/nvdriver/commit/ab73ca713251b1600566a307140bf3c6119b2afd) · [her2604d's CMP report](https://github.com/nvdriver/nvdriver/blob/a96b95a04c34a433b3941419e0cf1f0c3afda735/docs/FIELD-REPORT-cmp-50hx-tu102.md#L64-L68) | We report GR0, CE2, NVDEC0 and NVENC0 separately, including the difference between a missing entry and runlist ID zero. |
| [jesdga95 in hicaonmb's Basalt Turing](https://github.com/hicaonmb/basalt-turing/commit/40e1e2b6ab89d0779b4779e7ccb3d547dec52a88) · [decoder selection](https://github.com/hicaonmb/basalt-turing/commit/5cd0bba63fff145a25f7b52aba4a87076ed96003) | The separate handling of interleaved chroma and the explicit decoder report informed our Y/U/V checks and the way we record CPU decoding. [IvanFogel's NV12 test](https://github.com/nvdriver/nvdriver/commit/eeca7a1c0855a7be02192db9537afe5bc39d729d) is a useful parallel example for lossy video. |
| [RomanKern89's CMP video runtime](https://github.com/RomanKern89/cmp50-turing-video-runtime/blob/6d31dd9ed3b667f213b4659cc1b71aee1b4dd9d9/tve/wp/S1/verify_masters.py#L77-L131) | The independent output verifier inspired a separate replay of the lab's frame order, hashes and final detector outputs after timing. |
| [Lynne and the FFmpeg Vulkan contributors](https://www.khronos.org/blog/video-encoding-and-decoding-with-vulkan-compute-shaders-in-ffmpeg) · [Khronos](https://www.khronos.org/) | The distinction between shader codecs and video queues motivated the two independent FFV1 checks. |
| [NVIDIA VideoProcessingFramework contributors](https://github.com/NVIDIA/VideoProcessingFramework/blob/529fb192f22ec305b8b237ed9e6014e171339c81/samples/SampleTensorRTResnet.py#L1254) · [NVIDIA open GPU kernel modules](https://github.com/NVIDIA/open-gpu-kernel-modules/blob/580.178.04/src/nvidia/src/kernel/gpu/device_ctrl.c#L55-L93) | The inference example helped us compare data paths. The R580 implementation shows that both class-list requests use the same underlying function. |

The previous [comparison request](https://github.com/alex-di-96/NVHW-Observer/issues/1) also benefits from TU102 reference reports by [old-llm](https://github.com/nvdriver/nvdriver/blob/f965342da92a379d41116d03bfec4e1b6f420a43/docs/FIELD-REPORT-quadro-rtx6000-tu102-vfio.md#L117), [festeraeb](https://github.com/nvdriver/nvdriver/issues/1458) and [nodewright](https://github.com/nvdriver/nvdriver/issues/771#issuecomment-7663248325). Their configurations differ from ours.
