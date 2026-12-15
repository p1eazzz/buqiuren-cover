"""Preflight and one-use review receipts. No model, upload, or remote execution."""
import argparse
import hashlib
from html import escape
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess as sp
import sys
import tempfile
from decimal import Decimal
from urllib.parse import urlsplit, quote


def require(ok, message):
    if not ok:
        raise ValueError(message)


def dump(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False, indent=2)


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def put(path, data):
    with path.open('x', encoding='utf-8') as f:
        f.write(data)


def hash_file(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1048576), b''):
            h.update(chunk)
    return h.hexdigest()


def run(exe, *args):
    return sp.check_output([exe, *args], stderr=sp.PIPE, timeout=45)


def doctor():
    bins = []
    for name in ('ffmpeg', 'ffprobe'):
        exe = shutil.which(os.environ.get(name.upper()) or name)
        require(exe, f'缺少 {name}。先找可信的已有安装，找不到就申请安装本地剪辑工具。')
        version = run(exe, '-version').decode(errors='replace').splitlines()[0]
        require(version.lower().startswith(name+' version'), '程序版本未验证')
        bins.append(str(Path(exe).resolve()))
    ff, fp = bins
    with tempfile.TemporaryDirectory() as d:
        clip = str(Path(d)/'cut.mp4')
        run(ff, '-v','error','-nostdin','-n','-f','lavfi','-i','testsrc2=s=144x256:r=24:d=2',
            '-f','lavfi','-i','sine=frequency=440:duration=2','-ss','0.5','-t','1',
            '-c:v','libx264','-pix_fmt','yuv420p','-c:a','aac',clip)
        streams = json.loads(run(fp,'-v','error','-count_frames','-show_entries',
            'stream=codec_type,width,height,nb_read_frames,duration','-of','json',clip))['streams']
        data = {s['codec_type']:s for s in streams}
        v, a = data['video'],data['audio']
        require((v['width'],v['height'],int(v['nb_read_frames']))==(144,256,24)
                and int(a['nb_read_frames'])>0 and all(abs(float(t['duration'])-1)<.05 for t in (v,a)),
                '测试片规格或声音不合格')
    return {'editor':'CLI','frames':24,'seconds':1,'audio':True,'binaries':bins}


def install_editor(apply):
    """Show the exact proposed command by default. Never grant OS permissions."""
    if sys.platform=='win32':
        cmd=['winget','install','--id','Gyan.FFmpeg','--exact','--source','winget','--scope','user']
    elif sys.platform=='darwin':
        cmd=['brew','install','ffmpeg']
    elif sys.platform.startswith('linux') and shutil.which('apt-get'):
        cmd=['apt-get','install','ffmpeg']
    else:
        raise ValueError('请按系统与官方发行源准备 FFmpeg 和 FFprobe')
    require(shutil.which(cmd[0]), '缺少包管理器，先找官方可信便携版')
    print(' '.join(cmd),flush=True)
    if not apply:
        print('仅显示方案。核对发布者、安装范围和用户许可后才可安装。')
        return
    try:
        ok=doctor()
    except (ValueError,KeyError,IndexError,OSError,sp.SubprocessError):
        ok=None
    if ok:
        print('现有工具已通过，无需安装。')
        return
    sp.run(cmd,check=True)
    print(dump(doctor()))


def field(obj, key):
    val = obj.get(key)
    require(isinstance(val,str) and val.strip() and val.strip().lower() not in
            ('unknown','todo','tbd','待定','待接','待补','实际模型和版本','与节点中实际执行的完整文本一致','未知','示例','待核价','none','null','...'), '缺少有效字段 '+key)
    return val.strip()


def local(root, value):
    require(':' not in value and not value.startswith(('/', '\\')) and '..' not in Path(value).parts,
            '只接受审阅目录内的相对路径')
    path = (root/value).resolve(strict=True)
    require(path.is_relative_to(root) and path.is_file() and path.stat().st_size, '附件或工作流无效')
    return path


