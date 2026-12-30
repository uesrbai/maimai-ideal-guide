# 在 StackEnigma 上部署 / 上架

[项目首页](../README.md) · [数据包接收服务](contrib_server.md)

两个模板都用同一个容器镜像 `ghcr.io/uesrbai/maimai-ideal-guide`（推 `v*` 标签或手动运行 GitHub Actions「容器镜像」时构建，见 `.github/workflows/docker.yml`、`Dockerfile`）。

| 模板标识 | 是什么 | 端口 | 环境变量 | 数据盘 |
|---|---|---|---|---|
| `maiig-web` | 网页版：浏览器里上传视频、出片 | 8765 | `MAIIG_TOKEN`（访问口令，部署时生成）、`MAIIG_LANG` | `/data`（成品、上传的视频） |
| `maiig-inbox` | 数据包接收服务（启动参数 `contrib-server --dir /data/inbox --host 0.0.0.0 --port 8780`） | 8780 | `MAIIG_CONTRIB_KEY`（上传口令）、`MAIIG_ADMIN_TOKEN`（管理口令） | `/data/inbox` |

模板内容的格式（平台没写进文档，用公开的 `POST https://se.qwq.us/v1/my-templates/validate` 试出来的）：

```json
{"name": "...", "description": "...", "category": "其他", "logo": "", "tags": ["..."], "readme": "Markdown",
 "source": "https://github.com/...", "website": "...",
 "spec": {"apps": [{"name": "", "image": "ghcr.io/...:版本", "port": 8765, "args": ["..."],
                    "env": [{"key": "MAIIG_TOKEN", "value": "{{secret}}"}],
                    "volumes": [{"name": "data", "mountPath": "/data"}]}]}}
```

`{{secret}}` = 部署时随机生成。草稿已建在个人工作区（作者：许白），两个都是 `draft`。

## 上架还要做的

1. 试部署：在个人工作区建一个项目，把「我的模板」里的 `maiig-web`、`maiig-inbox` 部署进去，**各绑一个域名**。
   maiig-web 处理视频很吃 CPU，建议至少 2 核 2 GB；maiig-inbox 很轻。
2. 模板页点「试部署验证」（要求项目里每个服务都在运行、绑定的域名公网能打开且状态码 < 500），通过后「提交审核」。
3. 审核通过后「上架」。
4. 以后发新版：改 `__version__` → 推 `v` 标签（镜像自动构建）→ 把模板里的镜像标签改成新版本 → 重新试部署验证 → 提交审核。

用 AI 助手（StackEnigma MCP）做这些步骤时，Token 要有「项目与服务」读写和「模板」读写；平台后来新加的操作（试部署验证等）要在「设置 → MCP」里把这把 Token「修改」保存一次才会补上。
