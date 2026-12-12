# 619 现场任务工作台

> 本文面向有现场地图和外部组件的用户。公开版默认加载合成示例，不能用示例连接 G1。环境与版本见[项目首页](../../README.md)。

Windows 双击 `启动619G1联调客户端.cmd`，Linux 执行 `bash start_619_linux.sh`，或在工程根目录运行 `python -B -m embodied_pipeline field-console`。`--g1-619` 也打开同一个工作台。左侧有统一的任务对话框，启动时不会握手、请求模型或发送导航。

## 暂停未发送的任务

点顶部 **暂停并换任务**，即可编辑并运行另一条指令。已输入的新指令会保留。这个按钮在本次任务首次派发导航前可用，包括规划中、等待批准、已批准但尚未派发三个阶段。原规划记录保留，旧节点的批准随暂停失效。

需要回到原任务时，在同一场景点 **取回暂停任务**，再点 **运行任务**。客户端从当前位姿重新规划，并再次等待人工批准。暂停多个任务时优先取回最近一条。已发起的模型请求仍可能计费；它的返回不会覆盖新任务。

## 输入任务

左侧任务对话保留本窗口的指令、澄清和最终结果。例如在新网线区提交 `Navigate to the pillow.` 后，会列出可选靠枕。点选列表中的一行，或在原输入框回复 `180`、`ID 180`、`第二个`，按回车或点 **发送选择** 即继续原任务。取消请求后可以改发新任务。澄清期间不会派发导航，回复后沿用原来选择的发送方式。

任务结束后，客户端在同一对话显示 **success** 或 **fail** 及结果；搜索预算用尽会说明目标位置仍未确定。可以直接输入下一项指令。新任务按回车使用普通运行，网线区直发请点 **网线区运行并直发**。Shift+回车换行。

网线联调时，连接 619 网桥、取得有效定位，核对现场条件后，输入指令并点 **网线区运行并直发**。这一次点击授权本任务在区内逐站发送。使用付费模型时仍会显示费用提示。旁边的 **运行任务** 使用原来的全场选点和逐站确认。

网线区按 12 月 11 日更新的 306 × 319 现场裁图配准到 619 栅格。只取完整栅格，再向内取整为 X −10.15 至 −3.96 m、Y −2.76 至 3.74 m。物体中心须在此范围内且有可用站位，才会列为候选。站位中心按 0.35 m 占地半径内缩到 X −9.80 至 −4.31 m、Y −2.41 至 3.39 m，并须通过占用栅格检查；补拍点同样检查。这个范围约束选点，行进路线由导航组规划。

| 要测试的任务 | 可直接输入的例子 |
|---|---|
| 导航到图中已知物体（按输入顺序） | `请先去按摩椅，然后去办公椅。` 或 `Navigate to the massage chair, then navigate to the office chair.` |
| 精确选择场景中的物体 | 点 **选场景物体…**，按 ID、英文标签或描述筛选。选中一行后点 **填入任务框**。也可输入 `去 ID 179`。填写后仍由你决定是否运行。 |
| 开放找碗（任意颜色） | `帮我找个碗。` 或 `Find a bowl.` |
| 核验到达后停留，再去下一站 | `Navigate to the wood plank (ID 328), wait for 10 seconds, then navigate to the sofa (ID 174).` |
| 检查白碗在哪张桌面上 | `请帮我看看，白色的碗在哪张桌子上？` 或 `Could you locate the white bowl and tell me which tabletop it is on?` |

同一客户端首次 TCP 握手成功后，后续任务沿用连接。若心跳中断，客户端通过原地址自动恢复只读握手；未决导航单独核查。点击“断开”可结束自动恢复。

按实际范围勾选单区声明，再点 **运行任务**。跨房间在 **设置** 填同场景 overlay 和起点。中文导航内置少量物体名（按摩椅、办公椅、桌子等）；其他物体用场景英文标签、ID 或选择器。找碗时可以不限定颜色，指定白碗时核验白色。操作员写下的原文进入 HUME 的 Goal、观测上下文及本轮记录。工作台支持导航与碗的桌面检查，不执行抓取、搬运等任务。

