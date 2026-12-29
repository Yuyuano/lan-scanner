#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""设备告警通知（webhook / email）

读取 ``config.yaml`` 的 ``alert`` 段，在 ``--watch`` 定时守护模式下把
"新设备 / 设备上线 / 设备下线" 事件推送出去。

安全约束（比功能更重要）：

- **webhook 必须是 https**：明文 http 会把设备清单与内网结构暴露给链路中间人。
  只有命令行显式 ``--allow-http`` 才放行（本地 httpbin 调试用）。
- **证书校验不可关闭**：不提供任何跳过 TLS 校验的开关。
- **日志脱敏**：只记录 scheme+host，绝不把完整 URL（可能含 token）写进日志。
- 所有网络调用都有超时；失败重试 1 次后放弃，绝不无限重试阻塞扫描循环。
"""

import json
import smtplib
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Union

from ..utils.i18n import t
from ..utils.logger import setup_logger

logger = setup_logger(__name__)

# 单次 HTTP 请求超时（秒）
WEBHOOK_TIMEOUT = 5.0
# 失败重试次数（不含首次尝试）
WEBHOOK_RETRIES = 1
# 重试前的等待时间（秒）
WEBHOOK_RETRY_DELAY = 1.0

# 通知负载与设备记录：结构由 build_alert_payload() 定义
# 支持的事件类型
EVENT_NEW_DEVICE = 'new_device'
EVENT_DEVICE_ONLINE = 'device_online'
EVENT_DEVICE_OFFLINE = 'device_offline'


def redact_url(url: str) -> str:
    """
    脱敏 URL：只保留 scheme://host[:port]/path

    查询串与 userinfo 常含 token / 密码，绝不能写进日志或告警正文。

    Args:
        url: 原始 URL

    Returns:
        str: 已脱敏的 URL；无法解析时返回 ``<invalid-url>``
    """
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        return '<invalid-url>'
    if not parsed.scheme or not parsed.hostname:
        return '<invalid-url>'
    port = f":{parsed.port}" if parsed.port else ''
    return f"{parsed.scheme}://{parsed.hostname}{port}{parsed.path}"


def validate_webhook_url(url: str, allow_http: bool = False) -> str:
    """
    校验 webhook URL 的安全约束

    Args:
        url: 待校验的 URL
        allow_http: 是否允许明文 http（仅调试用）

    Returns:
        str: 校验通过的 URL

    Raises:
        ValueError: 协议不允许、缺少主机名或格式非法
    """
    text = (url or '').strip()
    if not text:
        raise ValueError(t("webhook URL 不能为空", "webhook URL must not be empty"))

    try:
        parsed = urllib.parse.urlsplit(text)
    except ValueError as e:
        raise ValueError(
            t("webhook URL 格式非法: {url}", "Invalid webhook URL: {url}",
              url=redact_url(text))
        ) from e

    if not parsed.hostname:
        raise ValueError(
            t("webhook URL 缺少主机名: {url}", "webhook URL has no host: {url}",
              url=redact_url(text))
        )

    scheme = parsed.scheme.lower()
    if scheme == 'https':
        return text
    if scheme == 'http':
        if allow_http:
            logger.warning(
                t("已允许明文 http webhook（--allow-http）: %s",
                  "Plain http webhook explicitly allowed (--allow-http): %s"),
                redact_url(text),
            )
            return text
        raise ValueError(t(
            "webhook 必须使用 https（如需本地调试请显式加 --allow-http）: {url}",
            "webhook must use https (pass --allow-http for local debugging): {url}",
            url=redact_url(text),
        ))

    raise ValueError(
        t("webhook 仅支持 http/https: {url}", "webhook supports only http/https: {url}",
          url=redact_url(text))
    )


class WebhookNotifier:
    """把告警 POST 到 webhook"""

    def __init__(self, url: str, allow_http: bool = False, method: str = 'POST'):
        """
        初始化 webhook 通知器

        Args:
            url: webhook 地址（必须是 https，除非 allow_http）
            allow_http: 是否允许明文 http
            method: HTTP 方法（仅支持 POST）

        Raises:
            ValueError: URL 不合规
        """
        self.url = validate_webhook_url(url, allow_http=allow_http)
        self.method = (method or 'POST').upper()
        if self.method != 'POST':
            raise ValueError(
                t("webhook 仅支持 POST，当前配置: {method}",
                  "webhook supports POST only, configured: {method}", method=self.method)
            )

    def send(self, payload: Dict[str, Any]) -> bool:
        """
        推送告警负载（失败重试 1 次）

        Args:
            payload: JSON 可序列化的负载

        Returns:
            bool: 是否成功
        """
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        headers = {
            'Content-Type': 'application/json; charset=utf-8',
            'User-Agent': 'LAN-Scanner-Notifier',
        }

        # 证书校验始终开启：不提供 skip-verify 开关
        context = ssl.create_default_context()

        attempts = WEBHOOK_RETRIES + 1
        for attempt in range(1, attempts + 1):
            request = urllib.request.Request(
                self.url, data=body, headers=headers, method=self.method,
            )
            try:
                with urllib.request.urlopen(request, timeout=WEBHOOK_TIMEOUT,
                                            context=context) as response:
                    status = getattr(response, 'status', 200)
                    if 200 <= status < 300:
                        logger.info(
                            t("webhook 告警已发送: %s（HTTP %s）",
                              "webhook alert delivered: %s (HTTP %s)"),
                            redact_url(self.url), status,
                        )
                        return True
                    logger.warning(
                        t("webhook 返回异常状态 %s: %s",
                          "webhook returned unexpected status %s: %s"),
                        status, redact_url(self.url),
                    )
            except (urllib.error.URLError, urllib.error.HTTPError, OSError, ValueError) as e:
                # 只记录脱敏 URL 与异常类型，避免把 token 打进日志
                logger.warning(
                    t("webhook 发送失败（第 %d/%d 次）%s: %s",
                      "webhook delivery failed (%d/%d) %s: %s"),
                    attempt, attempts, redact_url(self.url), type(e).__name__,
                )

            if attempt < attempts:
                time.sleep(WEBHOOK_RETRY_DELAY)

        logger.error(
            t("webhook 告警最终失败，已放弃: %s",
              "webhook alert gave up after retries: %s"),
            redact_url(self.url),
        )
        return False


class EmailNotifier:
    """通过 SMTP 发送告警邮件"""

    def __init__(self, config: Dict[str, Any]):
        """
        初始化邮件通知器

        Args:
            config: ``alert.email`` 配置段
        """
        self.host = (config.get('smtp_host') or '').strip()
        self.port = int(config.get('smtp_port') or 587)
        self.username = (config.get('username') or '').strip()
        self.password = config.get('password') or ''
        self.from_addr = (config.get('from_addr') or self.username).strip()
        self.to_addr = (config.get('to_addr') or '').strip()

    @property
    def is_configured(self) -> bool:
        """配置是否足够发信"""
        return bool(self.host and self.from_addr and self.to_addr)

    def send(self, subject: str, body: str) -> bool:
        """
        发送一封纯文本告警邮件

        Args:
            subject: 主题
            body: 正文

        Returns:
            bool: 是否成功
        """
        if not self.is_configured:
            logger.warning(
                t("邮件告警配置不完整（需要 smtp_host / from_addr / to_addr）",
                  "Email alert is incompletely configured "
                  "(needs smtp_host / from_addr / to_addr)")
            )
            return False

        message = (
            f"From: {self.from_addr}\r\n"
            f"To: {self.to_addr}\r\n"
            f"Subject: {subject}\r\n"
            "MIME-Version: 1.0\r\n"
            "Content-Type: text/plain; charset=utf-8\r\n"
            "\r\n"
            f"{body}\r\n"
        )

        context = ssl.create_default_context()
        try:
            # 587 通常配合 STARTTLS；465 走隐式 SSL
            client: Union[smtplib.SMTP_SSL, smtplib.SMTP]
            if self.port == 465:
                client = smtplib.SMTP_SSL(self.host, self.port,
                                          timeout=WEBHOOK_TIMEOUT, context=context)
            else:
                client = smtplib.SMTP(self.host, self.port,
                                      timeout=WEBHOOK_TIMEOUT)
            with client as smtp:
                smtp.ehlo()
                if self.port != 465:
                    smtp.starttls(context=context)
                    smtp.ehlo()
                if self.username:
                    smtp.login(self.username, self.password)
                smtp.sendmail(self.from_addr, [self.to_addr], message.encode('utf-8'))
            logger.info(t("邮件告警已发送至 %s", "Email alert sent to %s"), self.to_addr)
            return True
        except (smtplib.SMTPException, OSError, ValueError) as e:
            logger.error(t("邮件告警发送失败: %s", "Email alert failed: %s"), e)
            return False


def build_alert_payload(
    event: str,
    networks: List[str],
    devices: List[Dict[str, Any]],
    run_id: Optional[int] = None,
) -> Dict[str, Any]:
    """
    构造告警负载

    Args:
        event: 事件类型（new_device / device_online / device_offline）
        networks: 本轮扫描的网段
        devices: 事件涉及的设备
        run_id: 关联的扫描轮次

    Returns:
        Dict: 可直接 JSON 序列化的负载
    """
    return {
        'event': event,
        'networks': list(networks),
        'scan_run': run_id,
        'count': len(devices),
        'devices': [
            {
                'ip': device.get('ip', ''),
                'mac': device.get('mac'),
                'hostname': device.get('hostname'),
                'vendor': device.get('vendor'),
                'device_type': device.get('device_type'),
                'open_ports': list(device.get('open_ports') or []),
            }
            for device in devices
        ],
    }


class AlertNotifier:
    """按配置分发告警（webhook / email）"""

    def __init__(self, config: Dict[str, Any], allow_http: bool = False):
        """
        初始化告警分发器

        Args:
            config: ``config.yaml`` 的 ``alert`` 段
            allow_http: 是否允许明文 http webhook

        Raises:
            ValueError: webhook URL 不合规（配置错误应当明确报出，不静默）
        """
        self.config = config or {}
        self.enabled = bool(self.config.get('enabled'))
        self.events = {
            EVENT_NEW_DEVICE: bool(self.config.get('new_device', True)),
            EVENT_DEVICE_ONLINE: bool(self.config.get('device_online', True)),
            EVENT_DEVICE_OFFLINE: bool(self.config.get('device_offline', True)),
        }
        methods = self.config.get('methods') or []
        self.methods = [str(m).strip().lower() for m in methods if str(m).strip()]

        self.webhook: Optional[WebhookNotifier] = None
        self.email: Optional[EmailNotifier] = None

        webhook_cfg = self.config.get('webhook') or {}
        url = (webhook_cfg.get('url') or '').strip()
        if 'webhook' in self.methods and url:
            # 配置里的 URL 不合规时直接抛错：静默失败会让人以为告警在工作
            self.webhook = WebhookNotifier(
                url, allow_http=allow_http,
                method=webhook_cfg.get('method') or 'POST',
            )

        if 'email' in self.methods:
            email_cfg = self.config.get('email') or {}
            notifier = EmailNotifier(email_cfg)
            if notifier.is_configured:
                self.email = notifier

    @property
    def active(self) -> bool:
        """是否真的会发出任何通知"""
        return self.enabled and bool(self.webhook or self.email)

    def should_notify(self, event: str) -> bool:
        """
        该事件类型是否需要通知

        Args:
            event: 事件类型

        Returns:
            bool: True 表示需要
        """
        return self.active and bool(self.events.get(event, True))

    def notify(
        self,
        event: str,
        networks: List[str],
        devices: List[Dict[str, Any]],
        run_id: Optional[int] = None,
    ) -> bool:
        """
        发送一次告警

        Args:
            event: 事件类型
            networks: 本轮扫描的网段
            devices: 事件涉及的设备
            run_id: 关联的扫描轮次

        Returns:
            bool: 是否至少有一个通道成功
        """
        if not devices or not self.should_notify(event):
            return False

        payload = build_alert_payload(event, networks, devices, run_id)
        delivered = False

        if self.webhook is not None:
            delivered |= self.webhook.send(payload)

        if self.email is not None:
            subject = t("LAN Scanner 告警: {event}（{count} 台）",
                        "LAN Scanner alert: {event} ({count} device(s))",
                        event=event, count=len(devices))
            body = json.dumps(payload, ensure_ascii=False, indent=2)
            delivered |= self.email.send(subject, body)

        return delivered
