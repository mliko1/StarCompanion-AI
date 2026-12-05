# -*- coding: utf-8 -*-
"""接口路由包：训练控制 / 摄像头 / 报告。"""


def owner_of(x_user):
    """从 X-User 请求头解析当前账号（演示版账号体系，默认 demo）。

    前端登录信息保存在 localStorage，每次请求带上 X-User，
    后端据此隔离 child_profile / training_session 等业务数据。"""
    return (x_user or "demo").strip() or "demo"
