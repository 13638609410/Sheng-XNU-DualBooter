# AppleKeyStore per-user keybag 状态语义实现记录

- 日期：2026-12-27
- 分支：`keybag`（基于 `touchid` 的 `c46cc76`）
- 设备：Xiaomi Pad 6S Pro（`sheng` / SM8550），macOS 27.3（26C5035r）
- 状态：**内核/宿主逻辑与测试已实现；尚未真机编译刷入验证 LocalAuthentication / loginwindow / keychain 兼容性**

## 1. 背景

此前 macOS 上为了让 `LocalAuthentication` 通过 PAM/OpenDirectory 验证登录密码，同时不阻塞 `dasd`/`ProactiveSupport` 对 `-6`（system keychain）的 Class C 查询，驱动对 per-user bag handle（`< -3` 且不等于 `-6`）在 selector `17/31/35/139/142` 上统一返回 `kIOReturnNotFound`（`0xe00002f0`）。

原来的 `perUserNotFoundEnabled()` 同时承担了两个职责：
1. 是否启用 per-user keybag 语义；
2. 是否对 per-user 查询返回 NotFound 的兼容 workaround。

导致现象是：`aks-user-notfound=0` 虽然关闭了 NotFound，但 `passcodeUid()` 也退化为把 `-uid`/`-3` 全部映射到共享设备 keybag，无法真正验证 per-user 状态语义。

## 2. 本次实现

### 2.1 解耦两个开关

- 新增 `perUserKeybagEnabled()`：
  - macOS 默认启用；
  - iPadOS/iOS 默认关闭（这些平台维持 slot version 1）；
  - 可由 weak `native_aks_per_user_enabled()` hook 覆盖。
- Board 侧 `KeyStoreProbe.cpp` 新增 `native_aks_per_user_enabled()`：
  - macOS 默认 `1`，其他平台默认 `0`；
  - 支持启动参数 `aks-per-user=0|1` 覆盖。
- `perUserNotFoundEnabled()` 保留原语义（默认 macOS 为 1，`aks-user-notfound=0` 关闭），但**只控制状态查询的 NotFound workaround**，不再决定用户是否存在。

新增启动参数/说明：
- `aks-user-notfound=0`：关闭 macOS per-user 状态查询的 NotFound，返回真实 per-user 状态；
- `aks-per-user=0|1`：单独控制 per-user keybag 支持是否启用（默认按平台）；
- 现有 `aks-keybag=1`、`aks-screen-lock=`、`aks-refkey=` 等语义不变。

### 2.2 句柄到用户映射

`passcodeUid()` 修正为：
- `-uid`（`<= -501`）→ 用户 `uid`；
- `-3`（及其它未知负会话句柄）→ `native_aks_caller_uid()` 返回的 uid（仅当 `uid >= 501`），否则回退共享/设备 bag；
- `-6`、`-2`、`-1`、`0`、正数 → 共享/设备 bag，不再错误地通过 caller uid 映射为用户 bag。

新增 `bagIsUserScoped()` 判断一个查询/操作是否应按用户状态处理。

### 2.3 按用户运行时锁定状态

`NativeKeyStoreKeybag.h` 中每个 `PasscodeEntry` 增加运行时字段（不落盘）：
- `unlockedNow`：本次启动中该 entry 是否已解锁；
- `everUnlocked`：本次启动中是否至少解锁过一次。

状态语义：
- `unlockWithPrepared(uid)` 只标记匹配/对应用户的 entry 解锁；验证通过仍通过 `settleLocked` 在首次登录时把共享 passcode 复制为该用户自己的 entry；
- `lockUser(uid)` 只锁定该用户对应的 entry；当没有任何 entry 处于解锁状态时才把设备级 `locked_=true` 并擦除易失类密钥（A/P/master）；
- `lock()`（设备级锁定）清除所有 entry 的 `unlockedNow`；
- `isLocked(uid)`、`stateFlagsFor(uid)`、`lockStateFor(uid)` 提供该用户视角的锁定/状态；
- 失败计数和 backoff 继续按 entry 区分（`failedAttempts(uid)` / `blockedRemainingSec(uid)`），现在会作为 `sfa`/`sb` 出现在 selector 17/35（以及 139/142）的响应中；
- `unlockWithBioMaster()` 没有 uid 入参，保持旧行为：解锁设备 bag 并标记所有 entry（随后由 30 秒 BioUnlock token 覆盖 `sls=7` 与 token 位）。

