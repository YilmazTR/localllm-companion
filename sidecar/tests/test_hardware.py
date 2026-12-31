import json

from companion import hardware as h
from companion.catalog import Catalog

T = Catalog().gpus


def test_nvidia_smi():
    g = h.parse_nvidia_smi("NVIDIA GeForce RTX 4070, 12282, 11000, 560.94\nTesla T4, [N/A], [N/A], 535.1\n")
    assert g[0] == {"vendor": "nvidia", "name": "NVIDIA GeForce RTX 4070", "vram_gb": 12.9, "vram_free_gb": 11.5, "driver": "560.94"}
    assert g[1]["vram_gb"] is None
    assert h.parse_nvidia_smi("garbage") == []


def test_rocm_smi():
    txt = "WARNING: x\n" + json.dumps({"card0": {"Card Series": "Radeon RX 7900 XTX", "VRAM Total Memory (B)": "25753026560", "VRAM Total Used Memory (B)": "1000000000"}, "system": {"Driver version": "6.8"}})
    g = h.parse_rocm_smi(txt)[0]
    assert (g["name"], g["vram_gb"], g["driver"]) == ("Radeon RX 7900 XTX", 25.8, "6.8")
    assert h.parse_rocm_smi("no json") == []


def test_lspci_skips_virtual_adapters():
    g = h.parse_lspci("00:02.0 VGA compatible controller: Intel Corporation UHD Graphics 620 (rev 07)\n01:00.0 3D controller: NVIDIA Corporation GA104 [GeForce RTX 3070] (rev a1)\n00:01.0 VGA compatible controller: Red Hat, Inc. Virtio GPU\n")
    assert [(x["vendor"], x["name"]) for x in g] == [("intel", "Intel Corporation UHD Graphics 620"), ("nvidia", "GeForce RTX 3070")]


def test_apple_unified():
    g = h.parse_system_profiler(json.dumps({"SPDisplaysDataType": [{"sppci_model": "Apple M3 Pro"}]}), 38.7)[0]
    assert g["unified"] and g["vram_gb"] == 38.7


def test_windows_uses_registry_value_over_capped_adapterram():
    g = h.parse_windows_gpus(json.dumps([{"Name": "AMD Radeon RX 7800 XT", "AdapterRAM": 4293918720, "Qw": 17163091968, "DriverVersion": "32"}, {"Name": "Microsoft Basic Display Adapter"}]))
    assert len(g) == 1 and g[0]["vram_gb"] == 17.2
    assert h.parse_windows_gpus("") == []


def test_backend_choice():
    nv = {"vendor": "nvidia", "driver": "560"}
    assert h.choose_backend(nv, "linux", False, False) == "cuda"
    assert h.choose_backend({"vendor": "nvidia", "driver": None}, "linux", False, True) == "vulkan"
    assert h.choose_backend({"vendor": "amd"}, "linux", True, True) == "rocm"
    assert h.choose_backend({"vendor": "amd"}, "windows", False, True) == "vulkan"
    assert h.choose_backend({"vendor": "apple"}, "macos", False, False) == "metal"
    assert h.choose_backend({"vendor": "intel"}, "windows", False, True) == "cpu"
    assert h.choose_backend(None, "linux", False, True) == "cpu"


def test_bandwidth_lookup_prefers_specific_names():
    assert h.gpu_bandwidth("NVIDIA GeForce RTX 4070 Ti SUPER", "nvidia", T) == (672.0, True)
    assert h.gpu_bandwidth("NVIDIA GeForce RTX 4070 Laptop GPU", "nvidia", T) == (256.0, True)
    assert h.gpu_bandwidth("Apple M3 Pro", "apple", T) == (150.0, True)
    assert h.gpu_bandwidth("Apple M3", "apple", T) == (100.0, True)
    assert h.gpu_bandwidth("Mystery 9000", "nvidia", T)[1] is False


def test_detect_survives_no_tools(monkeypatch):
    monkeypatch.setattr(h, "run", lambda *a, **k: None)
    info = h.detect(T)
    assert info["backend"] in ("cpu", "metal") and info["warnings"] and info["ram"]["total_gb"] > 0
