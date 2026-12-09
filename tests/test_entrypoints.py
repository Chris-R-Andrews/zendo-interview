"""Every module imports cleanly, including the runnable entrypoints no test drives."""
from __future__ import annotations

import importlib
import pkgutil

import pytest

import api
import jobs
import simulator

MODULES = [
    module.name
    for package in (api, jobs, simulator)
    for module in pkgutil.walk_packages(package.__path__, f"{package.__name__}.")
]


@pytest.mark.parametrize("module", MODULES)
def test_module_imports(module):
    importlib.import_module(module)
