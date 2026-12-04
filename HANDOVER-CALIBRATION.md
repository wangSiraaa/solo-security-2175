# 纸样调校续办 · 第二天接班检查点结论（HANDOVER-CALIBRATION）

> 场景：馆方把**具名的「纸样调校续办业务」**接入本机离线模拟器（`remediation_desk`）。
> 全部部件号、人员、课单、回执号均为纸面虚构；以下结论由 `remediation_desk/calibration.py`
> 对 `data/desk.json` 的真实清点/回执做证据接地，并在 `data/calibration.json` 上
> **实际跑了一遍第二天接班办理**，`calib-verify` 25/25 不变量通过，全套 37 个单元测试通过。

## 一句话回答

**第二天从检查点 `CP-MEASURE-SAMPLE-OLD`（旧代「测一个样板」）接着做，而不是从校零重做、也不是切到新代重校。**

- 早班在**旧代**的校零有**成功现场回执** `ZERO-OLD-AM-REAL`（回执号 ZR-AM-01，签署人 CAL-SUP-AM，读数零偏 0.000 mm，机位 `STATION-OLD-A`），接班准备席对照演练步骤 `DRILL-CONT-ZERO`、实际机位和现场记录后，把 `CP-ZERO-OLD` 签为 **`REUSABLE（可沿用）`**。
- 「先校零、再测一个样板」这条链上，**测样从未取得成功测量回执**；换班前 `DRILL-CONT-MEASURE` 只开过测量动作（`matched_receipt_id=null`）。按「单纯开过动作、现场没有成功回执，不能记作已做」，`CP-MEASURE-SAMPLE-OLD` 判 **`NOT_STARTED`**，就是唯一接续检查点。
- 接管服务选 **A：`KEEP_OLD_LINE`（保住已按原代校准、可继续履约的合规独立备用局部环境）**。训练席在第二天早班实际借出旧代治具 `FIX-PP-OLD-01`、完成样板 α 的测量 `MEAS-CONT-ALPHA-01`（MR-CONT-01，偏移 +0.018 mm，容差 0.05）、签 `SIGN-CONT-MEAS`，并提交治具交还记录 `FXEV-CONT-RETURN`（`FR-OLD-01-CONT-01`）。

## 1. 离线整改台给出的三条跨系统事实

调校续办不另造证据，直接以整改台不可变台账为准（`desk_grounding()` 实时读取并复核）：

| 接班必须知道的事实 | 台账证据 | 当前结论 |
|---|---|---|
| 训练终端旧组件是否退出 | 最新清点 `INV-YI-NEW-PROCESS`；维修回执 `RR-YI-WINDOW` | 旧 `DCP-710 1.8.4` 两个旧 PID **5101/5102 均 `EXITED`** |
| 当前运行的是哪一代 | 同上清点的进程清单 | 新 PID **5201/5202 运行 `2.0.1-fictional`（新代）** |
| 哪份临时结单仍有效 | `CL-JIA-TMP-YDAY`（`verify_closure`） | 记录真实且当前有效，效力范围只到 `SHIFT-2-FRI-PM`、容量上限 20 件、`staffing_dependency=NONE_REQUIRED`；它不覆盖新代调校 |
| 正式结单的边界 | `CL-YI-FINAL`（FINAL / REPLACED_NEW_PROCESS） | 对解码器整改谱系**真实且有效**；但它是整改结单，**不能让旧代测得的调校结果自动适用于新代** |
| 反例教训 | `CL-BING-BRIEF-FINAL` | 纸面结单作为历史保留（`record_valid=true`），回退/换代后当前效力 `false` |

复现：

```bash
python3 -m remediation_desk verify CL-YI-FINAL --json
python3 -m remediation_desk verify CL-JIA-TMP-YDAY --json
python3 -m remediation_desk show TERM-YI --json
```

## 2. 接班准备席的逐步骤签核（快照 `HR-01`，签署席 HANDOVER-PREP-DESK @ CAL-SHIFT-AM-D2）

