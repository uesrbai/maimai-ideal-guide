# 数据包接收服务（维护者部署）

[项目首页](../README.md) · [交接文档](HANDOFF.md)

用户在 maiig 里点“贡献数据 / 直接发给维护者”，或运行 `maiig contribute 输出目录 --upload`、`maiig pack 输出目录 --upload`，
包就直接传到你自己的服务器上，不需要 GitHub 账号。上传前客户端一定会问用户（包里有视频画面）。

## 1. 在服务器上运行

服务器上装好 Python 3.10+ 和 maiig（`pip install https://github.com/uesrbai/maimai-ideal-guide/archive/refs/heads/main.zip`），
自动审查要用仓库里的 `tools/contrib_review.py`，所以最好直接 `git clone` 仓库，在仓库里运行：

```bash
python -m maimai_rectify.cli contrib-server --dir /srv/maiig_inbox --port 8780 --key 上传口令 --admin-token 管理口令
```

- 默认只听 `127.0.0.1`，由前面的 nginx / Caddy / frp 提供 HTTPS 和域名；直接对外加 `--host 0.0.0.0`（不推荐，没有 HTTPS）。
- `--key`：上传口令。会写进客户端发给所有用户，所以**不是秘密**，只用来挡掉随手的扫描和垃圾请求。
- `--admin-token`：管理口令，**要保密**。浏览器打开 `https://你的域名/admin?token=管理口令` 看收到的包、下载。
- 同一个服务也接收**匿名使用统计**（`POST /api/t`，客户端用户同意后才发；不要口令，每个 IP 每天最多 500 条，IP 不存），
  存在收件箱目录的 `telemetry.db`（SQLite）。看统计：`https://你的域名/admin/stats?token=管理口令`（活跃安装数、版本、系统、功能使用、出片成功率和失败在哪一步、实时模式）。
  地址填进 `CONTRIB_URL` 以后，客户端第一次启动时才会问用户要不要分享。
- 限制：单个包 60 MB；每个 IP 每天 20 次；收件箱总共 20 GB（在 `contrib_server.py` 开头改）。

收件箱目录：

| 目录 | 放什么 |
|---|---|
| `incoming/` | 刚收到、正在自动审查的贡献包 |
| `accepted/` | 自动审查通过 |
| `needs-review/` | 要人工看（有疑似人脸、几何检查边缘、或服务器上没装人脸检测器） |
| `rejected/` | 不合格（格式错、标注不一致等） |
| `analysis/` | 分析包（定位不准时用户发来的诊断信息，不进训练集） |
| `meta/` | 每个包的记录（时间、大小、版本、审查结论） |

人脸检测：OpenCV 5 没有自带的 Haar 检测器，审查会把所有包转人工。服务器上装 `opencv-python-headless<5`，或把 YuNet 模型
（`face_detection_yunet_2023mar.onnx`）放到 `tools/` 旁边，就能自动判断。

## 2. 前面套 HTTPS

Caddy（自动申请证书，最省事）：

```
maiig.example.com {
    reverse_proxy 127.0.0.1:8780
    request_body {
        max_size 64MB
    }
}
```

nginx：

```nginx
server {
    server_name maiig.example.com;
    client_max_body_size 64m;
    location / { proxy_pass http://127.0.0.1:8780; proxy_set_header X-Forwarded-For $remote_addr; }
    # listen 443 ssl; 证书配置略
}
```

用 frp：把本地 8780 端口映射出去（`type = "http"` + `customDomains`），同样建议在 frps 那边开 HTTPS。

开机自启（systemd，`/etc/systemd/system/maiig-inbox.service`）：

```ini
[Unit]
Description=maiig contribution inbox
After=network.target

[Service]
WorkingDirectory=/opt/maimai-ideal-guide
ExecStart=/usr/bin/python3 -m maimai_rectify.cli contrib-server --dir /srv/maiig_inbox --port 8780 --key 上传口令 --admin-token 管理口令
Restart=always
User=maiig

[Install]
WantedBy=multi-user.target
```

## 3. 让所有用户用上

在 `maimai_rectify/__init__.py` 里填：

```python
CONTRIB_URL = 'https://maiig.example.com'
CONTRIB_KEY = '上传口令'
```

提交、发新版后，用户更新就会在“贡献数据 / 打包分析包”旁边看到“直接发给维护者”。没填时还是走 GitHub Issue。
单个用户也可以自己设：`maiig config contrib-url https://…`、`maiig config contrib-key …`。

## 4. 把收到的包并进训练数据

`accepted/`（以及你看过、确认没问题的 `needs-review/`）里的包，用审查脚本收进训练样本目录：

```bash
python tools/contrib_review.py /srv/maiig_inbox/accepted/某个包.zip --out data_contrib/ --report r.json
```

然后照常 `maiig model train`（见 README）。
