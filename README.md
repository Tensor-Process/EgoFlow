<div align="center">
  <h1><img src="apps/web/src/assets/egoflow-logo-blue.svg" width="320" alt="EgoFlow"></h1>
  <p><strong>The Open-Source Data Workbench for Embodied AI.</strong></p>
  <p>Manage, annotate, clean, and review your datasets — from raw recordings to versioned training data.</p>
  <p>
    <a href="#41-docker-compose"><img src="assets/readme/icons/docker.svg" height="26" alt="Start with Docker Compose"></a>
    <a href="#42-native-installation"><img src="assets/readme/icons/ubuntu.svg" height="26" alt="Ubuntu 22.04"></a>
    <a href=".python-version"><img src="assets/readme/icons/python.svg" height="26" alt="Python 3.12"></a>
    <a href="#4-quick-start"><img src="assets/readme/icons/local.svg" height="26" alt="Local-first"></a>
    <a href="#4-quick-start"><img src="assets/readme/icons/interface.svg" height="26" alt="Web UI and Python CLI"></a>
    <a href="LICENSE"><img src="assets/readme/icons/license.svg" height="26" alt="Apache 2.0"></a>
  </p>
  <p>
    English · <a href="README.zh-CN.md">简体中文</a> ·
    <a href="#1-demo">Demo</a> · <a href="#3-features">Features</a> ·
    <a href="#4-quick-start">Quick Start</a> · <a href="#5-supported-formats">Formats</a> ·
    <a href="#6-model-zoo">Model Zoo</a> · <a href="#7-documentation">Documentation</a>
  </p>
</div>

EgoFlow helps robotics researchers and dataset builders turn recordings into versioned training datasets. Check video quality, inspect 3D hand tracks, edit task instructions and action boundaries, then export a release. Processing runs locally. Your original videos and HDF5 files stay read-only.

## 1. Demo

![EgoFlow imports a recording, tracks both hands as they remove two batteries, and exports eight reviewed actions.](assets/readme/demo-preview.webp)

<p align="center">
  <a href="assets/readme/demo.mp4?raw=true"><strong>Download MP4 with English narration</strong></a> ·
  <a href="assets/readme/demo.en.srt">English subtitles</a> ·
  <a href="assets/readme/demo.zh-CN.srt">简体中文字幕</a>
</p>

How do you turn 12 seconds of real footage into **eight labeled actions**? Follow one EgoDex recording from import and cleaning through hand tracking with EgoHand and action labeling with EgoCaptioner. Check GPU usage in the model manager, then watch the fourth action closely. The battery cover is already off. We correct the label on the timeline, publish the reviewed snapshot as v1.0 and export all eight actions in EgoFlow Native format.

*The recording uses the Simplified Chinese interface with English and Chinese subtitles on screen. Loading and inference waits are shortened.*

## 2. Why EgoFlow?

<table>
  <tr>
    <td width="50%" valign="top">
      <strong>🌳 Git-like dataset versioning</strong><br><br>
      Try a new cleaning rule on a branch. Compare snapshots to see which samples were removed and which labels changed before merging. Each release pins the exact snapshot used for training.
    </td>
    <td width="50%" valign="top">
      <strong>🧠 Model management</strong><br><br>
      See which tasks are using each model and how much GPU memory it occupies. EgoFlow checks available memory before loading a model on demand and unloads it when the last task finishes or pauses.
    </td>
  </tr>
  <tr>
    <td valign="top">
      <strong>🎬 One workflow from import to export</strong><br><br>
      Clean recordings, review AI predictions and adjust action boundaries on the timeline. Export the same reviewed labels as full episodes or individual actions.
    </td>
    <td valign="top">
      <strong>🔒 Local-first processing</strong><br><br>
      Clean videos and run inference on your own machine without uploading recordings. EgoFlow keeps source files read-only and stores annotations and training packages separately.
    </td>
  </tr>
</table>

## 3. Features

Select any screenshot to open it at full size.

