#!/usr/bin/env python3
"""
飞书语音一体化发送脚本（纯标准库版，零第三方依赖）。

完整流程：文本 → TTS(mp3) → 上传飞书 → 并行发送文字+音频消息
目标延迟：< 2秒（中文 macOS say）

用法: python3 feishu_voice.py "要转语音的文本" [语言代码] [--cloud]
       --cloud: 强制使用阿里云 CosyVoice（绕过 macOS say）

输出: OK|<message_id>
错误: ERROR|<错误信息>
"""

import sys
import os
import json
import subprocess
import tempfile
import time
import re
import threading
import urllib.request
import urllib.parse
import http.client
import ssl

CREDENTIALS_PATH = os.path.expanduser("~/.alibabacloud/credentials")
CONFIG_PATH = os.path.expanduser("~/.workbuddy/skills/feishu-voice/config.json")
ENV_TTS_PATH = os.path.join(os.path.dirname(__file__), "../.env.tts")
TOKEN_CACHE_PATH = os.path.join(tempfile.gettempdir(), ".feishu_token_cache")

MACOS_VOICES = {
    "zh": "Ting-Ting", "en": "Samantha", "ja": "Kyoko",
    "ko": "Yuna", "fr": "Aurelie", "de": "Anna", "es": "Paulina",
    "pt": "Luciana", "ru": "Milena", "it": "Alice",
}


def read_credentials():
    creds = {}
    with open(CREDENTIALS_PATH, "r") as f:
        for line in f:
            line = line.strip()
            if "=" in line and not line.startswith("[") and not line.startswith("#"):
                key, value = line.split("=", 1)
                creds[key.strip()] = value.strip()
    return (creds.get("feishu_app_id"), creds.get("feishu_app_secret"),
            creds.get("dashscope_api_key"))


def get_config():
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, "r") as f:
            return json.load(f)
    return {"receive_id_type": "open_id", "receive_id": ""}


def read_tts_env():
    """读取 TTS 环境变量配置"""
    env = {}
    if not os.path.exists(ENV_TTS_PATH):
        return env

    with open(ENV_TTS_PATH, "r") as f:
        for line in f:
            line = line.strip()
            # 跳过空行和注释
            if not line or line.startswith("#"):
                continue
            if "=" in line:
                key, value = line.split("=", 1)
                env[key.strip()] = value.strip()
    return env


def get_tts_env(key, default=None):
    """获取 TTS 环境变量，支持带前缀和不带前缀"""
    env = read_tts_env()

    # 尝试直接匹配
    if key in env:
        return env[key]

    # 尝试带前缀匹配 (如 VOICE_zh)
    prefix_key = f"VOICE_{key}"
    if prefix_key in env:
        return env[prefix_key]

    return default


def detect_language(text, explicit_lang=None):
    if explicit_lang:
        return explicit_lang.lower()
    if re.search(r'[\u3040-\u309F\u30A0-\u30FF]', text): return "ja"
    if re.search(r'[\uAC00-\uD7AF]', text): return "ko"
    if re.search(r'[\u0400-\u04FF]', text): return "ru"
    if re.search(r'[\u0E00-\u0E7F]', text): return "th"
    if re.search(r'[\u0600-\u06FF]', text): return "ar"
    latin = re.findall(r'[a-zA-ZÀ-ÿ]', text)
    cjk = re.findall(r'[\u4E00-\u9FFF]', text)
    if len(latin) > len(cjk) * 2 and len(latin) > 3: return "en"
    return "zh"


def tts_macos_say(text, output_path, lang="zh"):
    voice = MACOS_VOICES.get(lang, "Ting-Ting")
    aiff_path = tempfile.mktemp(suffix=".aiff")
    try:
        subprocess.run(["say", "-v", voice, text, "-o", aiff_path],
                       capture_output=True, text=True, timeout=30)
        if not os.path.exists(aiff_path) or os.path.getsize(aiff_path) == 0:
            raise Exception("say 生成失败")
        subprocess.run(["ffmpeg", "-y", "-i", aiff_path, "-f", "mp3",
                        "-acodec", "libmp3lame", "-ab", "64k", output_path],
                       capture_output=True, text=True, timeout=30)
        if not os.path.exists(output_path) or os.path.getsize(output_path) == 0:
            raise Exception("ffmpeg 转码失败")
    finally:
        if os.path.exists(aiff_path):
            os.remove(aiff_path)