### V5 任务路由（点“运行任务”时先判定，日志里记“V5 路由”）

| 输入 | 路由 | 说明 |
|---|---|---|
| 图中已有的物体，带或不带 `(ID n)`，一站或多站（含重访） | 已知目标 → V4 逐站 | 带 ID 时 ID 必须是活动物体且标签一致；不带 ID 时标签须在图中唯一，否则列出候选 ID 让你补。每站的绑定写入 V4 任务并在规划时再核对一次。 |
| 找白碗且提到桌面/承托（如本页示例） | V5 桌面搜索，最多 5 站 | 锚点由模型提出，不预选。 |
| 只说找白碗、不限定桌面（如 `Find the white bowl.`） | V5 开放搜索，最多 5 站 | 锚点为图中所有可用物体（619 原图按 corrected 10 站版审核：188 视为 179 的别名，4 块地板改标）；到站检查只能用“人工录入”。 |
| 找白碗但写了 ID | 白碗 ID → 已知目标；其他物体 ID → 拒绝 | ID 不会被并入搜索；要导航到桌子请写 `Navigate to the table (ID 179).` |
| 图中已有且唯一的白碗 | 已知目标 → V4 导航到该碗 | 到达只说明到了碗，不核验承托：若任务问承托表面，摘要写“承托关系：未核验”，源图中的 `a on b` 边仅列为未核验标注。图中有多个白碗时要求写 ID。 |
| 其他未知物体（红杯、冰箱等） | 拒绝 | V5 当前支持碗类搜索；其他类别可按图中已有物体导航。 |

### 选多个目标，或分次输入

在 **场景图与访问顺序** 点击 XY 图中的物体，或在左侧按标签、描述、ID 搜索。列表和物体描边同步选中，详情显示 ID 和描述。在重叠区域可用列表精确选择。**填入任务框**替换草稿，**追加到访问顺序**把选中目标加在草稿末尾。比如依次选按摩椅、办公椅、按摩椅，会得到三个访问，每站各需一次批准和独立到达观察。点图、选物和编辑草稿都不会派发。

第一批点 **运行任务**。上一批全部观察确认后，在同一个框输入下一批，点 **接续运行**。下一批沿用已确认的区域，并从上一批末站继续编号；每批有独立 V4 会话，每站有独立命令和审批。已提交的原文仍显示在框中时，第一次点 **追加到访问顺序** 会从新草稿开始，避免把旧站再提交一遍。若另起任务则点 **运行任务**。上一批停止或观察不确定时，接续按钮不可用；若现场机器人已被搬动，请按实际起点另起任务。

场景页下方按站显示待批准、已发待回执、等待独立观察、观察已确认或停止。HUME 的各轮桌面到达也按顺序显示；桌面是否有白碗另由本趟桌面观察记录。**导航轨迹与反馈**显示接收到的导航记录，并提供历史回放。场景物体的 XY 投影不代表机器人的运动轨迹。

## 配置与现场步骤

- **设置** 中可选导航规划方式和桌面搜索后端。Qwen 通过 `DASHSCOPE_API_KEY` 或内存中的密钥框取密钥，付费请求前弹窗确认。离线提案只替换模型回复；连接真机时，批准动作仍会派发导航。
- 搜索使用 `V5_REPO`、`V5_HUME_ROOT` 和 `V5_FAST_DOWNWARD`。机器启动器可提供 WSL 求解器路径，实际后端记入运行摘要。`FIELD_WSL_PYTHON` 可覆盖导航付费规划的解释器。
- **导航与到达确认** 中点 **只读握手**，核对定位、当前节点、站位、净空与来源，再点 **批准当前 V4 节点（单发）**。每个节点单独批准。收到关联终态后录入实际观察到的区域和物体 ID，点 **提交观察**，或选 **不确定 / 停止**。
- 搜索到达候选桌面后会切到 **桌面观察**。按本趟所见选择白碗在桌面上、完整查看无白碗或不确定，点 **提交桌面观察**。可附证据文件。阴性和不确定均记录，最多提案五轮。只有本趟确认看到桌面支撑白碗，才报告该桌的场景 ID。

