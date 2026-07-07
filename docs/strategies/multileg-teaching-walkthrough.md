# 多腿 Morpho + Native 套利:从头到尾逐字段讲解(教学版)

目标:看完这份后,你能对着别人把**每一步、每一个合约参数、每一段 calldata 的每个字段**讲清楚。
以 **AN 方向(stable-borrow:锁 Native 卖 WETH,再去 OKX 便宜买 WETH)** 为主线,其它方向在最后对照。

> 一句话心智模型:**先用可 hold 的零滑点 Native firm-quote 把"难定价的那条腿"锁死,再把剩下的变成"对着固定靶子,单边把成本压到最低"的确定性问题;全程包在一笔 Morpho 免费闪电贷里原子完成,链上 gate 保证赚不到就 revert(miss 不亏)。**

---

## 0. 出场角色与地址

| 角色 | 地址 | 作用 |
|---|---|---|
| 我们的套利合约 `MultiLegMorphoNativeArb` | 部署后得到 | 唯一持有/动用资金的合约,执行 RouteStep[] |
| Morpho Blue | `0xBBBB…FFCb` | 提供**免费**闪电贷,callback 后用 `transferFrom` 把本金拉回 |
| OKX DexAggregator(call target) | `0x5E1f…48cC` | swap 的 `tx.to`,真正执行兑换的合约 |
| OKX TokenApprove(approval spender) | `0x40aA…cD7f` | **授权对象**,经常 ≠ call target(关键坑) |
| Native Router(firm-quote target) | 从 firm-quote 响应里拿 | 执行已签名的 RFQ 订单(零滑点) |
| 代币 | USDC `0xA0b8…eB48`、USDT `0xdAC1…1ec7`、DAI `0x6B17…1d0F`、WETH `0xC02a…6Cc2` | |

---

## 1. 整笔套利的生命周期(先鸟瞰)

**链下(executor/detector 做的事)**

1. 选方向 + size(例:AN,N = 50 WETH)。
2. **锁 Native**:问 firm-quote「卖 N WETH 能拿多少 stable」,得到锁定的 `M`、以及一段**已签名、零滑点**的 Native calldata(`target/data/value`)。taker 必须填**合约地址**。
3. **算预算**:`acquisition_budget = M − gas − margin/(1−bribe_share)`(见第 6 节)。
4. **取 OKX 采购 calldata**:让 OKX 用 ≤ budget 的 stable 去买 WETH,要求买到的 `W ≥ N`。拿回 `tx.to / tx.data / tx.value / approveContract`。
5. **拼 ExecuteParams**:flash(stable, budget) + RouteStep[OKX 买, Native 卖] + BalanceCheck + builder payment + requiredTarget=Native。
6. **eth_call** 主网/fork 模拟整笔。把 `gas+bribe+margin` 塞进 `minProfitDelta`,于是 **eth_call 过 = 净赚**。
7. **私有提交**(Flashbots/builder bundle,不走公共内存池),持有窗口内可对多个 block 重试。

**链上(合约 `executeArb` 一笔原子交易里发生的事)**

```
executeArb(p)                              ← 只有 owner/authorized executor 能调
  ├─ 检查: 未暂停 / 未过期 / bribe ≤ cap / requiredTarget 在 steps 里 / 数组长度匹配
  ├─ 快照 startBalances(若 useStartBalance)
  ├─ morpho.flashLoan(USDT, budget, abi.encode(p, startBalances))
  │     └─ onMorphoFlashLoan(assets, data):   ← 只有 Morpho 能回调,且必须在执行中
  │           ├─ step0: approve(USDT→OKX approve 合约, budget) → call(OKX) → approve 归 0
  │           │          OKX 把 USDT 换成 W WETH 进合约
  │           ├─ step1: approve(WETH→Native router, N) → call(Native, 已签名 calldata) → 归 0
  │           │          Native 收 N WETH,吐 M USDT 进合约
  │           ├─ approve(USDT→Morpho, assets)             ← 让 Morpho 待会儿能拉回本金
  │           └─ 余额/利润 gate: 每个 token 的 final ≥ start + minProfitDelta + (该 token 是 flashToken 则 + 本金)
  │     (callback 返回后)Morpho 用 transferFrom 拉回 budget 本金,拉不回就整笔 revert
  ├─ _payBuilder(recipient 或 block.coinbase, builderPaymentWei)   ← 偿还之后才付,绝不用借来的钱
  ├─ _sweep: 把 USDC/USDT/DAI/WETH/ETH 余额全扫给 profitReceiver(工作资金+利润一起回家)
  └─ emit RouteExecuted
```

