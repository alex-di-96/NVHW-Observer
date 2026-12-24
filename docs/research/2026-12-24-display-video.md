# Does H.264 need a screen on the NVIDIA card?

**24 December 2026 UTC** · [Measurements](2026-12-24-display-video.json) · [Commands](../usage.md#display-ownership-and-device-classes) · [Credits](../sources.md#display-and-video-controls) · [Русское резюме](#русское-резюме)

On our GTX 1060, both H.264 paths worked before Xorg with the monitor connected to Intel. The NVIDIA driver still listed its common display class. **Cable placement and the availability of an internal display class are separate observations.** We did not record Display Active on the GTX at that point.

## Three boards, one clip

The Linux runs used NVIDIA 580.178.04 and the same four distinct 640×480 frames. CUVID output was checked against a CPU reference. NVENC received its own input, and a CPU decoder read its output back for comparison. The GTX produced a 115,991-byte bitstream. Neither CMP produced validated video. The [measurements](2026-12-24-display-video.json) include the input SHA-256, device IDs and per-engine results.

| Board | Module | Classes | Display 0x73 | Video classes, decode / encode | MMU fault source, decode / encode | Verified frames, decode / encode |
|---|---|---:|---|---|---|---|
| GTX 1060 3GB (GP106) | proprietary | 105 | present | C2B0 / C2B7 present | success, IDs 2 / 25 | 4 / 4 |
| CMP 50HX (TU102) | open, diagnostic GSP import logging | 81 | absent | C4B0 / C4B7 absent | both returned 0x57, no IDs | 0 / 0 |
| CMP 70HX (GA104) | stock open | 94 | absent | C7B0 / C7B7 absent | both returned 0x57, no IDs | 0 / 0 |

The MMU query asks for an engine's fault-source identifier. It does not trigger a fault. All six requests had zero OS errors. The JSON stores RM status 0x57 as decimal 87 and a missing ID as null. **The working GTX returned 0x1b on a separate runlist query** for both engines. A failed runlist lookup alone would have misclassified this board. The session class A0BC was present on all three boards.

## A separate boot with a virtual monitor

On the 70HX system the kernel registered NVIDIA DRM at 2.949 seconds, VKMS at 5.530 seconds, and LightDM started at 6.369 seconds. The earlier EFI framebuffer and the Linux VKMS device belong to different stages. This run tests API calls with a configured virtual output. The effect of having that output available before NVIDIA initialization remains unmeasured.

| Linux DRM owner | CRTCs / KMS encoders / connectors | Maximum reported size | Configured mode |
|---|---|---|---|
| CMP 70HX | 0 / 0 / 0 | 0×0 | none |
| Intel | 3 / 3 / 3 | 16384×16384 | 1920×1080 |
| VKMS | 1 / 1 / 1 | 8192×8192 | 1024×768 |

The query succeeded on all three nodes. KMS encoders carry display signals. NVENC compresses video. These counts describe the DRM resources visible to the process. NVIDIA reported Display Active disabled and Display Attached no.

Before and after the workload, both RM class-list interfaces returned the same 94 IDs in the same order, without 0x73. OpenGL and a 64 KiB CUDA exchange passed. Two JPEG frames were decoded and mapped. We tried H.264 before, during and after holding a JPEG decoder. Each decoder creation returned 801. Each NVENC session open returned 2 with both CUDA and OpenGL. All nine calls returned null handles. JPEG success alone cannot identify the execution hardware.

## Cold start on CMP 70HX

The operator reported disconnecting PSU power for at least 60 seconds. We checked the new Linux boot, the EFI monitor request, the PCI device, open module version and clip digest. NVIDIA DRM registered at 2.973 seconds. Two temporary services ran the tests on either side of VKMS registration (8.512 seconds), before LightDM started (9.808 seconds). The checks themselves add time. These are observation windows in one boot.

| Observation | VKMS mode | NVIDIA CRTCs / connectors | Classes (0x73) | MMU status for both video engines | H.264 decode / encode |
|---|---|---|---|---|---|
| Before VKMS, before Xorg | no device | 0 / 0 | 94 (absent) | 0x57 | unsupported / unsupported |
| After VKMS, before Xorg | 1024×768 | 0 / 0 | 94 (absent) | 0x57 | unsupported / unsupported |
| Mint desktop | 1024×768 | 0 / 0 | 94 (absent) | 0x57 | unsupported / unsupported |

We read the class lists before and after each video test. All six pairs agreed in order. The same MMU lookup succeeded for SEC2 with ID 14 in every phase. The NVIDIA node continued to report Display Active disabled and Display Attached no. The Intel output remained at 1920×1080. VKMS moved from card3 on the previous boot to card0 here. Match by device owner instead of assuming a card number.

LightDM logged a RandR provider error (`BadValue`). Both outputs appeared in the session. OpenGL checked 8,192 pixels and completed a 64 KiB exchange with CUDA. The direct H.264, NVENC and JPEG event log matched the previous boot byte for byte. Vulkan compute checked 64 words and ray tracing returned 6,144 correct results. The pipeline query reported one compute executable and zero ray tracing executables. This leaves dedicated RT hardware use unresolved.

**Adding VKMS after NVIDIA DRM registration was insufficient to change video availability on this board.** We did not vary the internal NVIDIA display class or test VKMS before the driver loaded. The early phases required local boot orchestration. The [public commands](../usage.md#display-ownership-and-device-classes) repeat the per-session measurements without changing boot settings. Extended MMU queries can log missing-object messages on this CMP.

## What 0x73 can tell us

In [open R580](../sources.md#display-and-video-controls), NVKMS checks NV04_DISPLAY_COMMON before probing heads and connectors. Several paths can yield the same displayless outcome. We have no trace identifying which branch ran at startup. The two class queries also share a producer. Agreement checks consistency.

The CMP lists contained 0 of 9 distinct TU102 display IDs and 0 of 10 GA104 display IDs from the corresponding driver tables. The [RTX 3070 Ti Windows capture](https://github.com/nvdriver/nvdriver-windows/issues/109) included all ten GA104 IDs plus C7B0 and C7B7. This is one external class inventory on 610.88. We have no frame test for that capture.

Display and video classes belong to different engine groups. The boards and module variants differ. We cannot infer that adding a display would enable codecs, that the underlying blocks are defective, or that class count measures physical engine count.

## The most useful next comparison

An RTX 3070 on Linux with open R580 would keep the GA104 family and driver closer to the CMP 70HX. Please share a short summary in [issue #1](https://github.com/alex-di-96/NVHW-Observer/issues/1) following the [same-boot checks](../usage.md#display-ownership-and-device-classes). A verified H.264 result on an engine whose fault-source query returns 0x57 would be especially informative.

## Русское резюме

На GTX 1060 оба пути H.264 прошли проверку до запуска Xorg, когда кабель был подключён к Intel. Драйвер вернул ID 2 и 25 для источников ошибок MMU. Отдельный запрос очереди вернул 0x1b даже на этой рабочей карте. На обеих CMP запросы MMU вернули 0x57 без ID. Рабочего примера с таким ответом пока нет.

После холодного пуска 70HX мы сравнили три этапа одной загрузки. До VKMS, после создания виртуального экрана до Xorg и на рабочем столе драйвер возвращал те же 94 класса. Декодирование и кодирование H.264 оставались недоступны. Для SEC2 запрос MMU успешно вернул ID 14 на каждом этапе. Экран 1024×768 принадлежал VKMS. Драйвер NVIDIA вернул ноль контроллеров и разъёмов. На двух CMP отсутствует класс дисплея 0x73. Зависимость кодеков от этого класса пока не установлена. Для проверки особенно полезна RTX 3070 с открытым модулем R580 под Linux.
