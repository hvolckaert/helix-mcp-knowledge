"""Regression checks for the isolated OCR worker's ImageMath restriction."""

import importlib
import sys

import pytest

from helix_mcp_knowledge import ocr_worker

pytestmark = pytest.mark.ocr
MODULES = ("PIL.ImageMath", "PIL._imagingmath")


def test_guard_rejects_both_imports(monkeypatch):
    for name in MODULES:
        monkeypatch.setitem(sys.modules, name, None)
        del sys.modules[name]
    ocr_worker._block_image_math()
    ocr_worker._block_image_math()
    for name in MODULES:
        with pytest.raises(ModuleNotFoundError, match="None in sys"):
            importlib.import_module(name)


@pytest.mark.parametrize("name", MODULES)
@pytest.mark.parametrize("entry", ["self_test", "extract"])
def test_worker_rejects_preloaded_modules_before_ocr(monkeypatch, tmp_path, name, entry):
    for module in MODULES:
        monkeypatch.setitem(sys.modules, module, None)
    monkeypatch.setitem(sys.modules, name, object())
    with pytest.raises(RuntimeError, match="already loaded"):
        if entry == "self_test":
            ocr_worker.self_test()
        else:
            ocr_worker.extract(tmp_path / "unused.pdf", [1], 200, 0.5)
