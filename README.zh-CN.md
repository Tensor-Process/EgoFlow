<div align="center">
  <h1><img src="apps/web/src/assets/egoflow-logo-blue.svg" width="320" alt="EgoFlow"></h1>
  <p><strong>面向具身智能的开源数据工作台。</strong></p>
  <p>从原始视频到版本化训练数据集，在一处完成数据管理、标注、清洗与审核。</p>
  <p>
    <a href="#41-docker-compose"><img src="assets/readme/icons/docker.svg" height="26" alt="Docker Compose 启动"></a>
    <a href="#42-本机安装与启动"><img src="assets/readme/icons/ubuntu.svg" height="26" alt="Ubuntu 22.04"></a>
    <a href=".python-version"><img src="assets/readme/icons/python.svg" height="26" alt="Python 3.12"></a>
    <a href="#4-快速开始"><img src="assets/readme/icons/local.svg" height="26" alt="本地优先"></a>
    <a href="#4-快速开始"><img src="assets/readme/icons/interface.svg" height="26" alt="Web 界面和 Python 命令行"></a>
    <a href="LICENSE"><img src="assets/readme/icons/license.svg" height="26" alt="Apache 2.0"></a>
  </p>
  <p>
    <a href="README.md">English</a> · 简体中文 ·
    <a href="#1-产品演示">产品演示</a> · <a href="#3-核心功能">核心功能</a> ·
    <a href="#4-快速开始">快速开始</a> · <a href="#5-格式支持">格式支持</a> ·
    <a href="#6-模型支持">模型支持</a> · <a href="#7-文档导航">文档导航</a>
  </p>
</div>

EgoFlow 帮助机器人研究者和数据集开发者把采集的视频整理成可追溯的训练数据集。你可以检查视频质量、查看三维手部轨迹、修订任务指令和动作边界，再选定版本导出。数据处理在本地完成，原始视频和 HDF5 文件始终只读。

## 1. 产品演示

![EgoFlow 导入遥控器拆电池视频，跟踪双手，复核动作标注并导出 8 条动作记录。](assets/readme/demo-preview.webp)

<p align="center">
  <a href="assets/readme/demo.mp4?raw=true"><strong>下载英文配音版 MP4</strong></a> ·
  <a href="assets/readme/demo.zh-CN.srt">中文字幕</a> ·
  <a href="assets/readme/demo.en.srt">英文字幕</a>
</p>

如何把 12 秒的遥控器拆电池实拍视频整理成 **8 条动作记录**？导入并清洗 EgoDex 样本后，用 EgoHand 跟踪双手，用 EgoCaptioner 生成动作标注，再到模型管理页查看显存占用。回到时间轴复核第四段时，可以看到电池盖已经取下，右手正在拨松电池。修正描述和动作边界后，将快照发布为 v1.0，再按 EgoFlow Native 格式导出。

*工作台使用简体中文界面，画面内已配中英双语字幕。视频剪短了模型加载和推理的等待时间。*

## 2. 为什么使用 EgoFlow？

<table>
  <tr>
    <td width="50%" valign="top">
      <strong>🌳 Git 式数据集版本管理</strong><br><br>
      在新分支上试用清洗规则，合并前对比快照，查看样本增删和标注变化。每个发布版本都固定到一个快照，方便追溯训练所用的数据。
    </td>
    <td width="50%" valign="top">
      <strong>🧠 统一管理本地模型</strong><br><br>
      在同一个看板上查看各模型的显存占用和关联任务。工作台检查可用显存后按需加载模型。最后一个关联任务完成或暂停后，模型自动卸载，释放显存。
    </td>
  </tr>
  <tr>
    <td valign="top">
      <strong>🎬 一体化数据处理流程</strong><br><br>
      清洗视频后，在时间轴上复核 AI 标注、调整动作边界。同一份标注既能按完整任务导出，也能按单个动作导出。
    </td>
    <td valign="top">
      <strong>🔒 数据处理与推理都在本地</strong><br><br>
      在自己的设备上清洗视频、运行模型，无需上传录制内容。原始文件始终只读，标注结果和训练包单独存放。
    </td>
  </tr>
</table>

## 3. 核心功能

点击截图可查看原图。

