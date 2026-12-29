#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""告警通知子包

对外只暴露 :class:`AlertNotifier` 与构造负载的辅助函数；webhook / email 的
安全约束（https-only、证书校验、日志脱敏）集中在 :mod:`.notifier` 里。
"""

from .notifier import (
    EVENT_DEVICE_OFFLINE,
    EVENT_DEVICE_ONLINE,
    EVENT_NEW_DEVICE,
    AlertNotifier,
    EmailNotifier,
    WebhookNotifier,
    build_alert_payload,
    redact_url,
    validate_webhook_url,
)

__all__ = [
    "AlertNotifier",
    "WebhookNotifier",
    "EmailNotifier",
    "build_alert_payload",
    "validate_webhook_url",
    "redact_url",
    "EVENT_NEW_DEVICE",
    "EVENT_DEVICE_ONLINE",
    "EVENT_DEVICE_OFFLINE",
]
