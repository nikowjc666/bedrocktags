"""AWS Bedrock Inference Profile 管理工具"""
import re
import json
import sqlite3
import threading
import requests
import boto3
import botocore
from flask import Flask, render_template, request, jsonify, send_file, Response, stream_with_context, redirect, url_for, session
from flask_cors import CORS
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from io import BytesIO
from datetime import datetime, timedelta
import auth

app = Flask(__name__)
app.secret_key = auth.get_secret_key()

# 强制输出 INFO 级别日志（包括订阅分配的详细信息）
import logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
app.logger.setLevel(logging.INFO)
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(hours=8)
# CloudFront 转发时带 X-Forwarded-Proto: https，但 EC2 只有 HTTP
# 强制 Flask 生成的 URL 始终用 http，避免重定向到 https 导致连接失败
app.config["PREFERRED_URL_SCHEME"] = "http"
CORS(app)

# 初始化数据库
auth.init_db()

# 全局登录拦截
app.before_request(auth.require_login_for_all)

REGIONS = [
    "us-east-1", "us-east-2", "us-west-2", "us-west-1",
    "eu-west-1", "eu-west-2", "eu-west-3", "eu-central-1",
    "eu-central-2", "eu-north-1", "eu-south-1", "eu-south-2",
    "ap-east-1", "ap-south-1", "ap-south-2",
    "ap-southeast-1", "ap-southeast-2", "ap-southeast-3", "ap-southeast-4",
    "ap-northeast-1", "ap-northeast-2", "ap-northeast-3",
    "sa-east-1", "ca-central-1", "me-south-1", "me-central-1",
    "af-south-1", "il-central-1",
]

# 固定 Claude 4+ 版本（无需每次从 AWS 加载）
# sources: 系统 Inference Profile ID，用于 copyFrom（新版模型不支持直接用 foundation model）
CLAUDE_VERSIONS = [
    {
        "id": "anthropic.claude-opus-5-5",
        "label": "Claude Opus 5.5",
        "sources": {
            "us": "us.anthropic.claude-opus-5-5",
            "eu": "eu.anthropic.claude-opus-5-5",
            "global": "global.anthropic.claude-opus-5-5",
        },
    },
    {
        "id": "anthropic.claude-sonnet-5-5",
        "label": "Claude Sonnet 5.5",
        "sources": {
            "us": "us.anthropic.claude-sonnet-5-5",
            "eu": "eu.anthropic.claude-sonnet-5-5",
            "global": "global.anthropic.claude-sonnet-5-5",
        },
    },
    {
        "id": "anthropic.claude-sonnet-5",
        "label": "Claude Sonnet 5",
        "sources": {
            "us": "us.anthropic.claude-sonnet-5",
            "global": "global.anthropic.claude-sonnet-5",
        },
    },
    {
        "id": "anthropic.claude-fable-5-1",
        "label": "Claude Fable 5.1",
        "sources": {
            "us": "us.anthropic.claude-fable-5-1",
            "eu": "eu.anthropic.claude-fable-5-1",
            "global": "global.anthropic.claude-fable-5-1",
        },
    },
    {
        "id": "anthropic.claude-fable-5",
        "label": "Claude Fable 5",
        "sources": {
            "us": "us.anthropic.claude-fable-5",
            "eu": "eu.anthropic.claude-fable-5",
            "global": "global.anthropic.claude-fable-5",
        },
    },
    {
        "id": "anthropic.claude-opus-5",
        "label": "Claude Opus 5",
        "sources": {
            "us": "us.anthropic.claude-opus-5",
            "eu": "eu.anthropic.claude-opus-5",
            "global": "global.anthropic.claude-opus-5",
        },
    },
    {
        "id": "anthropic.claude-opus-4-8",
        "label": "Claude Opus 4.8",
        "sources": {
            "us": "us.anthropic.claude-opus-4-8",
            "eu": "eu.anthropic.claude-opus-4-8",
            "jp": "jp.anthropic.claude-opus-4-8",
            "au": "au.anthropic.claude-opus-4-8",
            "global": "global.anthropic.claude-opus-4-8",
        },
    },
    {
        "id": "anthropic.claude-opus-4-7",
        "label": "Claude Opus 4.7",
        "sources": {"global": "global.anthropic.claude-opus-4-7"},
    },
    {
        "id": "anthropic.claude-opus-4-6-v1",
        "label": "Claude Opus 4.6",
        "sources": {
            "us": "us.anthropic.claude-opus-4-6-v1",
            "eu": "eu.anthropic.claude-opus-4-6-v1",
            "global": "global.anthropic.claude-opus-4-6-v1",
        },
    },
    {
        "id": "anthropic.claude-sonnet-4-6",
        "label": "Claude Sonnet 4.6",
        "sources": {
            "us": "us.anthropic.claude-sonnet-4-6",
            "eu": "eu.anthropic.claude-sonnet-4-6",
            "global": "global.anthropic.claude-sonnet-4-6",
        },
    },
    {
        "id": "anthropic.claude-sonnet-4-5-20250929-v1:0",
        "label": "Claude Sonnet 4.5",
        "sources": {
            "us": "us.anthropic.claude-sonnet-4-5-20250929-v1:0",
            "eu": "eu.anthropic.claude-sonnet-4-5-20250929-v1:0",
            "global": "global.anthropic.claude-sonnet-4-5-20250929-v1:0",
        },
    },
    {
        "id": "anthropic.claude-haiku-5-5",
        "label": "Claude Haiku 5.5",
        "sources": {
            "us": "us.anthropic.claude-haiku-5-5",
            "eu": "eu.anthropic.claude-haiku-5-5",
            "global": "global.anthropic.claude-haiku-5-5",
        },
    },
    {
        "id": "anthropic.claude-haiku-4-5-20251001-v1:0",
        "label": "Claude Haiku 4.5",
        "sources": {
            "us": "us.anthropic.claude-haiku-4-5-20251001-v1:0",
            "eu": "eu.anthropic.claude-haiku-4-5-20251001-v1:0",
            "global": "global.anthropic.claude-haiku-4-5-20251001-v1:0",
        },
    },
    {
        "id": "anthropic.claude-opus-4-20250514-v1:0",
        "label": "Claude Opus 4",
        "sources": {
            "us": "us.anthropic.claude-opus-4-20250514-v1:0",
            "eu": "eu.anthropic.claude-opus-4-20250514-v1:0",
            "global": "global.anthropic.claude-opus-4-20250514-v1:0",
        },
    },
    {
        "id": "anthropic.claude-opus-4-5-20251101-v1:0",
        "label": "Claude Opus 4.5",
        "sources": {
            "us": "us.anthropic.claude-opus-4-5-20251101-v1:0",
            "eu": "eu.anthropic.claude-opus-4-5-20251101-v1:0",
            "global": "global.anthropic.claude-opus-4-5-20251101-v1:0",
        },
    },
    {
        "id": "anthropic.claude-sonnet-4-20250514-v1:0",
        "label": "Claude Sonnet 4",
        "sources": {
            "us": "us.anthropic.claude-sonnet-4-20250514-v1:0",
            "eu": "eu.anthropic.claude-sonnet-4-20250514-v1:0",
            "global": "global.anthropic.claude-sonnet-4-20250514-v1:0",
        },
    },
]

CLAUDE_BY_ID = {v["id"]: v for v in CLAUDE_VERSIONS}

# Claude 4.5 及以上（排除 4.0 初代）
CLAUDE_40_IDS = {
    "anthropic.claude-opus-4-20250514-v1:0",
    "anthropic.claude-sonnet-4-20250514-v1:0",
}
CLAUDE_45_PLUS_VERSIONS = [v for v in CLAUDE_VERSIONS if v["id"] not in CLAUDE_40_IDS]
CLAUDE_45_BY_ID = {v["id"]: v for v in CLAUDE_45_PLUS_VERSIONS}

# 复用与创建配置页完全一致的模型列表（CLAUDE_VERSIONS）— 去掉初代 Claude 4
DEFAULT_MODEL_BY_ID = {v["id"]: v for v in CLAUDE_45_PLUS_VERSIONS}


def _is_claude_45_plus(model_id):
    return model_id in CLAUDE_45_BY_ID


def _model_slug(model_id):
    return model_id.replace("anthropic.", "").replace(":", "-").replace(".", "-")[:36]


def _make_profile_name(prefix, region, model_id, multi):
    """生成 Inference Profile 名称。
    
    格式：claude-{版本}-auto{月日}-{前缀}
    例如：claude-sonnet-45-auto0615-myprofile
    """
    # 从 model_id 获取版本标签，去掉 "claude " 前缀避免重复
    ver = CLAUDE_45_BY_ID.get(model_id) or CLAUDE_BY_ID.get(model_id) or {}
    raw_label = (ver.get("label") or model_id)
    # 去掉开头的 "claude " / "Claude "（不区分大小写）
    raw_label = re.sub(r"(?i)^claude\s*", "", raw_label).strip()
    label = raw_label.lower().replace(" ", "-").replace(".", "")
    
    # 月份日期（如 0615）
    auto_date = datetime.now().strftime("%m%d")
    
    # 组装名称：claude-{版本}-auto{月日}-{前缀}
    parts = ["claude", label, f"auto{auto_date}"]
    if prefix:
        parts.append(prefix)
    name = "-".join(p for p in parts if p)
    return name[:64]

US_GEO_REGIONS = {
    "us-east-1", "us-east-2", "us-west-1", "us-west-2",
    "ca-central-1", "sa-east-1",
}
EU_GEO_REGIONS = {
    "eu-west-1", "eu-west-2", "eu-west-3", "eu-central-1", "eu-central-2",
    "eu-north-1", "eu-south-1", "eu-south-2", "il-central-1",
    "me-central-1", "me-south-1", "af-south-1",
}
AP_NORTHEAST = {"ap-northeast-1", "ap-northeast-2", "ap-northeast-3"}


def _foundation_model_arn(region, model_id):
    return f"arn:aws:bedrock:{region}::foundation-model/{model_id}"


def _inference_profile_arn(region, profile_id):
    return f"arn:aws:bedrock:{region}::inference-profile/{profile_id}"


def _region_geo(region):
    if region in US_GEO_REGIONS:
        return "us"
    if region in EU_GEO_REGIONS:
        return "eu"
    if region in AP_NORTHEAST:
        return "jp"
    return "global"


def _build_model_source_index(br, region):
    """从 AWS 列出系统 Inference Profile，建立 model_id -> copyFrom ARN 索引"""
    geo = _region_geo(region)
    index = {}
    paginator = br.get_paginator("list_inference_profiles")
    for page in paginator.paginate(typeEquals="SYSTEM_DEFINED"):
        for summary in page.get("inferenceProfileSummaries", []):
            pid = summary.get("inferenceProfileId", "")
            if "anthropic" not in pid:
                continue
            try:
                detail = br.get_inference_profile(inferenceProfileIdentifier=pid)
                profile = detail.get("inferenceProfile", detail)
                parn = profile.get("inferenceProfileArn", "")
                if not parn:
                    continue
                model_ids = set()
                in_region = False
                for m in profile.get("models", []):
                    arn = m.get("modelArn", "")
                    if f":bedrock:{region}:" in arn:
                        in_region = True
                    if "/foundation-model/" in arn:
                        model_ids.add(arn.split("/foundation-model/", 1)[1])
                priority = 0
                if pid.startswith(f"{geo}."):
                    priority = 3
                elif pid.startswith("global."):
                    priority = 2
                elif in_region:
                    priority = 1
                for mid in model_ids:
                    prev = index.get(mid)
                    if prev is None or priority > prev[0]:
                        index[mid] = (priority, parn)
            except Exception:
                continue
    return {k: v[1] for k, v in index.items()}


def _get_source_type(source_id):
    """根据源 ID 或 ARN 判断来源类型"""
    if not source_id:
        return "unknown"
    # 如果是完整 ARN，提取最后的 ID 部分
    # arn:aws:bedrock:us-east-1::inference-profile/global.anthropic.claude-fable-5
    # arn:aws:bedrock:us-east-1::foundation-model/anthropic.claude-fable-5
    sid = source_id
    if "/foundation-model/" in sid:
        return "foundation"
    if "/inference-profile/" in sid:
        sid = sid.split("/inference-profile/", 1)[1]
    # 现在 sid 是短 ID，如 global.anthropic.xxx 或 us.anthropic.xxx
    if sid.startswith("global."):
        return "global"
    elif sid.startswith("us."):
        return "us"
    elif sid.startswith("eu."):
        return "eu"
    elif sid.startswith("ap."):
        return "ap"
    elif "foundation-model" in sid:
        return "foundation"
    else:
        return "unknown"


def _resolve_copy_from(br, region, ver, index=None):
    """解析 create_inference_profile 的 copyFrom 来源 ARN"""
    model_id = ver["id"]
    sources = ver.get("sources") or {}
    geo = _region_geo(region)
    # 强制优先使用 global，然后才是地理区域
    for key in ("global", geo):
        pid = sources.get(key)
        if pid:
            return _inference_profile_arn(region, pid), pid

    if index is None:
        index = _build_model_source_index(br, region)
    if model_id in index:
        return index[model_id], model_id

    try:
        resp = br.list_foundation_models(byInferenceType="ON_DEMAND")
        for m in resp.get("modelSummaries", []):
            if m.get("modelId") == model_id:
                arn = m.get("modelArn") or _foundation_model_arn(region, model_id)
                return arn, model_id
    except Exception:
        pass

    return None, None


def _creds(data):
    ak = (data.get("access_key") or "").strip()
    sk = (data.get("secret_key") or "").strip()
    user_id = (data.get("user_id") or "").strip()
    return ak, sk, user_id


# ── boto3 客户端缓存（LRU，相同 ak/sk/region 复用连接）──────────────
# 用 OrderedDict 实现 LRU：超出上限时淘汰最久未使用的 client 并关闭其连接池。
# 不做上限会导致内存持续增长：每个 client 自带连接池（socket）+ botocore 元数据，
# 而 key 组合 = 服务 × 区域(28) × 每个客户的 AK/SK，数量会无限膨胀。
import collections as _collections
import threading as _threading

_CLIENT_CACHE_MAX = 120          # 最多保留的 client 数量
_client_cache: "_collections.OrderedDict" = _collections.OrderedDict()
_client_cache_lock = _threading.Lock()

# 共享 Session：不带凭证，只用来复用已加载的 AWS 服务定义
_shared_session = boto3.Session()
_shared_session_lock = _threading.Lock()


def _new_client(service, ak, sk, region=None, session_token=None):
    """不走缓存、但复用服务定义的 client（用于一次性调用，如验证凭证）。"""
    kwargs = {"aws_access_key_id": ak, "aws_secret_access_key": sk}
    if session_token:
        kwargs["aws_session_token"] = session_token
    if region:
        kwargs["region_name"] = region
    with _shared_session_lock:
        return _shared_session.client(service, **kwargs)


def _get_client(service, ak, sk, region):
    key = (service, ak, sk, region)
    with _client_cache_lock:
        if key in _client_cache:
            _client_cache.move_to_end(key)     # 标记为最近使用
            return _client_cache[key]

    cfg = botocore.config.Config(
        max_pool_connections=20,        # 连接池大小（支持并发）
        connect_timeout=5,
        read_timeout=30,
        retries={"max_attempts": 2},
    )
    # 所有 client 共用一个 Session，凭证按 client 单独传入。
    # 每新建一个 Session 都会重新加载并解析 AWS 服务定义（约 7MB/个），
    # 共用后服务定义只加载一次（实测 30 个 client：205MB → 12MB）。
    # Session 创建 client 不是线程安全的，所以创建过程加锁（client 本身线程安全）。
    with _shared_session_lock:
        client = _shared_session.client(
            service, region_name=region, config=cfg,
            aws_access_key_id=ak, aws_secret_access_key=sk,
        )

    with _client_cache_lock:
        # 并发下可能已被其它线程创建，直接复用已有的
        if key in _client_cache:
            _client_cache.move_to_end(key)
            return _client_cache[key]
        _client_cache[key] = client
        _client_cache.move_to_end(key)
        # 淘汰最久未用的 client：只移除缓存引用，不主动关闭连接。
        # 被淘汰的 client 可能仍被其它线程的进行中请求使用，强制关闭会导致
        # 该请求失败（配额会显示成 —）。没有引用后由 Python 自动回收释放。
        while len(_client_cache) > _CLIENT_CACHE_MAX:
            _client_cache.popitem(last=False)
    return client


def _clear_client_cache():
    """清空 client 缓存引用（供运维/诊断使用）。
    不强制关闭连接：进行中的请求仍持有 client 引用，可正常完成后再被回收。"""
    with _client_cache_lock:
        n = len(_client_cache)
        _client_cache.clear()
    return n


def _bedrock(ak, sk, region):
    return _get_client("bedrock", ak, sk, region)


def _bedrock_runtime(ak, sk, region):
    return _get_client("bedrock-runtime", ak, sk, region)


def _list_resource_tags(br, resource_arn):
    try:
        resp = br.list_tags_for_resource(resourceARN=resource_arn)
        return resp.get("tags", [])
    except Exception:
        return []


def _is_claude(model_summary):
    mid = (model_summary.get("modelId") or "").lower()
    prov = (model_summary.get("providerName") or "").lower()
    name = (model_summary.get("modelName") or "").lower()
    return "claude" in mid or "anthropic" in prov or "claude" in name


def _claude_models(br):
    resp = br.list_foundation_models()
    models = []
    for m in resp.get("modelSummaries", []):
        if not _is_claude(m):
            continue
        models.append({
            "modelArn": m.get("modelArn", ""),
            "modelId": m.get("modelId", ""),
            "modelName": m.get("modelName", ""),
            "providerName": m.get("providerName", ""),
            "inputModalities": m.get("inputModalities", []),
            "outputModalities": m.get("outputModalities", []),
        })
    return models


def _verify_account(ak, sk, user_id=None):
    sts = _new_client("sts", ak, sk)
    identity = sts.get_caller_identity()
    account = identity["Account"]
    arn = identity.get("Arn", "")
    if user_id and user_id != account:
        return None, f"用户 ID 不匹配，期望 {user_id}，实际账号 {account}"
    return {"account_id": account, "arn": arn}, None


def _aws_error(e):
    if isinstance(e, botocore.exceptions.ClientError):
        return f"AWS 错误: {e.response['Error']['Message']}"
    return str(e)


def _profile_summary(p, tags=None):
    summary = {
        "arn": p.get("inferenceProfileArn", ""),
        "name": p.get("inferenceProfileName", ""),
        "id": p.get("inferenceProfileId", ""),
        "status": p.get("status", ""),
        "description": p.get("description", ""),
        "type": p.get("type", ""),
        "createdAt": str(p.get("createdAt", "")),
        "updatedAt": str(p.get("updatedAt", "")),
    }
    if tags is not None:
        summary["tags"] = tags
    return summary


def _list_application_profiles(br, name_prefix=None):
    """列出 APPLICATION 类型 inference profile，可按名称关键词过滤（包含匹配）"""
    profiles = []
    paginator = br.get_paginator("list_inference_profiles")
    for page in paginator.paginate(typeEquals="APPLICATION"):
        for p in page.get("inferenceProfileSummaries", []):
            name = p.get("inferenceProfileName", "")
            if name_prefix and name_prefix.lower() not in name.lower():
                continue
            profiles.append(_profile_summary(p))
    return profiles



@app.route("/api/verify", methods=["POST"])
def verify():
    data = request.get_json() or {}
    ak, sk, user_id = _creds(data)
    if not ak or not sk:
        return jsonify({"ok": False, "error": "请填写 Access Key 和 Secret Key"}), 400
    try:
        info, err = _verify_account(ak, sk, user_id or None)
        if err:
            return jsonify({"ok": False, "error": err}), 400
        # 验证成功后后台预热 code_map
        def _prewarm():
            if not _quota_code_map:
                _build_code_map(ak, sk)
        threading.Thread(target=_prewarm, daemon=True).start()
        return jsonify({"ok": True, **info})
    except Exception as e:
        return jsonify({"ok": False, "error": _aws_error(e)}), 400


@app.route("/api/get_iam_tags", methods=["POST"])
def get_iam_tags():
    """获取当前 AK/SK 对应的 IAM 用户或角色的标签（只读，不写回 IAM）"""
    data = request.get_json() or {}
    ak, sk, _ = _creds(data)
    if not ak or not sk:
        return jsonify({"ok": False, "error": "请填写 AK/SK"}), 400
    try:
        sts = _new_client("sts", ak, sk)
        identity = sts.get_caller_identity()
        arn = identity.get("Arn", "")
        iam = _new_client("iam", ak, sk)
        tags = {}
        # 判断是 IAM User 还是 AssumedRole
        if ":user/" in arn:
            username = arn.split(":user/", 1)[1]
            resp = iam.list_user_tags(UserName=username)
            for t in resp.get("Tags", []):
                tags[t["Key"]] = t["Value"]
        elif ":assumed-role/" in arn:
            # assumed-role/RoleName/SessionName → 取 RoleName
            role_name = arn.split(":assumed-role/", 1)[1].split("/")[0]
            resp = iam.list_role_tags(RoleName=role_name)
            for t in resp.get("Tags", []):
                tags[t["Key"]] = t["Value"]
        return jsonify({"ok": True, "tags": tags, "arn": arn})
    except Exception as e:
        return jsonify({"ok": False, "error": _aws_error(e)}), 400


@app.route("/api/regions", methods=["GET"])
def regions():
    return jsonify({"ok": True, "regions": REGIONS})


@app.route("/api/_diag/memory", methods=["GET"])
def diag_memory():
    """内存诊断：查看进程内存与各缓存占用（排查内存持续增长时使用）"""
    import os as _o
    info = {
        "pid": _o.getpid(),
        "client_cache_size": len(_client_cache),
        "client_cache_max": _CLIENT_CACHE_MAX,
        "quota_code_map_size": len(_quota_code_map),
        "quota_value_map_size": len(_quota_value_map),
    }
    # 进程内存（优先 psutil，回退到 Linux /proc）
    try:
        import psutil as _ps
        info["rss_mb"] = round(_ps.Process().memory_info().rss / 1024 / 1024, 1)
    except Exception:
        try:
            with open(f"/proc/{_o.getpid()}/status") as f:
                for line in f:
                    if line.startswith("VmRSS:"):
                        info["rss_mb"] = round(int(line.split()[1]) / 1024, 1)
                        break
        except Exception:
            info["rss_mb"] = None
    return jsonify({"ok": True, **info})


@app.route("/api/_diag/clear_cache", methods=["POST"])
def diag_clear_cache():
    """手动释放 boto3 client 连接池缓存（内存偏高时可先调用此接口）"""
    closed = _clear_client_cache()
    import gc as _gc
    collected = _gc.collect()
    return jsonify({"ok": True, "clients_closed": closed, "gc_collected": collected})


@app.route("/api/_diag/search_quota", methods=["POST"])
def diag_search_quota():
    """诊断工具：搜索配额代码映射中包含指定关键词的所有配额"""
    data = request.get_json() or {}
    ak, sk, _ = _creds(data)
    keyword = (data.get("keyword") or "").strip().lower()
    force_refresh = bool(data.get("force_refresh", False))
    
    if not ak or not sk:
        return jsonify({"ok": False, "error": "请提供 AK/SK"}), 400
    if not keyword:
        return jsonify({"ok": False, "error": "请提供搜索关键词"}), 400
    
    # 确保 code_map 已加载
    if force_refresh or not _quota_code_map:
        _build_code_map(ak, sk)
    
    # 搜索包含关键词的所有配额
    matches = {}
    for name, code in _quota_code_map.items():
        if keyword in name:
            # 获取配额值（如果有）
            val_info = _quota_value_map.get(name, {})
            matches[name] = {
                "code": code,
                "value": val_info.get("value"),
                "default": val_info.get("default"),
            }
    
    return jsonify({
        "ok": True,
        "keyword": keyword,
        "total_quotas": len(_quota_code_map),
        "matches": len(matches),
        "results": dict(sorted(matches.items())),
    })


@app.route("/api/claude_versions", methods=["GET"])
def claude_versions():
    """返回当前所有可用的 Claude 模型版本（包括新扫描添加的）"""
    return jsonify({
        "ok": True,
        "versions": CLAUDE_VERSIONS,
        "total": len(CLAUDE_VERSIONS),
        "timestamp": _time.time()  # 时间戳，便于前端检测更新
    })


@app.route("/api/claude_45_versions", methods=["GET"])
def claude_45_versions():
    # 動的に CLAUDE_VERSIONS から計算（scan で追加したモデルも反映される）
    versions = [v for v in CLAUDE_VERSIONS if v["id"] not in CLAUDE_40_IDS]
    return jsonify({"ok": True, "versions": versions})


@app.route("/api/resolveclaude_models", methods=["POST"])
def resolve_claude_models():
    """解析 Claude 4.5+ 系统 Inference Profile ARN（区域 × 模型）"""
    data = request.get_json() or {}
    ak, sk, user_id = _creds(data)
    regions = [r.strip() for r in (data.get("regions") or []) if r and r.strip()]
    model_ids = [m.strip() for m in (data.get("model_ids") or []) if m and m.strip()]
    if not all([ak, sk]):
        return jsonify({"ok": False, "error": "请填写 AK/SK"}), 400
    if not regions:
        return jsonify({"ok": False, "error": "请至少选择一个区域"}), 400
    if not model_ids:
        return jsonify({"ok": False, "error": "请至少选择一个模型"}), 400
    invalid = [m for m in model_ids if not _is_claude_45_plus(m)]
    if invalid:
        return jsonify({"ok": False, "error": f"仅支持 Claude 4.5+，无效模型: {', '.join(invalid)}"}), 400
    try:
        if user_id:
            _, err = _verify_account(ak, sk, user_id)
            if err:
                return jsonify({"ok": False, "error": err}), 400
        results = []
        for region in regions:
            br = _bedrock(ak, sk, region)
            index = _build_model_source_index(br, region)
            for model_id in model_ids:
                ver = CLAUDE_45_BY_ID[model_id]
                arn, source_id = _resolve_copy_from(br, region, ver, index)
                if not arn:
                    results.append({
                        "region": region,
                        "model_id": model_id,
                        "model_label": ver["label"],
                        "ok": False,
                        "error": "该区域未找到可用的系统 Inference Profile",
                    })
                    continue
                try:
                    resp = br.get_inference_profile(inferenceProfileIdentifier=arn)
                    p = resp.get("inferenceProfile", resp)
                    results.append({
                        "region": region,
                        "model_id": model_id,
                        "model_label": ver["label"],
                        "profile_id": source_id or p.get("inferenceProfileId", ""),
                        "arn": p.get("inferenceProfileArn", arn),
                        "status": p.get("status", ""),
                        "type": p.get("type", ""),
                        "tags": _list_resource_tags(br, p.get("inferenceProfileArn", arn)),
                        "ok": True,
                    })
                except Exception as e:
                    results.append({
                        "region": region,
                        "model_id": model_id,
                        "model_label": ver["label"],
                        "arn": arn,
                        "ok": False,
                        "error": _aws_error(e),
                    })
        ok_cnt = sum(1 for r in results if r.get("ok"))
        return jsonify({
            "ok": True,
            "total": len(results),
            "success": ok_cnt,
            "failed": len(results) - ok_cnt,
            "results": results,
        })
    except Exception as e:
        return jsonify({"ok": False, "error": _aws_error(e)}), 500


