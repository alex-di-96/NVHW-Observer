"""Decode qualified GP106, TU102 and GA104 pre-OS device-table captures."""
import hashlib
import re
import shlex
import struct


def decode(words, *, routing=False):
    if len(words) != 64 or any(not 0 <= w <= 0xffffffff for w in words):
        raise ValueError("expected 64 unsigned TOP words")
    records = []
    record = {}
    for i, word in enumerate(words):
        if _unusable_top_word(word):
            raise ValueError(f"unavailable TOP word {i}: 0x{word:08x}")
        tag = word & 3
        if tag == 0:
            if record:
                raise ValueError(f"gap in TOP record at word {i}")
            continue
        if not record:
            record = {"first_word": i, "type": None, "instance": 0}
        if tag == 1:
            record["instance"] = (word >> 26) & 15
            record["register_base"] = word & 0xfff000
            if routing and word & 4:
                record["fault_id"] = (word >> 3) & 0x7f
        elif tag == 2:
            if word & 32:
                record["engine"] = (word >> 26) & 15
            if word & 16:
                record["runlist"] = (word >> 21) & 15
            if routing and word & 8:
                record["intr_bit"] = (word >> 15) & 0x1f
            if routing and word & 4:
                record["reset_bit"] = (word >> 9) & 0x1f
        else:
            if record["type"] is not None:
                raise ValueError(f"duplicate TOP type at word {i}")
            record["type"] = (word & 0x7ffffffc) >> 2
        if not word & 0x80000000:
            if record["type"] is None:
                raise ValueError(f"missing TOP type at word {i}")
            if record["type"] in (0x0b, 0x0f):
                record["instance"] = int(record["type"] == 0x0f)
            record["last_word"] = i
            records.append(record)
            record = {}
    if record or not any(r["type"] == 0 for r in records):
        raise ValueError("unfinished TOP record or missing graphics control")
    return records


REFERENCE_PROFILES = {
    "rtx2080ti-msi-top": ("1e0710de", "37701462", 0x162),
    "rtx2080ti-nvidia-top": ("1e0710de", "12a410de", 0x162),
    "quadro-rtx6000-top": ("1e3010de", "12ba10de", 0x162),
    "quadro-rtx6000-passive-top": ("1e7810de", "13d910de", 0x162),
}

PRI_TARGETS = {"tu102-pri-nvdec": "nvdec0", "tu102-pri-nvenc": "nvenc0"}
ADDRESS_TARGETS = {f"tu102-{order}-{name}": name + "0"
                   for order in ("address", "hwcfg") for name in ("nvdec", "nvenc")}
FALCON_PROFILES = ("tu102-falcon", *PRI_TARGETS, *ADDRESS_TARGETS)

PROFILES = {"ga104-top": ("248a10de", "248a10de", 0x174),
            "gp106": ("1c0210de", "1c0210de", 0x136),
            "tu102": ("1e0910de", "155410de", 0x162),
            "tu102-pbdma": ("1e0910de", "155410de", 0x162),
            "tu102-falcon": ("1e0910de", "155410de", 0x162),
            "tu102-codec": ("1e0910de", "155410de", 0x162),
            **dict.fromkeys((*PRI_TARGETS, *ADDRESS_TARGETS), ("1e0910de", "155410de", 0x162)),
            **REFERENCE_PROFILES}


def pci_identity(profile):
    pci, subsystem, _ = PROFILES[profile]
    return {"vendor": pci[4:], "device": pci[:4],
            "subsystem_vendor": subsystem[4:], "subsystem_device": subsystem[:4]}


def match_linux_capture(raw, profile, cmdline, bdf, identity):
    """Join an EFI log to the boot marker and PCI identity independently read by Linux."""
    tokens = [arg[len("nvhw_run="):] for arg in shlex.split(cmdline) if arg.startswith("nvhw_run=")]
    if len(tokens) != 1:
        raise ValueError("Linux requires exactly one nvhw_run= boot marker for a paired capture")
    topology = parse(raw, tokens[0], profile, routing=True)
    fields = pci_identity(profile)
    if topology["bdf"] != bdf or any(identity.get(k) != v for k, v in fields.items()):
        raise ValueError("Linux PCI address or board identity differs from the EFI observation")
    return topology