<table>
  <tr>
    <td width="43%"><a href="assets/readme/datasets.jpg"><img src="assets/readme/datasets.jpg" alt="样本浏览列表，展示视频缩略图、动作数与标注覆盖情况"></a></td>
    <td><strong>01 · 数据集管理</strong><br><br>导入原始视频目录或配对的 EgoDex 文件。通过缩略图浏览完整任务，查看相机参数，找到缺少手部轨迹或仍有待补标区间的样本。</td>
  </tr>
  <tr>
    <td><a href="assets/readme/cleaning.jpg"><img src="assets/readme/cleaning.jpg" alt="清洗任务详情，展示通过与不合格样本数量"></a></td>
    <td><strong>02 · 自动数据清洗</strong><br><br>检查视频解码、时间戳、黑屏和清晰度，识别文件内容完全相同的重复样本。查看样本被排除的原因，任务中断后可从已保存的进度继续。</td>
  </tr>
  <tr>
    <td><a href="assets/readme/hands.png"><img src="assets/readme/hands.png" alt="EgoHand 左右手骨骼叠加在操作遥控器的视频上"></a></td>
    <td><strong>03 · 三维手部重建</strong><br><br>绑定相机标定，使用 EgoHand 批量重建双手姿态。在视频中显示或隐藏骨骼，逐帧检查左右手的关节轨迹。</td>
  </tr>
  <tr>
    <td><a href="assets/readme/semantic.jpg"><img src="assets/readme/semantic.jpg" alt="语义标注任务详情，展示已处理样本与生成的动作数量"></a></td>
    <td><strong>04 · 智能语义标注</strong><br><br>用 EgoCaptioner 生成完整任务的指令，或为每个动作生成描述和起止时间。两层可以同时生成，支持中文和英文，结果可在时间轴中复核。</td>
  </tr>
  <tr>
    <td><a href="assets/readme/segments.jpg"><img src="assets/readme/segments.jpg" alt="双层时间轴和独立动作样本拆分预览"></a></td>
    <td><strong>05 · 交互式时间轴</strong><br><br>循环播放动作边界附近的视频，修订描述、补齐空白区间或调整起止时间。需要单独管理动作时，可预览并将选定区间拆分为独立样本。</td>
  </tr>
  <tr>
    <td><a href="assets/readme/versions.jpg"><img src="assets/readme/versions.jpg" alt="数据集版本历史，展示分支、快照及来源关系"></a></td>
    <td><strong>06 · 数据集版本管理</strong><br><br>从快照创建分支，对比样本和标注差异，处理合并冲突，或恢复历史内容。每个发布版本固定到一个快照，之后的修订不会改变已发布的数据。</td>
  </tr>
  <tr>
    <td><a href="assets/readme/export.jpg"><img src="assets/readme/export.jpg" alt="训练导出界面，展示格式选择、样本预览与训练集划分"></a></td>
    <td><strong>07 · 训练数据集导出</strong><br><br>选择 EgoFlow Native、EgoDex 或 LeRobot v3.0，检查格式兼容性，核对训练集与评估集的实际条数，下载包含样本来源与修订信息的 ZIP 训练包。</td>
  </tr>
</table>

## 4. 快速开始

