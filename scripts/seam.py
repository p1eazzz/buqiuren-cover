"""Offline seam inspection and short same-shot repairs. See references/seams.md."""
import argparse
from collections import deque
from fractions import Fraction
import json
import os
from pathlib import Path
import subprocess as sp
import sys

import cv2 as cv
import numpy as np

FF = [os.getenv('FFMPEG') or 'ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-n']
FP = [os.getenv('FFPROBE') or 'ffprobe', '-v', 'error']
LOCAL = ['-protocol_whitelist', 'file,pipe']
cv.setNumThreads(4)


def require(test, message):
    if not test:
        raise ValueError(message)


def probe(path):
    data = json.loads(sp.check_output(FP + LOCAL + ['-show_streams', '-of', 'json', str(path)]))
    v, *rest = data['streams']
    require(v['codec_type'] == 'video' and all(s['codec_type'] == 'audio' for s in rest),
            '请用只有画面和混音的无字母版')
    require(v['pix_fmt'] == 'yuv420p' and v.get('color_transfer', 'bt709') in ('bt709','unknown')
            and v.get('sample_aspect_ratio', '1:1') in ('1:1','N/A')
            and not any(d.get('rotation') for d in v.get('side_data_list', []))
            and all(abs(float(s.get('start_time', 0))) < .001 for s in data['streams']),
            '请先转正并对齐到零起点，使用方形像素、SDR、8 位 yuv420p')
    fps = Fraction(v['r_frame_rate'])
    pts = sp.check_output(FP + LOCAL + ['-select_streams','v:0','-show_packets',
        '-show_entries','packet=pts','-of','csv=p=0', str(path)]).splitlines()
    ticks = sorted(int(s.split(b',')[0]) for s in pts if s)
    step = 1 / (fps * Fraction(v['time_base']))
    require(ticks and all(abs(t - i*step) <= 1 for i,t in enumerate(ticks)),
            '时间戳不连续或帧率可变，请先查时间线')
    return v, fps, len(ticks), len(rest)


def decode(src, filters=()):
    return sp.Popen(FF + LOCAL + ['-threads','4','-i',str(src),'-an',*filters,
        '-fps_mode','passthrough','-f','rawvideo','pipe:1'], stdout=sp.PIPE)


def scan(src, size, count, keep):
    w,h = size
    samples, changes = {}, [0.]
    with decode(src, ['-vf',f'scale={w}:{h}:flags=area,format=gray']) as p:
        for i in range(count):
            b = np.frombuffer(p.stdout.read(w*h), np.uint8).reshape(h,w)
            if i in keep:
                samples[i] = b
            if i:
                changes.append(float(cv.absdiff(b, prev).mean()))
            prev = b
        require(not p.stdout.read(1) and p.wait() == 0, '解码失败或帧数不符')
    return samples, np.array(changes)


def ease(t):
    x = np.clip(t, 0., 1.)
    return float(x*x*(3-2*x))


def grid(w,h):
    y,x = np.indices((h,w), dtype=np.float32)
    return cv.merge((x,y))


def correction(frames, a, b, radius):
    """Separate a framing jump from the actor's motion. Leave the timeline intact."""
    h,w = frames[a].shape
    xy = grid(w,h)
    alg = cv.DISOpticalFlow_create(cv.DISOPTICAL_FLOW_PRESET_MEDIUM)
    alg.setFinestScale(0)

    def sample(f, delta):
        return cv.remap(f, xy+delta, None, cv.INTER_LINEAR, borderMode=cv.BORDER_REPLICATE)

    def flow(i,j):
        x = alg.calc(frames[i], frames[j], None)
        y = alg.calc(frames[j], frames[i], None)
        return cv.GaussianBlur((x-sample(y,x))*.5, (0,0), 1.5)

    gap = b-a
    shift = flow(a,b)
    require(np.percentile(np.linalg.norm(shift,axis=2),95) < min(w,h)*.08,
            '位移过大，先改剪点或手动对位')
    v = {k:flow(k-1,k) for k in [*range(a-5,a+1),*range(b+1,b+7)]}
    jump = shift - .38*(v[a]+v[b+1]) if gap == 1 else shift
    jump = .65*cv.GaussianBlur(jump,(0,0),3)+.35*cv.GaussianBlur(jump,(0,0),9)
    for k in range(a+1,b+1):
        v[k] = (shift-jump)/gap
    mid = (a+b)/2
    weights = np.exp(-.5*(np.arange(-3,4)/1.45)**2)
    weights /= weights.sum()
    for i in range(a-radius+1,b+radius):
        t = ease((i-a+radius)/(gap+2*radius))
        mix = ease((i-a+2)/(gap+4))
        corr = np.zeros_like(xy)
        if a-3 <= i <= b+3:
            for d in range(1,4):
                corr += (v[i+d]-v[i-d+1])*weights[3+d:].sum()
            corr = cv.GaussianBlur(corr,(0,0),2.)*ease((4+gap/2-abs(i-mid))/3)
        maps = []
        for j,weight in [(min(i,a),1-mix),(max(i,b),mix)]:
            if weight <= 0:
                continue
            off = corr + jump*(t-float(j>=b))
            for k in range(min(i,j)+1,max(i,j)+1):
                off += v[k]*(1 if j<i else -1)
            maps.append((j,weight,-sample(off,-off)))
        yield i,maps