@app.route("/api/queryclaude_models", methods=["POST"])
def query_claude_models():
    """根据 AK/SK/用户 ID 查询账号可用的 Claude 模型"""
    data = request.get_json() or {}
    ak, sk, user_id = _creds(data)
    region = (data.get("region") or "us-east-1").strip()
    if not all([ak, sk, user_id]):
        return jsonify({"ok": False, "error": "请填写 AK、SK 和用户 ID（账号 ID）"}), 400
    try:
        info, err = _verify_account(ak, sk, user_id)
        if err:
            return jsonify({"ok": False, "error": err}), 400
        br = _bedrock(ak, sk, region)
        models = _claude_models(br)
        return jsonify({
            "ok": True,
            "account_id": info["account_id"],
            "region": region,
            "count": len(models),
            "models": models,
        })
    except Exception as e:
        return jsonify({"ok": False, "error": _aws_error(e)}), 400


@app.route("/api/list_foundation_models", methods=["POST"])
def list_foundation_models():
    data = request.get_json() or {}
    ak, sk, user_id = _creds(data)
    region = (data.get("region") or "").strip()
    if not all([ak, sk, region]):
        return jsonify({"ok": False, "error": "参数不完整"}), 400
    try:
        if user_id:
            _, err = _verify_account(ak, sk, user_id)
            if err:
                return jsonify({"ok": False, "error": err}), 400
        br = _bedrock(ak, sk, region)
        return jsonify({"ok": True, "models": _claude_models(br)})
    except Exception as e:
        return jsonify({"ok": False, "error": _aws_error(e)}), 400


@app.route("/api/list_profiles", methods=["POST"])
def list_profiles():
    data = request.get_json() or {}
    ak, sk, user_id = _creds(data)
    region = (data.get("region") or "").strip()
    if not all([ak, sk, region]):
        return jsonify({"ok": False, "error": "参数不完整"}), 400
    try:
        if user_id:
            _, err = _verify_account(ak, sk, user_id)
            if err:
                return jsonify({"ok": False, "error": err}), 400
        br = _bedrock(ak, sk, region)
        profiles = []
        paginator = br.get_paginator("list_inference_profiles")
        for page in paginator.paginate(typeEquals="APPLICATION"):
            for p in page.get("inferenceProfileSummaries", []):
                profiles.append(_profile_summary(p))
        return jsonify({"ok": True, "profiles": profiles})
    except Exception as e:
        return jsonify({"ok": False, "error": _aws_error(e)}), 400


@app.route("/api/get_profile", methods=["POST"])
def get_profile():
    data = request.get_json() or {}
    ak, sk, user_id = _creds(data)
    region = (data.get("region") or "").strip()
    profile_id = (data.get("inference_profile_id") or data.get("inference_profile_arn") or "").strip()
    if not all([ak, sk, region, profile_id]):
        return jsonify({"ok": False, "error": "参数不完整"}), 400
    try:
        if user_id:
            _, err = _verify_account(ak, sk, user_id)
            if err:
                return jsonify({"ok": False, "error": err}), 400
        br = _bedrock(ak, sk, region)
        resp = br.get_inference_profile(inferenceProfileIdentifier=profile_id)
        p = resp.get("inferenceProfile", resp)
        tags = []
        try:
            tag_resp = br.list_tags_for_resource(resourceARN=p.get("inferenceProfileArn", profile_id))
            tags = tag_resp.get("tags", [])
        except Exception:
            pass
        return jsonify({
            "ok": True,
            "profile": _profile_summary(p),
            "modelSource": p.get("models", p.get("modelSource", {})),
            "tags": tags,
        })
    except Exception as e:
        return jsonify({"ok": False, "error": _aws_error(e)}), 400


@app.route("/api/create_profile", methods=["POST"])
def create_profile():
    data = request.get_json() or {}
    ak, sk, user_id = _creds(data)
    region = (data.get("region") or "").strip()
    name = (data.get("name") or "").strip()
    description = (data.get("description") or "").strip()
    model_source_arn = (data.get("model_source_arn") or "").strip()
    model_id = (data.get("model_id") or "").strip()
    tags_raw = data.get("tags") or {}
    if not all([ak, sk, region, name]):
        return jsonify({"ok": False, "error": "请填写必要参数"}), 400
    if not model_source_arn and not model_id:
        return jsonify({"ok": False, "error": "请选择模型"}), 400
    try:
        if user_id:
            _, err = _verify_account(ak, sk, user_id)
            if err:
                return jsonify({"ok": False, "error": err}), 400
        br = _bedrock(ak, sk, region)
        source_id = None
        if not model_source_arn and model_id:
            ver = CLAUDE_BY_ID.get(model_id)
            if ver:
                model_source_arn, source_id = _resolve_copy_from(br, region, ver)
            else:
                model_source_arn = _foundation_model_arn(region, model_id)
        if not model_source_arn:
            return jsonify({
                "ok": False,
                "error": "无法解析模型来源，请确认该区域已开通该 Claude 模型",
            }), 400
        params = {
            "inferenceProfileName": name,
            "modelSource": {"copyFrom": model_source_arn},
        }
        if description:
            params["description"] = description
        if tags_raw:
            params["tags"] = [{"key": k, "value": v} for k, v in tags_raw.items()]
        resp = br.create_inference_profile(**params)
        source_type = _get_source_type(source_id)
        return jsonify({"ok": True, "result": {
            "inferenceProfileArn": resp.get("inferenceProfileArn", ""),
            "inferenceProfileId": resp.get("inferenceProfileId", ""),
            "status": resp.get("status", ""),
            "sourceType": source_type,
            "isGlobal": source_type == "global",
            "copyFrom": source_id or model_source_arn,
        }})
    except Exception as e:
        return jsonify({"ok": False, "error": _aws_error(e)}), 400


@app.route("/api/batch_create_profiles", methods=["POST"])
def batch_create_profiles():
    """区域 × Claude 4.5+ 模型 笛卡尔积批量创建 Inference Profile 并打标签"""
    data = request.get_json() or {}
    ak, sk, user_id = _creds(data)
    regions = [r.strip() for r in (data.get("regions") or []) if r and r.strip()]
    model_ids = [m.strip() for m in (data.get("model_ids") or []) if m and m.strip()]
    name_prefix = (data.get("name_prefix") or data.get("name") or "").strip()
    description = (data.get("description") or "").strip()
    tags_raw = data.get("tags") or {}
    claude_45_only = data.get("claude_45_only", True)

    if not all([ak, sk]):
        return jsonify({"ok": False, "error": "请填写 AK/SK"}), 400
    if not name_prefix:
        return jsonify({"ok": False, "error": "请填写配置名称"}), 400
    if not regions:
        return jsonify({"ok": False, "error": "请至少选择一个区域"}), 400
    if not model_ids:
        return jsonify({"ok": False, "error": "请至少选择一个 Claude 版本"}), 400

    if claude_45_only:
        invalid = [m for m in model_ids if not _is_claude_45_plus(m)]
        if invalid:
            return jsonify({
                "ok": False,
                "error": f"仅支持 Claude 4.5+，无效模型: {', '.join(invalid)}",
            }), 400

    total = len(regions) * len(model_ids)
    multi = len(regions) > 1 or len(model_ids) > 1
    tag_list = [{"key": k, "value": v} for k, v in tags_raw.items()] if tags_raw else []
    results = []

    try:
        if user_id:
            _, err = _verify_account(ak, sk, user_id)
            if err:
                return jsonify({"ok": False, "error": err}), 400

        for region in regions:
            br = _bedrock(ak, sk, region)
            source_index = _build_model_source_index(br, region)
            for model_id in model_ids:
                ver = (CLAUDE_45_BY_ID if claude_45_only else CLAUDE_BY_ID).get(model_id)
                if not ver:
                    results.append({
                        "region": region,
                        "model_id": model_id,
                        "name": "",
                        "ok": False,
                        "error": "未知或不支持的模型版本",
                    })
                    continue
                name = _make_profile_name(name_prefix, region, model_id, multi)
                arn, source_id = _resolve_copy_from(br, region, ver, source_index)
                if not arn:
                    results.append({
                        "region": region,
                        "model_id": model_id,
                        "model_label": ver["label"],
                        "name": name,
                        "ok": False,
                        "error": "该区域未找到可用的系统 Inference Profile",
                    })
                    continue
                try:
                    params = {
                        "inferenceProfileName": name,
                        "modelSource": {"copyFrom": arn},
                    }
                    if description:
                        params["description"] = description
                    if tag_list:
                        params["tags"] = tag_list
                    resp = br.create_inference_profile(**params)
                    profile_arn = resp.get("inferenceProfileArn", "")
                    source_type = _get_source_type(source_id)
                    results.append({
                        "region": region,
                        "model_id": model_id,
                        "model_label": ver["label"],
                        "name": name,
                        "ok": True,
                        "copyFrom": source_id or arn,
                        "sourceType": source_type,
                        "isGlobal": source_type == "global",
                        "inferenceProfileArn": profile_arn,
                        "inferenceProfileId": resp.get("inferenceProfileId", ""),
                        "status": resp.get("status", ""),
                        "tags": tags_raw,
                    })
                except Exception as e:
                    results.append({
                        "region": region,
                        "model_id": model_id,
                        "model_label": ver["label"],
                        "name": name,
                        "ok": False,
                        "error": _aws_error(e),
                    })

        ok_cnt = sum(1 for r in results if r["ok"])
        return jsonify({
            "ok": True,
            "total": total,
            "success": ok_cnt,
            "failed": total - ok_cnt,
            "results": results,
        })
    except Exception as e:
        return jsonify({"ok": False, "error": _aws_error(e)}), 500


