# 本地 EgoHand 模型资产

在仓库根目录运行以下命令。下载器需要 Python 3 和 curl，支持断点续传。
它按 [models.lock.json](models.lock.json) 中的版本、大小和哈希校验模型与 SOMA 资产。

```bash
python3 deploy/egohand/download_models.py
python3 deploy/egohand/download_models.py --check
```

默认目录为 `models/egohand/`，可通过 `--output` 指定其他路径。已有文件校验失败时，
下载器会停止并报告文件名。请保留现场，确认文件来源后再处理。

按 [Worker 安装指南](../../workers/egohand/README.md) 安装独立环境。
首次配置可将 [运行模板](local-runtime.example.json) 复制到 `models/egohand/runtime.json`。
如果修改模型目录，同步检查配置中的解释器、权重和 SOMA 路径。相对路径以配置文件所在目录为准。

工作台按任务加载本地 Worker。请先按 [Web 模式说明](../../workers/egohand/README.md#egoflow-web-模式)配置环境和相机标定，再进入「数据标注 → 手部标注」创建任务。
