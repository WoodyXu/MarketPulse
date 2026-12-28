# MarketPulse

`MarketPulse` 是一个本地数据更新、静态网页生成和微信小程序展示仓库，当前维护重点是资本市场。北京房产数据及指标已在飞书独立维护，本仓库保留历史入口。

1. 汇总并展示 A 股市场脉搏数据，包括沪深两市成交金额、融资余额、沪深 300 点位等；
2. 将同一批资本市场数据同步至飞书多维表格，仅用于数据存储；
3. 复用相同 payload，通过微信云函数按 section 向原生小程序提供只读看板。

现有 Python 脚本和 HTML 输出仍是业务数据基线。小程序链路不会重写指标，也不会改变原有 HTML 模板、输出路径或生成行为。

## 仓库内容

- `src/security_market_pulse.py`：A 股市场脉搏数据更新与页面生成脚本
- `src/beijing_real_estate_market_pulse.py`：北京房产市场脉搏页面生成脚本
- `src/market_daily_info.py`：A 股相关数据抓取与清洗工具
- `config/consts.py`：全局配置
- `config/index_code.py`：指数代码配置
- `api/upload_payload.py`：生成、暂存并可选上传小程序 payload
- `api/cloudfunctions/getDashboardSection/`：按白名单 section 返回数据的微信云函数
- `miniprogram/`：微信原生小程序
- `docs/delivery-guide.md`：上传、部署、调试、预览和交付说明
- `docs/payload-field-contract.md`：网页与小程序共享的 payload 字段契约
- `tests/`：单元测试
- `memory-bank/design-document.md`：小程序产品设计说明

## 资本市场网页指标

多曲线图默认显示全部曲线。点击图例中的名称可以单独查看该曲线，再点一次或选择「全部」恢复。各图独立选择，切换标签页时保留。

指数卡片默认展示 MA60 偏离度。点击卡片顶部的数值可以切换到对应历史曲线，各指数独立切换。

| 页面 | 指标口径 |
|---|---|
| 指数 MA60 偏离度 | 五年分位按偏离度计算。一年、三年回撤为当日收盘价除以近 250、750 日最高收盘价再减 1。距一年低点涨幅使用近 250 日最低收盘价。 |
| 股权风险溢价 | 沪深300 盈利收益率（1 / PE TTM）减同日中国十年期国债收益率。通过 AKShare 读取乐咕乐股滚动市盈率和东方财富国债收益率。按沪深300交易日展示，缺失当日估值或利率时断线。十年分位使用最近 2500 个交易日内的有效样本升序平均排名除以有效样本数，需满窗口且至少 2250 个有效样本。 |
| 市场风格跟踪 | 中证1000 收盘价除以沪深300 收盘价，按共同交易日计算。风格偏离度为该比值相对自身 MA60 的偏离，风格温度为偏离度五年分位。上证指数与创业板指点差为同日上证收盘点位减去创业板指收盘点位。 |
| 沪深成交金额 | 单日成交强度为沪深成交总额除以流通市值合计。成交放大倍数为成交总额 5 日均值除以 60 日均值。 |
| 融资余额与流通市值占比 | 杠杆率为融资余额除以沪深流通市值。20 日融资净增额占比为当日与 20 日前融资余额之差除以最近 20 日成交总额。 |

窗口按交易日滚动，包含当日。五年分位采用最近 1250 个观测值中的平均排名除以 1250，并列取平均名次。历史不足或分母无效时留空。新增指标仅在网页展示。

### 日频股权风险溢价

常规运行 `python3 src/security_market_pulse.py` 会在指数行情更新后缓存乐咕乐股及东方财富的有效交易日数据。请在收盘后数据发布时运行。接口可能只返回历史月末和最近一日，漏采后不一定能自动补回。数据日期落后于沪深300时记录警告。看板按实际有效日期标注最新值。

本机已有核验过的日频存档时，可在沪深300历史行情入库后离线补齐 PE：

```bash
python3 src/security_market_pulse.py --skip-fetch --import-erp-csv data/hs300_pe_research_20261227/legulegu_daily.csv
```