<table>
  <tr>
    <td width="43%"><a href="assets/readme/datasets.jpg"><img src="assets/readme/datasets.jpg" alt="Episode browser with thumbnails and annotation coverage"></a></td>
    <td><strong>01 · Dataset management</strong><br><br>Import a video folder or paired EgoDex files. Browse episodes by thumbnail, inspect camera metadata, and find samples with missing hand or action labels.</td>
  </tr>
  <tr>
    <td><a href="assets/readme/cleaning.jpg"><img src="assets/readme/cleaning.jpg" alt="Completed cleaning task showing accepted and rejected counts"></a></td>
    <td><strong>02 · Automatic data cleaning</strong><br><br>Check decoding, timestamps, black frames, sharpness and byte-identical duplicates. Inspect exclusion reasons and resume interrupted tasks from saved progress.</td>
  </tr>
  <tr>
    <td><a href="assets/readme/hands.png"><img src="assets/readme/hands.png" alt="EgoHand skeletons overlaid on a battery-removal recording"></a></td>
    <td><strong>03 · 3D hand reconstruction</strong><br><br>Bind camera calibration and run EgoHand in batches. Toggle the skeleton overlay for both hands to inspect joint tracks frame by frame.</td>
  </tr>
  <tr>
    <td><a href="assets/readme/semantic.jpg"><img src="assets/readme/semantic.jpg" alt="Semantic annotation task with completed episodes and action counts"></a></td>
    <td><strong>04 · Semantic annotation</strong><br><br>Use EgoCaptioner to draft an instruction for the full task, descriptions and timestamps for individual actions, or both. Choose English or Chinese and review the predictions.</td>
  </tr>
  <tr>
    <td><a href="assets/readme/segments.jpg"><img src="assets/readme/segments.jpg" alt="Timeline with a preview of actions selected for splitting"></a></td>
    <td><strong>05 · Interactive timeline</strong><br><br>Replay a boundary, correct a description, fill a gap or adjust a time range. Split selected actions into independent samples when you need to manage them separately.</td>
  </tr>
  <tr>
    <td><a href="assets/readme/versions.jpg"><img src="assets/readme/versions.jpg" alt="Dataset history showing branches, snapshots and source relationships"></a></td>
    <td><strong>06 · Dataset versioning</strong><br><br>Branch from a snapshot, compare sample and annotation changes, resolve merge conflicts and restore earlier work. Each release pins a snapshot so later edits leave it intact.</td>
  </tr>
  <tr>
    <td><a href="assets/readme/export.jpg"><img src="assets/readme/export.jpg" alt="Training export with format choices, preview and split controls"></a></td>
    <td><strong>07 · Training dataset export</strong><br><br>Choose EgoFlow Native, EgoDex or LeRobot v3.0. Check compatibility, review actual split counts and download a ZIP with source and revision information.</td>
  </tr>
</table>

## 4. Quick Start