def graph_ids(data):
    graph = data.get('data',data)
    graph = graph.get('graph',graph)
    if isinstance(graph.get('nodes'),list):
        ids = {str(n['id']) for n in graph['nodes']}
        pairs = []
        for e in graph.get('edges',[]) or graph.get('links',[]):
            if isinstance(e,list):
                pairs.append((str(e[1]),str(e[3])))
            else:
                pairs.append((str(e.get('source',e.get('origin_id'))),str(e.get('target',e.get('target_id')))))
    else:
        nodes = graph.get('prompt', graph)
        ids = {str(k) for k,n in nodes.items() if isinstance(n,dict) and n.get('class_type')}
        pairs = [(str(v[0]),str(k)) for k,n in nodes.items() if str(k) in ids
                 for v in n.get('inputs',{}).values() if isinstance(v,list) and len(v)==2 and isinstance(v[1],int)]
    return ids,{x for x in pairs if x[0] in ids and x[1] in ids and x[0]!=x[1]}


def verify(plan):
    doc = read(plan)
    root = plan.parent
    kind, provider = field(doc,'kind'),field(doc,'provider')
    require(kind in ('video','portrait','voice','upscale'), '不支持的任务')
    require(provider in ('local','runninghub'), '禁用其他云服务，包括即梦')
    require(not re.search(r'即梦|dreamina|jimeng',dump(doc),re.I), '不可转给即梦')
    if provider=='runninghub':
        require(kind!='portrait','人物资产图只允许本地')
        require(doc.get('local_capable') is False and doc.get('cloud_consent') is True, '本机能做、能力未知或未获云端许可')
        field(doc,'local_failure')
        require(doc.get('access') in ('cli','mcp') and doc.get('connected') is True, '先接入并验证 CLI 或 MCP')
        link = urlsplit(field(doc,'canvas'))
        require(link.scheme=='https' and link.hostname in ('www.runninghub.cn','rhtv.runninghub.cn',
                'runninghub.cn','www.runninghub.ai','runninghub.ai','rhtv.runninghub.ai')
                and '/' in link.path.strip('/') and not link.username and not link.password
                and not re.search('token|signature|secret|password',link.query,re.I), '需要已验证的真实画布链接，不能含凭据')
    else:
        require(doc.get('local_capable') is True and doc.get('access') in ('cli','mcp'),
                '必须验证可调用的本地 CLI 或 MCP')
    require(doc.get('connected') is True and doc.get('readback') is True,'工具或工作流未回读')
    workflow = local(root,field(doc,'workflow'))
    require(workflow!=plan and workflow.suffix.lower()=='.json','须提供实际导出或回读的工作流 JSON')
    graph = read(workflow)
    require(not re.search(r'即梦|dreamina|jimeng',dump(graph),re.I),'工作流含禁用服务')
    if provider=='local':
        require(not re.search(r'runninghub|https?://(?!127\.0\.0\.1[:/]|localhost[:/])',dump(graph),re.I),
                '本地工作流含外部地址或云节点，请核查')
    require(not re.search(r'(?i)(api[_-]?key|access[_-]?token|authorization|password|secret)"\s*:', dump(graph)),
            '请脱敏工作流中的凭据')
    ids, edges = graph_ids(graph)
    node = field(doc,'node')
    require(node in ids and any(node in edge for edge in edges),'未找到本次节点和有效连线')
    field(doc,'model')
    field(doc,'prompt')
    field(doc,'spec')
    field(doc,'unit')
    require(type(doc.get('count')) is int and doc['count']>0, '次数无效')
    total = Decimal(str(doc.get('total')))
    require(total.is_finite() and total>=0,'费用不可为未知或负数')
    if provider=='local':
        require(total==0,'本地模式只接受零平台费用')
    files = doc.get('files')
    require(isinstance(files,list) and all(isinstance(i,str) for i in files), 'files 必须列出全部本地输入，无输入用空列表')
    return {'plan':doc,'hashes':{f:hash_file(local(root,f)) for f in files+[doc['workflow']]},
            'edges':[list(pair) for pair in sorted(edges)],'editor':doctor()}