CSV 位于本地忽略目录，不随仓库发布。字段为 `trade_date,pe_ttm,source`，来源为 `ShawnLee42/Legulegu` 或 `MarketPulse/Legulegu`。导入前校验全文件，仅补空值，保留已有估值和国债收益率。日常运行无需重复导入。

## 运行前准备

建议使用独立虚拟环境，然后安装依赖：

```bash
pip install pandas akshare requests openpyxl xlrd beautifulsoup4 lxml tushare pytest
```

如果你的环境里已经有项目依赖，可以按现有方式安装，不必重复。

## 环境变量

仓库支持通过 `.env` 读取环境变量。

- `.env.example`：示例文件，请将其重命名为.env，并填写其中的配置

当前已知需要的变量：

- `TUSHARE_TOKEN`：用于 Tushare 数据源；没有这个值时，脚本会退回到备选数据源

## 使用方式

### A 股市场脉搏

默认执行：

```bash
python3 src/security_market_pulse.py
```

常用参数：

```bash
python3 src/security_market_pulse.py --start-date 2010-01-01
python3 src/security_market_pulse.py --db-path data/market_data.sqlite
python3 src/security_market_pulse.py --output-dir pics
python3 src/security_market_pulse.py --skip-fetch
```

这个脚本会先更新本地数据库，再生成交互式 HTML 页面。

### 宏观数据

资本市场网页的「宏观数据」包含三张月度图。CPI 和 PPI 展示全国同比，PMI 对比综合产出、制造业和非制造业商务活动，金融图展示社融存量、M2、M1 同比与剪刀差。鼠标移到金融曲线可查看余额。

