"""Shared pytest helpers. ALL data here is SYNTHETIC; tests never touch the real ~/.claude."""
import json, os, sys, shutil
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
FIX = Path(__file__).parent / "fixtures"
WIN = sys.platform.startswith("win")
POSIX_ONLY = pytest.mark.skipif(WIN, reason="POSIX permissions / symlinks / shebang scripts")
LINUX_ONLY = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc, /sys (Linux collectors)")
REAL_CLAUDE = Path(os.path.expanduser("~/.claude")).resolve()

from ccc.config import load_settings, REPO_ROOT  # noqa: E402
from ccc.ingest import Ingestor  # noqa: E402
from ccc.pricing import Pricing  # noqa: E402


def assistant(msg_id, model="claude-sonnet-5-5", ts="2026-11-20T10:00:00.000Z", session="sess-1", inp=10, out=5,
              cr=0, cw5=0, cw1=0, cw_total=None, thinking=None, agent=None, side=False, cwd="/srv/synthetic/proj",
              uuid=None, request_id=None, usage_extra=None, usage=None):
    u = {"input_tokens": inp, "output_tokens": out, "cache_read_input_tokens": cr,
         "cache_creation_input_tokens": cw5 + cw1 if cw_total is None else cw_total,
         "cache_creation": {"ephemeral_5m_input_tokens": cw5, "ephemeral_1h_input_tokens": cw1}}
    if thinking is not None: u["output_tokens_details"] = {"thinking_tokens": thinking}
    if usage_extra: u.update(usage_extra)
    if usage is not None: u = usage
    d = {"type": "assistant", "sessionId": session, "timestamp": ts, "cwd": cwd, "uuid": uuid or f"uuid-{msg_id}-{ts}",
         "requestId": request_id or f"req_{msg_id}", "isSidechain": side,
         "message": {"id": msg_id, "model": model, "content": [{"type": "text", "text": "SYNTHETIC"}], "usage": u}}
    if agent: d["agentId"] = agent
    return d


def line(d) -> str:
    return json.dumps(d) + "\n"


def write_lines(path: Path, recs, mode="w"):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, mode) as f:
        for r in recs:
            f.write(r if isinstance(r, str) else line(r))
    return path


class Env:
    def __init__(self, tmp: Path, tz="UTC", **over):
        self.tmp = tmp
        self.claude = tmp / "claude"
        self.proj = self.claude / "projects" / "-home-synthetic-proj"
        self.proj.mkdir(parents=True)
        (self.claude / "sessions").mkdir()
        self.settings = load_settings(REPO_ROOT, {"claude_dir": str(self.claude), "data_dir": tmp / "data", "timezone": tz,
                                                  "port": 8765, "frontend_dist": tmp / "dist", "config_path": tmp / "settings.json", **over})
        assert REAL_CLAUDE not in Path(self.settings.claude_dir).resolve().parents and Path(self.settings.claude_dir).resolve() != REAL_CLAUDE
        self.pricing = Pricing.load(self.settings.pricing_path)
        self._ing = None

    @property
    def ing(self) -> Ingestor:
        if self._ing is None: self._ing = Ingestor(self.settings, self.pricing)
        return self._ing

    def file(self, name="s1.jsonl", sub=None) -> Path:
        return (self.proj / sub / name) if sub else (self.proj / name)

    def scalar(self, sql, *a):
        return self.ing.conn.execute(sql, a).fetchone()[0]


def link_device(settings, name="Test phone", can_upload=True) -> str:
    """Pair a fake phone straight through the Pairing class (app must already have been created: it runs the migrations)."""
    from ccc.db import connect
    from ccc.pairing import Pairing
    p = Pairing(lambda: connect(settings.db_path))
    tok, dev = p.redeem(p.start()["code"], name)
    if not can_upload: p.set_upload(dev["id"], False)
    return tok


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


@pytest.fixture
def fixtures_dir():
    return FIX


@pytest.fixture(autouse=True)
def _never_real_claude(monkeypatch, tmp_path):
    monkeypatch.setenv("CCC_CLAUDE_DIR", str(tmp_path / "claude-env"))
    monkeypatch.setenv("CCC_DATA_DIR", str(tmp_path / "data-env"))
    monkeypatch.setenv("CCC_CONFIG_DIR", str(tmp_path / "config-env"))
    monkeypatch.delenv("CCC_ANTHROPIC_ADMIN_KEY", raising=False)