在 Ubuntu 22.04 上进入仓库根目录，任选一种方式启动。[手动标注示例](#43-用示例数据练习手动标注)无需 GPU。

### 4.1 Docker Compose

**依赖**　Docker · Compose v2.30+

```bash
mkdir -p models
docker compose up --build --wait
```

[打开工作台](http://127.0.0.1:8765) · 停止服务 `docker compose down`

<details>
<summary>从 Docker Hub 拉取基础镜像时遇到 403 或超时</summary>

如果构建在拉取 Node.js 或 Debian 基础镜像时报 `403 Forbidden` 或超时，可以改用 Amazon ECR Public。

在仓库根目录的 `.env` 中添加或更新下面这行。如果还没有 `.env`，可以复制 [`.env.example`](.env.example) 为 `.env`，再取消该行的注释。

```dotenv
EGOFLOW_DOCKER_LIBRARY=public.ecr.aws/docker/library
```

保存后重新运行 `docker compose up --build --wait`。此设置只影响本项目的 Node.js 和 Debian 基础镜像。

</details>

**默认挂载**　[目录与端口配置模板](.env.example)

```yaml
volumes:
  - ..:/workspace/data:ro      # 项目上级目录，含同级项目
  - ./models:/models:ro        # 模型权重
  - /proc:/host/proc:ro        # 宿主机进程信息
  - state:/workspace/.egoflow  # 数据卷
```

**GPU 自动标注（可选）**

按需下载下表中的模型权重，然后选择一种方式启动。

- 已安装 [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html) 时，在 `.env` 中设置 `COMPOSE_FILE=compose.yaml:compose.nvidia.yaml`，执行上方启动命令。
- 在未安装 Toolkit 的 Ubuntu x86_64 单卡主机上，创建模型目录后运行 [`./compose-direct.sh`](compose-direct.sh)。若 Docker 需要 sudo，运行 `./compose-direct.sh --sudo`。

直连脚本每次启动都会检测宿主机驱动版本，核对驱动库并执行 `docker compose up --build --wait`。无需在 `.env` 中填写 `COMPOSE_FILE` 或 `EGOFLOW_DRIVER_VERSION`。脚本保留其他配置，不修改 `.env`。

| 模型 | CUDA | 权重下载 |
| --- | --- | --- |
| EgoHand · 手部标注 | 13.2 | `python3 deploy/egohand/download_models.py` |
| EgoCaptioner · 语义标注 | 12.8 | `python3 deploy/egocaptioner/download_models.py` |

### 4.2 本机安装与启动

**依赖**　uv ≥ 0.11.13 · make · Bash · flock · Node.js / npm

```bash
make sync EXTRAS='video trajectory web'
make db-upgrade
./start.sh
```

[打开工作台](http://127.0.0.1:8765) · 停止服务 `./stop.sh` · [配置 GPU 自动标注](#61-使用-nvidia-gpu-启用-ai-标注)

升级前请先停服并备份 `.egoflow/`。

### 4.3 用示例数据练习手动标注

> 💡 [9 秒托盘搬运示例](examples/demo/transfer/)已包含合成手部轨迹。以下步骤由你手动标注动作，无需下载模型权重。

1. **导入**　创建 EgoDex 数据集，选择 [`examples/demo/transfer/`](examples/demo/transfer/)（Docker 默认路径为 `/workspace/data/EgoFlow/examples/demo/transfer`）。
2. **清洗**　在「数据清洗」中新建任务，选择导入快照和主分支。
3. **手动标注**　在「浏览样本」的时间轴上依次标注「抬起盒子」（0–3 秒）、「移到托盘 B 上方」（3–6 秒）和「放下盒子」（6–9 秒），然后保存。
4. **导出**　在「版本历史」中发布最新快照，选择「训练导出 → EgoFlow Native → 单个动作」。确认预览有 3 条记录后，点击「生成训练包」。

## 5. 格式支持

| 格式 | 导入 | 导出 | 要求与产物 |
| --- | :---: | :---: | --- |
| **原始视频** | ✅ | ![不支持][unsupported] | MP4、MOV、MKV、AVI、WebM、M4V，仅导入视频流。 |
| **EgoDex** | ✅ | ✅ | 同名 MP4 和 HDF5 配对。导出要求 30 帧/秒、文本、手部数据、相机内参及相机位姿。 |
| **EgoFlow Native** | ![不支持][unsupported] | ✅ | JSONL 记录、逐帧 NPZ 数据及本机视频引用。 |
| **LeRobot v3.0** | ![不支持][unsupported] | ✅ | 用 Parquet 和 MP4 保存观测与语言数据。要求有文本、分辨率一致且帧率为整数，不生成机器人控制信号。 |

[unsupported]: assets/readme/icons/unsupported.svg "不支持"

本机安装需要导出 LeRobot 时，先停止服务，执行 `make sync EXTRAS='video trajectory analytics web'` 后重启。若同时使用本地模型，请在依赖列表中保留 `models`。

## 6. 模型支持

两个 Worker 分别使用独立的 Python 环境，运行在配有 NVIDIA CUDA 的 Ubuntu 22.04 主机上。下表为 **RTX 4090 D** 上分别运行两个模型时的实测峰值。更改配置或输入尺寸会影响显存占用。

| 模型及权重 | 输出 | 测试配置 | 显存峰值 | 部署说明 |
| --- | --- | --- | ---: | --- |
| [EgoHand v1](https://huggingface.co/nvidia/EgoHand-v1) | 三维手部关节 | 两段 1080p、30 帧/秒视频，FP16，姿态批量 8，检测批量 4 | 7.87 GiB | [资产](deploy/egohand/README.md) · [Worker](workers/egohand/README.md) |
| [EgoCaptioner](https://huggingface.co/Vickyinmyheart824/EgoCaptioner) | 任务指令与分段动作 | CUDA 12.8，BF16，32 帧，最多输出 2,048 个 token | 18.95 GiB | [安装与测量](deploy/egocaptioner/README.md) |

上述配置的显存预算分别为 10 GiB 和 21 GiB，模型管理器还会为每个 Worker 预留 512 MiB。增大批量前请在自己的设备上重新测量。[快速开始示例](examples/demo/transfer/)使用合成轨迹和人工动作标注，关节旋转以单位矩阵占位，不能用来衡量推理性能。

### 6.1 使用 NVIDIA GPU 启用 AI 标注

使用 Docker 时，按[快速启动](#41-docker-compose)准备模型文件即可。以下步骤适用于本机安装。先停止工作台，再按需安装 Worker。

```bash
./stop.sh
make sync EXTRAS='video trajectory analytics web models'
```

- **EgoHand**　[下载并校验模型资产](deploy/egohand/README.md)，[安装独立 Worker](workers/egohand/README.md)，为视频绑定匹配的相机标定。
- **EgoCaptioner**　[下载权重、安装 Worker 并测量显存](deploy/egocaptioner/README.md)，生成本机运行配置。

运行 `./start.sh` 重启工作台，在「数据标注」中创建任务。发布版本前请先复核模型预测。关闭浏览器后任务继续运行。重启服务后，可在任务列表中继续已暂停的任务。

## 7. 文档导航

| 快速入门 | 数据处理 | 开发与扩展 |
| --- | --- | --- |
| [Docker Compose](#41-docker-compose) · [本机安装](#42-本机安装与启动) | [清洗阈值](examples/quality/cleaning.json) | [应用服务](egoflow/application/) |
| [示例文件](examples/demo/transfer/) | [手动标注](#43-用示例数据练习手动标注) | [数据接入](egoflow/connectors/) |
| [模型部署](#6-模型支持) | [导出格式与要求](#5-格式支持) | [处理算子](egoflow/operators/) |
| [本机 API 参考](http://127.0.0.1:8765/docs) | [EgoCaptioner 提示词](workers/egocaptioner/README.md) | [导出适配器](egoflow/infrastructure/exports/) |

本机 API 参考随工作台一起启动。Docker 启动异常时，执行 `docker compose logs` 查看日志。本机安装请查看 `.egoflow/logs/workbench.log` 并执行 `make db-status`。若浏览器无法解码视频，请安装支持 `libx264` 的 FFmpeg。

<details>
<summary>使用 Python 命令行批量清洗目录</summary>

将输入路径替换为 MP4 目录或 EgoDex 配对文件目录，第二条命令使用 `create` 返回的批次 ID。

```bash
.venv/bin/python -m egoflow.entrypoints.cli.cleaning_batches --project-root "$PWD" create \
  --source /absolute/path/to/data --config examples/quality/cleaning.json

.venv/bin/python -m egoflow.entrypoints.cli.cleaning_batches --project-root "$PWD" work \
  --batch-id BATCH_ID
```

使用相同的批次 ID 再次执行 `work` 即可继续处理。检查阈值见[清洗配置示例](examples/quality/cleaning.json)。

</details>

## 8. 参与贡献

提交 Issue 时，请说明输入格式、复现步骤、预期结果和实际表现。涉及私人录制素材时，建议使用合成样本复现。提交 Pull Request 时，请说明受影响的工作流并附上回归测试。新增格式适配器时，请提供小型输入样本和导出字段的读回测试。

```bash
make check
npm --prefix apps/web run check
```

## 9. 学术引用

如果在研究中使用 EgoFlow，请引用实际运行的软件版本，并在实验记录中注明发布版本或提交编号。

```bibtex
@software{egoflow,
  author  = {{EgoFlow contributors}},
  title   = {{EgoFlow}: An Open-Source Data Preparation Workbench for Embodied AI},
  version = {0.1.0a0},
  year    = {2026}
}
```

## 10. 致谢

感谢 [Apple EgoDex](https://github.com/apple-aiml-research/ml-egodex) 和 [Hugging Face LeRobot](https://github.com/huggingface/lerobot) 提供的数据集工具，以及 [NVIDIA IsaacCapture](https://github.com/NVIDIA/IsaacCapture) 和 [EgoCaptioner](https://github.com/cactusqq/EgoCaptioner) 团队在模型与推理方面的工作。

## 11. 许可证

EgoFlow 原创代码采用 [Apache 2.0](LICENSE) 许可证。EgoHand v1 权重采用 OpenMDW 1.1，EgoCaptioner 权重采用 Apache 2.0。其他组件和数据集遵循各自的许可条款。详见 [EgoHand 第三方声明](workers/egohand/src/egoflow_egohand_worker/upstream/THIRD_PARTY_LICENSES.md)和 [EgoCaptioner 来源记录](workers/egocaptioner/src/egoflow_egocaptioner_worker/upstream/manifest.json)。
