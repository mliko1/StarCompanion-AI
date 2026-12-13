# -*- coding: utf-8 -*-
"""登录闭环自检：未登录拦截、登录、会话、退出、修改密码、数据隔离。

用法：先启动后端（默认 8001 端口可用环境变量 BASE_URL 覆盖），再运行本脚本。
"""

import http.cookiejar
import json
import os
import time
import urllib.error
import urllib.request

BASE = os.environ.get("BASE_URL", "http://127.0.0.1:8001")
jar = http.cookiejar.CookieJar()
web = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
plain = urllib.request.build_opener()

results = []


def call(opener, method, path, data=None, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Cookie"] = "xb_token=" + token
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(data).encode("utf-8") if data is not None else None,
        headers=headers, method=method)
    try:
        with opener.open(req, timeout=8) as r:
            return r.status, json.loads(r.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8") or "{}")


def check(name, ok, detail=""):
    results.append((name, ok))
    print(("PASS" if ok else "FAIL"), name, detail)


def _new_client():
    """独立的 Cookie 会话（模拟一个独立浏览器/账号）。"""
    j = http.cookiejar.CookieJar()
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(j))


def test_isolation():
    """数据隔离自检：跨账号儿童档案 / 方案 / 改删均不可越权。"""
    print("\n== 数据隔离（水平越权防护）==")
    ts = int(time.time())
    name_a, name_b = f"iso_a_{ts}", f"iso_b_{ts}"

    code, _ = call(plain, "POST", "/api/auth/register",
                   {"username": name_a, "password": "123456"})
    check("隔离测试账号A注册", code == 200, f"status={code}")
    code, _ = call(plain, "POST", "/api/auth/register",
                   {"username": name_b, "password": "123456"})
    check("隔离测试账号B注册", code == 200, f"status={code}")

    ca, cb = _new_client(), _new_client()
    code, _ = call(ca, "POST", "/api/auth/login",
                   {"username": name_a, "password": "123456"})
    check("账号A登录", code == 200, f"status={code}")
    code, _ = call(cb, "POST", "/api/auth/login",
                   {"username": name_b, "password": "123456"})
    check("账号B登录", code == 200, f"status={code}")

    nick = f"隔离儿童A_{ts}"
    code, data = call(ca, "POST", "/api/children", {"nickname": nick})
    child_a = data.get("child", {}).get("id") if data.get("ok") else None
    check("账号A创建儿童档案", code == 200 and child_a is not None,
          f"child_id={child_a}")

    code, data = call(ca, "GET", "/api/children")
    ids_a = [c["id"] for c in data.get("children", [])]
    check("账号A能看到自己的儿童", child_a in ids_a, str(ids_a))

    code, data = call(cb, "POST", "/api/children", {"nickname": nick})
    check("账号B可用相同昵称创建儿童（按账号隔离）",
          code == 200 and data.get("ok"), f"status={code}")

    code, _ = call(ca, "POST", "/api/children", {"nickname": nick})
    check("同账号重复昵称被拒(400)", code == 400, f"status={code}")

    code, data = call(cb, "GET", "/api/children")
    ids_b = [c["id"] for c in data.get("children", [])]
    check("账号B看不到账号A的儿童", child_a not in ids_b, str(ids_b))

    code, _ = call(cb, "GET", f"/api/plan?child_id={child_a}")
    check("账号B越权查方案被拒(404)", code == 404, f"status={code}")

    for path in ("/api/reports/dashboard", "/api/reports/history",
                 "/api/reports/latest_session"):
        code, _ = call(cb, "GET", f"{path}?child_id={child_a}")
        check(f"账号B越权{path}(404)", code == 404, f"status={code}")

    code, data = call(cb, "GET", "/api/reports/history")
    check("账号B默认历史报告不含他人数据",
          code == 200 and all(r.get("child_id") != child_a
                              for r in data.get("reports", [])),
          f"status={code}")

    code, data = call(cb, "GET", "/api/reports/latest_session")
    check("账号B默认最近会话不含他人会话",
          code == 200 and data.get("session_id") is None, str(data))

    code, data = call(cb, "GET", "/api/reports/dashboard")
    check("账号B默认仪表盘可访问", code == 200 and "total" in data,
          f"status={code}")

    code, _ = call(cb, "PUT", f"/api/children/{child_a}",
                   {"nickname": "越权改名"})
    check("账号B越权改档案被拒(404)", code == 404, f"status={code}")

    code, _ = call(cb, "DELETE", f"/api/children/{child_a}")
    check("账号B越权删档案被拒(404)", code == 404, f"status={code}")

    code, _ = call(ca, "GET", f"/api/plan?child_id={child_a}")
    check("账号A正常访问自己的方案", code == 200, f"status={code}")