@app.route("/api/batch_create_stream", methods=["POST"])
def batch_create_stream():
    """流式批量创建 —— 区域间并发，每完成一个立即推送 SSE。

    优化：
    1. _resolve_copy_from 优先走硬编码 sources，绝大多数模型直接命中，
       完全跳过 _build_model_source_index 的 N 次 get_inference_profile 调用。
    2. 各区域用 ThreadPoolExecutor 并发执行，IO 等待不再串行叠加。
    3. fallback 时才懒加载 source_index，且同一区域只查一次。
    """
    import queue
    from concurrent.futures import ThreadPoolExecutor, as_completed

    data = request.get_json() or {}
    ak, sk, user_id = _creds(data)
    regions        = [r.strip() for r in (data.get("regions")    or []) if r and r.strip()]
    model_ids      = [m.strip() for m in (data.get("model_ids")  or []) if m and m.strip()]
    name_prefix    = (data.get("name_prefix") or data.get("name") or "").strip()
    description    = (data.get("description") or "").strip()
    tags_raw       = data.get("tags") or {}
    claude_45_only = data.get("claude_45_only", True)

    def _err(msg):
        return Response(
            f"data: {json.dumps({'type':'error','error':msg}, ensure_ascii=False)}\n\n",
            mimetype="text/event-stream", status=400,
        )

    if not all([ak, sk]):   return _err("请填写 AK/SK")
    if not name_prefix:     return _err("请填写配置名称")
    if not regions:         return _err("请至少选择一个区域")
    if not model_ids:       return _err("请至少选择一个 Claude 版本")
    if claude_45_only:
        invalid = [m for m in model_ids if not _is_claude_45_plus(m)]
        if invalid:         return _err(f"仅支持 Claude 4.5+，无效模型: {', '.join(invalid)}")

    total    = len(regions) * len(model_ids)
    multi    = total > 1
    tag_list = [{"key": k, "value": v} for k, v in tags_raw.items()] if tags_raw else []
    model_lookup = CLAUDE_45_BY_ID if claude_45_only else CLAUDE_BY_ID

    def _create_region(region):
        """在一个区域里依次创建所有模型，返回 list[row_dict]。"""
        rows = []
        try:
            br = _bedrock(ak, sk, region)
        except Exception as e:
            for mid in model_ids:
                ver = model_lookup.get(mid) or {}
                rows.append({
                    "region": region, "model_id": mid,
                    "model_label": ver.get("label", mid),
                    "name": _make_profile_name(name_prefix, region, mid, multi),
                    "ok": False, "error": _aws_error(e),
                })
            return rows

        # 懒加载：只有 sources 命中失败时才查一次
        _index_cache = {}

        def _get_index():
            if "v" not in _index_cache:
                try:
                    _index_cache["v"] = _build_model_source_index(br, region)
                except Exception:
                    _index_cache["v"] = {}
            return _index_cache["v"]

        for model_id in model_ids:
            ver = model_lookup.get(model_id)
            if not ver:
                rows.append({
                    "region": region, "model_id": model_id, "model_label": model_id,
                    "name": "", "ok": False, "error": "未知或不支持的模型版本",
                })
                continue

            name = _make_profile_name(name_prefix, region, model_id, multi)

            # 先尝试 sources 直接命中（不触发 AWS API）
            sources = ver.get("sources") or {}
            geo     = _region_geo(region)
            arn = source_id = None
            for key in ("global", geo):   # global 优先，覆盖区域最广
                pid = sources.get(key)
                if pid:
                    arn       = _inference_profile_arn(region, pid)
                    source_id = pid
                    break

            # fallback：查 AWS 系统 profile 索引
            if not arn:
                idx = _get_index()
                if model_id in idx:
                    arn = source_id = idx[model_id]

            if not arn:
                rows.append({
                    "region": region, "model_id": model_id,
                    "model_label": ver["label"], "name": name,
                    "ok": False,
                    "error": "该区域未找到可用的系统 Inference Profile",
                })
                continue

            try:
                params = {"inferenceProfileName": name, "modelSource": {"copyFrom": arn}}
                if description:
                    params["description"] = description
                if tag_list:
                    params["tags"] = tag_list
                resp        = br.create_inference_profile(**params)
                profile_arn = resp.get("inferenceProfileArn", "")
                source_type = _get_source_type(source_id)
                rows.append({
                    "region": region, "model_id": model_id,
                    "model_label": ver["label"], "name": name,
                    "ok": True,
                    "copyFrom": source_id or arn,
                    "sourceType": source_type,
                    "isGlobal": source_type == "global",
                    "inferenceProfileArn": profile_arn,
                    "inferenceProfileId": resp.get("inferenceProfileId", ""),
                    "status": resp.get("status", ""),
                    "tags": tags_raw,
                })
            except Exception as e:
                rows.append({
                    "region": region, "model_id": model_id,
                    "model_label": ver["label"], "name": name,
                    "ok": False, "error": _aws_error(e),
                })
        return rows

    def _generate():
        yield f"data: {json.dumps({'type':'start','total':total}, ensure_ascii=False)}\n\n"

        try:
            if user_id:
                _, err = _verify_account(ak, sk, user_id)
                if err:
                    yield f"data: {json.dumps({'type':'error','error':err}, ensure_ascii=False)}\n\n"
                    return
        except Exception as e:
            yield f"data: {json.dumps({'type':'error','error':_aws_error(e)}, ensure_ascii=False)}\n\n"
            return

        done    = 0
        # 并发数：区域数，最多 10 个线程（避免连接数爆炸）
        workers = min(len(regions), 10)

        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(_create_region, r): r for r in regions}
            for future in as_completed(futures):
                try:
                    rows = future.result()
                except Exception as e:
                    region = futures[future]
                    rows = [{"region": region, "model_id": mid,
                             "model_label": model_lookup.get(mid, {}).get("label", mid),
                             "name": _make_profile_name(name_prefix, region, mid, multi),
                             "ok": False, "error": _aws_error(e)}
                            for mid in model_ids]

                for row in rows:
                    done += 1
                    row.update({"type": "item", "done": done, "total": total})
                    yield f"data: {json.dumps(row, ensure_ascii=False)}\n\n"

        yield f"data: {json.dumps({'type':'done','total':total,'done':done}, ensure_ascii=False)}\n\n"

    return Response(
        stream_with_context(_generate()),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.route("/api/update_profile", methods=["POST"])
def update_profile():
    """更新配置标签（Bedrock 不支持直接修改名称/模型，需删除后重建）"""
    data = request.get_json() or {}
    ak, sk, user_id = _creds(data)
    region = (data.get("region") or "").strip()
    profile_arn = (data.get("inference_profile_arn") or "").strip()
    tags_raw = data.get("tags") or {}
    remove_tag_keys = data.get("remove_tag_keys") or []
    if not all([ak, sk, region, profile_arn]):
        return jsonify({"ok": False, "error": "参数不完整"}), 400
    try:
        if user_id:
            _, err = _verify_account(ak, sk, user_id)
            if err:
                return jsonify({"ok": False, "error": err}), 400
        br = _bedrock(ak, sk, region)
        if remove_tag_keys:
            br.untag_resource(resourceARN=profile_arn, tagKeys=remove_tag_keys)
        if tags_raw:
            br.tag_resource(
                resourceARN=profile_arn,
                tags=[{"key": k, "value": v} for k, v in tags_raw.items()],
            )
        return jsonify({"ok": True, "message": "标签已更新"})
    except Exception as e:
        return jsonify({"ok": False, "error": _aws_error(e)}), 400


@app.route("/api/delete_profile", methods=["POST"])
def delete_profile():
    data = request.get_json() or {}
    ak, sk, user_id = _creds(data)
    region = (data.get("region") or "").strip()
    profile_id = (data.get("inference_profile_arn") or data.get("inference_profile_id") or "").strip()
    if not all([ak, sk, region, profile_id]):
        return jsonify({"ok": False, "error": "参数不完整"}), 400
    try:
        if user_id:
            _, err = _verify_account(ak, sk, user_id)
            if err:
                return jsonify({"ok": False, "error": err}), 400
        br = _bedrock(ak, sk, region)
        br.delete_inference_profile(inferenceProfileIdentifier=profile_id)
        return jsonify({"ok": True, "message": "已删除"})
    except Exception as e:
        return jsonify({"ok": False, "error": _aws_error(e)}), 400


@app.route("/api/batch_list_profiles", methods=["POST"])
def batch_list_profiles():
    """多区域列出 APPLICATION inference profile（可按名称前缀过滤）"""
    data = request.get_json() or {}
    ak, sk, user_id = _creds(data)
    regions = [r.strip() for r in (data.get("regions") or []) if r and r.strip()]
    name_prefix = (data.get("name_prefix") or "").strip()
    if not all([ak, sk]):
        return jsonify({"ok": False, "error": "请填写 AK/SK"}), 400
    if not regions:
        return jsonify({"ok": False, "error": "请至少选择一个区域"}), 400
    try:
        if user_id:
            _, err = _verify_account(ak, sk, user_id)
            if err:
                return jsonify({"ok": False, "error": err}), 400
        profiles = []
        for region in regions:
            br = _bedrock(ak, sk, region)
            for p in _list_application_profiles(br, name_prefix or None):
                profiles.append({**p, "region": region})
        return jsonify({"ok": True, "total": len(profiles), "profiles": profiles})
    except Exception as e:
        return jsonify({"ok": False, "error": _aws_error(e)}), 400


@app.route("/api/batch_delete_profiles", methods=["POST"])
def batch_delete_profiles():
    """批量删除 inference profile（指定列表，或按区域 × 名称前缀扫描删除）"""
    data = request.get_json() or {}
    ak, sk, user_id = _creds(data)
    regions = [r.strip() for r in (data.get("regions") or []) if r and r.strip()]
    name_prefix = (data.get("name_prefix") or "").strip()
    items = data.get("profiles") or []

    if not all([ak, sk]):
        return jsonify({"ok": False, "error": "请填写 AK/SK"}), 400

    targets = []
    if items:
        for it in items:
            region = (it.get("region") or "").strip()
            pid = (it.get("inference_profile_arn") or it.get("inference_profile_id") or it.get("arn") or "").strip()
            if region and pid:
                targets.append({"region": region, "id": pid, "name": it.get("name", "")})
    elif name_prefix and regions:
        if len(name_prefix) < 2:
            return jsonify({"ok": False, "error": "名称前缀至少 2 个字符，避免误删"}), 400
        for region in regions:
            br = _bedrock(ak, sk, region)
            for p in _list_application_profiles(br, name_prefix):
                targets.append({
                    "region": region,
                    "id": p.get("arn") or p.get("id", ""),
                    "name": p.get("name", ""),
                })
    else:
        return jsonify({"ok": False, "error": "请指定要删除的配置列表，或填写名称前缀并选择区域"}), 400

    if not targets:
        return jsonify({"ok": True, "total": 0, "success": 0, "failed": 0, "results": [], "message": "未找到匹配的配置"})

    try:
        if user_id:
            _, err = _verify_account(ak, sk, user_id)
            if err:
                return jsonify({"ok": False, "error": err}), 400

        results = []
        clients = {}
        for t in targets:
            region = t["region"]
            pid = t["id"]
            if region not in clients:
                clients[region] = _bedrock(ak, sk, region)
            br = clients[region]
            try:
                br.delete_inference_profile(inferenceProfileIdentifier=pid)
                results.append({
                    "region": region,
                    "name": t.get("name", ""),
                    "inference_profile_arn": pid,
                    "ok": True,
                })
            except Exception as e:
                results.append({
                    "region": region,
                    "name": t.get("name", ""),
                    "inference_profile_arn": pid,
                    "ok": False,
                    "error": _aws_error(e),
                })

        ok_cnt = sum(1 for r in results if r["ok"])
        return jsonify({
            "ok": True,
            "total": len(results),
            "success": ok_cnt,
            "failed": len(results) - ok_cnt,
            "results": results,
        })
    except Exception as e:
        return jsonify({"ok": False, "error": _aws_error(e)}), 500


@app.route("/api/tag_profiles", methods=["POST"])
def tag_profiles():
    """批量标签操作：支持添加/删除标签"""
    data = request.get_json() or {}
    ak, sk, user_id = _creds(data)
    region = (data.get("region") or "").strip()
    resource_arns = data.get("resource_arns", [])
    tags_raw = data.get("tags", {})
    remove_tag_keys = data.get("remove_tag_keys", [])
    if not all([ak, sk, region]):
        return jsonify({"ok": False, "error": "参数不完整"}), 400
    if not resource_arns:
        return jsonify({"ok": False, "error": "请选择配置"}), 400
    if not tags_raw and not remove_tag_keys:
        return jsonify({"ok": False, "error": "请添加或者选择要删除的标签"}), 400
    tag_list = [{"key": k, "value": v} for k, v in tags_raw.items()]
    results = []
    try:
        if user_id:
            _, err = _verify_account(ak, sk, user_id)
            if err:
                return jsonify({"ok": False, "error": err}), 400
        br = _bedrock(ak, sk, region)
        for arn in resource_arns:
            try:
                if remove_tag_keys:
                    br.untag_resource(resourceARN=arn, tagKeys=remove_tag_keys)
                if tag_list:
                    br.tag_resource(resourceARN=arn, tags=tag_list)
                results.append({"arn": arn, "ok": True})
            except Exception as e:
                results.append({"arn": arn, "ok": False, "error": str(e)})
        ok_cnt = sum(1 for r in results if r["ok"])
        fail_cnt = len(results) - ok_cnt
        return jsonify({
            "ok": True,
            "total": len(results),
            "success": ok_cnt,
            "failed": fail_cnt,
            "details": results,
        })
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

@app.route("/api/test_profile", methods=["POST"])
def test_profile():
    data = request.get_json() or {}
    ak, sk, user_id = _creds(data)
    region = (data.get("region") or "").strip()
    profile_arn = (data.get("inference_profile_arn") or "").strip()
    do_invoke = bool(data.get("invoke", True))
    check_source = bool(data.get("check_source", False))
    if not all([ak, sk, region, profile_arn]):
        return jsonify({"ok": False, "error": "参数不完整"}), 400
    try:
        if user_id:
            _, err = _verify_account(ak, sk, user_id)
            if err:
                return jsonify({"ok": False, "error": err}), 400
        br = _bedrock(ak, sk, region)
        resp = br.get_inference_profile(inferenceProfileIdentifier=profile_arn)
        p = resp.get("inferenceProfile", resp)
        status = p.get("status", "UNKNOWN")
        profile_arn = p.get("inferenceProfileArn", profile_arn)
        result = {
            "ok": True,
            "available": status == "ACTIVE",
            "status": status,
            "inferenceProfileId": p.get("inferenceProfileId", ""),
            "inferenceProfileArn": profile_arn,
            "name": p.get("inferenceProfileName", ""),
            "type": p.get("type", ""),
            "invoke_ok": None,
            "invoke_error": None,
        }
        
        # 检查源类型
        if check_source:
            try:
                models = p.get("models", [])
                source_info = None
                if models:
                    first_model = models[0]
                    copy_from = first_model.get("modelArn", "")
                    # 直接把完整 ARN 传给 _get_source_type，它内部会处理
                    source_type = _get_source_type(copy_from)
                    source_info = {
                        "copyFrom": copy_from,
                        "sourceType": source_type,
                        "isGlobal": source_type == "global"
                    }
                
                if source_info:
                    result.update(source_info)
                else:
                    result.update({
                        "copyFrom": None,
                        "sourceType": "unknown",
                        "isGlobal": False
                    })
            except Exception as e:
                result.update({
                    "copyFrom": None,
                    "sourceType": "error",
                    "isGlobal": False,
                    "sourceError": str(e)
                })
        
        if do_invoke:
            if status != "ACTIVE":
                # Profile 本身不 ACTIVE，无需尝试调用
                result["invoke_ok"] = False
                result["invoke_error"] = f"Profile 状态为 {status}，无法调用"
                result["available"] = False
            else:
                try:
                    rt = _bedrock_runtime(ak, sk, region)
                    invoke_resp = rt.converse(
                        modelId=profile_arn,
                        messages=[{"role": "user", "content": [{"text": "hi"}]}],
                        inferenceConfig={"maxTokens": 8},
                    )
                    text = ""
                    for block in invoke_resp.get("output", {}).get("message", {}).get("content", []):
                        if "text" in block:
                            text += block["text"]
                    result["invoke_ok"] = True
                    result["invoke_preview"] = (text or "")[:80]
                    result["available"] = True   # 调用成功才算真正可用
                except Exception as e:
                    result["invoke_ok"] = False
                    result["invoke_error"] = _aws_error(e)
                    result["available"] = False  # 调用失败 = 不可用
        return jsonify(result)
    except botocore.exceptions.ClientError as e:
        code = e.response.get("Error", {}).get("Code", "")
        if code in ("ResourceNotFoundException", "NotFoundException"):
            return jsonify({"ok": True, "available": False, "status": "NOT_FOUND",
                            "error": "ARN 不存在或无访问权限"})
        return jsonify({"ok": False, "available": False, "error": _aws_error(e)})
    except Exception as e:
        return jsonify({"ok": False, "available": False, "error": _aws_error(e)})


@app.route("/api/test_model_id", methods=["POST"])
def test_model_id():
    """直接用 AK/SK + region + model_id 调用 bedrock-runtime，验证 model 是否可用
    
    改进：
    - 如果 model_id 不包含 global 前缀，自动添加 'global.' 来使用全局 inference profile
    - 同时尝试原始 model_id（如果是 foundation model 可能也支持）
    - 返回实际使用的 model_id 和前缀说明
    """
    data = request.get_json() or {}
    ak, sk, user_id = _creds(data)
    region = (data.get("region") or "").strip()
    model_id = (data.get("model_id") or "").strip()
    prompt = (data.get("prompt") or "hi").strip()
    
    if not all([ak, sk, region, model_id]):
        return jsonify({"ok": False, "error": "参数不完整"}), 400
    
    try:
        if user_id:
            _, err = _verify_account(ak, sk, user_id)
            if err:
                return jsonify({"ok": False, "error": err}), 400
        
        rt = _bedrock_runtime(ak, sk, region)
        
        # 候选 model_id 列表：优先使用 global，其次用原始 ID
        model_candidates = []
        
        # 如果还没有 global 前缀，优先尝试 global
        if not model_id.startswith("global.") and not model_id.startswith("arn:"):
            model_candidates.append(("global." + model_id, True))  # (model_id, is_global_inference_profile)
        
        model_candidates.append((model_id, False))  # 原始 model_id
        
        # 如果原始 ID 也没有前缀，还可以尝试其他地理前缀
        if not model_id.startswith(("global.", "us.", "eu.", "ap.", "arn:")):
            model_candidates.insert(1, ("us." + model_id, False))  # 尝试 US 前缀
        
        last_error = None
        used_model_id = None
        
        for candidate_id, is_global in model_candidates:
            try:
                invoke_resp = rt.converse(
                    modelId=candidate_id,
                    messages=[{"role": "user", "content": [{"text": prompt}]}],
                    inferenceConfig={"maxTokens": 32},
                )
                text = ""
                for block in invoke_resp.get("output", {}).get("message", {}).get("content", []):
                    if "text" in block:
                        text += block["text"]
                usage = invoke_resp.get("usage", {})
                used_model_id = candidate_id
                
                return jsonify({
                    "ok": True,
                    "invoke_ok": True,
                    "requested_model_id": model_id,
                    "used_model_id": used_model_id,
                    "is_global_inference_profile": is_global,
                    "prefix_applied": candidate_id != model_id,
                    "region": region,
                    "preview": text[:200],
                    "input_tokens": usage.get("inputTokens", 0),
                    "output_tokens": usage.get("outputTokens", 0),
                })
            except botocore.exceptions.ClientError as e:
                error_msg = _aws_error(e)
                last_error = {
                    "tried_model_id": candidate_id,
                    "error_code": e.response.get("Error", {}).get("Code", ""),
                    "error_msg": error_msg,
                }
                # 继续尝试下一个候选
                continue
            except Exception as e:
                last_error = {
                    "tried_model_id": candidate_id,
                    "error_code": "Exception",
                    "error_msg": str(e),
                }
                # 继续尝试下一个候选
                continue
        
        # 所有候选都失败了
        if last_error:
            return jsonify({
                "ok": False,
                "invoke_ok": False,
                "requested_model_id": model_id,
                "tried_candidates": [c[0] for c in model_candidates],
                "last_error": last_error,
                "region": region,
                "error": f"所有模型前缀都失败。最后尝试: {last_error.get('tried_model_id')} - {last_error.get('error_msg')}",
            }), 400
        else:
            return jsonify({
                "ok": False,
                "invoke_ok": False,
                "requested_model_id": model_id,
                "region": region,
                "error": "未知错误",
            }), 500
            
    except Exception as e:
        return jsonify({
            "ok": False,
            "invoke_ok": False,
            "model_id": model_id,
            "region": region,
            "error": str(e)
        }), 500


@app.route("/api/test_apikey", methods=["POST"])
def test_apikey():
    """使用 AWS Bedrock Long-term API Key 测试调用模型（支持 model_id 或 ARN）"""
    data = request.get_json() or {}
    api_key = (data.get("api_key") or "").strip()
    region  = (data.get("region") or "us-east-1").strip()
    # 支持 model_id 或 ARN，统一用 model_id 字段传入
    model_id = (data.get("model_id") or data.get("arn") or "anthropic.claude-opus-5").strip()
    prompt   = (data.get("prompt") or "hi").strip()

    if not api_key:
        return jsonify({"ok": False, "error": "请填写 API Key"}), 400
    if not model_id:
        return jsonify({"ok": False, "error": "请填写 Model ID 或 ARN"}), 400

    # 如果是 ARN，自动从中提取区域
    if model_id.startswith("arn:"):
        m = re.match(r"arn:aws:bedrock:([^:]+):", model_id)
        if m and not data.get("region"):
            region = m.group(1)

    try:
        endpoint = f"https://bedrock-runtime.{region}.amazonaws.com/model/{requests.utils.quote(model_id, safe='')}/converse"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        body = {
            "messages": [{"role": "user", "content": [{"text": prompt}]}],
            "inferenceConfig": {"maxTokens": 256},
        }
        resp = requests.post(endpoint, headers=headers, json=body, timeout=30)

        if resp.status_code == 200:
            result = resp.json()
            text = ""
            for block in result.get("output", {}).get("message", {}).get("content", []):
                if "text" in block:
                    text += block["text"]
            usage = result.get("usage", {})
            return jsonify({
                "ok": True,
                "invoke_ok": True,
                "model_id": model_id,
                "region": region,
                "response": text,
                "preview": text[:300],
                "input_tokens": usage.get("inputTokens", 0),
                "output_tokens": usage.get("outputTokens", 0),
            })
        else:
            try:
                err_body = resp.json()
                err_msg = err_body.get("message") or err_body.get("Message") or resp.text
            except Exception:
                err_msg = resp.text
            return jsonify({
                "ok": False,
                "invoke_ok": False,
                "status_code": resp.status_code,
                "error": f"HTTP {resp.status_code}: {err_msg}",
            })
    except Exception as e:
        return jsonify({"ok": False, "invoke_ok": False, "error": str(e)}), 500


# ──────────────────────────────────────────────────────────────────
# 默认 Model ID 配置 API
# ──────────────────────────────────────────────────────────────────

# 复用与创建配置页完全一致的模型列表（CLAUDE_VERSIONS）
DEFAULT_MODEL_BY_ID = {v["id"]: v for v in CLAUDE_VERSIONS}


@app.route("/api/default_model_list", methods=["GET"])
def default_model_list():
    """返回与创建配置页相同的模型列表（去掉初代 Claude 4）"""
    versions = [v for v in CLAUDE_VERSIONS if v["id"] not in CLAUDE_40_IDS]
    return jsonify({"ok": True, "versions": versions})


@app.route("/api/query_model_quotas", methods=["POST"])
def query_model_quotas():
    """批量查询 region × model 的 TPM/TPD 配额
    
    请求体：{
      access_key, secret_key,
      entries: [{region, model_id}]
    }
    
    返回：{
      ok: True,
      results: [{region, model_id, tpm, tpd, error}]
    }
    """
    import concurrent.futures as _cf
    data = request.get_json() or {}
    ak, sk, _ = _creds(data)
    entries = data.get("entries", [])
    
    if not all([ak, sk]):
        return jsonify({"ok": False, "error": "请填写 AK/SK"}), 400
    if not entries:
        return jsonify({"ok": False, "error": "无数据可查询"}), 400
    
    # 强制刷新 code_map（模型配额页「刷新配额代码」按钮）
    if data.get("force_refresh"):
        _refresh_code_map(ak, sk)
    else:
        # 确保 code_map 已加载，且包含 GPT/OpenAI 模型配额
        has_openai = any("openai" in k or ("gpt" in k and "anthropic" not in k) for k in _quota_code_map)
        # 账户级跨模型总 TPD 是新版 AWS 配额。旧缓存是在该功能上线前建立的，
        # 特征是：整个 code_map 里连一条 account-level/cross-model 的键都没有
        # （新版 AWS 一定会返回这类配额名，无论账户是否开通对应额度）。
        # 只有这种"旧格式缓存"才自动重建，避免账户本身无此额度时反复重建。
        cache_is_stale = _quota_code_map and not any(
            ("account-level" in k or "account level" in k
             or "cross-model" in k or "cross model" in k)
            for k in _quota_code_map
        )
        if not _quota_code_map or not has_openai or cache_is_stale:
            _build_code_map(ak, sk)
    
    def _format_quota(value):
        """格式化配额数值：统一以 M 为单位（保留必要小数位），小于 1M 则用 K"""
        if value is None:
            return ""
        try:
            num = float(value)
            if num == 0:
                return "0"
            if num >= 1_000_000:
                m = num / 1_000_000
                # 整数 M 不显示小数，否则保留 1 位
                if m == int(m):
                    return f"{int(m)}M"
                return f"{m:.1f}M"
            if num >= 1_000:
                k = num / 1_000
                if k == int(k):
                    return f"{int(k)}K"
                return f"{k:.1f}K"
            return str(int(num))
        except (ValueError, TypeError):
            return str(value)
    
    def _query_one(entry):
        region = entry.get("region", "")
        model_id = entry.get("model_id", "")
        result = {
            "region": region,
            "model_id": model_id,
            "tpm": "",
            "tpd": "",
            "error": "",
        }
        
        try:
            client = _get_client("service-quotas", ak, sk, region)

            # ── GPT/OpenAI 模型（openai. 前缀）──────────────────────
            if model_id.startswith("openai."):
                gpt_meta = GPT_MODEL_BY_ID.get(model_id) or {}
                # 优先用 quota_key（精确对应 AWS quota name），回退到 label
                qkey = (gpt_meta.get("quota_key") or gpt_meta.get("label", model_id.replace("openai.", ""))).lower()

                tpm_value = tpd_value = None

                # 按 Claude 侧同样的模式精确构造 quota name
                # 格式：
                #   "global cross-region model inference tokens per minute for {qkey}"
                #   "global cross-region model inference tokens per day for {qkey}"
                #   "cross-region model inference tokens per minute for {qkey}"
                #   "on-demand model inference tokens per minute for {qkey}"
                tpm_keys = [
                    f"global cross-region model inference tokens per minute for {qkey}",
                    f"cross-region model inference tokens per minute for {qkey}",
                    f"on-demand model inference tokens per minute for {qkey}",
                ]
                tpd_keys = [
                    f"global cross-region model inference tokens per day for {qkey}",
                    f"cross-region model inference tokens per day for {qkey}",
                    # doubled 版本作为 fallback（当没有 global cross-region 时使用）
                    f"model invocation max tokens per day for {qkey} (doubled for cross-region calls)",
                    f"on-demand model inference tokens per day for {qkey}",
                ]

                def _fetch_quota(code):
                    try:
                        v = client.get_service_quota(ServiceCode="bedrock", QuotaCode=code).get("Quota", {}).get("Value")
                        if v is None:
                            v = client.get_aws_default_service_quota(ServiceCode="bedrock", QuotaCode=code).get("Quota", {}).get("Value")
                        return v
                    except Exception:
                        return None

                for nm in tpm_keys:
                    code = _quota_code_map.get(nm)
                    if code:
                        v = _fetch_quota(code)
                        if v is not None:
                            tpm_value = v
                            break

                for nm in tpd_keys:
                    code = _quota_code_map.get(nm)
                    if code:
                        v = _fetch_quota(code)
                        if v is not None:
                            tpd_value = v
                            break

                if tpm_value is not None: result["tpm"] = _format_quota(tpm_value)
                if tpd_value is not None: result["tpd"] = _format_quota(tpd_value)
                if not result["tpm"] and not result["tpd"]:
                    result["error"] = f"未找到配额（quota_key={qkey}）"
                return result

            # ── Claude 模型（原有逻辑不变）───────────────────────────
            ver = CLAUDE_45_BY_ID.get(model_id) or {}
            label = ver.get("label", model_id).lower()
            
            # 生成多个 label 变体进行匹配
            label_variants = [label]
            
            if " v1" not in label:
                label_variants.append(f"{label} v1")
            
            label_no_claude = label.replace("claude ", "").strip()
            if label_no_claude != label:
                label_variants.append(label_no_claude)
                if " v1" not in label_no_claude:
                    label_variants.append(f"{label_no_claude} v1")
            
            # 对于新模型（如 Haiku 5.5），添加更多可能的命名格式
            if "sonnet" in label or "fable" in label or "opus" in label or "haiku" in label:
                import re as _re
                match = _re.search(r'(sonnet|fable|opus|haiku)\s+([\d.]+)', label_no_claude)
                if match:
                    model_type = match.group(1)
                    version = match.group(2)
                    # 添加不同格式：haiku 5.5, haiku 5-5, haiku-5-5, haiku55 等
                    short_label = f"{model_type} {version}"
                    if short_label not in label_variants:
                        label_variants.append(short_label)
                    # 添加破折号格式（AWS 可能用 5-5 而不是 5.5）
                    version_dash = version.replace(".", "-")
                    if version_dash != version:
                        label_variants.append(f"{model_type} {version_dash}")
                        label_variants.append(f"{model_type}-{version_dash}")
                    # 添加无分隔符格式
                    version_compact = version.replace(".", "")
                    if version_compact != version:
                        label_variants.append(f"{model_type}{version_compact}")
                        label_variants.append(f"{model_type} {version_compact}")
            
            tpm_value = None
            tpd_value = None
            
            # 尝试每个 label 变体
            for lbl in label_variants:
                if tpm_value and tpd_value:
                    break
                
                # TPM: 优先 global，回退 cross-region
                if not tpm_value:
                    tpm_global = f"global cross-region model inference tokens per minute for anthropic {lbl}".lower()
                    tpm_cross  = f"cross-region model inference tokens per minute for anthropic {lbl}".lower()
                    tpm_code = _quota_code_map.get(tpm_global) or _quota_code_map.get(tpm_cross)
                    
                    if tpm_code:
                        try:
                            resp = client.get_service_quota(ServiceCode="bedrock", QuotaCode=tpm_code)
                            val = resp.get("Quota", {}).get("Value")
                            if val is not None:
                                tpm_value = val
                        except Exception:
                            try:
                                resp = client.get_aws_default_service_quota(ServiceCode="bedrock", QuotaCode=tpm_code)
                                val = resp.get("Quota", {}).get("Value")
                                if val is not None:
                                    tpm_value = val
                            except Exception:
                                pass
                
                # TPD: 优先 global，回退 cross-region
                if not tpd_value:
                    tpd_global = f"global cross-region model inference tokens per day for anthropic {lbl}".lower()
                    tpd_cross  = f"model invocation max tokens per day for anthropic {lbl} (doubled for cross-region calls)".lower()
                    tpd_code = _quota_code_map.get(tpd_global) or _quota_code_map.get(tpd_cross)
                    
                    if tpd_code:
                        try:
                            resp = client.get_service_quota(ServiceCode="bedrock", QuotaCode=tpd_code)
                            val = resp.get("Quota", {}).get("Value")
                            if val is not None:
                                tpd_value = val
                        except Exception:
                            try:
                                resp = client.get_aws_default_service_quota(ServiceCode="bedrock", QuotaCode=tpd_code)
                                val = resp.get("Quota", {}).get("Value")
                                if val is not None:
                                    tpd_value = val
                            except Exception:
                                pass
            
            if tpm_value is not None:
                result["tpm"] = _format_quota(tpm_value)
            if tpd_value is not None:
                result["tpd"] = _format_quota(tpd_value)
            
            if not result["tpm"] and not result["tpd"]:
                # 调试信息：记录实际尝试的配额名
                result["error"] = f"未找到配额（尝试变体: {', '.join(label_variants[:3])}）"
        except Exception as e:
            result["error"] = _aws_error(e)
        
        return result
    
    results = []
    max_workers = min(50, len(entries))
    with _cf.ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = [pool.submit(_query_one, e) for e in entries]
        for future in _cf.as_completed(futures):
            try:
                results.append(future.result())
            except Exception:
                pass

    # ── 账户级跨模型总 TPD（新版 AWS Bedrock）─────────────────────
    # AWS 已取消按模型的 TPD，改为账户级共享总量：
    # "Cross-Model Account-Level Tokens Per Day"。按区域各查一次。
    account_tpd = []
    account_tpd_code = None
    for nm, code in _quota_code_map.items():
        if ("account-level" in nm or "account level" in nm
                or "cross-model" in nm or "cross model" in nm) and "tokens per day" in nm:
            account_tpd_code = code
            break

    if account_tpd_code:
        regions_seen = []
        for e in entries:
            r = e.get("region", "")
            if r and r not in regions_seen:
                regions_seen.append(r)

        def _query_account_tpd(region):
            try:
                cli = _get_client("service-quotas", ak, sk, region)
                v = None
                try:
                    v = cli.get_service_quota(ServiceCode="bedrock", QuotaCode=account_tpd_code).get("Quota", {}).get("Value")
                except Exception:
                    pass
                if v is None:
                    try:
                        v = cli.get_aws_default_service_quota(ServiceCode="bedrock", QuotaCode=account_tpd_code).get("Quota", {}).get("Value")
                    except Exception:
                        pass
                return {"region": region, "tpd": _format_quota(v) if v is not None else ""}
            except Exception:
                return {"region": region, "tpd": ""}

        with _cf.ThreadPoolExecutor(max_workers=min(10, len(regions_seen) or 1)) as pool:
            for future in _cf.as_completed([pool.submit(_query_account_tpd, r) for r in regions_seen]):
                try:
                    account_tpd.append(future.result())
                except Exception:
                    pass

    return jsonify({"ok": True, "results": results, "account_tpd": account_tpd})


@app.route("/api/verify_default_model", methods=["POST"])
def verify_default_model():
    """验证 AK/SK 并尝试用系统 Inference Profile ID 调用（converse 一次）确认可用性
    
    新版 Claude 4.x/4.5+ 不支持直接用 foundation model ID 调用，
    需要转换成系统 Inference Profile ID（us./eu./global. 前缀）
    """
    data = request.get_json() or {}
    ak, sk, _ = _creds(data)
    region = (data.get("region") or "us-east-1").strip()
    model_id = (data.get("model_id") or "").strip()

    if not all([ak, sk, region, model_id]):
        return jsonify({"ok": False, "error": "请填写 AK/SK、区域和模型 ID"}), 400

    try:
        _, err = _verify_account(ak, sk)
        if err:
            return jsonify({"ok": False, "error": err}), 400

        brt = _bedrock_runtime(ak, sk, region)

        # 把 foundation model ID 转成系统 Inference Profile ID
        # 优先 global，其次地理区域（us/eu）
        ver = CLAUDE_BY_ID.get(model_id) or CLAUDE_45_BY_ID.get(model_id)
        invoke_id = model_id  # 默认回退
        if ver:
            sources = ver.get("sources") or {}
            geo = _region_geo(region)
            for key in ("global", geo, "us", "eu"):
                pid = sources.get(key)
                if pid:
                    invoke_id = pid
                    break

        try:
            brt.converse(
                modelId=invoke_id,
                messages=[{"role": "user", "content": [{"text": "hi"}]}],
                inferenceConfig={"maxTokens": 10},
            )
            return jsonify({"ok": True, "model_id": model_id, "invoke_id": invoke_id, "region": region})
        except botocore.exceptions.ClientError as e:
            error_code = e.response.get("Error", {}).get("Code", "")
            error_msg = e.response.get("Error", {}).get("Message", "")
            
            # 根据错误类型提供诊断信息
            reason = ""
            if error_code == "ValidationException":
                reason = "模型在此区域不可用"
            elif error_code in ("AccessDenied", "AccessDeniedException", "UnauthorizedException"):
                reason = "访问权限不足 - IAM 用户缺少 bedrock:InvokeModel 权限"
            elif error_code in ("ThrottlingException", "TooManyRequestsException"):
                reason = "请求被限流，请稍候后重试"
            elif error_code == "ResourceNotFoundException":
                reason = "模型或 Inference Profile 不存在"
            elif "on-demand throughput" in error_msg or "isn't supported" in error_msg:
                reason = "无法直接调用 Foundation Model，需要使用 Inference Profile ID"
            else:
                reason = error_msg or error_code or "未知错误"
            
            return jsonify({
                "ok": False, 
                "error": _aws_error(e),
                "reason": reason,
                "error_code": error_code
            }), 400
    except Exception as e:
        return jsonify({
            "ok": False, 
            "error": _aws_error(e),
            "reason": str(e)
        }), 400


@app.route("/api/export_default_config_excel", methods=["POST"])
def export_default_config_excel():
    """将默认 Model ID 配置信息导出为 Excel。

    列说明（与 export_excel 保持一致风格）：
      A  AWS账户ID  ─ 合并
      B  登录URL    ─ 合并
      C  账号       ─ 合并（留空）
      D  密码       ─ 合并（留空）
      E  Access Key ─ 合并
      F  Secret Key ─ 合并
      G  模型类型   ─ 同模型连续行合并
      H  默认 Model ID ─ 同 Model ID 连续行合并
      I  区域       ─ 每行独立
      J  TPD        ─ 每行独立
      K  TPM        ─ 每行独立
      L  标签       ─ 连续相同标签合并
    """
    data = request.get_json() or {}
    entries = data.get("entries", [])           # [{region, model_id, tpd, tpm, tags}]
    account_id  = (data.get("account_id") or "").strip()
    access_key  = (data.get("access_key") or "").strip()
    secret_key  = (data.get("secret_key") or "").strip()

    if not entries:
        return jsonify({"ok": False, "error": "无数据可导出"}), 400

    login_url = (
        f"https://{account_id}.signin.aws.amazon.com/console"
        if account_id else ""
    )

    rows = []
    for e in entries:
        mid = e.get("model_id", "")
        # mid 可能是 global.anthropic.xxx 或 anthropic.xxx，都要能查到 meta
        # 先直接查，查不到就去掉前缀再查
        meta = DEFAULT_MODEL_BY_ID.get(mid) or {}
        if not meta:
            for prefix in ("global.", "us.", "eu.", "jp.", "au."):
                if mid.startswith(prefix):
                    base = mid[len(prefix):]
                    meta = DEFAULT_MODEL_BY_ID.get(base) or CLAUDE_BY_ID.get(base) or {}
                    break
        label = meta.get("label") or mid
        region = e.get("region", "")
        tpd = e.get("tpd", "")
        tpm = e.get("tpm", "")
        tags_dict = e.get("tags") or {}
        tags_str = ", ".join(f"{k}={v}" for k, v in tags_dict.items()) if tags_dict else ""

        # 如果传入的已经是带前缀的 ID，直接使用；否则从 sources 里找 global
        if mid.startswith(("global.", "us.", "eu.", "jp.", "au.")):
            display_id = mid
        else:
            sources = meta.get("sources") or {}
            geo = _region_geo(region)
            display_id = mid
            for key in ("global", geo, "us", "eu"):
                pid = sources.get(key)
                if pid:
                    display_id = pid
                    break

        rows.append({
            "account_id": account_id,
            "login_url":  login_url,
            "username":   "",
            "password":   "",
            "access_key": access_key,
            "secret_key": secret_key,
            "model_label":label,
            "model_id":   display_id,
            "region":     region,
            "tpd":        tpd,
            "tpm":        tpm,
            "tags":       tags_str,
        })

    # 按模型类型 → Model ID → 区域排序
    rows.sort(key=lambda x: (x["model_label"], x["model_id"], x["region"]))

    wb = Workbook()
    ws = wb.active
    ws.title = "Default Model Config"

    hdr_font    = Font(name="Calibri", size=11, bold=False)
    hdr_align   = Alignment(horizontal="center", vertical="center", wrap_text=True)
    val_align   = Alignment(horizontal="left",   vertical="center", wrap_text=False)
    center_align= Alignment(horizontal="center", vertical="center", wrap_text=True)

    def _border(top="thin", bottom="thin", left="thin", right="thin"):
        def _side(s):
            return Side(style=s) if s else Side(style=None)
        return Border(left=_side(left), right=_side(right),
                      top=_side(top),   bottom=_side(bottom))

    full_border = _border()

    headers = ["AWS账户ID", "登录URL", "账号", "密码", "Access Key", "Secret Key",
               "模型类型", "默认 Model ID", "区域", "单模型TPD", "TPM", "标签"]
    ncol = len(headers)

    # ── 顶部：账户级跨模型总 TPD 说明区（先于主表，一进 Excel 先看到）──
    account_tpd = data.get("account_tpd") or []   # [{region, tpd}]
    note_font  = Font(name="Calibri", size=11, bold=True, color="1E40AF")
    note_fill  = PatternFill("solid", fgColor="EFF6FF")
    header_row = 1

    if account_tpd:
        # 标题行（跨全部列合并）
        title_cell = ws.cell(
            row=1, column=1,
            value="账户级每日 Token 总额（TPD）— 账户下所有模型共享，非每个模型各自拥有"
        )
        title_cell.font = note_font
        title_cell.alignment = val_align
        ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=ncol)
        for ci in range(1, ncol + 1):
            ws.cell(row=1, column=ci).fill = note_fill
            ws.cell(row=1, column=ci).border = full_border
        ws.row_dimensions[1].height = 22

        # 小表头：区域 | 账户共享每日 Token 总额
        sub_hdr_row = 2
        c1 = ws.cell(row=sub_hdr_row, column=1, value="区域")
        c1.font = hdr_font; c1.alignment = hdr_align; c1.border = full_border
        c2 = ws.cell(row=sub_hdr_row, column=2, value="账户共享每日 Token 总额（所有模型合计）")
        c2.font = hdr_font; c2.alignment = hdr_align; c2.border = full_border
        ws.merge_cells(start_row=sub_hdr_row, start_column=2, end_row=sub_hdr_row, end_column=ncol)
        for ci in range(1, ncol + 1):
            ws.cell(row=sub_hdr_row, column=ci).border = full_border

        # 各区域账户级 TPD 明细
        for k, item in enumerate(account_tpd):
            r = sub_hdr_row + 1 + k
            rc = ws.cell(row=r, column=1, value=item.get("region", ""))
            rc.alignment = center_align; rc.border = full_border
            vc = ws.cell(row=r, column=2, value=item.get("tpd", ""))
            vc.alignment = val_align; vc.border = full_border
            ws.merge_cells(start_row=r, start_column=2, end_row=r, end_column=ncol)
            for ci in range(1, ncol + 1):
                ws.cell(row=r, column=ci).border = full_border

        # 主表头行 = 说明区之后 + 空一行
        header_row = sub_hdr_row + len(account_tpd) + 2

    # ── 主表头 ────────────────────────────────────────────────
    for ci, h in enumerate(headers, 1):
        cell = ws.cell(row=header_row, column=ci, value=h)
        cell.font      = hdr_font
        cell.alignment = hdr_align
        cell.border    = full_border
    ws.row_dimensions[header_row].height = 20

    # 居中列：C(3) D(4) G(7) H(8) I(9)
    CENTER_COLS = {3, 4, 7, 8, 9}
    data_start  = header_row + 1
    total_rows  = len(rows)

    for ri, row in enumerate(rows):
        excel_row = data_start + ri
        values = [
            row["account_id"],
            row["login_url"],
            row["username"],
            row["password"],
            row["access_key"],
            row["secret_key"],
            row["model_label"],
            row["model_id"],
            row["region"],
            row["tpd"],
            row["tpm"],
            row["tags"],
        ]
        for ci, val in enumerate(values, 1):
            cell = ws.cell(row=excel_row, column=ci, value=val)
            cell.border    = full_border
            cell.alignment = center_align if ci in CENTER_COLS else val_align

    # ── 列宽 ─────────────────────────────────────────────────
    MIN_WIDTHS = {3: 20, 4: 20}
    col_letters = [chr(64 + i) for i in range(1, len(headers) + 1)]
    for ci, col_letter in enumerate(col_letters, 1):
        max_len = len(headers[ci - 1])
        for row in rows:
            vals = [row["account_id"], row["login_url"], row["username"],
                    row["password"],   row["access_key"], row["secret_key"],
                    row["model_label"], row["model_id"], row["region"],
                    row["tpd"],        row["tpm"],        row["tags"]]
            max_len = max(max_len, len(str(vals[ci - 1]) if vals[ci - 1] else ""))
        width = min(max_len + 4, 80)
        width = max(width, MIN_WIDTHS.get(ci, 0))
        ws.column_dimensions[col_letter].width = width

    # ── 合并辅助函数（复用与 export_excel 相同逻辑） ──────────
    def _apply_merge(r1, r2, col, value, align):
        if r1 == r2:
            return
        ws.merge_cells(start_row=r1, start_column=col,
                       end_row=r2,   end_column=col)
        top_cell = ws.cell(row=r1, column=col, value=value)
        top_cell.alignment = align
        for r in range(r1, r2 + 1):
            top    = "thin" if r == r1 else None
            bottom = "thin" if r == r2 else None
            ws.cell(row=r, column=col).border = _border(
                top=top, bottom=bottom, left="thin", right="thin")

    # ── A-F：全部数据行合并 ───────────────────────────────────
    last_data = data_start + total_rows - 1
    if total_rows > 1:
        _apply_merge(data_start, last_data, 1, account_id,  center_align)
        _apply_merge(data_start, last_data, 2, login_url,   center_align)
        _apply_merge(data_start, last_data, 3, "",           center_align)
        _apply_merge(data_start, last_data, 4, "",           center_align)
        _apply_merge(data_start, last_data, 5, access_key,  center_align)
        _apply_merge(data_start, last_data, 6, secret_key,  center_align)

    # ── G（模型类型）：同模型连续行合并 ──────────────────────
    i = 0
    while i < total_rows:
        j = i + 1
        while j < total_rows and rows[j]["model_label"] == rows[i]["model_label"]:
            j += 1
        r1, r2 = data_start + i, data_start + j - 1
        _apply_merge(r1, r2, 7, rows[i]["model_label"], center_align)
        i = j

    # ── H（Model ID）：同 Model ID 连续行合并 ──────────────────────
    i = 0
    while i < total_rows:
        j = i + 1
        while j < total_rows and rows[j]["model_id"] == rows[i]["model_id"]:
            j += 1
        r1, r2 = data_start + i, data_start + j - 1
        _apply_merge(r1, r2, 8, rows[i]["model_id"], center_align)
        i = j

    # ── L（标签）：连续相同标签行合并 ────────────────────────────
    i = 0
    while i < total_rows:
        j = i + 1
        while j < total_rows and rows[j]["tags"] == rows[i]["tags"]:
            j += 1
        r1, r2 = data_start + i, data_start + j - 1
        _apply_merge(r1, r2, 12, rows[i]["tags"], center_align)
        i = j

    ws.freeze_panes = f"A{data_start}"

    output = BytesIO()
    wb.save(output)
    output.seek(0)

    date_str = datetime.now().strftime("%Y%m%d")
    filename = (
        f"AWS-Bedrock-Default-{account_id}-{date_str}.xlsx"
        if account_id
        else f"AWS-Bedrock-Default-{date_str}.xlsx"
    )
    return send_file(
        output,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        as_attachment=True,
        download_name=filename,
    )


