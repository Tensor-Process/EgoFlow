# EgoHand Worker（受管 / 独立运行）

独立的 Python 3.12 / CUDA / gRPC 推理进程，不需要 IsaacCapture checkout、
`EGOHAND_ROOT`、`PYTHONPATH` 或从源码仓库工作目录启动。
已通过 `managed_adapter:EgoHandAdapter` 接入 EgoFlow 的 ModelManager。
Web 模式使用 EgoFlow 通用 Health/Infer 协议；本文的 standalone CLI 保留原队列协议，
两种模式分别启动，不在一个进程中叠加两套 RPC。
使用原始 `egohand_s060000.ckpt`。加载时通过 `torch.load(mmap=True)` 按需读取张量，
在构建模型前释放优化器状态引用。模型配置、相机深度校验及参数复制逻辑保持不变。
启动时仍会流式读取完整文件以校验哈希。

## 安装

在 EgoFlow 根目录构建并安装（`uv` 缓存可用 `--cache-dir .cache/uv` 指定）：

```bash
uv venv models/egohand/.venv --python 3.12
uv build workers/egohand --out-dir .egoflow/worker-dist
uv pip install --python models/egohand/.venv/bin/python \
  -r workers/egohand/requirements.lock
uv pip install --python models/egohand/.venv/bin/python \
  --no-deps .egoflow/worker-dist/egoflow_egohand_worker-0.1.0-py3-none-any.whl
```

DINOv3 另外按固定 revision 和归档 SHA-256 安装，跳过训练依赖，不需要 Git：

```bash
uv pip install --python models/egohand/.venv/bin/python --no-deps \
  -r workers/egohand/requirements-dinov3.txt
```

