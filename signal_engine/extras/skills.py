from __future__ import annotations

import json
import os
import subprocess
import sys

SKILLS = (
    "trader-news", "trader-analyst", "trader-pelosi", "trader-budget",
    "trader-risk", "trader-broker", "trader-entry", "trader-exit",
    "trader-scanner", "trader-timemachine", "trader-alerts",
)

SEARCH_DIRS = (
    os.environ.get("TRADER_SKILLS_DIR"),
    os.path.expanduser("~/.qoder/skills"),
    os.path.expanduser("~/.claude/skills"),
)


class SkillError(RuntimeError):
    pass


def skills_root() -> str:
    for folder in SEARCH_DIRS:
        if folder and os.path.isdir(os.path.join(folder, "trader-news")):
            return folder
    raise SkillError(
        "trader skills nahi mile. TRADER_SKILLS_DIR set karein ya "
        "~/.qoder/skills install karein."
    )


def script_path(skill: str, script: str) -> str:
    path = os.path.join(skills_root(), skill, script)
    if not os.path.isfile(path):
        raise SkillError("%s/%s installed nahi hai" % (skill, script))
    return path


def installed() -> dict:
    try:
        root = skills_root()
    except SkillError:
        return {name: False for name in SKILLS}
    return {name: os.path.isfile(os.path.join(root, name, "SKILL.md"))
            for name in SKILLS}


def run(skill: str, script: str, args, cwd: str = None, timeout: int = 90):
    path = script_path(skill, script)
    command = [sys.executable, path] + [str(item) for item in args]
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    try:
        proc = subprocess.run(
            command, cwd=cwd or os.path.dirname(path), env=env,
            capture_output=True, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise SkillError("%s timed out after %ss" % (skill, timeout))
    return proc.returncode, proc.stdout, proc.stderr


def run_json(skill: str, script: str, args, cwd: str = None,
             timeout: int = 90):
    code, out, err = run(skill, script, args, cwd=cwd, timeout=timeout)
    text = (out or "").strip()
    if not text:
        detail = (err or "").strip().splitlines()
        raise SkillError(detail[-1] if detail else
                         "%s returned no output (exit %s)" % (skill, code))
    try:
        return json.loads(text), code, (err or "").strip()
    except ValueError:
        raise SkillError("%s did not return JSON: %s" % (
            skill, text[:160].replace("\n", " ")))


def workspace(cfg: dict) -> str:
    folder = (cfg.get("extras") or {}).get("workspace") or os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__)))), "data", "trader")
    os.makedirs(folder, exist_ok=True)
    os.makedirs(os.path.join(folder, "state"), exist_ok=True)
    return folder


def trader_config(cfg: dict) -> str:
    """Write the shared trader/config.json (rules + SEC contact), no secrets."""
    folder = workspace(cfg)
    path = os.path.join(folder, "config.json")
    extras = cfg.get("extras") or {}
    agent = (os.environ.get("SEC_USER_AGENT")
             or extras.get("sec_user_agent")
             or "Mufasa Signals mufasatech8@gmail.com")
    payload = {}
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                payload = json.load(fh) or {}
        except (OSError, ValueError):
            payload = {}
    payload["sec_user_agent"] = agent
    trading = cfg.get("trading") or {}
    for key in ("budget", "max_loss_per_trade_usd", "max_position_pct",
                "max_order_usd", "cash_buffer_pct", "flat_by"):
        if key in trading:
            payload.setdefault(key, trading[key])
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2)
        fh.write("\n")
    return path
