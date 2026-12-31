"""Entry point for the packaged sidecar."""
import runpy

import companion.api  # noqa: F401  (tells PyInstaller what to include)

runpy.run_module("companion.__main__", run_name="__main__")