def _pbdma(lines):
    def word(index, offset):
        match = re.fullmatch(rf"pbdma_word offset={offset:08x} status=0 value=([0-9a-f]{{8}})",
                             lines[index]) if index < len(lines) else None
        if match is None:
            raise ValueError("missing or invalid PBDMA register sample")
        value = int(match[1], 16)
        if value == 0xffffffff or value >> 16 == 0xbadf:
            raise ValueError("unavailable PBDMA register")
        return value

    enable = word(0, 0x200)
    if not enable & 0x100:
        if lines[1:] != ["pbdma_skip reason=fifo_disabled"]:
            raise ValueError("unexpected sample with FIFO disabled")
        return {"status": "not_measured", "reason": "fifo_disabled", "pmc_enable": enable}
    cfg = word(1, 0x2004)
    count = cfg & 0xff
    if not 1 <= count <= 16:
        if lines[2:] != ["pbdma_skip reason=unqualified_count"]:
            raise ValueError("invalid PBDMA count")
        return {"status": "not_measured", "reason": "unqualified_count", "pmc_enable": enable, "cfg0": cfg}
    if len(lines) != count + 4 or word(count+2, 0x2004) != cfg or word(count+3, 0x200) != enable:
        raise ValueError("incomplete or changing PBDMA configuration")
    masks = [word(i+2, 0x2390 + 4*i) for i in range(count)]
    return {"status": "measured", "pmc_enable": enable, "cfg0": cfg, "runlist_masks_by_pbdma": masks}


def _pri_status(lines, pos, phase):
    pattern = rf"falcon_pri phase={phase} offset=00001100 status=([0-9a-f]{{1,16}}) value=([0-9a-f]{{8}})"
    match = re.fullmatch(pattern, lines[pos]) if pos < len(lines) else None
    if not match:
        raise ValueError("missing or misplaced PRI sample: " + phase)
    status, value = (int(field, 16) for field in match.groups())
    usable = status == 0 and value >> 20 != 0xbad and value not in (0xffffffff, 0xdec0ffee, 0xdece30fb)
    return {"phase": phase, "efi_status": status, "raw": value if status == 0 else None,
            "pending_mask": value & 0xe if usable else None}


def _fault_capture(lines, name, base, profile):
    if lines[:1] != [f"fault_probe engine={name} base={base:08x}"]:
        raise ValueError("incorrect fault probe identity")
    pos = 1

    def word(prefix, offset):
        nonlocal pos
        pattern = rf"{prefix} offset={offset:08x} status=([0-9a-f]{{1,16}}) value=([0-9a-f]{{8}})"
        match = re.fullmatch(pattern, lines[pos]) if pos < len(lines) else None
        if not match:
            raise ValueError("missing or misplaced fault evidence: " + prefix)
        pos += 1
        rc, value = (int(field, 16) for field in match.groups())
        return {"efi_status": rc, "raw": value if rc == 0 else None}

    def usable(raw):
        return raw is not None and raw >> 20 != 0xbad and raw not in (0xffffffff, 0xdec0ffee, 0xdece30fb)

    snapshots = []
    fields = (("version", 0x12c), ("hwcfg", 0x108))
    if profile.startswith("tu102-hwcfg-"):
        fields = fields[::-1]
    for phase, offset in (("baseline", None), *fields):
        registers = {k: word(f"fault_latch phase={phase}", addr) for k, addr in
                     (("status_before", 0x1100), ("enable", 0x1140), ("address", 0x9084),
                      ("data", 0x9088), ("status_after", 0x1100))}
        first, last, enable, address = (registers[k]["raw"] for k in
                                        ("status_before", "status_after", "enable", "address"))
        pending = first & 0xe if usable(first) and usable(last) and (first ^ last) & 0xe == 0 else None
        recorded = address & 0x00fffffc if pending and usable(address) else None
        direction = None if recorded is None else ("write" if address & 2 else "read")
        row = {"phase": phase, "registers": registers, "pending_mask": pending,
               "enabled_pending": pending & enable if pending is not None and usable(enable) else None,
               "recorded_offset": recorded, "recorded_direction": direction}
        if offset is not None:
            row["requested_offset"] = base + offset
            row["codec_word"] = word(f"fault_word field={phase}", base + offset)
        snapshots.append(row)
    if pos != len(lines):
        raise ValueError("extra fault evidence")
    return snapshots


