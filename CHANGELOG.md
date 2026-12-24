# Changelog

## Display and H.264 controls — 2026-12-24

- Added `inspect-display` to identify Linux KMS owners, resource counts, limits and configured modes.
- Added `codec-routes --display-classes` to compare ordered R580 class lists on one device handle.
- Compared the [GTX 1060, CMP 50HX and CMP 70HX](docs/research/2026-12-24-display-video.md) using the same four H.264 frames. Repeated the checks at three stages of a cold CMP 70HX boot.

## TU102 classes and video measurements — 2026-12-19

- Added `codec-routes --classes`, `--gr-caps` and `--falcons` for separate R580 observations.
- Added `test-h264 --rm-falcons`, offline `analyze-falcons` and `analyze-gsp-import`.
- Added `test-vulkan-ffv1` and a Vulkan H.264 queue helper that distinguishes an unqueried field from zero.
- Published the [TU102 measurements](docs/research/2026-12-19-tu102-video.md) and [upstream credits](docs/sources.md#video-comparisons-and-community-credits).

## Codec diagnostics — 2026-12-17

- Added independent CUVID and NVENC frame tests with optional RM class, FIFO source and PCIe observations.
- Added optional EGL readback and matching CPU reference files with `test-opengl --save-frames DIR`.
- Added offline TOP analysis and PCI identities for Linux controls. The EFI profiles are unchanged.
- Published the [CMP 50HX results](docs/research/2026-12-17-cmp50hx-fifo.md) and [machine-readable measurements](docs/research/2026-12-17-cmp50hx-fifo.json).

## Research update — 2026-11-18

- Published the five-phase laboratory M3 result and a structured measurement summary.
- Recorded actual NVENC/NVDEC failures alongside passing compute, OpenGL/interop and Vulkan ray checks.
- Documented the FWSEC boundary, unresolved initial SS state and next codec/RT/display investigations.
- Documentation/data only; public CLI and M1/M2 EFI behavior are unchanged.

## 0.2.0.dev0 — initial public development preview

- Linux PCI inventory with explicit device identity and no register access.
- Strict archived-v6 and passive-M1/M2 decoders, preserving invalid and missing data.
- NVIDIA EGL/GLX pixel validation and optional GL/CUDA buffer interoperability.
- Reference CMP50HX M1/M2 EFI source with scoped PCI restoration and pinned handoff.
- Standalone synthetic tests, public QEMU controls, Python packaging and CI.
- Explicit public-file export with checksums and deterministic source archive.
- English/Russian introduction, contribution templates and dated reference results.

This is a research preview. Only one board has physical EFI qualification.
The compute successor, driver patches, vendor binaries and raw lab captures
are not distributed. No dedicated video-engine or RT-core unlock is claimed.
