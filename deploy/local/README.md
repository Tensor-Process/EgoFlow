# 从 GitHub Release 部署到本机

在仓库根目录运行 `make deploy-check`，核对本机 Compose 项目、端口、数据卷和待部署版本。首次接入只需配置一次。以后可选一种方式更新。

| 使用方式 | 操作 |
| --- | --- |
| 手动升级 | 在 GitHub 发布正式版，等 Actions 的 `publish` 成功后，运行 `make deploy`。需要 sudo 的机器用 `make deploy DOCKER_SUDO=1`，只有 Docker 命令使用 sudo。 |
| 自动升级 | 先执行一次 `make deploy-enable`。用户级 systemd 约 15 秒后首次检查，之后每次任务结束约两分钟再检查。发布正式版即可触发更新，离线时错过的版本会在下次检查时补上。 |
| 暂停自动升级 | 运行 `make deploy-disable`。已开始的部署会继续，工作台保持运行。 |

## 首次接入

1. 在可信的 Linux x86_64 主机上安装 Git、make、Python 3.10+、Docker 和 Compose v2.30+。使用 Git 克隆，确认 `git remote get-url origin` 指向要跟随的 GitHub 仓库，`git ls-remote origin HEAD` 能免交互读取。无需在本机保存 GitHub 写令牌或开放入站端口。
2. 按[工作台安装说明](../../README.zh-CN.md#41-docker-compose)准备 `.env`、模型目录、数据目录和显卡配置。已有配置可以沿用。建议将 `EGOFLOW_DATA_DIR` 指向专用数据目录，默认的 `..` 会让镜像读取同级目录。首次构建需要下载两个模型的推理依赖，请预留镜像、构建缓存和数据卷备份空间。
3. 确保 GitHub 默认分支 `main` 和发布提交都包含[工作流](../../.github/workflows/release.yml)、Dockerfile、.dockerignore、compose 文件、`deploy/docker/`、`deploy/local/` 和对应的 Makefile、依赖锁及应用代码。启用 Actions，允许 `publish` 任务用内置令牌创建 `deploy/v*` 标签。限制 `main`、`v*` 和 `deploy/v*` 的修改权限，仅允许可信发布者和发布工作流操作。能同时写入这些引用的账号可以决定本机运行的代码。
4. 自动模式还需要 systemd 用户会话能免交互执行 `docker info` 和读取 Git 仓库。用户管理器退出后计时器就会暂停。不要把整个部署脚本以 root 身份运行。定时器使用此工作目录中的脚本和配置，建议使用独立的可信克隆并保持路径不变。迁移到新克隆时，要先核对 Compose 项目名、卷名、端口和所有相对挂载路径。

## 发布一个版本

在 GitHub 的 Releases 页面选择 **Draft a new release**，从 `main` 的已审核提交创建新标签（如 `v1.2.3`），取消预发布选项，点击 **Publish release**。仅推送标签、保存草稿或发布预览版都不会部署。正式标签使用递增的三段式版本号。[GitHub Release 事件说明](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#release)

- GitHub 执行锁文件、代码质量、依赖边界、契约、安装包和 Web 构建检查。开发分支会运行前后端测试。精简的 main 快照沿用自己的 `make check`，没有前端测试目录时只构建前端。
- 检查成功后，只有正式版会为通过验证的 main 提交创建轻量标签 `deploy/v1.2.3`。这个标签是给本机的部署信号。删除 GitHub Release 本身不会移除信号。不要复用或移动已发布的标签。
- 本机选择**数值最大的已通过版本**，核对两个标签对应的提交以及 main 历史，在临时目录构建该提交的镜像。模型和数据目录、端口、GPU、镜像源、健康检查均沿用本机 Compose 配置。新版需要调整挂载或启动参数时，先同步这些本机配置。
- 构建和隔离的数据库初始化检查通过后，脚本才停止旧服务并备份已有的 `state` 卷，然后用 [Compose 健康检查](https://docs.docker.com/reference/cli/docker/compose/up/) 等待最多 180 秒。重启会中断正在运行的任务，请在空闲时发布。原生 `start.sh` 工作台及其本机数据库不参与此流程。
- GitHub 上的绿色状态只表示版本可部署。本机健康检查通过才算升级成功。同一版本不会重复升级，也不会自动降级。发布后请使用 `docker compose logs` 查看服务，避免从开发目录直接执行 `docker compose up --build` 覆盖已部署的版本。

## 失败处理

```bash
make deploy-check
journalctl --user -u "$(systemd-escape --path --template=egoflow-release@.service "$PWD")" -n 100 --no-pager
docker compose ps -a
docker volume ls
```

构建失败时旧容器继续运行。备份失败时脚本尝试重新启动旧容器。新版本健康检查失败时，脚本停止新容器，把失败的卷内容移入卷内的 `.failed-*` 目录，再从备份恢复数据，并尝试用原镜像启动原先运行的服务。断电、磁盘写满或 Docker 故障可能使恢复中断，请先核对日志和数据卷。独立备份卷形如 `<卷名>_backup_<时间戳>`，需自行按保留策略清理。请勿运行 `docker compose down -v`。

部署记录位于 `${XDG_STATE_HOME:-~/.local/state}/egoflow/<项目名>/`。存在 `pending` 表示部署中或上次未完成，定时任务会暂停升级。排查并确认数据无误后，运行 `make deploy` 手动重试。成功后 `current` 记录版本和提交号。若要回退业务代码，请从 main 发布包含回退改动的新版本，并先检查数据库兼容性。