def tts_cloud(text, output_path, lang="zh", dashscope_key=None):
    """阿里云 CosyVoice TTS"""
    # 从环境变量读取配置
    url = get_tts_env("DASHSCOPE_TTS_URL", "https://dashscope.aliyuncs.com/api/v1/services/aigc/text2audio/generation")
    model = get_tts_env("COSYVOICE_MODEL", "cosyvoice-v3.5-plus")
    audio_format = get_tts_env("COSYVOICE_FORMAT", "mp3")
    sample_rate = int(get_tts_env("COSYVOICE_SAMPLE_RATE", "24000"))
    timeout = int(get_tts_env("COSYVOICE_TIMEOUT", "60"))

    headers = {
        "Authorization": f"Bearer {dashscope_key}",
        "Content-Type": "application/json",
        "X-DashScope-Async": "false"
    }
    # 根据语言选择对应的 voice（从环境变量读取）
    voice = get_tts_env(lang, "longxiaochun")

    body = {
        "model": model,
        "input": {"text": text},
        "parameters": {"voice": voice, "format": audio_format, "sample_rate": sample_rate}
    }

    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST")
    req.add_header("Authorization", f"Bearer {dashscope_key}")
    req.add_header("Content-Type", "application/json")
    ctx = ssl.create_default_context()

    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        resp_data = json.loads(resp.read().decode("utf-8"))

    if resp_data.get("output", {}).get("audio_url"):
        audio_url = resp_data["output"]["audio_url"]
        with urllib.request.urlopen(audio_url, timeout=30, context=ctx) as audio_resp:
            with open(output_path, "wb") as f:
                f.write(audio_resp.read())
    else:
        raise Exception(f"云端 TTS 失败: {json.dumps(resp_data, ensure_ascii=False)[:300]}")


def text_to_speech(text, output_path, lang="zh", dashscope_key=None, force_cloud=False):
    """TTS：中文默认 macOS say（速度优先），非中文优先云端（质量优先）

    Args:
        text: 输入文本
        output_path: 输出音频路径
        lang: 语言代码 (zh/en/ja/ko等)
        dashscope_key: 阿里云 API Key
        force_cloud: 强制使用云端 TTS
    """
    # 强制云端模式，优先用云端 TTS
    if force_cloud and dashscope_key:
        try:
            tts_cloud(text, output_path, lang, dashscope_key)
            return "cloud_cosyvoice"
        except Exception:
            pass

    # 中文优先用 macOS say（零延迟）
    if lang == "zh" and not force_cloud:
        try:
            tts_macos_say(text, output_path, lang)
            return "macos_say"
        except Exception:
            pass

    # 非中文或中文 fallback，尝试云端 TTS
    if dashscope_key:
        try:
            tts_cloud(text, output_path, lang, dashscope_key)
            return "cloud_cosyvoice"
        except Exception:
            pass

    # 最终 fallback 到 macOS say
    tts_macos_say(text, output_path, lang)
    return "macos_say"


# ========== 飞书 API（纯标准库）==========

def _http_post_json(url, body_dict, token=None, timeout=10):
    """POST JSON 请求，返回解析后的 dict"""
    data = json.dumps(body_dict).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _http_post_multipart(url, file_path, file_type, token, timeout=30):
    """上传文件（multipart/form-data），返回解析后的 dict"""
    boundary = "----PythonBoundary" + str(int(time.time() * 1000))
    filename = os.path.basename(file_path)

    with open(file_path, "rb") as f:
        file_data = f.read()

    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file_type"\r\n\r\n{file_type}\r\n'
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file_name"\r\n\r\n{filename}\r\n'
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        f"Content-Type: audio/mpeg\r\n\r\n"
    ).encode("utf-8") + file_data + f"\r\n--{boundary}--\r\n".encode("utf-8")

    req = urllib.request.Request(url, data=body, method="POST")
    req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
    req.add_header("Authorization", f"Bearer {token}")
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        return json.loads(resp.read().decode("utf-8"))