## 3. 停止与边界

- 导航失败 / unknown / 断线：本轮 V4 停止，HUME 不判真假、不再提案，记录后停下。
- 模型无效回答、解析失败、缺依赖：`status=error`，与“没找到”分开。
- “停止 HUME 搜索”不是急停；已发送运动按现场流程处理。搜索期间不能切换场景、不能另起 V4/legacy、G1 页不能单独发送。
- 已知：既有抓碗图与倒杯视频是**粉碗**，不能当白碗正证据。
- 找到后只写 `verified_delta.json`（新实例 + `a on b`，来源 = 人工观察，无几何），不改源场景文件；未实现“最后再导航到碗”。

## 4. 输出

**导航轨迹与反馈** 按本次场景累积各站的请求、阶段、剩余距离、到达核验和桌面观察。候选站位显示为 P，已发送的目标显示为 G。蓝色实测轨迹来自导航回报的位姿；没有位姿消息时不会补线。各请求按自己的编号分段，重访同一物体也保留独立记录。

导航归档位于 `outputs/real_scene_runs/navigation_view_*`，每批 V4 的 `visualization.json` 指向所属归档。点击 **回放日志 / 轨迹 NPZ** 可查看保存的导航事件、轨迹数据或现场的 `g1_619_calls.jsonl`；点击 **实时观察** 返回本轮。回放不会派发指令。

`outputs/real_scene_runs/field_hume_<时间>_<编号>/`：`summary.json`、`hypothesis-NN/{hypothesis.json, domain.pddl, problem.pddl, v4_round.json, awaiting_surface_observation.json, surface_observation.json, feedback.json}`、`model_calls/`（请求/响应审计，无密钥）。每轮 V4 在各自 `field_ui_*` 目录。

## CORAL 单拍与千问判读

打开原 619 客户端，在「桌面观察」点「CORAL 单拍测试」。人工模式也可用，无需导航握手、站位表或 8765 宿主。现场相机主机须已运行 CORAL RealSense 服务，默认地址为 `tcp://192.168.123.164:5558`。单拍窗口内可改地址后点「重新单拍」。要同时更改正式适配器的地址，在启动前设置 `V5_CORAL_ENDPOINT`。客户端 Python 需要 Pillow 和 pyzmq。

窗口显示彩色图、帧号变化和服务端帧龄。点击「发送这张图给千问判读」后才会把当前照片发送至百炼北京，使用设置页密钥和窗口内选的多模态模型（只影响单拍，不改任务的桌检模型），判断画面中的桌面上是否有碗。每张照片只判读一次，再判读需重新单拍。每次单拍单独保存在 `outputs/real_scene_runs/coral_*/`，含 `color.jpg`、`capture.json` 和成功判读后的 `vision.json`。单拍不发导航，不参与任务核验。

在「自动桌面检查」下可选 `embodied_pipeline.ui.coral_observe:create_site`。使用同一份 `V5_TABLE_STATIONS` 标定站位，触发方式为 `arrived`。收到到达回执后先读基准帧，等过服务端 250 ms 缓存时限，要求同设备、同会话的帧号和设备时间戳都递增。服务端帧龄以主机收帧为基准。现有 CORAL 协议缺少独立站位、曝光时间与桌面对应证据，模型意见记录在 `unverified_image_reading`，HUME 将该次核验记为未决。该轮结束后，HUME 状态栏和日志显示“相机图像判读（仅供参考，未核验站位/拍摄时刻）”；取图失败或超时（只读取图，按未决处理，不当作停止未确认）则显示失败原因。

离线回归（本机回环 ZMQ 模拟服务，不连相机）：`python -B -m unittest embodied_pipeline.tests.test_coral_observe_offline -v`。

## 自动桌面检查（table-target-verify.v0）