def review_page(snap, code):
    p = snap['plan']
    text = lambda s: escape(str(s),quote=True)
    href = p['canvas'] if p['provider']=='runninghub' else quote(p['workflow'].replace(chr(92),'/'))
    label = '打开真实画布' if p['provider']=='runninghub' else '打开本地工作流文件'
    pairs = '　'.join(text(a)+' → '+text(b) for a,b in snap['edges'] if p['node'] in (a,b))
    rows = [('控制入口',p['provider']+' / '+p['access']),('目标节点',p['node']),('模型',p['model']),
            ('参数',p['spec']),('提示词',p['prompt']),('本地输入','、'.join(p['files']) or '无本地文件'),
            ('本次上限',str(p['count'])+' 次，合计 '+str(p['total'])+' '+p['unit']),
            ('剪辑实测','1 秒 / 24 帧 / 有音轨')]
    if p['provider']=='runninghub':
        rows.append(('本机缺口',p['local_failure']))
    details = ''.join('<dt>'+text(k)+'</dt><dd>'+text(v)+'</dd>' for k,v in rows)
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>待审工作流 {code}</title>
<style>body{{background:#f6f4eb;color:#173e34;font:16px/1.7 system-ui;margin:6vh auto;max-width:760px;padding:0 5%;overflow-wrap:anywhere}}
article{{background:white;padding:20px;border-radius:16px}}small{{color:#a13e21}}dt{{font-weight:700}}dd{{margin:0 0 10px;white-space:pre-wrap}}
a{{color:#105343;font-weight:bold}}code{{font-size:20px}}</style>
<small>已搭建 · 待审阅 · 未运行</small><h1>检查这一项再决定</h1>
<article><a href="{text(href)}" target="_blank" rel="noopener noreferrer">{label} ↗</a>
<p>目标节点连线<br>{pairs}</p><dl>{details}</dl></article>
<p>打开并核对上方工作流。只同意这次运行时，请回到对话单独回复 <code>执行 {code}</code>。有改动请直接说要改什么。</p>
<small>此页只显示本机检查记录，不会提交任务。只在本机查看。</small></html>"""


def main():
    p = argparse.ArgumentParser(description='本地剪辑实测与工作流审阅。不会提交任何任务。')
    sub = p.add_subparsers(dest='op',required=True)
    sub.add_parser('doctor')
    inst = sub.add_parser('install-editor')
    inst.add_argument('--approved',action='store_true',help='仅限已获用户授权，调用所示包管理器安装')
    sub.add_parser('review').add_argument('plan',type=Path)
    confirm = sub.add_parser('verify')
    confirm.add_argument('receipt',type=Path)
    confirm.add_argument('reply',help='展示后用户下一条明确回复的原文')
    args = p.parse_args()
    if args.op=='install-editor':
        install_editor(args.approved)
        return
    if args.op=='doctor':
        print(dump(doctor()))
        return
    if args.op=='review':
        plan = args.plan.resolve(strict=True)
        snap = verify(plan)
        code = secrets.token_hex(3).upper()
        target = plan.with_name('review-'+code+'.json')
        page=target.with_suffix('.html')
        put(page,review_page(snap,code))
        put(target,dump({'code':code,'plan':plan.name,'snapshot':snap,'page':hash_file(page)}))
        print(page)
        print('待用户审阅，未提交。展示工作流、输入、费用和以下编号后停止。')
        print(target)
        print('执行 '+code)
        return
    path = args.receipt.resolve(strict=True)
    saved = read(path)
    require(re.fullmatch('[0-9A-F]{6}',saved['code']) and path.name=='review-'+saved['code']+'.json','审阅编号无效')
    require(hash_file(path.with_suffix('.html'))==saved['page'],'审阅页发生了变化，请重新展示')
    used = path.with_suffix('.used')
    require(not used.exists(),'该编号已经核验，请查原任务，禁止重复提交')
    require(args.reply.strip()=='执行 '+saved['code'],'必须等用户看过并明确回复当前编号')
    require(verify(local(path.parent,saved['plan']))==saved['snapshot'],'工作流、费用、素材或环境变化，须重新审阅')
    put(used,'已核验，非平台任务凭据。先查原任务状态。')
    print('本地核验通过，编号已用。本脚本未提交任务。')


if __name__=='__main__':
    try:
        main()
    except (ValueError,KeyError,IndexError,AttributeError,ArithmeticError,TypeError,OSError,sp.SubprocessError) as exc:
        sys.exit('停止执行，未通过检查。'+str(exc))
