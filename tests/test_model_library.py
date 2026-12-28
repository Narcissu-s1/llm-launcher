import struct
from unittest.mock import patch

from core.model_library import _parse_gguf, _quant_from_name, _read_value, format_size, scan_directory


def test_跳过词表和分数后仍能读取模型信息(tmp_path):
    def string(value):
        return struct.pack("<Q", len(value)) + value

    def field(key, kind, data):
        return string(key) + struct.pack("<I", kind) + data

    path = tmp_path / "small.gguf"
    path.write_bytes(
        struct.pack("<4sIQQ", b"GGUF", 3, 0, 6)
        + field(b"tokenizer.ggml.tokens", 9, struct.pack("<IQ", 8, 2) + string(b"a") + string(b"bc"))
        + field(b"tokenizer.ggml.scores", 9, struct.pack("<IQff", 6, 2, 1., 2.))
        + field(b"llama.block_count", 4, struct.pack("<I", 44))
        + field(b"general.architecture", 8, string(b"llama"))
        + field(b"llama.context_length", 4, struct.pack("<I", 32768))
        + field(b"general.size_label", 8, string(b"8B"))
    )
    with patch("core.model_library._read_value", wraps=_read_value) as read:
        info = _parse_gguf(str(path))

    # 类型 9 是数组，词表和分数应直接跳过，避免展开所有元素。
    assert all(call.args[1] != 9 for call in read.call_args_list)
    assert (info.architecture, info.block_count, info.context_length) == ("llama", 44, 32768)
    assert info.param_count == 8_000_000_000


def test_format_size():
    assert "KB" in format_size(2048)
    assert "MB" in format_size(10 * 1024 * 1024)
    assert "GB" in format_size(4 * 1024 ** 3)


def test_quant_from_name():
    assert _quant_from_name("mistral-7b-Q4_K_M") == "Q4_K_M"
    assert _quant_from_name("model-Q8_0") == "Q8_0"
    assert _quant_from_name("model-unknown") == ""  # 未知名返回空串


def test_scan_finds_only_gguf(tmp_path):
    assert scan_directory(str(tmp_path / "missing")) == []
    (tmp_path / "model.bin").touch()
    # 创建假 GGUF 文件（非法头，但能被扫描到）
    f = tmp_path / "model-Q4_K_M.gguf"
    f.write_bytes(b"\x00" * 64)
    results = scan_directory(str(tmp_path))
    assert len(results) == 1
    assert results[0].name == "model-Q4_K_M"
    assert results[0].quant_type == "Q4_K_M"
    assert results[0].file_size == 64