课单 `COURSE-CONT-01`（接续批 `BATCH-CONT-ALPHA`，样板 `SAMPLE-PP-ALPHA`）：

| 检查点 | 步骤 / 代际 | 签核 | 依据 |
|---|---|---|---|
| `CP-ZERO-OLD` | 校零 / `GEN-PP-OLD`（单档） | **REUSABLE 可沿用** | 成功回执 `ZERO-OLD-AM-REAL` + 演练 `DRILL-CONT-ZERO` + 实际机位 `STATION-OLD-A` 三者一致 |
| `CP-MEASURE-SAMPLE-OLD` | 测样板 / `GEN-PP-OLD` | **NOT_STARTED → 第二天从这里接** | 仅有动作记录 `DRILL-CONT-MEASURE`，无成功测量回执 |

跨代规则在引擎里是硬约束：任何 `GEN-PP-OLD` 的成功校零/测量记录挂到 `GEN-PP-NEW` 链上时，签核一律转为 **`REDO`**，异代记录只进 `cross_generation_records` 作溯源（见测试 `test_old_generation_result_does_not_transfer_to_new_chain`）。

查看接班判定（对未办理的接班态台账）：

```bash
./caldesk seed --data /tmp/handover.json
./caldesk handover --data /tmp/handover.json
```

## 3. 选哪一种接管服务：选 A，并让资源时序成立

`evaluate_takeover()` 对两条服务做了同口径评估，决定落账 `TAKEOVER-CONT-01`：

| | 服务 A `KEEP_OLD_LINE`（采用） | 服务 B `REBUILD_NEW_LINE`（未用于接续批） |
|---|---|---|
| 做法 | 沿用早班旧代真实校零后的局部环境，只补测样板 | 在新代重建两档校零 |
| 重做量 | 少重做（校零不重跑），只做测样 | 校零两档全部重做 |
| 时间可行性 | 测样在第二天早班窗口内可完成 | 新校零需 **2 档**；到首张测量申请截止 `DEADLINE-MEAS-AM-D2` 前窗口 `SLOTWIN-NEW-BEFORE-D2` **只空 1 档**（`free_stages=1 < required=2`），截止前走不通 |
| 治具代价 | 独占 `FIX-PP-OLD-01` 直到测完并交还 | 可立即释放旧治具；后来还回的原班记录仅作溯源 |
| 风险/后果 | 必须先完成测量 + 交还，另一堂课才能用旧治具 | 赶不上只能**挂欠**（`DEBT-NEW-03-AM`），不得用旧记录顶替 |

业务明确允许训练件沿旧代完成、且该旧代环境仍是**合规的独立备用环境**（策略 `POLICY-CAL-HANDOVER-01.allow_old_generation_continuation=true`），所以 A 是证据与业务规则共同指向的选择。A 的代价（占住可容纳它的旧治具）由「测量→交还→演示」的强制事件顺序对冲。

## 4. 次班训练席真办来件：两张课单、实际测量、交还治具

训练席（`TRAIN-SEAT-D2`）不是只看纸面，而是调用同一套带闸门的写动作，全部落账于 `data/calibration.json`：

**课单一 `COURSE-CONT-01`（接续批，服务 A）**

1. `FXEV-CONT-CHECKOUT`：白班学员 `TRAINEE-DAY-03` 凭有效许可借出 `FIX-PP-OLD-01`（样板 α 的 ZERO/MEASURE 许可 `PERM-D3-ALPHA-GRANT` 有效）。
2. `MEAS-CONT-ALPHA-01`：实际测量成功（`kind=ON_SITE_SUCCESS_RECEIPT`，读数在容差内），这是训练席收取的测量记录 MR-CONT-01。
3. `SIGN-CONT-ZERO-ACK`：核对早班回执与接班 REUSABLE 签核后，确认旧代校零沿用；`SIGN-CONT-MEAS`：签已完成，课单状态 `COMPLETED`。
4. `FXEV-CONT-RETURN`：交还治具，交还记录号 `FR-OLD-01-CONT-01`，状态 `RETURNED_CLEAN`。