def _local_falcons(lines, bar_length, target, profile):
    pri = []
    extra = {}
    if target:
        if lines[:1] != [f"falcon_pri_target engine={target}"]:
            raise ValueError("wrong PRI target")
        lines = lines[1:]
        extra = {"pri_target": target, "pbus_intr_0": pri}
    if bar_length < 0x840130:
        if lines != ["falcon_skip reason=bar_range"]:
            raise ValueError("Falcon sample outside BAR")
        return {**extra, "status": "not_measured", "reason": "bar_range", "engines": {}}
    engines = {}
    pos = 0
    if target:
        pri.append(_pri_status(lines, pos, "before_controls"))
        pos += 1
    for name, base, source in (("gsp", 0x110000, "R580 NV_PGSP"), ("sec2", 0x840000, "R580 NV_PSEC"),
                               ("nvdec0", 0x830000, "R580 NV_PNVDEC(0) and GSP model"),
                               ("nvenc0", 0x1c8000, "R580 GSP model")):
        if target and name not in ("gsp", "sec2", target):
            continue
        if name in ("nvdec0", "nvenc0") and any(engines[k]["status"] != "stable_fields" for k in ("gsp", "sec2")):
            if lines[pos:] != ["falcon_skip reason=controls"]:
                raise ValueError("missing control rejection or unexpected codec reads")
            return {**extra, "status": "controls_inconclusive", "engines": engines}
        if profile in ADDRESS_TARGETS and name == target:
            return {**extra, "status": "sampled", "engines": engines,
                    "fault_snapshots": _fault_capture(lines[pos:], name, base, profile)}
        if lines[pos:pos+1] != [f"falcon_begin engine={name} base={base:08x}"]:
            raise ValueError("missing or incorrect Falcon identity")
        pos += 1
        samples = []
        for index in range(2):
            fields = {}
            for field, offset in (("version", 0x12c), ("hwcfg", 0x108)):
                pattern = rf"falcon_word sample={index} offset={base+offset:08x} status=([0-9a-f]{{1,16}}) value=([0-9a-f]{{8}})"
                match = re.fullmatch(pattern, lines[pos]) if pos < len(lines) else None
                if not match:
                    raise ValueError("missing or incorrect Falcon register sample")
                status, value = (int(v, 16) for v in match.groups())
                fields[field] = {"efi_status": status, "raw": value if status == 0 else None}
                # R580's TU102 register-read decoder uses SYS_PRI_ERROR_CODE[31:8].
                # Its normal logging path additionally checks PBUS interrupt status.
                if status == 0 and value >> 8 == 0xbadf13:
                    fields[field]["r580_code_match"] = "FECS_PRI_FLOORSWEEP"
                pos += 1
            samples.append(fields)
        version = samples[0]["version"]["raw"]
        hwcfg = samples[0]["hwcfg"]["raw"]
        usable = all(v is not None and v not in (0xffffffff, 0xdec0ffee, 0xdece30fb) and v >> 16 != 0xbadf
                     for v in (version, hwcfg))
        stable = usable and samples[0] == samples[1] and (version & 15) != 0 and (hwcfg & 0x1ff) != 0
        engines[name] = {"base": hex(base), "source": source, "samples": samples,
                         "status": "stable_fields" if stable else "inconclusive",
                         "version": version & 15 if stable else None,
                         "imem_bytes": (hwcfg & 0x1ff) * 256 if stable else None}
        if target:
            phase = "after_codec" if name == target else f"after_{name}"
            pri.append(_pri_status(lines, pos, phase))
            pos += 1
    if pos != len(lines):
        raise ValueError("extra Falcon evidence")
    return {**extra, "status": "sampled", "engines": engines}