On Ubuntu 22.04, run the commands from the repository root. The [manual annotation example](#43-practice-manual-annotation-with-the-sample-dataset) works without a GPU.

### 4.1 Docker Compose

**Requirements** · Docker · Compose v2.30+

```bash
mkdir -p models
docker compose up --build --wait
```

[Open the workbench](http://127.0.0.1:8765) · Stop with `docker compose down`

<details>
<summary>Docker Hub returns 403 or times out when pulling base images</summary>

If the build fails with `403 Forbidden` or times out while pulling the Node.js or Debian base image, you can switch to Amazon ECR Public.

Add or update the following line in `.env` at the repository root. If you don't have a `.env` file yet, copy [`.env.example`](.env.example) to `.env` and uncomment this line.

```dotenv
EGOFLOW_DOCKER_LIBRARY=public.ecr.aws/docker/library
```

Save the file and rerun `docker compose up --build --wait`. This setting only affects this project's Node.js and Debian base images.

</details>

**Default mounts** · [Directory and port settings](.env.example)

```yaml
volumes:
  - ..:/workspace/data:ro      # Parent directory, including neighboring projects
  - ./models:/models:ro        # Model weights
  - /proc:/host/proc:ro        # Host process information
  - state:/workspace/.egoflow  # Persistent volume
```

**GPU annotation (optional)**

Download the model weights you need from the table below, then choose how to start the workbench.

- With the [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html), set `COMPOSE_FILE=compose.yaml:compose.nvidia.yaml` in `.env` and run the startup commands above.
- On a single-GPU Ubuntu x86_64 host without the toolkit, create the models directory and run [`./compose-direct.sh`](compose-direct.sh). If Docker requires sudo, run `./compose-direct.sh --sudo`.

The script detects the host driver version, checks the matching driver library and runs `docker compose up --build --wait` on each launch. You can omit `COMPOSE_FILE` and `EGOFLOW_DRIVER_VERSION` from `.env`. The script keeps your other settings and leaves `.env` unchanged.

| Model | CUDA | Download weights |
| --- | --- | --- |
| EgoHand · Hand annotation | 13.2 | `python3 deploy/egohand/download_models.py` |
| EgoCaptioner · Semantic annotation | 12.8 | `python3 deploy/egocaptioner/download_models.py` |

### 4.2 Native installation

**Requirements** · uv ≥ 0.11.13 · make · Bash · flock · Node.js with npm

```bash
make sync EXTRAS='video trajectory web'
make db-upgrade
./start.sh
```

[Open the workbench](http://127.0.0.1:8765) · Stop with `./stop.sh` · [Set up GPU annotation](#61-enable-ai-annotation-on-an-nvidia-gpu)

Before upgrading, stop the server and back up `.egoflow/`.

### 4.3 Practice manual annotation with the sample dataset

> 💡 The [nine-second tray transfer sample](examples/demo/transfer/) includes synthetic hand tracks. You can label the actions by hand without downloading model weights.

1. **Import** — Create an EgoDex dataset in **数据管理** and select [`examples/demo/transfer/`](examples/demo/transfer/) (`/workspace/data/EgoFlow/examples/demo/transfer` with the default Docker setup).
2. **Clean** — In **数据清洗**, create a task using the import snapshot and the main branch.
3. **Label manually** — In **浏览样本**, label the three actions on the timeline as “Lift the case” (0–3 s), “Move it to tray B” (3–6 s) and “Set it down” (6–9 s). Save your edits.
4. **Export** — Publish the latest snapshot in **版本历史**. Choose **训练导出 → EgoFlow Native → 单个动作**, verify the three records in the preview and click **生成训练包**.

## 5. Supported Formats

| Format | Import | Export | What to check |
| --- | :---: | :---: | --- |
| **Raw video** | ✅ | ![Unsupported][unsupported] | MP4, MOV, MKV, AVI, WebM or M4V. Only video streams are imported. |
| **EgoDex** | ✅ | ✅ | Match MP4 and HDF5 filenames. Export requires 30 fps, text, hand data, camera intrinsics and camera poses. |
| **EgoFlow Native** | ![Unsupported][unsupported] | ✅ | JSONL records, per-frame NPZ data and references to local videos. |
| **LeRobot v3.0** | ![Unsupported][unsupported] | ✅ | Parquet and MP4 for observations and language. Requires text, consistent resolution and an integer frame rate. EgoFlow does not synthesize robot control commands. |

[unsupported]: assets/readme/icons/unsupported.svg "Unsupported"

For LeRobot export on a native installation, stop the server, run `make sync EXTRAS='video trajectory analytics web'` and restart. Keep `models` in the list if you use local workers.

## 6. Model Zoo

Both workers use separate Python environments on Ubuntu 22.04 with NVIDIA CUDA. Measured peaks below come from individual runs on an **RTX 4090 D**. They vary with settings and input size.

| Model and weights | Output | Test configuration | Peak VRAM | Setup |
| --- | --- | --- | ---: | --- |
| [EgoHand v1](https://huggingface.co/nvidia/EgoHand-v1) | 3D hand joints | Two 1080p videos at 30 fps, FP16, pose batch 8, detector batch 4 | 7.87 GiB | [Assets](deploy/egohand/README.md) · [Worker](workers/egohand/README.md) |
| [EgoCaptioner](https://huggingface.co/Vickyinmyheart824/EgoCaptioner) | Task instructions and timed actions | CUDA 12.8, BF16, 32 frames, up to 2,048 output tokens | 18.95 GiB | [Setup and profiling](deploy/egocaptioner/README.md) |

The tested configurations reserve 10 GiB and 21 GiB respectively, plus a 512 MiB safety margin per worker. Measure your own workload before increasing batch sizes. The [Quick Start sample](examples/demo/transfer/) uses synthetic tracks, manual action labels and identity matrices for joint rotations, so it cannot measure inference performance.

### 6.1 Enable AI annotation on an NVIDIA GPU

For Docker, follow the [quick start](#41-docker-compose) to prepare model files. The steps below apply to native installations. Stop the server before installing the workers you need.

```bash
./stop.sh
make sync EXTRAS='video trajectory analytics web models'
```

- **EgoHand** — [Download and verify the assets](deploy/egohand/README.md), [install the worker](workers/egohand/README.md) and bind matching camera calibration to the recordings.
- **EgoCaptioner** — [Download the checkpoint, install the worker and measure GPU memory](deploy/egocaptioner/README.md) to generate a runtime profile.

Restart with `./start.sh` and create a task in **数据标注**. Inspect predictions before releasing them. Closing the browser leaves tasks running. After a server restart, resume paused tasks from their task lists.

## 7. Documentation

| Getting started | Working with data | Extending EgoFlow |
| --- | --- | --- |
| [Docker Compose](#41-docker-compose) · [Native installation](#42-native-installation) | [Cleaning thresholds](examples/quality/cleaning.json) | [Application services](egoflow/application/) |
| [Demo files](examples/demo/transfer/) | [Manual annotation](#43-practice-manual-annotation-with-the-sample-dataset) | [Dataset connectors](egoflow/connectors/) |
| [Model setup](#6-model-zoo) | [Export requirements](#5-supported-formats) | [Processing operators](egoflow/operators/) |
| [Local API reference](http://127.0.0.1:8765/docs) | [EgoCaptioner prompts](workers/egocaptioner/README.md) | [Export adapters](egoflow/infrastructure/exports/) |

The API reference is available while the workbench is running. For Docker startup errors, run `docker compose logs`. For native installations, check `.egoflow/logs/workbench.log` and run `make db-status`. For videos the browser cannot decode, install FFmpeg with `libx264` for preview conversion.

<details>
<summary>Clean a directory from the Python CLI</summary>

Replace the source path with a directory of MP4 files or EgoDex pairs. Use the batch ID returned by `create` in the second command.

```bash
.venv/bin/python -m egoflow.entrypoints.cli.cleaning_batches --project-root "$PWD" create \
  --source /absolute/path/to/data --config examples/quality/cleaning.json

.venv/bin/python -m egoflow.entrypoints.cli.cleaning_batches --project-root "$PWD" work \
  --batch-id BATCH_ID
```

Repeat `work` with the same ID to resume. The [example policy](examples/quality/cleaning.json) defines the thresholds.

</details>

## 8. Contributing

For issues, include the input format, reproduction steps and expected and actual results. Use synthetic examples when recordings are private. For pull requests, describe the workflow you changed and add a regression test. A new format adapter should include a small input and a test that reads back the exported fields.

```bash
make check
npm --prefix apps/web run check
```

## 9. Citation

If you use EgoFlow in research, cite the software version you ran. Include the release or commit identifier in your experiment notes.

```bibtex
@software{egoflow,
  author  = {{EgoFlow contributors}},
  title   = {{EgoFlow}: An Open-Source Data Preparation Workbench for Embodied AI},
  version = {0.1.0a0},
  year    = {2026}
}
```

## 10. Acknowledgements

Thanks to [Apple EgoDex](https://github.com/apple-aiml-research/ml-egodex) and [Hugging Face LeRobot](https://github.com/huggingface/lerobot) for their dataset tools, and to [NVIDIA IsaacCapture](https://github.com/NVIDIA/IsaacCapture) and [EgoCaptioner](https://github.com/cactusqq/EgoCaptioner) for the models and inference work behind the integrations.

## 11. License

EgoFlow’s original code is available under [Apache 2.0](LICENSE). The EgoHand v1 weights use OpenMDW 1.1 and the EgoCaptioner checkpoint uses Apache 2.0. Other components and datasets retain their own terms. See the [EgoHand third-party notices](workers/egohand/src/egoflow_egohand_worker/upstream/THIRD_PARTY_LICENSES.md) and [EgoCaptioner source record](workers/egocaptioner/src/egoflow_egocaptioner_worker/upstream/manifest.json).