def warp(buf, maps, w,h):
    # Keep chroma subsampling and avoid an RGB round trip.
    planes = []
    for j,weight,f in maps:
        raw = np.frombuffer(buf[j],np.uint8)
        y = raw[:w*h].reshape(h,w)
        u,v = raw[w*h:].reshape(2,h//2,w//2)
        warped = []
        for channel,p in enumerate((y,u,v)):
            if channel != 2:
                H,W = p.shape
                field = cv.resize(f,(W,H),interpolation=cv.INTER_CUBIC)
                field *= np.float32([W/f.shape[1], H/f.shape[0]])
                field += grid(W,H)
            warped.append(cv.remap(p, field, None, cv.INTER_CUBIC, borderMode=cv.BORDER_REFLECT_101))
        planes.append((warped,weight))
    for k,p in enumerate(planes[0][0]):
        if len(planes)==2:
            p = cv.addWeighted(p,planes[0][1],planes[1][0][k],planes[1][1],0.)
        yield p.data


def render(src, dst, meta, fps, count, jobs, crf):
    w,h = meta['width'],meta['height']
    tags = []
    for key,opt in [('color_space','colorspace'),('color_range','color_range'),
                    ('color_primaries','color_primaries'),('color_transfer','color_trc')]:
        if meta.get(key) not in (None,'unknown'):
            tags.extend(['-'+opt,meta[key]])
    cmd = FF + ['-f','rawvideo','-pix_fmt','yuv420p','-s',f'{w}x{h}','-r',str(fps),
        *tags,'-i','pipe:0',*LOCAL,'-i',str(src),'-map','0:v','-map','1:a?','-c:a','copy',
        '-c:v','libx264','-preset','veryfast','-crf',str(crf),'-threads','5',*tags,
        '-movflags','+faststart',str(dst)]
    buf = {}
    last = -1
    indices = deque()
    with decode(src) as reader, sp.Popen(cmd,stdin=sp.PIPE) as writer:
        for i in range(count):
            maps = jobs.get(i)
            need = max([i]+[m[0] for m in maps or []])
            while last < need:
                last += 1
                buf[last] = reader.stdout.read(w*h*3//2)
                require(len(buf[last]) == w*h*3//2,'源帧不完整')
                indices.append(last)
            if maps:
                for plane in warp(buf,maps,w,h):
                    writer.stdin.write(plane)
            else:
                writer.stdin.write(buf[i])
            while indices and indices[0] <= i-5:
                del buf[indices.popleft()]
        writer.stdin.close()
        require(not reader.stdout.read(1) and reader.wait()==0 and writer.wait()==0,'合成失败')


def audio_hash(path):
    return sp.check_output(FF+LOCAL+['-i',str(path),'-map','0:a','-c:a','copy','-f','streamhash','-'])


def main():
    ap = argparse.ArgumentParser(description='只检查或局部平滑同机位接点，编号从 0 起')
    ap.add_argument('source',type=Path)
    ap.add_argument('--pair',nargs='+',required=True,help='前后可靠帧，如 329:330 593:596')
    ap.add_argument('--radius',type=int,help='向两侧缓动的帧数，默认各约 0.6 秒')
    ap.add_argument('--output',type=Path,help='明确提供新 MP4 路径才写出')
    ap.add_argument('--crf',type=int,default=0,help='默认无损中间片，预览可用 13')
    opt = ap.parse_args()
    require(0<=opt.crf<=51,'CRF 超出范围')
    src = opt.source.resolve(strict=True)
    dst = opt.output.resolve() if opt.output else None
    require(not dst or (dst.suffix.lower()=='.mp4' and not dst.exists()),'指定新的 MP4 文件名')
    meta,fps,count,n_audio = probe(src)
    w,h = meta['width'],meta['height']
    factor = min(1,640/max(w,h))
    size = round(w*factor),round(h*factor)
    radius = max(6,round(.6*fps)) if opt.radius is None else opt.radius
    require(6<=radius<=120,'缓动范围须在 6 到 120 帧内')
    keep = set()
    pairs = sorted(tuple(map(int,s.split(':'))) for s in opt.pair)
    end = -1
    for a,b in pairs:
        require(1<=b-a<=5 and a>=6 and b+6<count,'每处仅允许跨过 0–4 帧，前后各留 6 帧')
        if dst:
            require(a-radius>=0 and b+radius<count and a-radius>end,'缓动区间过近或越界，缩小半径')
            end = b+radius
            keep.update(range(a-6,b+7))
    frames,before = scan(src,size,count,keep)
    def report(changes):
        for a,b in pairs:
            near = np.r_[changes[a-5:a+1],changes[b+1:b+7]]
            print(f'{a}:{b} {b/float(fps):.3f}s 接点逐帧亮度差 {changes[a+1:b+1].round(2)} 邻域中位 {np.median(near):.2f}')
    report(before)
    if not dst:
        return
    jobs = dict(item for a,b in pairs for item in correction(frames,a,b,radius))
    render(src,dst,meta,fps,count,jobs,opt.crf)
    m,f,n,k = probe(dst)
    require((w,h,fps,count,n_audio)==(m['width'],m['height'],f,n,k),'输出规格不符')
    require(not k or audio_hash(src)==audio_hash(dst),'音轨校验失败')
    _,after = scan(dst,size,count,set())
    report(after)
    print(f'{dst}  {w}x{h}  {count} 帧  {fps} fps  {k} 音轨。仍需目视复核。')


if __name__=='__main__':
    try:
        main()
    except (ValueError,KeyError,OSError,ArithmeticError,cv.error,sp.CalledProcessError) as exc:
        sys.exit(f'未通过检查，请保留原版，勿采用未验证输出。{exc}')