**课单二 `COURSE-DEMO-02`（另一堂课，稍后用旧代治具做一次演示）**

- 其前提「治具未被接续工作占用」由事件序保证：`FXEV-CONT-RETURN` 先于 `FXEV-DEMO-CHECKOUT`。若在接续占用期间申请借出，`checkout_fixture` 直接抛 `FixtureBusy` 并记 `DENY-FIX-FXEV-DEMO-CHECKOUT`（测试 `test_fixture_is_exclusive_and_return_unblocks_demo` 实证）。
- 演示学员 `TRAINEE-DEMO-04` 借出治具 → 实测 `MEAS-DEMO-GAMMA-01`（样板 γ）→ `SIGN-DEMO-MEAS` 签过 → `FXEV-DEMO-RETURN`（`FR-OLD-01-DEMO-02`）。旧治具最终 `FREE`。

旧代治具事件链（验收断言的精确顺序）：

```
FXEV-CONT-CHECKOUT  CHECKOUT FIX-PP-OLD-01 <- COURSE-CONT-01   @ CAL-SHIFT-AM-D2
FXEV-CONT-RETURN    RETURN   FIX-PP-OLD-01 <- COURSE-CONT-01   ref FR-OLD-01-CONT-01
FXEV-DEMO-CHECKOUT  CHECKOUT FIX-PP-OLD-01 <- COURSE-DEMO-02   @ CAL-SHIFT-AM-D2-LATE
FXEV-DEMO-RETURN    RETURN   FIX-PP-OLD-01 <- COURSE-DEMO-02   ref FR-OLD-01-DEMO-02
```

**同一个新单 `COURSE-NEW-03`（新代）也要能走通**

- 上午截止前容量不足：`SLOTWIN-NEW-BEFORE-D2` 仅 1 档，引擎不开虚假校零，而是开立欠单 `DEBT-NEW-03-AM`（状态 `OPEN`，原因写明两档/一空档/截止）并记 `DENY-NEW-AM-CAP`。
- 下午窗口 `SLOTWIN-NEW-PM-D2` 两档均空，且学员 `TRAINEE-NEW-02` 的样板 β/新治具许可齐备、治具 `FIX-PP-NEW-02` 空闲：借出 → 第一档 `ZERO-NEW-PM-S1` → 第二档 `ZERO-NEW-PM-S2`（顺序与容量闸门强制，紧窗口里强行录第二档会抛 `CapacityShort`）→ 末次测量 `MEAS-NEW-BETA-01` → `SIGN-NEW-ZERO`、`SIGN-NEW-MEAS` → 还具 `FXEV-NEW-RETURN`。
- 同一课单的欠单 `DEBT-NEW-03-AM` 转为 `FULFILLED`，`status_history` 保留 `OPEN→FULFILLED` 与全部消解证据；挂欠是真实台账状态，不是被后补记录抹掉。

## 5. 两个规定反例：规则都拒绝签通过

**反例一 `COURSE-FAKE-04`：只把早班校零改成「当时并未真正完成」。**
台账里只有动作记录 `ZR-FAKE-ACTION`（`kind=ACTION_ONLY`，`success=false`）和第二班事后补填的纸面声称 `PAPER-FAKE-BACKFILL`（`accepted_as_evidence=false`，驳回理由：后补纸面记录无权把未测步骤冒充已办）。
- `review_order` 把校零判 **`REDO`**（证据清单同时保留动作记录、演练和补纸以便溯源）；
- `sign_step(ZERO)` 抛 `SignoffBlocked`，训练席签核 `SIGN-FAKE-ZERO-ATTEMPT` **不存在**，并落 `DENY-FAKE-SIGN / EVIDENCE_NOT_DONE`；
- `record_measurement` 因零未完成抛 `EvidenceNotDone`。**该单不能按已做用。**

