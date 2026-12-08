"""
Slack 알림 유틸리티

- send_slack_message: 단순 텍스트 메시지 전송
"""

import os

import requests


def send_slack_message(text: str, webhook_url: str | None = None):
    """
    Slack Incoming Webhook으로 단순 텍스트 메시지 전송
    """
    if webhook_url is None:
        webhook_url = os.getenv("SLACK_WEBHOOK_URL")

    if not webhook_url:
        print("SLACK_WEBHOOK_URL이 설정되어 있지 않습니다. Slack 전송 스킵.")
        return

    try:
        resp = requests.post(webhook_url, json={"text": text}, timeout=5)
        if resp.status_code != 200:
            print(f"Slack 전송 실패: {resp.status_code}, {resp.text}")
    except Exception as e:
        print(f"Slack 전송 중 예외 발생: {e}")