- AKShare 提供 CPI、PPI、制造业和非制造业 PMI、M1 和 M2 余额及同比。默认从 2010 年 1 月开始。
- [国家统计局数据发布](https://www.stats.gov.cn/sj/zxfb/)的采购经理指数月报提供综合 PMI，当前回填从 2022 年 1 月开始。
- [中国人民银行统计数据](https://www.pbc.gov.cn/diaochatongjisi/116219/116319/index.html)的社会融资规模存量统计表提供月末存量和同比，当前从 2016 年开始。万亿元乘以 10000 转为亿元。
- 金融同比采用来源公布的同比，百分数按 7.1 表示 7.1% 保存。剪刀差按同月 M1 同比减 M2 同比计算，单位为百分点。任一缺失时留空。
- 每次更新重读 AKShare 历史，官方月报仅补缺并复查最近两个月，央行工作簿按年抓取。来源不可用时查看日志，已入库数据会保留。首次回填可能需要几分钟。

仅更新宏观数据时，脚本仍生成包含全部标签页的网页，日行情使用本地缓存。

```bash
python3 src/security_market_pulse.py --macro-only --sync-feishu
python3 src/security_market_pulse.py --macro-only --preview-feishu
```

### 资本市场同步到飞书

日常从仓库根目录执行。默认仍只生成本地网页，显式启用同步后才会写入飞书。

```bash
# 抓取、更新 SQLite、生成本地网页、同步到飞书
python3 src/security_market_pulse.py --sync-feishu

# 只读比对本地与飞书，跳过行情请求和网页生成
python3 src/security_market_pulse.py --preview-feishu

# 用现有 SQLite 生成网页并同步，不向行情源发请求
python3 src/security_market_pulse.py --skip-fetch --sync-feishu
```

本机已经配置好目标表。换机器时在本地登录 lark-cli（验证版本 1.0.101），确保当前用户能编辑目标多维表格。在已忽略的 `data/feishu.json` 填写以下配置。使用知识库节点的 obj_token，不能使用 wiki 链接中的 node_token。无需提供飞书用户凭证给脚本。

```json
{"base_token":"替换为目标多维表格的标识"}
```

在新的专用多维表格中先运行 `python3 -m src.capital_market.feishu_setup` 补建缺少的数据表并校验字段。已有表新增指数时也运行一次该命令，按配置补齐缺少的指数列。初始化和日常同步都不创建或更新飞书仪表盘。图表由本地 HTML 展示。

- 沪深每日数据按交易日保存成交、融资、流通市值、集中度和指数点差。新增的「沪深300 PE（TTM）」按倍数保存，「中国十年期国债收益率（%）」按百分数保存四位小数，例如 1.5456 表示 1.5456%。两列独立按交易日期匹配，缺值不覆盖已有数据。成交额前五沿用本地 JSON，每个股票代码对应成交额（元）和涨跌幅（百分点）。
- 指数每日数据按A 股、港股、美股交易日的并集保存 14 个指数的收盘、MA60 和偏离度。各自休市时留空。比率存小数，飞书按百分比显示。
- 默认从 2010 年开始。MA60 使用 60 个有效收盘价，计算时包含网页起始日期之前的本地历史。日常使用相同的起始日期，以便补齐历史修订。
- 每次先读各表全部记录，按日期新增或修订有值的字段，不删除远端记录。同步列以本地为准，个人备注请放在其他列。不要并发运行多个同步任务。网络中断后可先预览再重跑。
- 「资本市场每日热度」下的「价格指数」「金融数据」按月初日期保存宏观指标。常规 `--sync-feishu` 同步日表和月表。
- 指数开高低、成交量等原始行情继续保存在 SQLite。网页离线生成时读取数据库旁的 *.names.json，未缓存的股票显示代码。

### 北京房产市场脉搏（历史入口）

默认执行：

```bash
python3 src/beijing_real_estate_market_pulse.py
```

常用参数：

```bash
python3 src/beijing_real_estate_market_pulse.py --start-date 2020-01-01
python3 src/beijing_real_estate_market_pulse.py --db-path data/market_data.sqlite
python3 src/beijing_real_estate_market_pulse.py --output-dir beijing_real_estate_market_pulse
```

这个脚本只读取数据库并生成页面，不负责抓取外部数据。

## 预期产出

### A 股脚本输出

- SQLite 数据库：`data/market_data.sqlite`
- 交互式页面：默认输出到 `security_market_pulse/index.html`，也可以用 `--output-dir` 覆盖

页面内容包含：

- 沪深两市合计成交金额
- 沪深 300 点位
- 融资余额相关图表
- 指数偏离度图表按 `config/index_code.py` 的顺序排列，依次为 A 股、港股、美股。每张卡片显示该指数的最新交易日期。
- 中证1000（sh000852）沿用 AKShare。美股从 FRED 分别读取 [标普500](https://fred.stlouisfed.org/series/SP500) 和 [纳斯达克100](https://fred.stlouisfed.org/series/NASDAQ100) 的日收盘价。标普500源提供滚动近十年数据，已入库历史保留。缺值跳过，按各自有效交易日计算 MA60。

### 北京房产脚本输出

- 交互式页面：默认输出到 `beijing_real_estate_market_pulse/index.html`

页面内容包含：

- 房产成交与看房指标
- 挂牌涨跌结构
- 居民信贷相关图表

## 结果示例

### A 股市场脉搏

![沪深成交金额](pic_samples/沪深成交金额.png)

![沪深融资余额](pic_samples/沪深融资余额.png)

![指数MA60偏离度](pic_samples/指数MA60偏离度.png)

### 北京房产市场脉搏

![京楼成交量](pic_samples/京楼成交量.png)

![京楼网签量](pic_samples/京楼网签量.png)

![京楼跌涨比](pic_samples/京楼跌涨比.png)

![京楼看房人数](pic_samples/京楼看房人数.png)

![北京居民信贷](pic_samples/北京居民信贷.png)

## 测试

```bash
python3 -m pytest
```

## 微信小程序交付

完整流程见 [docs/delivery-guide.md](docs/delivery-guide.md)，包括：

- 从 SQLite 生成 payload 和 manifest；
- 上传到非公开微信云存储；
- 部署 `getDashboardSection`；
- 配置测试账号和测试云环境；
- 微信开发者工具调试、云函数调用和真机预览；
- 安全检查、验收清单和已知限制。

快速本地生成：

```bash
python3 api/upload_payload.py \
  --db-path data/market_data.sqlite \
  --start-date 2010-01-01
```

生成的完整 payload 位于忽略目录 `api/payload/`，不得提交或公开。
