# -*- coding: utf-8 -*-
"""Headless verification of 10.3: duplicate loaded copy detection on register().

Run via Blender:
    blender --background --factory-startup --python tests/test_duplicate_copy_warning.py
"""

import contextlib
import importlib
import io
import os
import sys
import tempfile
import traceback
import types

import bpy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(ROOT))
PACKAGE = os.path.basename(ROOT)


def test_find_other_loaded_copy_and_register_warning():
    mod = importlib.import_module(PACKAGE)
    try:
        mod.unregister()
    except Exception:
        pass

    # Clean baseline: no other loaded copy
    assert mod._find_other_loaded_copy() is None

    # Namespace module with __file__ = None must be ignored cleanly
    ns_name = "_iuv_test_namespace_pkg"
    ns_mod = types.ModuleType(ns_name)
    ns_mod.__file__ = None
    sys.modules[ns_name] = ns_mod

    with tempfile.TemporaryDirectory(prefix="iuv_dup_copy_") as tmp_dir:
        fake_pkg_dir = os.path.join(tmp_dir, "intelligent_uv_other")
        os.makedirs(fake_pkg_dir, exist_ok=True)
        fake_init = os.path.join(fake_pkg_dir, "__init__.py")
        with open(fake_init, "w", encoding="utf-8") as handle:
            handle.write("# stub\n")

        stub_name = "_iuv_test_other_copy"
        stub = types.ModuleType(stub_name)
        stub.__file__ = fake_init
        stub.bl_info = {"name": mod.bl_info["name"], "version": (0, 40, 0)}
        sys.modules[stub_name] = stub

        buf = io.StringIO()
        try:
            detected = mod._find_other_loaded_copy()
            assert detected == os.path.realpath(fake_pkg_dir), (
                f"Expected {os.path.realpath(fake_pkg_dir)}, got {detected!r}"
            )
            with contextlib.redirect_stdout(buf):
                mod.register()
            out = buf.getvalue()
            assert "WARNING" in out and os.path.realpath(fake_pkg_dir) in out, out
            assert hasattr(bpy.types.Scene, "intelligent_uv_settings")
        finally:
            try:
                mod.unregister()
            except Exception:
                pass
            sys.modules.pop(stub_name, None)
            sys.modules.pop(ns_name, None)

    assert mod._find_other_loaded_copy() is None


def test_register_without_bl_info_native_extension():
    mod = importlib.import_module(PACKAGE)
    try:
        mod.unregister()
    except Exception:
        pass

    saved_bl_info = mod.bl_info
    delattr(mod, "bl_info")
    try:
        assert mod._find_other_loaded_copy() is None
        mod.register()
        assert hasattr(bpy.types.Scene, "intelligent_uv_settings")
    finally:
        try:
            mod.unregister()
        except Exception:
            pass
        mod.bl_info = saved_bl_info


TESTS = [
    test_find_other_loaded_copy_and_register_warning,
    test_register_without_bl_info_native_extension,
]


if __name__ == "__main__":
    passed = failed = 0
    for fn in TESTS:
        try:
            fn()
            passed += 1
            print(f"CHECK {fn.__name__} PASS")
        except Exception as exc:
            failed += 1
            print(f"CHECK {fn.__name__} FAIL {type(exc).__name__}: {exc}")
            traceback.print_exc()
    print(f"RISULTATO passati={passed} falliti={failed} totale={len(TESTS)}")
