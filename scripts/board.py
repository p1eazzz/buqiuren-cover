"""Turn a reviewed, local episode card into an offline, read-only HTML preview."""
import argparse
import json
from pathlib import Path
import sys
from urllib.parse import urlsplit, quote


def check(ok, message):
    if not ok:
        raise ValueError(message)


def build(src):
    src = src.resolve(strict=True)
    data = json.loads(src.read_text(encoding='utf-8-sig'))
    fields = ('title', 'status', 'heading', 'body', 'cost', 'question')
    check(isinstance(data,dict) and set(data) <= set(fields) | {'stage','choices','media','canvas'}, '请核对进度卡字段')
    check(type(data.get('stage')) is int and 1 <= data['stage'] <= 8, 'stage 填 1 到 8')
    for key in fields:
        check(isinstance(data.get(key), str) and data[key].strip(), '缺字段 '+key)
    choices = data.get('choices')
    check(isinstance(choices,list) and len(choices)<=5 and all(isinstance(x,str) and x.strip() for x in choices), 'choices 填建议回复列表')
    if 'canvas' in data:
        url = urlsplit(data['canvas'])
        check(url.scheme=='https' and url.hostname and not url.username and not url.password and not url.query
              and not url.fragment and '\\' not in data['canvas'] and url.path.strip('/'),
              '只接受已核实且不含凭据的 HTTPS 画布路径。需带参数的入口请在对话中单独提供')
    types = {'img':{'.png','.jpg','.jpeg','.webp'}, 'audio':{'.mp3','.wav','.m4a','.ogg'}, 'video':{'.mp4','.webm'}}
    for m in data.get('media',[]):
        check(set(m)=={'title','src','kind'} and all(isinstance(s,str) and s for s in m.values()), '请核对媒体字段')
        name = m['src']
        check(':' not in name and not name.startswith(('/', '\\')) and '..' not in Path(name).parts, '媒体使用本集相对路径')
        f = (src.parent/name).resolve(strict=True)
        check(f.is_relative_to(src.parent) and f.is_file() and f.suffix.lower() in types.get(m['kind'],{}), '只预览本集图、音频或视频')
        m['src'] = quote(f.relative_to(src.parent).as_posix())
    template = (Path(__file__).resolve().parents[1]/'assets'/'roadmap.html').read_text(encoding='utf-8')
    marker = '<script id="project" type="application/json">{}</script>'
    check(template.count(marker)==1,'缺少路线模板')
    text = json.dumps(data,ensure_ascii=False,allow_nan=False).replace('<',r'\u003c').replace('>',r'\u003e').replace('&',r'\u0026')
    page = template.replace(marker,marker.replace('{}',text))
    dest = src.with_suffix('.html')
    with dest.open('x',encoding='utf-8') as file:
        file.write(page)
    print(dest)


if __name__=='__main__':
    ap=argparse.ArgumentParser(description='从本集 JSON 卡生成同名离线进度页，已有页面请换版本号。')
    ap.add_argument('card',type=Path)
    try:
        build(ap.parse_args().card)
    except (OSError,ValueError,TypeError,AttributeError) as exc:
        sys.exit('生成进度页失败，请核对文件或改用聊天进度卡。'+str(exc))
