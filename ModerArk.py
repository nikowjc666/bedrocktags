"""BytePlus ModelArk 私有素材库清理工具（国际站，本地单文件，独立于 AWS 系统）

网页模式（默认）：python ModerArk.py
    自动打开 http://127.0.0.1:5055 ，在网页里填 AK / SK / 项目名称，查询后删除。
命令行模式：     python ModerArk.py --cli

删除资产组会同时删除组内全部素材，所以按组删除即可。
依赖：pip install requests flask
"""
import sys
import json
import hashlib
import hmac
import datetime
import time
import threading
import getpass
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

# ========== 配置（一般不用改） ==========
REGION = "ap-southeast-1"
SERVICE = "ark"
HOST = "ark.ap-southeast-1.byteplusapi.com"
API_VERSION = "2024-01-01"
GROUP_TYPES = ["AIGC", "LivenessFace"]   # 虚拟人像 / 真人素材
PAGE_SIZE = 100
DEFAULT_WORKERS = 5    # 并发线程数
DEFAULT_QPS = 5        # 每秒最多请求数（删除接口限流值未公开）
MAX_RETRIES = 5        # 429 / 5xx / 超时的重试次数
WEB_HOST = "127.0.0.1" # 只监听本机，别人访问不到
WEB_PORT = 5055
# =======================================


# ───────────────────────── 核心：签名 / 调用 / 查询 / 删除 ─────────────────────────
class RateLimiter:
    def __init__(self, qps):
        self.interval = 1.0 / max(qps, 0.1)
        self.lock = threading.Lock()
        self.next_time = time.monotonic()

    def wait(self):
        with self.lock:
            now = time.monotonic()
            if self.next_time > now:
                time.sleep(self.next_time - now)
            self.next_time = max(self.next_time, now) + self.interval


