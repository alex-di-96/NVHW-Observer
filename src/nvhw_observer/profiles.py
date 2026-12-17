"""Research plan, not permission to run TU102 register accesses on other GPUs."""
from .codec_top import pci_identity

CATALOG = [
    {"id": "cmp50hx-tu102-reference", "label": "CMP 50HX reference board",
     "role": "historical reference", "reported_family": "TU102",
     "pci_identity": {"vendor": "10de", "device": "1e09",
                      "subsystem_vendor": "10de", "subsystem_device": "1554"},
     "validation": "historical_single_board", "register_profile_enabled": False},
    {"id": "gtx1060-candidate", "label": "GeForce GTX 1060 3GB",
     "role": "H.264 and OpenGL reference", "reported_family": "GP106",
     "pci_identity": {"vendor": "10de", "device": "1c02",
                      "subsystem_vendor": "10de", "subsystem_device": "1c02"},
     "validation": "linux_single_board", "register_profile_enabled": False},
    {"id": "rtx3070-candidate", "label": "RTX 3070",
     "role": "GeForce compute, codec and RT comparison", "reported_family": None,
     "pci_identity": None, "validation": "pending_inventory", "register_profile_enabled": False},
    {"id": "cmp70hx-candidate", "label": "CMP 70HX",
     "role": "second CMP family comparison", "reported_family": None,
     "pci_identity": {"vendor": "10de", "device": "248a",
                      "subsystem_vendor": "10de", "subsystem_device": "248a"},
     "validation": "linux_single_board", "register_profile_enabled": False},
]

for profile, label in (
    ("rtx2080ti-msi-top", "MSI GeForce RTX 2080 Ti"),
    ("rtx2080ti-nvidia-top", "NVIDIA GeForce RTX 2080 Ti"),
    ("quadro-rtx6000-top", "PNY Quadro RTX 6000"),
    ("quadro-rtx6000-passive-top", "NVIDIA Quadro RTX 6000 Passive"),
):
    CATALOG.append({"id": profile, "label": label, "role": "TU102 TOP and H.264 comparison",
                    "reported_family": "TU102", "pci_identity": pci_identity(profile),
                    "validation": "rom_identity_only", "register_profile_enabled": False})


def identify(identity):
    """PCI match is only a candidate: it does not verify the board or its ROM."""
    candidates = [p['id'] for p in CATALOG if p['pci_identity'] is not None
                  and all(identity.get(k) == v for k, v in p['pci_identity'].items())]
    return {"pci_candidates": candidates, "board_and_rom_verified": False,
            "register_profile_enabled": False}
