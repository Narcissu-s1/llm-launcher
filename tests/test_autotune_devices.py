from core.autotune import records


def gpu(uuid, bus, free):
    return dict(uuid=uuid, pci_bus_id=bus, free_mib=free, name=uuid, total_mib=8192, driver="550")


def test_devices_queries_nvidia_pci_ids(monkeypatch):
    def output(command):
        assert "pci.bus_id" in command[1].removeprefix("--query-gpu=").split(",")
        return "GPU-A, NVIDIA A, 8192, 4096, 550, 00000000:01:00.0\n"

    monkeypatch.setattr(records, "_output", output)
    assert records.devices()[0]["pci_bus_id"] == "00000000:01:00.0"


def test_sampler_checks_actual_devices_and_flags_missing_measurements(monkeypatch):
    a = gpu("GPU-A", "00000000:01:00.0", 4096)
    b = gpu("GPU-B", "00000000:03:00.0", 128)
    sampler = records.MemorySampler([a, b])
    observations = iter(([b, a], [{**a, "free_mib": 3072}], []))
    monkeypatch.setattr(records, "devices", lambda: next(observations))
    effective = {"gpu_pci": ["0000:01:00.0"]}
    sampler.sample()
    assert sampler.minimum_for(effective) == 4096
    assert sampler.minimum_for({"gpu_pci": ["0000:01:00.0", "0000:03:00.0"]}) == 128
    sampler.sample()
    assert sampler.minimum_for(effective) == 3072
    assert sampler.minimum_for({"gpu_pci": ["0000:03:00.0"]}) is None
    sampler.sample()
    assert sampler.minimum_for(effective) is None


def test_sampler_checks_mapping_is_known_and_unambiguous(monkeypatch):
    a = gpu("GPU-A", "00000000:01:00.0", 4096)
    b = gpu("GPU-B", "00000000:01:00.0", 512)
    c = gpu("GPU-C", "00000000:03:00.0", 2048)
    cards = [a, b, c]
    sampler = records.MemorySampler(cards)
    monkeypatch.setattr(records, "devices", lambda: cards)
    sampler.sample()
    assert sampler.minimum_for({"gpu_pci": ["0000:03:00.0"]}) == 2048
    assert sampler.minimum_for({"gpu_pci": ["0000:01:00.0"]}) is None
    assert sampler.minimum_for({"gpu_pci": ["0000:05:00.0"]}) is None
    assert sampler.minimum_for({"gpu_pci": []}) is None
    assert sampler.minimum_for({"gpu_pci": ["0000:03:00.0"], "unmapped_gpu": True}) is None