**关键时序点**:利润 gate 在 callback **内**跑(此时借来的本金还在手上),builder payment 和 sweep 在 flashLoan **返回之后**跑(本金已被拉走)。所以 flashToken 的最小余额要把"待会儿要被拉走的本金"算进去——这正是 `+ flashRepayIfSameToken` 的由来。

---

## 2. `ExecuteParams` 每个字段讲清楚

```solidity
struct ExecuteParams {
    address flashToken;          // 闪电贷借的币。AN=USDT;AR=WETH;0 amount 则不借
    uint256 flashAmount;         // 借多少(raw)。=0 进"纯工作资金模式",不借不还
    RouteStep[] steps;           // 有序的腿,逐条 CALL
    BalanceCheck check;          // 收尾的利润 gate + sweep 清单
    address builderRecipient;    // 直付 builder 的地址;填 0 → block.coinbase
    uint256 builderPaymentWei;   // 实际付给 builder 的 ETH
    uint256 maxBuilderPaymentWei;// 硬上限;builderPaymentWei 必须 ≤ 它,否则 revert
    uint256 deadline;            // unix 过期(0=不限)。MEV 里一般给 60~120s
    address requiredTarget;      // 必须出现在 steps 里的 target(=Native router),0=关闭
}
```

- **flashToken / flashAmount**:AN 借 USDT(去买 WETH),AR 借 WETH(去卖)。借的币和"最后要还的币"是同一种,Morpho 零费,还多少=借多少。
- **requiredTarget**:轻量链上守卫,强制"这笔必须真的调用了 Native router"。注意它只校验**出现**,不校验金额——金额由 BalanceCheck 兜底。

---

## 3. `RouteStep` 每个字段讲清楚(这是 calldata 的容器)

```solidity
struct RouteStep {
    address target;          // 要 CALL 的合约(必须在 allowedTarget 白名单)
    uint256 value;           // 随调用发送的 ETH(OKX/Native 一般 0)
    bytes   callData;        // 给 target 的完整 calldata(见第 5 节逐字段)
    address approveToken;    // 调用前要授权的币(0=不授权)
    address approveSpender;  // 授权给谁(必须在 allowedSpender 白名单)
    uint256 approveAmount;   // 精确授权额,调用后**自动归 0**
    bytes32 descriptionHash; // 仅审计/日志用,链上不影响逻辑
}
```

合约执行每条 step 的动作(`_runStepsMem`):

1. `_validateStep`:`target` 必须白名单;若 `approveToken≠0` 则该 token 与 `approveSpender` 都必须白名单;若开了 selector 检查,calldata 前 4 字节也要白名单。
2. `_safeApprove(approveToken, approveSpender, approveAmount)`:**先 approve 0 再 approve 额度**(兼容 USDT 这种"非零→非零"会 revert 的币)。
3. `target.call{value}(callData)`,失败 → `StepCallFailed(i, ret)` 整笔回滚。
4. 调用后 `_safeApprove(...,0)` 把授权清零(绝不留下对外部合约的残留额度)。

> **为什么 approveSpender 单列一个字段?** 因为 OKX 的"授权对象"(TokenApprove `0x40aA…`)和"调用对象"(DexAggregator `0x5E1f…`)是**两个不同地址**。老的聚合器合约只支持 spender==target,所以遇到 OKX 这种就只能放弃;这个新合约把 spender 拆出来,才吃得下 OKX。

---

## 4. `BalanceCheck` 每个字段 + 利润数学