### 2.4 Selector 行为

关闭 NotFound workaround 后（`aks-user-notfound=0`）：

- selector `7`（lock state）：按句柄解析用户/设备状态 flags；
- selector `17` / `35`（device/extended state）：返回该用户的 `ss`、`sls`、`sfa`、`sb`；设备句柄仍返回全局状态；
- selector `31`（configuration）：per-user 句柄正常返回共享 keybag UUID 与 `gp=0` 配置；
- selector `139` / `142`（internal state）：返回该用户视角的 `ss/sls/sfa/sb`；
- selector `8` / `32`（lock device）：只有显式 per-user 句柄（`-uid`）走 `lockUser(uid)`；session/device/system 句柄（包括 `-3`、`-6`）走全局 `lock()`。`loginwindow` 进程以用户 uid 501 运行但仍用 `-3` 句柄，因此锁屏时会锁定全部 entry、`native_aks_query_keybag_state()` 返回 `locked=true`，供 ButtonProbe 锁屏电源键逻辑判断；空口令 selector `9` 按解析后的用户状态判断 `kIOReturnNotPermitted`；
- selector `9`（unlock）：按解析后的用户验证并只解锁该用户；
- selector `15`（change secret）：per-user 句柄修改该用户口令（支持当前/pending 旧口令，保留旧/新并行规则）；设备 handle 0 在存在用户后继续保持 `kIOReturnUnsupported`，避免误改共享口令；
- selector `42`（verify password）：按解析后的用户验证口令并计入该用户失败/backoff。

默认 macOS 仍保留 `aks-user-notfound=1`，在真机验证通过前不改变现有稳定密码解锁流程的默认行为。

## 3. 补丁与工具链

- `patches/fix-keybag/applekeystorestate-per-user-state.patch`
  - `NativeKeyStoreEvents.cpp`
  - `NativeKeyStoreKeybag.h`
  - `README.md`
  - `test_closed_boundary.py`
  - `test_keybag_crypto.py`
- `patches/fix-keybag/unixnu-sheng-aks-per-user-enabled.patch`
  - `package/KeyStoreProbe.cpp`
- `tools/apply_fix_keybag_patches.py`
- `tools/patch_unixnu_sheng.py`：
  - 在 lock-state 与 touchid 补丁（含 `applekeystorestate-bio-unlock.patch`）之后应用 core keybag 补丁；
  - 同时应用 board `KeyStoreProbe.cpp` 补丁。

## 4. 宿主测试结果

在 `out/local-work/UniXNU/drivers/AppleKeyStoreState` 及干净上游 + 三份补丁（lock-state → bio-unlock → per-user-state）上均通过：

- `python3 test_closed_boundary.py`
- `python3 test_keybag_crypto.py`（含新增 per-user 状态/锁定/失败计数/backoff/selector 15/42/17/35/7/31/139/142 场景与 `aks-user-notfound=0` 模式）
- `python3 tests/test_automation.py`（24 项通过）
- 补丁顺序应用检查通过：`applekeystorestate-pr11.patch` + `applekeystorestate-bio-unlock.patch` + `applekeystorestate-per-user-state.patch`；board 侧 `unixnu-sheng-aks-caller-uid.patch` + `unixnu-sheng-aks-per-user-enabled.patch`。

## 5. 待真机验证

1. 重新编译刷入包含 `keybag` 分支补丁的镜像（由用户运行桌面编译命令）。
2. 增加/临时启用启动参数 `aks-user-notfound=0`，观察：
   - 锁屏/登录界面 `LocalAuthentication`、`loginwindow`、`pam_aks`、`lastatus` 是否仍正确提示并验证密码，不跳过锁屏认证；
   - 多用户/单用户首次登录时 selector 9/42/15 的调用结果和 `-3` caller uid 映射；
   - `dasd` / `ProactiveSupport` 对 `-6` Class C 状态的查询是否正常；
   - 锁屏/解锁循环、错误密码/backoff、Touch ID bio unlock token 流程。
3. 验证稳定后再决定是否把 macOS 默认 `aks-user-notfound` 改为 0 或移除该 workaround。
