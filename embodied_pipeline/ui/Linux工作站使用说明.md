# 619 现场工作台 · Linux 工作站使用说明

适用：Ubuntu 22.04 LTS x86_64（系统 Python 3.10）原生桌面，**不需要 WSL**。界面、导航审批、HUME/V5 找碗搜索（可限定颜色）、CORAL 相机读取与 Windows 版是同一套代码。

## 1. 系统依赖（一次）

核心（主界面与中文显示，22.04 默认 main 源即可）：

```bash
sudo apt install python3-tk fonts-noto-cjk
```

可选相机组件（CORAL 单拍与图像预览；在 universe 源，可用时再装）：

```bash
sudo apt install python3-pil python3-pil.imagetk python3-zmq
```

- 两条命令分开执行：可选组件没有安装候选时，不影响核心安装和主界面；相机功能会提示不可用。
- 如需启用 universe：`sudo add-apt-repository universe && sudo apt update`（需要联网，按工作站管理规定执行）。
- 客户端本身不需要 numpy、PyYAML。
- 建议用系统 `/usr/bin/python3`。部分 conda 环境的 Tk 是 `noxft` 版本，`font.families()` 只有 `fixed`，中文会显示成方块，页签也会被迫换行；即使 `fc-list` 能看到中文字体也一样。

## 2. 包结构

公开仓库默认加载合成场景。含地图的现场版另外提供，以下 deps 目录和已编译规划器只随现场版分发。把包解压到任意目录，脚本会自动使用旁边的 `deps/`（已设置的环境变量优先）：

```text
<包根>/start_619_linux.sh
<包根>/deps/ha_v5_hypothesis_619/          → V5_REPO
<包根>/deps/HUME-upstream/                 → V5_HUME_ROOT
<包根>/deps/fast-downward/fast-downward.py → V5_FAST_DOWNWARD
```

现场包内已附带验证过的 Fast Downward（`deps/fast-downward/builds/release/bin/downward`），**正常情况下不需要编译**。

## 3. 自查与启动

```bash
cd <包根>
bash start_619_linux.sh --check     # 离线自查：Python、Tk 实际中文字体、可选组件、场景、V5/HUME、规划器
bash start_619_linux.sh             # 打开工作台（不联网、不连接、不发送）
```

可从任意目录运行 `bash /路径/start_619_linux.sh`。`--check` 中“需处理”项要先处理；“提示”项不影响打开主界面。规划器检查会在本地实际求解一个两状态小任务，只有 `fast-downward.py` 而没有可运行的 `downward` 二进制不算可用。

其他参数原样传给客户端，例如 `bash start_619_linux.sh --smoke-test`、`--scene <目录>`、`--hume`。

解释器选择顺序：`FIELD_UI_PYTHON` → 已激活的 venv → `/usr/bin/python3` → PATH 上的 `python3`。付费 Qwen V4 规划在本机用同一个解释器作为子进程运行（可用 `FIELD_WSL_PYTHON` 改为其他 Linux 绝对路径），不会调用 `wsl.exe`，Linux 下无需填写任何 WSL 设置。

## 4. 可选：重新编译规划器

只有当 `--check` 报告规划器不可用（例如系统库不兼容、其他架构）时才需要：

```bash
sudo apt install cmake g++ make
bash start_619_linux.sh --build-planner   # 在 deps/fast-downward 执行 build.py release -j2，然后自检
```

会覆盖 `deps/fast-downward/builds/release`。普通启动从不安装或编译任何东西。

## 5. 其他

- `--check` 同时核对默认场景（`scene_graph.json`、`scene_graph_edges.json`、`scene_metadata.json`）、导航栅格 `ui/assets/navigation_619/619_map_v1_clean_5cm.npz` 和 V4 技能目录 `skill_catalogue_v0_3_2.release.json`；打包时这些文件要随包带上。
- 界面里付费规划在 Linux 显示为 `Qwen (paid)`（Windows 仍是 `WSL Qwen (paid)`），两者是同一模式，只是运行位置不同。
- 网络、G1 TCP `192.168.123.164:8888`、人工批准与单发规则同 [619 G1 联调客户端使用说明](619G1联调客户端使用说明.md)；HUME 操作见 [现场使用说明](HUME现场使用说明.md)。
- CORAL 相机在机器人上，工作站只是读取端：先连接机器人所在网络，并确认机器人端 CORAL 服务已在运行，再打开「桌面观察 → CORAL 单拍测试」。窗口一打开就发起一次单拍请求，可改相机地址后点“重新单拍”，不需要先做导航握手；默认地址 `tcp://192.168.123.164:5558`，可用环境变量 `V5_CORAL_ENDPOINT` 覆盖。单拍只保存到本机，只有点“发送这张图给千问判读”才会请求千问。到站后的自动桌检有独立的触发条件，当前相机的帧号和收帧时间本身不能证明曝光发生在到站后。客户端不会自动连接相机。
- `DASHSCOPE_API_KEY` 可放环境变量，或在界面临时输入，只在本进程内存使用，不落盘。
- 可选「TeleImager 单拍」（仅 Linux；与 CORAL 单拍同在「桌面观察」页的“相机单拍（仅预览）”一行）：读取机器人头部相机，用的是工作站自己的 lerobot 环境，系统 Python 不需要装 pyzmq。默认相机 Python `~/anaconda3/envs/lerobot/bin/python`、脚本目录 `~/czx/agilex_lerobot/scripts/unitree`（需含 `camera_stream.py`），可分别用 `V5_TELEIMAGER_PYTHON`、`V5_TELEIMAGER_SCRIPTS` 覆盖；默认地址 `192.168.123.164:60000`（`主机:端口`，窗口里可改，或用 `V5_TELEIMAGER_ENDPOINT`）。先连接机器人网络，点按钮打开窗口即发起一次单拍：客户端以受时限（40 s）的子进程运行固定脚本 `ui/teleimager_helper.py`（参数列表、无 shell、去掉名称含 KEY/TOKEN 等的环境变量），连续读 5 帧取最后一张，再用本机 Pillow 完整解码校验，损坏图不显示、不保存。TeleImager 没有帧号和曝光时间，无法证明是新帧，**只供预览**，不绑定站位、导航请求或 HUME 轮次；照片和 `capture.json`（来源、地址、本机接收时间）存在 `outputs/real_scene_runs/teleimager_*`。同样只有点“发送这张图给千问判读”才请求千问。`--check` 只检查上述两个文件是否存在（不导入、不运行），缺少时为提示项，不影响主界面。
- ROS2 直连需要已 source 的 ROS2 环境中带 `rclpy`/`nav_interfaces` 的 Python，本脚本不负责配置。
