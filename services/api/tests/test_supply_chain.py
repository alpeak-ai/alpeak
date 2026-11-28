"""The repo's own supply-chain guards hold (scripts/check_supply_chain.py, security review
M13/M14): pinned actions, explicit token permissions, verified TLS, secrets via env:,
digest-pinned base images and lockfile installs."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]


def _load():
    spec = importlib.util.spec_from_file_location("check_supply_chain", REPO / "scripts" / "check_supply_chain.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["check_supply_chain"] = mod
    spec.loader.exec_module(mod)
    return mod


sc = _load()


def test_the_repo_passes_its_supply_chain_guards():
    assert sc.main() == []


def test_unpinned_action_missing_permissions_and_insecure_curl_are_caught():
    wf = """on: push
jobs:
  a:
    steps:
      - uses: actions/checkout@v4
      - uses: ./local-action
      - run: curl -k https://coolify
      - name: x
        run: |
          echo "${{ secrets.TOKEN }}"
"""
    problems = sc.check_workflow("wf.yml", wf)
    assert any("permissions" in p for p in problems)
    assert any("not pinned" in p and "checkout@v4" in p for p in problems)
    assert not any("local-action" in p for p in problems)
    assert any("TLS verification" in p for p in problems)
    assert any("secret interpolated" in p for p in problems)


def test_secrets_in_env_and_pinned_actions_pass():
    wf = """on: push
permissions:
  contents: read
jobs:
  a:
    steps:
      - uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262 # v4.4.0
      - name: x
        env:
          TOKEN: ${{ secrets.TOKEN }}
        run: curl --fail -H "Authorization: Bearer $TOKEN" https://coolify
"""
    assert sc.check_workflow("wf.yml", wf) == []


def test_floating_base_images_and_unlocked_installs_are_caught():
    df = """FROM python:3.12-slim
RUN pip install ".[llm]"
FROM node:22-alpine@sha256:abc AS build
RUN npm ci || npm install
FROM build
"""
    problems = sc.check_dockerfile("Dockerfile", df)
    assert any("python:3.12-slim" in p for p in problems)
    assert not any("node:22-alpine" in p for p in problems)
    assert not any("FROM build" in p or ": build" in p for p in problems)
    assert any("npm ci" in p for p in problems)
    assert any("pip install" in p for p in problems)
