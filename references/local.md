# 本地工具用法

给能访问文件的智能体使用。首轮只展示。获得开工许可后智能体要主动完成剪辑实测，缺项申请安装。脚本用 Python 3.9+ 标准库。init、status、plan、subs 无需媒体工具。其他命令还需 ffmpeg 和 ffprobe，可以放在 PATH，或由当前进程设置 FFMPEG、FFPROBE 指向可信的程序。join 需要 libx264 和 AAC 编码能力。只处理项目内可信的本地素材。

以下命令中以实际 Python、技能和用户工作区的路径替换示例。项目必须在技能目录之外。若当前环境不能运行，按项目记录模板手工交付。

## 建档与继续

```sh
python "<技能目录>/scripts/studio.py" init "<项目目录>" --episode 01
python "<技能目录>/scripts/studio.py" status "<项目目录>"
python "<技能目录>/scripts/studio.py" probe "<原片>"
python "<技能目录>/scripts/studio.py" voice "<项目目录>" "<录音.wav>" --role 主唱 --language 中文 --purpose 演唱 --scope 仅限本地试听 --note "第一版已选，保留气音"
```

init 创建 character.md、voices 和 episodes/01 下的 brief.md、plan.json、lyrics.tsv。同角色第二集用 --episode 02，不覆盖同名文件。智能体负责填写角色卡、每集已选项与下一步。status 只读记录，不能替代媒体验收。voice 按原文件 SHA-256 去重，保留原件、前 15 秒内的 WAV 试听及 index.jsonl 历史。把采用的校验值、来源与复用方式另记入角色卡。示例中的授权文字须按实际情况填写。

## 帧数、费用和准备

一集的素材放在该集目录内，文件名用相对路径。下面是**演示数据**，A 已验收，B 待生成。先把计划填进 plan.json，不要覆盖已有项目。没有整轨时可将 dry 或 mix 留空。

```json
{
  "fps": 24, "width": 540, "height": 960,
  "dry": "vocal.wav", "mix": "master.wav",
  "shots": [
    {"id":"A", "frames":48, "mode":"reuse", "file":"a.mp4", "in":6, "approved":true},
    {"id":"B", "frames":108, "mode":"generate", "min":3, "step":1, "max":10, "count":1,
     "sing":true, "quote":{"seconds":5, "price":"40", "unit":"积分"}}
  ]
}
```

```sh
python "<技能目录>/scripts/studio.py" plan "<本集>/plan.json"
python "<技能目录>/scripts/studio.py" prep "<本集>/plan.json"
python "<技能目录>/scripts/studio.py" subs "<本集>/lyrics.tsv"
python "<技能目录>/scripts/studio.py" join "<本集>/plan.json"
```

- **plan** 按数组先后从第 0 帧排片，timeline 为左闭右开区间。in 是素材跳过帧数，frames 是保留帧数。示例 A 用原片第 6 至 53 帧，B 占成片第 48 至 155 帧。成片 6.5 秒，B 用 4.5 秒，若按 3 秒起每档增加 1 秒，应询价 5 秒。min、step、max 单位为秒。非等距档位由智能体按真实档位选定，将所选档位填为 min 和 max，step 设 1。
- quote.price 填**对应时长单次提交的整笔报价**，count 为计划提交次数。缺价或报价时长不符，列入 unpriced。known_subtotals 仅是各单位的已知小计。脚本不会查询平台，也不知道参数和价格有没有变。变更模型、分辨率等应清空报价重查。另计试音、图片、超分等费用。只有 reuse 代表后续无需新生成，实际历史支出保留在 brief.md。报价不代表批准。
- **prep** 对标为 approved 的镜头提取第一帧和最后保留帧，另写 manifest.json。示例把 A-last.png 接给 B。对标为 sing 的镜头按成片时间切整轨 dry，示例 B-dry.wav 取 2 至 6.5 秒。只提取净用量。生成长度多出来的部分按 in 和尾余量补静音或已有的自然延续，核对平台实际输入时长。dry 和 mix 用从片头零点开始、与整集等长的 PCM WAV。勿用混音代替干声。
- **subs** 读取 UTF-8 制表符表格，首行列名 start、end、original、translation。时间用成片绝对秒数，允许小数。每行一句，不重叠，最后列可空。输出可编辑 SRT，保留原文顺序。翻译、字体、美术排版和上屏审查另做。
- **join** 先把已通过审片的 B 填上 file、approved，改成 reuse 并留好报价记录。脚本要求每段同一整数帧率、方形像素、转正的恒帧率视频。变速、旋转、变帧率、调色先在副本上处理。用 master 混音替代所有镜头声轨，等比缩放留边、硬切合成无字 MP4，核验帧数、宽高、音轨时长和解码。供审片，不自动完成调色、口型、超分或字幕烧录。
- 每次 prep、subs、join 输出到新的子目录。只使用命令成功返回的文件。出现错误先检查源文件、时间基准和实际工具，避免盲目重跑。