@app.route("/api/export_excel", methods=["POST"])
def export_excel():
    """导出批量创建结果为格式化 Excel，带单元格合并。

    列顺序：
      A  AWS账户ID  ─ 全部数据行合并（同一账户）
      B  登录URL    ─ 全部数据行合并
      C  账号       ─ 全部数据行合并（留空，用户填）
      D  密码       ─ 全部数据行合并（留空，用户填）
      E  Access Key ─ 全部数据行合并
      F  Secret Key ─ 全部数据行合并
      G  模型类型   ─ 同一模型的连续行合并
      H  区域       ─ 每行独立
      I  模型ARN    ─ 每行独立
      J  标签       ─ 连续相同标签的行合并
    """
    data = request.get_json() or {}
    raw_results = data.get("results", [])
    account_id  = (data.get("account_id") or "").strip()
    access_key  = (data.get("access_key") or "").strip()
    secret_key  = (data.get("secret_key") or "").strip()

    if not raw_results:
        return jsonify({"ok": False, "error": "无数据可导出"}), 400

    # ── 预处理：计算每行的展示值 ──────────────────────────────
    login_url = (
        f"https://{account_id}.signin.aws.amazon.com/console"
        if account_id else ""
    )

    def _tags_str(r):
        if not r.get("ok"):
            return ""
        tags_raw = r.get("tags") or {}
        if isinstance(tags_raw, dict):
            return ", ".join(f"{k}={v}" for k, v in tags_raw.items())
        if isinstance(tags_raw, list):
            return ", ".join(
                f"{t.get('key','')}={t.get('value','')}" for t in tags_raw
            )
        return ""

    rows = []   # list of dicts, one per result row
    for r in raw_results:
        rows.append({
            "account_id":  account_id,
            "login_url":   login_url,
            "username":    "",           # C 留空
            "password":    "",           # D 留空
            "access_key":  access_key,   # E
            "secret_key":  secret_key,   # F
            "model_label": r.get("model_label", r.get("model_id", "")),
            "region":      r.get("region", ""),
            "arn":         r.get("inferenceProfileArn", "") if r.get("ok")
                           else r.get("error", ""),
            "tags":        _tags_str(r),
            "ok":          bool(r.get("ok")),
        })

    # ── 按模型类型排序，相同模型的行聚在一起，再按区域排序 ──
    rows.sort(key=lambda x: (x["model_label"], x["region"]))

    # ── 工作簿 & 样式 ────────────────────────────────────────
    wb = Workbook()
    ws = wb.active
    ws.title = "Inference Profiles"

    # 表头：不加粗，居中
    hdr_font  = Font(name="Calibri", size=11, bold=False)
    hdr_align = Alignment(horizontal="center", vertical="center", wrap_text=True)

    # 普通数据：左对齐
    val_align   = Alignment(horizontal="left",   vertical="center", wrap_text=False)
    # 居中对齐（合并列、账号密码、区域/模型/标签）
    center_align = Alignment(horizontal="center", vertical="center", wrap_text=True)

    def _border(top="thin", bottom="thin", left="thin", right="thin"):
        def _side(s):
            return Side(style=s) if s else Side(style=None)
        return Border(left=_side(left), right=_side(right),
                      top=_side(top),   bottom=_side(bottom))

    full_border = _border()
    err_font    = Font(name="Calibri", italic=True)

    # ── 表头（行 1） ─────────────────────────────────────────
    headers = ["AWS账户ID", "登录URL", "账号", "密码", "Access Key", "Secret Key",
               "模型类型", "区域", "模型ARN", "标签"]

    for ci, h in enumerate(headers, 1):
        cell = ws.cell(row=1, column=ci, value=h)
        cell.font      = hdr_font
        cell.alignment = hdr_align
        cell.border    = full_border
    ws.row_dimensions[1].height = 20

    # ── 写入数据（行 2 起） ──────────────────────────────────
    data_start = 2
    total_rows = len(rows)

    # 居中列：C(3)账号  D(4)密码  G(7)模型类型  H(8)区域  J(10)标签
    CENTER_COLS = {3, 4, 7, 8, 10}

    for ri, row in enumerate(rows):
        excel_row = data_start + ri
        values = [
            row["account_id"],  # A 1
            row["login_url"],   # B 2
            row["username"],    # C 3
            row["password"],    # D 4
            row["access_key"],  # E 5
            row["secret_key"],  # F 6
            row["model_label"], # G 7
            row["region"],      # H 8
            row["arn"],         # I 9
            row["tags"],        # J 10
        ]
        for ci, val in enumerate(values, 1):
            cell = ws.cell(row=excel_row, column=ci, value=val)
            cell.border    = full_border
            cell.alignment = center_align if ci in CENTER_COLS else val_align
            if ci == 9 and not row["ok"]:
                cell.font = err_font

    # ── 列宽：按内容自动计算，账号(C)/密码(D) 至少预留 20 ──────
    # 固定最小宽度（保证空列可用）
    MIN_WIDTHS = {3: 20, 4: 20}   # C=账号, D=密码

    col_letters = [chr(64 + i) for i in range(1, len(headers) + 1)]
    for ci, col_letter in enumerate(col_letters, 1):
        max_len = len(headers[ci - 1])
        for row in rows:
            cell_values = [
                row["account_id"], row["login_url"], row["username"],
                row["password"],   row["access_key"], row["secret_key"],
                row["model_label"], row["region"], row["arn"], row["tags"],
            ]
            cell_val = str(cell_values[ci - 1]) if cell_values[ci - 1] else ""
            max_len = max(max_len, len(cell_val))
        width = min(max_len + 4, 80)
        width = max(width, MIN_WIDTHS.get(ci, 0))
        ws.column_dimensions[col_letter].width = width

    # ── 合并辅助函数 ─────────────────────────────────────────
    def _apply_merge(ws, r1, r2, col, value, align, fill=None, font=None):
        """合并 (r1, col) ~ (r2, col)，写入值并补边框。"""
        if r1 == r2:
            # 单行不需要合并，但确保对齐已经在写入时设置
            return
        ws.merge_cells(
            start_row=r1, start_column=col,
            end_row=r2,   end_column=col
        )
        top_cell = ws.cell(row=r1, column=col, value=value)
        top_cell.alignment = align
        if fill:
            top_cell.fill = fill
        if font:
            top_cell.font = font
        # 合并区域外围补全边框（openpyxl 合并后内部格会丢边框）
        for r in range(r1, r2 + 1):
            top    = "thin" if r == r1 else None
            bottom = "thin" if r == r2 else None
            ws.cell(row=r, column=col).border = _border(
                top=top, bottom=bottom, left="thin", right="thin"
            )

    # ── A/B/C/D/E/F：全部数据行合并 ─────────────────────────
    last_data = data_start + total_rows - 1
    if total_rows > 1:
        _apply_merge(ws, data_start, last_data, 1, account_id, center_align)
        _apply_merge(ws, data_start, last_data, 2, login_url,  center_align)
        _apply_merge(ws, data_start, last_data, 3, "",         center_align)
        _apply_merge(ws, data_start, last_data, 4, "",         center_align)
        _apply_merge(ws, data_start, last_data, 5, access_key, center_align)
        _apply_merge(ws, data_start, last_data, 6, secret_key, center_align)

    # ── G（模型类型）：同一模型连续行合并 ────────────────────
    i = 0
    while i < total_rows:
        j = i + 1
        while j < total_rows and rows[j]["model_label"] == rows[i]["model_label"]:
            j += 1
        r1, r2 = data_start + i, data_start + j - 1
        _apply_merge(ws, r1, r2, 7, rows[i]["model_label"], center_align)
        i = j

    # ── J（标签）：连续相同标签行合并 ────────────────────────
    i = 0
    while i < total_rows:
        j = i + 1
        while j < total_rows and rows[j]["tags"] == rows[i]["tags"]:
            j += 1
        r1, r2 = data_start + i, data_start + j - 1
        _apply_merge(ws, r1, r2, 10, rows[i]["tags"], center_align)
        i = j

    # ── 冻结首行 ─────────────────────────────────────────────
    ws.freeze_panes = "A2"

    # ── 输出 ─────────────────────────────────────────────────
    output = BytesIO()
    wb.save(output)
    output.seek(0)

    date_str = datetime.now().strftime("%Y%m%d")
    filename = (
        f"AWS-Bedrock-Arn-{account_id}-{date_str}.xlsx"
        if account_id
        else f"AWS-Bedrock-Arn-{date_str}.xlsx"
    )
    return send_file(
        output,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        as_attachment=True,
        download_name=filename,
    )

@app.route("/quotas")
def quotas_page():
    return render_template("quotas.html")