```solidity
struct BalanceCheck {
    address[] tokens;           // 要校验最终余额的币(ERC20 要白名单;address(0)=原生 ETH)
    uint256[] minFinalBalance;  // 每个 token 的"绝对下限"
    address   profitReceiver;   // sweep 收款人(通常是你的金库/owner)
    address[] sweepTokens;      // 收尾要扫走的币清单(address(0) 连 ETH 一起扫)
    uint256[] minProfitDelta;   // 每个 token 相对"开始余额"的最小增量(useStartBalance=true 时)
    bool      useStartBalance;  // true=用基线模式(推荐)
}
```

链上每个 token 的真实门槛(`_minimumBalance`):

```
minimum = minFinalBalance[i]
if useStartBalance:
    baseline = startBalances[i] + minProfitDelta[i]
    if token == flashToken: baseline += flashAmount   // 本金待会儿要被 Morpho 拉走
    minimum = max(minimum, baseline)
要求: balanceOf(token) >= minimum,否则 BalanceCheckFailed 整笔回滚
```

**为什么基线模式更安全**:它不依赖你手算一个绝对数,而是"结束时必须比开始时多出 `minProfitDelta`(再加上要还的本金)"。这天然保护了**预注入的工作资金**——你不会因为算错绝对值而把本金当利润扫走。

**把成本塞进 `minProfitDelta` 是精髓**:令 `minProfitDelta(USDT) = gas + 计划bribe + margin`(都折成 USDT)。这样合约 gate 直接变成"净利润底线",于是 **eth_call 过 == 扣完 gas 和 bribe 还净赚**,链下不用再补算。

**sweep**:收尾把 `sweepTokens` 里每个币的**全部余额**转给 `profitReceiver`——工作资金 + 利润 + 任何零头(比如 AN 里多买的 `W−N` WETH)一起回家。这就是"multi-token profit basket"。

---

## 5. 三段 calldata 逐字段(OKX / Native / 备用 PSM、UniV3)

### 5.1 OKX 采购腿(AN 的买 WETH)

executor 不自己拼 OKX 的内部 calldata,而是**直接用 OKX `/api/v6/dex/aggregator/swap` 返回的可执行 calldata**(`AggregatorBuilder` 透传)。

**请求参数(`feeds/okx_client.py` 的 `_params`)逐个讲:**

| 参数 | 值 | 含义 / 为什么 |
|---|---|---|
| `chainIndex` | `1` | 链 = 以太坊主网 |
| `swapMode` | `exactIn` | 固定**投入**额,求最大产出(我们有固定预算) |
| `amount` | budget(raw) | 投入的 stable 数量 |
| `fromTokenAddress`/`toTokenAddress` | USDT / WETH | 卖谁买谁 |
| `userWalletAddress` | **合约地址** | calldata 会按这个地址收发资金;**必须是套利合约**,否则 WETH 不会落到合约里 |
| `slippagePercent` | 由 bps 换算 | 采购腿仍会滑点的保护;Native 腿才是零滑点 |
| `approveTransaction`+`approveAmount` | `true`+amount | 让响应里带上"授权对象"信息 |
| `disableRFQ` | 保守模式 `true`; 当前 RFQ 实验为 `false` | `true` 时只走更可复现的链上聚合路径; `false` 时允许 OKX RFQ/off-chain maker 报价,扩大流动性来源 |
| `excludePoolAddresses` | Native 相关池 | **把 Native 从 OKX 路由里排除**,保证 Native 只作为我们显式锁定的那条腿,不被 OKX 偷偷吃掉 |
| `excludeDexIds` | 可选 | 进一步排除某些 DEX |

**响应里我们用到的字段(`_swap_from_response`):**

| 字段 | 落到 RouteStep 的哪 | 含义 |
|---|---|---|
| `tx.to` | `target` | swap 调用对象(OKX DexAggregator) |
| `tx.data` | `callData` | 真正的 swap calldata(OKX 内部已编码好多跳路由) |
| `tx.value` | `value` | 随调用发的 ETH(stable→WETH 一般 0) |
| `signatureData[].approveContract`(或默认 `0x40aA…`) | `approveSpender` | **授权对象**,常 ≠ `tx.to` |
| `routerResult.toTokenAmount` | 估算产出 W | 用来判断 `W ≥ N` 和算滑点后 minOut |
| `routerResult.estimateGasFee` | 估 gas | 进 gas 模型 |

