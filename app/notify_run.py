#!/usr/bin/env python3
"""运行 run.py，失败时用 Server酱³ 推送通知。

- 成功（退出码 0 且所有目标 success）不推送，避免每天一条噪音。
- 失败或部分失败时，先清掉当天 `history.json` 里状态不是 success 的占位，
  再按 RUN_RETRIES / RUN_RETRY_DELAY_SECONDS 重试；全部用完才推送。
- 推送正文只包含脱敏后的日志别名（`好友NN`），不含 Cookie、SendKey 或真实昵称。
- 只用标准库，镜像不需要装新依赖。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

def _project_root() -> Path:
    """定位项目根目录（含 run.py 的那层）。

    仓库里本文件在 `app/notify_run.py`，镜像里 `COPY . /app` 之后是
    `/app/app/notify_run.py`；但手工部署时也可能被放到 `/app/notify_run.py`。
    所以两层都试一次，实在找不到就退回 `/app`（镜像的 WORKDIR）。
    """
    here = Path(__file__).resolve().parent
    for candidate in (here, here.parent):
        if (candidate / "run.py").is_file():
            return candidate
    return Path("/app")


ROOT_DIR = _project_root()
APP_DIR = ROOT_DIR / "app"

RUN_SCRIPT = Path(os.environ.get("RUN_SCRIPT") or ROOT_DIR / "run.py")
ARTIFACTS_DIR = Path(os.environ.get("ARTIFACTS_DIR") or ROOT_DIR / "artifacts")
RESULT_PATH = Path(os.environ.get("RESULT_PATH") or ARTIFACTS_DIR / "result.json")
HISTORY_PATH = Path(os.environ.get("HISTORY_PATH") or ARTIFACTS_DIR / "history.json")
LOG_PATH = Path(os.environ.get("LOG_PATH") or ARTIFACTS_DIR / "run.log")

SENDKEY = os.environ.get("SERVERCHAN3_SENDKEY", "").strip()


def _positive_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        log(f"{name}={raw!r} 不是整数，按 {default} 处理")
        return default
    return value if value >= 0 else default


RETRIES = _positive_int("RUN_RETRIES", 0)
RETRY_DELAY_SECONDS = _positive_int("RUN_RETRY_DELAY_SECONDS", 900)
NOTIFY_ON_SUCCESS = os.environ.get("NOTIFY_ON_SUCCESS", "").lower() in ("1", "true", "yes")


def log(message: str) -> None:
    print(f"[notify_run] {message}", flush=True)


def sc3_endpoint(sendkey: str) -> str | None:
    """Server酱³ 端点：https://{uid}.push.ft07.com/send/{sendkey}.send。

    SendKey 形如 `sctp{uid}t...`，uid 直接从 key 里取；不符合格式时返回 None，
    交给调用方视为「未配置通知」而不是抛异常。
    """
    match = re.match(r"^sctp(\d+)t", sendkey.strip())
    if not match:
        return None
    return f"https://{match.group(1)}.push.ft07.com/send/{sendkey.strip()}.send"


def push(title: str, desp: str) -> bool:
    if not SENDKEY:
        log("未配置 SERVERCHAN3_SENDKEY，跳过推送")
        return False
    endpoint = sc3_endpoint(SENDKEY)
    if not endpoint:
        log("SERVERCHAN3_SENDKEY 不是 Server酱³ 的 sctp 格式，跳过推送")
        return False
    body = urllib.parse.urlencode({"title": title[:100], "desp": desp}).encode("utf-8")
    request = urllib.request.Request(
        endpoint,
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded;charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            payload = response.read().decode("utf-8", "replace")
        log(f"推送返回: {payload[:200]}")
        return '"code":0' in payload.replace(" ", "")
    except Exception as exc:  # 通知失败不能影响主任务结果
        log(f"推送失败: {exc}")
        return False


def load_result() -> dict | None:
    try:
        with open(RESULT_PATH, encoding="utf-8") as handle:
            value = json.load(handle)
        return value if isinstance(value, dict) else None
    except Exception:
        return None


def result_rows(result: dict | None) -> list[dict]:
    rows = (result or {}).get("results")
    return rows if isinstance(rows, list) else []


def is_success(exit_code: int, result: dict | None) -> bool:
    rows = result_rows(result)
    return exit_code == 0 and bool(rows) and all(row.get("status") == "success" for row in rows)


def last_log_lines(count: int = 6) -> str:
    try:
        with open(LOG_PATH, encoding="utf-8", errors="replace") as handle:
            lines = handle.readlines()
    except OSError:
        return ""
    return "".join(line for line in lines[-count:] if line.strip()).strip()


def build_report(
    exit_code: int,
    result: dict | None,
    attempt: int,
    attempts: int,
    now: str | None = None,
) -> tuple[str, str]:
    task_id = (result or {}).get("task_id") or "daily-streak"
    rows = result_rows(result)
    ok = [row for row in rows if row.get("status") == "success"]
    bad = [row for row in rows if row.get("status") != "success"]

    title = f"抖音续火失败 {len(bad)}/{len(rows)}" if rows else "抖音续火失败：任务没跑起来"
    lines = [
        f"**任务**：{task_id}",
        f"**结果**：成功 {len(ok)} / 失败 {len(bad)} / 退出码 {exit_code}",
        f"**尝试**：第 {attempt}/{attempts} 次",
        f"**时间**：{now or time.strftime('%Y-%m-%d %H:%M:%S')}",
    ]
    if bad:
        lines += ["", "**失败明细**"]
        for row in bad[:10]:
            error = " ".join(str(row.get("error") or "未知错误").split())
            lines.append(f"- {row.get('target', '?')}：{error[:120]}")
        if len(bad) > 10:
            lines.append(f"- ……其余 {len(bad) - 10} 个略")
    if not rows:
        tail = last_log_lines()
        if tail:
            lines += ["", "**日志尾部**", "```", *tail.splitlines()[-6:], "```"]
    return title, "\n".join(lines)


def clear_failed_placeholders(task_id: str, today: str | None = None) -> int:
    """删除当天状态不是 success 的历史占位，让重试能重新发送。

    失败那轮会先写入 status=unknown 的占位再发送，不清理的话 `prevent_duplicates`
    会把它们当成已处理直接跳过，重试等于空转。成功的条目保留，所以重试只会补发
    真正失败的那些人。
    """
    day = today or time.strftime("%Y-%m-%d")
    try:
        with open(HISTORY_PATH, encoding="utf-8") as handle:
            entries = json.load(handle)
    except Exception:
        return 0
    if not isinstance(entries, dict):
        return 0
    prefix = f"{task_id}:{day}:"
    doomed = [
        key
        for key, value in entries.items()
        if key.startswith(prefix) and (value or {}).get("status") != "success"
    ]
    if not doomed:
        return 0
    for key in doomed:
        entries.pop(key, None)
    try:
        temporary = HISTORY_PATH.with_suffix(HISTORY_PATH.suffix + ".tmp")
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump(entries, handle, ensure_ascii=False, indent=2)
        os.replace(temporary, HISTORY_PATH)
    except Exception as exc:
        log(f"清理失败占位出错: {exc}")
        return 0
    log(f"已清理 {len(doomed)} 条失败占位，重试会重新发送")
    return len(doomed)


def run_once() -> tuple[int, dict | None]:
    before = RESULT_PATH.stat().st_mtime if RESULT_PATH.exists() else 0.0
    exit_code = subprocess.call([sys.executable, str(RUN_SCRIPT)])
    fresh = RESULT_PATH.exists() and RESULT_PATH.stat().st_mtime > before
    return exit_code, (load_result() if fresh else None)


def main() -> int:
    if not RUN_SCRIPT.is_file():
        # 路径算错时没必要重试三轮再报错，直接说清楚是配置问题。
        log(f"找不到 {RUN_SCRIPT}，任务无法启动")
        push(
            "抖音续火失败：找不到 run.py",
            "\n".join([
                f"**RUN_SCRIPT**：{RUN_SCRIPT}",
                f"**时间**：{time.strftime('%Y-%m-%d %H:%M:%S')}",
                "",
                "多半是部署时脚本放错目录或 RUN_SCRIPT 环境变量写错。",
            ]),
        )
        return 2

    attempts = RETRIES + 1
    exit_code = 0
    result: dict | None = None
    for attempt in range(1, attempts + 1):
        log(f"开始第 {attempt}/{attempts} 次执行")
        exit_code, result = run_once()
        rows = result_rows(result)
        failed = [row for row in rows if row.get("status") != "success"]
        log(f"第 {attempt} 次结束：退出码 {exit_code}，目标 {len(rows)}，失败 {len(failed)}")
        if is_success(exit_code, result):
            if NOTIFY_ON_SUCCESS:
                push("抖音续火成功", build_report(exit_code, result, attempt, attempts)[1])
            return 0
        if attempt < attempts:
            clear_failed_placeholders((result or {}).get("task_id") or "daily-streak")
            log(f"{RETRY_DELAY_SECONDS} 秒后重试")
            time.sleep(RETRY_DELAY_SECONDS)

    push(*build_report(exit_code, result, attempts, attempts))
    return exit_code or 1


if __name__ == "__main__":
    sys.exit(main())