@app.route("/api/export_quotas_excel", methods=["POST"])
def export_quotas_excel():
    """将配额查询结果导出为格式化 Excel"""
    data       = request.get_json(force=True) or {}
    rows       = data.get("rows") or []
    account_id = (data.get("account_id") or "").strip()
    use_global = bool(data.get("use_global", False))

    if not rows:
        return jsonify({"ok": False, "error": "无数据"}), 400

    # ── 解析并聚合：(region, model) → {tpd, tpm} ──────────────
    def _parse_name(name):
        n = name or ""
        m = re.search(r"\bfor\s+(.+)$", n, re.I)
        model = m.group(1).strip() if m else n
        model = re.sub(r"(?i)^anthropic\s+", "", model).strip()
        nl = n.lower()
        if   re.search(r"tokens per day",      nl): qtype = "TPD"
        elif re.search(r"tokens per minute",   nl): qtype = "TPM"
        elif re.search(r"requests per minute", nl): qtype = "RPM"
        else: qtype = "OTHER"
        return model, qtype

    agg = {}
    region_order = []
    for row in rows:
        region = row.get("region", "")
        model, qtype = _parse_name(row.get("name", ""))
        key = (region, model)
        if key not in agg:
            agg[key] = {"tpd": None, "tpm": None, "rpm": None}
            if region not in region_order:
                region_order.append(region)
        if qtype == "TPD":
            agg[key]["tpd"] = row.get("value")
        elif qtype == "TPM":
            agg[key]["tpm"] = row.get("value")
        elif qtype == "RPM":
            agg[key]["rpm"] = row.get("value")

    sorted_keys = []
    for region in region_order:
        region_keys = sorted([k for k in agg if k[0] == region], key=lambda x: x[1])
        sorted_keys.extend(region_keys)

    # 判断是否有任何 RPM 数据
    has_rpm = any(v["rpm"] is not None for v in agg.values())

    # ── 构建 Excel ────────────────────────────────────────────
    wb = Workbook()
    ws = wb.active
    ws.title = "配额汇总"

    from openpyxl.styles import Font, Alignment, Border, Side
    from openpyxl.utils import get_column_letter

    thin   = Side(style="thin", color="000000")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    center = Alignment(horizontal="center", vertical="center")
    left   = Alignment(horizontal="left",   vertical="center")
    num_fmt = '#,##0'

    # ── 第1行：列标题 ─────────────────────────────────────────
    headers = ["AWS ID", "区域", "模型名称", "TPD", "TPM"]
    if has_rpm:
        headers.append("RPM")
    for col, h in enumerate(headers, start=1):
        c = ws.cell(row=1, column=col, value=h)
        c.font      = Font(bold=True)
        c.alignment = center
        c.border    = border
    ws.row_dimensions[1].height = 18

    # ── 数据行 ────────────────────────────────────────────────
    for i, key in enumerate(sorted_keys):
        region, model = key
        vals = agg[key]
        r = i + 2  # 数据从第2行开始

        ws.cell(row=r, column=1, value=account_id).border = border
        ws.cell(row=r, column=1).alignment = center

        region_first = (i == 0 or sorted_keys[i-1][0] != region)
        ws.cell(row=r, column=2, value=region if region_first else "").border = border
        ws.cell(row=r, column=2).alignment = left

        ws.cell(row=r, column=3, value=model).border = border
        ws.cell(row=r, column=3).alignment = left

        num_cols = [(4, vals["tpd"]), (5, vals["tpm"])]
        if has_rpm:
            num_cols.append((6, vals["rpm"]))
        for col, val in num_cols:
            c = ws.cell(row=r, column=col)
            c.value = val if val is not None else "—"
            c.alignment = center
            c.border = border
            if val is not None:
                c.number_format = num_fmt

        ws.row_dimensions[r].height = 16

    # ── 合并 AWS ID 列（全部数据行合并为一格）────────────────
    total_data = len(sorted_keys)
    if total_data > 1:
        ws.merge_cells(start_row=2, start_column=1,
                       end_row=1 + total_data, end_column=1)
        merged = ws["A2"]
        merged.alignment = center
        merged.border    = border

    # ── 合并区域列（相同区域的行合并）───────────────────────
    if sorted_keys:
        merge_start = 2
        cur_region  = sorted_keys[0][0]
        for i in range(1, len(sorted_keys)):
            if sorted_keys[i][0] != cur_region:
                end_row = i + 1        # excel row = i(0-based)+2-1 = i+1
                if end_row >= merge_start:
                    ws.merge_cells(start_row=merge_start, start_column=2,
                                   end_row=end_row,        end_column=2)
                    c = ws.cell(row=merge_start, column=2)
                    c.alignment = left
                    c.border    = border
                merge_start = i + 2
                cur_region  = sorted_keys[i][0]
        # 最后一组
        last_row = len(sorted_keys) + 1
        if last_row >= merge_start:
            ws.merge_cells(start_row=merge_start, start_column=2,
                           end_row=last_row,      end_column=2)
            c = ws.cell(row=merge_start, column=2)
            c.alignment = left
            c.border    = border

    # ── 列宽 ─────────────────────────────────────────────────
    col_widths = [16, 16, 38, 16, 16]
    if has_rpm:
        col_widths.append(16)
    for i, w in enumerate(col_widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w

    ws.freeze_panes = "A2"

    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)

    from datetime import datetime as _dt
    ts = _dt.now().strftime("%Y%m%d")
    fname = f"bedrock-quotas-{account_id}-{ts}.xlsx"

    return send_file(
        buf,
        as_attachment=True,
        download_name=fname,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


# ── 持久化 code_map（写到 outputs/quota_codes.json，跨重启复用）────
import json as _json
import os as _os
import time as _time
import concurrent.futures as _cf

_CODE_MAP_PATH = _os.path.join(_os.path.dirname(__file__), "outputs", "quota_codes.json")
_quota_code_map: dict = {}   # lower(name) → QuotaCode，全局内存
_quota_value_map: dict = {}  # lower(name) → {value, default}，全局内存
_quota_code_loaded = False

def _load_code_map_from_disk():
    global _quota_code_map, _quota_value_map, _quota_code_loaded
    if _quota_code_loaded:
        return
    try:
        if _os.path.exists(_CODE_MAP_PATH):
            with open(_CODE_MAP_PATH, "r", encoding="utf-8") as f:
                data = _json.load(f)
            # 兼容旧格式（纯 code_map）和新格式（含 _values）
            if "_values" in data:
                _quota_value_map = data.pop("_values")
                _quota_code_map = data
            else:
                _quota_code_map = data
    except Exception:
        pass
    _quota_code_loaded = True

def _save_code_map_to_disk():
    try:
        _os.makedirs(_os.path.dirname(_CODE_MAP_PATH), exist_ok=True)
        data = dict(_quota_code_map)
        data["_values"] = _quota_value_map
        with open(_CODE_MAP_PATH, "w", encoding="utf-8") as f:
            _json.dump(data, f, ensure_ascii=False)
    except Exception:
        pass

def _build_code_map(ak, sk):
    """建立 quota code_map，同时查默认配额和账户配额，写入磁盘
    同时建立 _quota_value_map 存储实际配额值，避免查询时重复调用 API。
    """
    global _quota_code_map, _quota_value_map
    new_map = {}
    new_val_map = {}  # nl -> {"value": float|None, "default": float|None}

    EXCLUDE_KEYWORDS = [
        "batch", "customization", "latency-optimized", "provisioned",
        "sum of in-progress", "records per", "minimum number",
    ]

    def _collect(paginator_name, is_actual):
        """is_actual=True 表示 list_service_quotas，直接携带账户实际值"""
        try:
            client = _get_client("service-quotas", ak, sk, "us-east-1")
            paginator = client.get_paginator(paginator_name)
            for attempt in range(3):
                try:
                    for page in paginator.paginate(ServiceCode="bedrock"):
                        for q in page.get("Quotas", []):
                            name = q.get("QuotaName", "")
                            nl = name.lower()
                            code = q.get("QuotaCode")
                            if not code:
                                continue
                            # 账户级跨模型总配额（新版 AWS Bedrock）：
                            # "Cross-Model Account-Level Tokens Per Day" 等，
                            # 不含具体模型名，需单独放行。
                            is_account_level = ("account-level" in nl or "account level" in nl
                                                or "cross-model" in nl or "cross model" in nl)
                            if not is_account_level and not ("claude" in nl or "anthropic" in nl
                                    or "openai" in nl or "gpt" in nl):
                                continue
                            if any(kw in nl for kw in EXCLUDE_KEYWORDS):
                                continue
                            # bedrock-mantle: 只保留 input，跳过 output（避免 TPM 重复）
                            if "[bedrock-mantle endpoint]" in nl and "output tokens per minute" in nl:
                                continue
                            # bedrock-mantle input → 重命名为标准 TPM 格式，方便 parseQuotaName
                            if "[bedrock-mantle endpoint]" in nl and "input tokens per minute" in nl:
                                # "[bedrock-mantle endpoint] input tokens per minute for gpt-5.5"
                                # → "bedrock-mantle tokens per minute for gpt-5.5"
                                import re as _re
                                m = _re.search(r'for (.+)$', nl)
                                if m:
                                    nl = f"bedrock-mantle tokens per minute for {m.group(1).strip()}"
                            new_map[nl] = code
                            # 存 value
                            val = q.get("Value")
                            if nl not in new_val_map:
                                new_val_map[nl] = {"value": None, "default": None}
                            if is_actual and val is not None:
                                new_val_map[nl]["value"] = val
                            elif not is_actual and val is not None:
                                new_val_map[nl]["default"] = val
                    break
                except botocore.exceptions.ClientError as e:
                    if e.response.get("Error", {}).get("Code") in (
                            "ThrottlingException", "TooManyRequestsException", "RequestLimitExceeded"):
                        import time as _t
                        _t.sleep(2 ** (attempt + 1))
                        continue
                    break
        except Exception:
            pass

    import concurrent.futures as _cf2
    with _cf2.ThreadPoolExecutor(max_workers=2) as pool:
        pool.submit(_collect, "list_aws_default_service_quotas", False)
        pool.submit(_collect, "list_service_quotas", True)

    if new_map:
        _quota_code_map = new_map
        _quota_value_map = new_val_map
        _save_code_map_to_disk()



def _refresh_code_map(ak, sk):
    """强制重新从 AWS 拉取最新配额代码（忽略缓存）"""
    global _quota_code_map, _quota_code_loaded
    _quota_code_loaded = False
    _quota_code_map = {}
    _build_code_map(ak, sk)

# 应用启动时从磁盘加载
_load_code_map_from_disk()


@app.route("/api/query_quotas", methods=["POST"])
def query_quotas():
    """查询 Bedrock Claude 配额 — 支持多区域并发"""
    import concurrent.futures as _cf2
    data        = request.get_json(force=True) or {}
    ak, sk, _   = _creds(data)
    regions_raw = data.get("regions") or ([data.get("region")] if data.get("region") else [])
    regions     = [r.strip() for r in regions_raw if r and r.strip()]
    quota_types = data.get("quota_types") or []
    sel_models  = data.get("models") or []
    use_global  = bool(data.get("use_global", False))
    force_refresh = bool(data.get("force_refresh", False))

    if not ak or not sk:
        return jsonify({"ok": False, "error": "请提供 access_key 和 secret_key"})
    if not regions:
        return jsonify({"ok": False, "error": "请选择区域"})

    TYPE_KEYWORDS = {
        "tpm": "tokens per minute",
        "tpd": "tokens per day",
        "rpm": "requests per minute",
    }
    type_filters = [TYPE_KEYWORDS[t.lower()] for t in quota_types if t.lower() in TYPE_KEYWORDS]
    EXCLUDE_KEYWORDS = ["latency-optimized", "provisioned", "batch inference", "customization",
                        "minimum number", "records per", "sum of in-progress"]
    # 注：不排除 [bedrock-mantle endpoint]（GPT-5.5/5.4 等只有这种格式的配额）
    # 也不排除 on-demand 和 doubled for cross-region（GPT OSS 和 GPT-5.6 的配额格式）

    # 强制刷新或按需加载 code_map
    if force_refresh:
        _refresh_code_map(ak, sk)
    else:
        _load_code_map_from_disk()
        if not _quota_code_map:
            _build_code_map(ak, sk)
            if not _quota_code_map:
                return jsonify({"ok": False, "error": "无法获取配额代码映射，请稍后重试"})

    # 把模型 label 转成更宽泛的关键词进行匹配
    # 例如 "Claude Sonnet 5" → ["sonnet 5"]
    # 例如 "Claude Sonnet 4.5" → ["sonnet 4.5"]
    def _model_keywords(label):
        """从 label 提取 quota name 里会出现的关键词"""
        s = label.lower().replace("claude ", "").strip()  # "sonnet 5", "haiku 4.5", ...
        return [s]

    model_kws = []
    for m in sel_models:
        model_kws.extend(_model_keywords(m))

    # 筛选目标配额代码
    targets = []
    for nl, code in _quota_code_map.items():
        # 基础过滤：排除不需要的配额类型
        if any(ex in nl for ex in EXCLUDE_KEYWORDS):
            continue
        # 模型过滤：任一关键词匹配即可
        if model_kws and not any(kw in nl for kw in model_kws):
            continue
        # 配额类型过滤
        if type_filters and not any(kw in nl for kw in type_filters):
            continue
        # global/cross-region 去重
        if use_global:
            if nl.startswith("cross-region "):
                if ("global " + nl) in _quota_code_map:
                    continue
        else:
            if nl.startswith("global cross-region "):
                if nl[len("global "):] in _quota_code_map:
                    continue
        # "doubled for cross-region calls" 的 TPD 去重：
        # 若已有 global cross-region tokens per day 版本，则跳过 doubled 版本避免重复
        if "doubled for cross-region calls" in nl:
            # 提取模型名部分，如 "model invocation max tokens per day for gpt-5.6 sol (doubled...)"
            # → 检查 "global cross-region model inference tokens per day for gpt-5.6 sol" 是否在 map 里
            import re as _re2
            m = _re2.search(r'for (.+?) \(doubled', nl)
            if m:
                model_part = m.group(1).strip()
                global_tpd = f"global cross-region model inference tokens per day for {model_part}"
                if global_tpd in _quota_code_map:
                    continue
        targets.append((nl, code))

    if not targets:
        # 返回当前 code_map 里所有 claude 相关的配额名，方便调试
        sample = [k for k in list(_quota_code_map.keys())[:10]]
        return jsonify({
            "ok": True, "quotas": [], "errors": [],
            "total": 0, "use_global": use_global,
            "debug_model_kws": model_kws,
            "debug_map_sample": sample,
            "debug_map_size": len(_quota_code_map),
        })

    sc = "bedrock"
    all_results = []
    all_errors  = []

    def _query_region(region):
        client = _get_client("service-quotas", ak, sk, region)
        region_results = []

        # 先用第一个 code 试探权限
        if targets:
            test_nl, test_code = targets[0]
            try:
                client.get_aws_default_service_quota(ServiceCode=sc, QuotaCode=test_code)
            except botocore.exceptions.ClientError as e:
                code = e.response.get("Error", {}).get("Code", "")
                if code in ("AccessDeniedException", "AccessDenied", "AuthorizationError"):
                    raise PermissionError(f"账号无权限查询 Service Quotas（{region}），请确认 IAM 权限包含 servicequotas:GetServiceQuota")
            except Exception:
                pass

        def _fetch_one(nl_code):
            nl, code = nl_code
            # 优先从 _quota_value_map 取（build 时已缓存，无需调 API）
            cached = _quota_value_map.get(nl)
            if cached is not None:
                val   = cached.get("value")
                defv  = cached.get("default")
                if val is not None or defv is not None:
                    display_nl = nl
                    return {
                        "region":        region,
                        "name":          display_nl,
                        "value":         val,
                        "default_value": defv,
                        "quota_code":    code,
                    }

            aq, dq = {}, {}
            max_retries = 2
            retry_delay = 0.1

            def _try_fetch(func):
                for attempt in range(max_retries):
                    try: return func()
                    except botocore.exceptions.ClientError as e:
                        err_code = e.response.get("Error", {}).get("Code", "")
                        if err_code in ("AccessDeniedException", "AccessDenied", "AuthorizationError"):
                            raise PermissionError(f"无权限: {e.response['Error']['Message']}")
                        if err_code in ("ThrottlingException", "TooManyRequestsException", "RequestLimitExceeded"):
                            if attempt < max_retries - 1:
                                import time
                                time.sleep(retry_delay * (2 ** attempt))
                                continue
                    except Exception:
                        pass
                return None

            aq = _try_fetch(lambda: client.get_service_quota(ServiceCode=sc, QuotaCode=code).get("Quota", {})) or {}
            dq = _try_fetch(lambda: client.get_aws_default_service_quota(ServiceCode=sc, QuotaCode=code).get("Quota", {})) or {}

            if not aq and not dq:
                return None
            return {
                "region":        region,
                "name":          (aq or dq).get("QuotaName", nl),
                "value":         aq.get("Value"),
                "default_value": dq.get("Value"),
                "quota_code":    code,
            }

        # 改进的并发控制：
        # - 降低单次并发数（从 40 → 10）防止 CloudFront 超时
        # - 添加批次处理逻辑：分批发送请求
        # - 添加完成超时检测
        
        batch_size = 10  # 每批最多 10 个并发请求
        total_targets = len(targets)
        batch_count = (total_targets + batch_size - 1) // batch_size
        
        for batch_idx in range(batch_count):
            start_idx = batch_idx * batch_size
            end_idx = min(start_idx + batch_size, total_targets)
            batch_targets = targets[start_idx:end_idx]
            
            try:
                with _cf.ThreadPoolExecutor(max_workers=len(batch_targets)) as pool:
                    futures = {pool.submit(_fetch_one, t): t for t in batch_targets}
                    for future in _cf.as_completed(futures):
                        try:
                            item = future.result()
                            if item:
                                region_results.append(item)
                        except PermissionError:
                            raise
                        except Exception:
                            pass
            except PermissionError:
                raise
            except Exception as e:
                # 批次处理中的异常，继续下一批
                import sys
                print(f"[Quota Batch Error] Batch {batch_idx}: {str(e)}", file=sys.stderr)
                continue
            
            # 批次间延迟，给 AWS 休息时间
            if batch_idx < batch_count - 1:
                import time
                time.sleep(0.5)  # 批次间 0.5 秒延迟

        region_results.sort(key=lambda x: x["name"])
        return region_results

    # 改进区域并发：从 10 → 5（防止总体并发过高）
    max_region_workers = min(5, len(regions))
    with _cf.ThreadPoolExecutor(max_workers=max_region_workers) as pool:
        future_map = {pool.submit(_query_region, r): r for r in regions}
        for future in _cf.as_completed(future_map):
            region = future_map[future]
            try:
                rows = future.result()
                all_results.extend(rows)
            except PermissionError as e:
                all_errors.append({
                    "region": region,
                    "error": str(e),
                    "type": "permission"   # 前端用于区分展示
                })
            except Exception as e:
                all_errors.append({"region": region, "error": str(e), "type": "error"})

    all_results.sort(key=lambda x: (x["region"], x["name"]))
    
    # 日志输出用于调试
    import sys
    print(f"[Quota Query Debug] Found {len(all_results)} quotas from code_map with {len(_quota_code_map)} entries", file=sys.stderr)
    print(f"[Quota Query Debug] Targets attempted: {len(targets)}, Results: {len(all_results)}", file=sys.stderr)
    
    return jsonify({
        "ok":         True,
        "quotas":     all_results,
        "errors":     all_errors,
        "total":      len(all_results),
        "use_global": use_global,
        "regions":    regions,
    })


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/model-tags")
def model_tags():
    return render_template("model_tags.html")


@app.route("/delete-profiles")
def delete_profiles():
    return render_template("delete_profiles.html")


@app.route("/data-retention")
def data_retention_page():
    return render_template("data_retention.html")


@app.route("/default-model-config")
def default_model_config_page():
    """使用默认 Model ID 配置（无需创建 Inference Profile，直接用 AK/SK + Model ID）"""
    return render_template("default_model_config.html")


@app.route("/api/get_data_retention", methods=["POST"])
def get_data_retention():
    """获取当前数据驻留设置"""
    data = request.get_json() or {}
    ak, sk, user_id = _creds(data)
    region = (data.get("region") or "us-east-1").strip()
    
    if not all([ak, sk, region]):
        return jsonify({"ok": False, "error": "请填写必要参数"}), 400
        
    try:
        if user_id:
            _, err = _verify_account(ak, sk, user_id)
            if err:
                return jsonify({"ok": False, "error": err}), 400
                
        # 使用 requests 库调用 Bedrock 数据驻留 API
        import requests
        from botocore.auth import SigV4Auth
        from botocore.awsrequest import AWSRequest
        
        # 构建请求
        endpoint = f"https://bedrock.{region}.amazonaws.com/data-retention"
        request_obj = AWSRequest(method="GET", url=endpoint)
        
        # 签名请求
        # 签名只需凭证对象，无需新建 Session（避免重复加载服务定义）
        credentials = botocore.credentials.Credentials(ak, sk)
        
        SigV4Auth(credentials, "bedrock", region).add_auth(request_obj)
        
        # 发送请求
        response = requests.get(
            endpoint,
            headers=dict(request_obj.headers)
        )
        
        if response.status_code == 200:
            result = response.json()
            return jsonify({
                "ok": True,
                "mode": result.get("mode", "unknown"),
                "updatedAt": result.get("updatedAt", "")
            })
        else:
            return jsonify({
                "ok": False, 
                "error": f"API 调用失败: {response.status_code} - {response.text}"
            }), 400
            
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 400


@app.route("/api/set_data_retention", methods=["POST"])
def set_data_retention():
    """设置数据驻留模式"""
    data = request.get_json() or {}
    ak, sk, user_id = _creds(data)
    region = (data.get("region") or "us-east-1").strip()
    mode = (data.get("mode") or "").strip()
    
    if not all([ak, sk, region, mode]):
        return jsonify({"ok": False, "error": "请填写必要参数"}), 400
        
    if mode not in ["provider_data_share", "none", "default", "inherit"]:
        return jsonify({"ok": False, "error": "无效的数据驻留模式"}), 400
        
    try:
        if user_id:
            _, err = _verify_account(ak, sk, user_id)
            if err:
                return jsonify({"ok": False, "error": err}), 400
                
        # 使用 requests 库调用 Bedrock 数据驻留 API
        import requests
        from botocore.auth import SigV4Auth
        from botocore.awsrequest import AWSRequest
        import json as json_lib
        
        # 构建请求
        endpoint = f"https://bedrock.{region}.amazonaws.com/data-retention"
        payload = json_lib.dumps({"mode": mode})
        
        request_obj = AWSRequest(
            method="PUT", 
            url=endpoint,
            data=payload,
            headers={"Content-Type": "application/json"}
        )
        
        # 签名请求
        # 签名只需凭证对象，无需新建 Session（避免重复加载服务定义）
        credentials = botocore.credentials.Credentials(ak, sk)
        
        SigV4Auth(credentials, "bedrock", region).add_auth(request_obj)
        
        # 发送请求
        response = requests.put(
            endpoint,
            data=payload,
            headers=dict(request_obj.headers)
        )
        
        if response.status_code == 200:
            result = response.json()
            return jsonify({
                "ok": True,
                "mode": result.get("mode"),
                "updatedAt": result.get("updatedAt", "")
            })
        else:
            return jsonify({
                "ok": False, 
                "error": f"API 调用失败: {response.status_code} - {response.text}"
            }), 400
            
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 400


@app.route("/test-profile")
def test_profile_page():
    return render_template("test_profile.html")


@app.route("/scan-models")
def scan_models_page():
    return render_template("scan_models.html")


@app.route("/api/scan_new_models", methods=["POST"])
def scan_new_models():
    """从 AWS 拉取所有系统 Inference Profile，与项目已配置模型对比，返回新模型列表"""
    data = request.get_json() or {}
    ak, sk, _ = _creds(data)
    region = (data.get("region") or "us-east-1").strip()

    if not ak or not sk:
        return jsonify({"ok": False, "error": "请填写 AK/SK"}), 400

    try:
        br = _bedrock(ak, sk, region)

        # 拉取所有系统 Inference Profile（包含 anthropic 的）
        all_profiles = []
        paginator = br.get_paginator("list_inference_profiles")
        for page in paginator.paginate(typeEquals="SYSTEM_DEFINED"):
            for p in page.get("inferenceProfileSummaries", []):
                pid = p.get("inferenceProfileId", "")
                if "anthropic" not in pid.lower():
                    continue
                all_profiles.append({
                    "id": pid,
                    "arn": p.get("inferenceProfileArn", ""),
                    "name": p.get("inferenceProfileName", ""),
                    "status": p.get("status", ""),
                })

        # 已配置的模型 ID 集合
        known_ids = set(v["id"] for v in CLAUDE_VERSIONS)

        # 从 profile ID 推断 foundation model ID
        # 例：global.anthropic.claude-opus-5 → anthropic.claude-opus-5
        # 例：us.anthropic.claude-opus-5 → anthropic.claude-opus-5
        def _extract_base_id(pid):
            for prefix in ("global.", "us.", "eu.", "jp.", "au."):
                if pid.startswith(prefix):
                    return pid[len(prefix):]
            return pid

        # 按 foundation model ID 聚合 sources
        model_map = {}  # base_id -> {label, sources: {geo: pid}}
        GEO_PREFIXES = {"global", "us", "eu", "jp", "au"}
        for p in all_profiles:
            pid = p["id"]
            # 提取 geo 前缀
            geo = None
            for prefix in GEO_PREFIXES:
                if pid.startswith(prefix + "."):
                    geo = prefix
                    break
            base_id = _extract_base_id(pid)
            if base_id not in model_map:
                # 生成可读 label：anthropic.claude-opus-5 → Claude Opus 5
                label_raw = base_id.replace("anthropic.", "").replace("-", " ")
                # 去掉版本后缀如 -20251101-v1:0
                import re as _re
                label_raw = _re.sub(r"-\d{8}-v\d+.*$", "", label_raw)
                label_raw = _re.sub(r"\s+", " ", label_raw).strip()
                label = "Claude " + " ".join(w.capitalize() for w in label_raw.split())
                model_map[base_id] = {"base_id": base_id, "label": label, "sources": {}, "profiles": []}
            if geo:
                model_map[base_id]["sources"][geo] = pid
            model_map[base_id]["profiles"].append(pid)

        # 分类：已知 / 新发现
        known = []
        new_models = []
        for base_id, info in sorted(model_map.items()):
            entry = {
                "base_id": base_id,
                "label": info["label"],
                "sources": info["sources"],
                "profiles": sorted(info["profiles"]),
                "is_new": base_id not in known_ids,
            }
            # 检查已知模型是否缺少新的 sources
            if base_id in known_ids:
                existing = CLAUDE_BY_ID.get(base_id, {})
                existing_sources = existing.get("sources", {})
                new_sources = {k: v for k, v in info["sources"].items() if k not in existing_sources}
                entry["new_sources"] = new_sources
                entry["existing_sources"] = existing_sources
                known.append(entry)
            else:
                new_models.append(entry)

        return jsonify({
            "ok": True,
            "region": region,
            "total_profiles": len(all_profiles),
            "known_count": len(known),
            "new_count": len(new_models),
            "new_models": new_models,
            "known_models": known,
        })
    except Exception as e:
        return jsonify({"ok": False, "error": _aws_error(e)}), 500


@app.route("/api/add_model", methods=["POST"])
def add_model():
    """将新模型写入 app.py 和 auto_provision.py 的 CLAUDE_VERSIONS 列表"""
    data = request.get_json() or {}
    base_id = (data.get("base_id") or "").strip()
    label   = (data.get("label") or "").strip()
    sources = data.get("sources") or {}

    if not base_id or not label:
        return jsonify({"ok": False, "error": "缺少 base_id 或 label"}), 400
    if base_id in CLAUDE_BY_ID:
        return jsonify({"ok": False, "error": f"{base_id} 已存在，无需添加"}), 400

    new_entry = {"id": base_id, "label": label, "sources": sources}

    # 插入到内存中的列表（立即生效）
    CLAUDE_VERSIONS.insert(0, new_entry)
    CLAUDE_BY_ID[base_id] = new_entry
    CLAUDE_45_PLUS_VERSIONS.insert(0, new_entry)
    CLAUDE_45_BY_ID[base_id] = new_entry
    DEFAULT_MODEL_BY_ID[base_id] = new_entry

    # 生成要插入文件的代码片段
    sources_repr = "{\n"
    for k, v in sources.items():
        sources_repr += f'            "{k}": "{v}",\n'
    sources_repr += "        }"
    new_block = f'''    {{
        "id": "{base_id}",
        "label": "{label}",
        "sources": {sources_repr},
    }},\n'''

    # 异步写入文件（不阻塞响应）
    def _write_files():
        """后台写入文件"""
        try:
            app_py = _os.path.join(_os.path.dirname(__file__), "app.py")
            with open(app_py, "r", encoding="utf-8") as f:
                src = f.read()
            marker = "CLAUDE_VERSIONS = [\n"
            idx = src.find(marker)
            if idx != -1:
                insert_pos = idx + len(marker)
                src = src[:insert_pos] + new_block + src[insert_pos:]
                with open(app_py, "w", encoding="utf-8") as f:
                    f.write(src)
        except Exception as e:
            import sys
            print(f"[Add Model] 写入 app.py 失败: {e}", file=sys.stderr)

        # 同步写入 auto_provision.py
        try:
            ap_py = _os.path.join(_os.path.dirname(__file__), "auto_provision.py")
            if _os.path.exists(ap_py):
                with open(ap_py, "r", encoding="utf-8") as f:
                    src2 = f.read()
                marker2 = "CLAUDE_VERSIONS = [\n"
                idx2 = src2.find(marker2)
                if idx2 != -1:
                    insert_pos2 = idx2 + len(marker2)
                    src2 = src2[:insert_pos2] + new_block + src2[insert_pos2:]
                    with open(ap_py, "w", encoding="utf-8") as f:
                        f.write(src2)
        except Exception as e:
            import sys
            print(f"[Add Model] 写入 auto_provision.py 失败: {e}", file=sys.stderr)

    # 非阻塞地执行文件写入
    import threading
    thread = threading.Thread(target=_write_files, daemon=True)
    thread.start()

    return jsonify({
        "ok": True,
        "added": new_entry,
        "message": f"✓ 已添加 {label}",
        "note": "已在当前会话中生效。重启 EC2 应用后配置永久保存。",
        "restart_cmd": "sudo systemctl restart bedrock-app",
        "restart_required": True
    })



@app.route("/mfa")
def mfa_page():
    return render_template("mfa.html")


# ── MFA / TOTP ──────────────────────────────────────────────────────────────

@app.route("/api/mfa/totp", methods=["POST"])
def mfa_totp():
    """根据 Base32 密钥计算当前 TOTP 验证码及剩余秒数"""
    import pyotp, time as _t
    data   = request.get_json(force=True) or {}
    secret = (data.get("secret") or "").strip().upper().replace(" ", "")
    if not secret:
        return jsonify({"ok": False, "error": "请提供密钥"})
    try:
        totp   = pyotp.TOTP(secret)
        code   = totp.now()
        remain = 30 - int(_t.time()) % 30
        return jsonify({"ok": True, "code": code, "remain": remain})
    except Exception as e:
        return jsonify({"ok": False, "error": f"密钥格式错误：{e}"})


# ── 登录 / 登出 ──────────────────────────────────────────────────────────────

@app.route("/login", methods=["GET"])
def login_page():
    if session.get("logged_in"):
        return redirect(url_for("index"))
    return render_template("login.html")

@app.route("/login", methods=["POST"])
def do_login():
    data = request.get_json() or {}
    username = (data.get("username") or "").strip()
    password = (data.get("password") or "").strip()
    ip = auth._client_ip()
    if not username or not password:
        return jsonify({"ok": False, "error": "请填写用户名和密码"}), 400
    if auth._is_locked(username, ip):
        return jsonify({"ok": False, "error": "登录失败次数过多，请 15 分钟后再试"}), 429
    if auth._check_login(username, password):
        auth._clear_attempts(username, ip)
        session["logged_in"] = True
        session["username"] = username
        return jsonify({"ok": True})
    auth._record_attempt(username, ip)
    remaining = auth._remaining_attempts(username, ip)
    if remaining == 0:
        return jsonify({"ok": False, "error": "账号已锁定 15 分钟"}), 429
    return jsonify({"ok": False, "error": f"用户名或密码错误，还可尝试 {remaining} 次"}), 401

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login_page"))

@app.route("/api/admin/change_password", methods=["POST"])
def change_password():
    data = request.get_json() or {}
    old_pw = (data.get("old_password") or "").strip()
    new_pw = (data.get("new_password") or "").strip()
    username = session.get("username", "")
    if not old_pw or not new_pw:
        return jsonify({"ok": False, "error": "请填写旧密码和新密码"}), 400
    if not auth._check_login(username, old_pw):
        return jsonify({"ok": False, "error": "旧密码错误"}), 401
    conn = sqlite3.connect(auth.DB_PATH)
    c = conn.cursor()
    c.execute("UPDATE users SET password_hash=? WHERE username=?",
              (auth._hash_pw(new_pw), username))
    conn.commit()
    conn.close()
    return jsonify({"ok": True})


# 注意：开发服务器的启动入口在本文件最末尾。
# 早期版本把 app.run() 放在这里，导致下方 GPT / SSO 模块的路由在
# `python app.py` 方式下永远不会注册（gunicorn 走 import 才正常）。


# ══════════════════════════════════════════════════════════════════
#  GPT 模块  —  通过 AWS Bedrock 调用 OpenAI 模型（AK/SK 认证）
# ══════════════════════════════════════════════════════════════════

# Bedrock 上可用的 OpenAI 模型列表（与 Claude 格式统一）
# Model ID 格式：openai.xxx（Bedrock Foundation Model ID）
# sources: 系统 Inference Profile ID，用于 copyFrom
# quota_key: 对应 AWS Service Quotas quota name 里的关键词（小写，精确匹配）
GPT_MODELS = [
    # GPT-6 系列（2026年9月发布）
    {
        "id": "openai.gpt-6-astra",
        "label": "GPT-6 Astra",
        "series": "gpt-6",
        "quota_key": "gpt-6 astra",
        "sources": {
            "us": "us.openai.gpt-6-astra",
            "global": "global.openai.gpt-6-astra",
        },
    },
    {
        "id": "openai.gpt-6-sol",
        "label": "GPT-6 Sol",
        "series": "gpt-6",
        "quota_key": "gpt-6 sol",
        "sources": {
            "us": "us.openai.gpt-6-sol",
            "global": "global.openai.gpt-6-sol",
        },
    },
    {
        "id": "openai.gpt-6-luna",
        "label": "GPT-6 Luna",
        "series": "gpt-6",
        "quota_key": "gpt-6 luna",
        "sources": {
            "us": "us.openai.gpt-6-luna",
            "global": "global.openai.gpt-6-luna",
        },
    },
    # GPT-6.1 系列
    {
        "id": "openai.gpt-6-1-sol",
        "label": "GPT-6.1 Sol",
        "series": "gpt-6",
        "quota_key": "gpt-6.1 sol",
        "sources": {
            "us": "us.openai.gpt-6-1-sol",
            "global": "global.openai.gpt-6-1-sol",
        },
    },
    # GPT-5.6 系列（2026年7月发布）
    {
        "id": "openai.gpt-5-6-sol",
        "label": "GPT-5.6 Sol",
        "series": "gpt-5",
        "quota_key": "gpt-5.6 sol",
        "sources": {
            "us": "us.openai.gpt-5-6-sol",
            "global": "global.openai.gpt-5-6-sol",
        },
    },
    {
        "id": "openai.gpt-5-6-terra",
        "label": "GPT-5.6 Terra",
        "series": "gpt-5",
        "quota_key": "gpt-5.6 terra",
        "sources": {
            "us": "us.openai.gpt-5-6-terra",
            "global": "global.openai.gpt-5-6-terra",
        },
    },
    {
        "id": "openai.gpt-5-6-luna",
        "label": "GPT-5.6 Luna",
        "series": "gpt-5",
        "quota_key": "gpt-5.6 luna",
        "sources": {
            "us": "us.openai.gpt-5-6-luna",
            "global": "global.openai.gpt-5-6-luna",
        },
    },
    # GPT-5 系列（2026年6月发布）
    {
        "id": "openai.gpt-5-5",
        "label": "GPT-5.5",
        "series": "gpt-5",
        "quota_key": "gpt-5.5",
        "sources": {
            "us": "us.openai.gpt-5-5",
            "global": "global.openai.gpt-5-5",
        },
    },
    {
        "id": "openai.gpt-5-4",
        "label": "GPT-5.4",
        "series": "gpt-5",
        "quota_key": "gpt-5.4",
        "sources": {
            "us": "us.openai.gpt-5-4",
            "global": "global.openai.gpt-5-4",
        },
    },
    # GPT OSS 系列
    {
        "id": "openai.gpt-oss-20b-1:0",
        "label": "GPT OSS 20B",
        "series": "gpt-oss",
        "quota_key": "gpt oss 20b",
        "sources": {},
    },
    {
        "id": "openai.gpt-oss-120b-1:0",
        "label": "GPT OSS 120B",
        "series": "gpt-oss",
        "quota_key": "gpt oss 120b",
        "sources": {},
    },
    {
        "id": "openai.gpt-oss-safeguard-20b",
        "label": "GPT OSS Safeguard 20B",
        "series": "gpt-oss",
        "quota_key": "gpt oss safeguard 20b",
        "sources": {},
    },
    {
        "id": "openai.gpt-oss-safeguard-120b",
        "label": "GPT OSS Safeguard 120B",
        "series": "gpt-oss",
        "quota_key": "gpt oss safeguard 120b",
        "sources": {},
    },
]
GPT_MODEL_BY_ID = {m["id"]: m for m in GPT_MODELS}


def _gpt_bedrock(ak, sk, region):
    """获取 bedrock-runtime 客户端，用于调用 GPT 模型"""
    return _bedrock_runtime(ak, sk, region)


def _gpt_error_bedrock(e):
    if isinstance(e, botocore.exceptions.ClientError):
        code = e.response.get("Error", {}).get("Code", "")
        msg  = e.response.get("Error", {}).get("Message", "")
        return f"{code}: {msg}" if code else msg
    return str(e)


def _fmt_quota(v):
    """格式化配额数值（与 Claude 侧保持一致）"""
    if not v:
        return "—"
    try:
        n = int(v)
        if n >= 1_000_000:
            m = n / 1_000_000
            return f"{int(m)}M" if m == int(m) else f"{m:.1f}M"
        if n >= 1_000:
            k = n / 1_000
            return f"{int(k)}K" if k == int(k) else f"{k:.1f}K"
        return str(n)
    except Exception:
        return str(v)


# ── 页面路由 ──────────────────────────────────────────────────────

@app.route("/gpt-test")
def gpt_test_page():
    return render_template("gpt_test.html")


@app.route("/gpt-quotas")
def gpt_quotas_page():
    return render_template("gpt_quotas.html")


@app.route("/gpt-default")
def gpt_default_page():
    return render_template("gpt_default.html")


@app.route("/gpt-accounts")
def gpt_accounts_page():
    return render_template("gpt_accounts.html")


# ── API ──────────────────────────────────────────────────────────

@app.route("/api/gpt/models", methods=["GET"])
def gpt_models():
    """返回 Bedrock 上可用的 GPT 模型列表"""
    return jsonify({"ok": True, "models": GPT_MODELS})


@app.route("/api/gpt/debug_quota_names", methods=["POST"])
def gpt_debug_quota_names():
    """调试接口：强制重建 code_map，然后完整模拟 query_quotas 筛选，返回能匹配到的条目"""
    data = request.get_json() or {}
    ak, sk, _ = _creds(data)
    if not all([ak, sk]):
        return jsonify({"ok": False, "error": "请填写 AK/SK"}), 400

    # 强制重建
    _build_code_map(ak, sk)

    all_gpt = sorted([k for k in _quota_code_map if "openai" in k or ("gpt" in k and "anthropic" not in k)])

    # 模拟 query_quotas 的完整筛选逻辑
    sel_models = [m["label"] for m in GPT_MODELS]
    EXCLUDE = ["doubled for cross-region", "[bedrock-mantle endpoint]",
               "latency-optimized", "provisioned", "batch inference", "customization",
               "minimum number", "records per", "sum of in-progress"]

    model_kws = [m.lower().replace("claude ", "").strip() for m in sel_models]

    targets_pass = []
    targets_fail = {}
    for nl, code in _quota_code_map.items():
        if "gpt" not in nl and "openai" not in nl:
            continue
        if any(ex in nl for ex in EXCLUDE):
            targets_fail[nl] = "EXCLUDE_KEYWORDS"; continue
        if not any(kw in nl for kw in model_kws):
            targets_fail[nl] = "model_not_matched"; continue
        targets_pass.append(nl)

    return jsonify({
        "ok": True,
        "code_map_size": len(_quota_code_map),
        "gpt_in_map": len(all_gpt),
        "gpt_names": all_gpt,
        "model_kws": model_kws,
        "targets_pass": sorted(targets_pass),
        "targets_fail": targets_fail,
    })


@app.route("/api/gpt/verify", methods=["POST"])
def gpt_verify():
    """验证 AK/SK 并确认账号可访问 Bedrock GPT 模型"""
    data = request.get_json() or {}
    ak, sk, user_id = _creds(data)
    region = (data.get("region") or "us-east-1").strip()
    if not ak or not sk:
        return jsonify({"ok": False, "error": "请填写 Access Key 和 Secret Key"}), 400
    try:
        info, err = _verify_account(ak, sk, user_id or None)
        if err:
            return jsonify({"ok": False, "error": err}), 400
        return jsonify({"ok": True, "account_id": info["account_id"], "arn": info["arn"]})
    except Exception as e:
        return jsonify({"ok": False, "error": _aws_error(e)}), 400


@app.route("/api/gpt/test_model", methods=["POST"])
def gpt_test_model():
    """用 AK/SK + region + model_id 通过 Bedrock converse 测试 GPT 模型"""
    data = request.get_json() or {}
    ak, sk, _ = _creds(data)
    region   = (data.get("region") or "us-east-1").strip()
    model_id = (data.get("model_id") or "").strip()
    prompt   = (data.get("prompt") or "hi").strip()
    if not all([ak, sk, region, model_id]):
        return jsonify({"ok": False, "error": "参数不完整"}), 400

    # GPT 模型（openai. 前缀）必须通过 Inference Profile ID 调用，
    # 裸的 foundation model ID 不被 Bedrock converse API 接受。
    # 优先用 global 前缀（跨区域），其次 us 前缀，找不到则直接透传。
    call_model_id = model_id
    if model_id.startswith("openai."):
        meta = GPT_MODEL_BY_ID.get(model_id) or {}
        sources = meta.get("sources") or {}
        call_model_id = (sources.get("global") or sources.get("us") or
                         f"global.{model_id}")

    try:
        brt = _bedrock_runtime(ak, sk, region)
        resp = brt.converse(
            modelId=call_model_id,
            messages=[{"role": "user", "content": [{"text": prompt}]}],
            inferenceConfig={"maxTokens": 64},
        )
        text = ""
        for block in resp.get("output", {}).get("message", {}).get("content", []):
            if "text" in block:
                text += block["text"]
        usage = resp.get("usage", {})
        return jsonify({
            "ok": True,
            "model": model_id,
            "region": region,
            "preview": text[:300],
            "prompt_tokens": usage.get("inputTokens", 0),
            "completion_tokens": usage.get("outputTokens", 0),
            "total_tokens": usage.get("totalTokens", 0),
        })
    except botocore.exceptions.ClientError as e:
        code = e.response.get("Error", {}).get("Code", "")
        msg  = e.response.get("Error", {}).get("Message", "")
        reason = ""
        if code in ("AccessDenied", "AccessDeniedException"):
            reason = "无访问权限，请确认已在此区域开通该 GPT 模型"
        elif code == "ValidationException":
            reason = "该区域不支持此模型"
        elif code in ("ThrottlingException",):
            reason = "请求被限流，请稍后重试"
        elif code == "ResourceNotFoundException":
            reason = "模型不存在或未开通"
        else:
            reason = msg or code
        return jsonify({"ok": False, "error": _aws_error(e), "reason": reason, "error_code": code}), 400
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/gpt/query_quotas", methods=["POST"])
def gpt_query_quotas():
    """查询 GPT 模型在指定区域的 Service Quota（TPM/TPD/RPM）"""
    import concurrent.futures as _cf
    data = request.get_json() or {}
    ak, sk, _ = _creds(data)
    regions   = [r.strip() for r in (data.get("regions") or []) if r and r.strip()]
    model_ids = [m.strip() for m in (data.get("model_ids") or []) if m and m.strip()]
    if not all([ak, sk]):
        return jsonify({"ok": False, "error": "请填写 AK/SK"}), 400
    if not regions:
        return jsonify({"ok": False, "error": "请至少选择一个区域"}), 400
    if not model_ids:
        return jsonify({"ok": False, "error": "请至少选择一个模型"}), 400

    # GPT 模型的配额名含 openai/gpt，_quota_code_map 可能只有 Claude 数据。
    # 检查 map 里是否已有 openai/gpt 相关条目，没有则强制重建。
    has_openai = any("openai" in k or "gpt" in k for k in _quota_code_map)
    if not _quota_code_map or not has_openai:
        _build_code_map(ak, sk)

    results = []

    def _query_one(region, model_id):
        meta = GPT_MODEL_BY_ID.get(model_id) or {}
        label = meta.get("label", model_id)
        # 用 quota_key 精确匹配（与 query_model_quotas 保持一致）
        qkey = (meta.get("quota_key") or label).lower()

        rows = []
        try:
            client = _get_client("service-quotas", ak, sk, region)

            def _fetch(code):
                aq, dq = {}, {}
                try: aq = client.get_service_quota(ServiceCode="bedrock", QuotaCode=code).get("Quota", {}) or {}
                except Exception: pass
                try: dq = client.get_aws_default_service_quota(ServiceCode="bedrock", QuotaCode=code).get("Quota", {}) or {}
                except Exception: pass
                return aq, dq

            # 精确构造 quota name，与 Claude 侧同样模式
            quota_name_patterns = [
                f"global cross-region model inference tokens per minute for {qkey}",
                f"cross-region model inference tokens per minute for {qkey}",
                f"on-demand model inference tokens per minute for {qkey}",
                f"global cross-region model inference tokens per day for {qkey}",
                f"cross-region model inference tokens per day for {qkey}",
                f"model invocation max tokens per day for {qkey} (doubled for cross-region calls)",
                f"on-demand model inference tokens per day for {qkey}",
                f"global cross-region model inference requests per minute for {qkey}",
                f"cross-region model inference requests per minute for {qkey}",
                f"on-demand model inference requests per minute for {qkey}",
            ]

            for nm in quota_name_patterns:
                code = _quota_code_map.get(nm)
                if not code:
                    continue
                aq, dq = _fetch(code)
                if not aq and not dq:
                    continue
                rows.append({
                    "region": region,
                    "name": (aq or dq).get("QuotaName", nm),
                    "value": aq.get("Value"),
                    "default_value": dq.get("Value"),
                    "quota_code": code,
                })
        except Exception:
            pass
        return rows

    with _cf.ThreadPoolExecutor(max_workers=min(20, len(regions) * len(model_ids))) as pool:
        futures = [pool.submit(_query_one, r, m) for r in regions for m in model_ids]
        for f in _cf.as_completed(futures):
            try:
                results.extend(f.result())  # _query_one 现在返回 list
            except Exception:
                pass

    return jsonify({"ok": True, "results": results, "regions": regions})


@app.route("/api/gpt/export_excel", methods=["POST"])
def gpt_export_excel():
    """将 GPT 默认模型配置导出为 Excel（格式与 Claude default model Excel 对齐）"""
    data       = request.get_json() or {}
    entries    = data.get("entries", [])
    account_id = (data.get("account_id") or "").strip()
    access_key = (data.get("access_key") or "").strip()
    secret_key = (data.get("secret_key") or "").strip()
    region     = (data.get("region") or "").strip()

    if not entries:
        return jsonify({"ok": False, "error": "无数据可导出"}), 400

    login_url = f"https://{account_id}.signin.aws.amazon.com/console" if account_id else ""

    wb = Workbook()
    ws = wb.active
    ws.title = "GPT Config"

    hdr_font  = Font(name="Calibri", size=11, bold=False)
    hdr_align = Alignment(horizontal="center", vertical="center", wrap_text=True)
    val_align = Alignment(horizontal="left",   vertical="center", wrap_text=False)
    ctr_align = Alignment(horizontal="center", vertical="center", wrap_text=True)

    def _border(top="thin", bottom="thin", left="thin", right="thin"):
        def _side(s): return Side(style=s) if s else Side(style=None)
        return Border(left=_side(left), right=_side(right),
                      top=_side(top),   bottom=_side(bottom))

    full_border = _border()
    # 与 Claude default 列格式对齐
    headers = ["AWS账户ID", "登录URL", "账号", "密码", "Access Key", "Secret Key",
               "区域", "模型类型", "Model ID", "TPM", "RPM", "标签"]
    for ci, h in enumerate(headers, 1):
        cell = ws.cell(row=1, column=ci, value=h)
        cell.font = hdr_font; cell.alignment = hdr_align; cell.border = full_border
    ws.row_dimensions[1].height = 20

    rows = []
    for e in entries:
        mid   = e.get("model_id", "")
        meta  = GPT_MODEL_BY_ID.get(mid) or {}
        label = meta.get("label") or mid
        tags_dict = e.get("tags") or {}
        tags_str  = ", ".join(f"{k}={v}" for k, v in tags_dict.items()) if tags_dict else ""
        rows.append({
            "account_id": account_id, "login_url": login_url,
            "username": "", "password": "",
            "access_key": access_key, "secret_key": secret_key,
            "region": e.get("region", region),
            "label": label, "model_id": mid,
            "tpm": e.get("tpm", ""), "rpm": e.get("rpm", ""),
            "tags": tags_str,
        })

    rows.sort(key=lambda x: (x["label"], x["region"]))
    total_rows = len(rows)
    data_start = 2
    CENTER_COLS = {3, 4, 7, 8, 9}

    for ri, row in enumerate(rows):
        excel_row = data_start + ri
        values = [row["account_id"], row["login_url"], row["username"], row["password"],
                  row["access_key"], row["secret_key"], row["region"],
                  row["label"], row["model_id"], row["tpm"], row["rpm"], row["tags"]]
        for ci, val in enumerate(values, 1):
            cell = ws.cell(row=excel_row, column=ci, value=val)
            cell.border = full_border
            cell.alignment = ctr_align if ci in CENTER_COLS else val_align

    # A-F 全部行合并
    last_data = data_start + total_rows - 1
    if total_rows > 1:
        for col, val in [(1, account_id), (2, login_url), (3, ""), (4, ""),
                         (5, access_key), (6, secret_key)]:
            ws.merge_cells(start_row=data_start, start_column=col,
                           end_row=last_data, end_column=col)
            tc = ws.cell(row=data_start, column=col, value=val)
            tc.alignment = ctr_align
            for r in range(data_start, last_data + 1):
                top = "thin" if r == data_start else None
                bottom = "thin" if r == last_data else None
                ws.cell(row=r, column=col).border = _border(top=top, bottom=bottom,
                                                            left="thin", right="thin")

    col_widths = [18, 40, 18, 18, 22, 42, 14, 20, 30, 10, 10, 30]
    for i, w in enumerate(col_widths, 1):
        ws.column_dimensions[chr(64 + i)].width = w
    ws.freeze_panes = "A2"

    output = BytesIO()
    wb.save(output); output.seek(0)
    date_str = datetime.now().strftime("%Y%m%d")
    filename = f"AWS-Bedrock-GPT-{account_id}-{date_str}.xlsx" if account_id else f"AWS-Bedrock-GPT-{date_str}.xlsx"
    return send_file(output,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        as_attachment=True, download_name=filename)


@app.route("/api/gpt/export_quotas_excel", methods=["POST"])
def gpt_export_quotas_excel():
    """将 GPT 配额查询结果导出为 Excel"""
    data = request.get_json() or {}
    results  = data.get("results", [])
    account_id = (data.get("account_id") or "").strip()
    if not results:
        return jsonify({"ok": False, "error": "无数据可导出"}), 400

    wb = Workbook()
    ws = wb.active
    ws.title = "GPT Quotas"

    hdr_font  = Font(name="Calibri", size=11, bold=False)
    hdr_align = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ctr_align = Alignment(horizontal="center", vertical="center")
    val_align = Alignment(horizontal="left",   vertical="center")

    def _border(top="thin", bottom="thin", left="thin", right="thin"):
        def _side(s): return Side(style=s) if s else Side(style=None)
        return Border(left=_side(left), right=_side(right), top=_side(top), bottom=_side(bottom))

    full_border = _border()
    headers = ["AWS账户ID", "区域", "模型", "Model ID", "TPM", "TPD", "RPM"]
    for ci, h in enumerate(headers, 1):
        cell = ws.cell(row=1, column=ci, value=h)
        cell.font = hdr_font; cell.alignment = hdr_align; cell.border = full_border
    ws.row_dimensions[1].height = 20

    for ri, res in enumerate(results):
        excel_row = 2 + ri
        values = [account_id, res.get("region", ""), res.get("label", ""),
                  res.get("model_id", ""),
                  res.get("tpm", "—"), res.get("tpd", "—"), res.get("rpm", "—")]
        for ci, val in enumerate(values, 1):
            cell = ws.cell(row=excel_row, column=ci, value=val)
            cell.border = full_border
            cell.alignment = ctr_align if ci in {1, 2, 3, 4, 5, 6, 7} else val_align

    col_widths = [18, 16, 18, 30, 12, 12, 12]
    for i, w in enumerate(col_widths, 1):
        ws.column_dimensions[chr(64+i)].width = w
    ws.freeze_panes = "A2"

    output = BytesIO()
    wb.save(output); output.seek(0)
    date_str = datetime.now().strftime("%Y%m%d")
    return send_file(output,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        as_attachment=True, download_name=f"GPT-Quotas-{date_str}.xlsx")


# ── SSO 用户批量管理 ──────────────────────────────────────────────────────────

import sso_user_generator as sso_core
import sso_password_api as sso_pwd


@app.route("/sso")
def sso_page():
    return render_template("sso.html")


@app.route("/api/sso/preview", methods=["POST"])
def sso_preview():
    """预览将要创建的 SSO 用户（不调用 AWS）。"""
    data = request.get_json() or {}
    try:
        prefix = (data.get("prefix") or "").strip()
        domain = (data.get("domain") or "").strip()
        count  = int(data.get("count"))
        start  = int(data.get("start", 1))
        pad    = int(data.get("pad", 2))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "参数格式不正确"}), 400
    if not prefix: return jsonify({"ok": False, "error": "前缀不能为空"}), 400
    if not domain: return jsonify({"ok": False, "error": "域名不能为空"}), 400
    if count < 1:  return jsonify({"ok": False, "error": "数量必须 >= 1"}), 400
    try:
        users = sso_core.build_users(prefix, domain, count, start, pad)
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    return jsonify({"ok": True,
                    "users": [{"username": u.username, "email": u.email} for u in users]})


