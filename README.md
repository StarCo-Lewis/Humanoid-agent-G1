# Scene Graph · 619 G1 任务工作台

**V5 · 2026-12-12**　[Windows](#windows) · [Ubuntu / WSL](#ubuntu--wsl) · [现场配置](#现场配置) · [离线测试](#离线测试) · [版本历史](#版本历史)

输入导航或找碗任务，在同一对话里回答歧义问题，查看访问顺序、每站导航回执与观察结论。Windows 和 Linux 共用一套 Python / Tk 界面。V5 负责识别任务、绑定已知物体或发起 HUME 搜索，V4 负责逐站执行与反馈。

![Ubuntu 上的 619 工作台页签](docs/619-v5/tabs.png)

| 使用场景 | 能做什么 | 需要准备 |
| --- | --- | --- |
| 公开源码 | 打开界面，查看合成场景，离线测试任务分流与澄清 | Python 3.10+、Tk、桌面显示 |
| 619 现场导航 | 选择物体、生成候选站位、查看导航反馈 | 实景图、配准栅格、现场定位和导航网桥 |
| HUME 找碗 | 提出位置假设、规划检查顺序、依据观察继续搜索 | 现场配置及 V5 搜索组件、HUME 和求解器 |
| 相机单拍 | 查看并保存机器人画面，可另行请求千问判读 | 相机服务、网络和对应的可选组件 |

**首次启动默认离线。** 公开仓库带有 [2 个物体的合成示例](examples/synthetic_scene)，不含真实地图、照片、账号、模型权重或运行日志。合成示例不能连接 G1。内部现场包额外提供 619 场景与规划依赖，启动入口相同。启动窗口不会连接相机、调用模型或发送导航。

## Windows

在项目根目录双击 **`启动619G1联调客户端.cmd`**，或在 PowerShell 执行以下命令。

```powershell
python -c "import tkinter; print(tkinter.TkVersion)"
.\启动619G1联调客户端.cmd
```

安装 Python 时需要包含 Tcl/Tk。若使用指定的解释器，可先设置 `$env:FIELD_UI_PYTHON` 为 `python.exe` 的完整路径。可选的 CORAL 单拍和图片预览用 `python -m pip install Pillow pyzmq` 安装依赖。

仅查看界面无需 WSL。Windows 现场包的 Fast Downward 在 WSL 里运行，付费导航规划也使用 WSL Python。如需指定 WSL 发行版，在**同一个 PowerShell 窗口**执行以下命令。

```powershell
$env:FIELD_WSL_DISTRO = "Ubuntu-22.04"
$env:FIELD_WSL_PYTHON = "/usr/bin/python3"
.\启动619G1联调客户端.cmd
```

## Ubuntu / WSL

已在 Ubuntu 22.04.5 LTS x86_64 的 WSL2 图形环境下测试。原生 Ubuntu 桌面直接运行 Bash 脚本。已在 Linux 终端时，无需调用 `wsl.exe`。

```bash
sudo apt install python3-tk fonts-noto-cjk
bash start_619_linux.sh --check
bash start_619_linux.sh
```

如需相机预览，另装 `sudo apt install python3-pil python3-pil.imagetk python3-zmq`。`--check` 可单独检查字体、主场景、技能目录、相机依赖及本地求解器。公开版缺少现场文件时会显示提示。若检测不到中文字体，请先检查当前 Python 是否使用带 Xft 的 Tk。详见 [Linux 工作站使用说明](embodied_pipeline/ui/Linux工作站使用说明.md)。

## 第一次使用

1. 在「场景图与访问顺序」查看物体，或点「选场景物体…」把物体名称和 ID 填入任务框。合成场景的桌子为 ID 1，椅子为 ID 2。
2. 在「设置」选本地规划或在线规划。无房间索引时，只有确认当前任务属于同一分区才勾选单区声明。跨区任务需要同场景 overlay 和起点区域。
3. 用「运行任务」提交。遇到多个同名候选时，在左侧选一项或回复提示中的 ID。首次发送导航前可「暂停并换任务」。结束后同一对话可以继续下一项。
4. 真机上分别查看「导航与到达确认」和「桌面观察」。`arrived` 只说明导航服务报告到达。人工检查要先提交本趟独立到达观察，再提交对应站点的桌面结果。

| 示例输入 | 预期行为 |
| --- | --- |
| `Navigate to the table (ID 1).` | 在合成示例中绑定 ID 1，可做离线分流测试 |
| `Navigate to the pillow.` | 当前场景有多个可选靠枕时，列出候选并等待回答 |
| `帮我找一个碗。` | 场景中有匹配碗时优先绑定，未知时进入开放搜索 |
| `Find a pink bowl on the table.` | 未知时只检查桌面候选，判读时保留颜色条件 |

上表的 ID 只适用于相应场景。找碗以外的物体可按场景已有标签或 ID 导航。网线区域功能只约束客户端的候选站位，路径与动态避障由导航侧负责。「网线区运行并直发」会按现场设置授权本次任务逐站发送，离线预览请用普通入口。

### HUME 的观察结论

- 开放找碗和指定桌面找碗的候选范围不同。两者最多 5 站。自动桌检仅用于桌面，初拍和换观察点补拍合计每桌最多 3 次，均计入总预算。
- 语义图缺少桌面、错误标注或没有符合限制的站位时，可能在生成首个假设前停止。此时没有检查桌面。检查预算耗尽也不能证明房间里没有碗。
- 只有覆盖充分、可核实的阴性观察才能排除候选。视角不足、帧时间不明或未能关联站位时，结果保持未决。

## 现场配置

使用团队单独提供的现场包时，保留根目录结构。如果从源码配置，可以用启动参数 `--scene <场景目录>` 指定场景。该目录须包含 `scene_graph.json`、`scene_graph_edges.json` 和 `scene_metadata.json`。现场方须核对坐标系、地图版本与定位。

| 配置 | 约定位置或设置 |
| --- | --- |
| 默认 619 场景 | `outputs/real_scene_runs/d3_619_graph_20261022_094742_334872/scene/`。缺少整个目录时加载合成示例 |
| 导航栅格 | `embodied_pipeline/ui/assets/navigation_619/619_map_v1_clean_5cm.npz`。仅用于已配准的 619 场景 |
| V5 搜索模块 | `V5_REPO` 或 `deps/ha_v5_hypothesis_619/`，包含 `examples/chen_hypothesis_search/` |
| HUME | `V5_HUME_ROOT` 或 `deps/HUME-upstream/`，包含 `hume/planning/solver.py` |
| Fast Downward | `V5_FAST_DOWNWARD` 或 `deps/fast-downward/fast-downward.py`。Windows 端显式配置时填写 WSL 内的绝对路径 |
| 认证与模型 | 通过界面临时输入或由本机环境提供 `FIELD_BRIDGE_TOKEN`、`DASHSCOPE_API_KEY`，不要写入仓库 |

### 单拍与视觉判读

先连机器人网络，确认相应相机服务已运行，再进入「桌面观察」。单拍无需先发送导航。单拍窗口打开即发起一次请求，只有点击「发送这张图给千问判读」才会向云端发送该图。自动桌检与此按钮独立，启用在线判读会产生 API 费用。

- **CORAL** 支持 Windows 和 Linux，通过 `V5_CORAL_ENDPOINT` 配置。会检查会话、帧号和时间信息。缺少到站后曝光与站位对应证据时，模型意见仅作参考。
- **TeleImager** 仅 Linux，通过工作站的 `lerobot` Python 和 `camera_stream.py` 读取头部相机。`V5_TELEIMAGER_PYTHON`、`V5_TELEIMAGER_SCRIPTS` 和 `V5_TELEIMAGER_ENDPOINT` 可覆盖默认值。连续读取 5 帧后显示最后一张。现有回件不能证明拍摄时间，仅用于预览。
- 自动桌检依赖现场采图适配器、标定站位与独立观察证据。完整流程见 [HUME 现场说明](embodied_pipeline/ui/HUME现场使用说明.md)。[G1 接口说明](embodied_pipeline/ui/619G1联调客户端使用说明.md) 保留了历史 V4 节点与回执约定。

## 离线测试

下列命令在仓库根目录运行。Linux 如无 `python` 命令请用 `python3`。第一项检查发布文件摘要，第二项用合成场景验证 V5 分流，最后两项打开界面、确认没有连接或派发后自动退出。

```bash
python -B tools/verify_release.py
python -B -m unittest embodied_pipeline.tests.test_v5_public
python -B -m embodied_pipeline field-console --g1-619 --smoke-test
python -B -m embodied_pipeline field-console --hume --smoke-test
```

界面测试需要图形桌面。缺少私有场景或外部规划组件时，相应现场回归会跳过。使用相机测试前需安装 Pillow 和 pyzmq。测试使用模拟导航与相机回件，不代表真机验收。联调产生的轨迹、JPEG、模型输入输出及状态记录留在本机，请勿提交。

## 版本历史

`main` 维护当前双平台客户端。下表列出已保留的历史快照。仓库名沿用早期 GO2 项目，原有规划工具与 GO2 接口仍保留。

| 分支 | 提交 | 内容 |
| --- | --- | --- |
| `codex/archive-20261127-v4` | `6b3930f` | V4 访问循环及原生放置验证 |
| `codex/archive-20261127-livebev` | `c3bd4c2` | 619 LiveBEV 客户端与 V4 导航交接 |
| `codex/archive-20261101-u87` | `8097d5f` | 更新前的 main，U87 元数据绑定 |
| `codex/archive-20261030-initial` | `fa1354f` | 场景图管线与 GO2 导航初版 |

相关材料包括 [V4 现场记录](docs/field_619_20261127/README.md)、[分区规划](tools/room_recursive_nodes_v4.md) 和 [GO2 补丁说明](docs/GO补丁说明.md)。
