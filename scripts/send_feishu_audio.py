#!/usr/bin/env python3
"""
飞书原生语音消息发送脚本。

完整流程：mp3 → opus → 上传飞书 → 发送音频消息

用法: python3 send_feishu_audio.py <mp3文件路径> [文本摘要]

输出格式: OK|<message_id>
错误输出: ERROR|<错误信息>

凭证来源: ~/.alibabacloud/credentials 中的 feishu_app_id 和 feishu_app_secret
接收者配置: ~/.workbuddy/skills/feishu-voice/config.json
"""

import sys
import os
import json
import subprocess
import tempfile
import requests

CREDENTIALS_PATH = os.path.expanduser("~/.alibabacloud/credentials")
CONFIG_PATH = os.path.expanduser("~/.workbuddy/skills/feishu-voice/config.json")
FEISHU_API_BASE = "https://open.feishu.cn/open-apis"


def read_credentials():
    """从凭证文件读取飞书 App ID 和 App Secret"""
    if not os.path.exists(CREDENTIALS_PATH):
        raise FileNotFoundError(f"凭证文件不存在: {CREDENTIALS_PATH}")

    creds = {}
    with open(CREDENTIALS_PATH, "r") as f:
        for line in f:
            line = line.strip()
            if "=" in line and not line.startswith("[") and not line.startswith("#"):
                key, value = line.split("=", 1)
                creds[key.strip()] = value.strip()

    app_id = creds.get("feishu_app_id") or creds.get("app_id")
    app_secret = creds.get("feishu_app_secret") or creds.get("app_secret")

    if not app_id or not app_secret:
        raise ValueError("凭证文件中缺少 feishu_app_id/feishu_app_secret 或 app_id/app_secret")

    return app_id, app_secret


def get_config():
    """读取接收者配置"""
    default_config = {
        "receive_id_type": "chat_id",
        "receive_id": ""
    }
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, "r") as f:
            return json.load(f)
    return default_config


def get_tenant_access_token(app_id, app_secret):
    """获取飞书 tenant_access_token"""
    url = f"{FEISHU_API_BASE}/auth/v3/tenant_access_token/internal"
    resp = requests.post(url, json={
        "app_id": app_id,
        "app_secret": app_secret
    })
    data = resp.json()
    if data.get("code") != 0:
        raise Exception(f"获取 token 失败: {data.get('msg')}")
    return data["tenant_access_token"]


def convert_to_opus(mp3_path):
    """将 mp3 转换为 opus 格式（飞书音频消息要求）"""
    opus_path = tempfile.mktemp(suffix=".opus")
    result = subprocess.run([
        "ffmpeg", "-y", "-i", mp3_path,
        "-c:a", "libopus", "-b:a", "32k",
        opus_path
    ], capture_output=True, text=True)
    if result.returncode != 0:
        raise Exception(f"ffmpeg 转换失败: {result.stderr}")
    if not os.path.exists(opus_path) or os.path.getsize(opus_path) == 0:
        raise Exception("opus 文件生成失败")
    return opus_path


def upload_to_feishu(token, opus_path):
    """上传 opus 文件到飞书，返回 file_key"""
    url = f"{FEISHU_API_BASE}/im/v1/files"
    headers = {"Authorization": f"Bearer {token}"}
    file_name = os.path.basename(opus_path)

    with open(opus_path, "rb") as f:
        files = {"file": (file_name, f, "audio/opus")}
        data = {"file_type": "opus", "file_name": file_name}
        resp = requests.post(url, headers=headers, files=files, data=data)

    resp_data = resp.json()
    if resp_data.get("code") != 0:
        raise Exception(f"上传文件失败: {resp_data.get('msg')}")

    return resp_data["data"]["file_key"]


def send_audio_message(token, receive_id_type, receive_id, file_key):
    """发送音频消息"""
    url = f"{FEISHU_API_BASE}/im/v1/messages?receive_id_type={receive_id_type}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json"
    }
    body = {
        "receive_id": receive_id,
        "msg_type": "audio",
        "content": json.dumps({"file_key": file_key})
    }
    resp = requests.post(url, headers=headers, data=json.dumps(body))
    resp_data = resp.json()
    if resp_data.get("code") != 0:
        raise Exception(f"发送消息失败: {resp_data.get('msg')}")
    return resp_data["data"]["message_id"]


def main():
    if len(sys.argv) < 2:
        print(f"ERROR|用法: {sys.argv[0]} <mp3文件路径> [文本摘要]")
        sys.exit(1)

    mp3_path = sys.argv[1]

    try:
        # 1. 读取凭证
        app_id, app_secret = read_credentials()
        config = get_config()
        receive_id = config.get("receive_id", "")
        receive_id_type = config.get("receive_id_type", "chat_id")

        if not receive_id:
            raise ValueError("未配置 receive_id，请在 config.json 中设置")

        # 2. 获取 token
        token = get_tenant_access_token(app_id, app_secret)

        # 3. mp3 转 opus
        opus_path = convert_to_opus(mp3_path)

        try:
            # 4. 上传到飞书
            file_key = upload_to_feishu(token, opus_path)

            # 5. 发送音频消息
            message_id = send_audio_message(token, receive_id_type, receive_id, file_key)

            print(f"OK|{message_id}")
        finally:
            # 清理临时 opus 文件
            if os.path.exists(opus_path):
                os.remove(opus_path)

    except Exception as e:
        print(f"ERROR|{str(e)}")
        sys.exit(1)


if __name__ == "__main__":
    main()
