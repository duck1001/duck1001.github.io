#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
deploy_github.py — 用 GITHUB_TOKEN 一键把 sileo-repo 发布到 GitHub Pages：
  1. 读取 /user 确认账号
  2. 创建（或复用）public 仓库
  3. 写回 repo.config.json / tweak control 的维护者、homepage、base_url 并 commit
  4. push main
  5. 开启 Pages（build_type=workflow）
  6. 触发 Build Sileo Repo 工作流并等待部署结束
  7. 验证 https://<user>.github.io/<repo>/Release 可访问

用法: GITHUB_TOKEN=xxx python3 scripts/deploy_github.py [repo-name]
默认仓库名: sileo-repo
"""
from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
API = "https://api.github.com"


def api(method: str, path: str, token: str, body=None, ok=(200, 201, 204)):
    url = path if path.startswith("http") else API + path
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    req.add_header("User-Agent", "sileo-repo-deployer")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            payload = json.loads(raw)
        except Exception:
            payload = {"message": raw.decode("utf-8", "replace")}
        if e.code in ok:
            return e.code, payload
        print(f"[api] {method} {path} -> {e.code}: {payload.get('message')}", file=sys.stderr)
        return e.code, payload


def git(*args, env=None, check=True):
    full_env = os.environ.copy()
    if env:
        full_env.update(env)
    proc = subprocess.run(["git", *args], cwd=ROOT, env=full_env,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    out = proc.stdout.decode("utf-8", "replace")
    if check and proc.returncode != 0:
        raise SystemExit(f"git {' '.join(args)} 失败:\n{out}")
    return out.strip()


def main() -> int:
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not token:
        print("缺少 GITHUB_TOKEN", file=sys.stderr)
        return 2
    repo = sys.argv[1] if len(sys.argv) > 1 else "sileo-repo"

    code, me = api("GET", "/user", token)
    if code != 200:
        print("GITHUB_TOKEN 无效或没有 /user 权限", file=sys.stderr)
        return 1
    login = me["login"]
    print(f"账号: {login}")

    code, existing = api("GET", f"/repos/{login}/{repo}", token, ok=(200, 404))
    if code == 404:
        code, created = api("POST", "/user/repos", token, {
            "name": repo,
            "private": False,
            "description": "Sileo / APT repo hosted on GitHub Pages",
        })
        if code != 201:
            return 1
        print(f"已创建仓库: https://github.com/{login}/{repo}")
    else:
        print(f"复用已有仓库: https://github.com/{login}/{repo}")

    if repo.lower() == f"{login}.github.io".lower():
        base_url = f"https://{login}.github.io"
    else:
        base_url = f"https://{login}.github.io/{repo}"
    cfg_path = ROOT / "repo.config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["maintainer"] = f"{login} <{login}@users.noreply.github.com>"
    cfg["homepage"] = f"https://github.com/{login}/{repo}"
    cfg["base_url"] = base_url
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    ctl = ROOT / "tweak" / "HelloTweak" / "control"
    if ctl.exists():
        txt = ctl.read_text(encoding="utf-8")
        txt = txt.replace("Maintainer: Your Name <you@example.com>",
                          f"Maintainer: {login} <{login}@users.noreply.github.com>")
        txt = txt.replace("Author: Your Name <you@example.com>",
                          f"Author: {login} <{login}@users.noreply.github.com>")
        ctl.write_text(txt, encoding="utf-8")

    git("config", "user.name", login)
    git("config", "user.email", f"{login}@users.noreply.github.com")
    git("add", "-A")
    st = git("status", "--porcelain")
    if st:
        git("commit", "-m", "chore: configure repo for GitHub Pages")
    else:
        print("配置无变化，跳过 commit")

    remote = git("remote", check=False).splitlines()
    if "origin" in remote:
        git("remote", "set-url", "origin", f"https://github.com/{login}/{repo}.git")
    else:
        git("remote", "add", "origin", f"https://github.com/{login}/{repo}.git")

    with tempfile.NamedTemporaryFile("w", suffix=".sh", delete=False) as f:
        f.write('#!/bin/sh\ncase "$1" in *Username*) echo "x-access-token";; *) printf "%s" "$GITHUB_TOKEN";; esac\n')
        askpass = f.name
    os.chmod(askpass, stat.S_IRWXU)
    try:
        out = git("push", "-u", "origin", "main",
                  env={"GIT_ASKPASS": askpass, "GIT_TERMINAL_PROMPT": "0"})
        print("push 完成")
    finally:
        os.unlink(askpass)

    # 开启 Pages：build_type=workflow
    body = {"build_type": "workflow"}
    code, _ = api("POST", f"/repos/{login}/{repo}/pages", token, body, ok=(201, 409, 422))
    if code != 201:
        code, _ = api("PUT", f"/repos/{login}/{repo}/pages", token, body, ok=(200, 204))
    print(f"Pages 设置: HTTP {code}")

    # 触发工作流
    code, _ = api("POST", f"/repos/{login}/{repo}/actions/workflows/pages.yml/dispatches",
                  token, {"ref": "main"}, ok=(204, 200))
    print(f"触发工作流: HTTP {code}")

    # 轮询本次 workflow_dispatch 触发的运行（push 触发的那个可能被 concurrency 取消）
    deadline = time.time() + 15 * 60
    while time.time() < deadline:
        code, runs = api("GET", f"/repos/{login}/{repo}/actions/workflows/pages.yml/runs?per_page=10&event=workflow_dispatch",
                         token, ok=(200,))
        if code == 200 and runs.get("workflow_runs"):
            r = runs["workflow_runs"][0]
            print(f"  run #{r['run_number']}: {r['status']} / {r['conclusion']}")
            if r["status"] == "completed":
                if r["conclusion"] != "success":
                    print(f"工作流失败: {r['html_url']}", file=sys.stderr)
                    return 1
                print(f"工作流成功: {r['html_url']}")
                break
        time.sleep(10)
    else:
        print("等待工作流超时", file=sys.stderr)
        return 1

    # 验证站点
    ok = False
    for _ in range(30):
        try:
            req = urllib.request.Request(f"{base_url}/Release", method="HEAD",
                                         headers={"User-Agent": "sileo-repo-deployer"})
            with urllib.request.urlopen(req, timeout=15) as r:
                if r.status == 200:
                    ok = True
                    break
        except Exception:
            time.sleep(5)
    print("站点验证:", "OK" if ok else "尚未生效（GitHub Pages 首次部署有时要 1-3 分钟）")
    print()
    print(f"落地页:      {base_url}/")
    print(f"在 Sileo 添加: sileo://source/{base_url}/")
    return 0 if ok else 3


if __name__ == "__main__":
    raise SystemExit(main())
