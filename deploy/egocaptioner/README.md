# EgoCaptioner 模型与推理环境

语义标注任务通过 `TaskSchedulerManager` 调度，通过 `ModelManager` 的租约和受管
Worker 执行。模型使用官方已合并的
`Vickyinmyheart824/EgoCaptioner`（Qwen3.5-9B，BF16），**无需另外下载 Qwen 基础模型**。
模型、分词器、处理器、聊天模板和生成配置全部保存在同一个 checkpoint 目录。

来源：

- [官方代码及推理说明](https://github.com/cactusqq/EgoCaptioner)
- [官方模型](https://huggingface.co/Vickyinmyheart824/EgoCaptioner)
- 代码 revision：`0c6bce1f069c8ab0fcdbbcc2cae5264d2cd61aaf`
- 模型 revision：`cc0a58c49a32ac8fc7a5838428579ffc84306618`
- 权重及运行配置、许可证共 13 个文件，18,839,805,346 bytes（约 17.55 GiB）。
- 代码和模型均保留上游 Apache-2.0 许可证。

## 下载与校验

从 EgoFlow 根目录执行，需要 Python 和 curl。下载器按固定 revision 获取文件，支持
`.part` 断点续传；权重和 tokenizer 校验 SHA-256，其他文件校验 Git blob SHA-1。
已存在但不匹配的完整文件会报错并保留，避免覆盖本地资产。

```bash
python deploy/egocaptioner/download_models.py
python deploy/egocaptioner/download_models.py --check
```

如已安装 `aria2c`，可通过 `--downloader aria2` 使用每文件 8 连接的分段续传，仍会
执行完整哈希校验。可接续 curl 的已有 `.part`；生成 `.part.aria2` 控制文件后，
后续须继续使用 `--downloader aria2`，不要改用按文件长度续传的 curl。

默认布局（整个 `models/` 已被 Git 忽略）：

```text
models/egocaptioner/
  checkpoint/       # 四个 safetensors 分片及全部运行配置
  upstream/         # 固定 revision 的官方代码、prompts 和许可证
  .venv/            # 独立 Python 3.12 推理环境
  cache/            # 本地运行缓存
  download.log
  install.log
```

## Worker 安装

独立环境要求 Python 3.12、CUDA 12.8 和 BF16 GPU。Worker 固定采用 BF16 / SDPA，
线性注意力使用已验证的 Torch 路径。依赖锁与源码身份均参与部署验证，主工作台不安装 Torch。
PyAV 使用 18.1.1，修复上游 18.1.0 已撤回版本的内存错误。

首次安装，在仓库根目录执行：

```bash
uv venv models/egocaptioner/.venv --python 3.12 --cache-dir .cache/uv
uv build workers/egocaptioner --out-dir .egoflow/worker-dist --cache-dir .cache/uv
uv pip install --python models/egocaptioner/.venv/bin/python --cache-dir .cache/uv \
  -r workers/egocaptioner/requirements.lock -e '.[models]' \
  .egoflow/worker-dist/egoflow_egocaptioner_worker-0.1.0-py3-none-any.whl
```

Worker wheel 包含中英文 Markdown 任务模板、公共片段、JSON 版本清单、许可证和上游来源，无需 upstream checkout。
提示词的编辑、版本更新和本地预览见[管理提示词](../../workers/egocaptioner/README.md#管理提示词)。
本机已安装该 wheel，并通过受管进程验证；Worker 的独立说明见
[workers/egocaptioner/README.md](../../workers/egocaptioner/README.md)。

源码或 prompts 更新后必须重新构建、安装 wheel，再重新生成资源 profile；仅更新源码
不会改变隔离环境中已安装的 Worker。重新安装可使用：

```bash
uv build workers/egocaptioner --wheel --out-dir .egoflow/worker-dist --cache-dir .cache/uv
uv pip install --python models/egocaptioner/.venv/bin/python --cache-dir .cache/uv \
  --no-deps --reinstall-package egoflow-egocaptioner-worker \
  .egoflow/worker-dist/egoflow_egocaptioner_worker-0.1.0-py3-none-any.whl
```

## 测量并生成运行配置

结束其他 GPU 任务后，使用合成视频测量 32 帧 / 每帧最多 150,528 像素 / 2048 输出 token：

```bash
models/egocaptioner/.venv/bin/python deploy/egocaptioner/profile_worker.py \
  --output models/egocaptioner/runtime.json
```

脚本分别用中英文验证三种任务，并用两种语言的联合标注提示词强制生成到 token 上限，
记录 Torch 与 NVML 进程峰值；
按实测峰值增加余量，再原子写入运行配置。已有配置不会被覆盖；复测时选择新的输出文件，
审阅后替换。本机配置已生成，现有文件无需重复创建。

默认配置路径为 `models/egocaptioner/runtime.json`，可用 `EGOCAPTIONER_RUNTIME_CONFIG`
选择其他文件。相对路径按该 JSON 文件位置解析。模板为
[local-runtime.example.json](local-runtime.example.json)，其中显存预算仅对应已测硬件。
配置包含 Worker 源码哈希、资产清单哈希、模型版本、依赖版本和资源上限；修改推理源码、
prompts、后端或资源上限后须重新验证配置。安装额外线性注意力内核也会使当前后端校验失败。

本机 RTX 4090 D（中英文各三个任务及满帧/满输出压力验证）：NVML 实测峰值
**20,346,568,704 bytes（约 18.95 GiB）**，准入预算
**22,548,578,304 bytes（21.00 GiB）**，ModelManager 另留 512 MiB 安全余量。
模型不能与现有 EgoHand 同时常驻该卡；资源不足时任务暂停，释放占用后显式恢复。
本测量是合成输入的资源验证，不代表真实语义准确率。

## 数据库与启动

新表由 `0015_semantic_caption` 迁移创建，保留历史语义和手部结果。
既有数据库应先做 SQLite 一致性备份，再显式升级；服务不自动迁移数据库：

```bash
make db-upgrade
./start.sh
```

本次本地数据库已备份并升级。备份保存在 `.egoflow/backups/`。

## API 与生产 CLI

首版从明确的、已封存清洗批次 accepted 成员创建固定任务；默认最多选择 20 个成员。
可用 `item_ids` 显式指定成员，提交后成员及配置固定。

| API | 用途 |
| --- | --- |
| `GET /api/semantic-caption-tasks/input-options` | 可用批次、模型版本、中英文选项和默认语言，不推理 |
| `GET /api/semantic-caption-tasks/capacity` | 当前任务占用和模型版本 |
| `POST /api/semantic-caption-tasks` | 固定输入并启动任务 |
| `GET /api/semantic-caption-tasks` | 分页任务列表 |
| `GET /api/semantic-caption-tasks/:id` | 状态、窗口进度和错误码 |
| `POST /api/semantic-caption-tasks/:id/pause` | 当前窗口完成后暂停 |
| `POST /api/semantic-caption-tasks/:id/resume` | 保留成功窗口、重新检查配置并恢复 |
| `POST /api/semantic-caption-tasks/:id/terminate` | 当前窗口完成后终止；暂停任务可直接终止 |
| `GET /api/semantic-caption-tasks/:id/results?offset=0&limit=100` | 分页候选、源引用和 generation_id |

创建 JSON（batch_id 与 model_revision 使用上述接口返回的值）：

```json
{
  "batch_id": "<completed-batch-uuid>",
  "model_revision": "<capacity.model_revision>",
  "idempotency_key": "caption-run-001",
  "task": "full",
  "language": "zh-CN",
  "sampling": {"target_fps": 4.0, "max_frames": 32},
  "generation": {"max_new_tokens": 2048, "temperature": 0.0, "seed": 42},
  "overlap_us": 2000000
}
```

将请求保存为本地 JSON 后，通过拥有 ModelManager 的 server 提交：

```bash
.venv/bin/python -m egoflow.entrypoints.cli.semantic_caption capacity
.venv/bin/python -m egoflow.entrypoints.cli.semantic_caption input-options
.venv/bin/python -m egoflow.entrypoints.cli.semantic_caption create --request /absolute/task.json --language zh-CN
.venv/bin/python -m egoflow.entrypoints.cli.semantic_caption show TASK_ID
.venv/bin/python -m egoflow.entrypoints.cli.semantic_caption results TASK_ID
.venv/bin/python -m egoflow.entrypoints.cli.semantic_caption pause TASK_ID
.venv/bin/python -m egoflow.entrypoints.cli.semantic_caption resume TASK_ID
```

CLI 直连本机服务，支持 `--server http://127.0.0.1:PORT`，不另建 GPU Manager。
`language` 接受 `en`（默认）和 `zh-CN`，三个任务分别加载对应语言的提示词。
CLI 的 `--language` 显式覆盖 JSON 中的语言；不传时使用 JSON 的值或默认英文。
语言随任务和每个窗口固定、持久化，并参与幂等性及缓存身份；中英文结果不会互相复用。
同一模型部署支持两种语言，任务结束释放租约；重试、暂停与恢复保留原语言。
请求幂等键相同但参数不同返回冲突。暂停/终止控制的 HTTP body 为 `{}`。
窗口进度与视频数量不同，API 显式标记 `progress_unit=windows`。

## 结果与执行语义

- `full` 输出一条可执行的 Episode 任务指令及带时间的动作描述。`overview` 仅写任务指令，`segments` 仅拆解并标注全部可见操作。三种任务均按 `language` 输出。
- 无法判断整段任务时，指令位置只写 `NO_INSTRUCTION`。无法辨认动作时，步骤位置只写 `NO_STEPS`。这两个标记不会写入训练文本，任务指令或全部动作缺失时，保留对应层的已有标注。
- 长视频按固定采样密度分窗标注动作。快照任务的整段指令按帧数上限均匀采样，实际帧率在窗口请求中固定。
  同时需要两层标注的多窗样本分窗运行 `segments`，对每个完整 Episode 运行一次 `overview`。数据集任务按动作窗口的重叠中点分配输出时间区间，
  不重复输出同一时间段；未覆盖的区间保留为待复核切片。旧批次接口仍保留窗口原始结果。
  当前每个窗口都制作私有快照并两次顺序解码，长视频存在重复 I/O；批量运行前需测量目标数据吞吐。
- 两次有界 PyAV 解码使用真实 PTS，处理变帧率与非零 PTS 原点；时间提示不按平均 FPS 编造。
  跨窗口起点仍在展示的帧保留原始 PTS，并显式记录从窗口起点显示该帧的时间。
- 片段边界属于 `video_first_valid_pts` 时间轴：首个有效视频 PTS 为 0。
  未转换到 recording 时间轴；原始 PTS 原点保留在采样证据中。
- 模型输出、窗口边界和来源均可追溯；0.1 秒文本转为微秒不意味着微秒级精度。
- `truncated` / `empty`、非法格式或越界不计业务成功；原始产物已保存时，解析恢复不重复推理。
  截断需要创建调整生成参数或窗口的任务，同一固定配置不会自动换参数重试。
- 原始生成、解析结果和任务绑定分离。解析器升级后可以新任务重解析缓存，旧任务结果不覆写。
- OOM、CUDA 故障、超时或 Worker 退出会停止实例；显式恢复后重新准入。
- Web 已接入中英文描述、数据集新版本、真实 MP4 裁剪和分页预览。
  中文动作/物体映射与校准后的准确率评估仍为后续工作。

## 验证记录

本机已验证：

- 13 个模型文件大小与官方哈希，4 个分片共 760 个 tensor。
- 三种任务的实际 GPU 生成、真实 PTS 处理器、32 帧与 2048 token 资源边界。
- 安装后的 wheel 经 ModelManager 私有 gRPC 启动；合成视频完成原始资产持久化与 3 个候选片段解析。
- 真实 RPC + SQLite 测试覆盖缓存、截断不成功、暂停/恢复、解析恢复和发布中断恢复。
- 主环境不安装 Torch；Worker 测试中的真实处理器/VFR 测试在独立推理环境运行。

本机中英文资源报告：`models/egocaptioner/profiles/2a317449-01c1-4a60-84ea-fe44582b0f93/report.json`。
受管验证报告：`models/egocaptioner/managed-e2e-result.json`。这些本地资产均被 Git 忽略。
中英文真实受管验证报告：`models/egocaptioner/managed-languages-validation/report.json`，
包括两次真实生成、两次缓存复用和任务结束后的 Worker 卸载快照。

中英文受管链路可使用短视频单独验证（创建隔离目录，不使用已有业务批次）：

```bash
.venv/bin/python deploy/egocaptioner/validate_managed_languages.py \
  --config models/egocaptioner/runtime.json --video /absolute/short-video.mp4 \
  --output models/egocaptioner/managed-languages-new
```

脚本经过真实 `ApplicationRuntime.tasks` 和 `ApplicationRuntime.models`，检查英文、中文分别生成，
相同语言命中缓存，任务结束 Worker 卸载。输入视频须已通过清洗且不超过 8 秒。
上游对照入口 `infer.sh` 仍保留；受管任务使用已安装 Worker。

主流程真实 GPU 验证（创建新的隔离项目，不修改现有业务版本）：

```bash
.venv/bin/python deploy/egocaptioner/validate_main_flow.py \
  --project-root "$PWD/.egoflow/semantic-main-flow-new" \
  --config models/egocaptioner/runtime.json --video /absolute/sample.mp4
```

脚本截取前六秒测试，通过真实 Web HTTP、任务调度器与 ModelManager 生成中文描述，
检查 V1→V2 发布、实际切片与视频 Range 响应。本机记录位于
`.egoflow/semantic-main-flow-validation-v2/report.json`，界面验证记录为同目录 `browser-report.json`。
