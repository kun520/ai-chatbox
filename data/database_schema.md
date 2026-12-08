# 物流业务数据库（SQL Server）

## company

- `company_code`：客户编码，主键。
- `long_name`：客户全称。

## ocean_job（海运作业）

- `job_no`：作业单号，主键。
- `shipper_code`、`consignee_code`、`notify_party`：客户编码，关联 `company.company_code`。
- `total_weight`：总重量；`total_package`：总件数；`total_cbm`：总体积。
- `create_date`：创建日期；`create_company`：创建公司。
- `status`、`job_type`、`export_import`：状态、作业类型、进出口标记。

## air_job（空运作业）

- 字段与 `ocean_job` 类似，但创建时间字段为 `create_time`。

## invoice（发票）

- `invoice_no`：发票号，主键；`apply_invoice_no`：申请发票号；`job_no`：关联作业单号；`company_code`：客户编码。
- `invoice_category`、`invoice_or_cost`、`invoice_amount`、`home_amount`、`exchange_rate`。金额排行使用 `SUM(home_amount)`。
- `invoice_date`、`create_date`、`create_company`、`status`。
- `invoice_or_cost` 区分收入与成本：收入为 `IN ('INV','DN')`，成本为 `IN ('CN','PAY')`。

## 默认业务口径

- `ocean_job` 默认条件：`[status] <> '04CAN' AND job_type = '01BOOK'`。
- `air_job` 默认条件：`[status] <> '04CAN' AND job_type = 'HAWB'`。
- `invoice` 默认条件：`[status] <> 'VOID'`。
- 利润 = 收入 - 成本，即收入类发票 `home_amount` 合计减去成本类发票 `home_amount` 合计；统计收入、成本或利润时用 `SUM(CASE WHEN invoice_or_cost IN (...) THEN home_amount ELSE 0 END)` 条件聚合，禁止把收入与成本混合直接求和。

仅生成 SQL Server 的只读 T-SQL。所有 `ocean_job`、`air_job`、`invoice` 查询必须含 `create_company = :company_code`，并由服务端绑定登录公司编码。非明细问题使用聚合；明细查询必须 `TOP 200` 并使用明确字段，禁止 `SELECT *`。海运金额排行：`ocean_job` 关联 `invoice` 的 `job_no`，以 `SUM(invoice.home_amount)` 计算并排序。

“打开/查看 <单号>”必须使用三表 UNION ALL 模板，按 `job_no`、`hbl_no`、`mbl_no`、`container_no`、`booking_no`（海运），`hawb_no`、`mawb_no`（空运），`invoice_no`、`apply_invoice_no`（发票）匹配，每个分支 `TOP 20`，`type` 分别为 `SEA`/`AIR`/`INV`。
