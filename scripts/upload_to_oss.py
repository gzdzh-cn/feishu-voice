#!/usr/bin/env python3
"""
上传文件到阿里云 OSS 并返回公开访问 URL。

用法: python3 upload_to_oss.py <本地文件路径>

输出格式: OK|<公开URL>
错误输出: ERROR|<错误信息>
"""

import sys
import os
import time
import random
import string
import oss2

CREDENTIALS_PATH = os.path.expanduser("~/.alibabacloud/credentials")
OSS_DIR = "voice/"


def read_credentials():
    """从 ~/.alibabacloud/credentials 读取 access_key_id 和 access_key_secret"""
    creds = {}
    if not os.path.exists(CREDENTIALS_PATH):
        raise FileNotFoundError(f"凭证文件不存在: {CREDENTIALS_PATH}")
    
    with open(CREDENTIALS_PATH, "r") as f:
        for line in f:
            line = line.strip()
            if "=" in line and not line.startswith("[") and not line.startswith("#"):
                key, value = line.split("=", 1)
                creds[key.strip()] = value.strip()
    
    access_key_id = creds.get("access_key_id")
    access_key_secret = creds.get("access_key_secret")
    bucket_name = creds.get("oss_bucket_name")
    oss_endpoint = creds.get("oss_endpoint")
    
    if not access_key_id or not access_key_secret:
        raise ValueError("凭证文件中缺少 access_key_id 或 access_key_secret")
    if not bucket_name or not oss_endpoint:
        raise ValueError("凭证文件中缺少 oss_bucket_name 或 oss_endpoint")
    
    return access_key_id, access_key_secret, bucket_name, oss_endpoint


def upload_file(local_path):
    """上传文件到 OSS 并返回公开 URL"""
    # 读取凭证
    access_key_id, access_key_secret, bucket_name, oss_endpoint = read_credentials()
    
    # 验证本地文件
    if not os.path.exists(local_path):
        raise FileNotFoundError(f"本地文件不存在: {local_path}")
    
    file_size = os.path.getsize(local_path)
    if file_size == 0:
        raise ValueError("文件大小为 0")
    
    # 生成 OSS 对象名: voice/YYYY-MM-DD_HHMMSS_<random>.mp3
    now = time.strftime("%Y-%m-%d_%H%M%S")
    rand_str = ''.join(random.choices(string.ascii_lowercase + string.digits, k=6))
    ext = os.path.splitext(local_path)[1] or ".mp3"
    object_name = f"{OSS_DIR}{now}_{rand_str}{ext}"
    
    # 创建 OSS Bucket
    auth = oss2.Auth(access_key_id, access_key_secret)
    bucket = oss2.Bucket(auth, oss_endpoint, bucket_name)
    
    # 上传文件
    with open(local_path, "rb") as f:
        bucket.put_object(object_name, f)
    
    # 生成公开 URL（bucket 为 public-read）
    # 从 endpoint 提取 region：https://oss-cn-guangzhou.aliyuncs.com → cn-guangzhou
    region = oss_endpoint.replace("https://", "").replace("http://", "").split(".")[1]
    public_url = f"https://{bucket_name}.oss-{region}.aliyuncs.com/{object_name}"
    
    return public_url


def main():
    if len(sys.argv) != 2:
        print(f"ERROR|用法: {sys.argv[0]} <本地文件路径>")
        sys.exit(1)
    
    local_path = sys.argv[1]
    
    try:
        url = upload_file(local_path)
        print(f"OK|{url}")
    except Exception as e:
        print(f"ERROR|{str(e)}")
        sys.exit(1)


if __name__ == "__main__":
    main()