def _unusable_top_word(value):
    return value in (0xffffffff, 0xdec0ffee, 0xdece30fb) or value >> 20 == 0xbad


def decode_device_info2(words):
    """Decode a complete validated GA104 word span, independent of the collection phase."""
    if not 1 <= len(words) <= 512:
        raise ValueError("invalid_table_extent")
    if any(not 0 <= w <= 0xffffffff or _unusable_top_word(w) for w in words):
        raise ValueError("unusable_table_word")
    records = []
    record = None
    for i, word in enumerate(words):
        if record is None:
            if not word:
                continue
            record = {"first_word": i, "type": (word >> 24) & 0x3f,
                      "instance": (word >> 16) & 15, "fault_id": word & 0x7f}
        elif i == record["first_word"] + 1:
            record.update(register_base=word & 0x00fff000, reset_bit=word & 31)
        elif i == record["first_word"] + 2:
            record.update(runlist=word & 0x00fffc00, engine=word & 3)
        if not word & 0x80000000:
            record["last_word"] = i
            records.append(record)
            record = None
    if record:
        raise ValueError("unterminated_record")
    if not any(r["type"] == 0 and r["instance"] == 0 and r.get("register_base") for r in records):
        raise ValueError("missing_graphics_control")
    result = {"records": records, "codec_visibility": {}}
    for name, engine_type in (("nvdec", 0x10), ("nvenc", 0x0e)):
        result[name] = [r for r in records if r["type"] == engine_type]
        has_instance_zero = any(r["instance"] == 0 for r in result[name])
        result["codec_visibility"][name + "0"] = "listed" if has_instance_zero else "absent_from_captured_table"
    return result


def _device_info2(section, end_status, evidence):
    """Read GA104's variable-length table; report visibility only with a GR control."""
    result = {**evidence, "format": "device_info2", "status": "unavailable",
              "word_count": 0, "temporary_memory_enable": False, "efi_status": end_status,
              "records": None, "nvdec": None, "nvenc": None,
              "codec_visibility": dict.fromkeys(("nvenc0", "nvdec0"), "unavailable")}

    def missing(reason):
        return {**result, "reason": reason}

    def field(pattern, pos):
        if pos < len(section):
            return re.fullmatch(pattern, section[pos])
        return None

    if end_status == 0x8000000000000015 and any(s.startswith("countdown cancelled") for s in section):
        return missing("operator_cancelled")
    cmd = field(r"top_command status=([0-9a-f]+) value=([0-9a-f]{4})", 0)
    if not cmd or int(cmd[1], 16):
        return missing("pci_command_unavailable")
    command = int(cmd[2], 16)
    result["original_pci_command"] = command
    if not command & 2:
        return missing("pci_memory_decode_disabled")
    bar = field(r"top_bar0 bytes=([0-9a-f]+)", 1)
    if not bar or int(bar[1], 16) < 0x22800:
        return missing("bar0_unavailable")
    boot = field(r"top_boot0 status=([0-9a-f]+) value=([0-9a-f]{8})", 2)
    if not boot or int(boot[1], 16) or (int(boot[2], 16) >> 20) & 0x1ff != 0x174:
        return missing("ga104_boot0_unconfirmed")
    result["boot0"] = hex(int(boot[2], 16))
    cfg_pattern = r"top2_cfg phase={} offset=000224fc status=([0-9a-f]+) value=([0-9a-f]{{8}})"
    first = field(cfg_pattern.format("before"), 3)
    if not first or int(first[1], 16):
        return missing("cfg_read_failed")
    cfg = int(first[2], 16)
    count = cfg >> 20
    result.update(cfg=hex(cfg), declared_words=count)
    if _unusable_top_word(cfg) or not 0 < count <= 512 or 0x22800 + count * 4 > int(bar[1], 16):
        return missing("cfg_or_table_extent_unusable")
    words = []
    for i in range(count):
        match = field(rf"top2_word index={i} offset={0x22800 + 4*i:08x} status=([0-9a-f]+) value=([0-9a-f]{{8}})", 4 + i)
        if not match or int(match[1], 16) or _unusable_top_word(int(match[2], 16)):
            return missing(f"word_{i}_unavailable")
        words.append(int(match[2], 16))
        result["word_count"] += 1
    last = field(cfg_pattern.format("after"), 4 + count)
    if not last or int(last[1], 16) or int(last[2], 16) != cfg:
        return missing("cfg_not_confirmed_after_rows")
    if len(section) != 5 + count or end_status:
        return missing("unexpected_rows_or_efi_status")
    result["top_sha256_le_u32"] = hashlib.sha256(struct.pack(f"<{count}I", *words)).hexdigest()
    try:
        decoded = decode_device_info2(words)
    except ValueError as exc:
        return missing(str(exc))
    return {**result, **decoded, "status": "measured"}