def get_tenant_access_token(app_id, app_secret):
    # 文件缓存（跨进程复用）
    if os.path.exists(TOKEN_CACHE_PATH):
        try:
            mtime = os.path.getmtime(TOKEN_CACHE_PATH)
            if time.time() - mtime < 6900:
                with open(TOKEN_CACHE_PATH, "r") as f:
                    return f.read().strip()
        except Exception:
            pass

    url = "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal"
    data = _http_post_json(url, {"app_id": app_id, "app_secret": app_secret})
    if data.get("code") != 0:
        raise Exception(f"获取token失败: {data.get('msg')}")

    token = data["tenant_access_token"]
    try:
        with open(TOKEN_CACHE_PATH, "w") as f:
            f.write(token)
    except Exception:
        pass
    return token


def upload_and_send(token, mp3_path, receive_id_type, receive_id):
    """只发送语音消息，不发送文字（文字由 AI 在 WorkBuddy 输出）"""
    base = "https://open.feishu.cn/open-apis"

    # 1. 上传文件
    upload_resp = _http_post_multipart(
        f"{base}/im/v1/files", mp3_path, "opus", token)
    if upload_resp.get("code") != 0:
        raise Exception(f"上传失败: {upload_resp.get('msg')}")
    file_key = upload_resp["data"]["file_key"]

    # 2. 发送语音
    msg_url = f"{base}/im/v1/messages?receive_id_type={receive_id_type}"
    body = {"receive_id": receive_id, "msg_type": "audio",
            "content": json.dumps({"file_key": file_key})}
    resp = _http_post_json(msg_url, body, token)
    if resp.get("code") != 0:
        raise Exception(f"发送语音失败: {resp.get('msg')}")

    return resp["data"]["message_id"]


# ========== 主流程 ==========

def main():
    if len(sys.argv) < 2:
        print("ERROR|用法: python3 feishu_voice.py \"文本\" [语言代码] [--cloud]")
        sys.exit(1)

    text = sys.argv[1]
    lang = sys.argv[2] if len(sys.argv) > 2 and not sys.argv[2].startswith("--") else None
    force_cloud = "--cloud" in sys.argv

    try:
        app_id, app_secret, dashscope_key = read_credentials()
        if not app_id or not app_secret:
            raise ValueError("缺少 feishu_app_id 或 feishu_app_secret")

        config = get_config()
        receive_id = config.get("receive_id", "")
        receive_id_type = config.get("receive_id_type", "open_id")
        if not receive_id:
            raise ValueError("未配置 receive_id")

        detected_lang = detect_language(text, lang)

        # 并行：TTS + token 获取
        mp3_path = tempfile.mktemp(suffix=".mp3")
        token = [None]
        errors = [None, None]

        def fetch_token():
            try:
                token[0] = get_tenant_access_token(app_id, app_secret)
            except Exception as e:
                errors[0] = e

        def gen_speech():
            try:
                text_to_speech(text, mp3_path, detected_lang, dashscope_key, force_cloud)
            except Exception as e:
                errors[1] = e

        threading.Thread(target=fetch_token).start()
        threading.Thread(target=gen_speech).start()
        # 等待两个线程完成
        while not token[0] or not os.path.exists(mp3_path) or os.path.getsize(mp3_path) == 0:
            if errors[0]:
                print(f"ERROR|{errors[0]}")
                sys.exit(1)
            if errors[1]:
                print(f"ERROR|TTS失败: {errors[1]}")
                sys.exit(1)
            time.sleep(0.05)

        message_id = upload_and_send(token[0], mp3_path, receive_id_type, receive_id)
        # 静默完成：不输出任何内容，避免触发系统消息
        try:
            os.remove(mp3_path)
        except Exception:
            pass

    except Exception as e:
        print(f"ERROR|{str(e)}")
        sys.exit(1)


if __name__ == "__main__":
    main()