**鉴权**(`_headers`):OKX 用 `OK-ACCESS-KEY/SIGN/TIMESTAMP/PASSPHRASE`(+可选 `OK-ACCESS-PROJECT`),SIGN = HMAC-SHA256(`timestamp+method+requestPath+body`) 再 base64。这是 OKX Web3 API 的标准签名,讲的时候强调:**key/secret/passphrase 是私密的,绝不进 calldata、不进日志**。

> 坑点总结:保守模式下 `disableRFQ=true` 更容易复现; 当前实验改为 `disableRFQ=false` 是为了测试 OKX RFQ 是否改善价格。无论 RFQ 是否开启,`excludePoolAddresses=Native` 都必须保留,否则 OKX 可能内部就把 Native 用掉,导致你"显式锁的 Native 腿"和"OKX 内部又用了一次 Native"撞车,既不可控也可能超库存。

### 5.2 Native 卖出腿(AN 的锁定腿,零滑点)

来自 Native `/firm-quote`(`feeds/native_rfq.py` 的 `get_firm_quote`),`NativeFirmQuoteBuilder` 把它透传成一条 step:

| firm-quote 响应 | 落到 RouteStep | 含义 |
|---|---|---|
| `txRequest.target` | `target`(也是 `requiredTarget`) | Native Router 地址 |
| `txRequest.calldata` | `callData` | **已签名的 RFQ 订单**:固定 amountIn=N、固定 amountOut=M、绑定 taker、带 deadline |
| `txRequest.value` | `value` | 通常 0 |
| 我们设 | `approveToken=WETH, approveSpender=target, approveAmount=N` | 卖 WETH 前授权 Native router 拉走 N 个 WETH |
| `orders[0].deadlineTimestamp` | (链下用) | 报价有效期;新 key 可 hold,过期前可多块重试 |

关键性质:**amountIn/amountOut 是签名锁定的常数,零滑点**。所以采购腿必须买到 **≥ N** 个 WETH(`minOut_WETH ≥ N`),否则这条固定数量单会 revert;多买的进 basket。taker 必须 = 合约地址,否则订单不认。

### 5.3 备用腿字段(研究/shadow 路径,顺带掌握)

- **LitePSM**(USDC↔DAI 1:1):`sellGem(usr=合约, gemAmt=USDC量)` → DAI;`buyGem(usr=合约, gemAmt=想要的USDC量)` → 花 DAI。`approveSpender = LitePSM` 自己,sellGem 授权 USDC、buyGem 授权 DAI。tin/tout 多为 0,但应链上读 `tin()/tout()` 确认。
- **Uniswap V3** `exactInputSingle((tokenIn,tokenOut,fee,recipient=合约,deadline,amountIn,amountOutMinimum,sqrtPriceLimitX96=0))`:`fee` 选最优档(100/500/3000),`amountOutMinimum = 报价×(1−滑点)`,`approveSpender = SwapRouter`。

---

## 6. 经济学:gas / bribe / margin / 预算如何算

**净利润恒等式**(AN,利润记在 stable):
```
净利 = M(锁定) − 采购花费 − gas总成本 − bribe
```
- **gas 总成本** = `effectiveGasPrice × gasUsed`(含被销毁的 baseFee 部分;baseFee 不进 builder,但仍是你的支出)。
- **bribe** = 直接转给 builder/coinbase 的 ETH(参考 tx 给 Titan 0.0818 ETH);priority fee 这类交易 ≈ 0,实付 tip = `(effectiveGasPrice − baseFee) × gasUsed`。
- **bribe 是后费边际的一个 share**:`bribe = bribe_share × postGasEdge`。