在「桌面观察」页将「到站检查方式」选为「自动桌面检查」，再从左侧任务框运行「请导航到候选桌面附近，逐张检查白碗在哪张桌上。看到白碗后，报告它所在的桌面。」此示例核验白色。要接受任意颜色，请输入“请看看哪张桌上有碗”。普通运行时逐站批准，网线区直发沿用本次任务授权。默认用同一导航请求的 `arrived` 终态触发一次 `observe`，重复终态不重发，拒绝或失败不采图。自动检查不需要点击提交到达或桌面观察。人工模式仍可单独选择。

619 的默认采图适配器是 `embodied_pipeline.ui.unitree_observe:create_site`。它沿用 Agent 宿主的 `state.unitree.observe({})`。其他现场工厂仍可通过输入框或 `V5_TABLE_SITE_ADAPTER` 选择。

**宿主接入**。把 `tools/619_livebev/v5_observe_route.py` 放入已有 619 Agent 宿主的 Python 导入路径。创建 workbench 前配置其原有的 `PRIMITIVE_DESKTOP_TOKEN`，在 `workbench = create_app(...)` 之后、启动服务之前执行 `from v5_observe_route import install; install(workbench)`。这给同一个宿主增加专用的 `POST /api/v5/observe`，从已注册机器人调用 observe，JPEG 仍走原来的资源 GET。现场机器只需这一段宿主接入。客户端通过到宿主 8765 的 SSH 本地转发访问服务，默认连接 Windows 的 127.0.0.1:8765，转发到其他本地端口时设 `V5_OBSERVE_LOCAL_PORT`。客户端进程使用同一个宿主令牌。

**站位**。客户端环境变量 `V5_TABLE_STATIONS` 指向 UTF-8 JSON 列表，每条为现场已核对的桌面观察位，包含 `scene_sha256`、整数 `anchor_id`、宿主实际 `robot_id`、`map_version`、`viewpoint_id`、`view_description`、`expected_pose_xy_yaw` 和 `pose_tolerance_xy_yaw`（米、米、弧度）。只有已验证整桌可见的视点才填 `full_coverage_preverified: true`。失败回执里的末端位姿不适合作为标定值。

**旧版回件**。到站后，客户端核对调用 ID、头部 JPEG 的资源 ID 和摘要，调用所选视觉模型，将单图判读写入 `verdict.json` 的 `unverified_image_reading`。旧回件缺少采集时间和独立观察位证据时，此次核验记为 uncertain。若现场可提供增强元数据，在该头部 JPEG 引用的 `metadata.v5_table_evidence` 附本次 request_id、capture_request_id、anchor_id、viewpoint_id 和现场产生的取证字段（见 table_inspection.py）。模型意见和主机请求顺序均无法证明旧帧的拍摄时刻。

「视觉判读」默认使用本机 VLM。填写本机的模型 ID、端口（默认 8000），或使用 `V5_TABLE_VISION_MODEL`、`V5_TABLE_VISION_PORT`。本机模式将图片发给 127.0.0.1 的 OpenAI 兼容服务。

也可选择「在线千问（百炼北京）」，在「设置」填写北京地域的 Qwen 密钥，或启动前设置 `DASHSCOPE_API_KEY`。「使用 HUME 提案模型」沿用当前提案模型 ID，也可单独指定支持图片输入的百炼模型，例如 `qwen3.7-plus`。在线模式在到站采图并通过证据检查后，将该张 JPEG、目标与观察点描述发给阿里云百炼，按调用计费；补拍会再次调用。此模式无需本地视觉端口。配置检查只核对适配器、模型名称和密钥是否已填写。

也可在「桌面观察 → 自动桌面检查」直接填写适配器、模型 ID 和端口，对本次客户端会话生效。点「检查桌检配置」会加载适配器并查询本机服务的模型列表。到站后的实拍新帧和识别效果需用现场回件验证。任务和澄清回复均在左侧「任务对话」输入，拖动中间分隔条可调整宽度。

现场适配器只读，复用唯一设备宿主。接口见 [table_inspection.py](table_inspection.py)，可运行的离线样例在 [test_table_inspection.py](../tests/test_table_inspection.py)。