def _sso_session(data: dict):
    """从请求体构建 boto3 Session，返回 (session, error)。"""
    ak  = (data.get("access_key_id") or "").strip()
    sk  = (data.get("secret_access_key") or "").strip()
    tok = (data.get("session_token") or "").strip() or None
    reg = (data.get("region") or "").strip()
    if not ak or not sk: return None, "请填写 AK/SK"
    if not reg:          return None, "请填写区域"
    try:
        s = boto3.Session(aws_access_key_id=ak, aws_secret_access_key=sk,
                          aws_session_token=tok, region_name=reg)
        return s, None
    except Exception as e:
        return None, str(e)


@app.route("/api/sso/whoami", methods=["POST"])
def sso_whoami():
    """检测凭证并发现 Identity Center 实例。"""
    data = request.get_json() or {}
    s, err = _sso_session(data)
    if err: return jsonify({"ok": False, "error": err}), 400
    try:
        ident = s.client("sts").get_caller_identity()
    except Exception as e:
        return jsonify({"ok": False, "error": f"凭证校验失败: {e}"}), 400
    result = {"ok": True,
              "account": ident.get("Account"),
              "arn":     ident.get("Arn"),
              "region":  s.region_name,
              "identity_center": None, "identity_center_error": None}
    try:
        insts = s.client("sso-admin").list_instances().get("Instances", [])
        result["identity_center"] = [
            {"identity_store_id": i.get("IdentityStoreId"),
             "instance_arn":      i.get("InstanceArn"),
             "status":            i.get("Status"),
             "owner_account_id":  i.get("OwnerAccountId"),
             "portal_url": sso_core.build_portal_url(i.get("IdentityStoreId"))}
            for i in insts]
        if not insts:
            result["identity_center_error"] = "未发现 Identity Center 实例"
    except Exception as e:
        result["identity_center_error"] = str(e)
    return jsonify(result)


@app.route("/api/sso/enable_sso", methods=["POST"])
def sso_enable_sso():
    """
    自动开通 IAM Identity Center（账户实例）。

    - 若账户已有实例，直接返回现有实例信息（幂等）。
    - 否则调用 sso-admin:CreateInstance 创建账户实例。
    - 创建后轮询等待实例就绪，返回 instance_arn 和 identity_store_id。

    请求体:
        access_key_id / secret_access_key / session_token / region : 凭证
        name (可选) : 实例名称，默认 "kiro-auto"

    注意:
        - CreateInstance 只能用于独立账户或 Organizations 成员账户。
        - Organizations 管理账户需在控制台开启组织实例，此接口会返回明确错误。
        - 每个账户最多 1 个实例（跨所有区域）。
    """
    import time

    data = request.get_json() or {}
    s, err = _sso_session(data)
    if err:
        return jsonify({"ok": False, "error": err}), 400

    region = (data.get("region") or s.region_name or "").strip()
    name   = (data.get("name") or "kiro-auto").strip()

    try:
        admin = s.client("sso-admin")
    except Exception as e:
        return jsonify({"ok": False, "error": f"创建 sso-admin 客户端失败: {e}"}), 400

    # ── 第一步：检查是否已有「可用」实例（幂等）──────────────
    try:
        insts = admin.list_instances().get("Instances", [])
    except Exception as e:
        return jsonify({"ok": False, "error": f"查询现有实例失败: {e}"}), 500

    # 每次请求只做「查一次 + 必要时创建一次」，不在请求里 sleep 等待。
    # 前面有 CloudFront（默认 30s 回源超时），长等待会被切断且前端拿不到任何错误；
    # 等待/轮询交给前端，每次重新调用本接口即可。
    #
    # 按 Status 判断（不是「列得出来就算开通」）：
    #   ACTIVE             → 已开通
    #   CREATE_IN_PROGRESS → 开通中，前端继续轮询
    #   DELETE_IN_PROGRESS → 上一个实例删除中，前端继续轮询，删完再创建
    #   CREATE_FAILED / 无  → 调用 CreateInstance

    # 原始实例信息，原样带回前端，失败时能直接看到真实状态
    raw = [{
        "instance_arn":      i.get("InstanceArn"),
        "identity_store_id": i.get("IdentityStoreId"),
        "status":            i.get("Status"),
        "owner_account_id":  i.get("OwnerAccountId"),
        "name":              i.get("Name"),
    } for i in insts]

    def _find(status):
        return next((i for i in insts if (i.get("Status") or "").upper() == status), None)

    # 正在创建中：前端继续轮询
    creating = _find("CREATE_IN_PROGRESS")
    if creating:
        return jsonify({
            "ok": True, "state": "CREATE_IN_PROGRESS", "instances": raw,
            "instance_arn": creating.get("InstanceArn"),
            "message": "Identity Center 正在开通中（CREATE_IN_PROGRESS）",
        })

    # 正在删除中：前端继续轮询，删完下一轮会走到创建
    if _find("DELETE_IN_PROGRESS"):
        return jsonify({
            "ok": True, "state": "DELETE_IN_PROGRESS", "instances": raw,
            "message": "上一个实例还在删除中（DELETE_IN_PROGRESS），删除完成后会自动开通",
        })

    # ── 关键：以 CreateInstance 的结果为准 ──────────────────
    # list_instances 可能返回「账号未真正启用但残留」的 ACTIVE 幽灵记录，
    # 不能据此判定已开通。直接尝试创建：
    #   - 成功         → 本来就没开通，现在真开通了
    #   - already/conflict → AWS 确认实例确实存在且可用 → 视为已开通，返回它
    try:
        resp = admin.create_instance(Name=name)
    except Exception as e:
        msg = str(e)
        low = msg.lower()
        app.logger.error(f"enable_sso CreateInstance 失败: {msg} instances={raw}")

        # 已存在且可用：AWS 拒绝重复创建，说明确实已开通
        # ServiceQuotaExceededException "cannot create more than 1 instance" 也属于此类
        if ("conflict" in low or "already" in low or "exist" in low
                or "quota" in low or "more than 1 instance" in low):
            existing = _find("ACTIVE") or (insts[0] if insts else None)
            if existing:
                sid = existing.get("IdentityStoreId")
                return jsonify({
                    "ok": True, "state": "ACTIVE", "instances": raw,
                    "instance_arn": existing.get("InstanceArn"),
                    "identity_store_id": sid,
                    "portal_url": sso_core.build_portal_url(sid) if sid else "",
                    "message": "AWS 返回实例已存在，视为已开通（ACTIVE）",
                })
            return jsonify({"ok": False, "state": "ERROR", "instances": raw,
                            "error": "AWS 报实例已存在但查询不到，请在控制台确认。原始错误: " + msg}), 409

        if "organization" in low or "management account" in low:
            return jsonify({"ok": False, "state": "ERROR", "instances": raw,
                "error": "该账户可能是 Organizations 管理账户，需在控制台开启组织实例。原始错误: " + msg}), 400

        return jsonify({"ok": False, "state": "ERROR", "instances": raw,
                        "error": f"CreateInstance 失败: {msg}"}), 500

    app.logger.info(f"enable_sso CreateInstance OK: {resp.get('InstanceArn')}")
    return jsonify({
        "ok": True, "state": "CREATE_IN_PROGRESS", "instances": raw,
        "instance_arn": resp.get("InstanceArn"),
        "message": "已提交开通请求（CreateInstance 成功），等待实例变为 ACTIVE",
    })


@app.route("/api/sso/enable_kiro", methods=["POST"])
def sso_enable_kiro():
    """
    自动开通 Kiro Profile（相当于控制台的 "Sign up for Kiro / Enable"）。

    调用私有接口 KiroControlPlaneService.CreateProfile（抓包确认）：
        端点:   https://management.{region}.kiro.dev/
        Target: KiroControlPlaneService.CreateProfile
        service(SigV4): q

    请求体:
        access_key_id / secret_access_key / session_token / region : 凭证
        profile_name (可选) : Profile 名称，默认 KiroProfile-{region}
        instance_arn (可选) : SSO 实例 ARN，留空自动从 list_instances 发现
        sso_region   (可选) : SSO 实例所在区域，默认同 region
    """
    import uuid

    data = request.get_json() or {}
    s, err = _sso_session(data)
    if err:
        return jsonify({"ok": False, "error": err}), 400

    region       = (data.get("region") or s.region_name or "").strip()
    profile_name = (data.get("profile_name") or f"KiroProfile-{region}").strip()
    instance_arn = (data.get("instance_arn") or "").strip()
    sso_region   = (data.get("sso_region") or region).strip()

    # ── 自动发现 SSO 实例 ARN（若未传）──────────────────────
    if not instance_arn:
        try:
            insts = s.client("sso-admin").list_instances().get("Instances", [])
            if not insts:
                return jsonify({"ok": False, "error":
                    "未发现 Identity Center 实例，请先点「一键开通 SSO」"}), 400
            instance_arn = insts[0].get("InstanceArn")
            sso_region   = sso_region or (instance_arn.split(":")[3] if instance_arn else region)
        except Exception as e:
            return jsonify({"ok": False, "error": f"查询 SSO 实例失败: {e}"}), 500

    payload = {
        "profileName": profile_name,
        "activeFunctionalities": [
            "ANALYSIS", "CONVERSATIONS", "TASK_ASSIST", "TRANSFORMATIONS", "COMPLETIONS"
        ],
        "clientToken": str(uuid.uuid4()),
        "identitySource": {
            "ssoIdentitySource": {
                "instanceArn": instance_arn,
                "ssoRegion":   sso_region,
            }
        },
        "optInFeatures": {"dashboardAnalytics": {"toggle": "ON"}},
        "referenceTrackerConfiguration": {"recommendationsWithReferences": "ALLOW"},
    }

    try:
        result = _kiro_management_request(s, region, "POST", "/CreateProfile", payload, service="codewhisperer")
        prof_arn = (result or {}).get("profileArn") or (result or {}).get("profile", {}).get("arn")
        if prof_arn:
            _kiro_profile_cache_set(s, region, prof_arn)  # 缓存供 enable_kiro_api 复用
        return jsonify({
            "ok": True,
            "profile_name": profile_name,
            "instance_arn": instance_arn,
            "profile_arn":  prof_arn,
            "result": result,
            "message": f"Kiro Profile「{profile_name}」已开通",
        })
    except Exception as e:
        msg = str(e)
        # Profile 已存在时后端通常返回冲突错误，视为成功（幂等）
        if "already" in msg.lower() or "exist" in msg.lower() or "conflict" in msg.lower():
            return jsonify({"ok": True, "already_exists": True,
                            "profile_name": profile_name,
                            "message": "Kiro Profile 已存在，无需重复开通"})
        return jsonify({"ok": False, "error": msg}), 500


# ── Kiro profileArn 缓存（按 账号ID:region 存，供 enable_kiro_api 复用）──
_KIRO_PROFILE_CACHE_FILE = "outputs/kiro_profiles.json"

def _kiro_profile_cache_key(s, region):
    try:
        acct = s.client("sts").get_caller_identity().get("Account", "")
    except Exception:
        acct = ""
    return f"{acct}:{region}"