DINOv3 的上游声明包含本运行路径不需要的训练依赖，因此 `pip check` 可能报告
DINOv3 的训练依赖未安装；真实加载与推理测试是本包的运行验证。
模型与 SOMA 资产沿用 `python3 deploy/egohand/download_models.py` 下载的文件。
官方说明：[EgoHand](https://nvidia.github.io/IsaacCapture/main/ego_post_processing/egohand.html)。

## EgoFlow Web 模式

在 Worker 独立环境中同时安装 `egoflow` 及其基础依赖（Pydantic 等）：

```bash
uv pip install --python models/egohand/.venv/bin/python -e .
make sync EXTRAS='video trajectory analytics web models'
cp deploy/egohand/local-runtime.example.json models/egohand/runtime.json
make db-upgrade
./start.sh
```

首次配置时复制模板；已有自定义 `runtime.json` 应保留。相对路径以该配置文件为基准，
`EGOHAND_RUNTIME_CONFIG` 可选择其他文件。创建手部任务前，须为视频绑定匹配的相机标定。
ModelManager 使用配置中的独立 Python，通过 guardian 启动
`python -m egoflow.entrypoints.workers.model`，只加载本包的可信 Adapter。
EgoHandEngine 的加载、预热和 batch 算法与 standalone 模式相同；不会启动第二层 Worker。
任务结束释放最后一个租约时直接终止进程组，Web 硬退出也会触发清理。
用以下命令查看相机标定的登记和绑定参数。登记时请记录标定来源，绑定时核对视频流与标定对应的相机和采集模式。

```bash
.venv/bin/python -m egoflow.entrypoints.cli.hand_pose --project-root "$PWD" register-camera --help
.venv/bin/python -m egoflow.entrypoints.cli.hand_pose --project-root "$PWD" bind-camera --help
```

## 独立配置与启动

创建自己的 JSON 配置，所有路径均为绝对路径或相对于该配置文件的位置：

```json
{
  "checkpoint": "/absolute/models/egohand/weights/egohand_s060000.ckpt",
  "detector_weights": "/absolute/models/egohand/detector/hand_detector.onnx",
  "soma_assets": "/absolute/models/egohand/soma",
  "work_directory": "/absolute/.egoflow/egohand-worker-jobs",
  "device": "cuda:0",
  "dtype": "float16",
  "pose_batch_size": 8,
  "detector_batch_size": 4,
  "decode_batch_frames": 16,
  "max_video_frames": 10000,
  "max_result_bytes": 536870912,
  "queue_capacity": 2
}
```

```bash
models/egohand/.venv/bin/python -m egoflow_egohand_worker \
  --config /absolute/worker.json --socket /tmp/egohand-instance.sock \
  --owner-pid "$BASHPID"
```

生产调用者用 `Popen(..., start_new_session=True)`，传入 server PID 及
`--owner-start`（`lifecycle.process_identity(pid)` 的值）。父进程身份变化或死亡，
watchdog 会杀掉 Worker 进程组，不依赖 RPC 断线判断。每个实例使用新的 socket 路径。
同一 work_directory 有跨进程排他锁，防止两个实例共同写作业。

另一个终端提交视频（内参必须对应该视频，EgoDex 可从同名 HDF5 的
`camera/intrinsic` 导出为带视频尺寸的 PINHOLE JSON）：

```bash
models/egohand/.venv/bin/python -m egoflow_egohand_worker.client \
  --socket /tmp/egohand-instance.sock \
  --video /absolute/video.mp4 --intrinsics /absolute/intrinsics.json
```

也支持 `--status`、`--job-id REQUEST_ID` 继续等待，以及 `--shutdown`。
`--max-frames N` 仅处理明确记录在 manifest 中的测试前缀，不作为全片标注交付。
请求超时不重复提交；使用既有 request_id 查询。重复 ID 的不同参数被拒绝。

## 日志

使用 Python 标准 `logging`，默认 INFO 输出至 stderr，方便 server 统一收集。
日志包含时间、级别、模块、PID，任务日志还包含 request_id、task_id 和 run_id。
INFO 记录加载/预热、接单、阶段切换、完成耗时、取消和退出；ERROR 包含异常堆栈。
standalone 模式的 `--log-level DEBUG` 可查看更多诊断；受管 Adapter 使用 INFO。
日志不逐帧输出，受管模式在 batch 边界记录阶段进度。
需要落盘时可在启动命令末尾增加 `> worker.log 2>&1`。
观测指标明确标记为 Torch 分配/缓存显存，不作为整进程 NVML 显存数值。

## 执行与资源边界

以下队列、取消和 WatchJob 行为属于 standalone 服务。受管 Web 模式由 ModelManager
执行显存准入及 GPU 串行化，使用 Health/Infer；任务暂停、终止在视频边界生效。

- 一个独立 GPU 执行线程，模型加载及 warmup 一次后服务多个视频；控制 RPC 不被推理阻塞。
- 单个有界队列，容量包含正在执行和排队请求；队列满返回 RESOURCE_EXHAUSTED。
- 两次分块解码：全片检测/跟踪/bbox 平滑，然后 crop microbatch 重建及全片姿态平滑。
  不在解码块边界重置跟踪，不重复给已平滑 bbox 添加 padding。
- 解码像素内存受 batch 限制，整片结果仍在 CPU 内存累计。帧数及原始结果数组字节数
  有显式上限；最终导出/平滑还需要额外内存。超限任务失败，不静默截断。
- 要求实际 CUDA 和 ONNX CUDA provider，禁止静默退化为 CPU。
- 结果在私有 job 目录，`manifest.json` 在 ZIP 完整关闭后原子发布；失败/取消不返回成功引用。
  包含 `video/{left,right}_results.npz`、bbox JSON、perf.json、intrinsics.json 和 manifest。
  NPZ 保留上游 SOMA-25 字段、原始 frame_names、米制坐标；允许单手结果为空。
- 第一版不生成 overlay/mesh 视频，不写 EgoFlow 业务数据库，不实现显存准入 Manager。
- 取消在检测 batch、重建 batch、后处理前后检查；CUDA forward 无法瞬间中断。
  Web 退出时可直接终止整个进程组；正常 RPC shutdown 也会最终终止组内进程。
- OOM/CUDA 错误导致实例失效并退出，释放显存；所有未完成任务需上层重新准入。
  Worker 重启会将历史非终态请求标记为 WORKER_INTERRUPTED，不自动重复执行。

## 协议生成

```bash
uv pip install --python models/egohand/.venv/bin/python \
  'grpcio-tools==1.86.0'
models/egohand/.venv/bin/python -m grpc_tools.protoc \
  -I workers/egohand/src --python_out=workers/egohand/src \
  --grpc_python_out=workers/egohand/src \
  workers/egohand/src/egoflow_egohand_worker/protocol/model_worker.proto
```

生成协议代码随 wheel 分发，最终用户不需要 protoc。必要的上游运行代码随 wheel 提供，
已去掉旧推理/检测 CLI、旧 Pipeline 包装层、检测器 YAML 入口和未使用的渲染模块。
相机模型、DINOv3 动态加载、跟踪/平滑和包初始化仍需导入的后处理模块保留。
来源 revision、打包文件 SHA-256、删除清单、局部调整的原始哈希和许可证位于
`egoflow_egohand_worker/upstream/`；不改动模型计算逻辑。
`egohand` / `inference` 模块名保留以兼容 checkpoint 配置，限于独立环境使用。

## 许可

EgoFlow 自有的 Worker 代码采用 [Apache License 2.0](LICENSE)。随包提供的
`egohand` / `inference` 上游代码保留 OpenMDW-1.1 及适用的第三方许可，见
[上游许可证](src/egoflow_egohand_worker/upstream/LICENSE.txt)和
[第三方声明](src/egoflow_egohand_worker/upstream/THIRD_PARTY_LICENSES.md)。
分发包以 `Apache-2.0 AND LicenseRef-OpenMDW-1.1` 标明两种许可，并携带对应文本。
单独下载的模型与 SOMA 资产遵循各自上游许可。