detector 反推采购预算(`_template_an_candidates`):
```
required_post_gas_edge = margin / (1 − bribe_share)      # 预留这么多后费边际,
                                                          # 付完 bribe 后还能剩 margin
acquisition_budget = M − gas − required_post_gas_edge
要求 OKX 用 ≤ budget 买到 W ≥ N
```
直觉:你要在付 bribe 之前先留够 `margin/(1−share)` 的后费边际,这样 builder 拿走 share 后你手里仍有 `margin` 的安全利润。默认 `margin=5 USDT, bribe_share=0.5` → 预留 10 USDT 后费边际。

---

## 7. 每一层的安全 gate(讲给别人时这是"为什么不会被薅")

1. **谁能调**:`onlyAuthorized`(owner 或白名单 executor)。
2. **回调真伪**:`onMorphoFlashLoan` 要求 `msg.sender==Morpho` 且 `_inExecution`(防止有人直接拿合约当回调对象)。
3. **白名单三件套**:target / token / spender 都必须预先 allowlist;可选 selector 白名单。**任意外部地址都进不来**。
4. **授权安全**:精确额度 + 调用后归零 + 先归零再设(USDT 安全)。
5. **无 delegatecall**:只用普通 CALL,外部合约改不了我们的存储。
6. **必还闪电贷**:Morpho 回调后 `transferFrom` 拉本金,approve 不够/余额不足 → 整笔 revert。
7. **利润 gate**:`final ≥ start + minProfitDelta + 本金`,达不到 → revert。
8. **builder 上限**:`builderPaymentWei ≤ maxBuilderPaymentWei`,且付款在偿还之后(不动借来的钱)。
9. **requiredTarget**:强制 Native 腿确实存在。
10. **私有提交**:走 Flashbots/builder,不进公共内存池;状态变了就在块里 revert → **miss 不是 loss**(私有 relay 下 revert 不上链、只损失什么都不发生)。

---

## 8. 三个方向对照(同一套合约,不同 flashToken / 锁定腿)

| | 锁定腿(Native,零滑点) | 可变腿(优化) | flashToken | 利润记在 |
|---|---|---|---|---|
| **AN**(stable-borrow) | 卖 N WETH → M stable(定) | OKX 买 ≥N WETH,**成本最小** | stable(USDT) | stable |
| **AR**(WETH-borrow) | 买回 ≥N WETH 花 P stable(定) | OKX 卖 N WETH → stable,**收入最大** | WETH | 通常 USDT(故按 `profit_basket_usdc` 选最优正利润 token 来 gate) |
| **A/B**(老 shadow) | Native 估价用 orderbook,calldata executor 再取 | Uni/PSM/DAI 多变体 | USDC | USDC |

AR 的额外硬约束:Native 买回的 WETH 必须 **≥ Morpho 要还的 WETH 本金**,否则 candidate 直接拒。

---

## 9. 事后在 Etherscan 怎么核对(闭环)

- **bribe**:看 Internal Transactions 里转给 builder/coinbase 的那笔 ETH。
- **实付 priority fee**:`(effectiveGasPrice − baseFee) × gasUsed`(别用你设的 maxPriorityFee);MEV 私有提交里通常 = 0。
- **gas 总支出**:`effectiveGasPrice × gasUsed`。
- **每条腿**:Token Transfers 里应能看到 `USDT→OKX→WETH→合约`、`WETH→Native→USDT→合约`,以及最后 sweep 到 profitReceiver。
- 本地证据优先(logs/JSONL/EXPERIMENT_LOG),链上 trace 次之,这是 AGENTS.md 的证据顺序。

---

## 10. 一句话收尾(讲给别人时的电梯版)

> 借一笔免费的 Morpho 闪电贷,先用可 hold 的零滑点 Native firm-quote 把出口价锁死,再让 OKX 在排除 Native 的前提下把另一侧成本压到最低;OKX 可在保守模式关 RFQ,也可在当前实验模式开 RFQ 扩大 maker 流动性。把 gas+bribe+安全边际全塞进合约的基线利润 gate,eth_call 过就等于净赚;然后只走私有 builder 通道提交,状态一变就在块里 revert,最坏是错过、不会亏;成功了就把所有币一把 sweep 回金库。