def _kiro_profile_cache_set(s, region, profile_arn):
    try:
        import os
        os.makedirs("outputs", exist_ok=True)
        cache = {}
        if os.path.exists(_KIRO_PROFILE_CACHE_FILE):
            with open(_KIRO_PROFILE_CACHE_FILE, "r", encoding="utf-8") as f:
                cache = json.load(f)
        cache[_kiro_profile_cache_key(s, region)] = profile_arn
        with open(_KIRO_PROFILE_CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(cache, f)
    except Exception as e:
        app.logger.error(f"缓存 profileArn 失败: {e}")

def _kiro_profile_cache_get(s, region):
    try:
        import os
        if os.path.exists(_KIRO_PROFILE_CACHE_FILE):
            with open(_KIRO_PROFILE_CACHE_FILE, "r", encoding="utf-8") as f:
                return json.load(f).get(_kiro_profile_cache_key(s, region))
    except Exception:
        pass
    return None


def _sso_swb_request(boto_session, region: str, target: str, payload: dict) -> dict:
    """
    向 sso.{region}.amazonaws.com 发 SigV4 签名请求（Coral/JSON 1.1 协议）。
    用于 SWBService 内部操作（如 UpdateSsoConfiguration 配置 MFA），service = "sso"。
    """
    import json
    import botocore.auth
    import botocore.awsrequest
    import urllib.request

    url = f"https://sso.{region}.amazonaws.com/control/"
    body = json.dumps(payload).encode()
    app.logger.info(f"_sso_swb_request → {target} payload={json.dumps(payload)}")

    credentials = boto_session.get_credentials().get_frozen_credentials()
    request = botocore.awsrequest.AWSRequest(
        method="POST", url=url, data=body,
        headers={
            "Content-Type": "application/x-amz-json-1.1",
            "X-Amz-Target": target,
        },
    )
    botocore.auth.SigV4Auth(credentials, "sso", region).add_auth(request)
    prepared = request.prepare()

    req = urllib.request.Request(
        url=prepared.url,
        data=prepared.body if isinstance(prepared.body, bytes) else (prepared.body or b""),
        headers=dict(prepared.headers), method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read()
            result = json.loads(raw) if raw else {}
            app.logger.info(f"_sso_swb_request {target} → {resp.status} body={raw[:300]}")
            return result
    except urllib.error.HTTPError as e:
        body_txt = e.read().decode(errors="replace")
        app.logger.error(f"_sso_swb_request {target} → HTTP {e.code}: {body_txt}")
        raise RuntimeError(f"HTTP {e.code}: {body_txt}") from e


@app.route("/api/sso/disable_mfa", methods=["POST"])
def sso_disable_mfa():
    """
    把 IAM Identity Center 的「提示用户进行 MFA」设置改为「从不（DISABLED）」。

    调用 SWBService.UpdateSsoConfiguration（抓包确认）：
        端点:   https://sso.{region}.amazonaws.com/
        Target: SWBService.UpdateSsoConfiguration
        service(SigV4): sso
        关键字段: ssoConfiguration.mfaMode = "DISABLED"

    请求体:
        access_key_id / secret_access_key / session_token / region : 凭证
        instance_arn (可选) : SSO 实例 ARN，留空自动发现
    """
    data = request.get_json() or {}
    s, err = _sso_session(data)
    if err:
        return jsonify({"ok": False, "error": err}), 400

    region       = (data.get("region") or s.region_name or "").strip()
    instance_arn = (data.get("instance_arn") or "").strip()

    if not instance_arn:
        try:
            insts = s.client("sso-admin").list_instances().get("Instances", [])
            if not insts:
                return jsonify({"ok": False, "error":
                    "未发现 Identity Center 实例，请先开通 SSO"}), 400
            instance_arn = insts[0].get("InstanceArn")
        except Exception as e:
            return jsonify({"ok": False, "error": f"查询 SSO 实例失败: {e}"}), 500

    payload = {
        "instanceArn": instance_arn,
        "configurationType": "APP_AUTHENTICATION_CONFIGURATION",
        "ssoConfiguration": {
            "mfaMode": "DISABLED",
            "noMfaSignInBehavior": "ALLOWED_WITH_ENROLLMENT",
            "allowedMfaTypes": ["TOTP", "WEBAUTHN"],
        },
    }

    try:
        result = _sso_swb_request(s, region, "SWBService.UpdateSsoConfiguration", payload)
        return jsonify({
            "ok": True,
            "instance_arn": instance_arn,
            "result": result,
            "message": "已将 MFA 设置改为「从不（DISABLED）」",
        })
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


def _kiro_list_profiles(s, region):
    """列出 Kiro Profile，返回列表。失败返回 []。"""
    try:
        # 抓包确认：请求体是 {"optInFeaturesType": "KIRO"}
        r = _kiro_management_request(s, region, "POST", "/ListProfiles",
                                     {"optInFeaturesType": "KIRO"}, service="codewhisperer")
        return r.get("profiles") or []
    except Exception as e:
        app.logger.error(f"ListProfiles 失败: {e}")
        return []


@app.route("/api/sso/enable_kiro_api", methods=["POST"])
def sso_enable_kiro_api():
    """
    在 Kiro Profile 设置里开启「API Key」功能（控制台 Settings → API 开关）。

    调用 KiroControlPlaneService.UpdateProfile（抓包确认）：
        端点:   https://management.{region}.kiro.dev/
        Target: KiroControlPlaneService.UpdateProfile
        service(SigV4): codewhisperer
        关键字段: optInFeatures.apiKeys.toggle = "ON"

    请求体:
        access_key_id / secret_access_key / session_token / region : 凭证
        profile_arn  (可选) : 目标 Profile ARN，留空自动从 ListProfiles 发现
        instance_arn (可选) : SSO 实例 ARN，留空自动发现
        sso_region   (可选) : 默认同 region
    """
    data = request.get_json() or {}
    s, err = _sso_session(data)
    if err:
        return jsonify({"ok": False, "error": err}), 400

    region       = (data.get("region") or s.region_name or "").strip()
    profile_arn  = (data.get("profile_arn") or "").strip()
    instance_arn = (data.get("instance_arn") or "").strip()
    sso_region   = (data.get("sso_region") or region).strip()

    # ── 发现 Profile ARN：前端传入 → ListProfiles → 缓存 ──────
    prof = None
    profiles = _kiro_list_profiles(s, region)
    if profile_arn:
        prof = next((p for p in profiles if (p.get("arn") or p.get("profileArn")) == profile_arn), None)
    elif profiles:
        prof = profiles[0]
        profile_arn = prof.get("arn") or prof.get("profileArn")

    # ListProfiles 发现不到时，回退到「一键开通 Kiro」缓存的 profileArn
    if not profile_arn:
        profile_arn = _kiro_profile_cache_get(s, region)

    if not profile_arn:
        return jsonify({"ok": False, "error":
            "未发现 Kiro Profile ARN，请先点「一键开通 Kiro」（会自动记录 ARN）"}), 400

    profile_name = (prof.get("name") or prof.get("profileName")) if prof else f"KiroProfile-{region}"

    # ── 自动发现 SSO 实例 ──────────────────────────────────
    if not instance_arn and prof:
        # ListProfiles 响应里是 identityDetails.ssoIdentityDetails
        src = (prof.get("identityDetails", {}).get("ssoIdentityDetails", {})
               or prof.get("identitySource", {}).get("ssoIdentitySource", {}))
        instance_arn = src.get("instanceArn", "")
        sso_region   = src.get("ssoRegion", "") or sso_region
    if not instance_arn:
        try:
            insts = s.client("sso-admin").list_instances().get("Instances", [])
            if insts:
                instance_arn = insts[0].get("InstanceArn")
        except Exception:
            pass

    # 基于现有 profile 完整回传，只把 apiKeys 改成 ON
    existing_feats = (prof or {}).get("optInFeatures", {}) or {}
    # 关键：optInFeaturesType 在 payload 顶层，不在 optInFeatures 内部！
    opt_in = {
        "apiKeys":            {"toggle": "ON"},
        "dashboardAnalytics": existing_feats.get("dashboardAnalytics") or {"toggle": "ON"},
    }
    if existing_feats.get("overageConfiguration"):
        opt_in["overageConfiguration"] = existing_feats["overageConfiguration"]

    active_funcs = (prof or {}).get("activeFunctionalities") or [
        "ANALYSIS", "CONVERSATIONS", "TASK_ASSIST", "TRANSFORMATIONS", "COMPLETIONS"
    ]
    ref_cfg = (prof or {}).get("referenceTrackerConfiguration") or {"recommendationsWithReferences": "ALLOW"}
    res_pol = (prof or {}).get("resourcePolicy") or {"effect": "DENY"}

    payload = {
        "profileArn":  profile_arn,
        "profileName": profile_name,
        "activeFunctionalities": active_funcs,
        "identitySource": {
            "ssoIdentitySource": {
                "instanceArn": instance_arn,
                "ssoRegion":   sso_region or region,
            }
        },
        "optInFeatures": opt_in,
        "optInFeaturesType": "KIRO",   # ← 顶层字段，抓包确认
        "referenceTrackerConfiguration": ref_cfg,
        "resourcePolicy": res_pol,
    }
    app.logger.info(f"enable_kiro_api UpdateProfile payload={json.dumps(payload)}")

    try:
        result = _kiro_management_request(s, region, "POST", "/UpdateProfile", payload, service="codewhisperer")
        # 回查确认 apiKeys 是否真的变成 ON
        verify = None
        try:
            for p in _kiro_list_profiles(s, region):
                if (p.get("arn") or p.get("profileArn")) == profile_arn:
                    verify = p.get("optInFeatures", {}).get("apiKeys", {}).get("toggle")
                    break
        except Exception:
            pass
        return jsonify({
            "ok": True,
            "profile_arn": profile_arn,
            "profile_name": profile_name,
            "apikeys_toggle_after": verify,
            "result": result,
            "message": "已开启 Kiro API Key 功能" + (
                f"（确认 apiKeys={verify}）" if verify else "（但回查未确认，请在控制台核对）"),
        })
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


SSO_CONCURRENCY_DEFAULT = 8
SSO_CONCURRENCY_MAX = 16



# Kiro 企业订阅方案 → q:CreateAssignment subscriptionType 映射
_KIRO_PLAN_TO_SUBSCRIPTION_TYPE = {
    "pro":     "Q_DEVELOPER_STANDALONE_PRO",
    "pro_plus": "Q_DEVELOPER_STANDALONE_PRO_PLUS",
    "pro_max": "Q_DEVELOPER_STANDALONE_PRO_MAX",
    "power":   "Q_DEVELOPER_STANDALONE_POWER",
}


def _kiro_request(boto_session, region: str, method: str, path: str, payload: dict) -> dict:
    """
    向 codewhisperer.{region}.amazonaws.com 发 SigV4 签名请求（Coral/JSON 1.0 协议）。
    Enterprise/IAM Identity Center 账户必须使用此端点（management.kiro.dev 对 IdC token 返回 400/403）。
    使用 Coral 协议：x-amz-target + Content-Type: application/x-amz-json-1.0。
    成功返回响应 dict，失败抛出 RuntimeError。
    """
    import json
    import botocore.auth
    import botocore.awsrequest
    import urllib.request

    # Coral 操作名 → x-amz-target 映射
    _SERVICE_TARGET_MAP = {
        "/CreateAssignment": "AmazonCodeWhisperer.CreateAssignment",
        "/DeleteAssignment": "AmazonCodeWhisperer.DeleteAssignment",
        "/ListAssignments":  "AmazonCodeWhisperer.ListAssignments",
    }
    target = _SERVICE_TARGET_MAP.get(path, f"AmazonCodeWhisperer.{path.lstrip('/')}")

    url = f"https://codewhisperer.{region}.amazonaws.com{path}"
    body = json.dumps(payload).encode() if payload else b""
    app.logger.info(f"_kiro_request → {method} {url} target={target} payload={json.dumps(payload)}")

    credentials = boto_session.get_credentials().get_frozen_credentials()
    request = botocore.awsrequest.AWSRequest(
        method=method,
        url=url,
        data=body,
        headers={
            "Content-Type":  "application/x-amz-json-1.0",
            "Accept":        "application/json",
            "x-amz-target":  target,
        },
    )
    botocore.auth.SigV4Auth(credentials, "q", region).add_auth(request)
    prepared = request.prepare()

    req = urllib.request.Request(
        url=prepared.url,
        data=prepared.body if isinstance(prepared.body, bytes) else (prepared.body or b""),
        headers=dict(prepared.headers),
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read()
            result = json.loads(raw) if raw else {}
            app.logger.info(f"_kiro_request {method} {path} → {resp.status} body={raw[:500]}")
            return result
    except urllib.error.HTTPError as e:
        body_txt = e.read().decode(errors="replace")
        app.logger.error(f"_kiro_request {method} {path} → HTTP {e.code}: {body_txt}")
        raise RuntimeError(f"HTTP {e.code}: {body_txt}") from e
    except Exception as e:
        app.logger.error(f"_kiro_request {method} {path} → {type(e).__name__}: {e}")
        raise


def _kiro_management_request(boto_session, region: str, method: str, path: str, payload: dict, service: str = "q") -> dict:
    """
    向 management.{region}.kiro.dev 发 SigV4 签名请求（Coral/JSON 1.0 协议）。
    用于订阅删除等管理操作（DeleteAssignment 等），service = "q"。
    """
    import json
    import botocore.auth
    import botocore.awsrequest
    import urllib.request

    _SERVICE_TARGET_MAP = {
        "/DeleteAssignment": "KiroControlPlaneQDeveloperService.DeleteAssignment",
        "/CreateAssignment": "KiroControlPlaneQDeveloperService.CreateAssignment",
        "/ListAssignments":  "KiroControlPlaneQDeveloperService.ListAssignments",
        # Profile 管理用的是 KiroControlPlaneService（不带 QDeveloper）
        "/CreateProfile":    "KiroControlPlaneService.CreateProfile",
        "/UpdateProfile":    "KiroControlPlaneService.UpdateProfile",
        "/ListProfiles":     "KiroControlPlaneService.ListProfiles",
    }
    target = _SERVICE_TARGET_MAP.get(path, f"KiroControlPlaneQDeveloperService.{path.lstrip('/')}")

    url = f"https://management.{region}.kiro.dev/"
    body = json.dumps(payload).encode() if payload else b""
    app.logger.info(f"_kiro_management_request → {method} {url} target={target} payload={json.dumps(payload)}")

    credentials = boto_session.get_credentials().get_frozen_credentials()
    request = botocore.awsrequest.AWSRequest(
        method=method,
        url=url,
        data=body,
        headers={
            "Content-Type": "application/x-amz-json-1.0",
            "Accept":       "application/json",
            "x-amz-target": target,
        },
    )
    botocore.auth.SigV4Auth(credentials, service, region).add_auth(request)
    prepared = request.prepare()

    req = urllib.request.Request(
        url=prepared.url,
        data=prepared.body if isinstance(prepared.body, bytes) else (prepared.body or b""),
        headers=dict(prepared.headers),
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read()
            result = json.loads(raw) if raw else {}
            app.logger.info(f"_kiro_management_request {method} {path} → {resp.status} body={raw[:500]}")
            return result
    except urllib.error.HTTPError as e:
        body_txt = e.read().decode(errors="replace")
        app.logger.error(f"_kiro_management_request {method} {path} → HTTP {e.code}: {body_txt}")
        raise RuntimeError(f"HTTP {e.code}: {body_txt}") from e
    except Exception as e:
        app.logger.error(f"_kiro_management_request {method} {path} → {type(e).__name__}: {e}")
        raise


def assign_subscription(boto_session, region: str,
                        principal_type: str, principal_id: str, plan: str) -> dict:
    """
    通过 q:CreateAssignment 为用户或组分配 Kiro 企业订阅。

    参数:
        boto_session   : 包含 AK/SK 的 boto3.Session
        region         : us-east-1 / eu-central-1
        principal_type : "USER" 或 "GROUP"
        principal_id   : IAM Identity Center 的 UserId 或 GroupId
        plan           : pro / pro_plus / pro_max / power

    返回响应 dict；失败抛出 RuntimeError。
    """
    import uuid

    subscription_type = _KIRO_PLAN_TO_SUBSCRIPTION_TYPE.get(plan)
    if not subscription_type:
        raise ValueError(f"未知订阅方案: {plan}，合法值: {list(_KIRO_PLAN_TO_SUBSCRIPTION_TYPE)}")
    if principal_type not in ("USER", "GROUP"):
        raise ValueError(f"principal_type 必须是 USER 或 GROUP，收到: {principal_type}")

    result = _kiro_request(boto_session, region, "POST", "/CreateAssignment", {
        "principalId":       principal_id,
        "principalType":     principal_type,
        "subscriptionType":  subscription_type,
        "clientToken":       str(uuid.uuid4()),
    })
    app.logger.info(f"q:CreateAssignment OK — {principal_type} {principal_id} → {plan} ({subscription_type})")
    return result


def cancel_subscription(boto_session, region: str,
                        principal_type: str, principal_id: str,
                        cancel_type: str = "END_OF_MONTH") -> dict:
    """
    通过 q:DeleteAssignment 取消用户或组的 Kiro 企业订阅。

    参数:
        boto_session   : 包含 AK/SK 的 boto3.Session
        region         : us-east-1 / eu-central-1
        principal_type : "USER" 或 "GROUP"
        principal_id   : IAM Identity Center 的 UserId 或 GroupId
        cancel_type    : "END_OF_MONTH"（月底生效） 或 "IMMEDIATELY"（立即生效）

    返回响应 dict；失败抛出 RuntimeError。
    """
    if cancel_type not in ("END_OF_MONTH", "IMMEDIATELY", "IMMEDIATE"):
        raise ValueError(f"cancel_type 必须是 END_OF_MONTH 或 IMMEDIATELY，收到: {cancel_type}")
    if principal_type not in ("USER", "GROUP"):
        raise ValueError(f"principal_type 必须是 USER 或 GROUP，收到: {principal_type}")

    # 正确字段名是 deletionMode，值是 IMMEDIATE / END_OF_MONTH
    deletion_mode = "IMMEDIATE" if cancel_type in ("IMMEDIATELY", "IMMEDIATE") else "END_OF_MONTH"

    # 发到 management.kiro.dev，才能真正执行立即删除
    result = _kiro_management_request(boto_session, region, "POST", "/DeleteAssignment", {
        "principalId":   principal_id,
        "principalType": principal_type,
        "deletionMode":  deletion_mode,
    })
    app.logger.info(f"q:DeleteAssignment OK — {principal_type} {principal_id} deletionMode={deletion_mode}")
    return result


# 向后兼容别名（_one 函数里之前用的是 assign_subscription_to_user）
def assign_subscription_to_user(boto_session, region: str, user_id: str, plan: str) -> dict:
    return assign_subscription(boto_session, region, "USER", user_id, plan)



def _sso_parse_params(data: dict):
    """解析并校验批量创建参数，返回 (params, error)。两个创建路由共用。"""
    try:
        prefix = (data.get("prefix") or "").strip()
        domain = (data.get("domain") or "").strip()
        count  = int(data.get("count"))
        start  = int(data.get("start", 1))
        pad    = int(data.get("pad", 2))
        conc   = int(data.get("concurrency") or SSO_CONCURRENCY_DEFAULT)
    except (TypeError, ValueError):
        return None, "参数格式不正确"
    if not prefix: return None, "前缀不能为空"
    if not domain: return None, "域名不能为空"
    if count < 1:  return None, "数量必须 >= 1"
    
    # 订阅配置参数
    subscription_mode = (data.get("subscription_mode") or "unified").strip()
    auto_assign = bool(data.get("auto_assign_subscription"))
    
    if subscription_mode == "unified":
        subscription_plan = (data.get("subscription_plan") or "").strip() or None
        return {
            "prefix": prefix, "domain": domain, "count": count,
            "start": start, "pad": pad,
            "concurrency": max(1, min(conc, SSO_CONCURRENCY_MAX)),
            "group":        (data.get("group") or "").strip() or None,
            "create_group": bool(data.get("create_group")),
            "store_id_in":  (data.get("identity_store_id") or "").strip() or None,
            "skip_pwd":     bool(data.get("skip_passwords")),
            "region":       (data.get("region") or "").strip(),
            "subscription_mode": "unified",
            "subscription_plan": subscription_plan,
            "subscription_principal": (data.get("subscription_principal") or "USER").upper(),
            "auto_assign_subscription": auto_assign,
            "individual_subscriptions": None,
        }, None
    else:
        individual_subs = data.get("individual_subscriptions") or {}
        return {
            "prefix": prefix, "domain": domain, "count": count,
            "start": start, "pad": pad,
            "concurrency": max(1, min(conc, SSO_CONCURRENCY_MAX)),
            "group":        (data.get("group") or "").strip() or None,
            "create_group": bool(data.get("create_group")),
            "store_id_in":  (data.get("identity_store_id") or "").strip() or None,
            "skip_pwd":     bool(data.get("skip_passwords")),
            "region":       (data.get("region") or "").strip(),
            "subscription_mode": "individual",
            "subscription_plan": None,
            "subscription_principal": "USER",   # 个性化模式固定 USER
            "auto_assign_subscription": auto_assign,
            "individual_subscriptions": individual_subs,
        }, None


def _sso_batch_events(s, p: dict):
    """批量创建 SSO 用户的核心流程，逐个 yield 事件字典。

    用户之间用线程池并发（IO 密集，绝大部分时间在等 AWS 响应），每完成一个
    立即产出一条 item 事件。gunicorn 跑 gevent worker 时 monkey.patch_all()
    会把线程换成 greenlet，开销更低，行为一致。

    事件类型：stage / start / item / done / error。
    /api/sso/run_stream 把它编码成 SSE 逐条下发，/api/sso/run 收敛成一次性 JSON。
    """
    import concurrent.futures as _cf

    conc = p["concurrency"]

    # ── 准备：用户列表 / identity store ──────────────────────
    yield {"type": "stage", "stage": "init", "message": "解析 identity store..."}
    try:
        users    = sso_core.build_users(p["prefix"], p["domain"], p["count"],
                                       p["start"], p["pad"])
        store_id = sso_core.resolve_identity_store_id(s, p["store_id_in"])
        # 连接池要开到并发数以上，否则线程会堵在 botocore 的连接池上
        ids_cli  = s.client("identitystore", config=sso_core.client_config(conc))
    except Exception as e:
        yield {"type": "error", "error": f"初始化失败: {e}"}
        return

    # ── 登录地址 ─────────────────────────────────────────────
    portal_url    = sso_core.build_portal_url(store_id)
    dualstack_url = ""
    try:
        for inst in s.client("sso-admin").list_instances().get("Instances", []):
            if inst.get("IdentityStoreId") == store_id:
                arn = inst.get("InstanceArn", "")
                dualstack_url = sso_core.build_dualstack_portal_url(
                    arn.split("/")[-1] if "/" in arn else "", p["region"])
                break
    except Exception:
        pass

    # ── 组 ───────────────────────────────────────────────────
    group    = p["group"]
    group_id = None
    if group:
        yield {"type": "stage", "stage": "group", "message": f"处理组 {group}..."}
        try:
            if p["create_group"]:
                group_id, _ = sso_core.ensure_group(ids_cli, store_id, group)
            else:
                group_id = sso_core.find_group_id(ids_cli, store_id, group)
                if not group_id:
                    yield {"type": "error", "error": f"未找到 SSO 组 {group!r}。请先在 IAM Identity Center 创建该组，或在页面勾选“组不存在时自动创建”（需要 identitystore:CreateGroup 权限）。"}
                    return
        except Exception as e:
            yield {"type": "error", "error": f"处理组失败: {e}"}
            return

    total    = len(users)
    skip_pwd = p["skip_pwd"]
    workers  = min(conc, total)
    
    # 订阅配置
    subscription_mode = p.get("subscription_mode", "unified")
    auto_assign_subscription = p.get("auto_assign_subscription", False)
    individual_subscriptions = p.get("individual_subscriptions") or {}
    subscription_plan = p.get("subscription_plan") if subscription_mode == "unified" else None
    subscription_principal = p.get("subscription_principal", "USER")  # USER 或 GROUP

    yield {
        "type": "start", "total": total, "concurrency": workers,
        "identity_store_id": store_id,
        "portal_url": portal_url, "dualstack_url": dualstack_url,
        "group": group or "", "skip_passwords": skip_pwd,
        "subscription_mode": subscription_mode,
        "subscription_plan": subscription_plan or "",
        "auto_assign_subscription": auto_assign_subscription,
        "usernames": [u.username for u in users],
    }

    # 一次性密码走的是自签名的 SWBUPService 接口，用带连接池的 http session
    # 复用 TLS 连接，省掉每个用户一次握手
    http = None if skip_pwd else sso_pwd.new_http_session(workers)

    def _one(idx, u):
        """处理单个用户：创建 → 加组 → 生成密码 → 分配订阅。不抛异常，失败信息塞进 row。"""
        row = {"type": "item", "index": idx,
               "username": u.username, "email": u.email,
               "user_id": "", "portal_url": portal_url,
               "portal_url_dualstack": dualstack_url,
               "group": group or "",
               "subscription_plan": "",
               "one_time_password": "", "status": "", "ok": False,
               "kind": "failed"}
        try:
            # 先建后查：直接 create_user，冲突了才回查，省一次往返
            uid, created = sso_core.create_or_get_user(ids_cli, store_id, u)
            row["user_id"] = uid
            row["ok"]      = True
            row["kind"]    = "created" if created else "skipped"
            row["status"]  = "已创建" if created else "已存在(跳过)"
            if group_id:
                sso_core.add_to_group(ids_cli, store_id, group_id, uid)
                row["status"] += f" / 已加入组 {group}"
        except Exception as e:
            row["status"] = f"失败: {e}"
            row["ok"]     = False
            row["kind"]   = "failed"

        if not skip_pwd and row["user_id"]:
            try:
                row["one_time_password"] = sso_pwd.generate_otp(
                    s, p["region"], row["user_id"], store_id, http=http)
                row["pwd"] = True
            except Exception as e:
                row["one_time_password"] = ""
                row["status"] += f" / 密码失败: {e}"
        
        # 分配订阅（支持统一和个性化两种模式，支持 USER / GROUP 两种主体）
        if auto_assign_subscription and row["user_id"]:
            app.logger.info(f"订阅分配触发 user={u.username} user_id={row['user_id']} mode={subscription_mode} plan={subscription_plan} principal={subscription_principal}")
            try:

                if subscription_mode == "individual":
                    user_sub = individual_subscriptions.get(u.username)
                    if user_sub:
                        user_plan = user_sub.get("plan")
                        if user_plan:
                            assign_subscription(s, p["region"], "USER", row["user_id"], user_plan)
                            row["subscription_assigned"] = True
                            row["subscription_plan"] = user_plan
                            row["status"] += f" / 已分配订阅 {user_plan}（用户）"
                    else:
                        row["subscription_assigned"] = False
                        row["subscription_plan"] = ""
                elif subscription_mode == "unified" and subscription_plan:
                    if subscription_principal == "GROUP" and group_id:
                        # 组订阅：只在第一个用户时分配一次，后续用户通过组继承
                        # 用 user index 判断，idx==1 时分配组订阅
                        if idx == 1:
                            assign_subscription(s, p["region"], "GROUP", group_id, subscription_plan)
                            row["status"] += f" / 已分配组订阅 {subscription_plan}"
                        row["subscription_assigned"] = True
                        row["subscription_plan"] = subscription_plan
                    else:
                        # 用户订阅：每个用户单独分配
                        assign_subscription(s, p["region"], "USER", row["user_id"], subscription_plan)
                        row["subscription_assigned"] = True
                        row["subscription_plan"] = subscription_plan
                        row["status"] += f" / 已分配订阅 {subscription_plan}（用户）"
            except Exception as e:
                row["subscription_assigned"] = False
                row["status"] += f" / 订阅分配失败: {e}"
                app.logger.error(f"订阅分配失败 user_id={row['user_id']} plan={subscription_plan} principal={subscription_principal}: {e}")
        else:
            row["subscription_assigned"] = False
            app.logger.info(f"订阅分配跳过 user={u.username} auto_assign={auto_assign_subscription} user_id={row['user_id']!r} mode={subscription_mode} plan={subscription_plan!r}")
        
        return row

    # ── 并发处理，谁先完成先推谁 ──────────────────────────────
    created = skipped = failed = pwd_ok = subscription_ok = done = 0
    try:
        with _cf.ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(_one, i, u) for i, u in enumerate(users, 1)]
            for fut in _cf.as_completed(futures):
                row = fut.result()
                # 计数只在这里做，避免多线程累加出竞态
                if   row["kind"] == "created": created += 1
                elif row["kind"] == "skipped": skipped += 1
                else:                          failed  += 1
                if row.pop("pwd", False): pwd_ok += 1
                if row.pop("subscription_assigned", False): subscription_ok += 1
                done += 1
                row.update({"done": done, "total": total, "created": created,
                            "skipped": skipped, "failed": failed, "pwd_ok": pwd_ok,
                            "subscription_ok": subscription_ok})
                yield row
    finally:
        if http is not None:
            http.close()

    yield {
        "type": "done", "total": total, "done": done,
        "identity_store_id": store_id,
        "portal_url": portal_url, "dualstack_url": dualstack_url,
        "group": group or "", "concurrency": workers,
        "subscription_mode": subscription_mode,
        "subscription_plan": subscription_plan or "",
        "summary": {"created": created, "skipped": skipped,
                    "failed": failed, "pwd_ok": pwd_ok, "subscription_ok": subscription_ok},
    }


@app.route("/api/sso/run", methods=["POST"])
def sso_run():
    """批量创建 SSO 用户并生成一次性密码，一步返回完整结果（非流式）。

    页面用的是 /api/sso/run_stream，这个保留给脚本类调用。两者共用
    _sso_batch_events，所以并发与请求数优化对二者同时生效。
    """
    data = request.get_json() or {}
    s, err = _sso_session(data)
    if err: return jsonify({"ok": False, "error": err}), 400
    p, err = _sso_parse_params(data)
    if err: return jsonify({"ok": False, "error": err}), 400

    results, meta = [], {}
    for evt in _sso_batch_events(s, p):
        t = evt.get("type")
        if t == "error":
            return jsonify({"ok": False, "error": evt["error"]}), 500
        if t == "item":
            results.append(evt)
        elif t == "done":
            meta = evt

    # 并发下完成顺序是乱的，按原始序号还原，保证导出顺序稳定
    results.sort(key=lambda r: r.get("index", 0))
    return jsonify({
        "ok": True,
        "identity_store_id": meta.get("identity_store_id", ""),
        "portal_url":    meta.get("portal_url", ""),
        "dualstack_url": meta.get("dualstack_url", ""),
        "group":         meta.get("group") or None,
        "summary":       meta.get("summary", {}),
        "results":       results,
    })


@app.route("/api/sso/run_stream", methods=["POST"])
def sso_run_stream():
    """流式批量创建 SSO 用户 —— 每处理完一个用户立即推送 SSE。

    与 /api/sso/run 的区别：前端能实时看到"已创建 x / 共 N"的进度，
    不必等全部跑完才有反馈。事件类型：
      stage  准备阶段提示（解析 identity store / 处理组）
      start  总数、实际并发数与登录地址等元信息
      item   单个用户处理完成（含累计 created/skipped/failed/pwd_ok）
      done   全部结束，带最终汇总
      error  致命错误，流终止
    并发下 item 的到达顺序不等于用户序号，前端按 index 定位。
    """
    data = request.get_json() or {}

    def _sse(payload):
        return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"

    def _err_resp(msg):
        return Response(_sse({"type": "error", "error": msg}),
                        mimetype="text/event-stream", status=400)

    s, err = _sso_session(data)
    if err: return _err_resp(err)
    p, err = _sso_parse_params(data)
    if err: return _err_resp(err)

    app.logger.info(f"run_stream raw: auto_assign={data.get('auto_assign_subscription')!r} mode={data.get('subscription_mode')!r} plan={data.get('subscription_plan')!r} principal={data.get('subscription_principal')!r}")
    app.logger.info(f"run_stream parsed: auto_assign={p.get('auto_assign_subscription')} mode={p.get('subscription_mode')} plan={p.get('subscription_plan')} principal={p.get('subscription_principal')}")

    def _generate():
        for evt in _sso_batch_events(s, p):
            yield _sse(evt)

    return Response(
        stream_with_context(_generate()),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.route("/api/sso/subscriptions", methods=["GET", "POST"])
def list_subscriptions():
    """
    查询所有 Kiro 订阅（从 AWS 实时查询，不是本地库）。

    调用 user-subscriptions:ListUserSubscriptions：
        端点:   https://service.user-subscriptions.{region}.amazonaws.com/ListUserSubscriptions
        service(SigV4): user-subscriptions

    请求体(POST):
        access_key_id / secret_access_key / session_token / region : 凭证
        instance_arn (可选) : 留空自动发现
    """
    import json as _j
    import botocore.auth
    import botocore.awsrequest
    import urllib.request

    data = request.get_json(silent=True) or {}
    s, err = _sso_session(data)
    if err:
        return jsonify({"ok": False, "error": err or "请提供凭证（POST ak/sk）"}), 400

    region       = (data.get("region") or s.region_name or "us-east-1").strip()
    instance_arn = (data.get("instance_arn") or "").strip()
    if not instance_arn:
        try:
            insts = s.client("sso-admin").list_instances().get("Instances", [])
            if not insts:
                return jsonify({"ok": False, "error": "未发现 Identity Center 实例"}), 400
            instance_arn = insts[0].get("InstanceArn")
        except Exception as e:
            return jsonify({"ok": False, "error": f"查询 SSO 实例失败: {e}"}), 500

    url = f"https://service.user-subscriptions.{region}.amazonaws.com/ListUserSubscriptions"
    subs, next_token = [], None
    try:
        creds = s.get_credentials().get_frozen_credentials()
        while True:
            payload = {"instanceArn": instance_arn, "maxResults": 100,
                       "subscriptionRegion": region}
            if next_token:
                payload["nextToken"] = next_token
            body = _j.dumps(payload).encode()
            req_obj = botocore.awsrequest.AWSRequest(
                method="POST", url=url, data=body,
                headers={"Content-Type": "application/json"})
            botocore.auth.SigV4Auth(creds, "user-subscriptions", region).add_auth(req_obj)
            prepared = req_obj.prepare()
            req = urllib.request.Request(url=prepared.url, data=body,
                                         headers=dict(prepared.headers), method="POST")
            with urllib.request.urlopen(req, timeout=15) as resp:
                raw = resp.read() or b"{}"
                r = _j.loads(raw)
            for item in (r.get("subscriptions") or r.get("userSubscriptions")
                         or r.get("UserSubscriptions") or r.get("items") or []):
                status = (item.get("status") or "").upper()
                # 只保留 活跃中(ACTIVE) 和 待激活(PENDING)，过滤掉 CANCELLED
                if status not in ("ACTIVE", "PENDING"):
                    continue
                principal = item.get("principal") or {}
                user_id   = principal.get("user") or principal.get("group") or ""
                sub_type  = (item.get("type") or {}).get("amazonQ") or ""
                subs.append({
                    "user_id":           user_id,
                    "username":          "",  # 稍后用 Identity Store 补
                    "subscription_type": sub_type,
                    "status":            status,
                    "assignment_type":   item.get("aggregatedSubscriptionType") or "",
                    "principal_type":    "GROUP" if principal.get("group") else "USER",
                })
            next_token = r.get("nextToken") or r.get("NextToken")
            if not next_token:
                break

        # 把 user_id 映射成用户名（批量查 Identity Store）
        try:
            store_id = sso_core.resolve_identity_store_id(s, None)
            ids_cli  = s.client("identitystore")
            id2name  = {}
            for sub in subs:
                uid = sub["user_id"]
                if sub["principal_type"] == "USER" and uid and uid not in id2name:
                    try:
                        u = ids_cli.describe_user(IdentityStoreId=store_id, UserId=uid)
                        id2name[uid] = u.get("UserName", "")
                    except Exception:
                        id2name[uid] = ""
            for sub in subs:
                sub["username"] = id2name.get(sub["user_id"], "") or sub["user_id"]
        except Exception as e:
            app.logger.error(f"订阅用户名映射失败: {e}")
            for sub in subs:
                sub["username"] = sub["user_id"]
        return jsonify({"ok": True, "subscriptions": subs, "total": len(subs)})
    except urllib.error.HTTPError as e:
        txt = e.read().decode(errors="replace")
        app.logger.error(f"ListUserSubscriptions HTTP {e.code}: {txt}")
        return jsonify({"ok": False, "error": f"HTTP {e.code}: {txt}"}), 500
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

def _sso_resolve_delete_targets(data: dict, s, store_id: str) -> list[str]:
    """从请求体解析出要删除的用户名列表。

    优先用 ``usernames`` 字段（逗号/换行分隔或列表），
    若为空则按 prefix/count/start/pad 生成（复用创建逻辑）。
    """
    raw = data.get("usernames") or ""
    if isinstance(raw, list):
        names = [n.strip() for n in raw if n.strip()]
    else:
        import re
        names = [n.strip() for n in re.split(r"[,\n\r]+", raw) if n.strip()]

    if not names:
        # 按前缀生成
        prefix = (data.get("prefix") or "").strip()
        domain = (data.get("domain") or "").strip()
        if not prefix:
            raise ValueError("usernames 和 prefix 均为空，无法确定要删除的用户")
        try:
            count = int(data.get("count", 0))
            start = int(data.get("start", 1))
            pad   = int(data.get("pad", 2))
        except (TypeError, ValueError):
            raise ValueError("count/start/pad 格式不正确")
        if count < 1:
            raise ValueError("count 必须 >= 1")
        users = sso_core.build_users(prefix, domain, count, start, pad)
        names = [u.username for u in users]

    return names


@app.route("/api/sso/test_subscribe", methods=["POST"])
def sso_test_subscribe():
    """
    快速测试 q:CreateAssignment，直接返回原始响应，方便诊断订阅失败原因。

    请求体: access_key_id / secret_access_key / session_token / region
            user_id / plan / principal_type(可选，默认USER)
    """
    data = request.get_json() or {}
    s, err = _sso_session(data)
    if err:
        return jsonify({"ok": False, "error": err}), 400

    user_id  = (data.get("user_id") or "").strip()
    plan     = (data.get("plan") or "pro").strip()
    ptype    = (data.get("principal_type") or "USER").upper()
    region   = (data.get("region") or "").strip()

    if not user_id:
        return jsonify({"ok": False, "error": "user_id 不能为空"}), 400

    import uuid
    sub_type = _KIRO_PLAN_TO_SUBSCRIPTION_TYPE.get(plan)
    if not sub_type:
        return jsonify({"ok": False, "error": f"未知 plan: {plan}"}), 400

    payload = {
        "principal": {"type": ptype, "id": user_id},
        "subscriptionType": sub_type,
        "clientToken": str(uuid.uuid4()),
    }

    app.logger.info(f"test_subscribe → POST /CreateAssignment payload={payload}")
    try:
        result = _kiro_request(s, region, "POST", "/CreateAssignment", payload)
        return jsonify({"ok": True, "result": result, "payload_sent": payload})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e), "payload_sent": payload}), 500


@app.route("/api/sso/list_users", methods=["POST"])
def sso_list_users():
    """
    列出 Identity Store 中所有用户。

    请求体:
        access_key_id / secret_access_key / session_token / region : 凭证
        identity_store_id (可选) : 留空自动发现
        max_results (可选) : 最大返回数量，默认 200
    """
    data = request.get_json() or {}
    s, err = _sso_session(data)
    if err:
        return jsonify({"ok": False, "error": err}), 400

    try:
        store_id = sso_core.resolve_identity_store_id(
            s, (data.get("identity_store_id") or "").strip() or None)
        ids_cli  = s.client("identitystore")
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 400

    max_results = int(data.get("max_results") or 500)
    users = []
    try:
        kwargs = {"IdentityStoreId": store_id, "MaxResults": 100}  # API 限制每页最多 100
        while True:
            resp = ids_cli.list_users(**kwargs)
            for u in resp.get("Users", []):
                email = ""
                for e_item in (u.get("Emails") or []):
                    if e_item.get("Primary") or not email:
                        email = e_item.get("Value", "")
                users.append({
                    "user_id":    u.get("UserId", ""),
                    "username":   u.get("UserName", ""),
                    "display_name": u.get("DisplayName", ""),
                    "email":      email,
                })
            next_token = resp.get("NextToken")
            if not next_token or len(users) >= max_results:
                break
            kwargs["NextToken"] = next_token
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

    return jsonify({"ok": True, "users": users, "total": len(users),
                    "identity_store_id": store_id})


@app.route("/api/sso/cancel_preview", methods=["POST"])
def sso_cancel_preview():
    """
    根据用户名/组名列表，查询 Identity Store 中的 principal id，
    再调用 user-subscriptions:ListUserSubscriptions 查询当前订阅状态，
    供前端预览「有订阅可取消 / 无订阅 / 用户不存在」三种状态。

    请求体:
        access_key_id / secret_access_key / session_token / region : 凭证
        principal_type   : "USER" 或 "GROUP"
        names            : ["kiro01","kiro02",...] 或 ["Kiro-Users",...]
        identity_store_id (可选) : 留空自动发现
    """
    data = request.get_json() or {}
    s, err = _sso_session(data)
    if err:
        return jsonify({"ok": False, "error": err}), 400

    ptype   = (data.get("principal_type") or "USER").upper()
    names   = data.get("names") or []
    region  = (data.get("region") or "").strip()
    if not names:
        return jsonify({"ok": False, "error": "names 不能为空"}), 400

    try:
        store_id = sso_core.resolve_identity_store_id(
            s, (data.get("identity_store_id") or "").strip() or None)
        ids_cli  = s.client("identitystore")
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 400

    # ── 第一步：查 principal id ────────────────────────────
    items = []
    for name in names:
        name = name.strip()
        if not name:
            continue
        try:
            if ptype == "USER":
                pid = sso_core.find_existing_user(ids_cli, store_id, name)
            else:
                pid = sso_core.find_group_id(ids_cli, store_id, name)
            items.append({"name": name, "id": pid, "id_found": bool(pid),
                          "subscription": None, "status": "user_not_found" if not pid else "checking"})
        except Exception as e:
            items.append({"name": name, "id": None, "id_found": False,
                          "subscription": None, "status": f"查询失败: {e}"})

    # ── 第二步：对找到 id 的条目标记为可取消（API 无 ListAssignments 端点，跳过订阅查询）
    for item in items:
        if not item["id_found"] or not item["id"]:
            item["status"] = "用户/组不存在于 Identity Store"
            item["can_cancel"] = False
            item["subscription"] = ""
        else:
            # 只要用户存在就允许尝试取消，实际取消时若无订阅 API 会返回错误
            item["status"] = "已找到，可尝试取消"
            item["can_cancel"] = True
            item["subscription"] = "—"

    can_cancel = sum(1 for i in items if i.get("can_cancel"))
    no_sub     = sum(1 for i in items if not i.get("can_cancel") and i["id_found"])
    not_found  = sum(1 for i in items if not i["id_found"])

    return jsonify({
        "ok": True, "items": items,
        "can_cancel": can_cancel, "no_sub": no_sub, "not_found": not_found,
        "principal_type": ptype,
    })


@app.route("/api/sso/cancel_subscription", methods=["POST"])
def sso_cancel_subscription():
    """
    取消单个用户或组的 Kiro 订阅。

    请求体:
        access_key_id / secret_access_key / session_token / region : 凭证
        principal_type  : "USER" 或 "GROUP"
        principal_id    : IAM Identity Center UserId 或 GroupId
        principal_name  : 显示名（可选，仅用于日志）
        cancel_type     : "END_OF_MONTH"（月底） 或 "IMMEDIATELY"（立即）
    """
    data = request.get_json() or {}
    s, err = _sso_session(data)
    if err:
        return jsonify({"ok": False, "error": err}), 400

    principal_type = (data.get("principal_type") or "USER").upper()
    principal_id   = (data.get("principal_id") or "").strip()
    cancel_type    = (data.get("cancel_type") or "END_OF_MONTH").upper()
    region         = (data.get("region") or "").strip()

    if not principal_id:
        return jsonify({"ok": False, "error": "principal_id 不能为空"}), 400
    if principal_type not in ("USER", "GROUP"):
        return jsonify({"ok": False, "error": "principal_type 必须是 USER 或 GROUP"}), 400
    if cancel_type not in ("END_OF_MONTH", "IMMEDIATELY"):
        return jsonify({"ok": False, "error": "cancel_type 必须是 END_OF_MONTH 或 IMMEDIATELY"}), 400
    if not region:
        return jsonify({"ok": False, "error": "region 不能为空"}), 400

    try:
        result = cancel_subscription(s, region, principal_type, principal_id, cancel_type)
        label = "月底生效" if cancel_type == "END_OF_MONTH" else "立即生效"
        return jsonify({"ok": True, "result": result,
                        "principal_type": principal_type,
                        "principal_id": principal_id,
                        "cancel_type": cancel_type,
                        "message": f"订阅已取消（{label}）"})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/sso/cancel_subscription_batch", methods=["POST"])
def sso_cancel_subscription_batch():
    """
    批量取消订阅（用户或组混合列表）。

    请求体:
        access_key_id / secret_access_key / session_token / region : 凭证
        principals  : [{"type":"USER","id":"...","name":"..."},
                        {"type":"GROUP","id":"...","name":"..."},...]
        cancel_type : "END_OF_MONTH" 或 "IMMEDIATELY"
    """
    data = request.get_json() or {}
    s, err = _sso_session(data)
    if err:
        return jsonify({"ok": False, "error": err}), 400

    principals  = data.get("principals") or []
    cancel_type = (data.get("cancel_type") or "END_OF_MONTH").upper()
    region      = (data.get("region") or "").strip()

    if not principals:
        return jsonify({"ok": False, "error": "principals 不能为空"}), 400
    if cancel_type not in ("END_OF_MONTH", "IMMEDIATELY"):
        return jsonify({"ok": False, "error": "cancel_type 必须是 END_OF_MONTH 或 IMMEDIATELY"}), 400
    if not region:
        return jsonify({"ok": False, "error": "region 不能为空"}), 400

    results = []
    ok_count = fail_count = 0
    label = "月底取消" if cancel_type == "END_OF_MONTH" else "已立即取消"

    for item in principals:
        ptype = (item.get("type") or "USER").upper()
        pid   = (item.get("id") or "").strip()
        name  = item.get("name") or pid
        if not pid:
            results.append({"name": name, "type": ptype, "id": pid,
                             "status": "跳过: id 为空", "ok": False})
            continue
        try:
            cancel_subscription(s, region, ptype, pid, cancel_type)
            ok_count += 1
            results.append({"name": name, "type": ptype, "id": pid,
                             "status": label, "ok": True})
        except Exception as e:
            fail_count += 1
            results.append({"name": name, "type": ptype, "id": pid,
                             "status": f"失败: {e}", "ok": False})

    return jsonify({
        "ok": True,
        "cancel_type": cancel_type,
        "summary": {"ok": ok_count, "failed": fail_count},
        "results": results,
    })


@app.route("/api/sso/delete_preview", methods=["POST"])
def sso_delete_preview():
    """预览将要删除的用户（查询是否存在，不实际删除）。"""
    data = request.get_json() or {}
    s, err = _sso_session(data)
    if err:
        return jsonify({"ok": False, "error": err}), 400
    try:
        store_id = sso_core.resolve_identity_store_id(s, (data.get("identity_store_id") or "").strip() or None)
        ids_cli  = s.client("identitystore")
        names    = _sso_resolve_delete_targets(data, s, store_id)
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 400

    items = []
    found = missing = 0
    for name in names:
        uid = sso_core.find_existing_user(ids_cli, store_id, name)
        if uid:
            found += 1
            items.append({"username": name, "user_id": uid, "exists": True})
        else:
            missing += 1
            items.append({"username": name, "user_id": None, "exists": False})

    return jsonify({"ok": True, "items": items, "found": found, "missing": missing})


@app.route("/api/sso/delete_stream", methods=["POST"])
def sso_delete_stream():
    """流式并发批量删除 SSO 用户 —— 每处理完一个用户立即推送 SSE。

    事件类型：
      start  总数与并发数
      item   单个用户完成（含累计计数）
      done   全部结束，带最终汇总
      error  致命错误，流终止
    """
    import concurrent.futures as _cf

    data = request.get_json() or {}

    def _sse(payload):
        return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"

    def _err_resp(msg):
        return Response(_sse({"type": "error", "error": msg}),
                        mimetype="text/event-stream", status=400)

    s, err = _sso_session(data)
    if err: return _err_resp(err)

    targets = data.get("usernames_confirmed") or []
    if not isinstance(targets, list) or not targets:
        return _err_resp("usernames_confirmed 为空")
    try:
        confirm_count = int(data.get("confirm_count", -1))
    except (TypeError, ValueError):
        return _err_resp("confirm_count 格式不正确")
    if confirm_count != len(targets):
        return _err_resp("confirm_count 与实际数量不符，拒绝删除")

    try:
        conc = int(data.get("concurrency") or SSO_CONCURRENCY_DEFAULT)
        conc = max(1, min(conc, SSO_CONCURRENCY_MAX))
    except (TypeError, ValueError):
        conc = SSO_CONCURRENCY_DEFAULT

    try:
        store_id = sso_core.resolve_identity_store_id(
            s, (data.get("identity_store_id") or "").strip() or None)
        ids_cli = s.client("identitystore", config=sso_core.client_config(conc))
    except Exception as e:
        return _err_resp(str(e))

    total   = len(targets)
    workers = min(conc, total)

    def _generate():
        yield _sse({"type": "start", "total": total, "concurrency": workers})

        deleted = [0]; skipped = [0]; failed = [0]; done = [0]
        lock = __import__("threading").Lock()

        def _delete_one(idx, name):
            uid = sso_core.find_existing_user(ids_cli, store_id, name)
            if not uid:
                return {"type": "item", "index": idx, "username": name,
                        "status": "不存在(跳过)", "kind": "skipped"}
            try:
                sso_core.delete_user(ids_cli, store_id, uid)
                return {"type": "item", "index": idx, "username": name,
                        "status": "已删除", "kind": "deleted"}
            except Exception as e:
                return {"type": "item", "index": idx, "username": name,
                        "status": f"失败: {e}", "kind": "failed"}

        with _cf.ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(_delete_one, i, name): name
                       for i, name in enumerate(targets, 1)}
            for fut in _cf.as_completed(futures):
                row = fut.result()
                with lock:
                    if   row["kind"] == "deleted": deleted[0] += 1
                    elif row["kind"] == "skipped": skipped[0] += 1
                    else:                           failed[0]  += 1
                    done[0] += 1
                    row.update({"done": done[0], "total": total,
                                "deleted": deleted[0], "skipped": skipped[0],
                                "failed": failed[0]})
                yield _sse(row)

        yield _sse({"type": "done", "total": total,
                    "summary": {"deleted": deleted[0], "skipped": skipped[0], "failed": failed[0]}})

    return Response(
        stream_with_context(_generate()),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.route("/api/sso/delete_run", methods=["POST"])
def sso_delete_run():
    """批量删除 SSO 用户（高并发，需前端二次确认）。

    请求体必须包含：
      - ``usernames_confirmed``：已确认要删除的用户名列表
      - ``confirm_count``：与列表长度相同的整数（防误触）
      - ``concurrency``（可选）：并发删除的线程数，默认 8，最大 16
      - ``cancel_sub_first``（可选）：是否先尝试取消订阅，默认 False
    """
    import concurrent.futures as _cf

    data = request.get_json() or {}
    s, err = _sso_session(data)
    if err:
        return jsonify({"ok": False, "error": err}), 400

    targets = data.get("usernames_confirmed") or []
    if not isinstance(targets, list) or not targets:
        return jsonify({"ok": False, "error": "usernames_confirmed 为空"}), 400
    try:
        confirm_count = int(data.get("confirm_count", -1))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "confirm_count 格式不正确"}), 400
    if confirm_count != len(targets):
        return jsonify({"ok": False, "error": "confirm_count 与实际数量不符，拒绝删除"}), 400

    try:
        conc = int(data.get("concurrency") or SSO_CONCURRENCY_DEFAULT)
        conc = max(1, min(conc, SSO_CONCURRENCY_MAX))
    except (TypeError, ValueError):
        conc = SSO_CONCURRENCY_DEFAULT

    try:
        store_id = sso_core.resolve_identity_store_id(s, (data.get("identity_store_id") or "").strip() or None)
        ids_cli  = s.client("identitystore", config=sso_core.client_config(conc))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 400

    region = (data.get("region") or s.region_name or "").strip()
    cancel_sub_first = data.get("cancel_sub_first", False)

    def _delete_one(name: str) -> dict:
        """删除单个用户，不抛异常，失败信息返回 dict。"""
        uid = sso_core.find_existing_user(ids_cli, store_id, name)
        if not uid:
            return {"username": name, "status": "不存在(跳过)", "kind": "skipped"}

        sub_note = ""
        if cancel_sub_first and region:
            try:
                cancel_subscription(s, region, "USER", uid, "IMMEDIATE")
                sub_note = " / 已取消订阅"
            except Exception as e:
                msg = str(e).lower()
                if "not found" not in msg and "no subscription" not in msg and "does not" not in msg:
                    sub_note = f" / 取消订阅失败: {str(e)[:60]}"

        try:
            sso_core.delete_user(ids_cli, store_id, uid)
            return {"username": name, "status": "已删除" + sub_note, "kind": "deleted"}
        except Exception as e:
            return {"username": name, "status": f"失败: {e}" + sub_note, "kind": "failed"}

    results = []
    workers = min(conc, len(targets))
    with _cf.ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(_delete_one, name) for name in targets]
        for fut in _cf.as_completed(futures):
            results.append(fut.result())

    # 按原始顺序排列结果
    name_to_result = {r["username"]: r for r in results}
    results = [name_to_result[name] for name in targets if name in name_to_result]

    deleted = sum(1 for r in results if r["kind"] == "deleted")
    skipped = sum(1 for r in results if r["kind"] == "skipped")
    failed  = sum(1 for r in results if r["kind"] == "failed")

    return jsonify({
        "ok": True,
        "summary": {"deleted": deleted, "skipped": skipped, "failed": failed},
        "results": results,
        "concurrency": workers,
    })