class Ark:
    def __init__(self, ak, sk, project, qps=DEFAULT_QPS):
        self.ak, self.sk, self.project = ak, sk, project
        self.limiter = RateLimiter(qps)
        self.session = requests.Session()

    def _sign(self, query_string, body):
        x_date = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        short_date = x_date[:8]
        body_hash = hashlib.sha256(body.encode("utf-8")).hexdigest()
        signed_headers = "content-type;host;x-content-sha256;x-date"
        canonical_headers = (
            f"content-type:application/json\n"
            f"host:{HOST}\n"
            f"x-content-sha256:{body_hash}\n"
            f"x-date:{x_date}\n"
        )
        canonical_query = "&".join(sorted(query_string.split("&")))
        canonical_request = f"POST\n/\n{canonical_query}\n{canonical_headers}\n{signed_headers}\n{body_hash}"
        scope = f"{short_date}/{REGION}/{SERVICE}/request"
        string_to_sign = f"HMAC-SHA256\n{x_date}\n{scope}\n{hashlib.sha256(canonical_request.encode('utf-8')).hexdigest()}"

        def h(key, msg):
            return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()

        k = h(h(h(h(self.sk.encode("utf-8"), short_date), REGION), SERVICE), "request")
        signature = hmac.new(k, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
        return {
            "Content-Type": "application/json",
            "Host": HOST,
            "X-Date": x_date,
            "X-Content-Sha256": body_hash,
            "Authorization": f"HMAC-SHA256 Credential={self.ak}/{scope}, SignedHeaders={signed_headers}, Signature={signature}",
        }

    def call(self, action, payload):
        """返回 (ok, data_or_error, error_code)。BytePlus 业务错误可能以 HTTP 200 返回，需检查 ResponseMetadata.Error"""
        body = json.dumps(payload, separators=(",", ":"))
        query = f"Action={action}&Version={API_VERSION}"
        url = f"https://{HOST}/?{query}"
        last_err, last_code = "", ""
        for attempt in range(MAX_RETRIES + 1):
            if attempt:
                time.sleep(min(2 ** attempt, 30))
            self.limiter.wait()
            try:
                resp = self.session.post(url, headers=self._sign(query, body), data=body, timeout=30)
            except requests.RequestException as e:
                last_err, last_code = f"请求异常: {e}", "NetworkError"
                continue
            try:
                data = resp.json()
            except ValueError:
                last_err, last_code = f"HTTP {resp.status_code}: {resp.text[:300]}", str(resp.status_code)
                if resp.status_code == 429 or resp.status_code >= 500:
                    continue
                return False, last_err, last_code

            err = data.get("ResponseMetadata", {}).get("Error")
            if resp.status_code == 200 and not err:
                return True, data, ""
            code = (err or {}).get("Code", str(resp.status_code))
            last_err = f"HTTP {resp.status_code}: {(err or {}).get('Message') or json.dumps(err or data, ensure_ascii=False)}"
            last_code = code
            if not (resp.status_code == 429 or resp.status_code >= 500
                    or "Throttl" in code or "RateLimit" in code or "Flow" in code):
                return False, last_err, last_code
        return False, f"重试 {MAX_RETRIES} 次仍失败: {last_err}", last_code

    def iter_group_pages(self, group_type):
        """逐页 yield [{"type","id","name"}]；失败抛 RuntimeError。
        用 MaxResults + NextToken 分页（PageNumber 方式最多只能翻到第 10000 条）。"""
        token, page = None, 1
        seen_tokens = set()
        while True:
            payload = {
                "Filter": {"GroupType": group_type},
                "ProjectName": self.project,
                "MaxResults": PAGE_SIZE,
                "SortBy": "CreateTime",
                "SortOrder": "Desc",
            }
            if token:
                payload["NextToken"] = token
            ok, data, _ = self.call("ListAssetGroups", payload)
            if not ok:
                raise RuntimeError(f"[{group_type}] 第 {page} 页查询失败: {data}")
            result = data.get("Result", {})
            items = result.get("Items", [])
            yield [{"type": group_type, "id": it["Id"], "name": it.get("Name", "")} for it in items]
            token = result.get("NextToken")
            if not token or token in seen_tokens:   # 没有 NextToken 即已取完；防止异常时死循环
                return
            seen_tokens.add(token)
            page += 1

    def delete_group(self, group_id):
        ok, data, code = self.call("DeleteAssetGroup", {"Id": group_id, "ProjectName": self.project})
        if ok:
            return True, ""
        if "NotFound" in code:   # 超时重试时上一次可能已删除成功
            return True, "已不存在"
        return False, data


def delete_many(ark, group_ids, workers, stop):
    """并发删除，逐个 yield (group_id, ok, msg)；stop 置位后不再发起新删除"""
    def task(gid):
        if stop.is_set():
            return gid, False, "已取消"
        ok, msg = ark.delete_group(gid)
        return gid, ok, msg

    pool = ThreadPoolExecutor(max_workers=workers)
    futures = [pool.submit(task, gid) for gid in group_ids]
    try:
        for fut in as_completed(futures):
            yield fut.result()
    finally:
        stop.set()
        for f in futures:
            f.cancel()
        pool.shutdown(wait=True)


# ───────────────────────── 网页模式 ─────────────────────────
PAGE_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>ModelArk 素材清理</title>
<style>
:root{--bg:#f1f5f9;--sf:#fff;--sf2:#f8fafc;--bd:#e2e8f0;--tx:#0f172a;--t2:#64748b;--pr:#0ea5e9;--ph:#0284c7;
--ok:#16a34a;--okb:#f0fdf4;--okd:#bbf7d0;--er:#dc2626;--erb:#fef2f2;--erd:#fecaca;--wa:#d97706;--wab:#fffbeb;--wad:#fde68a;--r:7px}
*{margin:0;padding:0;box-sizing:border-box}
body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"PingFang SC","Microsoft YaHei",sans-serif;background:var(--bg);color:var(--tx);font-size:13px;line-height:1.5}
.h{background:linear-gradient(135deg,#0c4a6e,#0369a1);color:#fff;padding:12px 20px}
.h h1{font-size:16px;font-weight:600}.h .s{font-size:12px;opacity:.7}
.b{max-width:900px;margin:16px auto;padding:0 14px 30px;display:flex;flex-direction:column;gap:12px}
.card{background:var(--sf);border:1px solid var(--bd);border-radius:var(--r);overflow:hidden}
.sht{display:flex;align-items:center;gap:8px;padding:9px 12px;font-weight:600;background:var(--sf2);border-bottom:1px solid var(--bd)}
.step{width:20px;height:20px;border-radius:50%;background:var(--pr);color:#fff;font-size:11px;display:flex;align-items:center;justify-content:center}
.sub{margin-left:auto;font-weight:400;color:var(--t2);font-size:12px}
.sb{padding:12px}
.fr{display:flex;flex-wrap:wrap;gap:10px;align-items:flex-end;margin-bottom:10px}
.fg{display:flex;flex-direction:column;gap:3px;flex:1;min-width:120px}
.fg label{font-size:12px;color:var(--t2)}
.fg input{height:32px;padding:0 10px;border:1px solid var(--bd);border-radius:5px;font-size:13px;outline:none}
.fg input:focus{border-color:var(--pr);box-shadow:0 0 0 2px rgba(14,165,233,.15)}
.chk{display:inline-flex;align-items:center;gap:5px;cursor:pointer;margin-right:14px}
.btn{height:32px;padding:0 14px;border:1px solid var(--bd);border-radius:5px;background:var(--sf);cursor:pointer;font-size:13px}
.btn:hover{border-color:var(--pr);color:var(--pr)}
.btn:disabled{opacity:.45;cursor:not-allowed}
.bp{background:var(--pr);color:#fff;border-color:transparent}.bp:hover{background:var(--ph);color:#fff}
.bd{background:var(--er);color:#fff;border-color:transparent}.bd:hover{background:#b91c1c;color:#fff}
.st{padding:8px 10px;border-radius:5px;margin-top:8px;white-space:pre-line}
.st.er{background:var(--erb);border:1px solid var(--erd);color:var(--er)}
.st.ok{background:var(--okb);border:1px solid var(--okd);color:var(--ok)}
.st.wa{background:var(--wab);border:1px solid var(--wad);color:var(--wa)}
.st.info{background:#f0f9ff;border:1px solid #bae6fd;color:#0369a1}
.tw{max-height:300px;overflow-y:auto;border:1px solid var(--bd);border-radius:5px;margin-top:8px}
table{width:100%;border-collapse:collapse;font-size:12px}
th,td{text-align:left;padding:5px 9px;border-bottom:1px solid var(--bd)}
th{background:var(--sf2);color:var(--t2);position:sticky;top:0}
.mono{font-family:Consolas,monospace;font-size:11px}
.pbar{height:10px;background:var(--sf2);border:1px solid var(--bd);border-radius:6px;overflow:hidden;margin-top:10px}
.pbar>div{height:100%;width:0;background:var(--er);transition:width .2s}
.stats{display:flex;flex-wrap:wrap;gap:16px;margin-top:6px;color:var(--t2)}.stats b{color:var(--tx)}
.hint{color:var(--t2);font-size:12px;margin-top:6px}
</style></head><body>
<div class="h"><h1>ModelArk 素材清理</h1><div class="s">BytePlus 国际站 · ap-southeast-1 · 本地工具，按项目删除全部资产组及组内素材</div></div>
<div class="b">
  <div class="card">
    <div class="sht"><span class="step">1</span>凭证与项目<span class="sub">IAM AK/SK，需要 ArkFullAccess；不会保存</span></div>
    <div class="sb">
      <div class="fr">
        <div class="fg" style="flex:2"><label>Access Key</label><input id="ak" autocomplete="off" placeholder="AKLT..."></div>
        <div class="fg" style="flex:2"><label>Secret Key</label><input id="sk" type="password" autocomplete="off"></div>
      </div>
      <div class="fr">
        <div class="fg" style="flex:2"><label>项目名称 (ProjectName)</label><input id="project" autocomplete="off" placeholder="例如 default"></div>
        <div class="fg"><label>并发数</label><input id="workers" type="number" value="5" min="1" max="20"></div>
        <div class="fg"><label>每秒请求数上限</label><input id="qps" type="number" value="5" min="1" max="50"></div>
      </div>
      <div class="fr" style="align-items:center">
        <label class="chk"><input type="checkbox" class="gt" value="AIGC" checked>AIGC（虚拟人像）</label>
        <label class="chk"><input type="checkbox" class="gt" value="LivenessFace" checked>LivenessFace（真人素材）</label>
        <button class="btn bp" id="btnList" onclick="listGroups()">查询资产组</button>
      </div>
      <div id="listMsg"></div>
    </div>
  </div>
  <div class="card">
    <div class="sht"><span class="step">2</span>确认并删除<span class="sub">删除组会同时删除组内全部素材，不可恢复</span></div>
    <div class="sb">
      <div id="summary" class="hint">先在上方查询资产组</div>
      <div class="tw" id="tw" style="display:none"><table><thead><tr><th>类型</th><th>组 ID</th><th>名称</th></tr></thead><tbody id="tb"></tbody></table></div>
      <div class="fr" style="margin-top:10px;margin-bottom:0">
        <button class="btn bd" id="btnDel" onclick="startDelete(false)" disabled>删除全部</button>
        <button class="btn" id="btnRetry" onclick="startDelete(true)" style="display:none">重试失败项</button>
        <button class="btn" id="btnStop" onclick="stopDelete()" style="display:none">停止</button>
        <button class="btn" id="btnExport" onclick="exportFailed()" style="display:none">导出失败列表</button>
      </div>
      <div id="prog" style="display:none">
        <div class="pbar"><div id="pbarIn"></div></div>
        <div class="stats">
          <span>进度 <b id="sDone">0</b> / <b id="sTotal">0</b></span>
          <span>成功 <b id="sOk" style="color:var(--ok)">0</b></span>
          <span>失败 <b id="sFail" style="color:var(--er)">0</b></span>
          <span>速度 <b id="sRate">0</b> 个/秒</span>
          <span>预计剩余 <b id="sEta">-</b></span>
        </div>
        <div class="hint">删除过程中请保持本页面打开。关闭页面或点"停止"会中止删除；已删除的不会恢复，重新查询即可继续删剩下的。</div>
      </div>
      <div id="delMsg"></div>
    </div>
  </div>
</div>
<script>
var groups=[],failed=[],ctrl=null,listedProject="";
function $(i){return document.getElementById(i)}
function es(s){var d=document.createElement("div");d.textContent=s==null?"":String(s);return d.innerHTML}
function msg(id,t,type){$(id).innerHTML=t?'<div class="st '+type+'">'+es(t)+'</div>':""}
function base(){return{access_key:$("ak").value.trim(),secret_key:$("sk").value.trim(),project:$("project").value.trim(),
  qps:parseFloat($("qps").value)||5,workers:parseInt($("workers").value,10)||5}}
async function readSSE(url,body,onEvent,signal){
  var r=await fetch(url,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body),signal:signal});
  var reader=r.body.getReader(),dec=new TextDecoder(),buf="";
  while(true){var x=await reader.read();if(x.done)break;
    buf+=dec.decode(x.value,{stream:true});var parts=buf.split("\n\n");buf=parts.pop();
    parts.forEach(function(p){if(p.indexOf("data:")===0)onEvent(JSON.parse(p.slice(5)))});}
}
async function listGroups(){
  var b=base();b.group_types=Array.from(document.querySelectorAll(".gt:checked")).map(function(c){return c.value});
  if(!b.access_key||!b.secret_key){msg("listMsg","请填写 AK/SK","wa");return}
  if(!b.project){msg("listMsg","请填写项目名称","wa");return}
  if(!b.group_types.length){msg("listMsg","请至少勾选一种类型","wa");return}
  var btn=$("btnList");btn.disabled=true;btn.textContent="查询中...";
  groups=[];failed=[];listedProject="";renderGroups();msg("delMsg","");$("prog").style.display="none";
  $("btnRetry").style.display="none";$("btnExport").style.display="none";
  try{await readSSE("/api/list",b,function(ev){
      if(ev.type==="progress")msg("listMsg","["+ev.group_type+"] 已查询 "+ev.count+" 个...","info");
      else if(ev.type==="error")msg("listMsg",ev.error,"er");
      else if(ev.type==="done"){groups=ev.groups;listedProject=b.project;
        var parts=Object.keys(ev.counts).map(function(k){return k+": "+ev.counts[k]});
        msg("listMsg","查询完成，共 "+groups.length+" 个资产组（"+parts.join("，")+"）",groups.length?"ok":"wa");renderGroups();}
    });
  }catch(e){msg("listMsg","错误："+e.message,"er")}
  finally{btn.disabled=false;btn.textContent="查询资产组"}
}
function renderGroups(){
  var tb=$("tb");
  if(!groups.length){$("tw").style.display="none";$("btnDel").disabled=true;
    $("summary").textContent=listedProject?"项目 "+listedProject+" 下没有资产组":"先在上方查询资产组";return}
  var html="";groups.slice(0,500).forEach(function(g){html+='<tr><td>'+es(g.type)+'</td><td class="mono">'+es(g.id)+'</td><td>'+es(g.name)+'</td></tr>'});
  if(groups.length>500)html+='<tr><td colspan="3" style="color:var(--t2)">... 仅显示前 500 条，共 '+groups.length+' 条</td></tr>';
  tb.innerHTML=html;$("tw").style.display="block";$("btnDel").disabled=false;
  $("summary").innerHTML="项目 <b>"+es(listedProject)+"</b> 共 <b>"+groups.length+"</b> 个资产组待删除";
}
async function startDelete(retryOnly){
  var b=base();
  if(b.project!==listedProject){msg("delMsg","项目名称已修改，请重新查询后再删除","wa");return}
  var ids=(retryOnly?failed:groups).map(function(g){return g.id});if(!ids.length)return;
  var w=prompt("将删除项目 \""+listedProject+"\" 的 "+ids.length+" 个资产组及组内全部素材，不可恢复。\n\n请输入项目名称确认：");
  if(w===null)return;if(w.trim()!==listedProject){alert("项目名称不一致，已取消");return}
  var byId={};groups.forEach(function(g){byId[g.id]=g});
  var newFailed=[],okN=0,failN=0,start=Date.now(),finished=false,hadErr=false;b.group_ids=ids;
  $("prog").style.display="block";$("sTotal").textContent=ids.length;
  ["sDone","sOk","sFail","sRate"].forEach(function(i){$(i).textContent="0"});$("sEta").textContent="-";$("pbarIn").style.width="0";
  $("btnDel").disabled=true;$("btnList").disabled=true;$("btnRetry").style.display="none";$("btnExport").style.display="none";
  $("btnStop").style.display="inline-block";msg("delMsg","删除中...","info");ctrl=new AbortController();
  try{await readSSE("/api/delete",b,function(ev){
      if(ev.type==="error"){hadErr=true;msg("delMsg",ev.error,"er");return}
      if(ev.type==="item"){
        if(ev.ok)okN++;else{failN++;newFailed.push(Object.assign({},byId[ev.id]||{id:ev.id},{msg:ev.msg}))}
        var sec=(Date.now()-start)/1000,rate=ev.done/Math.max(sec,.001),eta=(ev.total-ev.done)/Math.max(rate,.001);
        $("sDone").textContent=ev.done;$("sOk").textContent=okN;$("sFail").textContent=failN;$("sRate").textContent=rate.toFixed(1);
        $("sEta").textContent=eta<60?Math.round(eta)+" 秒":(eta/60).toFixed(1)+" 分钟";$("pbarIn").style.width=(ev.done*100/ev.total).toFixed(1)+"%";}
      if(ev.type==="done"){finished=true;
        msg("delMsg","完成：成功 "+ev.success+"，失败 "+ev.failed+(ev.failed?"\n可点\"重试失败项\"，或调低并发/每秒请求数后重试":""),ev.failed?"wa":"ok")}
    },ctrl.signal);
    if(!finished&&!hadErr)msg("delMsg","连接中断：成功 "+okN+"，失败 "+failN+"。重新查询可继续删除剩余部分","wa");
  }catch(e){
    if(e.name==="AbortError")msg("delMsg","已停止：成功 "+okN+"，失败 "+failN+"。重新查询可继续删除剩余部分","wa");
    else msg("delMsg","错误："+e.message,"er");
  }finally{
    ctrl=null;failed=newFailed;$("btnStop").style.display="none";$("btnList").disabled=false;
    if(failed.length){$("btnRetry").style.display="inline-block";$("btnExport").style.display="inline-block"}
    if(finished){var fs={},at={};failed.forEach(function(f){fs[f.id]=1});ids.forEach(function(i){at[i]=1});
      groups=groups.filter(function(g){return !at[g.id]||fs[g.id]});renderGroups()}
    else $("btnDel").disabled=false;
  }
}
function stopDelete(){if(ctrl)ctrl.abort()}
function exportFailed(){
  var lines=["type\tid\tname\terror"].concat(failed.map(function(f){return[f.type||"",f.id,f.name||"",(f.msg||"").replace(/\s+/g," ")].join("\t")}));
  var a=document.createElement("a");a.href=URL.createObjectURL(new Blob([lines.join("\n")],{type:"text/tab-separated-values"}));
  a.download="ark_failed_"+listedProject+".tsv";a.click();
}
</script></body></html>"""


def run_web():
    from flask import Flask, Response, request, stream_with_context

    app = Flask(__name__)

    def sse(obj):
        return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"

    def stream(gen):
        return Response(stream_with_context(gen), mimetype="text/event-stream",
                        headers={"Cache-Control": "no-cache"})

    def make_ark(data):
        ak = (data.get("access_key") or "").strip()
        sk = (data.get("secret_key") or "").strip()
        project = (data.get("project") or "").strip()
        if not ak or not sk:
            return None, "请填写 AK/SK"
        if not project:
            return None, "请填写项目名称"
        try:
            qps = min(max(float(data.get("qps") or DEFAULT_QPS), 1), 50)
        except (TypeError, ValueError):
            qps = DEFAULT_QPS
        return Ark(ak, sk, project, qps), None

    @app.get("/")
    def index():
        return PAGE_HTML

    @app.post("/api/list")
    def api_list():
        data = request.get_json() or {}
        ark, err = make_ark(data)
        types = [t for t in (data.get("group_types") or GROUP_TYPES) if t in GROUP_TYPES]

        def gen():
            if err:
                yield sse({"type": "error", "error": err})
                return
            all_groups = []
            try:
                for gt in types:
                    n = 0
                    for items in ark.iter_group_pages(gt):
                        all_groups.extend(items)
                        n += len(items)
                        yield sse({"type": "progress", "group_type": gt, "count": n})
            except RuntimeError as e:
                yield sse({"type": "error", "error": str(e)})
                return
            all_groups = list({g["id"]: g for g in all_groups}.values())   # 去重
            counts = {gt: sum(1 for g in all_groups if g["type"] == gt) for gt in types}
            yield sse({"type": "done", "groups": all_groups, "counts": counts})

        return stream(gen())

    @app.post("/api/delete")
    def api_delete():
        data = request.get_json() or {}
        ark, err = make_ark(data)
        ids = [str(i).strip() for i in (data.get("group_ids") or []) if str(i).strip()]
        try:
            workers = min(max(int(data.get("workers") or DEFAULT_WORKERS), 1), 20)
        except (TypeError, ValueError):
            workers = DEFAULT_WORKERS

        def gen():
            if err:
                yield sse({"type": "error", "error": err})
                return
            if not ids:
                yield sse({"type": "error", "error": "没有要删除的资产组"})
                return
            print(f"[删除] 项目 {ark.project}：{len(ids)} 个资产组")
            stop = threading.Event()
            ok_n = fail_n = 0
            try:
                for gid, ok, msg in delete_many(ark, ids, workers, stop):
                    ok_n += ok
                    fail_n += (not ok)
                    yield sse({"type": "item", "id": gid, "ok": ok, "msg": msg,
                               "done": ok_n + fail_n, "total": len(ids)})
            finally:
                stop.set()   # 浏览器断开 / 点停止时进入这里，不再发起新删除
                print(f"[删除] 项目 {ark.project} 结束：成功 {ok_n}，失败 {fail_n}")
            yield sse({"type": "done", "success": ok_n, "failed": fail_n, "total": len(ids)})

        return stream(gen())

    url = f"http://{WEB_HOST}:{WEB_PORT}"
    print(f"=== ModelArk 素材清理 已启动：{url}  （关闭此窗口即停止）===")
    threading.Timer(1.0, lambda: __import__("webbrowser").open(url)).start()
    app.run(host=WEB_HOST, port=WEB_PORT, threaded=True, debug=False)


# ───────────────────────── 命令行模式 ─────────────────────────
def run_cli():
    print("=== BytePlus ModelArk 素材清理（国际站 ap-southeast-1）===")
    ak = input("Access Key: ").strip()
    sk = getpass.getpass("Secret Key（输入时不显示）: ").strip()
    project = input("项目名称 ProjectName: ").strip()
    if not ak or not sk or not project:
        print(">>> AK、SK、项目名称都不能为空。")
        return
    ark = Ark(ak, sk, project)

    all_groups = []
    try:
        for gt in GROUP_TYPES:
            for items in ark.iter_group_pages(gt):
                all_groups.extend(items)
                print(f"    [{gt}] 已查询 {sum(1 for g in all_groups if g['type'] == gt)} 个...", end="\r")
            print(f"\n>>> [{gt}] 找到 {sum(1 for g in all_groups if g['type'] == gt)} 个资产组")
    except RuntimeError as e:
        print(f"\n>>> {e}\n>>> 查询出错，不执行任何删除。")
        return
    if not all_groups:
        print(f">>> 项目 {project} 下没有资产组。")
        return

    list_file = f"ark_groups_{project}.tsv"
    with open(list_file, "w", encoding="utf-8") as f:
        f.write("GroupType\tId\tName\n")
        f.writelines(f"{g['type']}\t{g['id']}\t{g['name']}\n" for g in all_groups)
    print(f">>> 共 {len(all_groups)} 个，完整列表已保存到 {list_file}")

    if input(f"\n>>> 将删除项目 [{project}] 的 {len(all_groups)} 个资产组及组内全部素材，不可恢复。输入 yes 继续: ").strip().lower() != "yes":
        print(">>> 已取消。")
        return

    total, done, failed = len(all_groups), 0, []
    by_id = {g["id"]: g for g in all_groups}
    start, stop = time.monotonic(), threading.Event()
    try:
        for gid, ok, msg in delete_many(ark, list(by_id), DEFAULT_WORKERS, stop):
            done += 1
            if not ok:
                failed.append((by_id[gid], msg))
                print(f"  [失败] {gid}: {msg}")
            if done % 50 == 0 or done == total:
                rate = done / max(time.monotonic() - start, 1e-6)
                print(f"[{done}/{total}] 失败 {len(failed)}，{rate:.1f} 个/秒，预计剩余 {(total - done) / rate / 60:.1f} 分钟")
    except KeyboardInterrupt:
        print("\n>>> 已中断，等待进行中的请求结束...")
        stop.set()

    print(f"\n>>> 结束：处理 {done}/{total}，失败 {len(failed)}")
    if failed:
        fail_file = f"ark_failed_{project}.tsv"
        with open(fail_file, "w", encoding="utf-8") as f:
            f.writelines(f"{g['type']}\t{g['id']}\t{g['name']}\t{msg}\n" for g, msg in failed)
        print(f">>> 失败明细见 {fail_file}")
    if failed or done < total:
        print(">>> 重新运行即可继续删除剩余的资产组。")


if __name__ == "__main__":
    if "--cli" in sys.argv:
        run_cli()
    else:
        run_web()