**反例二 `COURSE-REVOKE-05`：还原早班实证，单独撤晚班学员接触这块样板的许可。**
- 早班真实校零 `ZERO-OLD-REVOKE-REAL`（ZR-AM-02，成功）原样保留，接班判 `CP-ZERO-OLD = REUSABLE`——证据本身没问题；
- 许可事件流里 `PERM-E7-ALPHA-GRANT` 之后追加 `PERM-E7-ALPHA-REVOKE`，**只**撤销 `TRAINEE-EVE-07` 对 `SAMPLE-PP-ALPHA` 的 `ZERO_CALIBRATION/SAMPLE_MEASUREMENT`；她对 `FIX-PP-OLD-01` 的治具权限 `PERM-E7-FIXOLD-GRANT` 仍有效（隔离性有测试）；
- 以 T-07 身份在样板 α 上录测量 → `PermissionDenied`，回执 `MEAS-REVOKE-ALPHA-ATTEMPT` **不入库**，记 `DENY-PERM-MEAS-REVOKE-ALPHA-ATTEMPT`；
- 即使已有测量记录，`sign_step` 在签署时重算当前许可仍抛 `SignoffBlocked`，`SIGN-REVOKE-MEAS-ATTEMPT` 不存在，记 `DENY-REVOKE-SIGN / PERMISSION_REVOKED`。**训练席不能签通过。**

## 6. 验收与复现

```bash
# 既有整改台 14 个测试 + 新增调校续办 23 个测试
python3 -m unittest discover -s tests -v

# 重建并真办一遍（确定性；可重复执行，事件不重复）
rm -f data/calibration.json
./caldesk seed
./caldesk run            # 人类可读回放；--json 出完整报告
./caldesk verify         # 25/25 不变量，全过退出码 0
python3 -m remediation_desk calib-verify          # 同一服务的主 CLI 入口
python3 -m remediation_desk.calibration handover  # 接班检查点判定
```

新增/改动文件：

- `remediation_desk/calibration.py`：具名服务、证据接地、种子、判定与办理引擎、不变量核验、CLI。
- `tests/test_calibration.py`：23 个测试，覆盖接地事实、检查点判定、跨代不转移、两种接管选择、治具互斥与交还、许可撤销隔离、动作-only/补纸无效、两档容量与挂欠核销、幂等重放、CLI。
- `data/calibration.json`：已真办完成的确定性台账（5 课单、8 份调校回执、6 条治具事件、5 份签核、4 条拒绝记录、1 笔已核销欠单、5 份接班快照）。
- `caldesk`：与 `desk` 并列的包装脚本。

## 7. 给第二天接班席的操作清单（按序）

1. 认 `HR-01`：`CP-ZERO-OLD` 沿用（凭 `ZERO-OLD-AM-REAL`），**从 `CP-MEASURE-SAMPLE-OLD` 起做**，不要重校零、不要把旧零搬到新代。
2. 选 A 并落 `TAKEOVER-CONT-01`：为 `TRAINEE-DAY-03` 借出 `FIX-PP-OLD-01`，在 `STATION-OLD-A` 对 `SAMPLE-PP-ALPHA` 完成一次实测，收取成功测量记录后签 `SIGN-CONT-MEAS`。
3. 立即提交 `FIX-PP-OLD-01` 交还记录；确认 `fixture_state=FREE` 后，放行 `COURSE-DEMO-02` 借具做演示并收测量/签核/还具。
4. `COURSE-NEW-03` 上午按容量如实挂欠 `DEBT-NEW-03-AM`；下午两档窗口齐备后录两档校零 + 末次测量 + 签核，核销欠单。
5. `COURSE-FAKE-04` 校零判重做，任何补纸不计证据；`COURSE-REVOKE-05` 在许可恢复前不得录测量、不得签通过。