def parse(raw, run_id, profile, *, routing=False):
    if not re.fullmatch(r"[0-9a-f]{32}", run_id):
        raise ValueError("expected 32 lowercase hexadecimal run ID characters")
    lines = raw.decode("ascii").lower().splitlines()
    pci, subsystem, chip = PROFILES[profile]
    expected = [
        f"nvhw_display v=1 pci={pci} sub={subsystem} connect=0",
        "selection matches=1 usable=1 status=0", "phase=before",
        f"top_run id={run_id} phase=uefi_before_os", "top_end status=0",
        "phase=after", "end selection=0 before=0 after=0",
    ]
    if chip == 0x174:
        ends = [line for line in lines if line.startswith("top_end ")]
        if len(ends) != 1 or not re.fullmatch(r"top_end status=[0-9a-f]{1,16}", ends[0]):
            raise ValueError("missing or ambiguous GA104 completion status")
        expected[4] = ends[0]
    if (not lines or lines[0] != expected[0] or lines[-1] != expected[-1]
            or any(lines.count(s) != 1 for s in expected)
            or sum(s.startswith("top_run ") for s in lines) != 1
            or sum(s.startswith("candidate ") for s in lines) != 1
            or [lines.index(s) for s in expected] != sorted(lines.index(s) for s in expected)):
        raise ValueError("incomplete, foreign or mismatched TOP capture")
    bdf, = [m[1] for s in lines[:lines.index(expected[1])] if (m := re.fullmatch(
        rf"candidate pci={pci} sub={subsystem} bdf=([0-9a-f]{{4}}:[0-9a-f]{{2}}:[01][0-9a-f]\.[0-7]) rom_bytes=\d+", s))]
    section = lines[lines.index(expected[3])+1:lines.index(expected[4])]
    if chip == 0x174:
        return _device_info2(section, int(expected[4].split("=")[1], 16),
                             {"schema": "nvhw.codec-top.v1", "profile": profile, "run_id": run_id,
                              "phase": "uefi_before_os", "bdf": bdf,
                              "log_sha256": hashlib.sha256(raw).hexdigest()})
    def read_hex(pattern, line):
        match = re.fullmatch(pattern, line)
        if not match:
            raise ValueError("invalid TOP row: " + line)
        return int(match[1], 16)
    original = None
    if section and section[0].startswith('top_window '):
        if chip != 0x162 or profile in REFERENCE_PROFILES:
            raise ValueError("unexpected temporary PCI command on this board")
        original = read_hex(r"top_window original=([0-9a-f]{4}) status=0", section[0])
        section = section[1:]
        if not original & 2:
            enabled = f"top_window enabled={original | 2:04x} status=0"
            restored = f"top_restore original={original:04x} final={original:04x} write=0 read=0"
            if section[:2] != ["top_window guards=0", enabled] or section[-1:] != [restored]:
                raise ValueError("incomplete PCI enable/restore sequence")
            section = section[2:-1]
    falcons = None
    if profile in FALCON_PROFILES:
        start = next((i for i,line in enumerate(section) if line.startswith("falcon_")), None)
        if start is None or len(section) < 2:
            raise ValueError("missing Falcon evidence")
        size = read_hex(r"top_bar0 bytes=([0-9a-f]+)", section[1])
        target = PRI_TARGETS.get(profile) or ADDRESS_TARGETS.get(profile)
        falcons = _local_falcons(section[start:], size, target, profile)
        section = section[:start]
    selector = None
    if profile in ("tu102-codec", *FALCON_PROFILES):
        match = re.fullmatch(r"bsp_selector offset=00021644 status=([0-9a-f]{1,16}) value=([0-9a-f]{8})",
                             section[-1]) if section else None
        if original is None or match is None or sum(s.startswith("bsp_selector ") for s in lines) != 1:
            raise ValueError("missing or misplaced TU102 BSP selector sample")
        status, raw_value = (int(field, 16) for field in match.groups())
        valid = (status == 0 and raw_value not in (0xffffffff, 0xdec0ffee, 0xdece30fb)
                 and raw_value >> 16 != 0xbadf)
        selector = {"offset": "0x21644", "efi_status": status, "raw_value": raw_value if status == 0 else None,
                    "status": "measured" if valid else "not_measured", "bit0": raw_value & 1 if valid else None}
        section = section[:-1]
    queues = None
    if profile in ("tu102-pbdma", "tu102-codec", *FALCON_PROFILES) or (len(section) > 67 and section[67].startswith("pbdma_word ")):
        if chip != 0x162 or profile in REFERENCE_PROFILES:
            raise ValueError("unexpected PBDMA sample for this profile")
        queues = _pbdma(section[67:])
        section = section[:67]
    if len(section) != 67:
        raise ValueError("missing or extra TOP evidence")
    command = read_hex(r"top_command status=0 value=([0-9a-f]{4})", section[0])
    if original is not None and command != (original | 2):
        raise ValueError("PCI command changed during sampling")
    size = read_hex(r"top_bar0 bytes=([0-9a-f]+)", section[1])
    boot0 = read_hex(r"top_boot0 status=0 value=([0-9a-f]{8})", section[2])
    if not command & 2 or size < 0x22800 or (boot0 >> 20) & 0x1ff != chip:
        raise ValueError("chip identity, BAR or memory decoding mismatch")
    words = [read_hex(rf"top_word index={i} offset={0x22700+4*i:08x} status=0 value=([0-9a-f]{{8}})", line)
             for i, line in enumerate(section[3:])]
    records = decode(words, routing=routing)
    return {**({"local_falcons": falcons} if falcons is not None else {}),
            **({"pbdma": queues} if queues is not None else {}),
            **({"bsp_selector": selector} if selector is not None else {}),
            "schema": "nvhw.codec-top.v1", "profile": profile, "run_id": run_id, "bdf": bdf,
            "phase": "uefi_before_os", "boot0": hex(boot0), "word_count": len(words),
            "original_pci_command": command if original is None else original,
            "temporary_memory_enable": original is not None and not bool(original & 2),
            "log_sha256": hashlib.sha256(raw).hexdigest(),
            "top_sha256_le_u32": hashlib.sha256(struct.pack("<64I", *words)).hexdigest(),
            "records": records, "nvdec": [r for r in records if r["type"] == 0x10],
            "nvenc": [r for r in records if r["type"] in (0x0b, 0x0e, 0x0f)]}