def main():
    code, _ = call(plain, "GET", "/api/children")
    check("未登录访问业务接口被拦截", code == 401, f"status={code}")

    for path in ("/api/reports/dashboard", "/api/reports/history",
                 "/api/reports/latest_session"):
        code, _ = call(plain, "GET", path)
        check(f"未登录{path}被拦截", code == 401, f"status={code}")

    code, _ = call(web, "POST", "/api/auth/login",
                   {"username": "demo", "password": "wrong"})
    check("错误密码登录失败", code == 401, f"status={code}")

    code, data = call(web, "POST", "/api/auth/login",
                      {"username": "demo", "password": "123456"})
    check("演示账号登录成功", code == 200 and data.get("ok"), f"status={code}")

    code, data = call(web, "GET", "/api/auth/me")
    check("登录态识别", code == 200 and data.get("authenticated"), str(data))

    code, _ = call(web, "GET", "/api/children")
    check("登录后可读业务数据", code == 200, f"status={code}")

    code, _ = call(web, "POST", "/api/auth/logout")
    check("退出登录", code == 200, f"status={code}")

    code, data = call(web, "GET", "/api/auth/me")
    check("退出后无登录态", code == 200 and not data.get("authenticated"), str(data))

    code, _ = call(web, "GET", "/api/children")
    check("退出后业务接口再次拦截", code == 401, f"status={code}")

    # 修改密码：用独立账号避免污染演示账号，验证旧密码失效、新密码可用、旧会话被撤销
    name = f"pwtest_{int(time.time())}"
    old_pwd, new_pwd = "Old@123456", "New@123456"
    pw_jar = http.cookiejar.CookieJar()
    pw_web = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(pw_jar))

    code, data = call(plain, "POST", "/api/auth/register",
                      {"username": name, "password": old_pwd})
    check("改密测试账号注册", code == 200 and data.get("ok"), f"status={code}")

    code, _ = call(plain, "POST", "/api/auth/register",
                   {"username": name, "password": old_pwd})
    check("重复用户名注册被拒(400)", code == 400, f"status={code}")

    code, _ = call(pw_web, "POST", "/api/auth/login",
                   {"username": name, "password": "wrong"})
    check("改密前错误密码登录失败", code == 401, f"status={code}")

    code, data = call(pw_web, "POST", "/api/auth/login",
                      {"username": name, "password": old_pwd})
    check("改密前原密码登录成功", code == 200 and data.get("ok"), f"status={code}")

    code, _ = call(pw_web, "POST", "/api/auth/change-password",
                   {"old_password": "wrong", "new_password": new_pwd})
    check("原密码错误时拒绝改密", code == 400, f"status={code}")

    code, _ = call(pw_web, "POST", "/api/auth/change-password",
                   {"old_password": old_pwd, "new_password": "123"})
    check("新密码过短时拒绝改密", code == 400, f"status={code}")

    code, data = call(pw_web, "POST", "/api/auth/change-password",
                      {"old_password": old_pwd, "new_password": new_pwd})
    check("原密码正确时改密成功", code == 200 and data.get("ok"), f"status={code}")

    code, data = call(pw_web, "GET", "/api/auth/me")
    check("改密后原会话被撤销", code == 200 and not data.get("authenticated"), str(data))

    code, _ = call(plain, "POST", "/api/auth/login",
                   {"username": name, "password": old_pwd})
    check("改密后旧密码登录失败", code == 401, f"status={code}")

    code, data = call(plain, "POST", "/api/auth/login",
                      {"username": name, "password": new_pwd})
    check("改密后新密码登录成功", code == 200 and data.get("ok"), f"status={code}")

    code, data = call(pw_web, "POST", "/api/auth/change-password",
                      {"old_password": new_pwd, "new_password": new_pwd})
    check("改密接口要求登录态", code == 401, f"status={code}")

    test_isolation()

    failed = [name for name, ok in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} 通过")
    if failed:
        print("失败项：", "，".join(failed))
        raise SystemExit(1)


if __name__ == "__main__":
    main()