| 调用 | 现场适配器应提供的数据 |
|---|---|
| `station(scene_sha256, table_id)` | 此场景、机器人、地图版本和桌面对应的已标定视点、画面特征、停靠位姿和各轴容差，以及全桌覆盖是否预验证。 |
| `settled(request, timeout=10)`（仅兼容模式 `V5_TABLE_CAPTURE_TRIGGER=settled` 需要） | 与同次导航和目标身份对应的独立停稳回执、实测位姿、区域和实测临近物体 ID。客户端比对标定站位及本次批准的坐标，沿用 V4 独立到达核验。 |
| `capture(request, timeout=10)` | 返回 `(metadata, jpeg_bytes)`。绑定本次采图及本站 IDs，带 call/resource ID、SHA-256、帧序号和作用域、曝光或收帧时间与来源，以及 Provider 证明的清缓冲和停稳后新帧。默认触发请求携带 `capture_trigger=arrived`、`received_arrived_mono_s`、`physical_stop_confirmed=null`。采图不等待停稳回执。要继续到达与桌面核验，现场适配器须提供与该次图像关联的独立站位证据（`final_pose_xy_yaw`、`region_id`、`near_object_ids`、`independent_of_executor`），以及当前画面与桌面的唯一对应和实际覆盖。只有历史格式 JPEG 时保留可关联图像，报告未决。各操作须在超时内结束；取消状态不明时返回 `stop_unconfirmed` 或抛出 `StopUnconfirmed`。 |

自动核验结合 JPEG 判读与现场证据。确认白碗受该桌支撑可返回 present；只有经验证的完整桌面清晰可辨且无白碗才能返回 absent。其余保留 uncertain。经核验到站、已获取合格图像，但仍无法判断本桌时，客户端依次从同一张桌的已验证备用观察点中选一个新位置。每个位置都在导航页回填新的 X/Y/yaw，需要重新核对、批准、发送并收到本趟到达回执才拍。初拍与补拍合计每桌最多 3 次；整条自动搜索最多检查 5 个观察点，同桌换点补拍也占一站。多个观察点的位置容差在 XY 上须分开，不能只换朝向。没有备用点则记录本桌未知；导航拒绝或移动失败则停止，不重发。已查空直接反馈 HUME 换桌。到预算仍未确认则返回搜索未决。成功只确认桌面命题，不新增 3D 物体或抓取目标。

每个 `hypothesis-NN/inspection-MM/` 保存请求、回件、可用 JPEG、原始视觉模型输出与 verdict；每桌最终结论和反馈仍可在同轮的 `surface_observation.json`、`feedback.json` 查看。每个 V4 节点另有 `sent.json` 和 `terminal.json`；兼容模式另存 `settled.json`。默认触发模式的第一次采图存于同轮 `inspection-01`。历史吊架采图日志缺失停稳后新帧证明，不能作为当前实机搜索的阳性或阴性证据。

现场站位表可在 `station(scene_sha256, table_id)` 返回值中添加按优先顺序排列的 `alternate_stations`。每项显式填写同一 `anchor_id / robot_id / map_version / scene_sha256`、唯一 `viewpoint_id`、`view_description`、`expected_pose_xy_yaw`（米、弧度）、`pose_tolerance_xy_yaw`、`full_coverage_preverified`，以及验证档位 `validation=navigation_validated` 或 `operation_validated`。只选当前地图和机器人匹配的已验证点，审批时再次检查静态栅格与站位。离线样例的站位只用于测试。补拍的导航记录及图像在同一假设的 `view-02/`、`view-03/`，各有独立导航请求 ID。

## 5. 离线测试

```
set V5_REPO=...  &  set V5_HUME_ROOT=...
python -B -m unittest embodied_pipeline.tests.test_hume_field_offline -v
python -B -m unittest embodied_pipeline.tests.test_v5_task_route_offline -v
```

未设置两个变量时集成用例 skip（缺证据，不是已通过）。
