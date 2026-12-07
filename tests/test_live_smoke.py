# -*- coding: utf-8 -*-
"""Opt-in live run through the real model. Set OPP_LIVE=1 (and OPENROUTER_API_KEY). Skipped otherwise."""
from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from oppagent.agent import ROOT as _R, _load_env, smoke  # noqa: E402,F401


@pytest.mark.skipif(os.getenv("OPP_LIVE") != "1", reason="set OPP_LIVE=1 to call the real model")
def test_live_smoke():
    _load_env()
    with tempfile.TemporaryDirectory() as tmp:
        assert smoke(["lk-369171"], ROOT / "data" / "profile.json", Path(tmp)) == 0
