# 物流业务数据库（SQL Server）

## company

- `company_code`：客户编码，主键。
- `long_name`：客户全称。

## invoice（发票）

- `invoice_no`：发票号，主键；`job_no`：关联作业单号；`company_code`：客户编码。
- `invoice_category`、`invoice_or_cost`、`invoice_amount`、`home_amount`、`exchange_rate`。
- `invoice_date`、`create_company`、`status`。
- 该表只用于“打开/查看单号”和发票明细；收入、成本、利润统计请用 `job_status_dates`。

## job_status_dates（作业状态与统计）

票数、货量、收入、成本、利润统计统一使用本表；`ocean_job`、`air_job` 已停用，任何问题都不要查这两张表。

- `job_no`：作业单号；`job_type`：作业类型，统计口径取 `OE`/`OI`/`AE`/`AI`。
- `job_date`：统计日期；`jsd_status`：状态，`04CAN` 为取消单，其余（含 NULL）都算有效单。
- `dates_job_type`：单据层级，`01BOOK`、`HAWB` 为子单，`08VES`、`MAWB` 为主单。
- `container_20`、`container_40`、`container_40hq`、`container_45`、`container_other`：20/40/40HQ/45/其他柜量。
- `teu`：箱量（TEU）；`job_service_type`：服务方式 `FCL`/`LCL`/`CON`。
- `lcl_kg`、`con_kg`、`other_kg`：拼箱/整箱/其他重量，KG = 三者之和。
- `lcl_cbm`、`con_cbm`、`other_cbm`：拼箱/整箱/其他体积，CBM = 三者之和。
- `jsd_container_no`、`jsd_seal_no`、`jsd_container_type`：柜号、封号、柜型。
- 收入 = `inv_other_charge_inc + total_other_charge_inc`；成本 = `inv_freight_cost + inv_other_charge_cost`；利润 = `total_profit`。前两者相加时每个字段都要 `ISNULL(...,0)`，否则任一字段为 NULL 会吞掉整行金额。
- `jsd_agent_code`、`jsd_agent_details`：代理；`shipper_code`、`shipper_name`：发货人；`consignee_code`、`consingee_name`：收货人（字段名如此拼写）。
- `etd_date`、`eta_date`：ETD/ETA；`jsd_pol_code`、`jsd_pol_name`、`jsd_pod_code`、`jsd_pod_name`：POL/POD；`jsd_salesman`：业务员。
- `create_company`：创建公司。

## 默认业务口径

- 服务端的默认条件只在 SQL 的 WHERE 还没有描述该维度时才追加；问题里指明了方向（海运/空运/出口/进口）时必须自己写 `job_type` 条件，此时不再追加默认 `job_type`。
- `invoice` 默认条件：`[status] <> 'VOID'`。
- `job_status_dates` 默认条件：`ISNULL(jsd_status,'') <> '04CAN' AND job_type IN ('OE','OI','AE','AI')`。
- 方向口径：海运 `job_type IN ('OE','OI')`、空运 `job_type IN ('AE','AI')`、出口 `job_type IN ('OE','AE')`、进口 `job_type IN ('OI','AI')`。
- 子单和主单都保留在统计里，除问题明确指定 `dates_job_type` 外不要在 WHERE 中过滤它；`01BOOK`、`HAWB` 是子单，`08VES`、`MAWB` 是主单。
- 货量记录在子单上：票数与货量类指标用条件聚合只累计子单，主单行按 0，例如 `COUNT(CASE WHEN dates_job_type IN ('01BOOK','HAWB') THEN 1 END)`、`SUM(CASE WHEN dates_job_type IN ('01BOOK','HAWB') THEN teu ELSE 0 END)`。
- 费用在子单和主单上都有：收入、成本、利润直接累计全部行，不加 `dates_job_type` 条件；收入 `SUM(ISNULL(inv_other_charge_inc,0) + ISNULL(total_other_charge_inc,0))`，成本 `SUM(ISNULL(inv_freight_cost,0) + ISNULL(inv_other_charge_cost,0))`，利润 `SUM(total_profit)`。
- 利润直接取 `total_profit` 合计（与收入减成本基本一致），不要用发票金额反推。

仅生成 SQL Server 的只读 T-SQL。所有 `job_status_dates`、`invoice` 查询必须含 `create_company = :company_code`，并由服务端绑定登录公司编码。非明细问题使用聚合；明细查询必须 `TOP 200` 并使用明确字段，禁止 `SELECT *`。统计票数、货量、收入、成本、利润一律基于 `job_status_dates`。

“打开/查看 <单号>”按指定表查询，不要用 `UNION ALL`：问题指明发票（如“打开发票 X”）时只查 `invoice`（`invoice_no`）；指明海运/空运时只查 `job_status_dates`（`job_no`、`house_no`、`master_no`），查不到直接回答“没查到 <单号> 的数据”，不再查发票；没有指明时先查 `job_status_dates`，没有结果再查 `invoice`。两者都没有结果才回答“没查到 <单号> 的数据”。