# ── 火山引擎 / BytePlus ModelArk 素材清理 ─────────────────────────────
# 核心逻辑（签名、分页、限速重试、并发删除）在 ModerArk.py，这里只做页面和 SSE 接口
import ModerArk


@app.route("/volc/asset-cleanup")
def volc_asset_cleanup_page():
    return render_template("volc_asset_cleanup.html")


def _volc_sse(obj):
    return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"


def _volc_stream(gen):
    return Response(
        stream_with_context(gen),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _volc_ark(data):
    ak = (data.get("access_key") or "").strip()
    sk = (data.get("secret_key") or "").strip()
    project = (data.get("project") or "").strip()
    if not ak or not sk:
        return None, "请填写 AK/SK"
    if not project:
        return None, "请填写项目名称"
    try:
        qps = min(max(float(data.get("qps") or ModerArk.DEFAULT_QPS), 1), 50)
    except (TypeError, ValueError):
        qps = ModerArk.DEFAULT_QPS
    return ModerArk.Ark(ak, sk, project, qps), None


@app.route("/api/volc/list_asset_groups", methods=["POST"])
def volc_list_asset_groups():
    """NextToken 分页列出项目下全部资产组，逐页推送进度，最后推送完整列表"""
    data = request.get_json() or {}
    ark, err = _volc_ark(data)
    types = [t for t in (data.get("group_types") or ModerArk.GROUP_TYPES) if t in ModerArk.GROUP_TYPES]

    def _gen():
        if err:
            yield _volc_sse({"type": "error", "error": err})
            return
        if not types:
            yield _volc_sse({"type": "error", "error": "请至少选择一种素材组类型"})
            return
        all_groups = []
        try:
            for gt in types:
                n = 0
                for items in ark.iter_group_pages(gt):
                    all_groups.extend(items)
                    n += len(items)
                    yield _volc_sse({"type": "progress", "group_type": gt, "count": n})
        except RuntimeError as e:
            yield _volc_sse({"type": "error", "error": str(e)})
            return
        all_groups = list({g["id"]: g for g in all_groups}.values())   # 去重
        counts = {gt: sum(1 for g in all_groups if g["type"] == gt) for gt in types}
        yield _volc_sse({"type": "done", "groups": all_groups, "counts": counts})

    return _volc_stream(_gen())


@app.route("/api/volc/delete_asset_groups", methods=["POST"])
def volc_delete_asset_groups():
    """并发删除资产组（组内素材一并删除），逐个推送结果；浏览器断开即停止"""
    data = request.get_json() or {}
    ark, err = _volc_ark(data)
    ids = [str(i).strip() for i in (data.get("group_ids") or []) if str(i).strip()]
    try:
        workers = min(max(int(data.get("workers") or ModerArk.DEFAULT_WORKERS), 1), 20)
    except (TypeError, ValueError):
        workers = ModerArk.DEFAULT_WORKERS

    def _gen():
        if err:
            yield _volc_sse({"type": "error", "error": err})
            return
        if not ids:
            yield _volc_sse({"type": "error", "error": "没有要删除的资产组"})
            return
        app.logger.info("volc asset cleanup start: project=%s groups=%d", ark.project, len(ids))
        stop = threading.Event()
        ok_n = fail_n = 0
        try:
            for gid, ok, msg in ModerArk.delete_many(ark, ids, workers, stop):
                ok_n += ok
                fail_n += (not ok)
                yield _volc_sse({"type": "item", "id": gid, "ok": ok, "msg": msg,
                                 "done": ok_n + fail_n, "total": len(ids)})
        finally:
            stop.set()   # 浏览器断开 / 点停止时进入这里，不再发起新删除
            app.logger.info("volc asset cleanup end: project=%s ok=%d failed=%d", ark.project, ok_n, fail_n)
        yield _volc_sse({"type": "done", "success": ok_n, "failed": fail_n, "total": len(ids)})

    return _volc_stream(_gen())


# ── 开发服务器入口（必须放在文件最末尾，确保所有路由已注册）────────────────
if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5001, debug=False, use_reloader=False, threaded=True)
