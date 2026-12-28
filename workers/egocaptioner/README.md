# EgoCaptioner Worker

独立 Python 3.12 / CUDA 12.8 / BF16 推理包，复用 EgoFlow 的 Health/Infer 和 ModelManager。
包含基于固定上游版本改写的六份中英文操作标注提示词，安装后无需 upstream checkout。

在仓库根目录安装；重依赖与模型准备见 `deploy/egocaptioner/README.md`：

```bash
uv pip install --python models/egocaptioner/.venv/bin/python --cache-dir .cache/uv \
  -r workers/egocaptioner/requirements.lock
uv pip install --python models/egocaptioner/.venv/bin/python --cache-dir .cache/uv \
  -e '.[models]' -e workers/egocaptioner
```

受管入口为 `egoflow_egocaptioner_worker.managed_adapter:EgoCaptionerAdapter`。
模型和 PTS 处理器每实例加载一次，采用 SDPA；采样/生成配置受部署上限约束。
请求必须包含源视频 SHA-256、大小和明确时间范围，格式由 `egoflow.core.captioning` 定义。
窗口过大直接拒绝，不静默降低采样密度。两次流式解码记录真实 PTS，再进行有界采样。

独立开发验证（先结束其他 GPU 任务；此入口不提供跨进程的 ModelManager 准入）：

```bash
models/egocaptioner/.venv/bin/python -m egoflow_egocaptioner_worker --standalone \
  --config /absolute/runtime.json --request /absolute/request.json --output /absolute/results
```

每个请求发布 raw.txt、evidence.json、metrics.json 和最终 manifest.json。
`truncated` 和 `empty` 仅为诊断产物，不能作为完整标注。原始文本不会被修剪或改写。
业务解析器位于主环境 `egoflow.operators.egocaptioner`，可独立重解析持久文本。

请求可设置 `"language": "zh-CN"` 使用 EgoFlow 中文提示词（默认 `en`）。
三种任务共用两套规则。Episode 任务指令用一句祈使句表达操作目标。Segment 标注记录手别、操作对象、接触部位、可见状态变化与动作起止时间。

| 任务 | 输出约定 |
| --- | --- |
| `full` | 在 `[overview]` 下输出一条 Episode 任务指令，在 `[detailed steps]` 下逐行写带时间的动作。 |
| `overview` | 仅输出一条任务指令，省略标题、步骤和时间戳。 |
| `segments` | 仅输出全部可见动作和时间区间，每行一个动作。 |

动作行使用半角 `[start-end]` 和窗口内秒数。同一时刻的双手操作写在同一行。无法判断整段任务时，指令位置只写 `NO_INSTRUCTION`。没有可辨认动作时，步骤位置只写 `NO_STEPS`。这两个标记不会写入标注，缺失的层沿用已有结果。空文本、截断输出和标记与正文混写按错误处理。

## 管理提示词

编辑 [prompts/zh-CN](src/egoflow_egocaptioner_worker/prompts/zh-CN) 或 [prompts/en](src/egoflow_egocaptioner_worker/prompts/en) 中的 Markdown 文件。

| 文件 | 用途 |
| --- | --- |
| `common.md` | 用二级标题命名可复用的片段。例如 `## video` 的正文会替换任务中的 `{video}`。标题本身不会发送给模型。 |
| `full.md` | 任务指令、动作区间和固定英文标题 |
| `overview.md` | 一条可执行的任务指令 |
| `segments.md` | 整段视频的动作拆解与时间标注 |

[prompt_builder.py](src/egoflow_egocaptioner_worker/prompt_builder.py) 在 Worker 加载时校验全部模板，先把引用的公共片段放回任务正文，推理时填入窗口秒数 `{duration}`，秒数向下取一位小数。任务正文中的 Markdown 标记和换行会直接传给模型。

在仓库根目录预览源文件生成的实际提示词，无需安装模型或启动 GPU。

示例命令

```bash
PYTHONPATH=workers/egocaptioner/src .venv/bin/python -m egoflow_egocaptioner_worker.prompt_builder \
  --task full --language zh-CN --duration 8
```

编辑 [prompts/manifest.json](src/egoflow_egocaptioner_worker/prompts/manifest.json) 管理提示词集合的版本、任务名称、变量和两种语言的文件路径。发布变更时递增集合的 `version`，同步递增受影响任务的 `tasks.<任务>.version`。更改公共片段时检查所有引用它的任务。

Worker 为每个推理窗口在 `evidence.json` 中保存实际正文 `prompt` 及 `prompt_metadata`，包括集合版本、任务版本、公共片段展开后的模板哈希 `template_sha256` 和填入参数后的正文哈希 `prompt_sha256`。旧证据可继续读取。任务记录通过原有的证据文件引用关联这些内容。

Markdown 和 JSON 自动参与 Worker 源码哈希。变更会更新模型运行版本，避免复用旧缓存。预览使用工作区源码，工作台使用已安装的包，发布时请按[部署说明](../../deploy/egocaptioner/README.md)重新构建、测量并更新运行配置。

可选的真实 GPU 样例验证（需 GPU 空闲）：

```bash
PYTHONPATH="$PWD/workers/egocaptioner/src:$PWD" \
models/egocaptioner/.venv/bin/python deploy/egocaptioner/evaluate_chinese_samples.py \
  --config models/egocaptioner/runtime.json --videos .egoflow/test-videos \
  --output models/egocaptioner/chinese-evaluation-new
```

此脚本使用独立开发配置，保存请求、原始文本、采样证据、解析结果和重编码视频切片；
不替代生产资源 profile。Worker 或提示词改变后，生产配置需重新生成，见部署说明。

代码与上游 prompts 使用 Apache-2.0。上游来源、固定 revision 和改编说明见 [upstream/manifest.json](src/egoflow_egocaptioner_worker/upstream/manifest.json)。
