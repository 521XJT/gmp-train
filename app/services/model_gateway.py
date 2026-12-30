# -*- coding: utf-8 -*-
"""多供应商模型接入：DeepSeek / 华为云 MaaS / 自定义 OpenAI 兼容。

约束：
- 默认不启用；未配置 Key 或调用失败时，业务侧自动回退本地规则；
- Key 只存本地 data/model_config.json，不入库、不写日志、不回显明文；
- 统一走 OpenAI 兼容的 /chat/completions 协议。
"""
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional

from ..config import DATA_DIR

PRESETS: List[Dict] = [
    {
        "id": "deepseek",
        "name": "DeepSeek 官方",
        "auth": "bearer",
        "base_url": "https://api.deepseek.com/v1/chat/completions",
        "model": "deepseek-chat",
        "models": ["deepseek-chat", "deepseek-reasoner"],
        "note": "OpenAI 兼容；模型可选 deepseek-chat / deepseek-reasoner。",
    },
    {
        "id": "huawei_maas",
        "name": "华为云 ModelArts Studio",
        "auth": "bearer",
        "base_url": "",
        "model": "",
        "models": ["pangu", "deepseek-r1", "deepseek-v3"],
        "note": "华为云 MaaS / 盘古 / DeepSeek，OpenAI 兼容；服务地址与模型名以控制台为准。",
    },
    {
        "id": "custom",
        "name": "自定义 OpenAI 兼容",
        "auth": "bearer",
        "base_url": "",
        "model": "",
        "models": [],
        "note": "任意兼容 /chat/completions 的服务；也可通过 GMP_LLM_* 环境变量预置。",
    },
]
IDS = [p["id"] for p in PRESETS]


def _config_path() -> Path:
    return Path(os.environ.get("GMP_MODEL_CONFIG", str(DATA_DIR / "model_config.json")))


def _load() -> Dict:
    p = _config_path()
    if not p.exists():
        return {"active": "", "providers": {}}
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return {"active": "", "providers": {}}
        raw.setdefault("providers", {})
        return raw
    except Exception:
        return {"active": "", "providers": {}}


def _save(raw: Dict) -> None:
    p = _config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)
    try:
        os.chmod(p, 0o600)
    except Exception:
        pass


def _mask(key: str) -> str:
    if not key:
        return ""
    return "****" + key[-4:] if len(key) > 4 else "****"


def _env_fallback() -> Dict:
    key = os.environ.get("GMP_LLM_KEY", "")
    if not key:
        return {}
    return {
        "base_url": os.environ.get("GMP_LLM_URL", "https://api.openai.com/v1/chat/completions"),
        "model": os.environ.get("GMP_LLM_MODEL", "gpt-4o-mini"),
        "api_key": key,
        "from_env": True,
    }


def list_providers() -> Dict:
    raw = _load()
    saved = raw.get("providers", {})
    env = _env_fallback()
    out = []
    for p in PRESETS:
        item = {k: p.get(k) for k in ("id", "name", "auth", "note", "models")}
        s = dict(saved.get(p["id"], {}))
        if p["id"] == "custom" and not s and env:
            s = dict(env)
        item["base_url"] = s.get("base_url", p.get("base_url", ""))
        item["model"] = s.get("model", p.get("model", ""))
        key = s.get("api_key", "")
        item["has_key"] = bool(key)
        item["key_masked"] = _mask(key)
        item["configured"] = bool(item["base_url"] and item["model"] and key)
        out.append(item)
    active = raw.get("active") or ("custom" if env else "")
    return {"active": active, "providers": out}


def resolve(provider_id: Optional[str] = None) -> Dict:
    pid = provider_id or list_providers()["active"]
    preset = next((p for p in PRESETS if p["id"] == pid), None)
    if not preset:
        return {}
    saved = dict(_load().get("providers", {}).get(pid, {}))
    if pid == "custom" and not saved:
        saved = dict(_env_fallback())
    return {
        "id": pid,
        "name": preset["name"],
        "base_url": saved.get("base_url", preset.get("base_url", "")),
        "model": saved.get("model", preset.get("model", "")),
        "api_key": saved.get("api_key", ""),
    }


def active_ready() -> bool:
    state = list_providers()
    pid = state["active"]
    if not pid:
        return False
    return any(p["id"] == pid and p["configured"] for p in state["providers"])


def save_provider(provider_id: str, base_url: str, model: str, api_key: Optional[str] = None) -> Dict:
    if provider_id not in IDS:
        raise ValueError("未知的模型供应商")
    raw = _load()
    prov = raw.setdefault("providers", {})
    cur = dict(prov.get(provider_id, {}))
    cur["base_url"] = (base_url or "").strip()
    cur["model"] = (model or "").strip()
    if api_key:
        cur["api_key"] = api_key.strip()
    prov[provider_id] = cur
    raw["active"] = raw.get("active") or provider_id
    _save(raw)
    return list_providers()


def set_active(provider_id: str) -> Dict:
    if provider_id not in IDS:
        raise ValueError("未知的模型供应商")
    raw = _load()
    raw["active"] = provider_id
    _save(raw)
    return list_providers()


def chat(messages: List[Dict], provider_id: Optional[str] = None, temperature: float = 0.0,
         max_tokens: int = 512, timeout: int = 30) -> Dict:
    cfg = resolve(provider_id)
    if not cfg or not cfg.get("base_url") or not cfg.get("api_key") or not cfg.get("model"):
        return {"ok": False, "error": "未配置模型地址、模型名或 API Key"}
    payload = {"model": cfg["model"], "messages": messages, "temperature": temperature,
               "max_tokens": max_tokens}
    req = urllib.request.Request(
        cfg["base_url"],
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + cfg["api_key"]},
    )
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        text = (data.get("choices") or [{}])[0].get("message", {}).get("content", "") or ""
        return {"ok": True, "text": text, "model": cfg["model"],
                "elapsed_ms": int((time.time() - t0) * 1000)}
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", "ignore")[:200]
        except Exception:
            pass
        return {"ok": False, "error": "HTTP %s: %s" % (exc.code, body),
                "elapsed_ms": int((time.time() - t0) * 1000)}
    except Exception as exc:
        return {"ok": False, "error": "连接失败：%s" % type(exc).__name__,
                "elapsed_ms": int((time.time() - t0) * 1000)}


def test_provider(provider_id: Optional[str] = None) -> Dict:
    pid = provider_id or list_providers()["active"]
    res = chat([{"role": "user", "content": "只回复：OK"}], provider_id=pid, max_tokens=16, timeout=20)
    res["provider"] = pid
    return res